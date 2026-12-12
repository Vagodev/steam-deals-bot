import json
import hashlib
import time
import logging
from datetime import timedelta

import discord
from sqlalchemy import select, or_

from app.db import SessionLocal
from app.models import DiscordOutbox, DiscordOutboxState, DiscordOutboxAttempt, GuildConfig, GuildNotification, utcnow
from app.discord_bot import bot, brl

log = logging.getLogger(__name__)




def build_guild_promotion_payload(item, historical_low=False):
    fields = [
        {"name": "Agora", "value": f"**{brl(item['final_cents'])}**", "inline": True},
        {"name": "Antes", "value": brl(item["original_cents"]), "inline": True},
        {"name": "Economia", "value": brl(max(0, item["original_cents"] - item["final_cents"])), "inline": True},
    ]
    categories = item.get("categories") or []
    if categories:
        fields.append({"name": "🎮 Categoria", "value": " · ".join(str(x) for x in categories[:4]), "inline": False})
    popular_tags = item.get("popular_tags") or []
    if popular_tags:
        fields.append({"name": "🏷️ Marcadores populares", "value": " · ".join(str(x) for x in popular_tags[:8])[:1024], "inline": False})
    if historical_low:
        fields.append({"name": "🏆 Histórico", "value": "Menor preço observado pelo bot", "inline": False})
    return {
        "kind": "promotion",
        "title": f"🔥 {item['name']}"[:256],
        "url": item["store_url"],
        "description": f"**{item.get('discount_percent', 0)}% OFF**  ·  Steam Brasil",
        "color": 0x66C0F4,
        "fields": fields,
        "image": item.get("header_image"),
        "footer": "Steam Deals Bot • Preços em BRL • Confirme o preço na loja",
    }




async def _enqueue_payload(session, dedupe_key, config, payload):
    exists = await session.scalar(
        select(DiscordOutbox.id).where(DiscordOutbox.dedupe_key == dedupe_key)
    )
    if exists:
        return False
    session.add(DiscordOutbox(
        dedupe_key=dedupe_key,
        guild_id=config.guild_id,
        channel_id=config.channel_id,
        payload=json.dumps(payload, ensure_ascii=False),
        status="pending",
    ))
    await session.flush()
    return True


async def enqueue_guild_promotion(session, config, item, historical_low=False):
    offer_key = __import__("app.repository", fromlist=["offer_key"]).offer_key(item)
    dedupe_key = f"guild-promotion:{config.guild_id}:{item['app_id']}:{offer_key}"
    exists = await session.scalar(
        select(GuildNotification.id).where(
            GuildNotification.guild_id == config.guild_id,
            GuildNotification.app_id == item["app_id"],
            GuildNotification.offer_key == offer_key,
        )
    )
    if exists:
        return False
    marker = GuildNotification(
        guild_id=config.guild_id, app_id=item["app_id"], offer_key=offer_key,
        discord_message_id=None,
    )
    session.add(marker)
    await session.flush()
    payload = build_guild_promotion_payload(item, historical_low)
    payload["notification_type"] = "guild_promotion"
    payload["notification_id"] = marker.id
    return await _enqueue_payload(session, dedupe_key, config, payload)



async def enqueue_guild_free_promotion(session, config, item):
    """Enfileira uma oferta temporariamente gratuita com deduplicação por servidor."""
    from datetime import timezone
    ends_at = item.get("ends_at")
    end_key = item.get("event_key") or (int(ends_at.timestamp()) if ends_at else "unknown")
    offer_key = f"free:{item['kind']}:{end_key}"
    exists = await session.scalar(select(GuildNotification.id).where(
        GuildNotification.guild_id == config.guild_id,
        GuildNotification.app_id == item["app_id"],
        GuildNotification.offer_key == offer_key,
    ))
    if exists:
        return False
    marker = GuildNotification(
        guild_id=config.guild_id, app_id=item["app_id"], offer_key=offer_key,
        discord_message_id=None,
    )
    session.add(marker)
    await session.flush()
    label = "GRÁTIS PARA SEMPRE" if item["kind"] == "free_to_keep" else "FIM DE SEMANA GRÁTIS"
    description = f"**{label}** · Steam Brasil"
    if ends_at:
        description += f"\nTermina em: {ends_at.astimezone(timezone.utc).strftime('%d/%m/%Y %H:%M UTC')}"
    payload = {
        "notification_type": "guild_free_promotion", "notification_id": marker.id,
        "title": f"🎁 {item['name']}"[:256], "url": item["store_url"],
        "description": description, "color": 0x57F287,
        "fields": [
            {"name": "🎮 Categoria", "value": " · ".join(str(x) for x in (item.get("categories") or ["Não informada"])[:4]), "inline": False},
            *([{"name": "🏷️ Marcadores populares", "value": " · ".join(str(x) for x in item.get("popular_tags", [])[:8])[:1024], "inline": False}] if item.get("popular_tags") else []),
            {"name": "Oferta", "value": label, "inline": True},
            {"name": "Preço normal", "value": brl(item.get("original_cents", 0)), "inline": True},
        ],
        "image": item.get("header_image"),
        "footer": "Steam Deals Bot • Oferta gratuita temporária • Confira as condições na Steam",
    }
    return await _enqueue_payload(
        session, f"guild-free:{config.guild_id}:{item['app_id']}:{offer_key}", config, payload
    )








class ChannelResolutionError(RuntimeError):
    def __init__(self, error_class):
        self.error_class = str(error_class or "channel_unavailable")
        super().__init__("channel_unavailable")


def outbox_error_code(exc):
    if isinstance(exc, ChannelResolutionError):
        return exc.error_class
    if isinstance(exc, discord.HTTPException):
        status = getattr(exc, "status", None)
        return "HTTPException_" + str(status) if status else "HTTPException"
    return type(exc).__name__






async def _resolve_channel(channel_id):
    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except Exception as exc:
            log.warning("Canal Discord indisponível para entrega pendente (ID %s; %s).", channel_id, type(exc).__name__)
            raise ChannelResolutionError(outbox_error_code(exc)) from exc
    if channel is None:
        raise ChannelResolutionError("channel_unavailable")
    return channel


OUTBOX_MAX_ATTEMPTS = 8
OUTBOX_BASE_BACKOFF_SECONDS = 60
OUTBOX_MAX_BACKOFF_SECONDS = 6 * 60 * 60


def outbox_backoff_seconds(attempts: int, item_id: int = 0) -> int:
    """Backoff exponencial limitado, com jitter determinístico por item/tentativa."""
    exponent = max(0, min(int(attempts) - 1, 20))
    base = min(OUTBOX_MAX_BACKOFF_SECONDS, OUTBOX_BASE_BACKOFF_SECONDS * (2 ** exponent))
    # Jitter estável evita sincronizar milhares de mensagens após uma indisponibilidade.
    jitter_seed = hashlib.sha256(f"{int(item_id)}:{int(attempts)}".encode()).hexdigest()[:8]
    jitter_percent = (int(jitter_seed, 16) % 21) - 10
    return max(1, min(OUTBOX_MAX_BACKOFF_SECONDS, int(base * (1 + jitter_percent / 100))))


def is_permanent_outbox_error(exc: Exception) -> bool:
    """Erros de destino/permissão e payload inválido não melhoram com repetição."""
    if isinstance(exc, ChannelResolutionError):
        code = exc.error_class
        if code in {"Forbidden", "NotFound", "InvalidArgument"}:
            return True
        if code.startswith("HTTPException_"):
            try:
                status = int(code.rsplit("_", 1)[-1])
                return 400 <= status < 500 and status != 429
            except ValueError:
                return False
    if isinstance(exc, (discord.Forbidden, discord.NotFound, discord.InvalidArgument, json.JSONDecodeError)):
        return True
    if isinstance(exc, discord.HTTPException):
        status = getattr(exc, "status", 0)
        return 400 <= status < 500 and status != 429
    return False


async def deliver_pending_outbox(limit=100):
    """Entrega itens elegíveis; aplica backoff e move falhas permanentes para dead-letter."""
    now = utcnow()
    async with SessionLocal() as session:
        rows = (await session.execute(
            select(DiscordOutbox)
            .outerjoin(DiscordOutboxState, DiscordOutboxState.outbox_id == DiscordOutbox.id)
            .where(
                DiscordOutbox.status == "pending",
                or_(
                    DiscordOutbox.payload.like('%"notification_type": "guild_promotion"%'),
                    DiscordOutbox.payload.like('%"notification_type": "guild_free_promotion"%'),
                ),
                or_(
                    DiscordOutboxState.outbox_id.is_(None),
                    DiscordOutboxState.next_attempt_at.is_(None),
                    DiscordOutboxState.next_attempt_at <= now,
                ),
            )
            .order_by(DiscordOutbox.created_at, DiscordOutbox.id)
            .limit(limit)
        )).scalars().all()
        pending = [{
            "id": row.id, "guild_id": row.guild_id, "channel_id": row.channel_id,
            "payload": row.payload,
        } for row in rows]

    delivered = 0
    for item in pending:
        payload = None
        attempt_started = time.monotonic()
        attempt_number = 0
        try:
            async with SessionLocal() as session:
                row = await session.get(DiscordOutbox, item["id"])
                if row is None or row.status != "pending":
                    continue
                state = await session.get(DiscordOutboxState, row.id)
                if state is None:
                    state = DiscordOutboxState(outbox_id=row.id)
                    session.add(state)
                if item["guild_id"] != 0:
                    config = await session.get(GuildConfig, item["guild_id"])
                    if config is None or not config.notifications_enabled:
                        state.next_attempt_at = None
                        await session.commit()
                        continue
                    if row.channel_id != config.channel_id:
                        row.channel_id = config.channel_id
                        item["channel_id"] = config.channel_id
                attempt_number = row.attempts + 1
                state.last_attempt_at = utcnow()
                # Se o processo cair durante o envio, a mesma mensagem não será repetida imediatamente.
                state.next_attempt_at = state.last_attempt_at + timedelta(
                    seconds=outbox_backoff_seconds(attempt_number, row.id)
                )
                row.attempts = attempt_number
                await session.commit()

            channel = await _resolve_channel(item["channel_id"])
            if channel is None:
                raise RuntimeError("channel_unavailable")
            payload = json.loads(item["payload"])
            embed = discord.Embed(
                title=payload["title"], url=payload["url"],
                description=payload["description"],
                color=payload.get("color", 0x57F287),
            )
            for field in payload.get("fields", []):
                embed.add_field(name=field["name"], value=field["value"], inline=field.get("inline", False))
            if payload.get("thumbnail"):
                embed.set_thumbnail(url=payload["thumbnail"])
            if payload.get("image"):
                embed.set_image(url=payload["image"])
            embed.set_footer(text=payload.get("footer") or "Steam Deals Bot • Alerta personalizado")
            message = await channel.send(embed=embed)

            async with SessionLocal() as session:
                row = await session.get(DiscordOutbox, item["id"])
                state = await session.get(DiscordOutboxState, item["id"])
                if row is not None and row.status == "pending":
                    row.status = "sent"
                    row.discord_message_id = str(message.id)
                    row.sent_at = utcnow()
                    row.last_error = None
                    session.add(DiscordOutboxAttempt(
                        outbox_id=row.id, guild_id=row.guild_id,
                        attempt_number=row.attempts, outcome="success",
                        duration_ms=max(0, int((time.monotonic() - attempt_started) * 1000)),
                    ))
                    if state is not None:
                        state.next_attempt_at = None
                        state.dead_at = None
                    notification_type = payload.get("notification_type")
                    notification_id = payload.get("notification_id")
                    if notification_type in {"guild_promotion", "guild_free_promotion"} and notification_id:
                        marker = await session.get(GuildNotification, notification_id)
                        if marker is not None:
                            marker.discord_message_id = str(message.id)
                            marker.sent_at = utcnow()
                    elif notification_type == "guild_price_change" and notification_id:
                        marker = await session.get(GuildPriceChangeNotification, notification_id)
                        if marker is not None:
                            marker.discord_message_id = str(message.id)
                            marker.sent_at = utcnow()
                    elif notification_type == "legacy_promotion" and notification_id:
                        marker = await session.get(Notification, notification_id)
                        if marker is not None:
                            marker.discord_message_id = str(message.id)
                            marker.sent_at = utcnow()
                    await session.commit()
                    delivered += 1
        except Exception as exc:
            log.warning("Falha na tentativa %s da Outbox %s (%s).", item.get("id"), item["id"], type(exc).__name__)
            async with SessionLocal() as session:
                row = await session.get(DiscordOutbox, item["id"])
                state = await session.get(DiscordOutboxState, item["id"])
                if row is not None and row.status == "pending":
                    if state is None:
                        state = DiscordOutboxState(outbox_id=row.id)
                        session.add(state)
                    permanent = is_permanent_outbox_error(exc)
                    exhausted = row.attempts >= OUTBOX_MAX_ATTEMPTS
                    if permanent or exhausted:
                        row.status = "dead"
                        state.dead_at = utcnow()
                        state.next_attempt_at = None
                    else:
                        state.next_attempt_at = utcnow() + timedelta(
                            seconds=outbox_backoff_seconds(row.attempts, row.id)
                        )
                    row.last_error = type(exc).__name__[:300]
                    session.add(DiscordOutboxAttempt(
                        outbox_id=row.id, guild_id=row.guild_id,
                        attempt_number=row.attempts, outcome="failure",
                        duration_ms=max(0, int((time.monotonic() - attempt_started) * 1000)),
                        error_class=outbox_error_code(exc)[:100],
                    ))
                    await session.commit()
    return delivered





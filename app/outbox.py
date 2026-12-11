import json
import hashlib
import time
import logging
from datetime import timedelta

import discord
from sqlalchemy import select, or_

from app.db import SessionLocal
from app.models import DiscordOutbox, DiscordOutboxState, DiscordOutboxAttempt, GuildConfig, GuildNotification, GuildPriceChangeNotification, Notification, utcnow
from app.discord_bot import bot, brl

log = logging.getLogger(__name__)


def build_guild_price_alert_payload(item, target_cents):
    return {
        "title": f"🎯 Preço-alvo atingido: {item['name']}"[:256],
        "url": item["store_url"],
        "description": (
            f"O preço chegou a **{brl(item['final_cents'])}**, "
            f"abaixo do seu alvo de **{brl(target_cents)}**."
        ),
        "fields": [
            {"name": "Preço atual", "value": brl(item["final_cents"]), "inline": True},
            {"name": "Preço-alvo", "value": brl(target_cents), "inline": True},
        ],
        "thumbnail": item.get("header_image"),
    }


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


def build_guild_price_change_payload(item, event):
    direction = event.current_cents - event.previous_cents
    change_percent = (
        abs(direction) / event.previous_cents * 100
        if event.previous_cents > 0 else 100.0
    )
    if event.event_type == "new_low":
        title, color = f"🏆 Novo menor preço observado: {item['name']}", 0xF1C40F
        description = "O jogo atingiu um novo menor preço observado pelo Steam Deals Bot."
    elif event.event_type == "price_drop":
        title, color = f"📉 Queda de preço: {item['name']}", 0x57F287
        description = "O preço observado diminuiu."
    else:
        title, color = f"📈 Aumento de preço: {item['name']}", 0xED4245
        description = "O preço observado aumentou."
    return {
        "kind": "price_change",
        "title": title[:256],
        "url": item["store_url"],
        "description": description,
        "color": color,
        "fields": [
            {"name": "Preço anterior", "value": brl(event.previous_cents), "inline": True},
            {"name": "Preço atual", "value": brl(event.current_cents), "inline": True},
            {"name": "Variação", "value": f"{'+' if direction > 0 else '−'}{change_percent:.1f}%", "inline": True},
        ],
        "thumbnail": item.get("header_image"),
        "footer": "Steam Deals Bot • Variação observada entre verificações",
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


async def enqueue_guild_price_change(session, config, item, event):
    dedupe_key = f"guild-price-change:{config.guild_id}:{event.id}"
    exists = await session.scalar(
        select(GuildPriceChangeNotification.id).where(
            GuildPriceChangeNotification.guild_id == config.guild_id,
            GuildPriceChangeNotification.event_id == event.id,
        )
    )
    if exists:
        return False
    marker = GuildPriceChangeNotification(
        guild_id=config.guild_id, event_id=event.id, discord_message_id=None,
    )
    session.add(marker)
    await session.flush()
    payload = build_guild_price_change_payload(item, event)
    payload["notification_type"] = "guild_price_change"
    payload["notification_id"] = marker.id
    return await _enqueue_payload(session, dedupe_key, config, payload)


async def enqueue_legacy_promotion(session, channel_id, item, historical_low=False):
    """Enfileira a notificação do canal global legado sem depender do Discord estar online."""
    from app.repository import offer_key

    key = offer_key(item)
    exists = await session.scalar(
        select(Notification.id).where(
            Notification.app_id == item["app_id"],
            Notification.offer_key == key,
        ).limit(1)
    )
    if exists:
        return False

    dedupe_key = f"legacy-promotion:{item['app_id']}:{key}"
    if await session.scalar(
        select(DiscordOutbox.id).where(DiscordOutbox.dedupe_key == dedupe_key)
    ):
        return False

    marker = Notification(
        app_id=item["app_id"],
        offer_key=key,
        discord_message_id=None,
    )
    session.add(marker)
    await session.flush()
    payload = build_guild_promotion_payload(item, historical_low)
    payload["notification_type"] = "legacy_promotion"
    payload["notification_id"] = marker.id
    return await _enqueue_payload(
        session,
        dedupe_key,
        type("LegacyDestination", (), {"guild_id": 0, "channel_id": channel_id})(),
        payload,
    )


async def enqueue_guild_price_alert(session, alert, config, item):
    """Persiste intenção de entrega na mesma transação que aciona o alerta."""
    dedupe_key = f"guild-price-alert:{alert.id}"
    exists = await session.scalar(
        select(DiscordOutbox.id).where(DiscordOutbox.dedupe_key == dedupe_key)
    )
    if exists:
        return False

    session.add(DiscordOutbox(
        dedupe_key=dedupe_key,
        guild_id=config.guild_id,
        channel_id=config.channel_id,
        payload=json.dumps(
            build_guild_price_alert_payload(item, alert.target_cents),
            ensure_ascii=False,
        ),
        status="pending",
    ))
    alert.triggered_at = utcnow()
    alert.triggered_price_cents = item["final_cents"]
    await session.flush()
    return True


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


def diagnose_outbox_guild(error_counts, pending=0, dead=0):
    """Classifica evidências recentes sem afirmar que permissões foram verificadas ao vivo."""
    errors = {str(name): int(count) for name, count in (error_counts or {}).items() if int(count) > 0}
    total_failures = sum(errors.values())
    if not total_failures and not dead:
        return None
    if errors.get("Forbidden", 0) or errors.get("HTTPException_403", 0):
        return {"severity": "critical", "label": "Permissão insuficiente",
                "diagnosis": "O Discord recusou uma tentativa de envio ou acesso ao canal (403/Forbidden).",
                "recommendation": "Confira se o bot ainda tem acesso ao canal e as permissões Enviar mensagens e Incorporar links."}
    if errors.get("NotFound", 0) or errors.get("channel_not_found", 0):
        return {"severity": "warning", "label": "Canal não encontrado",
                "diagnosis": "O Discord não localizou o destino. O canal pode ter sido removido ou estar inacessível ao bot.",
                "recommendation": "Confirme se o canal existe, se o ID configurado está correto e se o bot consegue visualizá-lo."}
    if errors.get("JSONDecodeError", 0) or errors.get("InvalidArgument", 0):
        return {"severity": "critical", "label": "Mensagem inválida",
                "diagnosis": "Uma mensagem da fila não pôde ser interpretada ou montada corretamente.",
                "recommendation": "Inspecione a origem do payload e os registros da aplicação; não é um problema que se resolva alterando permissões do servidor."}
    http_4xx = [name for name in errors if name.startswith("HTTPException_") and name != "HTTPException_429"
                and name.rsplit("_", 1)[-1].isdigit()
                and 400 <= int(name.rsplit("_", 1)[-1]) < 500]
    if http_4xx:
        return {"severity": "warning", "label": "Rejeição HTTP do Discord",
                "diagnosis": "O Discord rejeitou a requisição com erro HTTP 4xx (não relacionado a rate limit).",
                "recommendation": "Confira o destino e os detalhes operacionais. A classe/status indica rejeição, mas não identifica sozinho a causa."}
    if errors.get("HTTPException_429", 0):
        return {"severity": "info", "label": "Rate limit",
                "diagnosis": "O Discord limitou temporariamente as requisições. A fila deve aguardar e tentar novamente.",
                "recommendation": "Não altere permissões por causa desse sinal; mantenha o backoff e acompanhe se as tentativas voltam a ter sucesso."}
    if errors.get("channel_unavailable", 0) or errors.get("RuntimeError", 0):
        return {"severity": "warning", "label": "Canal indisponível",
                "diagnosis": "O bot não conseguiu resolver o canal para enviar a mensagem.",
                "recommendation": "Confirme se o canal existe, se o bot está no servidor e se ele tem permissão para visualizar o canal."}
    if dead or total_failures >= 3:
        return {"severity": "warning", "label": "Falhas recorrentes",
                "diagnosis": "Há falhas repetidas ou mensagens isoladas na fila, sem uma causa específica identificável pela classe do erro.",
                "recommendation": "Revise a classe das falhas recentes, o destino configurado e o estado de conexão do bot antes de reprocessar."}
    return {"severity": "info", "label": "Falha transitória",
            "diagnosis": "Foi registrada uma falha de entrega sem evidência suficiente para apontar a causa.",
            "recommendation": "Acompanhe a próxima tentativa automática; se voltar a ocorrer, verifique o estado do Discord e do canal."}


def diagnose_discord_connection(token_configured, is_ready, latency_seconds=None, guild_count=0):
    """Snapshot da conexão global; separado dos diagnósticos de falha por servidor."""
    if not token_configured:
        return {
            "status": "disabled",
            "label": "Integração Discord desativada",
            "detail": "DISCORD_TOKEN não está configurado neste processo.",
            "latency_ms": None,
            "guild_count": 0,
        }
    if not is_ready:
        return {
            "status": "disconnected",
            "label": "Bot desconectado ou conectando",
            "detail": "O cliente Discord não está pronto. Falhas simultâneas em vários destinos podem ter origem nesta indisponibilidade global.",
            "latency_ms": None,
            "guild_count": 0,
        }
    return {
        "status": "online",
        "label": "Bot conectado",
        "detail": "Conexão global ativa. Isso não confirma permissões individuais em cada canal.",
        "latency_ms": round(float(latency_seconds) * 1000, 2) if latency_seconds is not None else None,
        "guild_count": max(0, int(guild_count or 0)),
    }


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


def diagnose_channel_permissions(permissions, is_thread=False):
    """Avalia permissões efetivas de leitura e envio sem alterar configurações."""
    required = {
        "view_channel": ("Visualizar canal", bool(getattr(permissions, "view_channel", False))),
        ("send_messages_in_threads" if is_thread else "send_messages"): (
            "Enviar mensagens em threads" if is_thread else "Enviar mensagens",
            bool(getattr(permissions, "send_messages_in_threads" if is_thread else "send_messages", False)),
        ),
        "embed_links": ("Incorporar links", bool(getattr(permissions, "embed_links", False))),
    }
    missing = [label for label, allowed in required.values() if not allowed]
    return {
        "status": "ok" if not missing else "missing_permissions",
        "required": [label for label, _ in required.values()],
        "missing": missing,
        "can_send_embeds": not missing,
    }


def summarize_channel_permission_history(records, now):
    """Converte snapshots cronológicos em incidentes observados e duração estimada."""
    grouped = {}
    for record in records:
        key = (int(record["guild_id"]), int(record["channel_id"]))
        grouped.setdefault(key, []).append(record)
    incidents = []
    for (guild_id, channel_id), snapshots in grouped.items():
        snapshots.sort(key=lambda item: item["checked_at"])
        opened = None
        latest_bad = None
        for snapshot in snapshots:
            if snapshot["status"] == "ok":
                if opened is not None:
                    end = snapshot["checked_at"]
                    incidents.append({
                        "guild_id": guild_id, "channel_id": channel_id,
                        "started_at": opened["checked_at"].isoformat(),
                        "ended_at": end.isoformat(),
                        "duration_seconds": max(0, int((end - opened["checked_at"]).total_seconds())),
                        "status": "recovered", "last_failure_status": latest_bad["status"],
                        "missing_permissions": latest_bad.get("missing_permissions", ""),
                    })
                    opened = None
                    latest_bad = None
            else:
                if opened is None:
                    opened = snapshot
                latest_bad = snapshot
        if opened is not None:
            incidents.append({
                "guild_id": guild_id, "channel_id": channel_id,
                "started_at": opened["checked_at"].isoformat(), "ended_at": None,
                "duration_seconds": max(0, int((now - opened["checked_at"]).total_seconds())),
                "status": "ongoing", "last_failure_status": latest_bad["status"],
                "missing_permissions": latest_bad.get("missing_permissions", ""),
            })
    incidents.sort(key=lambda item: item["started_at"], reverse=True)
    return incidents

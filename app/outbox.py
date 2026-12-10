import json
import logging

import discord
from sqlalchemy import select

from app.db import SessionLocal
from app.models import DiscordOutbox, GuildConfig, utcnow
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


async def _resolve_channel(channel_id):
    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except Exception:
            log.warning("Canal Discord indisponível para entrega pendente (ID %s).", channel_id)
            return None
    return channel


async def deliver_pending_outbox(limit=100):
    """Entrega itens persistidos; falhas permanecem pendentes para o próximo ciclo."""
    async with SessionLocal() as session:
        rows = (await session.execute(
            select(DiscordOutbox)
            .where(DiscordOutbox.status == "pending")
            .order_by(DiscordOutbox.created_at, DiscordOutbox.id)
            .limit(limit)
        )).scalars().all()
        pending = [{
            "id": row.id,
            "guild_id": row.guild_id,
            "channel_id": row.channel_id,
            "payload": row.payload,
        } for row in rows]

    delivered = 0
    for item in pending:
        try:
            # Respeita pausa e canal mais recente do servidor antes da entrega.
            async with SessionLocal() as session:
                config = await session.get(GuildConfig, item["guild_id"])
                row = await session.get(DiscordOutbox, item["id"])
                if config is None or not config.notifications_enabled or row is None:
                    continue
                if row.channel_id != config.channel_id:
                    row.channel_id = config.channel_id
                    await session.commit()
                item["channel_id"] = config.channel_id

            channel = await _resolve_channel(item["channel_id"])
            if channel is None:
                raise RuntimeError("channel_unavailable")
            payload = json.loads(item["payload"])
            embed = discord.Embed(
                title=payload["title"],
                url=payload["url"],
                description=payload["description"],
                color=0x57F287,
            )
            for field in payload.get("fields", []):
                embed.add_field(
                    name=field["name"],
                    value=field["value"],
                    inline=field.get("inline", False),
                )
            if payload.get("thumbnail"):
                embed.set_thumbnail(url=payload["thumbnail"])
            embed.set_footer(text="Steam Deals Bot • Alerta personalizado")
            message = await channel.send(embed=embed)

            async with SessionLocal() as session:
                row = await session.get(DiscordOutbox, item["id"])
                if row is not None and row.status == "pending":
                    row.status = "sent"
                    row.discord_message_id = str(message.id)
                    row.sent_at = utcnow()
                    row.last_error = None
                    await session.commit()
                    delivered += 1
        except Exception as exc:
            log.exception("Falha ao entregar item pendente do outbox %s.", item["id"])
            async with SessionLocal() as session:
                row = await session.get(DiscordOutbox, item["id"])
                if row is not None and row.status == "pending":
                    row.attempts += 1
                    row.last_error = type(exc).__name__[:300]
                    await session.commit()
    return delivered

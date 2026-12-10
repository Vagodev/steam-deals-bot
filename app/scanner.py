import asyncio
import logging
from sqlalchemy import select
from app.config import settings
from app.db import SessionLocal
from app.models import GuildConfig, GuildNotification, PriceAlert
from app.steam import SteamClient
from app.repository import save_offer, should_notify, record_notification, offer_key
from app.discord_bot import bot, build_embed

log = logging.getLogger(__name__)

async def _get_channel(channel_id: int, cache: dict):
    if channel_id in cache:
        return cache[channel_id]
    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except Exception:
            log.exception("Canal Discord %s inacessível", channel_id)
            channel = None
    cache[channel_id] = channel
    return channel

async def _guild_already_notified(session, guild_id: int, item) -> bool:
    row = await session.scalar(select(GuildNotification.id).where(
        GuildNotification.guild_id == guild_id,
        GuildNotification.app_id == item["app_id"],
        GuildNotification.offer_key == offer_key(item),
    ).limit(1))
    return row is not None

async def _check_price_alerts(session, item):
    """Aciona cada alerta ativo uma única vez quando o preço atinge o alvo."""
    alerts = (await session.execute(select(PriceAlert).where(
        PriceAlert.app_id == item["app_id"],
        PriceAlert.enabled.is_(True),
        PriceAlert.triggered_at.is_(None),
        PriceAlert.target_cents >= item["final_cents"],
    ))).scalars().all()
    for alert in alerts:
        alert.triggered_at = item.get("observed_at")
        if alert.triggered_at is None:
            from app.models import utcnow
            alert.triggered_at = utcnow()
        alert.triggered_price_cents = item["final_cents"]
    return len(alerts)


async def scan_once():
    steam = SteamClient()
    try:
        items = {}
        try:
            for x in await steam.featured_specials():
                items[x["app_id"]] = x
        except Exception:
            log.exception("Falha na vitrine de ofertas")
        try:
            for x in await steam.paginated_specials():
                items[x["app_id"]] = x
        except Exception:
            log.exception("Falha na busca paginada")

        sent = 0
        channel_cache = {}
        async with SessionLocal() as session:
            guild_configs = (await session.execute(select(GuildConfig).where(
                GuildConfig.notifications_enabled.is_(True)
            ))).scalars().all()

            # Mantém compatibilidade com a instalação antiga: o canal definido
            # em DISCORD_CHANNEL_ID continua recebendo alertas.
            legacy_channel_id = settings.discord_channel_id or 0
            configured_channel_ids = {cfg.channel_id for cfg in guild_configs}
            # Se o canal legado também foi cadastrado por /configurar_canal,
            # a configuração por servidor tem prioridade (inclusive filtros).
            use_legacy_channel = bool(legacy_channel_id and legacy_channel_id not in configured_channel_ids)
            legacy_channel = None
            if use_legacy_channel and bot.is_ready():
                legacy_channel = await _get_channel(legacy_channel_id, channel_cache)

            for item in items.values():
                offer, is_low = await save_offer(session, item)\n                await _check_price_alerts(session, item)

                # Destino legado, preservado para quem ainda usa DISCORD_CHANNEL_ID.
                if (item["discount_percent"] >= settings.min_discount_percent
                    and (not item["is_free"] or settings.notify_free_games)
                    and legacy_channel is not None
                    and await should_notify(session, item)):
                    try:
                        msg = await legacy_channel.send(embed=build_embed(
                            item, is_low and settings.historical_low_alerts
                        ))
                        await record_notification(session, item, str(msg.id))
                        sent += 1
                    except Exception:
                        log.exception("Falha ao publicar AppID %s no canal legado", item["app_id"])

                # Um envio e uma chave de deduplicação independentes por servidor.
                if bot.is_ready():
                    for cfg in guild_configs:
                        if item["discount_percent"] < cfg.min_discount_percent:
                            continue
                        if item["is_free"] and not cfg.notify_free_games:
                            continue
                        if await _guild_already_notified(session, cfg.guild_id, item):
                            continue
                        channel = await _get_channel(cfg.channel_id, channel_cache)
                        if channel is None:
                            continue
                        try:
                            msg = await channel.send(embed=build_embed(
                                item, is_low and settings.historical_low_alerts
                            ))
                            session.add(GuildNotification(
                                guild_id=cfg.guild_id,
                                app_id=item["app_id"],
                                offer_key=offer_key(item),
                                discord_message_id=str(msg.id),
                            ))
                            await session.flush()
                            sent += 1
                        except Exception:
                            log.exception("Falha ao publicar AppID %s no servidor %s", item["app_id"], cfg.guild_id)
                await session.flush()
            await session.commit()

        log.info("Ciclo: %s ofertas encontradas, %s alertas enviados para canais configurados", len(items), sent)
        return {"found": len(items), "sent": sent}
    finally:
        await steam.close()

async def scanner_loop():
    while True:
        try:
            await scan_once()
        except Exception:
            log.exception("Erro no ciclo de monitoramento")
        await asyncio.sleep(settings.scan_interval_seconds)

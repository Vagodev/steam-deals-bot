import asyncio
import logging
from app.config import settings
from app.db import SessionLocal
from app.steam import SteamClient
from app.repository import save_offer, should_notify, record_notification
from app.discord_bot import bot, build_embed

log = logging.getLogger(__name__)

async def scan_once():
    steam = SteamClient()
    try:
        items = {}
        try:
            for x in await steam.featured_specials(): items[x["app_id"]] = x
        except Exception: log.exception("Falha na vitrine de ofertas")
        try:
            for x in await steam.paginated_specials(): items[x["app_id"]] = x
        except Exception: log.exception("Falha na busca paginada")
        sent = 0
        async with SessionLocal() as session:
            channel = None
            if settings.discord_channel_id and bot.is_ready():
                channel = bot.get_channel(settings.discord_channel_id)
                if channel is None:
                    try: channel = await bot.fetch_channel(settings.discord_channel_id)
                    except Exception: log.exception("Canal Discord inacessível")
            for item in items.values():
                if item["discount_percent"] < settings.min_discount_percent: continue
                if item["is_free"] and not settings.notify_free_games: continue
                offer, is_low = await save_offer(session, item)
                if await should_notify(session, item) and channel:
                    try:
                        msg = await channel.send(embed=build_embed(item, is_low and settings.historical_low_alerts))
                        await record_notification(session, item, str(msg.id))
                        sent += 1
                    except Exception: log.exception("Falha ao publicar AppID %s", item["app_id"])
                await session.flush()
            await session.commit()
        log.info("Ciclo: %s ofertas encontradas, %s alertas enviados", len(items), sent)
        return {"found": len(items), "sent": sent}
    finally:
        await steam.close()

async def scanner_loop():
    while True:
        try: await scan_once()
        except Exception: log.exception("Erro no ciclo de monitoramento")
        await asyncio.sleep(settings.scan_interval_seconds)

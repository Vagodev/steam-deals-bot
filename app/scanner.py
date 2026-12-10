import asyncio
import logging
import time
import discord
from sqlalchemy import select, desc, text
from app.config import settings
from app.db import SessionLocal, engine
from app.models import GuildConfig, GuildNotification, PriceAlert, GuildPriceAlert, DashboardWatch, PriceObservation, WatchPriceEvent, GuildWatchedGame, GuildPriceChangePreference, GuildPriceChangeNotification, utcnow
from app.steam import SteamClient
from app.repository import save_offer, should_notify, record_notification, offer_key
from app.discord_bot import bot, build_embed, brl
from app.health import scan_started, scan_completed, scan_failed, scan_stopped, record_operational_event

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
        alert.triggered_at = utcnow()
        alert.triggered_price_cents = item["final_cents"]
    return len(alerts)


async def _notify_guild_price_alerts(session, item, channel_cache):
    """Notifica o servidor no canal atualmente configurado e só então aciona o alerta."""
    alerts = (await session.execute(
        select(GuildPriceAlert, GuildConfig).join(
            GuildConfig, GuildConfig.guild_id == GuildPriceAlert.guild_id
        ).where(
            GuildPriceAlert.app_id == item["app_id"],
            GuildPriceAlert.enabled.is_(True),
            GuildPriceAlert.triggered_at.is_(None),
            GuildPriceAlert.target_cents >= item["final_cents"],
            GuildConfig.notifications_enabled.is_(True),
        )
    )).all()
    notified = 0
    for alert, config in alerts:
        if not bot.is_ready():
            continue
        channel = await _get_channel(config.channel_id, channel_cache)
        if channel is None:
            continue
        try:
            embed = discord.Embed(
                title=f"🎯 Preço-alvo atingido: {item['name']}"[:256],
                url=item["store_url"],
                description=f"O preço chegou a **{brl(item['final_cents'])}**, abaixo do seu alvo de **{brl(alert.target_cents)}**.",
                color=0x57F287,
            )
            embed.add_field(name="Preço atual", value=brl(item["final_cents"]), inline=True)
            embed.add_field(name="Preço-alvo", value=brl(alert.target_cents), inline=True)
            embed.set_footer(text="Steam Deals Bot • Alerta personalizado")
            if item.get("header_image"):
                embed.set_thumbnail(url=item["header_image"])
            await channel.send(embed=embed)
            alert.triggered_at = utcnow()
            alert.triggered_price_cents = item["final_cents"]
            notified += 1
        except Exception:
            log.exception("Falha ao enviar alerta de preço %s para servidor %s", alert.id, alert.guild_id)
    return notified


async def _record_watch_price_event(session, item, previous, minimum_before):
    """Registra mudança para jogos acompanhados no painel ou em servidores."""
    if previous is None or previous.final_cents == item["final_cents"]:
        return None
    dashboard_watch = await session.get(DashboardWatch, item["app_id"])
    guild_watch_exists = await session.scalar(
        select(GuildWatchedGame.id).where(GuildWatchedGame.app_id == item["app_id"]).limit(1)
    )
    if dashboard_watch is None and guild_watch_exists is None:
        return None
    if item["final_cents"] < previous.final_cents:
        event_type = "new_low" if minimum_before is None or item["final_cents"] < minimum_before else "price_drop"
    else:
        event_type = "price_rise"
    event = WatchPriceEvent(
        app_id=item["app_id"], event_type=event_type,
        previous_cents=previous.final_cents, current_cents=item["final_cents"],
    )
    session.add(event)
    await session.flush()
    return event


async def _notify_guild_price_change(session, item, event, channel_cache):
    """Envia cada variação apenas aos servidores que acompanham o jogo."""
    if event is None or not bot.is_ready():
        return 0
    subscriptions = (await session.execute(
        select(GuildWatchedGame, GuildConfig, GuildPriceChangePreference)
        .join(GuildConfig, GuildConfig.guild_id == GuildWatchedGame.guild_id)
        .outerjoin(GuildPriceChangePreference, GuildPriceChangePreference.guild_id == GuildWatchedGame.guild_id)
        .where(
            GuildWatchedGame.app_id == item["app_id"],
            GuildConfig.notifications_enabled.is_(True),
        )
    )).all()
    sent = 0
    change_percent = (
        abs(event.current_cents - event.previous_cents) / event.previous_cents * 100
        if event.previous_cents > 0 else 100.0
    )
    for subscription, config, preference in subscriptions:
        notify_drops = preference.notify_drops if preference else True
        notify_new_lows = preference.notify_new_lows if preference else True
        notify_rises = preference.notify_rises if preference else False
        min_percent = preference.min_change_percent if preference else 1.0
        if change_percent < min_percent:
            continue
        if event.event_type == "new_low" and not notify_new_lows:
            continue
        if event.event_type == "price_drop" and not notify_drops:
            continue
        if event.event_type == "price_rise" and not notify_rises:
            continue
        already_sent = await session.scalar(select(GuildPriceChangeNotification.id).where(
            GuildPriceChangeNotification.guild_id == subscription.guild_id,
            GuildPriceChangeNotification.event_id == event.id,
        ).limit(1))
        if already_sent:
            continue
        channel = await _get_channel(config.channel_id, channel_cache)
        if channel is None:
            continue
        direction = event.current_cents - event.previous_cents
        if event.event_type == "new_low":
            title, color = f"🏆 Novo menor preço observado: {item['name']}", 0xF1C40F
            description = "O jogo atingiu um novo menor preço observado pelo Steam Deals Bot."
        elif event.event_type == "price_drop":
            title, color = f"📉 Queda de preço: {item['name']}", 0x57F287
            description = "O preço observado diminuiu."
        else:
            title, color = f"📈 Aumento de preço: {item['name']}", 0xED4245
            description = "O preço observado aumentou."
        embed = discord.Embed(
            title=title[:256], url=item["store_url"], description=description,
            color=color,
        )
        embed.add_field(name="Preço anterior", value=brl(event.previous_cents), inline=True)
        embed.add_field(name="Preço atual", value=brl(event.current_cents), inline=True)
        embed.add_field(name="Variação", value=f"{'+' if direction > 0 else '−'}{change_percent:.1f}%", inline=True)
        embed.set_footer(text="Steam Deals Bot • Variação observada entre verificações")
        if item.get("header_image"):
            embed.set_thumbnail(url=item["header_image"])
        try:
            message = await channel.send(embed=embed)
            session.add(GuildPriceChangeNotification(
                guild_id=subscription.guild_id, event_id=event.id,
                discord_message_id=str(message.id),
            ))
            await session.flush()
            sent += 1
        except Exception:
            log.exception("Falha ao enviar variação de preço AppID %s para servidor %s", item["app_id"], subscription.guild_id)
    return sent

async def _scan_once_unlocked():
    steam = SteamClient()
    try:
        items = {}
        try:
            for x in await steam.featured_specials():
                items[x["app_id"]] = x
        except Exception:
            log.exception("Falha na vitrine de ofertas")
            await record_operational_event("steam", "featured_specials_failed", "A vitrine de ofertas da Steam falhou.", "warning")
        try:
            for x in await steam.paginated_specials():
                items[x["app_id"]] = x
        except Exception:
            log.exception("Falha na busca paginada")
            await record_operational_event("steam", "paginated_specials_failed", "A busca paginada de ofertas da Steam falhou.", "warning")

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
                previous_observation = await session.scalar(
                    select(PriceObservation).where(PriceObservation.app_id == item["app_id"])
                    .order_by(desc(PriceObservation.observed_at), desc(PriceObservation.id)).limit(1)
                )
                minimum_before = await session.scalar(
                    select(PriceObservation.final_cents)
                    .where(PriceObservation.app_id == item["app_id"])
                    .order_by(PriceObservation.final_cents.asc()).limit(1)
                )
                offer, is_low = await save_offer(session, item)
                price_event = await _record_watch_price_event(
                    session, item, previous_observation, minimum_before
                )
                sent += await _notify_guild_price_change(session, item, price_event, channel_cache)
                await _check_price_alerts(session, item)
                await _notify_guild_price_alerts(session, item, channel_cache)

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
        await record_operational_event("scanner", "cycle_completed", f"Ciclo concluído: {len(items)} ofertas encontradas e {sent} mensagens enviadas.")
        return {"found": len(items), "sent": sent}
    finally:
        await steam.close()


# PostgreSQL session-level advisory lock: serializa o scanner entre processos/replicas.
# A conexão do lock permanece reservada durante todo o ciclo; o lock é liberado
# explicitamente no finally e também pelo PostgreSQL se a conexão cair.
_SCANNER_ADVISORY_LOCK_KEY = 73190420261210


async def scan_once():
    if engine.dialect.name != "postgresql":
        return await _scan_once_unlocked()

    async with engine.connect() as lock_connection:
        acquired = await lock_connection.scalar(
            text("SELECT pg_try_advisory_lock(:lock_key)"),
            {"lock_key": _SCANNER_ADVISORY_LOCK_KEY},
        )
        await lock_connection.commit()
        if not acquired:
            log.info("Ciclo ignorado: outra instância já mantém o bloqueio do scanner.")
            return {"found": 0, "sent": 0, "skipped": "scanner_lock_held"}

        try:
            return await _scan_once_unlocked()
        finally:
            try:
                await lock_connection.execute(
                    text("SELECT pg_advisory_unlock(:lock_key)"),
                    {"lock_key": _SCANNER_ADVISORY_LOCK_KEY},
                )
                await lock_connection.commit()
            except Exception:
                # Fechar a conexão também libera o advisory lock no PostgreSQL.
                log.exception("Não foi possível liberar explicitamente o bloqueio do scanner.")

async def scanner_loop():
    try:
        while True:
            scan_started()
            await record_operational_event("scanner", "cycle_started", "O scanner iniciou um novo ciclo.")
            cycle_started = time.monotonic()
            try:
                result = await scan_once()
                scan_completed(result, time.monotonic() - cycle_started)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                scan_failed(exc)
                await record_operational_event("scanner", "cycle_failed", "O ciclo do scanner terminou com erro.", "error")
                log.exception("Erro no ciclo de monitoramento")
            await asyncio.sleep(settings.scan_interval_seconds)
    finally:
        scan_stopped()

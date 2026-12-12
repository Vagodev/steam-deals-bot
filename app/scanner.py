import asyncio
import json
import logging
import random
import time
from datetime import timedelta
from datetime import datetime
from zoneinfo import ZoneInfo
import discord
from sqlalchemy import select, desc, text, delete, and_, or_, bindparam, BigInteger
from app.config import settings
from app.db import SessionLocal, engine
from app.models import GuildConfig, GuildNotification, PriceAlert, GuildPriceAlert, DashboardWatch, PriceObservation, WatchPriceEvent, GuildWatchedGame, GuildPriceChangePreference, GuildPriceChangeNotification, CurrentPromotion, CurrentFreePromotion, Game, OperationalEvent, MaintenanceState, Offer, DiscordOutbox, utcnow
from app.steam import SteamClient
from app.repository import save_offer, offer_key
from app.discord_bot import bot, build_embed, brl
from app.health import scan_started, scan_completed, scan_failed, scan_skipped, scan_stopped, record_operational_event
from app.outbox import enqueue_guild_price_alert, enqueue_guild_promotion, enqueue_guild_price_change, enqueue_guild_free_promotion, enqueue_legacy_promotion, deliver_pending_outbox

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
    """Registra alertas de preço no outbox dentro da transação atual."""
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
    queued = 0
    for alert, config in alerts:
        if await enqueue_guild_price_alert(session, alert, config, item):
            queued += 1
    return queued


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


async def _notify_guild_price_change(session, item, event, channel_cache=None):
    """Enfileira variações por servidor na mesma transação do evento."""
    if event is None:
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
    queued = 0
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
        if await enqueue_guild_price_change(session, config, item, event):
            queued += 1
    return queued


async def _enrich_popular_tags(session, steam, item):
    """Carrega tags uma vez por jogo e conserva o resultado por 30 dias."""
    game = await session.get(Game, item["app_id"])
    if game is not None:
        try:
            stored = json.loads(game.popular_tags or "[]")
        except (TypeError, ValueError):
            stored = []
        if stored:
            item["popular_tags"] = stored
            return stored
        checked_at = game.popular_tags_checked_at
        # Tags encontradas ficam em cache por 30 dias. Resposta válida sem
        # tags expira em 6 horas; falha HTTP/rede expira em 1 hora.
        if checked_at:
            cache_ttl = (
                timedelta(days=30) if stored
                else timedelta(hours=1) if game.popular_tags_status == "error"
                else timedelta(hours=6)
            )
            if utcnow() - checked_at < cache_ttl:
                item["popular_tags"] = []
                return []

    tags = await steam.popular_tags(item["app_id"])
    item["popular_tags"] = tags
    if game is not None:
        if tags:
            game.popular_tags = json.dumps(tags, ensure_ascii=False)
        game.popular_tags_checked_at = utcnow()
        game.popular_tags_status = steam._popular_tags_status.get(item["app_id"], "empty")
    return tags


async def _enrich_itad_tags(session, steam, app_id):
    """Fetch ITAD tags once per game per 30 days; failures retry after one day."""
    game = await session.get(Game, int(app_id))
    if game is None or not settings.itad_api_key:
        return []
    if game.itad_checked_at and utcnow() - game.itad_checked_at < timedelta(days=30):
        try:
            return json.loads(game.itad_tags or "[]")
        except (TypeError, ValueError):
            pass
    try:
        tags = await steam.itad_tags(app_id)
        game.itad_tags = json.dumps(tags, ensure_ascii=False)
        game.itad_checked_at = utcnow()
        return tags
    except Exception as exc:
        game.itad_checked_at = utcnow() - timedelta(days=29)
        log.warning("Consulta ITAD falhou para AppID %s: %s", app_id, type(exc).__name__)
        return []


async def _backfill_itad_tags(session, steam, limit=10):
    """Gradually enrich the full catalog, retrying missing/error results daily."""
    if not settings.itad_api_key:
        return 0
    cutoff = utcnow() - timedelta(days=30)
    games = (await session.execute(
        select(Game).where(
            or_(Game.itad_checked_at.is_(None), Game.itad_checked_at < cutoff),
        ).order_by(Game.itad_checked_at.asc().nullsfirst(), Game.app_id).limit(limit)
    )).scalars().all()
    checked = 0
    for game in games:
        try:
            tags = await steam.itad_tags(game.app_id)
            game.itad_tags = json.dumps(tags, ensure_ascii=False)
            game.itad_checked_at = utcnow()
            checked += 1
        except Exception as exc:
            game.itad_checked_at = utcnow() - timedelta(days=29)
            log.warning("Backfill ITAD falhou para AppID %s: %s", game.app_id, type(exc).__name__)
    if games:
        log.info("Backfill ITAD: %s jogos consultados; %s resultados válidos.", len(games), checked)
    return checked


async def _backfill_missing_genres(session, steam, limit=10):
    """Preenche gêneros de jogos já catalogados em lotes pequenos e limitados."""
    cutoff = utcnow() - timedelta(days=30)
    games = (await session.execute(
        select(Game).where(
            or_(Game.genres.is_(None), Game.genres == "[]", Game.genres == ""),
            or_(Game.genres_checked_at.is_(None), Game.genres_checked_at < cutoff),
        ).order_by(Game.app_id).limit(limit)
    )).scalars().all()
    updated = 0
    for game in games:
        try:
            metadata = await steam.game_metadata(game.app_id)
            if metadata is not None:
                if metadata.get("genres"):
                    game.genres = json.dumps(metadata["genres"], ensure_ascii=False)
                    updated += 1
                if metadata.get("categories") and not json.loads(game.categories or "[]"):
                    game.categories = json.dumps(metadata["categories"], ensure_ascii=False)
            game.genres_checked_at = utcnow()
        except Exception as exc:
            # Evita repetir o mesmo AppID em todo ciclo; tenta novamente no dia seguinte.
            game.genres_checked_at = utcnow() - timedelta(days=29)
            log.warning("Backfill de gêneros falhou para AppID %s: %s", game.app_id, type(exc).__name__)
    if games:
        log.info("Backfill de gêneros: %s jogos consultados, %s com gêneros oficiais encontrados.", len(games), updated)
    return updated


POST_SNAPSHOT_TAG_ENRICHMENT_LIMIT = 10
GENRE_BACKFILL_MIN_REMAINING_SECONDS = 30.0


async def _enrich_metadata_after_snapshot(steam, app_ids, tag_limit=POST_SNAPSHOT_TAG_ENRICHMENT_LIMIT):
    """Enrich a small metadata batch only after the dashboard snapshot is committed."""
    unique_ids = list(dict.fromkeys(int(app_id) for app_id in app_ids))[:tag_limit]
    if not unique_ids:
        return {"tags_checked": 0, "genres_checked": 0}

    tags_checked = 0
    itad_checked = 0
    genres_checked = 0
    async with SessionLocal() as session:
        for app_id in unique_ids:
            try:
                await _enrich_popular_tags(session, steam, {"app_id": app_id})
                tags_checked += 1
            except Exception as exc:
                log.warning(
                    "Enriquecimento secundário de tags falhou para AppID %s: %s",
                    app_id, type(exc).__name__,
                )

        try:
            itad_checked = await _backfill_itad_tags(session, steam, limit=10)
        except Exception:
            log.exception("Backfill ITAD falhou após atualização do snapshot.")

        budget = getattr(steam, "_appdetails_budget", None)
        remaining = getattr(budget, "remaining_seconds", None) if budget is not None else None
        if remaining is None or remaining >= GENRE_BACKFILL_MIN_REMAINING_SECONDS:
            try:
                genres_checked = await _backfill_missing_genres(session, steam, limit=10)
            except Exception:
                log.exception("Backfill secundário de gêneros falhou após atualização do snapshot.")
        else:
            log.info(
                "Backfill de gêneros adiado: apenas %.1fs restantes no orçamento AppDetails.",
                remaining,
            )
        await session.commit()

    log.info(
        "Enriquecimento secundário concluído após snapshot: tags Steam=%s, consultas ITAD=%s, gêneros=%s.",
        tags_checked, itad_checked, genres_checked,
    )
    return {"tags_checked": tags_checked, "itad_checked": itad_checked, "genres_checked": genres_checked}


DAILY_MAINTENANCE_TIMEZONE = ZoneInfo("America/Sao_Paulo")
DAILY_CLEANUP_KEY = "daily_cleanup_date"


async def run_daily_cleanup():
    """Prunes historical observations daily while preserving the last valid snapshots."""
    local_today = datetime.now(DAILY_MAINTENANCE_TIMEZONE).date().isoformat()
    cutoff = utcnow() - timedelta(days=30)
    async with SessionLocal() as session:
        state = await session.get(MaintenanceState, DAILY_CLEANUP_KEY, with_for_update=True)
        if state is not None and state.value == local_today:
            return {"skipped": True, "date": local_today}

        # O advisory lock do scanner serializa esta rotina entre instâncias.
        await session.execute(delete(Offer))
        await session.execute(delete(PriceObservation))
        # Current snapshots are deliberately retained here. They are replaced
        # transactionally only after a complete Steam collection succeeds.
        await session.execute(
            delete(OperationalEvent).where(OperationalEvent.created_at < cutoff)
        )

        # A fila é durável: nunca remover itens pendentes. Retém entregues por
        # 30 dias e dead-letter por 90 dias; as tentativas/estado são removidos
        # pelo ON DELETE CASCADE das respectivas chaves estrangeiras.
        sent_cutoff = utcnow() - timedelta(days=30)
        dead_cutoff = utcnow() - timedelta(days=90)
        pruned_outbox = await session.execute(
            delete(DiscordOutbox).where(or_(
                and_(
                    DiscordOutbox.status == "sent",
                    DiscordOutbox.sent_at.is_not(None),
                    DiscordOutbox.sent_at < sent_cutoff,
                ),
                and_(
                    DiscordOutbox.status == "dead",
                    DiscordOutbox.created_at < dead_cutoff,
                ),
            ))
        )
        pruned_outbox_count = max(0, pruned_outbox.rowcount or 0)

        if state is None:
            session.add(MaintenanceState(key=DAILY_CLEANUP_KEY, value=local_today))
        else:
            state.value = local_today
        await session.commit()
        log.info(
            "Limpeza diária concluída (%s): observações históricas limpas; snapshots atuais preservados; eventos >30 dias e %s itens terminais da outbox removidos.",
            local_today, pruned_outbox_count,
        )
        return {"skipped": False, "date": local_today}


async def _scan_once_unlocked():
    steam = SteamClient()
    try:
        items = {}
        sources_ok = 0
        try:
            for x in await steam.featured_specials():
                items[x["app_id"]] = x
            sources_ok += 1
        except Exception:
            log.exception("Falha na vitrine de ofertas")
            await record_operational_event("steam", "featured_specials_failed", "A vitrine de ofertas da Steam falhou.", "warning")
        try:
            paginated_items = await steam.paginated_specials()
            for x in paginated_items:
                items[x["app_id"]] = x
            if steam.last_crawl_complete:
                sources_ok += 1
            else:
                log.warning("Crawler Steam trouxe resultados parciais; preservando o snapshot anterior.")
                await record_operational_event(
                    "steam", "paginated_specials_partial",
                    f"Busca paginada parcial: {len(paginated_items)} jogos encontrados; snapshot anterior preservado.",
                    "warning",
                )
        except Exception:
            log.exception("Falha na busca paginada")
            await record_operational_event("steam", "paginated_specials_failed", "A busca paginada de promoções da Steam falhou.", "warning")

        free_items = []
        free_source_ok = False
        try:
            free_items = await steam.free_promotions()
            free_source_ok = getattr(steam, "last_free_promotions_complete", True)
            if not free_source_ok:
                await record_operational_event(
                    "steam", "free_promotions_partial",
                    "A validação de ofertas gratuitas foi interrompida pelo orçamento ou bloqueio; snapshot anterior preservado.",
                    "warning",
                )
        except Exception:
            log.exception("Falha na detecção de jogos temporariamente gratuitos")
            await record_operational_event("steam", "free_promotions_failed", "A detecção de ofertas gratuitas da Steam falhou.", "warning")

        sent = 0
        metadata_app_ids = []
        async with SessionLocal() as session:
            # Cada servidor que iniciou o serviço recebe automaticamente todas
            # as ofertas encontradas. Não há filtros nem cadastro de jogos.
            guild_configs = (await session.execute(select(GuildConfig).where(
                GuildConfig.notifications_enabled.is_(True)
            ))).scalars().all()

            # Só substitui o snapshot se as duas fontes responderam. Uma falha
            # parcial da Steam não deve apagar promoções válidas do painel.
            if sources_ok == 2:
                await session.execute(delete(CurrentPromotion))

            previous_free = {}
            if free_source_ok:
                previous_rows = (await session.execute(
                    select(CurrentFreePromotion.app_id, CurrentFreePromotion.kind)
                )).all()
                previous_free = {int(app_id): kind for app_id, kind in previous_rows}
                await session.execute(delete(CurrentFreePromotion))

            for item in items.values():
                # Cria/atualiza o Game antes de enriquecer: assim _enrich_popular_tags
                # consegue persistir tags e status também para jogos recém-descobertos.
                _, is_low = await save_offer(session, item)
                metadata_app_ids.append(item["app_id"])
                if sources_ok == 2:
                    session.add(CurrentPromotion(
                        app_id=item["app_id"], original_cents=item["original_cents"],
                        final_cents=item["final_cents"], discount_percent=item["discount_percent"],
                        is_free=item["is_free"], observed_at=utcnow(),
                    ))
                # Ofertas temporariamente gratuitas são notificadas pela categoria
                # própria abaixo, evitando um alerta duplicado de desconto.
                if not (item.get("is_free") and item.get("original_cents", 0) > 0):
                    for config in guild_configs:
                        await enqueue_guild_promotion(
                            session, config, item,
                            is_low and settings.historical_low_alerts,
                        )
                await session.flush()

            if free_source_ok:
                for item in free_items:
                    game = await session.get(Game, item["app_id"])
                    if game is None:
                        import json
                        game = Game(app_id=item["app_id"], name=item["name"],
                                    header_image=item["header_image"], store_url=item["store_url"],
                                    categories=json.dumps(item.get("categories") or [], ensure_ascii=False),
                                    popular_tags="[]", popular_tags_checked_at=None,
                                    popular_tags_status="unknown",
                                    genres=json.dumps(item.get("genres") or [], ensure_ascii=False),
                                    genres_checked_at=utcnow() if item.get("metadata_checked") else None)
                        session.add(game)
                        await session.flush()
                    # O enriquecimento de tags é adiado até depois do commit do snapshot.
                    metadata_app_ids.append(item["app_id"])
                    game = await session.get(Game, item["app_id"])
                    if game is not None:
                        game.name = item["name"]
                        game.header_image = item["header_image"]
                        game.store_url = item["store_url"]
                        import json
                        # Do not erase categories already stored for this game.
                        categories = item.get("categories") or []
                        if categories:
                            game.categories = json.dumps(categories, ensure_ascii=False)
                        if item.get("popular_tags"):
                            game.popular_tags = json.dumps(item["popular_tags"], ensure_ascii=False)
                            game.popular_tags_checked_at = utcnow()
                            game.popular_tags_status = "found"
                        if item.get("genres"):
                            game.genres = json.dumps(item["genres"], ensure_ascii=False)
                        if item.get("metadata_checked"):
                            game.genres_checked_at = utcnow()
                    observed_at = utcnow()
                    session.add(CurrentFreePromotion(
                        app_id=item["app_id"], kind=item["kind"],
                        original_cents=item.get("original_cents", 0), ends_at=item.get("ends_at"), observed_at=observed_at,
                    ))
                    # Notifica somente quando a oferta aparece (ou muda de tipo),
                    # não em todos os ciclos enquanto continuar ativa.
                    if previous_free.get(item["app_id"]) != item["kind"]:
                        item["event_key"] = int(observed_at.timestamp())
                        for config in guild_configs:
                            await enqueue_guild_free_promotion(session, config, item)
                    await session.flush()

            # Confirma preços/ofertas antes de qualquer chamada externa de metadados.
            await session.commit()

        # Tags e gêneros são enriquecimento secundário: nunca devem atrasar a
        # publicação do snapshot que alimenta o dashboard.
        try:
            await _enrich_metadata_after_snapshot(steam, metadata_app_ids)
        except Exception:
            log.exception("Enriquecimento secundário falhou; snapshot principal já foi confirmado.")

        # A intenção de entrega já está persistida. Falhas ficam pendentes
        # para uma tentativa posterior, sem reverter o ciclo de preços.
        sent += await deliver_pending_outbox()
        log.info("Ciclo: %s ofertas encontradas, %s mensagens entregues para canais configurados", len(items), sent)
        await record_operational_event("scanner", "cycle_completed", f"Ciclo concluído: {len(items)} ofertas encontradas e {sent} mensagens enviadas.")
        return {"found": len(items), "sent": sent}
    finally:
        budget = getattr(steam, "_appdetails_budget", None)
        if budget is not None:
            log.info(
                "Scanner AppDetails resumo: chamadas=%s janela_atual=%s eventos_429=%s bloqueios_403=%s duracao=%0.1fs restante=%0.1fs.",
                budget.total_requests, budget.requests_in_window,
                budget.rate_limit_events, budget.forbidden_events,
                budget.elapsed_seconds, budget.remaining_seconds,
            )
        log.info(
            "Scanner AppDetails tráfego: chamadas_individuais=%s chamadas_batch=%s "
            "appids_batch=%s fallbacks_individuais=%s.",
            getattr(steam, "_appdetails_individual_requests", 0),
            getattr(steam, "_appdetails_batch_requests", 0),
            getattr(steam, "_appdetails_batch_appids", 0),
            getattr(steam, "_appdetails_batch_fallbacks", 0),
        )
        await steam.close()


# PostgreSQL session-level advisory lock: serializa o scanner entre processos/replicas.
# A conexão é dedicada ao lock e sempre descartada ao final do ciclo.
_SCANNER_ADVISORY_LOCK_KEY = 73190420261210

_SCANNER_LOCK_OWNER_SQL = text("""
    SELECT
        activity.pid,
        activity.application_name,
        activity.backend_start,
        activity.state,
        activity.xact_start,
        activity.query_start,
        activity.wait_event_type,
        activity.wait_event,
        left(activity.query, 300) AS query
    FROM pg_locks AS locks
    JOIN pg_stat_activity AS activity ON activity.pid = locks.pid
    WHERE locks.locktype = 'advisory'
      AND locks.granted
      AND locks.classid = ((:lock_key >> 32) & 4294967295)::oid
      AND locks.objid = (:lock_key & 4294967295)::oid
      AND locks.objsubid = 1
      AND activity.pid <> pg_backend_pid()
    ORDER BY activity.backend_start
    LIMIT 5
""").bindparams(bindparam("lock_key", type_=BigInteger()))


async def _log_scanner_lock_owner():
    """Registra quem mantém o advisory lock quando outra instância não consegue adquiri-lo."""
    try:
        async with engine.connect() as diagnostic_connection:
            owners = (await diagnostic_connection.execute(
                _SCANNER_LOCK_OWNER_SQL,
                {"lock_key": _SCANNER_ADVISORY_LOCK_KEY},
            )).mappings().all()
        if owners:
            for owner in owners:
                log.warning(
                    "Scanner lock ocupado: pid=%s application_name=%r backend_start=%s "
                    "state=%s xact_start=%s query_start=%s wait_event=%s/%s query=%r",
                    owner["pid"], owner["application_name"], owner["backend_start"],
                    owner["state"], owner["xact_start"], owner["query_start"],
                    owner["wait_event_type"], owner["wait_event"], owner["query"],
                )
        else:
            log.error(
                "Scanner lock reportado como ocupado, mas nenhum proprietário correspondente "
                "foi encontrado em pg_locks (possível encerramento/alternância durante o diagnóstico)."
            )
    except Exception:
        log.exception("Falha ao identificar o proprietário atual do scanner lock.")


async def scan_once():
    if engine.dialect.name != "postgresql":
        return await _scan_once_unlocked()

    async with engine.connect() as lock_connection:
        lock_started = time.monotonic()
        try:
            # Facilita correlacionar o backend do PostgreSQL com o deploy/replica no Railway.
            import os
            deployment_id = os.getenv("RAILWAY_DEPLOYMENT_ID", "unknown")
            replica_id = os.getenv("RAILWAY_REPLICA_ID", "unknown")
            application_name = f"steam-scanner:{deployment_id}:{replica_id}"[:63]
            await lock_connection.execute(
                text("SELECT set_config('application_name', :application_name, false)"),
                {"application_name": application_name},
            )
            backend_pid = await lock_connection.scalar(text("SELECT pg_backend_pid()"))
            acquired = await lock_connection.scalar(
                text("SELECT pg_try_advisory_lock(:lock_key)"),
                {"lock_key": _SCANNER_ADVISORY_LOCK_KEY},
            )
            await lock_connection.commit()
        except BaseException:
            # Se a aquisição teve resultado incerto (ex.: cancelamento ou queda
            # durante o commit), não reutilize esta sessão pelo pool.
            try:
                await lock_connection.invalidate()
            except Exception:
                log.exception("Falha ao descartar conexão após erro na aquisição do lock.")
            raise

        if not acquired:
            log.info(
                "Ciclo ignorado: scanner lock ocupado; esta instância não iniciou o ciclo "
                "(deployment=%s replica=%s).",
                deployment_id, replica_id,
            )
            await _log_scanner_lock_owner()
            return {"found": 0, "sent": 0, "skipped": "scanner_lock_held"}

        log.info(
            "Scanner lock adquirido (deployment=%s replica=%s pid=%s).",
            deployment_id, replica_id, backend_pid,
        )
        try:
            await run_daily_cleanup()
            return await _scan_once_unlocked()
        finally:
            try:
                unlocked = await lock_connection.scalar(
                    text("SELECT pg_advisory_unlock(:lock_key)"),
                    {"lock_key": _SCANNER_ADVISORY_LOCK_KEY},
                )
                await lock_connection.commit()
                if unlocked:
                    log.info(
                        "Scanner lock liberado explicitamente após %.1f s "
                        "(deployment=%s replica=%s).",
                        time.monotonic() - lock_started, deployment_id, replica_id,
                    )
                else:
                    log.error(
                        "PostgreSQL informou que o scanner lock não estava nesta sessão ao liberar "
                        "(deployment=%s replica=%s).",
                        deployment_id, replica_id,
                    )
            except Exception:
                log.exception(
                    "Não foi possível liberar explicitamente o scanner lock "
                    "(deployment=%s replica=%s); a conexão será descartada.",
                    deployment_id, replica_id,
                )
            finally:
                # Mesmo que o unlock falhe ou o ciclo seja cancelado, a sessão
                # física não pode voltar ao pool mantendo o advisory lock.
                try:
                    await lock_connection.invalidate()
                except Exception:
                    log.exception(
                        "Não foi possível invalidar a conexão que manteve o scanner lock "
                        "(deployment=%s replica=%s).",
                        deployment_id, replica_id,
                    )

async def scanner_loop():
    try:
        while True:
            scan_started()
            await record_operational_event("scanner", "cycle_started", "O scanner iniciou um novo ciclo.")
            cycle_started = time.monotonic()
            try:
                result = await scan_once()
                if isinstance(result, dict) and result.get("skipped") == "scanner_lock_held":
                    scan_skipped(time.monotonic() - cycle_started)
                    retry_delay = random.uniform(30.0, 60.0)
                    log.info(
                        "Scanner aguardando %.1fs antes de tentar novamente após lock ocupado.",
                        retry_delay,
                    )
                    await asyncio.sleep(retry_delay)
                    continue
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

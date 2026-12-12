import asyncio
import logging
import re
import random
import httpx
from app.config import settings
from app.steam_rate_limit import (
    AppDetailsBudgetExceeded, AppDetailsRequestBudget, SteamAppDetailsBlocked,
)

BASE = "https://store.steampowered.com"
log = logging.getLogger(__name__)
APPDETAILS_MIN_INTERVAL_SECONDS = 2.0  # default conservador; configurável por ambiente
MAX_CRAWL_APPDETAILS_REQUESTS = 300  # teto legado de segurança durante a transição

class SteamClient:
    def __init__(self):
        self.last_crawl_complete = True
        self.last_crawl_budget_exhausted = False
        self._popular_tags_cache = {}
        self._itad_tags_cache = {}
        self._popular_tags_status = {}
        self._steamspy_lock = asyncio.Lock()
        self._steamspy_last_request = 0.0
        self._appdetails_budget = AppDetailsRequestBudget(
            max_requests=settings.appdetails_requests_per_window,
            window_seconds=settings.appdetails_window_seconds,
            min_interval_seconds=settings.appdetails_min_interval_seconds,
            cycle_timeout_seconds=settings.appdetails_cycle_timeout_seconds,
        )
        self._crawl_appdetails_requests = 0
        self._appdetails_batch_requests = 0
        self._appdetails_batch_appids = 0
        self._appdetails_individual_requests = 0
        self._appdetails_batch_fallbacks = 0
        self._appdetails_payload_cache = {}
        self.client = httpx.AsyncClient(
            timeout=settings.http_timeout_seconds,
            headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "Referer": "https://store.steampowered.com/specials/",
                "X-Requested-With": "XMLHttpRequest",
            },
            follow_redirects=True,
        )

    async def close(self):
        await self.client.aclose()

    async def _steamspy_popular_tags(self, app_id, limit=10):
        """Fallback de tags comunitárias via SteamSpy, respeitando 1 req/s."""
        async with self._steamspy_lock:
            wait = 1.05 - (asyncio.get_running_loop().time() - self._steamspy_last_request)
            if wait > 0:
                await asyncio.sleep(wait)
            self._steamspy_last_request = asyncio.get_running_loop().time()
            response = await self.client.get("https://steamspy.com/api.php", params={
                "request": "appdetails", "appid": app_id,
            })
            try:
                response.raise_for_status()
            except httpx.HTTPStatusError:
                log.warning(
                    "SteamSpy respondeu HTTP %s para marcadores do AppID %s.",
                    response.status_code, app_id,
                )
                raise
        payload = response.json()
        raw_tags = payload.get("tags") if isinstance(payload, dict) else None
        if not isinstance(raw_tags, dict):
            log.info(
                "SteamSpy respondeu sem dicionário de tags para AppID %s (payload=%s).",
                app_id, type(payload).__name__,
            )
            return []
        ranked = sorted(
            (
                (str(name).strip(), int(votes or 0))
                for name, votes in raw_tags.items()
                if str(name).strip()
            ),
            key=lambda pair: (-pair[1], pair[0].casefold()),
        )
        return [name for name, _votes in ranked[:limit]]

    async def popular_tags(self, app_id, limit=10):
        """Obtém tags da Steam; usa SteamSpy por AppID se a página bloquear/omitir tags."""
        app_id = int(app_id)
        if app_id in self._popular_tags_cache:
            return list(self._popular_tags_cache[app_id])

        tags = []
        page_status = "empty"
        try:
            response = await self.client.get(f"{BASE}/app/{app_id}/", params={
                "cc": settings.steam_country, "l": settings.steam_language,
            })
            response.raise_for_status()
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(response.text, "html.parser")
            for node in soup.select("a.app_tag"):
                label = " ".join(node.get_text(" ", strip=True).split())
                if not label or label == "+" or label.startswith("+"):
                    continue
                if label not in tags:
                    tags.append(label)
                if len(tags) >= limit:
                    break
            if tags:
                self._popular_tags_status[app_id] = "found"
                log.info("Steam forneceu %s marcadores para AppID %s.", len(tags), app_id)
        except Exception as exc:
            page_status = "error"
            status_code = (
                exc.response.status_code
                if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None
                else None
            )
            log.warning(
                "Página Steam falhou para marcadores do AppID %s (tipo=%s, HTTP=%s); tentando SteamSpy.",
                app_id, type(exc).__name__, status_code,
            )

        if not tags:
            try:
                tags = await self._steamspy_popular_tags(app_id, limit)
                if tags:
                    self._popular_tags_status[app_id] = "found"
                    log.info("SteamSpy forneceu %s marcadores para AppID %s.", len(tags), app_id)
                else:
                    self._popular_tags_status[app_id] = "empty"
                    log.info(
                        "Nenhum marcador disponível para AppID %s: SteamSpy respondeu sem tags utilizáveis (página Steam=%s).",
                        app_id, page_status,
                    )
            except Exception as exc:
                self._popular_tags_status[app_id] = "error"
                status_code = (
                    exc.response.status_code
                    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None
                    else None
                )
                log.warning(
                    "Falha ao obter marcadores do AppID %s: SteamSpy tipo=%s, HTTP=%s; nova tentativa em 1 hora.",
                    app_id, type(exc).__name__, status_code,
                )

        self._popular_tags_cache[app_id] = tags
        return list(tags)

    def normalize(self, item):
        try:
            app_id = int(item.get("id") or item.get("appid"))
            name = item.get("name") or item.get("title")
            if not name:
                return None
            price = item.get("final_price")
            original = item.get("original_price")
            discount = int(item.get("discount_percent") or 0)
            # Search result formats can vary; support nested price structures.
            if isinstance(item.get("price"), dict):
                price = item["price"].get("final", price)
                original = item["price"].get("initial", original)
            if price is None:
                return None
            price = int(price)
            original = int(original if original is not None else price)
            if original > 0 and price < original and discount == 0:
                discount = round((original - price) * 100 / original)
            return {
                "app_id": app_id, "name": str(name), "final_cents": price,
                "original_cents": original, "discount_percent": discount,
                "is_free": price == 0,
                "header_image": item.get("large_capsule") or item.get("header_image") or item.get("tiny_image") or f"https://cdn.akamai.steamstatic.com/steam/apps/{app_id}/header.jpg",
                "store_url": f"https://store.steampowered.com/app/{app_id}/",
                "categories": [str(x.get("description", "")).strip() for x in item.get("categories", []) if isinstance(x, dict) and x.get("description")],
                "genres": [str(x.get("description", "")).strip() for x in item.get("genres", []) if isinstance(x, dict) and x.get("description")],
                "metadata_checked": bool(item.get("metadata_checked", False)),
            }
        except (TypeError, ValueError):
            return None

    async def featured_specials(self):
        r = await self.client.get(f"{BASE}/api/featuredcategories/", params={"cc": settings.steam_country, "l": settings.steam_language})
        r.raise_for_status()
        data = r.json()
        return [x for item in data.get("specials", {}).get("items", []) if (x := self.normalize(item))]

    async def specials_page_batches(self):
        """Coleta /specials; usa lotes de preço quando habilitados, com fallback seguro."""
        import re
        from bs4 import BeautifulSoup

        response = await self.client.get(f"{BASE}/specials/", params={
            "recnextbatch": 3,
            "snr": "1_4_4_",
            "cc": settings.steam_country.upper(),
            "l": settings.steam_language,
        })
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        anchors = soup.select('a[href*="/app/"]')
        if not anchors:
            raise ValueError("A página /specials da Steam não retornou cards de jogos")

        found = {}
        self.specials_checked_app_ids = set()
        self._crawl_appdetails_requests = 0
        candidates = []
        self.last_crawl_budget_reason = None
        failed_details = 0
        budget_exhausted = False

        for anchor in anchors:
            match = re.search(r"/app/(\d+)", anchor.get("href", ""))
            if not match:
                continue
            app_id = int(match.group(1))
            if app_id in self.specials_checked_app_ids:
                continue
            sale_node = anchor.select_one(
                "[aria-label*='desconto'], [aria-label*='discount'], "
                "[class*='StoreSalePriceWidgetContainer']"
            )
            if not sale_node:
                continue
            self.specials_checked_app_ids.add(app_id)
            candidates.append({
                "app_id": app_id,
                "name": anchor.select_one("img").get("alt") if anchor.select_one("img") else None,
                "tiny_image": anchor.select_one("img").get("src") if anchor.select_one("img") else None,
            })

        use_batches = settings.appdetails_batch_prices_enabled and len(candidates) > 1
        batch_size = settings.appdetails_batch_size if use_batches else 1
        for offset in range(0, len(candidates), batch_size):
            chunk = candidates[offset:offset + batch_size]
            if self._crawl_appdetails_requests >= MAX_CRAWL_APPDETAILS_REQUESTS:
                budget_exhausted = True
                self.last_crawl_budget_reason = "legacy_request_cap"
                break
            try:
                if use_batches and len(chunk) > 1:
                    deals = await self.appdetails_price_batch(chunk)
                    if getattr(self, "last_batch_failures", 0):
                        failed_details += int(self.last_batch_failures)
                else:
                    deals = [await self.app_details(chunk[0]["app_id"])]
            except AppDetailsBudgetExceeded:
                budget_exhausted = True
                self.last_crawl_budget_reason = (
                    self._appdetails_budget.exhaustion_reason or "unknown_budget_exhaustion"
                )
                break
            except SteamAppDetailsBlocked:
                self.last_crawl_blocked = True
                failed_details += len(chunk)
                break
            except (httpx.HTTPError, ValueError, TypeError) as exc:
                failed_details += len(chunk)
                log.warning(
                    "Steam AppDetails falhou para %s: %s",
                    [item["app_id"] for item in chunk], type(exc).__name__,
                )
                continue

            for deal in deals:
                if deal and deal["discount_percent"] > 0 and deal["original_cents"] > deal["final_cents"]:
                    found[deal["app_id"]] = deal

        self.last_crawl_budget_exhausted = budget_exhausted
        if budget_exhausted:
            log.warning("Crawler Steam: orçamento AppDetails esgotado na página /specials.")
        if not candidates:
            raise ValueError("A página /specials não apresentou cards com desconto reconhecíveis")

        complete = failed_details == 0 and not budget_exhausted and not getattr(self, "last_crawl_blocked", False)
        log.info(
            "Página Steam /specials: %s cards com desconto, %s ofertas BRL válidas, "
            "%s falhas de detalhes; modo=%s, lotes=%s",
            len(candidates), len(found), failed_details,
            "batch" if use_batches else "individual",
            getattr(self, "_crawl_appdetails_requests", 0),
        )
        return list(found.values()), complete

    async def paginated_specials(self):
        """Varre a busca pública de promoções em várias ordenações para ampliar a cobertura.

        Cada ordenação expõe uma janela diferente do catálogo de descontos. Os
        resultados são consolidados por AppID; falha em uma ordenação não apaga
        os resultados válidos das demais.
        """
        found = {}
        specials_page_complete = False
        self._crawl_appdetails_requests = 0
        self._appdetails_batch_requests = 0
        self._appdetails_batch_appids = 0
        self._appdetails_individual_requests = 0
        self._appdetails_batch_fallbacks = 0
        if not hasattr(self, "_appdetails_budget"):
            self._appdetails_budget = AppDetailsRequestBudget(
                max_requests=settings.appdetails_requests_per_window,
                window_seconds=settings.appdetails_window_seconds,
                min_interval_seconds=settings.appdetails_min_interval_seconds,
                cycle_timeout_seconds=settings.appdetails_cycle_timeout_seconds,
            )
        self._appdetails_budget.reset_cycle()
        self._appdetails_payload_cache = {}
        self.last_crawl_budget_exhausted = False
        self.last_crawl_budget_reason = None
        self.last_crawl_blocked = False
        self.specials_checked_app_ids = set()
        try:
            page_items, specials_page_complete = await self.specials_page_batches()
            for item in page_items:
                found[item["app_id"]] = item
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            log.warning("Hub /specials indisponível; usando busca complementar: %s", type(exc).__name__)

        sort_orders = (
            None,           # relevância padrão da Steam
            "Price_ASC",    # menor preço primeiro
            "Price_DESC",   # maior preço primeiro
            "Reviews_DESC", # mais avaliados primeiro
            "Released_DESC",# lançamentos mais recentes primeiro
        )
        successful_sweeps = 0
        failed_sweeps = 0
        budget_exhausted = (
            self._crawl_appdetails_requests >= MAX_CRAWL_APPDETAILS_REQUESTS
            or self.last_crawl_budget_exhausted
        )

        for sort_by in sort_orders:
            if budget_exhausted or self.last_crawl_blocked:
                break
            sweep_name = sort_by or "Relevance"
            sweep_ok = False
            sweep_complete = True
            sweep_found = 0
            for page in range(settings.max_scan_pages):
                params = {
                    "query": "",
                    "start": page * settings.page_size,
                    "count": settings.page_size,
                    "specials": 1,
                    "category1": 998,  # somente jogos; exclui DLC/software/hardware
                    "json": 1,
                    "cc": settings.steam_country,
                    "l": settings.steam_language,
                }
                if sort_by:
                    params["sort_by"] = sort_by

                try:
                    response = await self.client.get(f"{BASE}/search/results/", params=params)
                    response.raise_for_status()
                    payload = response.json()
                    items = payload.get("items") or []
                    if not isinstance(items, list):
                        raise ValueError("Formato inesperado na lista de promoções da Steam")
                    sweep_ok = True
                    if not items:
                        break

                    page_count = 0
                    checked_ids = getattr(self, "specials_checked_app_ids", set())
                    candidates = []
                    for item in items:
                        raw_id = item.get("id") or item.get("appid")
                        if not raw_id:
                            logo = str(item.get("logo") or "")
                            match = re.search(r"/apps/(\d+)/", logo)
                            raw_id = match.group(1) if match else None
                        try:
                            app_id = int(raw_id) if raw_id else None
                        except (TypeError, ValueError):
                            app_id = None
                        if not app_id or app_id in checked_ids:
                            continue
                        checked_ids.add(app_id)
                        candidates.append({
                            "app_id": app_id,
                            "name": item.get("name") or item.get("title"),
                            "logo": item.get("logo"),
                            "tiny_image": item.get("tiny_image"),
                        })

                    use_batches = settings.appdetails_batch_prices_enabled and len(candidates) > 1
                    batch_size = settings.appdetails_batch_size if use_batches else 1
                    for offset in range(0, len(candidates), batch_size):
                        chunk = candidates[offset:offset + batch_size]
                        if self._crawl_appdetails_requests >= MAX_CRAWL_APPDETAILS_REQUESTS:
                            budget_exhausted = True
                            self.last_crawl_budget_reason = "legacy_request_cap"
                            sweep_complete = False
                            break
                        try:
                            if use_batches and len(chunk) > 1:
                                deals = await self.appdetails_price_batch(chunk)
                                if getattr(self, "last_batch_failures", 0):
                                    sweep_complete = False
                            else:
                                deals = [await self.app_details(chunk[0]["app_id"])]
                        except AppDetailsBudgetExceeded:
                            budget_exhausted = True
                            self.last_crawl_budget_reason = (
                                self._appdetails_budget.exhaustion_reason or "unknown_budget_exhaustion"
                            )
                            sweep_complete = False
                            break
                        except SteamAppDetailsBlocked:
                            self.last_crawl_blocked = True
                            sweep_complete = False
                            break
                        except (httpx.HTTPError, ValueError, TypeError) as exc:
                            sweep_complete = False
                            log.warning("AppDetails complementar falhou para lote %s: %s", [x["app_id"] for x in chunk], type(exc).__name__)
                            continue

                        for normalized in deals:
                            if not normalized or normalized["discount_percent"] <= 0 or normalized["original_cents"] <= normalized["final_cents"]:
                                continue
                            app_id = normalized["app_id"]
                            previous = found.get(app_id)
                            if previous is None or (
                                normalized["discount_percent"], -normalized["final_cents"]
                            ) > (
                                previous["discount_percent"], -previous["final_cents"]
                            ):
                                found[app_id] = normalized
                            page_count += 1
                        if self.last_crawl_blocked or budget_exhausted:
                            break

                    if self.last_crawl_blocked or budget_exhausted:
                        break

                    total = int(payload.get("total", payload.get("total_count", 0)) or 0)
                    if total and (page + 1) * settings.page_size >= total:
                        break
                    if len(items) < settings.page_size:
                        break
                    if self._crawl_appdetails_requests >= MAX_CRAWL_APPDETAILS_REQUESTS:
                        budget_exhausted = True
                        self.last_crawl_budget_reason = "legacy_request_cap"
                    if budget_exhausted:
                        break
                    await asyncio.sleep(settings.request_delay_seconds)
                except (httpx.HTTPError, ValueError, TypeError) as exc:
                    sweep_complete = False
                    log.warning(
                        "Crawler Steam: ordenação %s interrompida na página %s: %s",
                        sweep_name, page + 1, type(exc).__name__,
                    )
                    break

            if sweep_ok and sweep_complete:
                successful_sweeps += 1
                sweep_status = "completa"
            elif budget_exhausted:
                sweep_status = "parcial: orçamento esgotado"
            else:
                failed_sweeps += 1
                sweep_status = "parcial: falha técnica"
            log.info(
                "Crawler Steam: ordenação %s terminou com %s ofertas válidas (%s)",
                sweep_name, sweep_found, sweep_status,
            )
            if budget_exhausted or self.last_crawl_blocked:
                log.warning(
                    "Crawler Steam: encerrando varreduras complementares (orçamento esgotado=%s, acesso bloqueado=%s).",
                    budget_exhausted, self.last_crawl_blocked,
                )
                break

        # Esgotar o orçamento é um encerramento controlado, não uma falha
        # de transporte. Preserve os resultados já validados mesmo quando a
        # primeira ordenação é interrompida antes de completar uma varredura.
        if successful_sweeps == 0 and not budget_exhausted and not self.last_crawl_blocked:
            raise RuntimeError("Todas as varreduras paginadas de promoções da Steam falharam")

        # A cobertura mínima é atingida quando /specials foi validada por
        # completo OU quando pelo menos três varreduras complementares terminaram.
        # O orçamento limita apenas a expansão complementar: não deve invalidar
        # uma fonte primária que já atingiu, sozinha, a cobertura mínima.
        self.last_crawl_budget_exhausted = budget_exhausted
        self.last_crawl_complete = specials_page_complete or successful_sweeps >= 3
        if budget_exhausted:
            reason = self.last_crawl_budget_reason or "unknown_budget_exhaustion"
            reason_labels = {
                "cycle_timeout": "prazo máximo do ciclo",
                "legacy_request_cap": "teto adicional de segurança por quantidade de chamadas",
            }
            reason_label = reason_labels.get(reason, reason)
            blocker = getattr(self._appdetails_budget, "exhaustion_blocker", None)
            log.warning(
                "Crawler Steam: orçamento AppDetails encerrado por %s (detalhe=%s); "
                "varreduras complementares restantes não executadas.",
                reason_label, blocker or "n/a",
            )
        if failed_sweeps:
            log.warning(
                "Crawler Steam: %s ordenações tiveram falha técnica; "
                "snapshot depende da cobertura mínima.",
                failed_sweeps,
            )
        if self.last_crawl_complete:
            log.info(
                "Crawler Steam: cobertura mínima atingida (%s).",
                "página /specials completa" if specials_page_complete else "três ordenações completas",
            )
        else:
            log.warning("Crawler Steam: cobertura mínima não atingida; snapshot anterior preservado.")
        log.info(
            "Crawler Steam: %s ordenações concluídas, %s jogos únicos encontrados",
            successful_sweeps, len(found),
        )
        log.info(
            "Steam AppDetails: chamadas=%s janela_atual=%s eventos_429=%s bloqueios_403=%s "
            "duracao=%.1fs espera_total=%.1fs (janela=%.1fs intervalo=%.1fs cooldown=%.1fs) "
            "motivo=%s bloqueio=%s.",
            self._appdetails_budget.total_requests,
            self._appdetails_budget.requests_in_window,
            self._appdetails_budget.rate_limit_events,
            self._appdetails_budget.forbidden_events,
            self._appdetails_budget.elapsed_seconds,
            self._appdetails_budget.total_wait_seconds,
            self._appdetails_budget.window_wait_seconds,
            self._appdetails_budget.interval_wait_seconds,
            self._appdetails_budget.cooldown_wait_seconds,
            self.last_crawl_budget_reason or "none",
            self._appdetails_budget.exhaustion_blocker or "none",
        )
        return list(found.values())

    async def _appdetails_payload(self, app_id):
        """Serialize AppDetails calls through the shared process-wide budget."""
        if not hasattr(self, "_appdetails_budget"):
            self._appdetails_budget = AppDetailsRequestBudget(
                max_requests=settings.appdetails_requests_per_window,
                window_seconds=settings.appdetails_window_seconds,
                min_interval_seconds=settings.appdetails_min_interval_seconds,
                cycle_timeout_seconds=settings.appdetails_cycle_timeout_seconds,
            )
        cache = getattr(self, "_appdetails_payload_cache", None)
        if cache is None:
            cache = self._appdetails_payload_cache = {}
        app_id = int(app_id)
        if app_id in cache:
            return cache[app_id]
        async with self._appdetails_budget.inflight_lock:
            if app_id in cache:
                return cache[app_id]
            payload = await self._request_appdetails_payload(app_id)
            cache[app_id] = payload
            return payload

    async def _request_appdetails_payload(self, app_id):
        retries = 0
        timeout_retries = 0
        while True:
            await self._appdetails_budget.acquire()
            self._crawl_appdetails_requests = getattr(self, "_crawl_appdetails_requests", 0) + 1
            self._appdetails_individual_requests = getattr(self, "_appdetails_individual_requests", 0) + 1
            try:
                response = await self.client.get(f"{BASE}/api/appdetails", params={
                    "appids": app_id,
                    "cc": settings.steam_country,
                    "l": settings.steam_language,
                })
                response.raise_for_status()
                return response.json()
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code if exc.response is not None else 0
                if status == 429:
                    retry_after = 60.0
                    raw_retry_after = exc.response.headers.get("Retry-After") if exc.response is not None else None
                    if raw_retry_after:
                        try:
                            retry_after = max(1.0, float(raw_retry_after))
                        except (TypeError, ValueError):
                            from email.utils import parsedate_to_datetime
                            from datetime import datetime, timezone
                            try:
                                retry_after = max(1.0, (parsedate_to_datetime(raw_retry_after) - datetime.now(timezone.utc)).total_seconds())
                            except (TypeError, ValueError, OverflowError):
                                pass
                    self._appdetails_budget.defer(retry_after)
                    log.warning("Steam AppDetails respondeu HTTP 429; novas chamadas aguardam %s segundos.", retry_after)
                    raise
                if status == 403:
                    self._appdetails_budget.block("HTTP 403")
                    self.last_crawl_blocked = True
                    log.error("Steam AppDetails respondeu HTTP 403; consultas suspensas pelo restante do ciclo.")
                    raise SteamAppDetailsBlocked("HTTP 403") from exc
                if 500 <= status <= 599 and retries < settings.appdetails_max_retries:
                    base_delay = min(30.0, 2 ** retries)
                    delay = base_delay + random.uniform(0.0, min(1.0, base_delay * 0.2))
                    retries += 1
                    log.warning("Steam AppDetails HTTP %s para AppID %s; tentativa %s após %.2fs.", status, app_id, retries, delay)
                    await asyncio.sleep(delay)
                    continue
                raise
            except httpx.TimeoutException:
                if timeout_retries >= 1:
                    raise
                timeout_retries += 1
                await asyncio.sleep(2.0)
            except httpx.RequestError:
                raise

    async def appdetails_price_batch(self, candidates):
        """Fetch BRL prices in small batches; enrich incomplete entries individually."""
        candidates = list(candidates)
        if not candidates:
            return []
        app_ids = [int(item["app_id"]) for item in candidates]
        if len(app_ids) > settings.appdetails_batch_size or len(set(app_ids)) != len(app_ids):
            raise ValueError("Lote AppDetails inválido: tamanho ou AppIDs duplicados")

        payload = {}
        try:
            async with self._appdetails_budget.inflight_lock:
                await self._appdetails_budget.acquire()
                self._crawl_appdetails_requests = getattr(self, "_crawl_appdetails_requests", 0) + 1
                self._appdetails_batch_requests = getattr(self, "_appdetails_batch_requests", 0) + 1
                self._appdetails_batch_appids = getattr(self, "_appdetails_batch_appids", 0) + len(app_ids)
                response = await self.client.get(f"{BASE}/api/appdetails", params={
                    "appids": ",".join(str(app_id) for app_id in app_ids),
                    "filters": "price_overview",
                    "cc": settings.steam_country,
                    "l": settings.steam_language,
                })
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict):
                    payload = {}
        except (AppDetailsBudgetExceeded, SteamAppDetailsBlocked):
            raise
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code if exc.response is not None else 0
            if status == 429:
                retry_after = 60.0
                raw = exc.response.headers.get("Retry-After") if exc.response is not None else None
                if raw:
                    try:
                        retry_after = max(1.0, float(raw))
                    except (TypeError, ValueError):
                        from email.utils import parsedate_to_datetime
                        from datetime import datetime, timezone
                        try:
                            retry_after = max(
                                1.0,
                                (parsedate_to_datetime(raw) - datetime.now(timezone.utc)).total_seconds(),
                            )
                        except (TypeError, ValueError, OverflowError):
                            pass
                self._appdetails_budget.defer(retry_after)
                raise
            if status == 403:
                self._appdetails_budget.block("HTTP 403")
                self.last_crawl_blocked = True
                raise SteamAppDetailsBlocked("HTTP 403") from exc
            log.warning("Steam AppDetails batch falhou com HTTP %s; usando fallback individual.", status)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            log.warning("Steam AppDetails batch falhou (%s); usando fallback individual.", type(exc).__name__)

        results = []
        self.last_batch_fallbacks = 0
        self.last_batch_failures = 0
        for candidate in candidates:
            app_id = int(candidate["app_id"])
            entry = payload.get(str(app_id), {}) if isinstance(payload, dict) else {}
            data = entry.get("data", {}) if isinstance(entry, dict) and entry.get("success") else {}
            price = data.get("price_overview") if isinstance(data, dict) else None
            deal = None
            try:
                if isinstance(price, dict):
                    currency = price.get("currency")
                    if settings.steam_country.lower() == "br" and currency != "BRL":
                        raise ValueError(f"moeda inesperada no lote: {currency}")
                    initial = int(price["initial"])
                    final = int(price["final"])
                    discount = int(price["discount_percent"])
                    if initial <= 0 or final < 0 or final > initial or not 0 <= discount <= 100:
                        raise ValueError("preço ou desconto inválido no lote")
                    if discount > 0 and final >= initial:
                        raise ValueError("desconto inconsistente no lote")
                    expected_discount = round((initial - final) * 100 / initial)
                    if abs(discount - expected_discount) > 1:
                        raise ValueError("percentual de desconto inconsistente no lote")
                    deal = self.normalize({
                        "id": app_id,
                        "name": candidate.get("name") or data.get("name"),
                        "final_price": final,
                        "original_price": initial,
                        "discount_percent": discount,
                        "header_image": candidate.get("tiny_image") or candidate.get("logo") or f"https://cdn.akamai.steamstatic.com/steam/apps/{app_id}/header.jpg",
                        "metadata_checked": False,
                    })
            except (KeyError, TypeError, ValueError):
                deal = None

            if deal is None:
                self.last_batch_fallbacks += 1
                self._appdetails_batch_fallbacks = getattr(self, "_appdetails_batch_fallbacks", 0) + 1
                try:
                    deal = await self.app_details(app_id)
                except (AppDetailsBudgetExceeded, SteamAppDetailsBlocked):
                    raise
                except (httpx.HTTPError, ValueError, TypeError) as exc:
                    self.last_batch_failures += 1
                    log.warning("Fallback AppDetails individual falhou para %s: %s", app_id, type(exc).__name__)
                    continue
            if deal:
                results.append(deal)
        log.info(
            "Steam AppDetails batch: appids=%s aceitos=%s fallback_individual=%s falhas=%s.",
            len(app_ids), len(results), self.last_batch_fallbacks, self.last_batch_failures,
        )
        return results

    async def itad_tags(self, app_id):
        """Resolve a Steam AppID through ITAD and return its community tags."""
        app_id = int(app_id)
        if app_id in self._itad_tags_cache:
            return list(self._itad_tags_cache[app_id])
        if not settings.itad_api_key:
            self._itad_tags_cache[app_id] = []
            return []

        headers = {"ITAD-API-Key": settings.itad_api_key}
        lookup = await self.client.get(
            "https://api.isthereanydeal.com/games/lookup/v1",
            params={"appid": app_id},
            headers=headers,
        )
        lookup.raise_for_status()
        payload = lookup.json()
        game = payload.get("game") if isinstance(payload, dict) and payload.get("found") else None
        game_id = game.get("id") if isinstance(game, dict) else None
        if not game_id:
            self._itad_tags_cache[app_id] = []
            return []

        info = await self.client.get(
            "https://api.isthereanydeal.com/games/info/v2",
            params={"id": game_id},
            headers=headers,
        )
        info.raise_for_status()
        data = info.json()
        raw_tags = data.get("tags", []) if isinstance(data, dict) else []
        tags = list(dict.fromkeys(
            " ".join(str(tag).strip().split())
            for tag in raw_tags
            if isinstance(tag, str) and tag.strip()
        ))
        self._itad_tags_cache[app_id] = tags
        return list(tags)

    async def game_metadata(self, app_id):
        """Obtém gêneros oficiais e categorias sem depender de o jogo estar em promoção."""
        payload = await self._appdetails_payload(int(app_id))
        entry = payload.get(str(app_id), {})
        if not entry.get("success"):
            return None
        data = entry.get("data", {})
        return {
            "categories": [str(x.get("description", "")).strip() for x in data.get("categories", []) if isinstance(x, dict) and x.get("description")],
            "genres": [str(x.get("description", "")).strip() for x in data.get("genres", []) if isinstance(x, dict) and x.get("description")],
        }

    async def free_promotions(self, max_items=60):
        """Detecta ofertas temporariamente gratuitas usando endpoints da Steam Store."""
        import re
        self.last_free_promotions_complete = True
        found = {}
        for page in range(2):
            response = await self.client.get(f"{BASE}/search/results/", params={
                "query": "", "start": page * 100, "count": 100,
                "specials": 1, "maxprice": "free", "json": 1,
                "cc": settings.steam_country, "l": settings.steam_language,
            })
            response.raise_for_status()
            payload = response.json()
            html = payload.get("items_html", "") or ""
            for raw_id in re.findall(r'data-ds-appid="(\d+)"', html):
                found[int(raw_id)] = True
            if len(found) >= max_items or not html:
                break
            total = int(payload.get("total", 0) or 0)
            if total and (page + 1) * 100 >= total:
                break

        promotions = []
        for app_id in list(found)[:max_items]:
            try:
                payload = await self._appdetails_payload(app_id)
                entry = payload.get(str(app_id), {})
                if not entry.get("success"):
                    continue
                data = entry.get("data", {})
                if data.get("type") != "game":
                    continue
                groups = data.get("package_groups") or []
                group_list = [groups] if isinstance(groups, dict) else groups
                options = [
                    option for group in group_list if isinstance(group, dict)
                    for option in group.get("subs", []) if isinstance(option, dict)
                ]
                package_text = " ".join(
                    [str(group.get("title", "")) for group in group_list if isinstance(group, dict)]
                    + [str(option.get("option_text", "")) for option in options]
                ).lower()
                free_weekend = data.get("free_weekend")
                if isinstance(free_weekend, dict):
                    free_weekend = free_weekend.get("end_date") or free_weekend.get("text") or True
                if free_weekend or "free weekend" in package_text:
                    kind, ends_at = "free_weekend", None
                    raw_end = data.get("free_weekend", {}).get("end_date") if isinstance(data.get("free_weekend"), dict) else None
                    if raw_end:
                        from datetime import datetime, timezone
                        try:
                            ends_at = datetime.fromtimestamp(int(raw_end), timezone.utc)
                        except (TypeError, ValueError, OSError):
                            pass
                elif any(
                    "limited free promotional package" in str(option.get("option_text", "")).lower()
                    and bool(option.get("is_free_license"))
                    and int(option.get("price_in_cents_with_discount", 0) or 0) == 0
                    for option in options
                ):
                    kind, ends_at = "free_to_keep", None
                else:
                    continue

                price = data.get("price_overview") or {}
                promotions.append({
                    "app_id": app_id, "name": data.get("name") or f"Steam App {app_id}",
                    "original_cents": int(price.get("initial", 0) or 0),
                    "final_cents": 0, "discount_percent": 100, "is_free": True,
                    "kind": kind, "ends_at": ends_at,
                    "categories": [str(x.get("description", "")).strip() for x in data.get("categories", []) if isinstance(x, dict) and x.get("description")],
                    "genres": [str(x.get("description", "")).strip() for x in data.get("genres", []) if isinstance(x, dict) and x.get("description")],
                    "metadata_checked": True,
                    "header_image": data.get("header_image") or f"https://cdn.akamai.steamstatic.com/steam/apps/{app_id}/header.jpg",
                    "store_url": f"https://store.steampowered.com/app/{app_id}/",
                })
            except (AppDetailsBudgetExceeded, SteamAppDetailsBlocked):
                self.last_free_promotions_complete = False
                log.warning("Steam AppDetails: validação de ofertas gratuitas interrompida pelo orçamento ou bloqueio; snapshot anterior será preservado.")
                break
            except Exception as exc:
                # Continue validando os demais candidatos, mas não substitua
                # o snapshot persistido com uma amostra incompleta.
                self.last_free_promotions_complete = False
                log.warning(
                    "Steam AppDetails falhou ao validar promoção gratuita %s: %s; snapshot anterior será preservado.",
                    app_id, type(exc).__name__,
                )
                continue
            await asyncio.sleep(0.15)
        return promotions

    async def search_games(self, query, count=10):
        r = await self.client.get(f"{BASE}/api/storesearch/", params={
            "term": query, "l": settings.steam_language, "cc": settings.steam_country,
            "json": 1, "count": count
        })
        r.raise_for_status()
        return [{
            "app_id": int(x["id"]), "name": x["name"],
            "header_image": x.get("tiny_image") or f"https://cdn.akamai.steamstatic.com/steam/apps/{x['id']}/header.jpg",
            "store_url": f"https://store.steampowered.com/app/{x['id']}/"
        } for x in r.json().get("items", [])]

    async def app_details(self, app_id):
        payload = await self._appdetails_payload(app_id)
        entry = payload.get(str(app_id), {})
        if not entry.get("success"):
            return None
        data = entry.get("data", {})
        p = data.get("price_overview")
        if not p:
            return None
        if settings.steam_country.lower() == "br" and p.get("currency") != "BRL":
            raise ValueError(f"Steam retornou moeda inesperada para o Brasil: {p.get('currency')}")
        return self.normalize({
            "id": app_id, "name": data.get("name"), "final_price": p.get("final"),
            "original_price": p.get("initial"), "discount_percent": p.get("discount_percent"),
            "header_image": data.get("header_image"),
            "categories": data.get("categories", []),
            "genres": data.get("genres", []),
            "metadata_checked": True,
        })

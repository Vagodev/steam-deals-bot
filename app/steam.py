import asyncio
import logging
import httpx
from app.config import settings

BASE = "https://store.steampowered.com"
log = logging.getLogger(__name__)

class SteamClient:
    def __init__(self):
        self.last_crawl_complete = True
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
            }
        except (TypeError, ValueError):
            return None

    async def featured_specials(self):
        r = await self.client.get(f"{BASE}/api/featuredcategories/", params={"cc": settings.steam_country, "l": settings.steam_language})
        r.raise_for_status()
        data = r.json()
        return [x for item in data.get("specials", {}).get("items", []) if (x := self.normalize(item))]

    async def specials_page_batches(self):
        """Lê os blocos do hub /specials da Steam, fonte da página indicada."""
        import re
        from bs4 import BeautifulSoup

        found = {}
        complete = False
        endpoint = f"{BASE}/contenthub/querypaginated/specials/TopSellers/render/"
        for page in range(settings.max_scan_pages):
            params = {
                "query": "", "start": page * settings.page_size,
                "count": settings.page_size, "cc": settings.steam_country,
                "l": settings.steam_language, "v": 4, "tag": "",
            }
            response = await self.client.get(endpoint, params=params)
            response.raise_for_status()
            try:
                payload = response.json()
            except (ValueError, TypeError):
                payload = {}
            # Steam's content-hub endpoint returns JSON with results_html.
            # Keep a text fallback for proxy/error pages, but never assume it is HTML.
            html = payload.get("results_html") or payload.get("html") or payload.get("items_html")
            if not isinstance(html, str):
                html = getattr(response, "text", "") or ""

            soup = BeautifulSoup(html, "html.parser")
            cards = soup.select("a.tab_item, a.search_result_row, [data-ds-appid]")
            page_items = 0
            seen_on_page = set()
            for card in cards:
                raw_ids = card.get("data-ds-appid", "")
                if not raw_ids:
                    match = re.search(r"/app/(\d+)", card.get("href", ""))
                    raw_ids = match.group(1) if match else ""
                for raw_id in re.findall(r"\d+", str(raw_ids)):
                    app_id = int(raw_id)
                    if app_id in seen_on_page:
                        continue
                    seen_on_page.add(app_id)
                    title_node = card.select_one(".title, .tab_item_name")
                    name = title_node.get_text(" ", strip=True) if title_node else ""
                    if not name:
                        continue

                    def cents(selector, attrs):
                        node = card.select_one(selector)
                        if not node:
                            return None
                        for attr in attrs:
                            value = node.get(attr)
                            if value and str(value).isdigit():
                                return int(value)
                        raw = re.sub(r"[^0-9,]", "", node.get_text(" ", strip=True))
                        if not raw:
                            return None
                        return int(raw.replace(".", "").replace(",", ""))

                    # Steam tab_item markup keeps final and original prices in
                    # separate nodes; do not parse the .search_price wrapper,
                    # which can contain both amounts concatenated together.
                    final_price = cents(".tab_item_discount .discount_final_price, .discount_final_price", ("data-price-final", "data-final-price"))
                    original_price = cents(".discount_original_price", ("data-price-initial", "data-original-price"))
                    discount_node = card.select_one(".discount_pct")
                    match = re.search(r"(\d+)\s*%", discount_node.get_text(" ", strip=True)) if discount_node else None
                    discount = int(match.group(1)) if match else 0
                    if final_price is None:
                        continue
                    original_price = original_price if original_price is not None else final_price
                    image_node = card.select_one("img")
                    normalized = self.normalize({
                        "id": app_id, "name": name, "final_price": final_price,
                        "original_price": original_price, "discount_percent": discount,
                        "header_image": image_node.get("src") if image_node else None,
                    })
                    if normalized and normalized["original_cents"] > normalized["final_cents"]:
                        found[app_id] = normalized
                        page_items += 1

            if not cards:
                # An empty page is a normal end-of-pagination only when the
                # endpoint actually returned an empty HTML fragment.
                complete = not html.strip()
                break
            if page_items == 0:
                # Non-empty markup with no parseable discounted cards is a
                # schema drift, not proof that pagination has finished.
                complete = False
                log.warning("Hub /specials retornou cards, mas nenhum desconto pôde ser interpretado")
                break
            if len(cards) < settings.page_size:
                complete = True
                break
            await asyncio.sleep(settings.request_delay_seconds)

        log.info("Hub /specials: %s jogos únicos encontrados (%s)", len(found), "completo" if complete else "parcial")
        return list(found.values()), complete

    async def paginated_specials(self):
        """Varre a busca pública de promoções em várias ordenações para ampliar a cobertura.

        Cada ordenação expõe uma janela diferente do catálogo de descontos. Os
        resultados são consolidados por AppID; falha em uma ordenação não apaga
        os resultados válidos das demais.
        """
        found = {}
        specials_page_complete = False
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

        for sort_by in sort_orders:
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
                    for item in items:
                        normalized = self.normalize(item)
                        if not normalized:
                            continue
                        app_id = normalized["app_id"]
                        previous = found.get(app_id)
                        # Se a mesma oferta vier de mais de uma ordenação,
                        # preserva o registro com maior desconto e menor preço.
                        if previous is None or (
                            normalized["discount_percent"], -normalized["final_cents"]
                        ) > (
                            previous["discount_percent"], -previous["final_cents"]
                        ):
                            found[app_id] = normalized
                        page_count += 1
                    sweep_found += page_count

                    total = int(payload.get("total", payload.get("total_count", 0)) or 0)
                    if total and (page + 1) * settings.page_size >= total:
                        break
                    if len(items) < settings.page_size:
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
            else:
                failed_sweeps += 1
            log.info(
                "Crawler Steam: ordenação %s terminou com %s resultados lidos (%s)",
                sweep_name, sweep_found,
                "completa" if sweep_ok and sweep_complete else "parcial/falhou",
            )

        if successful_sweeps == 0:
            raise RuntimeError("Todas as varreduras paginadas de promoções da Steam falharam")

        self.last_crawl_complete = specials_page_complete or successful_sweeps >= 3
        if failed_sweeps:
            log.warning("Crawler Steam: %s ordenações falharam; snapshot só será atualizado com cobertura mínima.", failed_sweeps)
        log.info(
            "Crawler Steam: %s ordenações concluídas, %s jogos únicos encontrados",
            successful_sweeps, len(found),
        )
        return list(found.values())

    async def free_promotions(self, max_items=60):
        """Detecta ofertas temporariamente gratuitas usando endpoints da Steam Store."""
        import re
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
                response = await self.client.get(f"{BASE}/api/appdetails", params={
                    "appids": app_id, "cc": settings.steam_country,
                    "l": settings.steam_language,
                })
                response.raise_for_status()
                entry = response.json().get(str(app_id), {})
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
                    "header_image": data.get("header_image") or f"https://cdn.akamai.steamstatic.com/steam/apps/{app_id}/header.jpg",
                    "store_url": f"https://store.steampowered.com/app/{app_id}/",
                })
            except Exception:
                # Um app indisponível não invalida os demais resultados.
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
        r = await self.client.get(f"{BASE}/api/appdetails", params={
            "appids": app_id, "cc": settings.steam_country, "l": settings.steam_language
        })
        r.raise_for_status()
        entry = r.json().get(str(app_id), {})
        if not entry.get("success"):
            return None
        data = entry.get("data", {})
        p = data.get("price_overview")
        if not p:
            return None
        return self.normalize({
            "id": app_id, "name": data.get("name"), "final_price": p.get("final"),
            "original_price": p.get("initial"), "discount_percent": p.get("discount_percent"),
            "header_image": data.get("header_image")
        })

import asyncio
import httpx
from app.config import settings

BASE = "https://store.steampowered.com"

class SteamClient:
    def __init__(self):
        self.client = httpx.AsyncClient(
            timeout=settings.http_timeout_seconds,
            headers={"User-Agent": "SteamDealsBot/1.0 (Discord deals notifier)"},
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

    async def paginated_specials(self):
        found = {}
        for page in range(settings.max_scan_pages):
            params = {
                "query": "", "start": page * settings.page_size, "count": settings.page_size,
                "specials": 1, "json": 1, "cc": settings.steam_country,
                "l": settings.steam_language,
            }
            r = await self.client.get(f"{BASE}/search/results/", params=params)
            r.raise_for_status()
            payload = r.json()
            items = payload.get("items", [])
            if not items:
                break
            for item in items:
                normalized = self.normalize(item)
                if normalized:
                    found[normalized["app_id"]] = normalized
            total = int(payload.get("total", 0) or 0)
            if total and (page + 1) * settings.page_size >= total:
                break
            await asyncio.sleep(settings.request_delay_seconds)
        return list(found.values())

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

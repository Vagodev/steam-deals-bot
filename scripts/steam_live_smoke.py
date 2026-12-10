import asyncio
import re
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

from app.config import settings
from app.steam import BASE, SteamClient


async def main():
    diagnostics = []
    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Referer": "https://store.steampowered.com/specials/",
        "X-Requested-With": "XMLHttpRequest",
    }
    try:
        async with httpx.AsyncClient(timeout=30, headers=headers, follow_redirects=True) as client:
            page = await client.get(f"{BASE}/specials/", params={"recnextbatch": 3, "snr": "1_4_4_", "cc": "BR", "l": "brazilian"})
            html = page.text
            soup = BeautifulSoup(html, "html.parser")
            app_hrefs = re.findall(r"/app/[0-9]+", html)
            data_app_ids = re.findall(r'data-ds-appid', html)
            diagnostics.extend([
                f"Specials page status={page.status_code} bytes={len(page.content)} title={soup.title.get_text(' ', strip=True) if soup.title else 'missing'}",
                f"app hrefs={len(app_hrefs)} data-ds-appid={len(data_app_ids)}",
            ])
            for token in ["data-ds-appid", "discount_pct", "discount_final_price", "discount_original_price", "specials"]:
                diagnostics.append(f"token {token!r} count={html.count(token)}")
            for anchor in soup.select('a[href*="/app/"]')[:5]:
                chain = []
                node = anchor
                for _ in range(4):
                    if node is None:
                        break
                    chain.append((node.name, node.get("class"), node.get("href")))
                    node = node.parent
                images = [(img.get("alt"), img.get("src"), img.get("data-src")) for img in anchor.select("img")[:3]]
                diagnostics.append(f"APP ANCHOR: href={anchor.get('href')} chain={chain} text={anchor.get_text(' ', strip=True)[:180]} images={images}")
                diagnostics.append(f"APP CARD HTML: {str(anchor.parent.parent)[:1800]}")
            for node in soup.select(".discount_pct")[:3]:
                parent = node
                for _ in range(3):
                    if parent.parent is not None:
                        parent = parent.parent
                diagnostics.append(f"DISCOUNT NODE PARENT: tag={parent.name} class={parent.get('class')} text={parent.get_text(' ', strip=True)[:300]}")

            for anchor in soup.select('a[href*="/app/"]')[:3]:
                price_node = anchor.select_one("[aria-label*='desconto']")
                diagnostics.append(f"PAGE CARD aria-label={price_node.get('aria-label') if price_node else None}")
            app_probe = await client.get(f"{BASE}/api/appdetails/", params={"appids": 3240220, "cc": "BR", "l": "brazilian"})
            app_payload = app_probe.json().get("3240220", {})
            app_data = app_payload.get("data") or {}
            diagnostics.append(f"appdetails status={app_probe.status_code} success={app_payload.get('success')} currency={(app_data.get('price_overview') or {}).get('currency')} price_overview={app_data.get('price_overview')}")
            featured = await client.get(f"{BASE}/api/featuredcategories/", params={"cc": "BR", "l": "brazilian"})
            featured_payload = featured.json()
            specials = (featured_payload.get("specials") or {}).get("items") or []
            diagnostics.append(f"featuredcategories specials_count={len(specials)}")
            diagnostics.append(f"featuredcategories types_ids={[(x.get('type'), x.get('id'), x.get('name')) for x in specials]}")

            search = await client.get(f"{BASE}/search/results/", params={
                "query": "", "start": 0, "count": 15, "specials": 1,
                "category1": 998, "json": 1, "cc": "BR", "l": "brazilian",
            })
            search_payload = search.json()
            items = search_payload.get("items") or []
            diagnostics.append(f"search items={len(items)} sample={items[:3]}")
            diagnostics.append(f"search keys={sorted(search_payload.keys())}")
        settings.steam_country = "BR"
        settings.steam_language = "brazilian"
        settings.request_delay_seconds = 0.05
        steam_client = SteamClient()
        try:
            deals, complete = await steam_client.specials_page_batches()
            diagnostics.append(f"crawler parsed {len(deals)} Brazilian offers; complete={complete}")
            diagnostics.append(f"sample deals={[(x['app_id'], x['name'], x['final_cents'], x['original_cents'], x['discount_percent']) for x in deals[:5]]}")
            if not deals:
                raise SystemExit("Live crawler parsed no BRL specials from Steam")
            if any(x.get("final_cents") is None or x.get("original_cents", 0) <= x.get("final_cents", 0) for x in deals):
                raise SystemExit("Live crawler returned an invalid discounted price")
        finally:
            await steam_client.close()
        print("\n".join(diagnostics))
    except BaseException as exc:
        diagnostics.append(f"Failure: {type(exc).__name__}: {exc}")
        raise
    finally:
        Path("steam_live_diagnostics.txt").write_text("\n".join(diagnostics), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())

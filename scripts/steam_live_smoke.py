import asyncio
import re
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

from app.steam import BASE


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
            for token in ["Cyberpunk 2077", "data-ds-appid", "discount_pct", "sale_page_purchase_item", "g_rgSpecials", "specials"]:
                diagnostics.append(f"token {token!r} count={html.count(token)}")
            for token in ["Cyberpunk 2077", "sale_page_purchase_item", "data-ds-appid"]:
                pos = html.find(token)
                if pos >= 0:
                    diagnostics.append(f"context {token!r}: {html[max(0, pos-300):pos+500]}")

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
        print("\n".join(diagnostics))
    except BaseException as exc:
        diagnostics.append(f"Failure: {type(exc).__name__}: {exc}")
        raise
    finally:
        Path("steam_live_diagnostics.txt").write_text("\n".join(diagnostics), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())

import asyncio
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
        "Accept": "application/json, text/javascript, */*; q=0.01",
    }
    try:
        async with httpx.AsyncClient(timeout=30, headers=headers, follow_redirects=True) as client:
            # Exact page requested by the project owner.
            page = await client.get(f"{BASE}/specials/", params={"recnextbatch": 3, "snr": "1_4_4_", "cc": "BR", "l": "brazilian"})
            page_soup = BeautifulSoup(page.text, "html.parser")
            page_cards = page_soup.select("a.search_result_row, a.tab_item, [data-ds-appid]")
            diagnostics.extend([
                f"Specials page status={page.status_code} url={page.url}",
                f"Specials page content_type={page.headers.get('content-type')} bytes={len(page.content)} cards={len(page_cards)}",
                f"Specials page title={page_soup.title.get_text(' ', strip=True) if page_soup.title else 'missing'}",
            ])

            # Steam's public featured-categories JSON.
            featured = await client.get(f"{BASE}/api/featuredcategories/", params={"cc": "BR", "l": "brazilian"})
            featured_payload = featured.json()
            specials = (featured_payload.get("specials") or {}).get("items") or []
            diagnostics.extend([
                f"featuredcategories status={featured.status_code} keys={sorted(featured_payload.keys())}",
                f"featuredcategories specials_count={len(specials)}",
                f"featuredcategories first_item={specials[0] if specials else None}",
            ])

            # Search endpoint used to enumerate more than the featured row.
            search = await client.get(f"{BASE}/search/results/", params={
                "query": "", "start": 0, "count": 15, "specials": 1,
                "category1": 998, "json": 1, "cc": "BR", "l": "brazilian",
            })
            diagnostics.extend([
                f"search status={search.status_code} content_type={search.headers.get('content-type')} bytes={len(search.content)}",
            ])
            search_payload = search.json()
            diagnostics.append(f"search JSON keys={sorted(search_payload.keys())}")
            items = search_payload.get("items") or []
            diagnostics.append(f"search items_count={len(items)}")
            diagnostics.append(f"search first_items={items[:5]}")
            html = search_payload.get("results_html") or search_payload.get("items_html") or ""
            diagnostics.append(f"search html_length={len(html)}")
            if html:
                search_soup = BeautifulSoup(html, "html.parser")
                diagnostics.append(f"search html cards={len(search_soup.select('a.search_result_row, a.tab_item, [data-ds-appid]'))}")

        print("\n".join(diagnostics))
        if not specials and not items and not html and not page_cards:
            raise SystemExit("No usable Steam Specials data source found")
    except BaseException as exc:
        diagnostics.append(f"Failure: {type(exc).__name__}: {exc}")
        raise
    finally:
        Path("steam_live_diagnostics.txt").write_text("\n".join(diagnostics), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())

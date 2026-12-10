import asyncio
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

from app.config import settings
from app.steam import BASE


async def main():
    diagnostics = []
    settings.steam_country = "BR"
    settings.steam_language = "brazilian"
    settings.page_size = 15

    params = {
        "query": "",
        "start": 0,
        "count": settings.page_size,
        "specials": 1,
        "category1": 998,
        "json": 1,
        "cc": settings.steam_country,
        "l": settings.steam_language,
    }
    try:
        async with httpx.AsyncClient(
            timeout=30,
            headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "Referer": "https://store.steampowered.com/specials/",
                "X-Requested-With": "XMLHttpRequest",
                "Accept": "application/json, text/javascript, */*; q=0.01",
            },
            follow_redirects=True,
        ) as client:
            response = await client.get(f"{BASE}/search/results/", params=params)
            diagnostics.extend([
                f"Steam search HTTP status: {response.status_code}",
                f"Final URL: {response.url}",
                f"Content-Type: {response.headers.get('content-type', 'missing')}",
                f"Response bytes: {len(response.content)}",
            ])
            print("\n".join(diagnostics))
            if response.status_code != 200:
                diagnostics.append(f"Response preview: {response.text[:1200]}")
                raise SystemExit("Steam search endpoint did not return HTTP 200")
            try:
                payload = response.json()
            except ValueError:
                diagnostics.append(f"Non-JSON preview: {response.text[:1200]}")
                raise SystemExit("Steam search endpoint did not return JSON")

            diagnostics.append(f"JSON keys: {sorted(payload.keys())}")
            html = payload.get("results_html") or payload.get("items_html") or ""
            diagnostics.append(f"HTML payload length: {len(html)}")
            soup = BeautifulSoup(html, "html.parser")
            cards = soup.select("a.search_result_row, a.tab_item, [data-ds-appid]")
            diagnostics.append(f"Promotion cards parsed: {len(cards)}")
            diagnostics.append(f"total_count: {payload.get('total_count', payload.get('total'))}")
            print("\n".join(diagnostics[-4:]))

            if not html or not cards:
                diagnostics.append(f"Payload preview: {str(payload)[:1500]}")
                raise SystemExit("Steam search response contained no parseable promotion cards")

            for card in cards[:5]:
                title = card.select_one(".title, .tab_item_name")
                diagnostics.append(
                    f"Sample: app={card.get('data-ds-appid')} "
                    f"name={title.get_text(' ', strip=True) if title else 'missing'}"
                )
            print("\n".join(diagnostics[-5:]))
    except BaseException as exc:
        diagnostics.append(f"Failure: {type(exc).__name__}: {exc}")
        raise
    finally:
        Path("steam_live_diagnostics.txt").write_text("\n".join(diagnostics), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())

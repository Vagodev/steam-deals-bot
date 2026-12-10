import asyncio
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

from app.config import settings
from app.steam import BASE, SteamClient


async def main():
    diagnostics = []
    settings.steam_country = "BR"
    settings.steam_language = "brazilian"
    settings.max_scan_pages = 2
    settings.page_size = 15
    settings.request_delay_seconds = 0

    endpoint = f"{BASE}/contenthub/querypaginated/specials/TopSellers/render/"
    params = {
        "query": "", "start": 0, "count": settings.page_size,
        "cc": settings.steam_country, "l": settings.steam_language,
        "v": 4, "tag": "",
    }
    try:
        async with httpx.AsyncClient(
            timeout=30,
            headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "Referer": "https://store.steampowered.com/specials/",
                "X-Requested-With": "XMLHttpRequest",
            },
            follow_redirects=True,
        ) as probe:
            response = await probe.get(endpoint, params=params)
            diagnostics.append(f"Steam HTTP status: {response.status_code}")
            diagnostics.append(f"Final URL: {response.url}")
            diagnostics.append(f"Redirects: {len(response.history)}")
            diagnostics.append(f"Content-Type: {response.headers.get('content-type', 'missing')}")
            print(diagnostics[-2])
            print(diagnostics[-1])
            if response.status_code != 200:
                diagnostics.append(f"Response preview: {response.text[:1000]}")
                raise SystemExit("Steam Specials endpoint did not return HTTP 200")
            try:
                payload = response.json()
            except ValueError:
                diagnostics.append(f"Non-JSON response preview: {response.text[:1000]}")
                raise SystemExit("Steam Specials endpoint did not return JSON")
            diagnostics.append(f"JSON keys: {sorted(payload.keys())}")
            html = payload.get("results_html") or payload.get("html") or payload.get("items_html") or ""
            diagnostics.append(f"results_html length: {len(html)}")
            soup = BeautifulSoup(html, "html.parser")
            diagnostics.append(f"tab_item cards: {len(soup.select('a.tab_item'))}")
            diagnostics.append(f"search_result_row cards: {len(soup.select('a.search_result_row'))}")
            print("\n".join(diagnostics[-4:]))
            if not html:
                diagnostics.append(f"Payload preview: {str(payload)[:1000]}")
            elif not soup.select("a.tab_item, a.search_result_row, [data-ds-appid]"):
                diagnostics.append(f"HTML preview: {html[:1000]}")

        client = SteamClient()
        try:
            deals, complete = await client.specials_page_batches()
            diagnostics.append(f"Parsed discounted deals: {len(deals)}; pagination_complete={complete}")
            if not deals:
                raise SystemExit("Steam returned HTTP 200, but no discounted cards were parsed")
            invalid = [
                deal for deal in deals
                if not deal.get("app_id") or not deal.get("name")
                or deal.get("final_cents") is None
                or deal.get("original_cents", 0) <= deal.get("final_cents", 0)
            ]
            if invalid:
                raise SystemExit(f"Steam Specials returned {len(invalid)} invalid parsed deals")
            print(f"Steam Specials live probe: OK; {len(deals)} discounted games parsed; pagination_complete={complete}")
            for deal in deals[:5]:
                print(
                    f"app_id={deal['app_id']} | name={deal['name']} | "
                    f"final_cents={deal['final_cents']} | original_cents={deal['original_cents']} | "
                    f"discount={deal['discount_percent']}%"
                )
        finally:
            await client.close()
    except BaseException as exc:
        diagnostics.append(f"Failure: {type(exc).__name__}: {exc}")
        raise
    finally:
        Path("steam_live_diagnostics.txt").write_text("\n".join(diagnostics), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())

"""Manual live experiment: compare batched and individual Steam AppDetails prices.

This is diagnostic-only. It does not alter the production crawler or its rate budget.
The probe makes one 2-AppID batch request and two individual requests, spacing
all AppDetails requests by at least two seconds.
"""
import asyncio
import re
from pathlib import Path

import httpx

BASE = "https://store.steampowered.com"
COUNTRY = "BR"
LANGUAGE = "brazilian"
MIN_INTERVAL_SECONDS = 2.0


def price_signature(payload, app_id):
    entry = payload.get(str(app_id)) or {}
    if entry.get("success") is not True:
        raise AssertionError(f"AppDetails returned success={entry.get('success')} for AppID {app_id}")
    data = entry.get("data") or {}
    price = data.get("price_overview")
    if not isinstance(price, dict):
        raise AssertionError(f"AppID {app_id} has no price_overview")
    signature = {
        key: price.get(key)
        for key in ("currency", "initial", "final", "discount_percent")
    }
    if signature["currency"] != "BRL":
        raise AssertionError(f"AppID {app_id} returned unexpected currency: {signature['currency']}")
    if not isinstance(signature["initial"], int) or not isinstance(signature["final"], int):
        raise AssertionError(f"AppID {app_id} returned invalid numeric price fields: {signature}")
    if signature["initial"] < signature["final"]:
        raise AssertionError(f"AppID {app_id} returned final price above initial price: {signature}")
    return signature


async def main():
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; SteamDealsBotBatchProbe/1.0)",
        "Referer": f"{BASE}/specials/",
    }
    async with httpx.AsyncClient(timeout=25, headers=headers, follow_redirects=True) as client:
        page = await client.get(
            f"{BASE}/specials/",
            params={"cc": COUNTRY, "l": LANGUAGE},
        )
        page.raise_for_status()
        app_ids = list(dict.fromkeys(re.findall(r"/app/(\\d+)", page.text)))[:2]
        if len(app_ids) != 2:
            raise AssertionError(f"Could not find two AppIDs on Steam Specials (found {app_ids})")
        print(f"Selected AppIDs from live /specials/: {app_ids}")

        batch_response = await client.get(
            f"{BASE}/api/appdetails/",
            params={
                "appids": ",".join(app_ids),
                "cc": COUNTRY,
                "l": LANGUAGE,
                "filters": "price_overview",
            },
        )
        print(f"Batch HTTP status: {batch_response.status_code}")
        batch_response.raise_for_status()
        batch_payload = batch_response.json()
        print(f"Batch response keys: {sorted(batch_payload.keys())}")

        batch_signatures = {
            app_id: price_signature(batch_payload, app_id)
            for app_id in app_ids
        }
        print(f"Batch price signatures: {batch_signatures}")

        individual_signatures = {}
        for index, app_id in enumerate(app_ids):
            await asyncio.sleep(MIN_INTERVAL_SECONDS)
            response = await client.get(
                f"{BASE}/api/appdetails/",
                params={
                    "appids": app_id,
                    "cc": COUNTRY,
                    "l": LANGUAGE,
                },
            )
            response.raise_for_status()
            individual_signatures[app_id] = price_signature(response.json(), app_id)
            print(f"Individual price for {app_id}: {individual_signatures[app_id]}")

        if batch_signatures != individual_signatures:
            raise AssertionError(
                "Batch prices differ from individual AppDetails responses: "
                f"batch={batch_signatures}, individual={individual_signatures}"
            )

        print(
            "PASS: 2-AppID price_overview batch matches both individual BRL AppDetails responses. "
            "This validates price parity only; it does not validate full metadata or justify "
            "replacing individual AppDetails requests in the production crawler."
        )


if __name__ == "__main__":
    asyncio.run(main())

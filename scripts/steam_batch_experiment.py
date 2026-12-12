"""Manual live experiment: compare batched and individual Steam AppDetails prices.

Diagnostic-only: this does not alter the production crawler or its rate budget.
Tests batch sizes 2 and 5 against individual BRL AppDetails results, spacing every
AppDetails request by at least two seconds.
"""
import asyncio
import re

import httpx

BASE = "https://store.steampowered.com"
COUNTRY = "BR"
LANGUAGE = "brazilian"
MIN_INTERVAL_SECONDS = 2.0


def price_signature(payload, app_id):
    entry = payload.get(str(app_id)) or {}
    if entry.get("success") is not True:
        raise AssertionError(f"AppDetails returned success={entry.get('success')} for AppID {app_id}")
    price = (entry.get("data") or {}).get("price_overview")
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


async def spaced_get(client, url, *, params, previous_request_at):
    loop = asyncio.get_running_loop()
    if previous_request_at[0] is not None:
        elapsed = loop.time() - previous_request_at[0]
        if elapsed < MIN_INTERVAL_SECONDS:
            await asyncio.sleep(MIN_INTERVAL_SECONDS - elapsed)
    response = await client.get(url, params=params)
    previous_request_at[0] = loop.time()
    return response


async def main():
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; SteamDealsBotBatchProbe/1.0)",
        "Referer": f"{BASE}/specials/",
    }
    last_request_at = [None]
    async with httpx.AsyncClient(timeout=25, headers=headers, follow_redirects=True) as client:
        page = await client.get(
            f"{BASE}/specials/",
            params={"cc": COUNTRY, "l": LANGUAGE},
        )
        page.raise_for_status()
        app_ids = list(dict.fromkeys(re.findall(r"/app/(\\d+)", page.text)))[:5]
        if len(app_ids) != 5:
            raise AssertionError(f"Could not find five AppIDs on Steam Specials (found {app_ids})")
        print(f"Selected AppIDs from live /specials/: {app_ids}")

        individual_signatures = {}
        for app_id in app_ids:
            response = await spaced_get(
                client,
                f"{BASE}/api/appdetails/",
                params={"appids": app_id, "cc": COUNTRY, "l": LANGUAGE},
                previous_request_at=last_request_at,
            )
            response.raise_for_status()
            individual_signatures[app_id] = price_signature(response.json(), app_id)
        print(f"Individual signatures: {individual_signatures}")

        for batch_size in (2, 5):
            selected = app_ids[:batch_size]
            response = await spaced_get(
                client,
                f"{BASE}/api/appdetails/",
                params={
                    "appids": ",".join(selected),
                    "cc": COUNTRY,
                    "l": LANGUAGE,
                    "filters": "price_overview",
                },
                previous_request_at=last_request_at,
            )
            print(f"Batch size {batch_size} HTTP status: {response.status_code}")
            response.raise_for_status()
            payload = response.json()
            signatures = {
                app_id: price_signature(payload, app_id)
                for app_id in selected
            }
            expected = {app_id: individual_signatures[app_id] for app_id in selected}
            print(f"Batch size {batch_size} signatures: {signatures}")
            if signatures != expected:
                raise AssertionError(
                    f"Batch size {batch_size} differs from individual responses: "
                    f"batch={signatures}, individual={expected}"
                )
            print(f"PASS: batch size {batch_size} exactly matches individual BRL prices")

        print(
            "EXPERIMENT PASS: batch sizes 2 and 5 match individual BRL prices. "
            "This validates price parity only; full metadata remains outside this endpoint, "
            "and larger batch sizes are not approved by this test."
        )


if __name__ == "__main__":
    asyncio.run(main())

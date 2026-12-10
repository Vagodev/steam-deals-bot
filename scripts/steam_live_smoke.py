import asyncio

from app.config import settings
from app.steam import SteamClient


async def main():
    # A deliberately small live request: two pages, Brazil storefront.
    settings.steam_country = "br"
    settings.steam_language = "brazilian"
    settings.max_scan_pages = 2
    settings.page_size = 10
    settings.request_delay_seconds = 0

    client = SteamClient()
    try:
        deals, complete = await client.specials_page_batches()
        if not deals:
            raise SystemExit("Steam Specials live probe returned no parseable discounted games")

        invalid = [
            deal for deal in deals
            if not deal.get("app_id")
            or not deal.get("name")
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


if __name__ == "__main__":
    asyncio.run(main())

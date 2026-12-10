import asyncio

import pytest

from app import steam as steam_module
from app.steam import SteamClient


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.text = ""

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeHttpClient:
    def __init__(self):
        self.calls = []

    async def get(self, url, params):
        self.calls.append((url, dict(params)))
        if url.endswith("/contenthub/querypaginated/specials/TopSellers/render/"):
            page = params["start"] // params["count"]
            if page:
                return FakeResponse({"success": 1, "results_html": ""})
            html = '''
            <a class="tab_item" href="https://store.steampowered.com/app/440/">
              <div class="tab_item_name">Team Fortress 2</div>
              <div class="discount_pct">-50%</div>
              <div class="discount_original_price">R$ 99,99</div>
              <div class="tab_item_discount"><div class="discount_final_price">R$ 49,99</div></div>
              <img src="https://cdn.example/440.jpg">
            </a>
            <a class="tab_item" href="https://store.steampowered.com/app/730/">
              <div class="tab_item_name">Counter-Strike</div>
              <div class="discount_pct">-25%</div>
              <div class="discount_original_price">R$ 39,99</div>
              <div class="tab_item_discount"><div class="discount_final_price">R$ 29,99</div></div>
            </a>
            '''
            return FakeResponse({"success": 1, "results_html": html, "total_count": 2})

        sort = params.get("sort_by", "Relevance")
        page = params["start"] // params["count"]
        if page == 0:
            items = [
                {
                    "id": 1440, "name": "Team Fortress 2",
                    "final_price": 500, "original_price": 1000,
                    "discount_percent": 50,
                },
                {
                    "id": 1000 + len(self.calls), "name": f"Game {len(self.calls)}",
                    "final_price": 700, "original_price": 1000,
                    "discount_percent": 30,
                },
            ]
        else:
            items = [{
                "id": 9000 + len(self.calls), "name": f"Page two {sort}",
                "final_price": 800, "original_price": 1000,
                "discount_percent": 20,
            }]
        return FakeResponse({"items": items, "total": 3})


def test_paginated_specials_crawls_multiple_store_sort_orders(monkeypatch):
    monkeypatch.setattr(steam_module.settings, "max_scan_pages", 3)
    monkeypatch.setattr(steam_module.settings, "page_size", 2)
    monkeypatch.setattr(steam_module.settings, "request_delay_seconds", 0)
    async def no_sleep(_):
        return None
    monkeypatch.setattr(steam_module.asyncio, "sleep", no_sleep)

    client = object.__new__(SteamClient)
    client.client = FakeHttpClient()

    results = asyncio.run(client.paginated_specials())

    assert client.last_crawl_complete is True
    assert len(client.client.calls) == 12  # 2 hub pages + 10 search pages
    search_calls = [params for url, params in client.client.calls if "/search/results/" in url]
    assert {call.get("sort_by", "Relevance") for call in search_calls} == {
        "Relevance", "Price_ASC", "Price_DESC", "Reviews_DESC", "Released_DESC"
    }
    assert all(call["specials"] == 1 and call["category1"] == 998 for call in search_calls)
    team_fortress = next(item for item in results if item["app_id"] == 440)
    assert team_fortress["discount_percent"] == 50
    assert team_fortress["final_cents"] == 4999
    assert team_fortress["original_cents"] == 9999
    counter_strike = next(item for item in results if item["app_id"] == 730)
    assert counter_strike["final_cents"] == 2999
    assert counter_strike["original_cents"] == 3999


def test_paginated_specials_fails_only_when_every_sweep_fails(monkeypatch):
    monkeypatch.setattr(steam_module.settings, "max_scan_pages", 1)
    monkeypatch.setattr(steam_module.settings, "page_size", 50)

    class BrokenClient:
        async def get(self, url, params):
            raise steam_module.httpx.ConnectError("offline")

    client = object.__new__(SteamClient)
    client.client = BrokenClient()
    with pytest.raises(RuntimeError):
        asyncio.run(client.paginated_specials())

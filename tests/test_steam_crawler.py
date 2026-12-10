import asyncio

import pytest

from app import steam as steam_module
from app.steam import SteamClient


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeHttpClient:
    def __init__(self):
        self.calls = []

    async def get(self, url, params):
        self.calls.append(dict(params))
        sort = params.get("sort_by", "Relevance")
        page = params["start"] // params["count"]
        if page == 0:
            items = [
                {
                    "id": 440, "name": "Team Fortress 2",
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
    assert len(client.client.calls) == 10
    assert {call.get("sort_by", "Relevance") for call in client.client.calls} == {
        "Relevance", "Price_ASC", "Price_DESC", "Reviews_DESC", "Released_DESC"
    }
    assert all(call["specials"] == 1 and call["category1"] == 998 for call in client.client.calls)
    team_fortress = next(item for item in results if item["app_id"] == 440)
    assert team_fortress["discount_percent"] == 50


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

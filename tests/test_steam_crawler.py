import asyncio

import pytest

from app import steam as steam_module
from app.steam import SteamClient


class FakeResponse:
    def __init__(self, payload=None, text=""):
        self.payload = payload
        self.text = text

    def raise_for_status(self):
        return None

    def json(self):
        if self.payload is None:
            raise ValueError("not JSON")
        return self.payload


class FakeHttpClient:
    def __init__(self):
        self.calls = []

    async def get(self, url, params):
        self.calls.append((url, dict(params)))
        if url.endswith("/specials/"):
            return FakeResponse(text='''
            <a href="https://store.steampowered.com/app/440/">
              <img alt="Team Fortress 2" src="https://cdn.example/440.jpg">
              <div aria-label="50% de desconto. Preço normal: $9.99. Com desconto: $4.99.">
                -50% $9.99 $4.99
              </div>
            </a>
            <a href="https://store.steampowered.com/app/730/">
              <img alt="Counter-Strike" src="https://cdn.example/730.jpg">
              <div aria-label="25% de desconto. Preço normal: $39.99. Com desconto: $29.99.">
                -25% $39.99 $29.99
              </div>
            </a>
            ''')

        if url.endswith("/api/appdetails"):
            app_id = int(params["appids"])
            prices = {
                440: {"initial": 999, "final": 499, "discount_percent": 50},
                730: {"initial": 3999, "final": 2999, "discount_percent": 25},
            }
            return FakeResponse({
                str(app_id): {
                    "success": True,
                    "data": {
                        "name": {440: "Team Fortress 2", 730: "Counter-Strike"}[app_id],
                        "price_overview": {"currency": "BRL", **prices[app_id]},
                        "header_image": f"https://cdn.example/{app_id}-header.jpg",
                        "genres": [{"id": "1", "description": "Action"}, {"id": "3", "description": "RPG"}],
                    },
                }
            })

        if url.endswith("/search/results/"):
            return FakeResponse({"items": [
                {"name": "Team Fortress 2", "logo": "https://cdn.example/steam/apps/440/logo.jpg"},
            ]})

        raise AssertionError(f"Unexpected Steam endpoint: {url}")


def test_paginated_specials_parses_live_page_and_uses_brl_prices(monkeypatch):
    monkeypatch.setattr(steam_module.settings, "max_scan_pages", 1)
    monkeypatch.setattr(steam_module.settings, "page_size", 50)
    monkeypatch.setattr(steam_module.settings, "steam_country", "br")
    monkeypatch.setattr(steam_module.settings, "request_delay_seconds", 0)

    async def no_sleep(_):
        return None

    monkeypatch.setattr(steam_module.asyncio, "sleep", no_sleep)
    client = object.__new__(SteamClient)
    client.client = FakeHttpClient()

    results = asyncio.run(client.paginated_specials())

    assert client.last_crawl_complete is True
    assert len([call for call in client.client.calls if call[0].endswith("/specials/")]) == 1
    assert len([call for call in client.client.calls if call[0].endswith("/api/appdetails")]) == 2
    assert len([call for call in client.client.calls if call[0].endswith("/search/results/")]) == 5

    team_fortress = next(item for item in results if item["app_id"] == 440)
    assert team_fortress["name"] == "Team Fortress 2"
    assert team_fortress["final_cents"] == 499
    assert team_fortress["original_cents"] == 999
    counter_strike = next(item for item in results if item["app_id"] == 730)
    assert counter_strike["final_cents"] == 2999
    assert counter_strike["original_cents"] == 3999
    assert counter_strike["genres"] == ["Action", "RPG"]


def test_app_details_rejects_non_brl_prices_for_brazil(monkeypatch):
    monkeypatch.setattr(steam_module.settings, "steam_country", "br")

    class UsdClient:
        async def get(self, url, params):
            return FakeResponse({
                "440": {
                    "success": True,
                    "data": {
                        "name": "Team Fortress 2",
                        "price_overview": {
                            "currency": "USD", "initial": 999, "final": 499,
                            "discount_percent": 50,
                        },
                    },
                }
            })

    client = object.__new__(SteamClient)
    client.client = UsdClient()
    with pytest.raises(ValueError, match="moeda inesperada"):
        asyncio.run(client.app_details(440))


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



def test_specials_page_respects_per_cycle_appdetails_budget(monkeypatch):
    monkeypatch.setattr(steam_module, "MAX_CRAWL_APPDETAILS_REQUESTS", 1)
    monkeypatch.setattr(steam_module.settings, "steam_country", "br")
    monkeypatch.setattr(steam_module.settings, "request_delay_seconds", 0)

    async def no_sleep(_):
        return None

    monkeypatch.setattr(steam_module.asyncio, "sleep", no_sleep)
    client = object.__new__(SteamClient)
    client.client = FakeHttpClient()

    results, complete = asyncio.run(client.specials_page_batches())

    assert len(results) == 1
    assert complete is False
    assert client._crawl_appdetails_requests == 1
    assert len([call for call in client.client.calls if call[0].endswith("/api/appdetails")]) == 1



@pytest.mark.parametrize("has_offer", [True, False])
def test_paginated_specials_preserves_partial_results_when_budget_is_exhausted(
    monkeypatch, has_offer
):
    monkeypatch.setattr(steam_module, "MAX_CRAWL_APPDETAILS_REQUESTS", 1)
    monkeypatch.setattr(steam_module.settings, "max_scan_pages", 1)
    monkeypatch.setattr(steam_module.settings, "page_size", 50)
    monkeypatch.setattr(steam_module.settings, "steam_country", "br")

    class BudgetClient:
        def __init__(self):
            self.appdetails_calls = 0

        async def get(self, url, params):
            if url.endswith("/search/results/"):
                return FakeResponse({"items": [
                    {"name": "Game One", "logo": "https://cdn.example/steam/apps/111/logo.jpg"},
                    {"name": "Game Two", "logo": "https://cdn.example/steam/apps/222/logo.jpg"},
                ]})
            if url.endswith("/api/appdetails"):
                self.appdetails_calls += 1
                app_id = int(params["appids"])
                if not has_offer:
                    return FakeResponse({str(app_id): {"success": True, "data": {"name": "No offer"}}})
                return FakeResponse({str(app_id): {
                    "success": True,
                    "data": {
                        "name": "Game One",
                        "price_overview": {
                            "currency": "BRL", "initial": 1000, "final": 500,
                            "discount_percent": 50,
                        },
                    },
                }})
            raise AssertionError(f"Unexpected endpoint: {url}")

    client = object.__new__(SteamClient)
    client.client = BudgetClient()

    async def partial_specials_page():
        client._crawl_appdetails_requests = 0
        client.specials_checked_app_ids = set()
        return [], False

    client.specials_page_batches = partial_specials_page
    results = asyncio.run(client.paginated_specials())

    assert client._crawl_appdetails_requests == 1
    assert client.client.appdetails_calls == 1
    assert len(results) == (1 if has_offer else 0)
    assert client.last_crawl_complete is False
    if has_offer:
        assert results[0]["app_id"] == 111


def test_complete_specials_page_meets_minimum_coverage_when_supplemental_budget_runs_out(
    monkeypatch, caplog
):
    caplog.set_level("INFO", logger="app.steam")
    monkeypatch.setattr(steam_module, "MAX_CRAWL_APPDETAILS_REQUESTS", 3)
    monkeypatch.setattr(steam_module.settings, "max_scan_pages", 1)
    monkeypatch.setattr(steam_module.settings, "page_size", 50)
    monkeypatch.setattr(steam_module.settings, "steam_country", "br")
    monkeypatch.setattr(steam_module.settings, "request_delay_seconds", 0)

    class CoverageClient:
        async def get(self, url, params):
            if url.endswith("/search/results/"):
                return FakeResponse({"items": [
                    {"id": 300, "name": "Game 300"},
                    {"id": 301, "name": "Game 301"},
                ]})
            if url.endswith("/api/appdetails"):
                app_id = int(params["appids"])
                return FakeResponse({str(app_id): {
                    "success": True,
                    "data": {
                        "name": f"Game {app_id}",
                        "price_overview": {
                            "currency": "BRL", "initial": 2000, "final": 1000,
                            "discount_percent": 50,
                        },
                    },
                }})
            raise AssertionError(f"Unexpected endpoint: {url}")

    client = object.__new__(SteamClient)
    client.client = CoverageClient()

    async def complete_specials_page():
        client._crawl_appdetails_requests = 2
        client.specials_checked_app_ids = {440, 730}
        return [], True

    client.specials_page_batches = complete_specials_page
    results = asyncio.run(client.paginated_specials())

    assert client.last_crawl_complete is True
    assert client.last_crawl_budget_exhausted is True
    assert [item["app_id"] for item in results] == [300]
    # The legacy guard is distinct from the rolling-window and cycle-deadline budgets.
    assert "teto adicional de segurança por quantidade de chamadas" in caplog.text
    assert "cobertura mínima atingida (página /specials completa)" in caplog.text



def test_specials_page_uses_price_batches_when_enabled(monkeypatch):
    monkeypatch.setattr(steam_module.settings, "steam_country", "br")
    monkeypatch.setattr(steam_module.settings, "appdetails_batch_prices_enabled", True)
    monkeypatch.setattr(steam_module.settings, "appdetails_batch_size", 5)

    client = object.__new__(SteamClient)
    client.client = FakeHttpClient()
    client.batch_chunks = []

    async def fake_price_batch(candidates):
        client.batch_chunks.append([item["app_id"] for item in candidates])
        client._crawl_appdetails_requests += 1
        return [
            {
                "app_id": item["app_id"],
                "name": item["name"],
                "final_cents": 499 if item["app_id"] == 440 else 2999,
                "original_cents": 999 if item["app_id"] == 440 else 3999,
                "discount_percent": 50 if item["app_id"] == 440 else 25,
                "is_free": False,
                "header_image": item["tiny_image"],
                "store_url": f"https://store.steampowered.com/app/{item['app_id']}/",
                "categories": [],
                "genres": [],
                "metadata_checked": False,
            }
            for item in candidates
        ]

    client.appdetails_price_batch = fake_price_batch
    results, complete = asyncio.run(client.specials_page_batches())

    assert complete is True
    assert client.batch_chunks == [[440, 730]]
    assert client._crawl_appdetails_requests == 1
    assert {item["app_id"] for item in results} == {440, 730}

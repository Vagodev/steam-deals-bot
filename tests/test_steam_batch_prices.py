import asyncio

from app import steam as steam_module
from app.steam import SteamClient
from app.steam_rate_limit import AppDetailsRequestBudget


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class _BatchClient:
    def __init__(self, omit_batch_ids=()):
        self.calls = []
        self.omit_batch_ids = set(omit_batch_ids)

    async def get(self, url, params):
        self.calls.append((url, dict(params)))
        app_ids = [int(value) for value in str(params["appids"]).split(",")]
        if len(app_ids) > 1:
            return _Response({
                str(app_id): {
                    "success": True,
                    "data": {
                        "price_overview": {
                            "currency": "BRL",
                            "initial": 1000,
                            "final": 500,
                            "discount_percent": 50,
                        }
                    },
                }
                for app_id in app_ids if app_id not in self.omit_batch_ids
            })

        app_id = app_ids[0]
        return _Response({str(app_id): {
            "success": True,
            "data": {
                "name": f"Game {app_id}",
                "price_overview": {
                    "currency": "BRL", "initial": 2000, "final": 1000,
                    "discount_percent": 50,
                },
                "header_image": f"https://cdn.example/{app_id}.jpg",
                "genres": [{"description": "Action"}],
                "categories": [{"description": "Single-player"}],
            },
        }})


def _client(fake):
    client = object.__new__(SteamClient)
    client.client = fake
    client._appdetails_budget = AppDetailsRequestBudget(
        max_requests=120, window_seconds=300, min_interval_seconds=0,
        cycle_timeout_seconds=480,
    )
    client._appdetails_payload_cache = {}
    client._crawl_appdetails_requests = 0
    client.last_crawl_blocked = False
    return client


def test_batch_prices_accepts_only_validated_brl_and_marks_metadata_pending(monkeypatch):
    monkeypatch.setattr(steam_module.settings, "steam_country", "br")
    monkeypatch.setattr(steam_module.settings, "appdetails_batch_size", 5)
    fake = _BatchClient()
    client = _client(fake)

    deals = asyncio.run(client.appdetails_price_batch([
        {"app_id": 101, "name": "Game 101", "tiny_image": "https://cdn.example/101.png"},
        {"app_id": 202, "name": "Game 202", "logo": "https://cdn.example/202.png"},
    ]))

    assert [deal["app_id"] for deal in deals] == [101, 202]
    assert all(deal["metadata_checked"] is False for deal in deals)
    assert all(deal["categories"] == [] and deal["genres"] == [] for deal in deals)
    assert fake.calls[0][1]["filters"] == "price_overview"
    assert fake.calls[0][1]["appids"] == "101,202"
    assert client._crawl_appdetails_requests == 1


def test_batch_missing_entry_falls_back_to_full_individual_metadata(monkeypatch):
    monkeypatch.setattr(steam_module.settings, "steam_country", "br")
    monkeypatch.setattr(steam_module.settings, "appdetails_batch_size", 5)
    fake = _BatchClient(omit_batch_ids={202})
    client = _client(fake)

    deals = asyncio.run(client.appdetails_price_batch([
        {"app_id": 101, "name": "Game 101"},
        {"app_id": 202, "name": "Game 202"},
    ]))

    by_id = {deal["app_id"]: deal for deal in deals}
    assert by_id[101]["metadata_checked"] is False
    assert by_id[202]["metadata_checked"] is True
    assert by_id[202]["genres"] == ["Action"]
    assert by_id[202]["categories"] == ["Single-player"]
    assert client.last_batch_fallbacks == 1
    assert client.last_batch_failures == 0
    assert client._crawl_appdetails_requests == 2


def test_invalid_batch_price_falls_back_to_full_individual_details(monkeypatch):
    monkeypatch.setattr(steam_module.settings, "steam_country", "br")

    class InvalidPriceClient(_BatchClient):
        async def get(self, url, params):
            if len(str(params["appids"]).split(",")) > 1:
                self.calls.append((url, dict(params)))
                app_id = int(str(params["appids"]).split(",")[0])
                return _Response({str(app_id): {
                    "success": True,
                    "data": {"price_overview": {
                        "currency": "USD", "initial": 1000, "final": 500,
                        "discount_percent": 50,
                    }},
                }})
            return await super().get(url, params)

    fake = InvalidPriceClient()
    client = _client(fake)
    deals = asyncio.run(client.appdetails_price_batch([
        {"app_id": 303, "name": "Game 303"},
        {"app_id": 404, "name": "Game 404"},
    ]))

    assert [deal["app_id"] for deal in deals] == [303, 404]
    assert all(deal["metadata_checked"] is True for deal in deals)
    assert client.last_batch_fallbacks == 2
    assert client.last_batch_failures == 0
    assert client._crawl_appdetails_requests == 3


def test_budget_exhaustion_during_individual_fallback_propagates(monkeypatch):
    from app.steam_rate_limit import AppDetailsBudgetExceeded

    monkeypatch.setattr(steam_module.settings, "steam_country", "br")
    fake = _BatchClient(omit_batch_ids={202})
    client = _client(fake)
    client._appdetails_budget = AppDetailsRequestBudget(
        max_requests=1, window_seconds=300, min_interval_seconds=0,
        cycle_timeout_seconds=480,
    )

    try:
        asyncio.run(client.appdetails_price_batch([
            {"app_id": 101, "name": "Game 101"},
            {"app_id": 202, "name": "Game 202"},
        ]))
    except AppDetailsBudgetExceeded:
        pass
    else:
        raise AssertionError("fallback must stop when the shared request budget is exhausted")

    assert client._appdetails_budget.total_requests == 1
    assert client._crawl_appdetails_requests == 1


def test_paginated_crawler_batches_candidates_and_keeps_results(monkeypatch):
    monkeypatch.setattr(steam_module.settings, "steam_country", "br")
    monkeypatch.setattr(steam_module.settings, "appdetails_batch_prices_enabled", True)
    monkeypatch.setattr(steam_module.settings, "appdetails_batch_size", 5)
    monkeypatch.setattr(steam_module.settings, "page_size", 5)
    monkeypatch.setattr(steam_module.settings, "max_scan_pages", 1)

    class CrawlerHttpClient(_BatchClient):
        async def get(self, url, params):
            if url.endswith("/search/results/"):
                self.calls.append((url, dict(params)))
                return _Response({
                    "total": 5,
                    "items": [
                        {"id": app_id, "name": f"Game {app_id}", "logo": f"https://cdn.example/{app_id}.jpg"}
                        for app_id in range(501, 506)
                    ],
                })
            return await super().get(url, params)

    fake = CrawlerHttpClient()
    client = _client(fake)

    async def no_primary_specials():
        client.specials_checked_app_ids = set()
        return [], False

    client.specials_page_batches = no_primary_specials
    deals = asyncio.run(client.paginated_specials())

    batch_calls = [
        params for url, params in fake.calls
        if url.endswith("/api/appdetails") and "," in str(params.get("appids", ""))
    ]
    assert len(batch_calls) == 1
    assert batch_calls[0]["appids"] == "501,502,503,504,505"
    assert {deal["app_id"] for deal in deals} == {501, 502, 503, 504, 505}
    assert all(deal["metadata_checked"] is False for deal in deals)
    assert client._crawl_appdetails_requests == 1
    assert client.last_crawl_complete is True



def test_batch_http_429_applies_retry_after_cooldown(monkeypatch):
    import httpx
    import pytest

    monkeypatch.setattr(steam_module.settings, "steam_country", "br")

    class RateLimitedClient:
        async def get(self, url, params):
            request = httpx.Request("GET", url)
            response = httpx.Response(429, headers={"Retry-After": "17"}, request=request)
            raise httpx.HTTPStatusError("rate limited", request=request, response=response)

    client = _client(RateLimitedClient())
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(client.appdetails_price_batch([
            {"app_id": 701, "name": "Game 701"},
            {"app_id": 702, "name": "Game 702"},
        ]))

    assert client._appdetails_budget.rate_limit_events == 1
    assert client._appdetails_budget._cooldown_until >= 17


def test_batch_http_403_opens_circuit_breaker(monkeypatch):
    import httpx
    import pytest
    from app.steam_rate_limit import SteamAppDetailsBlocked

    monkeypatch.setattr(steam_module.settings, "steam_country", "br")

    class ForbiddenClient:
        async def get(self, url, params):
            request = httpx.Request("GET", url)
            response = httpx.Response(403, request=request)
            raise httpx.HTTPStatusError("forbidden", request=request, response=response)

    client = _client(ForbiddenClient())
    with pytest.raises(SteamAppDetailsBlocked):
        asyncio.run(client.appdetails_price_batch([
            {"app_id": 801, "name": "Game 801"},
            {"app_id": 802, "name": "Game 802"},
        ]))

    assert client.last_crawl_blocked is True
    assert client._appdetails_budget.forbidden_events == 1

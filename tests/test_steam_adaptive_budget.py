import asyncio

import pytest

from app.steam_rate_limit import (
    AppDetailsBudgetExceeded,
    AppDetailsRequestBudget,
    SteamAppDetailsBlocked,
)


def test_sliding_window_waits_until_capacity_is_available():
    now = [0.0]
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    async def scenario():
        budget = AppDetailsRequestBudget(
            max_requests=2, window_seconds=10, min_interval_seconds=0,
            cycle_timeout_seconds=30, clock=lambda: now[0], sleep=fake_sleep,
        )
        await budget.acquire()
        await budget.acquire()
        await budget.acquire()
        return budget

    budget = asyncio.run(scenario())
    assert sleeps == [10]
    assert budget.total_requests == 3
    assert budget.requests_in_window == 1


def test_minimum_interval_is_shared_and_cycle_deadline_is_enforced():
    now = [0.0]
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    async def scenario():
        budget = AppDetailsRequestBudget(
            max_requests=10, window_seconds=300, min_interval_seconds=2,
            cycle_timeout_seconds=3, clock=lambda: now[0], sleep=fake_sleep,
        )
        await budget.acquire()
        await budget.acquire()
        with pytest.raises(AppDetailsBudgetExceeded, match="time_budget_exhausted"):
            await budget.acquire()
        return budget

    budget = asyncio.run(scenario())
    assert sleeps == [2]
    assert budget.total_requests == 2


def test_retry_after_cooldown_is_respected():
    now = [0.0]
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    async def scenario():
        budget = AppDetailsRequestBudget(
            max_requests=10, window_seconds=300, min_interval_seconds=0,
            cycle_timeout_seconds=30, clock=lambda: now[0], sleep=fake_sleep,
        )
        await budget.acquire()
        budget.defer(7)
        await budget.acquire()
        return budget

    budget = asyncio.run(scenario())
    assert sleeps == [7]
    assert budget.rate_limit_events == 1


def test_forbidden_response_blocks_remaining_cycle_requests():
    async def scenario():
        budget = AppDetailsRequestBudget(min_interval_seconds=0)
        budget.block("HTTP 403")
        with pytest.raises(SteamAppDetailsBlocked, match="403"):
            await budget.acquire()
        assert budget.forbidden_events == 1

    asyncio.run(scenario())



def test_free_promotions_marks_partial_when_appdetails_is_blocked():
    from app.steam import SteamClient

    class SearchResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"items_html": '<div data-ds-appid="440"></div>', "total": 1}

    class SearchClient:
        async def get(self, url, params):
            return SearchResponse()

        async def aclose(self):
            return None

    async def scenario():
        steam = SteamClient()
        steam.client = SearchClient()
        steam._appdetails_budget.block("HTTP 403")
        results = await steam.free_promotions()
        await steam.close()
        return steam.last_free_promotions_complete, results

    complete, results = asyncio.run(scenario())
    assert complete is False
    assert results == []



def test_free_promotions_marks_partial_on_http_429():
    import httpx
    from app.steam import SteamClient

    class SearchResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"items_html": '<div data-ds-appid="440"></div>', "total": 1}

    class ThrottledResponse:
        def raise_for_status(self):
            request = httpx.Request("GET", "https://store.steampowered.com/api/appdetails")
            response = httpx.Response(
                429, headers={"Retry-After": "30"}, request=request,
            )
            response.raise_for_status()

    class SearchClient:
        async def get(self, url, params):
            if "/search/results/" in url:
                return SearchResponse()
            return ThrottledResponse()

        async def aclose(self):
            return None

    async def scenario():
        steam = SteamClient()
        steam.client = SearchClient()
        results = await steam.free_promotions()
        rate_limit_events = steam._appdetails_budget.rate_limit_events
        await steam.close()
        return steam.last_free_promotions_complete, results, rate_limit_events

    complete, results, rate_limit_events = asyncio.run(scenario())
    assert complete is False
    assert results == []
    assert rate_limit_events == 1



def test_appdetails_retries_5xx_with_bounded_jitter(monkeypatch):
    import httpx
    from app.steam import SteamClient

    sleeps = []
    calls = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    class FakeClient:
        async def get(self, url, params):
            calls.append(params["appids"])
            request = httpx.Request("GET", url)
            if len(calls) == 1:
                return httpx.Response(503, request=request)
            return httpx.Response(200, json={
                str(params["appids"]): {"success": True, "data": {"type": "game"}}
            }, request=request)

        async def aclose(self):
            return None

    async def scenario():
        steam = SteamClient()
        steam.client = FakeClient()
        steam._appdetails_budget = AppDetailsRequestBudget(
            max_requests=10, window_seconds=300, min_interval_seconds=0,
            cycle_timeout_seconds=30, sleep=fake_sleep,
        )
        monkeypatch.setattr("app.steam.random.uniform", lambda low, high: 0.0)
        monkeypatch.setattr("app.steam.asyncio.sleep", fake_sleep)
        payload = await steam._appdetails_payload(440)
        await steam.close()
        return payload

    payload = asyncio.run(scenario())
    assert calls == [440, 440]
    assert sleeps == [1.0]
    assert payload["440"]["success"] is True

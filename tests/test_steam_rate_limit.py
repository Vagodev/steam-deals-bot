import asyncio

from app.steam import SteamClient


class _FakeResponse:
    def __init__(self, app_id):
        self.app_id = app_id

    def raise_for_status(self):
        return None

    def json(self):
        return {str(self.app_id): {"success": True, "data": {"type": "game"}}}


class _FakeHttpClient:
    def __init__(self):
        self.app_ids = []

    async def get(self, _url, params):
        app_id = int(params["appids"])
        self.app_ids.append(app_id)
        return _FakeResponse(app_id)

    async def aclose(self):
        return None


def test_appdetails_requests_share_the_configured_minimum_interval(monkeypatch):
    monkeypatch.setattr("app.steam.settings.appdetails_min_interval_seconds", 0.01)

    async def scenario():
        steam = SteamClient()
        fake_client = _FakeHttpClient()
        steam.client = fake_client
        first = await steam._appdetails_payload(100)
        second = await steam._appdetails_payload(200)
        await steam.close()
        return first, second, fake_client.app_ids

    first, second, app_ids = asyncio.run(scenario())

    assert app_ids == [100, 200]
    assert first["100"]["success"] is True
    assert second["200"]["success"] is True


def test_default_appdetails_budget_is_conservative():
    from app.config import settings

    assert settings.appdetails_requests_per_window == 120
    assert settings.appdetails_window_seconds == 300
    assert settings.appdetails_min_interval_seconds >= 2.0
    assert settings.appdetails_cycle_timeout_seconds == 480

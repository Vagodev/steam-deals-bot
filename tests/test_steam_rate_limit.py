import asyncio

from app.steam import APPDETAILS_MIN_INTERVAL_SECONDS, SteamClient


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


def test_appdetails_requests_share_a_conservative_minimum_interval(monkeypatch):
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    async def scenario():
        steam = SteamClient()
        fake_client = _FakeHttpClient()
        steam.client = fake_client
        monkeypatch.setattr("app.steam.asyncio.sleep", fake_sleep)
        first = await steam._appdetails_payload(100)
        second = await steam._appdetails_payload(200)
        await steam.close()
        return first, second, fake_client.app_ids

    first, second, app_ids = asyncio.run(scenario())

    assert app_ids == [100, 200]
    assert first["100"]["success"] is True
    assert second["200"]["success"] is True
    assert APPDETAILS_MIN_INTERVAL_SECONDS >= 1.5
    assert sleeps and sleeps[0] >= APPDETAILS_MIN_INTERVAL_SECONDS - 0.05

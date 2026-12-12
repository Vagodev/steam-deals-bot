import asyncio

import pytest

from app import scanner as scanner_module
from app.steam import SteamClient


def test_scanner_retries_quickly_when_advisory_lock_is_held(monkeypatch):
    delays = []

    async def fake_record_operational_event(*args, **kwargs):
        return None

    async def fake_scan_once():
        return {"found": 0, "sent": 0, "skipped": "scanner_lock_held"}

    async def fake_sleep(delay):
        delays.append(delay)
        raise asyncio.CancelledError

    monkeypatch.setattr(scanner_module, "scan_started", lambda: None)
    monkeypatch.setattr(scanner_module, "scan_stopped", lambda: None)
    monkeypatch.setattr(scanner_module, "scan_once", fake_scan_once)
    monkeypatch.setattr(scanner_module, "record_operational_event", fake_record_operational_event)
    monkeypatch.setattr(
        scanner_module,
        "scan_completed",
        lambda *args: pytest.fail("a skipped lock attempt is not a completed scan"),
    )
    skipped = []
    monkeypatch.setattr(scanner_module, "scan_skipped", lambda duration: skipped.append(duration))
    monkeypatch.setattr(scanner_module.asyncio, "sleep", fake_sleep)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(scanner_module.scanner_loop())

    assert len(delays) == 1
    assert 30.0 <= delays[0] <= 60.0
    assert len(skipped) == 1


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeBatchHttpClient:
    async def get(self, url, params):
        assert url.endswith("/api/appdetails")
        assert params["filters"] == "price_overview"
        assert params["appids"] == "440,730"
        return FakeResponse({
            "440": {
                "success": True,
                "data": {
                    "name": "Team Fortress 2",
                    "price_overview": {
                        "currency": "BRL",
                        "initial": 1000,
                        "final": 500,
                        "discount_percent": 50,
                    },
                },
            },
            "730": {"success": True, "data": {"name": "Counter-Strike"}},
        })


class FakeBudget:
    def __init__(self):
        self.inflight_lock = asyncio.Lock()

    async def acquire(self):
        return None


def test_batch_telemetry_counts_requests_appids_and_individual_fallbacks(monkeypatch):
    from app import steam as steam_module

    monkeypatch.setattr(steam_module.settings, "steam_country", "br")
    monkeypatch.setattr(steam_module.settings, "appdetails_batch_size", 5)

    client = object.__new__(SteamClient)
    client.client = FakeBatchHttpClient()
    client._appdetails_budget = FakeBudget()
    client._crawl_appdetails_requests = 0
    client._appdetails_individual_requests = 0
    fallback_appids = []

    async def fake_individual_details(app_id):
        fallback_appids.append(app_id)
        return {
            "app_id": app_id,
            "name": "Counter-Strike",
            "final_cents": 500,
            "original_cents": 1000,
            "discount_percent": 50,
        }

    client.app_details = fake_individual_details

    results = asyncio.run(client.appdetails_price_batch([
        {"app_id": 440, "name": "Team Fortress 2"},
        {"app_id": 730, "name": "Counter-Strike"},
    ]))

    assert len(results) == 2
    assert client._appdetails_batch_requests == 1
    assert client._appdetails_batch_appids == 2
    assert client._appdetails_batch_fallbacks == 1
    assert fallback_appids == [730]
    # The mocked app_details bypasses the HTTP request layer that increments this counter.
    assert client._appdetails_individual_requests == 0

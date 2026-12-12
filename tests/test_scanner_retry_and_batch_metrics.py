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


class FakeMetadataSession:
    def __init__(self):
        self.commits = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False

    async def commit(self):
        self.commits += 1


def test_secondary_metadata_enrichment_is_bounded_and_skips_exhausted_genre_budget(monkeypatch):
    session = FakeMetadataSession()
    checked = []
    backfill_calls = []

    class Budget:
        remaining_seconds = 5.0

    class Steam:
        _appdetails_budget = Budget()

    async def fake_enrich(_session, _steam, item):
        checked.append(item["app_id"])
        return []

    async def fake_backfill(*args, **kwargs):
        backfill_calls.append(True)
        return 0

    monkeypatch.setattr(scanner_module, "SessionLocal", lambda: session)
    monkeypatch.setattr(scanner_module, "_enrich_popular_tags", fake_enrich)
    monkeypatch.setattr(scanner_module, "_backfill_missing_genres", fake_backfill)

    result = asyncio.run(scanner_module._enrich_metadata_after_snapshot(
        Steam(), [1, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]
    ))

    assert checked == list(range(1, 11))
    assert result == {"tags_checked": 10, "genres_checked": 0}
    assert backfill_calls == []
    assert session.commits == 1


def test_secondary_metadata_enrichment_runs_genre_backfill_with_budget_remaining(monkeypatch):
    session = FakeMetadataSession()
    backfill_calls = []

    class Budget:
        remaining_seconds = 45.0

    class Steam:
        _appdetails_budget = Budget()

    async def fake_enrich(*args, **kwargs):
        return []

    async def fake_backfill(_session, _steam, limit):
        backfill_calls.append(limit)
        return 3

    monkeypatch.setattr(scanner_module, "SessionLocal", lambda: session)
    monkeypatch.setattr(scanner_module, "_enrich_popular_tags", fake_enrich)
    monkeypatch.setattr(scanner_module, "_backfill_missing_genres", fake_backfill)

    result = asyncio.run(scanner_module._enrich_metadata_after_snapshot(Steam(), [440]))

    assert result == {"tags_checked": 1, "genres_checked": 3}
    assert backfill_calls == [10]
    assert session.commits == 1

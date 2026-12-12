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
                            "initial": 1000 + app_id,
                            "final": 500 + app_id,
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

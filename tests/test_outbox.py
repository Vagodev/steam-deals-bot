import asyncio

from sqlalchemy import UniqueConstraint

from app.models import DiscordOutbox
from app.outbox import build_guild_price_alert_payload, enqueue_guild_price_alert


class FakeSession:
    def __init__(self, existing_id=None):
        self.existing_id = existing_id
        self.added = []
        self.flushed = False

    async def scalar(self, statement):
        return self.existing_id

    def add(self, value):
        self.added.append(value)

    async def flush(self):
        self.flushed = True


def test_outbox_dedupe_key_has_database_unique_constraint():
    constraints = [
        constraint for constraint in DiscordOutbox.__table__.constraints
        if isinstance(constraint, UniqueConstraint)
    ]
    assert any(
        [column.name for column in constraint.columns] == ["dedupe_key"]
        for constraint in constraints
    )


def test_price_alert_payload_is_serializable_and_contains_expected_fields():
    item = {
        "name": "Example Game",
        "store_url": "https://store.steampowered.com/app/123/",
        "final_cents": 499,
        "header_image": "https://cdn.example/image.jpg",
    }
    payload = build_guild_price_alert_payload(item, 599)
    assert payload["title"].endswith("Example Game")
    assert payload["url"] == item["store_url"]
    assert payload["thumbnail"] == item["header_image"]
    assert len(payload["fields"]) == 2


def test_enqueue_persists_delivery_intent_and_triggers_alert_atomically():
    session = FakeSession()
    alert = type("Alert", (), {
        "id": 42, "target_cents": 599, "triggered_at": None,
        "triggered_price_cents": None,
    })()
    config = type("Config", (), {"guild_id": 77, "channel_id": 88})()
    item = {
        "name": "Example Game",
        "store_url": "https://store.steampowered.com/app/123/",
        "final_cents": 499,
        "header_image": None,
    }

    queued = asyncio.run(enqueue_guild_price_alert(session, alert, config, item))

    assert queued is True
    assert session.flushed is True
    assert len(session.added) == 1
    assert session.added[0].dedupe_key == "guild-price-alert:42"
    assert session.added[0].status == "pending"
    assert alert.triggered_at is not None
    assert alert.triggered_price_cents == 499


def test_enqueue_does_not_duplicate_existing_delivery_key():
    session = FakeSession(existing_id=9)
    alert = type("Alert", (), {
        "id": 42, "target_cents": 599, "triggered_at": None,
        "triggered_price_cents": None,
    })()
    config = type("Config", (), {"guild_id": 77, "channel_id": 88})()
    item = {
        "name": "Example Game",
        "store_url": "https://store.steampowered.com/app/123/",
        "final_cents": 499,
        "header_image": None,
    }

    queued = asyncio.run(enqueue_guild_price_alert(session, alert, config, item))

    assert queued is False
    assert session.added == []
    assert alert.triggered_at is None

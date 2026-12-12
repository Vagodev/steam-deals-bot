import asyncio

from sqlalchemy import UniqueConstraint

from app.models import DiscordOutbox, DiscordOutboxState, DiscordOutboxAttempt, GuildConfig
from app.outbox import (
    build_guild_promotion_payload, enqueue_guild_promotion,
    outbox_backoff_seconds, OUTBOX_MAX_ATTEMPTS,
)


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









def test_promotion_payload_preserves_discount_and_image():
    item = {
        "name": "Example Game", "store_url": "https://store.steampowered.com/app/123/",
        "final_cents": 499, "original_cents": 999, "discount_percent": 50,
        "header_image": "https://cdn.example/image.jpg",
    }
    payload = build_guild_promotion_payload(item, historical_low=True)
    assert payload["kind"] == "promotion"
    assert "50% OFF" in payload["description"]
    assert payload["image"] == item["header_image"]
    assert any(field["name"] == "🏆 Histórico" for field in payload["fields"])




def test_enqueue_promotion_creates_durable_marker_and_outbox():
    session = FakeSession()
    config = type("Config", (), {"guild_id": 77, "channel_id": 88, "min_discount_percent": 0, "notify_free_games": True})()
    item = {
        "name": "Example Game", "app_id": 123, "store_url": "https://store.steampowered.com/app/123/",
        "final_cents": 499, "original_cents": 999, "discount_percent": 50, "header_image": None,
    }
    queued = asyncio.run(enqueue_guild_promotion(session, config, item, True))
    assert queued is True
    assert len(session.added) == 2
    assert session.added[0].discord_message_id is None
    assert session.added[1].dedupe_key.startswith("guild-promotion:77:123:")










def test_outbox_backoff_grows_exponentially_and_has_six_hour_cap():
    first = outbox_backoff_seconds(1, 10)
    second = outbox_backoff_seconds(2, 10)
    third = outbox_backoff_seconds(3, 10)
    capped = outbox_backoff_seconds(30, 10)
    assert 54 <= first <= 66
    assert second > first
    assert third > second
    assert 0 < capped <= 6 * 60 * 60


def test_outbox_backoff_jitter_is_stable_for_same_item_and_attempt():
    assert outbox_backoff_seconds(4, 123) == outbox_backoff_seconds(4, 123)
    assert outbox_backoff_seconds(4, 123) != outbox_backoff_seconds(4, 124)


def test_outbox_retry_limit_is_eight_attempts():
    assert OUTBOX_MAX_ATTEMPTS == 8


def test_outbox_state_uses_a_separate_table_and_does_not_change_legacy_columns():
    assert DiscordOutboxState.__tablename__ == "discord_outbox_state"
    assert "next_attempt_at" in DiscordOutboxState.__table__.columns
    assert "dead_at" in DiscordOutboxState.__table__.columns
    assert "next_attempt_at" not in DiscordOutbox.__table__.columns


def test_outbox_attempt_metrics_have_separate_persistent_table():
    assert DiscordOutboxAttempt.__tablename__ == "discord_outbox_attempts"
    assert {"outbox_id", "guild_id", "attempt_number", "outcome", "duration_ms", "error_class", "attempted_at"} <= set(DiscordOutboxAttempt.__table__.columns.keys())
    assert "duration_ms" in DiscordOutboxAttempt.__table__.columns











def test_outbox_error_code_preserves_discord_http_status():
    import discord
    from app.outbox import outbox_error_code
    error = discord.HTTPException(type("Response", (), {"status": 429, "reason": "Too Many Requests"})(), "rate limited")
    assert outbox_error_code(error) == "HTTPException_429"


def test_outbox_channel_resolution_preserves_underlying_error_class():
    from app.outbox import ChannelResolutionError, outbox_error_code
    error = ChannelResolutionError("Forbidden")
    assert outbox_error_code(error) == "Forbidden"


def test_guild_config_contains_only_active_publishing_controls():
    columns = set(GuildConfig.__table__.columns.keys())
    assert {"guild_id", "channel_id", "notifications_enabled", "updated_at"} <= columns
    assert {"min_discount_percent", "notify_free_games"}.isdisjoint(columns)

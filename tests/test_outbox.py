import asyncio

from sqlalchemy import UniqueConstraint

from app.models import DiscordOutbox, DiscordOutboxState, DiscordOutboxAttempt
from app.outbox import (
    build_guild_price_alert_payload, build_guild_promotion_payload,
    build_guild_price_change_payload, enqueue_guild_price_alert, enqueue_legacy_promotion,
    enqueue_guild_promotion, enqueue_guild_price_change,
    outbox_backoff_seconds, is_permanent_outbox_error, OUTBOX_MAX_ATTEMPTS,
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


def test_price_change_payload_contains_delta_and_event_kind():
    event = type("Event", (), {
        "event_type": "price_drop", "previous_cents": 1000, "current_cents": 800,
    })()
    item = {"name": "Example Game", "store_url": "https://store.steampowered.com/app/123/", "header_image": None}
    payload = build_guild_price_change_payload(item, event)
    assert payload["kind"] == "price_change"
    assert "Queda de preço" in payload["title"]
    assert any(field["name"] == "Variação" and "20.0%" in field["value"] for field in payload["fields"])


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


def test_enqueue_price_change_creates_durable_marker_and_outbox():
    session = FakeSession()
    config = type("Config", (), {"guild_id": 77, "channel_id": 88})()
    event = type("Event", (), {
        "id": 55, "event_type": "new_low", "previous_cents": 1000, "current_cents": 800,
    })()
    item = {"name": "Example Game", "store_url": "https://store.steampowered.com/app/123/", "header_image": None}
    queued = asyncio.run(enqueue_guild_price_change(session, config, item, event))
    assert queued is True
    assert len(session.added) == 2
    assert session.added[0].event_id == 55
    assert session.added[1].dedupe_key == "guild-price-change:77:55"



def test_legacy_promotion_is_enqueued_without_guild_config():
    session = FakeSession()
    item = {
        "name": "Example Game", "app_id": 123,
        "store_url": "https://store.steampowered.com/app/123/",
        "final_cents": 499, "original_cents": 999, "discount_percent": 50,
        "header_image": None,
    }
    queued = asyncio.run(enqueue_legacy_promotion(session, 888, item, True))
    assert queued is True
    assert len(session.added) == 2
    marker, outbox = session.added
    assert marker.app_id == 123
    assert marker.offer_key == "123:499:50"
    assert marker.discord_message_id is None
    assert outbox.guild_id == 0
    assert outbox.channel_id == 888
    assert outbox.dedupe_key == "legacy-promotion:123:123:499:50"
    assert '"notification_type": "legacy_promotion"' in outbox.payload


def test_legacy_promotion_does_not_enqueue_existing_notification():
    session = FakeSession(existing_id=7)
    item = {
        "name": "Example Game", "app_id": 123,
        "store_url": "https://store.steampowered.com/app/123/",
        "final_cents": 499, "original_cents": 999, "discount_percent": 50,
        "header_image": None,
    }
    queued = asyncio.run(enqueue_legacy_promotion(session, 888, item))
    assert queued is False
    assert session.added == []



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



def test_outbox_diagnostic_detects_missing_permissions():
    from app.outbox import diagnose_outbox_guild
    result = diagnose_outbox_guild({"Forbidden": 2}, pending=1)
    assert result["severity"] == "critical"
    assert result["label"] == "Permissão insuficiente"
    assert "Enviar mensagens" in result["recommendation"]


def test_outbox_diagnostic_does_not_confuse_rate_limit_with_permissions():
    from app.outbox import diagnose_outbox_guild
    result = diagnose_outbox_guild({"HTTPException_429": 3}, pending=2)
    assert result["severity"] == "info"
    assert result["label"] == "Rate limit"
    assert "Não altere permissões" in result["recommendation"]


def test_outbox_diagnostic_treats_not_found_as_ambiguous_channel_issue():
    from app.outbox import diagnose_outbox_guild
    result = diagnose_outbox_guild({"NotFound": 1}, dead=1)
    assert result["severity"] == "warning"
    assert "pode ter sido removido ou estar inacessível" in result["diagnosis"]


def test_outbox_diagnostic_flags_repeated_unknown_failures():
    from app.outbox import diagnose_outbox_guild
    result = diagnose_outbox_guild({"SomeNetworkError": 3}, pending=1)
    assert result["label"] == "Falhas recorrentes"
    assert result["severity"] == "warning"


def test_outbox_error_code_preserves_discord_http_status():
    import discord
    from app.outbox import outbox_error_code
    error = discord.HTTPException(type("Response", (), {"status": 429, "reason": "Too Many Requests"})(), "rate limited")
    assert outbox_error_code(error) == "HTTPException_429"


def test_outbox_channel_resolution_preserves_underlying_error_class():
    from app.outbox import ChannelResolutionError, outbox_error_code
    error = ChannelResolutionError("Forbidden")
    assert outbox_error_code(error) == "Forbidden"



def test_discord_connection_diagnostic_reports_disabled_integration():
    from app.outbox import diagnose_discord_connection
    result = diagnose_discord_connection(False, False)
    assert result["status"] == "disabled"
    assert result["latency_ms"] is None


def test_discord_connection_diagnostic_reports_disconnected_client():
    from app.outbox import diagnose_discord_connection
    result = diagnose_discord_connection(True, False)
    assert result["status"] == "disconnected"
    assert "indisponibilidade global" in result["detail"]


def test_discord_connection_diagnostic_reports_live_latency_and_guilds():
    from app.outbox import diagnose_discord_connection
    result = diagnose_discord_connection(True, True, 0.0425, 7)
    assert result["status"] == "online"
    assert result["latency_ms"] == 42.5
    assert result["guild_count"] == 7
    assert "não confirma permissões individuais" in result["detail"]


def test_channel_permission_diagnostic_accepts_required_text_channel_permissions():
    from types import SimpleNamespace
    from app.outbox import diagnose_channel_permissions
    result = diagnose_channel_permissions(SimpleNamespace(
        view_channel=True, send_messages=True, embed_links=True
    ))
    assert result["status"] == "ok"
    assert result["can_send_embeds"] is True
    assert result["missing"] == []


def test_channel_permission_diagnostic_lists_missing_permissions():
    from types import SimpleNamespace
    from app.outbox import diagnose_channel_permissions
    result = diagnose_channel_permissions(SimpleNamespace(
        view_channel=True, send_messages=False, embed_links=False
    ))
    assert result["status"] == "missing_permissions"
    assert result["missing"] == ["Enviar mensagens", "Incorporar links"]
    assert result["can_send_embeds"] is False


def test_thread_permission_diagnostic_uses_send_messages_in_threads():
    from types import SimpleNamespace
    from app.outbox import diagnose_channel_permissions
    result = diagnose_channel_permissions(SimpleNamespace(
        view_channel=True, send_messages=True, send_messages_in_threads=False, embed_links=True
    ), is_thread=True)
    assert result["missing"] == ["Enviar mensagens em threads"]


def test_channel_permission_history_calculates_recovered_downtime():
    from datetime import datetime, timezone, timedelta
    from app.outbox import summarize_channel_permission_history
    start = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)
    records = [
        {"guild_id": 1, "channel_id": 2, "status": "missing_permissions", "checked_at": start, "missing_permissions": "Enviar mensagens"},
        {"guild_id": 1, "channel_id": 2, "status": "forbidden", "checked_at": start + timedelta(minutes=5), "missing_permissions": ""},
        {"guild_id": 1, "channel_id": 2, "status": "ok", "checked_at": start + timedelta(minutes=17), "missing_permissions": ""},
    ]
    incidents = summarize_channel_permission_history(records, start + timedelta(minutes=20))
    assert len(incidents) == 1
    assert incidents[0]["status"] == "recovered"
    assert incidents[0]["duration_seconds"] == 17 * 60
    assert incidents[0]["last_failure_status"] == "forbidden"


def test_channel_permission_history_keeps_ongoing_incident_open():
    from datetime import datetime, timezone, timedelta
    from app.outbox import summarize_channel_permission_history
    start = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)
    records = [{"guild_id": 1, "channel_id": 2, "status": "not_found", "checked_at": start, "missing_permissions": ""}]
    incidents = summarize_channel_permission_history(records, start + timedelta(minutes=9))
    assert incidents[0]["status"] == "ongoing"
    assert incidents[0]["duration_seconds"] == 9 * 60
    assert incidents[0]["ended_at"] is None

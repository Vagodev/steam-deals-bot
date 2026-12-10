from datetime import datetime, timedelta, timezone

from app.health import scanner_is_stale


def test_scanner_waiting_for_first_cycle_is_not_stale_during_grace():
    now = datetime.now(timezone.utc)
    assert not scanner_is_stale(now, None, now - timedelta(minutes=5), now, 1800)


def test_scanner_first_cycle_running_past_deadline_is_stale():
    now = datetime.now(timezone.utc)
    assert scanner_is_stale(now, None, now - timedelta(minutes=31), now, 1800)


def test_scanner_uses_last_successful_cycle_deadline():
    now = datetime.now(timezone.utc)
    assert scanner_is_stale(now, now - timedelta(minutes=31), now - timedelta(seconds=10), now, 1800)
    assert not scanner_is_stale(now, now - timedelta(minutes=10), now - timedelta(seconds=5), now, 1800)


def test_scanner_never_started_gets_startup_grace():
    now = datetime.now(timezone.utc)
    assert not scanner_is_stale(now, None, None, now - timedelta(minutes=5), 1800)
    assert scanner_is_stale(now, None, None, now - timedelta(minutes=31), 1800)

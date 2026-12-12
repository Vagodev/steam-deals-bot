import pytest
from pydantic import ValidationError

from app.config import Settings
from app.security import is_same_origin_request, apply_security_headers, SECURITY_HEADERS


def test_same_origin_accepts_matching_origin_and_host():
    assert is_same_origin_request("https://dashboard.example.com", None, "dashboard.example.com")


def test_same_origin_accepts_matching_referer_when_origin_is_absent():
    assert is_same_origin_request(None, "https://dashboard.example.com/login", "dashboard.example.com")


def test_same_origin_rejects_cross_origin_and_missing_headers():
    assert not is_same_origin_request("https://attacker.example", None, "dashboard.example.com")
    assert not is_same_origin_request(None, None, "dashboard.example.com")
    assert not is_same_origin_request("not-a-url", None, "dashboard.example.com")


def test_settings_reject_known_placeholder_session_secret():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, session_secret="replace-with-a-long-random-secret")


def test_settings_reject_known_placeholder_dashboard_password():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, dashboard_password="change-this-long-password")



def test_security_headers_are_applied_to_responses():
    from starlette.responses import Response

    response = apply_security_headers(Response())
    for name, value in SECURITY_HEADERS.items():
        assert response.headers[name] == value


def test_allowed_hosts_setting_is_split_and_trimmed():
    settings = Settings(_env_file=None, allowed_hosts="example.com, localhost,127.0.0.1")
    assert settings.allowed_host_list == ["example.com", "localhost", "127.0.0.1"]

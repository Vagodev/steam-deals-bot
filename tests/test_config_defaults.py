from app.config import Settings


def test_max_scan_pages_default_matches_documented_default():
    settings = Settings(_env_file=None)
    assert settings.max_scan_pages == 10

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field
import secrets

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    discord_token: str = ""
    discord_channel_id: int = 0
    discord_guild_id: int = 0
    database_url: str = "sqlite+aiosqlite:///./steamdeals.db"
    dashboard_username: str = "admin"
    dashboard_password: str = ""
    session_secret: str = Field(default_factory=lambda: secrets.token_urlsafe(48), min_length=32)
    cookie_secure: bool = True
    steam_country: str = "br"
    steam_language: str = "brazilian"
    scan_interval_seconds: int = Field(default=900, ge=60)
    max_scan_pages: int = Field(default=10, ge=1, le=100)
    page_size: int = Field(default=50, ge=10, le=100)
    request_delay_seconds: float = Field(default=1.2, ge=0.2)
    http_timeout_seconds: float = 25
    min_discount_percent: int = Field(default=1, ge=0, le=100)
    notify_free_games: bool = True
    historical_low_alerts: bool = True
    timezone: str = "America/Sao_Paulo"
    log_level: str = "INFO"

settings = Settings()

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, field_validator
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
    itad_api_key: str = ""
    scan_interval_seconds: int = Field(default=900, ge=60)
    max_scan_pages: int = Field(default=10, ge=1, le=100)
    page_size: int = Field(default=50, ge=10, le=100)
    request_delay_seconds: float = Field(default=1.2, ge=0.2)
    http_timeout_seconds: float = 25
    appdetails_requests_per_window: int = Field(default=120, ge=1, le=120)
    appdetails_window_seconds: int = Field(default=300, ge=300, le=3600)
    appdetails_min_interval_seconds: float = Field(default=2.0, ge=2.0, le=60.0)
    appdetails_cycle_timeout_seconds: int = Field(default=480, ge=30, le=480)
    appdetails_max_retries: int = Field(default=2, ge=0, le=2)
    appdetails_batch_prices_enabled: bool = False
    appdetails_batch_size: int = Field(default=5, ge=2, le=5)
    min_discount_percent: int = Field(default=1, ge=0, le=100)
    notify_free_games: bool = True
    historical_low_alerts: bool = True
    timezone: str = "America/Sao_Paulo"
    log_level: str = "INFO"
    allowed_hosts: str = "steam-deals-bot-production.up.railway.app,localhost,127.0.0.1"

    @property
    def allowed_host_list(self) -> list[str]:
        return [host.strip() for host in self.allowed_hosts.split(",") if host.strip()]

    @field_validator("session_secret")
    @classmethod
    def reject_placeholder_session_secret(cls, value: str) -> str:
        if value.strip().lower() in {
            "replace-with-a-long-random-secret",
            "replace-with-a-generated-secret",
            "change-this-secret-in-production",
        }:
            raise ValueError("SESSION_SECRET deve ser exclusivo e aleatório; substitua o valor de exemplo.")
        return value

    @field_validator("dashboard_password")
    @classmethod
    def reject_placeholder_dashboard_password(cls, value: str) -> str:
        if value.strip().lower() in {"change-me", "change-this-long-password", "admin", "password"}:
            raise ValueError("DASHBOARD_PASSWORD não pode usar uma senha padrão ou de exemplo.")
        return value

settings = Settings()

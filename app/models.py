from datetime import datetime, timezone
from sqlalchemy import String, Integer, Boolean, DateTime, ForeignKey, BigInteger, UniqueConstraint, Text, Float
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db import Base

def utcnow():
    return datetime.now(timezone.utc)

class Game(Base):
    __tablename__ = "games"
    app_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(String(300), index=True)
    header_image: Mapped[str | None] = mapped_column(Text, nullable=True)
    store_url: Mapped[str] = mapped_column(Text)
    categories: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    popular_tags: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    genres: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    itad_tags: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    itad_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    genres_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    popular_tags_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    popular_tags_status: Mapped[str] = mapped_column(String(16), default="unknown", nullable=False)
    lowest_price_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    offers = relationship("Offer", back_populates="game")

class Offer(Base):
    __tablename__ = "offers"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    app_id: Mapped[int] = mapped_column(ForeignKey("games.app_id"), index=True)
    original_cents: Mapped[int] = mapped_column(Integer, default=0)
    final_cents: Mapped[int] = mapped_column(Integer, default=0)
    discount_percent: Mapped[int] = mapped_column(Integer, default=0)
    is_free: Mapped[bool] = mapped_column(Boolean, default=False)
    is_historical_low: Mapped[bool] = mapped_column(Boolean, default=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    game = relationship("Game", back_populates="offers")

class PriceObservation(Base):
    __tablename__ = "price_history"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    app_id: Mapped[int] = mapped_column(ForeignKey("games.app_id"), index=True)
    final_cents: Mapped[int] = mapped_column(Integer)
    original_cents: Mapped[int] = mapped_column(Integer)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    app_id: Mapped[int] = mapped_column(BigInteger, index=True)
    offer_key: Mapped[str] = mapped_column(String(100), index=True)
    discord_message_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

class TrackedGame(Base):
    __tablename__ = "tracked_games"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    app_id: Mapped[int] = mapped_column(ForeignKey("games.app_id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("user_id", "app_id", name="uq_user_tracked_game"),)

class GuildConfig(Base):
    """Configuração independente de alertas para cada servidor Discord."""
    __tablename__ = "guild_configs"
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    min_discount_percent: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    notify_free_games: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notifications_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

class GuildNotification(Base):
    """Deduplicação de alertas por servidor (um servidor não bloqueia outro)."""
    __tablename__ = "guild_notifications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    app_id: Mapped[int] = mapped_column(BigInteger, index=True)
    offer_key: Mapped[str] = mapped_column(String(100), index=True)
    discord_message_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("guild_id", "app_id", "offer_key", name="uq_guild_offer_notification"),)


class DashboardFavorite(Base):
    """Favoritos persistentes do painel administrativo, independentes do Discord."""
    __tablename__ = "dashboard_favorites"
    app_id: Mapped[int] = mapped_column(ForeignKey("games.app_id"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    game = relationship("Game")


class PriceAlert(Base):
    """Alerta de preço-alvo criado no painel administrativo."""
    __tablename__ = "price_alerts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    app_id: Mapped[int] = mapped_column(ForeignKey("games.app_id"), index=True)
    target_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    triggered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    triggered_price_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    game = relationship("Game")


class GuildPriceAlert(Base):
    """Alerta de preço criado por um servidor Discord."""
    __tablename__ = "guild_price_alerts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    app_id: Mapped[int] = mapped_column(ForeignKey("games.app_id"), index=True, nullable=False)
    target_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    triggered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    triggered_price_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)



class DashboardWatch(Base):
    """Jogos acompanhados explicitamente pelo painel administrativo."""
    __tablename__ = "dashboard_watches"
    app_id: Mapped[int] = mapped_column(ForeignKey("games.app_id"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    game = relationship("Game")


class WatchPriceEvent(Base):
    """Notificação gerada quando o preço de um jogo acompanhado muda."""
    __tablename__ = "watch_price_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    app_id: Mapped[int] = mapped_column(ForeignKey("games.app_id"), index=True, nullable=False)
    event_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    previous_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    current_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    game = relationship("Game")


class GuildWatchedGame(Base):
    """Jogos acompanhados por servidor para alertas de variação de preço."""
    __tablename__ = "guild_watched_games"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    app_id: Mapped[int] = mapped_column(ForeignKey("games.app_id"), index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("guild_id", "app_id", name="uq_guild_watched_game"),)


class GuildPriceChangePreference(Base):
    """Preferências independentes de variação de preço por servidor."""
    __tablename__ = "guild_price_change_preferences"
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    notify_drops: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notify_new_lows: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notify_rises: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    min_change_percent: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class GuildPriceChangeNotification(Base):
    """Deduplicação do envio de cada evento de preço por servidor."""
    __tablename__ = "guild_price_change_notifications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    event_id: Mapped[int] = mapped_column(ForeignKey("watch_price_events.id"), index=True, nullable=False)
    discord_message_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("guild_id", "event_id", name="uq_guild_price_change_event"),)


class OperationalEvent(Base):
    """Registro persistente e sanitizado de eventos operacionais."""
    __tablename__ = "operational_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    severity: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    message: Mapped[str] = mapped_column(String(300), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class OperationalAlertConfig(Base):
    """Thresholds configurable from the administrative dashboard."""
    __tablename__ = "operational_alert_config"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    scanner_stale_multiplier: Mapped[float] = mapped_column(Float, default=2.0, nullable=False)
    consecutive_error_threshold: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    discord_grace_seconds: Mapped[int] = mapped_column(Integer, default=120, nullable=False)


class OperationalAlert(Base):
    """Current and resolved operational alerts, deduplicated by alert key."""
    __tablename__ = "operational_alerts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    alert_key: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    source: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(10), nullable=False)
    message: Mapped[str] = mapped_column(String(300), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OperationalAlertRead(Base):
    """Acknowledgement state kept separately to avoid altering the alert table."""
    __tablename__ = "operational_alert_reads"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    alert_id: Mapped[int] = mapped_column(ForeignKey("operational_alerts.id", ondelete="CASCADE"), unique=True, nullable=False, index=True)
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)



class DiscordOutbox(Base):
    """Entrega durável de mensagens Discord; criada antes de qualquer envio externo."""
    __tablename__ = "discord_outbox"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dedupe_key: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    discord_message_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DiscordOutboxState(Base):
    """Agendamento de tentativas e estado de dead-letter sem alterar discord_outbox."""
    __tablename__ = "discord_outbox_state"
    outbox_id: Mapped[int] = mapped_column(ForeignKey("discord_outbox.id", ondelete="CASCADE"), primary_key=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    dead_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DiscordOutboxAttempt(Base):
    """Resultado de cada tentativa concluída de entrega Discord."""
    __tablename__ = "discord_outbox_attempts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    outbox_id: Mapped[int] = mapped_column(ForeignKey("discord_outbox.id", ondelete="CASCADE"), index=True, nullable=False)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    outcome: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_class: Mapped[str | None] = mapped_column(String(100), nullable=True)
    attempted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True, nullable=False)


class ChannelPermissionCheck(Base):
    """Snapshot imutável de uma verificação manual de permissões Discord."""
    __tablename__ = "channel_permission_checks"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    channel_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    channel_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    missing_permissions: Mapped[str] = mapped_column(Text, default="", nullable=False)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True, nullable=False)


class CurrentPromotion(Base):
    """Snapshot das promoções atualmente encontradas na Steam."""
    __tablename__ = "current_promotions"
    app_id: Mapped[int] = mapped_column(ForeignKey("games.app_id"), primary_key=True)
    original_cents: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    final_cents: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    discount_percent: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_free: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    game = relationship("Game")


class CurrentFreePromotion(Base):
    """Snapshot de ofertas temporariamente gratuitas, separado dos descontos comuns."""
    __tablename__ = "current_free_promotions"
    app_id: Mapped[int] = mapped_column(ForeignKey("games.app_id"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    original_cents: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    game = relationship("Game")


class MaintenanceState(Base):
    """Controle persistente de rotinas periódicas de manutenção."""
    __tablename__ = "maintenance_state"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[str] = mapped_column(String(120), nullable=False)


class DashboardLoginAttempt(Base):
    """Persistent failed login attempts shared by all application replicas."""
    __tablename__ = "dashboard_login_attempts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_key_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    attempted_at: Mapped[float] = mapped_column(Float, index=True, nullable=False)

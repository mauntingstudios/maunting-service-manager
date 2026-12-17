"""Datenmodelle fuer Monitoring, Wartungsfenster, Alarmkanaele und Statusseiten.

Alle Tabellen sind so angelegt, dass Guardian-Probes (4.2), Wartungsmodus (4.3),
Alarm-Pipeline (4.4) und die oeffentlichen SSR-Statusseiten (4.5) direkt darauf
aufsetzen koennen. Aufbewahrungsfristen stehen als Panel-Einstellungen
(``monitoring_*_retention_days``), die Job-Logik kommt in 4.2.
"""

from __future__ import annotations

from datetime import datetime, timezone
import uuid as uuid_module

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


MONITORING_SCOPES = ("customer", "operator")
MONITORING_PROBE_TYPES = (
    "http",
    "tcp",
    "udp_mapping",
    "process",
    "minecraft_status",
    "minecraft_query",
    "source_query",
    "health_check",
    "node_check",
    "module_check",
)
MONITORING_MAINTENANCE_SCOPES = ("server", "node", "component", "panel")
MONITORING_MAINTENANCE_STATUSES = ("scheduled", "active", "ended", "cancelled")
MONITORING_ALERT_CHANNEL_TYPES = ("email", "discord_webhook")
MONITORING_INCIDENT_STATUSES = ("investigating", "identified", "monitoring", "resolved")
MONITORING_INCIDENT_IMPACTS = ("none", "minor", "major", "critical")
MONITORING_ALERT_EVENTS = (
    "outage",
    "degraded",
    "recovery",
    "maintenance_start",
    "maintenance_end",
    "test",
)
MONITORING_ALERT_DELIVERY_STATUSES = ("pending", "sent", "failed", "skipped")

#: AAD fuer die verschluesselte Discord-Webhook-URL. Die URL wird nie im
#: Klartext gespeichert und nie geloggt.
ALERT_WEBHOOK_URL_AAD = "msm:monitoring:alert_channel:webhook_url"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _sql_in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


class MonitoringStatusPage(Base):
    """Oeffentliche Statusseite: genau eine je Nutzerkonto plus eine Betreiber-Seite."""

    __tablename__ = "monitoring_status_pages"
    __table_args__ = (
        CheckConstraint(
            f"scope IN ({_sql_in(MONITORING_SCOPES)})",
            name="ck_monitoring_status_pages_scope",
        ),
        CheckConstraint(
            "(scope = 'operator' AND owner_user_id IS NULL) OR "
            "(scope = 'customer' AND owner_user_id IS NOT NULL)",
            name="ck_monitoring_status_pages_owner_scope",
        ),
        CheckConstraint(
            "custom_domain IS NULL OR length(custom_domain) > 0",
            name="ck_monitoring_status_pages_custom_domain",
        ),
        Index(
            "uq_monitoring_status_pages_customer",
            "owner_user_id",
            unique=True,
            postgresql_where=text("owner_user_id IS NOT NULL"),
        ),
        Index(
            "uq_monitoring_status_pages_slug",
            "slug",
            unique=True,
            postgresql_where=text("slug IS NOT NULL"),
        ),
        Index(
            "uq_monitoring_status_pages_custom_domain",
            "custom_domain",
            unique=True,
            postgresql_where=text("custom_domain IS NOT NULL"),
        ),
        CheckConstraint(
            "(alert_failure_threshold IS NULL OR (alert_failure_threshold >= 1 AND alert_failure_threshold <= 100)) AND "
            "(alert_recovery_threshold IS NULL OR (alert_recovery_threshold >= 1 AND alert_recovery_threshold <= 100)) AND "
            "(alert_cooldown_seconds IS NULL OR (alert_cooldown_seconds >= 0 AND alert_cooldown_seconds <= 86400))",
            name="ck_monitoring_status_pages_alert_thresholds",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    scope: Mapped[str] = mapped_column(String(16), default="customer", nullable=False)
    slug: Mapped[str | None] = mapped_column(String(64), nullable=True)
    title: Mapped[str | None] = mapped_column(String(160), nullable=True)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    published: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    auto_subdomain: Mapped[str | None] = mapped_column(String(255), nullable=True)
    custom_domain: Mapped[str | None] = mapped_column(String(253), nullable=True)
    custom_domain_verified: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    custom_domain_verification_token: Mapped[str | None] = mapped_column(
        String(128), nullable=True
    )
    alert_failure_threshold: Mapped[int | None] = mapped_column(Integer, nullable=True)
    alert_recovery_threshold: Mapped[int | None] = mapped_column(Integer, nullable=True)
    alert_cooldown_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now, nullable=False
    )


class MonitoringTarget(Base):
    """Ein Pruefziel: Kunden-Server (Agent-Probe) oder Betreiber-Pruefpunkt."""

    __tablename__ = "monitoring_targets"
    __table_args__ = (
        CheckConstraint(
            f"scope IN ({_sql_in(MONITORING_SCOPES)})",
            name="ck_monitoring_targets_scope",
        ),
        CheckConstraint(
            f"probe_type IN ({_sql_in(MONITORING_PROBE_TYPES)})",
            name="ck_monitoring_targets_probe_type",
        ),
        CheckConstraint(
            "(scope = 'customer' AND user_id IS NOT NULL) OR "
            "(scope = 'operator' AND user_id IS NULL)",
            name="ck_monitoring_targets_owner_scope",
        ),
        CheckConstraint(
            "check_interval_seconds IS NULL OR check_interval_seconds > 0",
            name="ck_monitoring_targets_interval",
        ),
        CheckConstraint(
            "timeout_seconds > 0 AND timeout_seconds <= 300",
            name="ck_monitoring_targets_timeout",
        ),
        CheckConstraint(
            "target_port IS NULL OR (target_port > 0 AND target_port <= 65535)",
            name="ck_monitoring_targets_port",
        ),
        Index("ix_monitoring_targets_user", "user_id"),
        Index("ix_monitoring_targets_server", "server_id"),
        Index("ix_monitoring_targets_status_page", "status_page_id"),
        Index("ix_monitoring_targets_enabled", "enabled"),
        Index(
            "uq_monitoring_targets_operator_key",
            "target_key",
            unique=True,
            postgresql_where=text("target_key IS NOT NULL"),
        ),
        CheckConstraint(
            "(alert_failure_threshold IS NULL OR (alert_failure_threshold >= 1 AND alert_failure_threshold <= 100)) AND "
            "(alert_recovery_threshold IS NULL OR (alert_recovery_threshold >= 1 AND alert_recovery_threshold <= 100)) AND "
            "(alert_cooldown_seconds IS NULL OR (alert_cooldown_seconds >= 0 AND alert_cooldown_seconds <= 86400))",
            name="ck_monitoring_targets_alert_thresholds",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(String(16), default="customer", nullable=False)
    probe_type: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # Stabiler Schluessel fuer automatisch verwaltete Betreiber-Pruefpunkte
    # (z. B. core:database, node:3:heartbeat, module:search). Frei anlegbare
    # Endpunkte tragen NULL.
    target_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    server_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("servers.id", ondelete="CASCADE"), nullable=True
    )
    node_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("nodes.id", ondelete="SET NULL"), nullable=True
    )
    status_page_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("monitoring_status_pages.id", ondelete="SET NULL"),
        nullable=True,
    )
    public_visible: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    target_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    target_host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    target_port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    check_interval_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Letzter Probenstand (von 4.2 fuer Statusanzeige und Scheduling gepflegt).
    last_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    last_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_success: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    alert_failure_threshold: Mapped[int | None] = mapped_column(Integer, nullable=True)
    alert_recovery_threshold: Mapped[int | None] = mapped_column(Integer, nullable=True)
    alert_cooldown_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now, nullable=False
    )


class MonitoringMaintenanceWindow(Base):
    """Wartungsfenster fuer Server, Node, Komponente oder das ganze Panel."""

    __tablename__ = "monitoring_maintenance_windows"
    __table_args__ = (
        CheckConstraint(
            f"scope IN ({_sql_in(MONITORING_MAINTENANCE_SCOPES)})",
            name="ck_monitoring_maintenance_windows_scope",
        ),
        CheckConstraint(
            f"status IN ({_sql_in(MONITORING_MAINTENANCE_STATUSES)})",
            name="ck_monitoring_maintenance_windows_status",
        ),
        CheckConstraint(
            "ends_at IS NULL OR ends_at > starts_at",
            name="ck_monitoring_maintenance_windows_range",
        ),
        CheckConstraint(
            "(scope = 'server' AND server_id IS NOT NULL) OR "
            "(scope = 'node' AND node_id IS NOT NULL) OR "
            "(scope = 'component' AND component_key IS NOT NULL) OR "
            "(scope = 'panel')",
            name="ck_monitoring_maintenance_windows_target",
        ),
        Index("ix_monitoring_maintenance_windows_status_start", "status", "starts_at"),
        Index("ix_monitoring_maintenance_windows_server", "server_id"),
        Index("ix_monitoring_maintenance_windows_node", "node_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    server_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("servers.id", ondelete="CASCADE"), nullable=True
    )
    node_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("nodes.id", ondelete="SET NULL"), nullable=True
    )
    component_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    public_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    operator_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(16), default="scheduled", nullable=False
    )
    restart_on_end: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    # Nur fuer Node-Wartung: laufende Server der Node beim Start sauber stoppen.
    shutdown_servers: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now, nullable=False
    )


class MonitoringAlertChannel(Base):
    """Alarmkanal (E-Mail oder Discord-Webhook) fuer Kunden oder den Betreiber.

    Die Webhook-URL wird ausschliesslich verschluesselt ueber ``DisClient``
    gespeichert und nie geloggt. Zugriff nur ueber die Properties
    ``webhook_url``/``webhook_url_encrypted``.
    """

    __tablename__ = "monitoring_alert_channels"
    __table_args__ = (
        CheckConstraint(
            f"scope IN ({_sql_in(MONITORING_SCOPES)})",
            name="ck_monitoring_alert_channels_scope",
        ),
        CheckConstraint(
            f"channel_type IN ({_sql_in(MONITORING_ALERT_CHANNEL_TYPES)})",
            name="ck_monitoring_alert_channels_type",
        ),
        CheckConstraint(
            "(scope = 'operator' AND owner_user_id IS NULL) OR "
            "(scope = 'customer' AND owner_user_id IS NOT NULL)",
            name="ck_monitoring_alert_channels_owner_scope",
        ),
        CheckConstraint(
            "(channel_type = 'email' AND email_address IS NOT NULL) OR "
            "(channel_type = 'discord_webhook' AND webhook_url_encrypted IS NOT NULL)",
            name="ck_monitoring_alert_channels_target",
        ),
        Index("ix_monitoring_alert_channels_owner", "owner_user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(String(16), default="customer", nullable=False)
    owner_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    channel_type: Mapped[str] = mapped_column(String(24), nullable=False)
    label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    email_address: Mapped[str | None] = mapped_column(String(254), nullable=True)
    webhook_url_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_tested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now, nullable=False
    )

    @property
    def webhook_url(self) -> str | None:
        if not self.webhook_url_encrypted:
            return None
        from services.dis_client import DisClient

        return DisClient.decrypt(self.webhook_url_encrypted, aad=ALERT_WEBHOOK_URL_AAD)

    @webhook_url.setter
    def webhook_url(self, value: str | None) -> None:
        clean = (value or "").strip()
        if not clean:
            self.webhook_url_encrypted = None
            return
        from services.dis_client import DisClient

        self.webhook_url_encrypted = DisClient.encrypt(
            clean, aad=ALERT_WEBHOOK_URL_AAD
        )

    def __repr__(self) -> str:  # niemand soll die URL versehentlich loggen
        return (
            f"<MonitoringAlertChannel id={self.id} scope={self.scope!r} "
            f"type={self.channel_type!r}>"
        )


class MonitoringAlertState(Base):
    """Hysterese-, Cooldown- und Deduplizierungszustand je Pruefziel."""

    __tablename__ = "monitoring_alert_states"
    __table_args__ = (
        CheckConstraint(
            "consecutive_failures >= 0 AND consecutive_successes >= 0",
            name="ck_monitoring_alert_states_counters",
        ),
        Index("ix_monitoring_alert_states_outage", "outage_active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    target_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("monitoring_targets.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    consecutive_successes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    outage_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    outage_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    outage_alert_sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    degraded_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_alert_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_alert_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_recovery_alert_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now, nullable=False
    )


class MonitoringAlertDelivery(Base):
    """Zustellprotokoll eines Alarms (E-Mail oder Discord-Webhook).

    Enthaelt nie die Webhook-URL und keine rohen Fehlermeldungen mit Adressen.
    """

    __tablename__ = "monitoring_alert_deliveries"
    __table_args__ = (
        CheckConstraint(
            f"event_type IN ({_sql_in(MONITORING_ALERT_EVENTS)})",
            name="ck_monitoring_alert_deliveries_event_type",
        ),
        CheckConstraint(
            f"status IN ({_sql_in(MONITORING_ALERT_DELIVERY_STATUSES)})",
            name="ck_monitoring_alert_deliveries_status",
        ),
        Index(
            "ix_monitoring_alert_deliveries_channel_created",
            "channel_id",
            "created_at",
        ),
        Index(
            "ix_monitoring_alert_deliveries_scope_created",
            "scope",
            "created_at",
        ),
        Index("ix_monitoring_alert_deliveries_target", "target_id"),
        Index(
            "uq_monitoring_alert_deliveries_dedup",
            "dedup_key",
            unique=True,
            postgresql_where=text("dedup_key IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("monitoring_alert_channels.id", ondelete="SET NULL"),
        nullable=True,
    )
    channel_type: Mapped[str] = mapped_column(String(24), nullable=False)
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    owner_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    target_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("monitoring_targets.id", ondelete="SET NULL"),
        nullable=True,
    )
    maintenance_window_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("monitoring_maintenance_windows.id", ondelete="SET NULL"),
        nullable=True,
    )
    status_incident_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("monitoring_status_incidents.id", ondelete="SET NULL"),
        nullable=True,
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    subject: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    response_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    dedup_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class MonitoringProbeSample(Base):
    """Rohprobe eines Pruefziels (kurzlebig, Aufbewahrung einstellbar)."""

    __tablename__ = "monitoring_probe_samples"
    __table_args__ = (
        CheckConstraint(
            "latency_ms IS NULL OR latency_ms >= 0",
            name="ck_monitoring_probe_samples_latency",
        ),
        CheckConstraint(
            "source IN ('agent', 'panel')",
            name="ck_monitoring_probe_samples_source",
        ),
        Index("ix_monitoring_probe_samples_target_time", "target_id", "checked_at"),
        Index(
            "uq_monitoring_probe_samples_uid",
            "sample_uid",
            unique=True,
            postgresql_where=text("sample_uid IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=True
    )
    target_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("monitoring_targets.id", ondelete="CASCADE"),
        nullable=False,
    )
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    # Idempotente Kennung einer Agent-Probe (verhindert Doppel-Eintraege beim
    # erneuten Abholen desselben Pufferfensters). Panel-Proben tragen NULL.
    sample_uid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    maintenance: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    source: Mapped[str] = mapped_column(String(16), default="agent", nullable=False)


class MonitoringRollupHourly(Base):
    """Stunden-Verdichtung (Erfolgsrate, Latenz, Ausfall-/Wartungsminuten)."""

    __tablename__ = "monitoring_rollups_hourly"
    __table_args__ = (
        UniqueConstraint(
            "target_id", "bucket_start", name="uq_monitoring_rollups_hourly_target_bucket"
        ),
        CheckConstraint(
            "probe_count >= 0 AND success_count >= 0 AND success_count <= probe_count",
            name="ck_monitoring_rollups_hourly_counts",
        ),
        CheckConstraint(
            "downtime_minutes >= 0 AND maintenance_minutes >= 0",
            name="ck_monitoring_rollups_hourly_minutes",
        ),
        CheckConstraint(
            "uptime_percent IS NULL OR (uptime_percent >= 0 AND uptime_percent <= 100)",
            name="ck_monitoring_rollups_hourly_uptime",
        ),
        CheckConstraint(
            "avg_latency_ms IS NULL OR avg_latency_ms >= 0",
            name="ck_monitoring_rollups_hourly_avg_latency",
        ),
        CheckConstraint(
            "p95_latency_ms IS NULL OR p95_latency_ms >= 0",
            name="ck_monitoring_rollups_hourly_p95_latency",
        ),
        Index("ix_monitoring_rollups_hourly_bucket", "bucket_start"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    target_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("monitoring_targets.id", ondelete="CASCADE"),
        nullable=False,
    )
    bucket_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    probe_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    success_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    uptime_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    p95_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    downtime_minutes: Mapped[float] = mapped_column(Float, default=0, nullable=False)
    maintenance_minutes: Mapped[float] = mapped_column(Float, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now, nullable=False
    )


class MonitoringRollupDaily(Base):
    """Tages-Verdichtung fuer die oeffentliche Uptime-Leiste."""

    __tablename__ = "monitoring_rollups_daily"
    __table_args__ = (
        UniqueConstraint(
            "target_id", "day", name="uq_monitoring_rollups_daily_target_day"
        ),
        CheckConstraint(
            "probe_count >= 0 AND success_count >= 0 AND success_count <= probe_count",
            name="ck_monitoring_rollups_daily_counts",
        ),
        CheckConstraint(
            "downtime_minutes >= 0 AND maintenance_minutes >= 0",
            name="ck_monitoring_rollups_daily_minutes",
        ),
        CheckConstraint(
            "uptime_percent IS NULL OR (uptime_percent >= 0 AND uptime_percent <= 100)",
            name="ck_monitoring_rollups_daily_uptime",
        ),
        CheckConstraint(
            "avg_latency_ms IS NULL OR avg_latency_ms >= 0",
            name="ck_monitoring_rollups_daily_avg_latency",
        ),
        CheckConstraint(
            "p95_latency_ms IS NULL OR p95_latency_ms >= 0",
            name="ck_monitoring_rollups_daily_p95_latency",
        ),
        Index("ix_monitoring_rollups_daily_day", "day"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    target_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("monitoring_targets.id", ondelete="CASCADE"),
        nullable=False,
    )
    day: Mapped[datetime] = mapped_column(Date, nullable=False)
    probe_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    success_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    uptime_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    p95_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    downtime_minutes: Mapped[float] = mapped_column(Float, default=0, nullable=False)
    maintenance_minutes: Mapped[float] = mapped_column(Float, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now, nullable=False
    )


class MonitoringStatusIncident(Base):
    """Oeffentlicher Statusvorfall mit optionaler Verknuepfung zu Guardian-Incidents."""

    __tablename__ = "monitoring_status_incidents"
    __table_args__ = (
        CheckConstraint(
            f"scope IN ({_sql_in(MONITORING_SCOPES)})",
            name="ck_monitoring_status_incidents_scope",
        ),
        CheckConstraint(
            f"status IN ({_sql_in(MONITORING_INCIDENT_STATUSES)})",
            name="ck_monitoring_status_incidents_status",
        ),
        CheckConstraint(
            f"impact IN ({_sql_in(MONITORING_INCIDENT_IMPACTS)})",
            name="ck_monitoring_status_incidents_impact",
        ),
        CheckConstraint(
            "resolved_at IS NULL OR resolved_at >= started_at",
            name="ck_monitoring_status_incidents_resolved",
        ),
        Index(
            "ix_monitoring_status_incidents_page_status",
            "status_page_id",
            "status",
        ),
        Index("ix_monitoring_status_incidents_source", "source_incident_id"),
        UniqueConstraint("uuid", name="uq_monitoring_status_incidents_uuid"),
        Index("ix_monitoring_status_incidents_uuid", "uuid"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(
        String(36),
        default=lambda: str(uuid_module.uuid4()),
        nullable=False,
    )
    scope: Mapped[str] = mapped_column(String(16), default="customer", nullable=False)
    status_page_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("monitoring_status_pages.id", ondelete="SET NULL"),
        nullable=True,
    )
    target_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("monitoring_targets.id", ondelete="SET NULL"),
        nullable=True,
    )
    server_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("servers.id", ondelete="SET NULL"), nullable=True
    )
    owner_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    summary: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    impact: Mapped[str] = mapped_column(String(16), default="minor", nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), default="investigating", nullable=False
    )
    is_automatic: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    source_incident_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("incidents.id", ondelete="SET NULL"), nullable=True
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now, nullable=False
    )


class MonitoringStatusIncidentUpdate(Base):
    """Ein Timeline-Eintrag eines oeffentlichen Statusvorfalls."""

    __tablename__ = "monitoring_status_incident_updates"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({_sql_in(MONITORING_INCIDENT_STATUSES)})",
            name="ck_monitoring_status_incident_updates_status",
        ),
        Index("ix_monitoring_status_incident_updates_incident", "incident_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    incident_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("monitoring_status_incidents.id", ondelete="CASCADE"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    message: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )

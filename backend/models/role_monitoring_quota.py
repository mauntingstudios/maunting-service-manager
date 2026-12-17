"""Monitoring-Kontingente je globaler Rolle (Fallback bei Pass = aus).

Spiegelbild der Monitoring-Spalten auf ``PassPlan``. Die Rolle traegt das
Kontingent nur, solange ``passes_enabled`` aus ist; bei aktivem Pass kommen die
Werte ausschliesslich aus der Pass-Stufe (plus Add-ons). Die Aufloesung steht
einmalig in ``services/monitoring_quota_service``.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class RoleMonitoringQuota(Base):
    """Konfigurierbare Monitoring-Grenzen einer Rolle (``None`` = unbegrenzt)."""

    __tablename__ = "role_monitoring_quotas"
    __table_args__ = (
        CheckConstraint(
            "monitoring_min_interval_seconds > 0",
            name="ck_role_monitoring_quotas_min_interval",
        ),
        CheckConstraint(
            "monitoring_max_servers IS NULL OR monitoring_max_servers >= 0",
            name="ck_role_monitoring_quotas_max_servers",
        ),
        CheckConstraint(
            "monitoring_max_endpoints IS NULL OR monitoring_max_endpoints >= 0",
            name="ck_role_monitoring_quotas_max_endpoints",
        ),
        CheckConstraint(
            "monitoring_uptime_history_days > 0",
            name="ck_role_monitoring_quotas_history_days",
        ),
    )

    role_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("roles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    monitoring_min_interval_seconds: Mapped[int] = mapped_column(
        Integer, default=300, server_default="300", nullable=False
    )
    monitoring_max_servers: Mapped[int | None] = mapped_column(Integer, nullable=True)
    monitoring_max_endpoints: Mapped[int | None] = mapped_column(Integer, nullable=True)
    monitoring_custom_domain_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    monitoring_uptime_history_days: Mapped[int] = mapped_column(
        Integer, default=7, server_default="7", nullable=False
    )
    monitoring_discord_alerts_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

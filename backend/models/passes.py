"""Datenbankmodelle für das Konto-Abo-Pass-System (`Maunting Pass` / `<Marke> Pass`).

Ersetzt die alten Battle-Pass-/Season-/Quest-Tabellen durch frei konfigurierbare
Konto-Stufen (`PassPlan`) und benutzerbezogene Mitgliedschaften (`UserPassSubscription`).
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base


PASS_SUB_STATUSES = ("active", "past_due", "cancelled", "expired")
PASS_SUB_SOURCES = ("stripe", "prepaid", "admin", "gift")
PASS_BILLING_INTERVALS = ("month", "year", "unlimited")
PASS_PLAN_ROLE_ORIGINS = ("operator", "ai")


def _now() -> datetime:
    return datetime.now(timezone.utc)


class PassPlan(Base):
    """Konfigurierbare Konto-Pass-Stufe (z. B. Free, Plus, Pro, Max)."""

    __tablename__ = "pass_plans"
    __table_args__ = (
        CheckConstraint("monthly_price_cents >= 0", name="ck_pass_plans_monthly_price"),
        CheckConstraint(
            "yearly_price_cents IS NULL OR yearly_price_cents >= 0",
            name="ck_pass_plans_yearly_price",
        ),
        CheckConstraint(
            "tax_rate_percent >= 0 AND tax_rate_percent <= 100",
            name="ck_pass_plans_tax",
        ),
        CheckConstraint(
            "max_custom_cosmetics IS NULL OR max_custom_cosmetics >= 0",
            name="ck_pass_plans_max_custom_cosmetics",
        ),
        CheckConstraint(
            "monitoring_min_interval_seconds > 0",
            name="ck_pass_plans_monitoring_min_interval",
        ),
        CheckConstraint(
            "monitoring_max_servers IS NULL OR monitoring_max_servers >= 0",
            name="ck_pass_plans_monitoring_max_servers",
        ),
        CheckConstraint(
            "monitoring_max_endpoints IS NULL OR monitoring_max_endpoints >= 0",
            name="ck_pass_plans_monitoring_max_endpoints",
        ),
        CheckConstraint(
            "monitoring_uptime_history_days > 0",
            name="ck_pass_plans_monitoring_history_days",
        ),
        CheckConstraint(
            "max_domains IS NULL OR max_domains >= 0",
            name="ck_pass_plans_max_domains",
        ),
        CheckConstraint(
            "docs_storage_mb IS NULL OR docs_storage_mb >= 0",
            name="ck_pass_plans_docs_storage_mb",
        ),
        Index("ix_pass_plans_active_sort", "active", "sort_order"),
        # Genau eine Standard-Stufe, wie in Migration 20261214_01 angelegt.
        Index(
            "uq_pass_plans_default_free",
            "is_default_free",
            unique=True,
            postgresql_where=text("is_default_free IS TRUE"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    tagline: Mapped[str | None] = mapped_column(String(200), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    accent_color: Mapped[str] = mapped_column(
        String(24), default="#10b981", nullable=False
    )
    badge_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    icon_filename: Mapped[str | None] = mapped_column(String(160), nullable=True)
    icon_static_filename: Mapped[str | None] = mapped_column(String(160), nullable=True)
    icon_is_animated: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    icon_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_default_free: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    is_featured: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    monthly_price_cents: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False
    )
    yearly_price_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    currency: Mapped[str] = mapped_column(String(8), default="EUR", nullable=False)
    tax_rate_percent: Mapped[int] = mapped_column(Integer, default=19, nullable=False)

    # KI-Kontingent (None = unbegrenzt)
    ai_five_hour_token_limit: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    ai_daily_token_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ai_weekly_token_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ai_monthly_token_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ai_monthly_realtime_minutes_limit: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    ai_monthly_dictation_minutes_limit: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    ai_max_reasoning_effort: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ai_max_context_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ai_max_memory_entries: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ai_max_attachment_storage_mb: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    ai_router_only: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    ai_soft_cap_downgrade: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    ai_allow_all_models: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )
    ai_allowed_models_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Speicher & Builds (vault_quota_mb: 0 = gesperrt, None = unbegrenzt)
    vault_quota_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ai_max_projects: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ai_project_storage_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    frontend_max_cpu_cores: Mapped[int] = mapped_column(
        Integer, default=2, nullable=False
    )
    frontend_max_memory_mb: Mapped[int] = mapped_column(
        Integer, default=2048, nullable=False
    )
    frontend_build_timeout_seconds: Mapped[int] = mapped_column(
        Integer, default=900, nullable=False
    )
    frontend_max_concurrent_builds: Mapped[int] = mapped_column(
        Integer, default=1, nullable=False
    )
    frontend_max_previews_per_server: Mapped[int] = mapped_column(
        Integer, default=5, nullable=False
    )

    # Backups & Lifetime-Server (None = unbegrenzt)
    max_backups_per_server: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_backup_storage_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    auto_backups_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    max_active_lifetime_servers: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )

    # Teams & Sharing (None = unbegrenzt)
    max_teams_owned: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_team_members: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Profil & Kosmetik
    can_use_animated_cosmetics: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    can_upload_custom_cosmetics: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    max_custom_cosmetics: Mapped[int | None] = mapped_column(
        Integer, default=0, nullable=True
    )
    includes_catalog_cosmetics: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    profile_badge_text: Mapped[str | None] = mapped_column(String(40), nullable=True)

    # Monitoring & Statusseiten (Phase 4): typisierte Grenzen, kein JSON.
    # ``None`` bei Servern/Endpunkten bedeutet unbegrenzt.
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
    # Eigene Domains (zentrale Domain-Verwaltung): None = unbegrenzt.
    max_domains: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Mounting Docs Speicherlimit je Konto in MiB: None = unbegrenzt, 0 = nur lesen/export.
    docs_storage_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Erweiterungsfeld fuer spaetere Phasen (MCP/Maker)
    feature_flags_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now, nullable=False
    )

    subscriptions: Mapped[list["UserPassSubscription"]] = relationship(
        "UserPassSubscription",
        back_populates="plan",
    )
    cosmetic_assignments: Mapped[list["PassPlanCosmetic"]] = relationship(
        "PassPlanCosmetic",
        back_populates="plan",
        cascade="all, delete-orphan",
        order_by="PassPlanCosmetic.id",
    )
    role_bindings: Mapped[list["PassPlanRole"]] = relationship(
        "PassPlanRole",
        back_populates="plan",
        cascade="all, delete-orphan",
        order_by="PassPlanRole.id",
    )


class UserPassSubscription(Base):
    """Aktive oder vergangene Konto-Pass-Mitgliedschaft eines Benutzers."""

    __tablename__ = "user_pass_subscriptions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'past_due', 'cancelled', 'expired')",
            name="ck_user_pass_subs_status",
        ),
        CheckConstraint(
            "source IN ('stripe', 'prepaid', 'admin', 'gift')",
            name="ck_user_pass_subs_source",
        ),
        CheckConstraint(
            "billing_interval IN ('month', 'year', 'unlimited')",
            name="ck_user_pass_subs_interval",
        ),
        Index("ix_user_pass_subs_user_id", "user_id"),
        Index("ix_user_pass_subs_plan_id", "plan_id"),
        Index("ix_user_pass_subs_order_id", "order_id"),
        Index("ix_user_pass_subs_provider_ref", "provider_reference"),
        Index(
            "uq_user_pass_subs_active_user",
            "user_id",
            unique=True,
            postgresql_where=text("status IN ('active', 'past_due')"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    plan_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("pass_plans.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False)
    source: Mapped[str] = mapped_column(String(24), default="stripe", nullable=False)
    billing_interval: Mapped[str] = mapped_column(
        String(16), default="month", nullable=False
    )
    order_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("shop_orders.id", ondelete="SET NULL"), nullable=True
    )
    shop_subscription_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("shop_subscriptions.id", ondelete="SET NULL"),
        nullable=True,
    )
    provider_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    current_period_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    cancel_at_period_end: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    assigned_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    admin_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now, nullable=False
    )

    plan: Mapped[PassPlan] = relationship(
        "PassPlan",
        back_populates="subscriptions",
    )


class PassPlanRole(Base):
    """Interne Rollenbindung einer Pass-Stufe samt Herkunft.

    Die Rollen wirken nur als Rechtequelle, solange die Stufe aktiv ist. Sie
    werden nie in ``user_roles`` kopiert; eigene oder vom Admin vergebene
    Rollen bleiben dadurch unberührt.
    """

    __tablename__ = "pass_plan_roles"
    __table_args__ = (
        UniqueConstraint("plan_id", "role_id", name="uq_pass_plan_roles_plan_role"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("pass_plans.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("roles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    origin: Mapped[str] = mapped_column(String(24), default="operator", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )

    plan: Mapped[PassPlan] = relationship("PassPlan", back_populates="role_bindings")
    role: Mapped["Role"] = relationship("Role")


class PassPlanCosmetic(Base):
    """Feste Kosmetik-Zuweisung einer Pass-Stufe mit Wahl beim Abo-Ende."""

    __tablename__ = "pass_plan_cosmetics"
    __table_args__ = (
        UniqueConstraint(
            "plan_id", "cosmetic_id",
            name="uq_pass_plan_cosmetics_plan_cosmetic",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("pass_plans.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    cosmetic_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("cosmetic_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    keep_on_end: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )

    plan: Mapped[PassPlan] = relationship(
        "PassPlan",
        back_populates="cosmetic_assignments",
    )
    cosmetic: Mapped["CosmeticItem"] = relationship("CosmeticItem")

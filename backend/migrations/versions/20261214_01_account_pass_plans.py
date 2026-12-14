"""Konto-Abo-Pass-System (ZAP-X-Prinzip): Battle-Pass-Rueckbau & PassPlan/Abo.

Revision ID: 20261214_01
Revises: 20261213_03
Create Date: 2026-12-14

WARNUNG — der Downgrade ist Datenverlust, keine Ruecknahme:

- ``user_pass_subscriptions`` wird geloescht. Das sind alle laufenden und
  vergangenen Pass-Abos der Kunden samt Laufzeit und Stripe-Referenz.
- ``pass_plans`` wird geloescht. Das sind alle konfigurierten Stufen mit
  Preisen, KI-/Tresor-/Backup-/Lifetime-/Team-Limits und Abzeichen. Nach dem
  Downgrade legt der naechste Start wieder die Standardwerte an, nicht den
  Stand des Betreibers.
- ``cosmetic_items.owner_user_id`` wird geloescht. Damit verlieren eigene
  Kosmetik-Uploads ihre Zuordnung und gelten als Katalog-Artikel.
- Die elf alten Battle-Pass-Tabellen aus ``_OLD_BATTLE_PASS_TABLES`` (Stufen,
  Quests, Code-Pools, Webhook-Zustellungen, Fortschritt, Belohnungen, alte
  Pass-Bestellungen) werden **nicht** wiederhergestellt. Ihre Daten hat schon
  das Upgrade geloescht.

Vor jedem Update auf diese Revision und vor jedem Downgrade darueber: ein
Datenbank-Backup ziehen. Ein Downgrade ohne Backup laesst sich nicht rueckgaengig
machen.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261214_01"
down_revision: Union[str, Sequence[str], None] = "20261213_03"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_OLD_BATTLE_PASS_TABLES = (
    "pass_webhook_deliveries",
    "pass_webhook_endpoints",
    "pass_code_entries",
    "pass_code_pools",
    "pass_quest_completions",
    "pass_quests",
    "user_pass_rewards",
    "pass_user_progress",
    "pass_orders",
    "pass_tiers",
    "passes",
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _seed_default_plans(bind) -> None:
    count = bind.execute(sa.text("SELECT COUNT(*) FROM pass_plans")).scalar() or 0
    if count > 0:
        return
    now = _now()
    plans_table = sa.table(
        "pass_plans",
        sa.column("slug", sa.String),
        sa.column("name", sa.String),
        sa.column("tagline", sa.String),
        sa.column("description", sa.Text),
        sa.column("accent_color", sa.String),
        sa.column("badge_label", sa.String),
        sa.column("sort_order", sa.Integer),
        sa.column("is_default_free", sa.Boolean),
        sa.column("is_featured", sa.Boolean),
        sa.column("active", sa.Boolean),
        sa.column("monthly_price_cents", sa.Integer),
        sa.column("yearly_price_cents", sa.Integer),
        sa.column("currency", sa.String),
        sa.column("tax_rate_percent", sa.Integer),
        sa.column("ai_five_hour_token_limit", sa.Integer),
        sa.column("ai_daily_token_limit", sa.Integer),
        sa.column("ai_weekly_token_limit", sa.Integer),
        sa.column("ai_monthly_token_limit", sa.Integer),
        sa.column("ai_monthly_realtime_minutes_limit", sa.Integer),
        sa.column("ai_monthly_dictation_minutes_limit", sa.Integer),
        sa.column("ai_max_reasoning_effort", sa.Integer),
        sa.column("ai_max_memory_entries", sa.Integer),
        sa.column("ai_max_attachment_storage_mb", sa.Integer),
        sa.column("ai_router_only", sa.Boolean),
        sa.column("ai_soft_cap_downgrade", sa.Boolean),
        sa.column("ai_allow_all_models", sa.Boolean),
        sa.column("ai_allowed_models_json", sa.Text),
        sa.column("vault_quota_mb", sa.Integer),
        sa.column("ai_max_projects", sa.Integer),
        sa.column("ai_project_storage_mb", sa.Integer),
        sa.column("frontend_max_cpu_cores", sa.Integer),
        sa.column("frontend_max_memory_mb", sa.Integer),
        sa.column("frontend_build_timeout_seconds", sa.Integer),
        sa.column("frontend_max_concurrent_builds", sa.Integer),
        sa.column("frontend_max_previews_per_server", sa.Integer),
        sa.column("max_backups_per_server", sa.Integer),
        sa.column("max_backup_storage_mb", sa.Integer),
        sa.column("auto_backups_enabled", sa.Boolean),
        sa.column("max_active_lifetime_servers", sa.Integer),
        sa.column("max_teams_owned", sa.Integer),
        sa.column("max_team_members", sa.Integer),
        sa.column("can_use_animated_cosmetics", sa.Boolean),
        sa.column("can_upload_custom_cosmetics", sa.Boolean),
        sa.column("max_custom_cosmetics", sa.Integer),
        sa.column("includes_catalog_cosmetics", sa.Boolean),
        sa.column("profile_badge_text", sa.String),
        sa.column("feature_flags_json", sa.Text),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    op.bulk_insert(
        plans_table,
        [
            {
                "slug": "free",
                "name": "Free",
                "tagline": "Solide Grundausstattung für deinen Start",
                "description": "Kostenloser Basistarif für jedes Konto mit festem Einstiegs-Kontingent.",
                "accent_color": "#64748b",
                "badge_label": None,
                "sort_order": 0,
                "is_default_free": True,
                "is_featured": False,
                "active": True,
                "monthly_price_cents": 0,
                "yearly_price_cents": None,
                "currency": "EUR",
                "tax_rate_percent": 19,
                "ai_five_hour_token_limit": 25_000,
                "ai_daily_token_limit": 60_000,
                "ai_weekly_token_limit": 200_000,
                "ai_monthly_token_limit": 500_000,
                "ai_monthly_realtime_minutes_limit": 10,
                "ai_monthly_dictation_minutes_limit": 20,
                "ai_max_reasoning_effort": 1,
                "ai_max_memory_entries": 50,
                "ai_max_attachment_storage_mb": 64,
                "ai_router_only": True,
                "ai_soft_cap_downgrade": True,
                "ai_allow_all_models": True,
                "ai_allowed_models_json": None,
                "vault_quota_mb": 128,
                "ai_max_projects": 2,
                "ai_project_storage_mb": 128,
                "frontend_max_cpu_cores": 2,
                "frontend_max_memory_mb": 2048,
                "frontend_build_timeout_seconds": 600,
                "frontend_max_concurrent_builds": 1,
                "frontend_max_previews_per_server": 2,
                "max_backups_per_server": 2,
                "max_backup_storage_mb": 5_120,
                "auto_backups_enabled": False,
                "max_active_lifetime_servers": 1,
                "max_teams_owned": 2,
                "max_team_members": 5,
                "can_use_animated_cosmetics": False,
                "can_upload_custom_cosmetics": False,
                "max_custom_cosmetics": 0,
                "includes_catalog_cosmetics": False,
                "profile_badge_text": None,
                "feature_flags_json": None,
                "created_at": now,
                "updated_at": now,
            },
            {
                "slug": "plus",
                "name": "Plus",
                "tagline": "Mehr KI-Spielraum, Auto-Backups und eigene Profil-Grafiken",
                "description": "Ideal für aktive Server-Betreiber mit automatischen Backups und eigenem Profil-Design.",
                "accent_color": "#06b6d4",
                "badge_label": "Plus",
                "sort_order": 1,
                "is_default_free": False,
                "is_featured": False,
                "active": True,
                "monthly_price_cents": 499,
                "yearly_price_cents": 4990,
                "currency": "EUR",
                "tax_rate_percent": 19,
                "ai_five_hour_token_limit": 80_000,
                "ai_daily_token_limit": 200_000,
                "ai_weekly_token_limit": 700_000,
                "ai_monthly_token_limit": 2_000_000,
                "ai_monthly_realtime_minutes_limit": 45,
                "ai_monthly_dictation_minutes_limit": 90,
                "ai_max_reasoning_effort": 2,
                "ai_max_memory_entries": 150,
                "ai_max_attachment_storage_mb": 256,
                "ai_router_only": False,
                "ai_soft_cap_downgrade": True,
                "ai_allow_all_models": True,
                "ai_allowed_models_json": None,
                "vault_quota_mb": 1024,
                "ai_max_projects": 5,
                "ai_project_storage_mb": 512,
                "frontend_max_cpu_cores": 2,
                "frontend_max_memory_mb": 4096,
                "frontend_build_timeout_seconds": 900,
                "frontend_max_concurrent_builds": 2,
                "frontend_max_previews_per_server": 5,
                "max_backups_per_server": 5,
                "max_backup_storage_mb": 51_200,
                "auto_backups_enabled": True,
                "max_active_lifetime_servers": 3,
                "max_teams_owned": 5,
                "max_team_members": 15,
                "can_use_animated_cosmetics": True,
                "can_upload_custom_cosmetics": True,
                "max_custom_cosmetics": 5,
                "includes_catalog_cosmetics": False,
                "profile_badge_text": "Plus",
                "feature_flags_json": None,
                "created_at": now,
                "updated_at": now,
            },
            {
                "slug": "pro",
                "name": "Pro",
                "tagline": "Beliebt für Communities, große KI-Budgets & volle Kosmetik",
                "description": "Großes KI-Kontingent, automatische Backups mit bis zu 15 Slots und kompletter Katalog.",
                "accent_color": "#10b981",
                "badge_label": "Empfohlen",
                "sort_order": 2,
                "is_default_free": False,
                "is_featured": True,
                "active": True,
                "monthly_price_cents": 999,
                "yearly_price_cents": 9990,
                "currency": "EUR",
                "tax_rate_percent": 19,
                "ai_five_hour_token_limit": 200_000,
                "ai_daily_token_limit": 500_000,
                "ai_weekly_token_limit": 2_000_000,
                "ai_monthly_token_limit": 6_000_000,
                "ai_monthly_realtime_minutes_limit": 120,
                "ai_monthly_dictation_minutes_limit": 240,
                "ai_max_reasoning_effort": 3,
                "ai_max_memory_entries": 400,
                "ai_max_attachment_storage_mb": 1024,
                "ai_router_only": False,
                "ai_soft_cap_downgrade": True,
                "ai_allow_all_models": True,
                "ai_allowed_models_json": None,
                "vault_quota_mb": 4096,
                "ai_max_projects": 15,
                "ai_project_storage_mb": 2048,
                "frontend_max_cpu_cores": 4,
                "frontend_max_memory_mb": 8192,
                "frontend_build_timeout_seconds": 1200,
                "frontend_max_concurrent_builds": 3,
                "frontend_max_previews_per_server": 10,
                "max_backups_per_server": 15,
                "max_backup_storage_mb": 256_000,
                "auto_backups_enabled": True,
                "max_active_lifetime_servers": 8,
                "max_teams_owned": 10,
                "max_team_members": 40,
                "can_use_animated_cosmetics": True,
                "can_upload_custom_cosmetics": True,
                "max_custom_cosmetics": 15,
                "includes_catalog_cosmetics": True,
                "profile_badge_text": "Pro",
                "feature_flags_json": None,
                "created_at": now,
                "updated_at": now,
            },
            {
                "slug": "max",
                "name": "Max",
                "tagline": "Maximale Freiheit für Power-User & große Netzwerke",
                "description": "Höchstes KI-Kontingent, unbegrenzte Lifetime-Server-Slots und volle Ressourcen.",
                "accent_color": "#8b5cf6",
                "badge_label": "Max",
                "sort_order": 3,
                "is_default_free": False,
                "is_featured": False,
                "active": True,
                "monthly_price_cents": 1499,
                "yearly_price_cents": 14990,
                "currency": "EUR",
                "tax_rate_percent": 19,
                "ai_five_hour_token_limit": 500_000,
                "ai_daily_token_limit": 1_500_000,
                "ai_weekly_token_limit": 5_000_000,
                "ai_monthly_token_limit": 15_000_000,
                "ai_monthly_realtime_minutes_limit": 300,
                "ai_monthly_dictation_minutes_limit": 600,
                "ai_max_reasoning_effort": 4,
                "ai_max_memory_entries": 1000,
                "ai_max_attachment_storage_mb": 4096,
                "ai_router_only": False,
                "ai_soft_cap_downgrade": True,
                "ai_allow_all_models": True,
                "ai_allowed_models_json": None,
                "vault_quota_mb": 10_240,
                "ai_max_projects": 0,
                "ai_project_storage_mb": 0,
                "frontend_max_cpu_cores": 6,
                "frontend_max_memory_mb": 12288,
                "frontend_build_timeout_seconds": 1800,
                "frontend_max_concurrent_builds": 5,
                "frontend_max_previews_per_server": 25,
                "max_backups_per_server": 50,
                "max_backup_storage_mb": 1_024_000,
                "auto_backups_enabled": True,
                "max_active_lifetime_servers": None,
                "max_teams_owned": None,
                "max_team_members": None,
                "can_use_animated_cosmetics": True,
                "can_upload_custom_cosmetics": True,
                "max_custom_cosmetics": 50,
                "includes_catalog_cosmetics": True,
                "profile_badge_text": "Max",
                "feature_flags_json": None,
                "created_at": now,
                "updated_at": now,
            },
        ],
    )


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    # 1. Alte Battle-Pass-Tabellen geordnet abräumen
    for table_name in _OLD_BATTLE_PASS_TABLES:
        if table_name in tables:
            op.drop_table(table_name)

    tables = set(sa.inspect(bind).get_table_names())

    # 2. pass_plans anlegen
    if "pass_plans" not in tables:
        op.create_table(
            "pass_plans",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("slug", sa.String(length=64), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("tagline", sa.String(length=200), nullable=True),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("accent_color", sa.String(length=24), nullable=False, server_default="#10b981"),
            sa.Column("badge_label", sa.String(length=64), nullable=True),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("is_default_free", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("is_featured", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("monthly_price_cents", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("yearly_price_cents", sa.Integer(), nullable=True),
            sa.Column("currency", sa.String(length=8), nullable=False, server_default="EUR"),
            sa.Column("tax_rate_percent", sa.Integer(), nullable=False, server_default="19"),
            # KI-Kontingent
            sa.Column("ai_five_hour_token_limit", sa.Integer(), nullable=True),
            sa.Column("ai_daily_token_limit", sa.Integer(), nullable=True),
            sa.Column("ai_weekly_token_limit", sa.Integer(), nullable=True),
            sa.Column("ai_monthly_token_limit", sa.Integer(), nullable=True),
            sa.Column("ai_monthly_realtime_minutes_limit", sa.Integer(), nullable=True),
            sa.Column("ai_monthly_dictation_minutes_limit", sa.Integer(), nullable=True),
            sa.Column("ai_max_reasoning_effort", sa.Integer(), nullable=True),
            sa.Column("ai_max_memory_entries", sa.Integer(), nullable=True),
            sa.Column("ai_max_attachment_storage_mb", sa.Integer(), nullable=True),
            sa.Column("ai_router_only", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("ai_soft_cap_downgrade", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("ai_allow_all_models", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("ai_allowed_models_json", sa.Text(), nullable=True),
            # Speicher & Builds
            sa.Column("vault_quota_mb", sa.Integer(), nullable=True),
            sa.Column("ai_max_projects", sa.Integer(), nullable=True),
            sa.Column("ai_project_storage_mb", sa.Integer(), nullable=True),
            sa.Column("frontend_max_cpu_cores", sa.Integer(), nullable=False, server_default="2"),
            sa.Column("frontend_max_memory_mb", sa.Integer(), nullable=False, server_default="2048"),
            sa.Column("frontend_build_timeout_seconds", sa.Integer(), nullable=False, server_default="900"),
            sa.Column("frontend_max_concurrent_builds", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("frontend_max_previews_per_server", sa.Integer(), nullable=False, server_default="5"),
            # Backups & Lifetime
            sa.Column("max_backups_per_server", sa.Integer(), nullable=True),
            sa.Column("max_backup_storage_mb", sa.Integer(), nullable=True),
            sa.Column("auto_backups_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("max_active_lifetime_servers", sa.Integer(), nullable=True),
            # Teams
            sa.Column("max_teams_owned", sa.Integer(), nullable=True),
            sa.Column("max_team_members", sa.Integer(), nullable=True),
            # Kosmetik & Profil
            sa.Column("can_use_animated_cosmetics", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("can_upload_custom_cosmetics", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("max_custom_cosmetics", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("includes_catalog_cosmetics", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("profile_badge_text", sa.String(length=40), nullable=True),
            # Vorbereitung Phase 4-6
            sa.Column("feature_flags_json", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("slug", name="uq_pass_plans_slug"),
            sa.CheckConstraint("monthly_price_cents >= 0", name="ck_pass_plans_monthly_price"),
            sa.CheckConstraint(
                "yearly_price_cents IS NULL OR yearly_price_cents >= 0",
                name="ck_pass_plans_yearly_price",
            ),
            sa.CheckConstraint(
                "tax_rate_percent >= 0 AND tax_rate_percent <= 100",
                name="ck_pass_plans_tax",
            ),
            sa.CheckConstraint("max_custom_cosmetics >= 0", name="ck_pass_plans_max_custom_cosmetics"),
        )
        op.create_index("ix_pass_plans_active_sort", "pass_plans", ["active", "sort_order"])
        if bind.dialect.name == "postgresql":
            op.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_pass_plans_default_free "
                "ON pass_plans (is_default_free) WHERE is_default_free IS TRUE"
            )
        _seed_default_plans(bind)

    # 3. user_pass_subscriptions anlegen
    if "user_pass_subscriptions" not in tables:
        op.create_table(
            "user_pass_subscriptions",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "plan_id",
                sa.Integer(),
                sa.ForeignKey("pass_plans.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="active"),
            sa.Column("source", sa.String(length=24), nullable=False, server_default="stripe"),
            sa.Column("billing_interval", sa.String(length=16), nullable=False, server_default="month"),
            sa.Column(
                "order_id",
                sa.Integer(),
                sa.ForeignKey("shop_orders.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "shop_subscription_id",
                sa.Integer(),
                sa.ForeignKey("shop_subscriptions.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("provider_reference", sa.String(length=128), nullable=True),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=True),
            sa.Column("cancel_at_period_end", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column(
                "assigned_by",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("admin_note", sa.String(length=500), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.CheckConstraint(
                "status IN ('active', 'past_due', 'cancelled', 'expired')",
                name="ck_user_pass_subs_status",
            ),
            sa.CheckConstraint(
                "source IN ('stripe', 'prepaid', 'admin', 'gift')",
                name="ck_user_pass_subs_source",
            ),
            sa.CheckConstraint(
                "billing_interval IN ('month', 'year', 'unlimited')",
                name="ck_user_pass_subs_interval",
            ),
        )
        op.create_index("ix_user_pass_subs_user_id", "user_pass_subscriptions", ["user_id"])
        op.create_index("ix_user_pass_subs_plan_id", "user_pass_subscriptions", ["plan_id"])
        op.create_index("ix_user_pass_subs_order_id", "user_pass_subscriptions", ["order_id"])
        op.create_index(
            "ix_user_pass_subs_provider_ref",
            "user_pass_subscriptions",
            ["provider_reference"],
        )
        if bind.dialect.name == "postgresql":
            op.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_user_pass_subs_active_user "
                "ON user_pass_subscriptions (user_id) WHERE status IN ('active', 'past_due')"
            )

    # 4. cosmetic_items.owner_user_id & user_cosmetics.source += 'custom'
    if "cosmetic_items" in tables:
        cos_cols = {c["name"] for c in inspector.get_columns("cosmetic_items")}
        if "owner_user_id" not in cos_cols:
            op.add_column(
                "cosmetic_items",
                sa.Column(
                    "owner_user_id",
                    sa.Integer(),
                    sa.ForeignKey("users.id", ondelete="CASCADE"),
                    nullable=True,
                ),
            )
            op.create_index(
                "ix_cosmetic_items_owner_user_id",
                "cosmetic_items",
                ["owner_user_id"],
            )

    if "user_cosmetics" in tables and bind.dialect.name == "postgresql":
        op.execute(
            "ALTER TABLE user_cosmetics DROP CONSTRAINT IF EXISTS ck_user_cosmetics_source"
        )
        op.create_check_constraint(
            "ck_user_cosmetics_source",
            "user_cosmetics",
            "source IN ('pass', 'shop', 'admin', 'custom')",
        )

    # 5. shop_subscriptions.billing_interval um 'year' erweitern
    if "shop_subscriptions" in tables and bind.dialect.name == "postgresql":
        op.execute(
            "ALTER TABLE shop_subscriptions DROP CONSTRAINT IF EXISTS ck_shop_subscriptions_interval"
        )
        op.create_check_constraint(
            "ck_shop_subscriptions_interval",
            "shop_subscriptions",
            "billing_interval IN ('month', 'year')",
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "user_pass_subscriptions" in tables:
        op.drop_table("user_pass_subscriptions")
    if "pass_plans" in tables:
        op.drop_table("pass_plans")
    if "cosmetic_items" in tables:
        cos_cols = {c["name"] for c in inspector.get_columns("cosmetic_items")}
        if "owner_user_id" in cos_cols:
            op.drop_index("ix_cosmetic_items_owner_user_id", table_name="cosmetic_items")
            op.drop_column("cosmetic_items", "owner_user_id")

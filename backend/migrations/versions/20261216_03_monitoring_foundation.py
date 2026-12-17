"""Monitoring-Grundlagen: Tabellen, Pass-Kopplung und Rollen-Fallback (Phase 4.1).

Legt die Tabellen fuer Ueberwachungsziele, Statusseiten, Wartungsfenster,
Alarmkanaele, Rohproben, Verdichtungen und oeffentliche Statusvorfaelle an,
ergaenzt die typisierten Monitoring-Spalten auf ``pass_plans`` samt Werks-
Presets und fuehrt ``role_monitoring_quotas`` als Fallback ein (Pass aus).
Zusaetzlich erweitert die Migration ``shop_addons`` um die additiven
Monitoring-Mengen (Kategorie ``monitoring``).

Revision ID: 20261216_03
Revises: 20261216_02
Create Date: 2026-12-16
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261216_03"
down_revision: Union[str, None] = "20261216_02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_PASS_PLAN_MONITORING_COLUMNS = (
    "monitoring_min_interval_seconds",
    "monitoring_max_servers",
    "monitoring_max_endpoints",
    "monitoring_custom_domain_enabled",
    "monitoring_uptime_history_days",
    "monitoring_discord_alerts_enabled",
)

_PASS_PLAN_PRESETS = (
    ("free", 300, 2, 2, False, 7, False),
    ("plus", 60, 5, 5, True, 30, True),
    ("pro", 30, 15, 15, True, 90, True),
    ("max", 15, None, None, True, 365, True),
)

_OLD_SHOP_ADDON_CATEGORIES = (
    "category IN ('ai_quota', 'slots', 'backups', 'disk', 'vault', 'role', 'storage')"
)
_NEW_SHOP_ADDON_CATEGORIES = (
    "category IN ('ai_quota', 'slots', 'backups', 'disk', 'vault', 'role', "
    "'storage', 'monitoring')"
)


def _tables(inspector) -> set[str]:
    return set(inspector.get_table_names())


def _columns(inspector, table: str) -> set[str]:
    return {col["name"] for col in inspector.get_columns(table)}


def _check_names(inspector, table: str) -> set[str]:
    return {
        ck["name"]
        for ck in inspector.get_check_constraints(table)
        if ck.get("name")
    }


def _create_index_if_missing(inspector, name: str, table: str, columns: list[str]) -> None:
    if name not in {idx["name"] for idx in inspector.get_indexes(table)}:
        op.create_index(name, table, columns)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = _tables(inspector)

    # 1. Statusseiten (eine pro Konto, plus Betreiber-Seite)
    if "monitoring_status_pages" not in tables:
        op.create_table(
            "monitoring_status_pages",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column(
                "owner_user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("scope", sa.String(length=16), nullable=False, server_default="customer"),
            sa.Column("slug", sa.String(length=64), nullable=True),
            sa.Column("title", sa.String(length=160), nullable=True),
            sa.Column("description", sa.String(length=500), nullable=True),
            sa.Column("published", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("auto_subdomain", sa.String(length=255), nullable=True),
            sa.Column("custom_domain", sa.String(length=253), nullable=True),
            sa.Column(
                "custom_domain_verified",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column(
                "custom_domain_verification_token", sa.String(length=128), nullable=True
            ),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.CheckConstraint(
                "scope IN ('customer', 'operator')",
                name="ck_monitoring_status_pages_scope",
            ),
            sa.CheckConstraint(
                "(scope = 'operator' AND owner_user_id IS NULL) OR "
                "(scope = 'customer' AND owner_user_id IS NOT NULL)",
                name="ck_monitoring_status_pages_owner_scope",
            ),
            sa.CheckConstraint(
                "custom_domain IS NULL OR length(custom_domain) > 0",
                name="ck_monitoring_status_pages_custom_domain",
            ),
        )
        if bind.dialect.name == "postgresql":
            op.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_monitoring_status_pages_customer "
                "ON monitoring_status_pages (owner_user_id) "
                "WHERE owner_user_id IS NOT NULL"
            )
            op.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_monitoring_status_pages_slug "
                "ON monitoring_status_pages (slug) WHERE slug IS NOT NULL"
            )
            op.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_monitoring_status_pages_custom_domain "
                "ON monitoring_status_pages (custom_domain) WHERE custom_domain IS NOT NULL"
            )

    # 2. Ueberwachungsziele
    if "monitoring_targets" not in tables:
        op.create_table(
            "monitoring_targets",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("scope", sa.String(length=16), nullable=False, server_default="customer"),
            sa.Column("probe_type", sa.String(length=32), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column(
                "server_id",
                sa.Integer(),
                sa.ForeignKey("servers.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column(
                "node_id",
                sa.Integer(),
                sa.ForeignKey("nodes.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "status_page_id",
                sa.Integer(),
                sa.ForeignKey("monitoring_status_pages.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("public_visible", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("target_url", sa.String(length=1024), nullable=True),
            sa.Column("target_host", sa.String(length=255), nullable=True),
            sa.Column("target_port", sa.Integer(), nullable=True),
            sa.Column("check_interval_seconds", sa.Integer(), nullable=True),
            sa.Column("timeout_seconds", sa.Integer(), nullable=False, server_default="10"),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.CheckConstraint(
                "scope IN ('customer', 'operator')",
                name="ck_monitoring_targets_scope",
            ),
            sa.CheckConstraint(
                "probe_type IN ('http', 'tcp', 'udp_mapping', 'process', "
                "'minecraft_status', 'minecraft_query', 'source_query', "
                "'health_check', 'node_check', 'module_check')",
                name="ck_monitoring_targets_probe_type",
            ),
            sa.CheckConstraint(
                "(scope = 'customer' AND user_id IS NOT NULL) OR "
                "(scope = 'operator' AND user_id IS NULL)",
                name="ck_monitoring_targets_owner_scope",
            ),
            sa.CheckConstraint(
                "check_interval_seconds IS NULL OR check_interval_seconds > 0",
                name="ck_monitoring_targets_interval",
            ),
            sa.CheckConstraint(
                "timeout_seconds > 0 AND timeout_seconds <= 300",
                name="ck_monitoring_targets_timeout",
            ),
            sa.CheckConstraint(
                "target_port IS NULL OR (target_port > 0 AND target_port <= 65535)",
                name="ck_monitoring_targets_port",
            ),
        )
        inspector = sa.inspect(bind)
        _create_index_if_missing(inspector, "ix_monitoring_targets_user", "monitoring_targets", ["user_id"])
        _create_index_if_missing(inspector, "ix_monitoring_targets_server", "monitoring_targets", ["server_id"])
        _create_index_if_missing(inspector, "ix_monitoring_targets_status_page", "monitoring_targets", ["status_page_id"])
        _create_index_if_missing(inspector, "ix_monitoring_targets_enabled", "monitoring_targets", ["enabled"])

    # 3. Wartungsfenster
    if "monitoring_maintenance_windows" not in tables:
        op.create_table(
            "monitoring_maintenance_windows",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("scope", sa.String(length=16), nullable=False),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column(
                "server_id",
                sa.Integer(),
                sa.ForeignKey("servers.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column(
                "node_id",
                sa.Integer(),
                sa.ForeignKey("nodes.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("component_key", sa.String(length=64), nullable=True),
            sa.Column("title", sa.String(length=160), nullable=False),
            sa.Column("public_reason", sa.String(length=500), nullable=True),
            sa.Column("operator_note", sa.String(length=500), nullable=True),
            sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="scheduled"),
            sa.Column("restart_on_end", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column(
                "created_by_user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.CheckConstraint(
                "scope IN ('server', 'node', 'component', 'panel')",
                name="ck_monitoring_maintenance_windows_scope",
            ),
            sa.CheckConstraint(
                "status IN ('scheduled', 'active', 'ended', 'cancelled')",
                name="ck_monitoring_maintenance_windows_status",
            ),
            sa.CheckConstraint(
                "ends_at IS NULL OR ends_at > starts_at",
                name="ck_monitoring_maintenance_windows_range",
            ),
            sa.CheckConstraint(
                "(scope = 'server' AND server_id IS NOT NULL) OR "
                "(scope = 'node' AND node_id IS NOT NULL) OR "
                "(scope = 'component' AND component_key IS NOT NULL) OR "
                "(scope = 'panel')",
                name="ck_monitoring_maintenance_windows_target",
            ),
        )
        inspector = sa.inspect(bind)
        _create_index_if_missing(
            inspector,
            "ix_monitoring_maintenance_windows_status_start",
            "monitoring_maintenance_windows",
            ["status", "starts_at"],
        )
        _create_index_if_missing(
            inspector,
            "ix_monitoring_maintenance_windows_server",
            "monitoring_maintenance_windows",
            ["server_id"],
        )
        _create_index_if_missing(
            inspector,
            "ix_monitoring_maintenance_windows_node",
            "monitoring_maintenance_windows",
            ["node_id"],
        )

    # 4. Alarmkanaele
    if "monitoring_alert_channels" not in tables:
        op.create_table(
            "monitoring_alert_channels",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("scope", sa.String(length=16), nullable=False, server_default="customer"),
            sa.Column(
                "owner_user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("channel_type", sa.String(length=24), nullable=False),
            sa.Column("label", sa.String(length=120), nullable=True),
            sa.Column("email_address", sa.String(length=254), nullable=True),
            sa.Column("webhook_url_encrypted", sa.Text(), nullable=True),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.CheckConstraint(
                "scope IN ('customer', 'operator')",
                name="ck_monitoring_alert_channels_scope",
            ),
            sa.CheckConstraint(
                "channel_type IN ('email', 'discord_webhook')",
                name="ck_monitoring_alert_channels_type",
            ),
            sa.CheckConstraint(
                "(scope = 'operator' AND owner_user_id IS NULL) OR "
                "(scope = 'customer' AND owner_user_id IS NOT NULL)",
                name="ck_monitoring_alert_channels_owner_scope",
            ),
            sa.CheckConstraint(
                "(channel_type = 'email' AND email_address IS NOT NULL) OR "
                "(channel_type = 'discord_webhook' AND webhook_url_encrypted IS NOT NULL)",
                name="ck_monitoring_alert_channels_target",
            ),
        )
        inspector = sa.inspect(bind)
        _create_index_if_missing(
            inspector,
            "ix_monitoring_alert_channels_owner",
            "monitoring_alert_channels",
            ["owner_user_id"],
        )

    # 5. Rohproben
    if "monitoring_probe_samples" not in tables:
        op.create_table(
            "monitoring_probe_samples",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column(
                "target_id",
                sa.Integer(),
                sa.ForeignKey("monitoring_targets.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("success", sa.Boolean(), nullable=False),
            sa.Column("latency_ms", sa.Float(), nullable=True),
            sa.Column("status_code", sa.Integer(), nullable=True),
            sa.Column("error_code", sa.String(length=64), nullable=True),
            sa.Column("maintenance", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("source", sa.String(length=16), nullable=False, server_default="agent"),
            sa.PrimaryKeyConstraint("id"),
            sa.CheckConstraint(
                "latency_ms IS NULL OR latency_ms >= 0",
                name="ck_monitoring_probe_samples_latency",
            ),
            sa.CheckConstraint(
                "source IN ('agent', 'panel')",
                name="ck_monitoring_probe_samples_source",
            ),
        )
        inspector = sa.inspect(bind)
        _create_index_if_missing(
            inspector,
            "ix_monitoring_probe_samples_target_time",
            "monitoring_probe_samples",
            ["target_id", "checked_at"],
        )

    # 6. Stunden-Verdichtung
    if "monitoring_rollups_hourly" not in tables:
        op.create_table(
            "monitoring_rollups_hourly",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column(
                "target_id",
                sa.Integer(),
                sa.ForeignKey("monitoring_targets.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("bucket_start", sa.DateTime(timezone=True), nullable=False),
            sa.Column("probe_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("success_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("uptime_percent", sa.Float(), nullable=True),
            sa.Column("avg_latency_ms", sa.Float(), nullable=True),
            sa.Column("p95_latency_ms", sa.Float(), nullable=True),
            sa.Column("downtime_minutes", sa.Float(), nullable=False, server_default="0"),
            sa.Column(
                "maintenance_minutes", sa.Float(), nullable=False, server_default="0"
            ),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "target_id", "bucket_start", name="uq_monitoring_rollups_hourly_target_bucket"
            ),
            sa.CheckConstraint(
                "probe_count >= 0 AND success_count >= 0 AND success_count <= probe_count",
                name="ck_monitoring_rollups_hourly_counts",
            ),
            sa.CheckConstraint(
                "downtime_minutes >= 0 AND maintenance_minutes >= 0",
                name="ck_monitoring_rollups_hourly_minutes",
            ),
            sa.CheckConstraint(
                "uptime_percent IS NULL OR (uptime_percent >= 0 AND uptime_percent <= 100)",
                name="ck_monitoring_rollups_hourly_uptime",
            ),
            sa.CheckConstraint(
                "avg_latency_ms IS NULL OR avg_latency_ms >= 0",
                name="ck_monitoring_rollups_hourly_avg_latency",
            ),
            sa.CheckConstraint(
                "p95_latency_ms IS NULL OR p95_latency_ms >= 0",
                name="ck_monitoring_rollups_hourly_p95_latency",
            ),
        )
        inspector = sa.inspect(bind)
        _create_index_if_missing(
            inspector,
            "ix_monitoring_rollups_hourly_bucket",
            "monitoring_rollups_hourly",
            ["bucket_start"],
        )

    # 7. Tages-Verdichtung
    if "monitoring_rollups_daily" not in tables:
        op.create_table(
            "monitoring_rollups_daily",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column(
                "target_id",
                sa.Integer(),
                sa.ForeignKey("monitoring_targets.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("day", sa.Date(), nullable=False),
            sa.Column("probe_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("success_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("uptime_percent", sa.Float(), nullable=True),
            sa.Column("avg_latency_ms", sa.Float(), nullable=True),
            sa.Column("p95_latency_ms", sa.Float(), nullable=True),
            sa.Column("downtime_minutes", sa.Float(), nullable=False, server_default="0"),
            sa.Column(
                "maintenance_minutes", sa.Float(), nullable=False, server_default="0"
            ),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "target_id", "day", name="uq_monitoring_rollups_daily_target_day"
            ),
            sa.CheckConstraint(
                "probe_count >= 0 AND success_count >= 0 AND success_count <= probe_count",
                name="ck_monitoring_rollups_daily_counts",
            ),
            sa.CheckConstraint(
                "downtime_minutes >= 0 AND maintenance_minutes >= 0",
                name="ck_monitoring_rollups_daily_minutes",
            ),
            sa.CheckConstraint(
                "uptime_percent IS NULL OR (uptime_percent >= 0 AND uptime_percent <= 100)",
                name="ck_monitoring_rollups_daily_uptime",
            ),
            sa.CheckConstraint(
                "avg_latency_ms IS NULL OR avg_latency_ms >= 0",
                name="ck_monitoring_rollups_daily_avg_latency",
            ),
            sa.CheckConstraint(
                "p95_latency_ms IS NULL OR p95_latency_ms >= 0",
                name="ck_monitoring_rollups_daily_p95_latency",
            ),
        )
        inspector = sa.inspect(bind)
        _create_index_if_missing(
            inspector,
            "ix_monitoring_rollups_daily_day",
            "monitoring_rollups_daily",
            ["day"],
        )

    # 8. Oeffentliche Statusvorfaelle + Timeline
    if "monitoring_status_incidents" not in tables:
        op.create_table(
            "monitoring_status_incidents",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("uuid", sa.String(length=36), nullable=False),
            sa.Column("scope", sa.String(length=16), nullable=False, server_default="customer"),
            sa.Column(
                "status_page_id",
                sa.Integer(),
                sa.ForeignKey("monitoring_status_pages.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "target_id",
                sa.Integer(),
                sa.ForeignKey("monitoring_targets.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "server_id",
                sa.Integer(),
                sa.ForeignKey("servers.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "owner_user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("title", sa.String(length=160), nullable=False),
            sa.Column("summary", sa.String(length=1000), nullable=True),
            sa.Column("impact", sa.String(length=16), nullable=False, server_default="minor"),
            sa.Column(
                "status",
                sa.String(length=16),
                nullable=False,
                server_default="investigating",
            ),
            sa.Column("is_automatic", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column(
                "source_incident_id",
                sa.Integer(),
                sa.ForeignKey("incidents.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("uuid", name="uq_monitoring_status_incidents_uuid"),
            sa.CheckConstraint(
                "scope IN ('customer', 'operator')",
                name="ck_monitoring_status_incidents_scope",
            ),
            sa.CheckConstraint(
                "status IN ('investigating', 'identified', 'monitoring', 'resolved')",
                name="ck_monitoring_status_incidents_status",
            ),
            sa.CheckConstraint(
                "impact IN ('none', 'minor', 'major', 'critical')",
                name="ck_monitoring_status_incidents_impact",
            ),
            sa.CheckConstraint(
                "resolved_at IS NULL OR resolved_at >= started_at",
                name="ck_monitoring_status_incidents_resolved",
            ),
        )
        inspector = sa.inspect(bind)
        _create_index_if_missing(
            inspector,
            "ix_monitoring_status_incidents_uuid",
            "monitoring_status_incidents",
            ["uuid"],
        )
        _create_index_if_missing(
            inspector,
            "ix_monitoring_status_incidents_page_status",
            "monitoring_status_incidents",
            ["status_page_id", "status"],
        )
        _create_index_if_missing(
            inspector,
            "ix_monitoring_status_incidents_source",
            "monitoring_status_incidents",
            ["source_incident_id"],
        )

    if "monitoring_status_incident_updates" not in tables:
        op.create_table(
            "monitoring_status_incident_updates",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column(
                "incident_id",
                sa.Integer(),
                sa.ForeignKey("monitoring_status_incidents.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("status", sa.String(length=16), nullable=False),
            sa.Column("message", sa.String(length=1000), nullable=True),
            sa.Column(
                "created_by_user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.CheckConstraint(
                "status IN ('investigating', 'identified', 'monitoring', 'resolved')",
                name="ck_monitoring_status_incident_updates_status",
            ),
        )
        inspector = sa.inspect(bind)
        _create_index_if_missing(
            inspector,
            "ix_monitoring_status_incident_updates_incident",
            "monitoring_status_incident_updates",
            ["incident_id"],
        )

    # 9. Rollen-Fallback (Pass aus)
    if "role_monitoring_quotas" not in tables:
        op.create_table(
            "role_monitoring_quotas",
            sa.Column(
                "role_id",
                sa.Integer(),
                sa.ForeignKey("roles.id", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column(
                "monitoring_min_interval_seconds",
                sa.Integer(),
                nullable=False,
                server_default="300",
            ),
            sa.Column("monitoring_max_servers", sa.Integer(), nullable=True),
            sa.Column("monitoring_max_endpoints", sa.Integer(), nullable=True),
            sa.Column(
                "monitoring_custom_domain_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column(
                "monitoring_uptime_history_days",
                sa.Integer(),
                nullable=False,
                server_default="7",
            ),
            sa.Column(
                "monitoring_discord_alerts_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.CheckConstraint(
                "monitoring_min_interval_seconds > 0",
                name="ck_role_monitoring_quotas_min_interval",
            ),
            sa.CheckConstraint(
                "monitoring_max_servers IS NULL OR monitoring_max_servers >= 0",
                name="ck_role_monitoring_quotas_max_servers",
            ),
            sa.CheckConstraint(
                "monitoring_max_endpoints IS NULL OR monitoring_max_endpoints >= 0",
                name="ck_role_monitoring_quotas_max_endpoints",
            ),
            sa.CheckConstraint(
                "monitoring_uptime_history_days > 0",
                name="ck_role_monitoring_quotas_history_days",
            ),
        )

    # 10. Typisierte Monitoring-Spalten auf pass_plans + Werks-Presets
    inspector = sa.inspect(bind)
    if "pass_plans" in _tables(inspector):
        cols = _columns(inspector, "pass_plans")
        added = False
        if "monitoring_min_interval_seconds" not in cols:
            op.add_column(
                "pass_plans",
                sa.Column(
                    "monitoring_min_interval_seconds",
                    sa.Integer(),
                    nullable=False,
                    server_default="300",
                ),
            )
            added = True
        if "monitoring_max_servers" not in cols:
            op.add_column(
                "pass_plans", sa.Column("monitoring_max_servers", sa.Integer(), nullable=True)
            )
            added = True
        if "monitoring_max_endpoints" not in cols:
            op.add_column(
                "pass_plans",
                sa.Column("monitoring_max_endpoints", sa.Integer(), nullable=True),
            )
            added = True
        if "monitoring_custom_domain_enabled" not in cols:
            op.add_column(
                "pass_plans",
                sa.Column(
                    "monitoring_custom_domain_enabled",
                    sa.Boolean(),
                    nullable=False,
                    server_default=sa.false(),
                ),
            )
            added = True
        if "monitoring_uptime_history_days" not in cols:
            op.add_column(
                "pass_plans",
                sa.Column(
                    "monitoring_uptime_history_days",
                    sa.Integer(),
                    nullable=False,
                    server_default="7",
                ),
            )
            added = True
        if "monitoring_discord_alerts_enabled" not in cols:
            op.add_column(
                "pass_plans",
                sa.Column(
                    "monitoring_discord_alerts_enabled",
                    sa.Boolean(),
                    nullable=False,
                    server_default=sa.false(),
                ),
            )
            added = True

        inspector = sa.inspect(bind)
        checks = _check_names(inspector, "pass_plans")
        if "ck_pass_plans_monitoring_min_interval" not in checks:
            op.create_check_constraint(
                "ck_pass_plans_monitoring_min_interval",
                "pass_plans",
                "monitoring_min_interval_seconds > 0",
            )
        if "ck_pass_plans_monitoring_max_servers" not in checks:
            op.create_check_constraint(
                "ck_pass_plans_monitoring_max_servers",
                "pass_plans",
                "monitoring_max_servers IS NULL OR monitoring_max_servers >= 0",
            )
        if "ck_pass_plans_monitoring_max_endpoints" not in checks:
            op.create_check_constraint(
                "ck_pass_plans_monitoring_max_endpoints",
                "pass_plans",
                "monitoring_max_endpoints IS NULL OR monitoring_max_endpoints >= 0",
            )
        if "ck_pass_plans_monitoring_history_days" not in checks:
            op.create_check_constraint(
                "ck_pass_plans_monitoring_history_days",
                "pass_plans",
                "monitoring_uptime_history_days > 0",
            )

        if added:
            for slug, interval, servers, endpoints, custom_domain, history, discord in _PASS_PLAN_PRESETS:
                servers_sql = "NULL" if servers is None else str(servers)
                endpoints_sql = "NULL" if endpoints is None else str(endpoints)
                op.execute(
                    sa.text(
                        "UPDATE pass_plans SET "
                        f"monitoring_min_interval_seconds = {interval}, "
                        f"monitoring_max_servers = {servers_sql}, "
                        f"monitoring_max_endpoints = {endpoints_sql}, "
                        f"monitoring_custom_domain_enabled = {str(custom_domain).lower()}, "
                        f"monitoring_uptime_history_days = {history}, "
                        f"monitoring_discord_alerts_enabled = {str(discord).lower()} "
                        "WHERE slug = :slug"
                    ).bindparams(slug=slug)
                )

    # 11. Shop-Add-ons: additive Monitoring-Mengen + Kategorie `monitoring`
    inspector = sa.inspect(bind)
    if "shop_addons" in _tables(inspector):
        cols = _columns(inspector, "shop_addons")
        if "extra_monitored_servers" not in cols:
            op.add_column(
                "shop_addons",
                sa.Column("extra_monitored_servers", sa.Integer(), nullable=True),
            )
        if "extra_monitoring_endpoints" not in cols:
            op.add_column(
                "shop_addons",
                sa.Column("extra_monitoring_endpoints", sa.Integer(), nullable=True),
            )
        inspector = sa.inspect(bind)
        checks = _check_names(inspector, "shop_addons")
        if "ck_shop_addons_extra_monitored_servers" not in checks:
            op.create_check_constraint(
                "ck_shop_addons_extra_monitored_servers",
                "shop_addons",
                "extra_monitored_servers IS NULL OR extra_monitored_servers >= 0",
            )
        if "ck_shop_addons_extra_monitoring_endpoints" not in checks:
            op.create_check_constraint(
                "ck_shop_addons_extra_monitoring_endpoints",
                "shop_addons",
                "extra_monitoring_endpoints IS NULL OR extra_monitoring_endpoints >= 0",
            )
        op.execute("ALTER TABLE shop_addons DROP CONSTRAINT IF EXISTS ck_shop_addons_category")
        op.create_check_constraint(
            "ck_shop_addons_category", "shop_addons", _NEW_SHOP_ADDON_CATEGORIES
        )
        op.execute(
            "UPDATE shop_addons SET scope = 'account' "
            "WHERE category = 'monitoring' AND scope IS NULL"
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = _tables(inspector)

    if "shop_addons" in tables:
        op.execute("ALTER TABLE shop_addons DROP CONSTRAINT IF EXISTS ck_shop_addons_category")
        op.execute("UPDATE shop_addons SET category = 'storage' WHERE category = 'monitoring'")
        op.create_check_constraint(
            "ck_shop_addons_category", "shop_addons", _OLD_SHOP_ADDON_CATEGORIES
        )
        checks = _check_names(inspector, "shop_addons")
        for name in (
            "ck_shop_addons_extra_monitored_servers",
            "ck_shop_addons_extra_monitoring_endpoints",
        ):
            if name in checks:
                op.drop_constraint(name, "shop_addons", type_="check")
        cols = _columns(inspector, "shop_addons")
        for column in ("extra_monitoring_endpoints", "extra_monitored_servers"):
            if column in cols:
                op.drop_column("shop_addons", column)

    if "pass_plans" in tables:
        inspector = sa.inspect(bind)
        checks = _check_names(inspector, "pass_plans")
        for name in (
            "ck_pass_plans_monitoring_min_interval",
            "ck_pass_plans_monitoring_max_servers",
            "ck_pass_plans_monitoring_max_endpoints",
            "ck_pass_plans_monitoring_history_days",
        ):
            if name in checks:
                op.drop_constraint(name, "pass_plans", type_="check")
        cols = _columns(inspector, "pass_plans")
        for column in reversed(_PASS_PLAN_MONITORING_COLUMNS):
            if column in cols:
                op.drop_column("pass_plans", column)

    for table in (
        "role_monitoring_quotas",
        "monitoring_status_incident_updates",
        "monitoring_status_incidents",
        "monitoring_rollups_daily",
        "monitoring_rollups_hourly",
        "monitoring_probe_samples",
        "monitoring_alert_channels",
        "monitoring_maintenance_windows",
        "monitoring_targets",
        "monitoring_status_pages",
    ):
        if table in _tables(sa.inspect(bind)):
            op.drop_table(table)

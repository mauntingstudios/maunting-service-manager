"""Alarm-Pipeline: Hysterese-Zustand, Zustellprotokoll und Schwellen-Overrides (Phase 4.4).

Legt ``monitoring_alert_states`` (Hysterese, Cooldown, Deduplizierung je Ziel)
und ``monitoring_alert_deliveries`` (Zustellprotokoll) an und ergaenzt
``monitoring_targets`` sowie ``monitoring_status_pages`` um optionale
Schwellenwert-Overrides.

Revision ID: 20261216_04
Revises: 20261216_03
Create Date: 2026-12-16
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261216_04"
down_revision: Union[str, None] = "20261216_03"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_OVERRIDE_COLUMNS = (
    "alert_failure_threshold",
    "alert_recovery_threshold",
    "alert_cooldown_seconds",
)
_OVERRIDE_CHECK = (
    "(alert_failure_threshold IS NULL OR (alert_failure_threshold >= 1 AND alert_failure_threshold <= 100)) AND "
    "(alert_recovery_threshold IS NULL OR (alert_recovery_threshold >= 1 AND alert_recovery_threshold <= 100)) AND "
    "(alert_cooldown_seconds IS NULL OR (alert_cooldown_seconds >= 0 AND alert_cooldown_seconds <= 86400))"
)
_ALERT_EVENTS = "'outage', 'degraded', 'recovery', 'maintenance_start', 'maintenance_end', 'test'"
_ALERT_STATUSES = "'pending', 'sent', 'failed', 'skipped'"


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


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = _tables(inspector)

    # 1. Optionale Schwellenwert-Overrides je Ziel und Statusseite
    for table, check_name in (
        ("monitoring_targets", "ck_monitoring_targets_alert_thresholds"),
        ("monitoring_status_pages", "ck_monitoring_status_pages_alert_thresholds"),
    ):
        if table not in tables:
            continue
        cols = _columns(inspector, table)
        for column in _OVERRIDE_COLUMNS:
            if column in cols:
                continue
            op.add_column(table, sa.Column(column, sa.Integer(), nullable=True))
        if check_name not in _check_names(inspector, table):
            op.create_check_constraint(check_name, table, _OVERRIDE_CHECK)

    # 2. Hysterese-/Cooldown-Zustand je Pruefziel
    if "monitoring_alert_states" not in tables:
        op.create_table(
            "monitoring_alert_states",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column(
                "target_id",
                sa.Integer(),
                sa.ForeignKey("monitoring_targets.id", ondelete="CASCADE"),
                nullable=False,
                unique=True,
            ),
            sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("consecutive_successes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("outage_active", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("outage_started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("outage_alert_sent_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("degraded_active", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("last_alert_type", sa.String(length=32), nullable=True),
            sa.Column("last_alert_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_recovery_alert_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.CheckConstraint(
                "consecutive_failures >= 0 AND consecutive_successes >= 0",
                name="ck_monitoring_alert_states_counters",
            ),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_monitoring_alert_states_outage", "monitoring_alert_states", ["outage_active"]
        )

    # 3. Zustellprotokoll
    if "monitoring_alert_deliveries" not in tables:
        op.create_table(
            "monitoring_alert_deliveries",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column(
                "channel_id",
                sa.Integer(),
                sa.ForeignKey("monitoring_alert_channels.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("channel_type", sa.String(length=24), nullable=False),
            sa.Column("scope", sa.String(length=16), nullable=False),
            sa.Column(
                "owner_user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "target_id",
                sa.Integer(),
                sa.ForeignKey("monitoring_targets.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "maintenance_window_id",
                sa.Integer(),
                sa.ForeignKey("monitoring_maintenance_windows.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "status_incident_id",
                sa.Integer(),
                sa.ForeignKey("monitoring_status_incidents.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("event_type", sa.String(length=32), nullable=False),
            sa.Column("subject", sa.String(length=200), nullable=True),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
            sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("response_code", sa.Integer(), nullable=True),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("details", sa.Text(), nullable=True),
            sa.Column("dedup_key", sa.String(length=255), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
            sa.CheckConstraint(
                f"event_type IN ({_ALERT_EVENTS})",
                name="ck_monitoring_alert_deliveries_event_type",
            ),
            sa.CheckConstraint(
                f"status IN ({_ALERT_STATUSES})",
                name="ck_monitoring_alert_deliveries_status",
            ),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_monitoring_alert_deliveries_channel_created",
            "monitoring_alert_deliveries",
            ["channel_id", "created_at"],
        )
        op.create_index(
            "ix_monitoring_alert_deliveries_scope_created",
            "monitoring_alert_deliveries",
            ["scope", "created_at"],
        )
        op.create_index(
            "ix_monitoring_alert_deliveries_target",
            "monitoring_alert_deliveries",
            ["target_id"],
        )
        op.create_index(
            "uq_monitoring_alert_deliveries_dedup",
            "monitoring_alert_deliveries",
            ["dedup_key"],
            unique=True,
            postgresql_where=sa.text("dedup_key IS NOT NULL"),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = _tables(inspector)

    for table in ("monitoring_alert_deliveries", "monitoring_alert_states"):
        if table in _tables(sa.inspect(bind)):
            op.drop_table(table)

    for table, check_name in (
        ("monitoring_targets", "ck_monitoring_targets_alert_thresholds"),
        ("monitoring_status_pages", "ck_monitoring_status_pages_alert_thresholds"),
    ):
        if table not in tables:
            continue
        inspector = sa.inspect(bind)
        if check_name in _check_names(inspector, table):
            op.drop_constraint(check_name, table, type_="check")
        cols = _columns(inspector, table)
        for column in reversed(_OVERRIDE_COLUMNS):
            if column in cols:
                op.drop_column(table, column)

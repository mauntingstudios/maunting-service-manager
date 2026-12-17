"""Monitoring-Proben und Zielstatus (Phase 4.2).

Ergaenzt ``monitoring_targets`` um den stabilen Betreiber-Schluessel
(``target_key``) und den letzten Probenstand (``last_checked_at``,
``last_status``, ``last_latency_ms``, ``last_error_code``, ``last_success``).
``monitoring_probe_samples`` erhaelt ``sample_uid`` als eindeutige Kennung
fuer idempotente Agent-Synchronisation.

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

_TARGET_COLUMNS = (
    ("target_key", sa.Column("target_key", sa.String(length=64), nullable=True)),
    (
        "last_checked_at",
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
    ),
    ("last_status", sa.Column("last_status", sa.String(length=16), nullable=True)),
    ("last_latency_ms", sa.Column("last_latency_ms", sa.Float(), nullable=True)),
    ("last_error_code", sa.Column("last_error_code", sa.String(length=64), nullable=True)),
    ("last_success", sa.Column("last_success", sa.Boolean(), nullable=True)),
)


def _columns(inspector, table: str) -> set[str]:
    return {col["name"] for col in inspector.get_columns(table)}


def _index_names(inspector, table: str) -> set[str]:
    return {idx["name"] for idx in inspector.get_indexes(table)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "monitoring_targets" in tables:
        existing = _columns(inspector, "monitoring_targets")
        for name, column in _TARGET_COLUMNS:
            if name not in existing:
                op.add_column("monitoring_targets", column)
        inspector = sa.inspect(bind)
        if "uq_monitoring_targets_operator_key" not in _index_names(
            inspector, "monitoring_targets"
        ):
            if bind.dialect.name == "postgresql":
                op.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_monitoring_targets_operator_key "
                    "ON monitoring_targets (target_key) WHERE target_key IS NOT NULL"
                )
            else:
                op.create_index(
                    "uq_monitoring_targets_operator_key",
                    "monitoring_targets",
                    ["target_key"],
                    unique=True,
                )

    if "monitoring_probe_samples" in tables:
        existing = _columns(inspector, "monitoring_probe_samples")
        if "sample_uid" not in existing:
            op.add_column(
                "monitoring_probe_samples",
                sa.Column("sample_uid", sa.String(length=64), nullable=True),
            )
        inspector = sa.inspect(bind)
        if "uq_monitoring_probe_samples_uid" not in _index_names(
            inspector, "monitoring_probe_samples"
        ):
            if bind.dialect.name == "postgresql":
                op.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_monitoring_probe_samples_uid "
                    "ON monitoring_probe_samples (sample_uid) WHERE sample_uid IS NOT NULL"
                )
            else:
                op.create_index(
                    "uq_monitoring_probe_samples_uid",
                    "monitoring_probe_samples",
                    ["sample_uid"],
                    unique=True,
                )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "monitoring_probe_samples" in tables:
        if "uq_monitoring_probe_samples_uid" in _index_names(
            inspector, "monitoring_probe_samples"
        ):
            op.drop_index(
                "uq_monitoring_probe_samples_uid", table_name="monitoring_probe_samples"
            )
        existing = _columns(inspector, "monitoring_probe_samples")
        if "sample_uid" in existing:
            op.drop_column("monitoring_probe_samples", "sample_uid")

    if "monitoring_targets" in tables:
        if "uq_monitoring_targets_operator_key" in _index_names(
            inspector, "monitoring_targets"
        ):
            op.drop_index(
                "uq_monitoring_targets_operator_key", table_name="monitoring_targets"
            )
        existing = _columns(inspector, "monitoring_targets")
        for name, _column in reversed(_TARGET_COLUMNS):
            if name in existing:
                op.drop_column("monitoring_targets", name)

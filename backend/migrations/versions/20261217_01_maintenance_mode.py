"""Wartungsmodus: Guardian-Zustand und Node-Option am Wartungsfenster (Phase 4.3).

Ergaenzt ``servers.guardian_maintenance_json`` fuer den expliziten
Guardian-Zustand ``maintenance`` ohne 4-Stunden-Deckel und
``monitoring_maintenance_windows.shutdown_servers`` fuer das optionale
Herunterfahren der Server einer Node-Wartung.

Revision ID: 20261217_01
Revises: 20261216_05
Create Date: 2026-12-17
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261217_01"
down_revision: Union[str, None] = "20261216_05"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(inspector, table: str) -> set[str]:
    return {col["name"] for col in inspector.get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "servers" in tables and "guardian_maintenance_json" not in _columns(inspector, "servers"):
        op.add_column(
            "servers",
            sa.Column("guardian_maintenance_json", sa.Text(), nullable=True),
        )

    if "monitoring_maintenance_windows" in tables:
        columns = _columns(inspector, "monitoring_maintenance_windows")
        if "shutdown_servers" not in columns:
            op.add_column(
                "monitoring_maintenance_windows",
                sa.Column(
                    "shutdown_servers",
                    sa.Boolean(),
                    nullable=False,
                    server_default=sa.false(),
                ),
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "monitoring_maintenance_windows" in tables:
        if "shutdown_servers" in _columns(inspector, "monitoring_maintenance_windows"):
            op.drop_column("monitoring_maintenance_windows", "shutdown_servers")

    if "servers" in tables:
        if "guardian_maintenance_json" in _columns(inspector, "servers"):
            op.drop_column("servers", "guardian_maintenance_json")

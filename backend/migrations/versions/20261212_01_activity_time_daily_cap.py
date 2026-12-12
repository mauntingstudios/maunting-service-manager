"""Ergänzt tägliche Deckelung auf user_activity_times gegen XP-Missbrauch.

Revision ID: 20261212_01
Revises: 20261211_02
Create Date: 2026-12-12
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261212_01"
down_revision: Union[str, None] = "20261211_02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _col_names(inspector: sa.Inspector, table: str) -> set[str]:
    return {c["name"] for c in inspector.get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "user_activity_times" not in tables:
        return

    cols = _col_names(inspector, "user_activity_times")
    if "daily_date" not in cols:
        op.add_column("user_activity_times", sa.Column("daily_date", sa.Date(), nullable=True))
    if "daily_seconds" not in cols:
        op.add_column(
            "user_activity_times",
            sa.Column(
                "daily_seconds",
                sa.Integer(),
                nullable=False,
                server_default=sa.text("0"),
            ),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "user_activity_times" not in tables:
        return

    cols = _col_names(inspector, "user_activity_times")
    if "daily_seconds" in cols:
        op.drop_column("user_activity_times", "daily_seconds")
    if "daily_date" in cols:
        op.drop_column("user_activity_times", "daily_date")

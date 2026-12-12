"""Ergaenzt persoenliche KI-Stilvorgaben am Benutzerkonto.

Revision ID: 20261210_01
Revises: 20261202_03
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261210_01"
down_revision: Union[str, None] = "20261202_03"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _col_names(inspector: sa.Inspector, table: str) -> set[str]:
    return {c["name"] for c in inspector.get_columns(table)}


def _check_names(inspector: sa.Inspector, table: str) -> set[str]:
    return {
        c["name"]
        for c in inspector.get_check_constraints(table)
        if c.get("name")
    }


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "users" in tables:
        cols = _col_names(inspector, "users")
        if "ai_style_preset" not in cols:
            op.add_column(
                "users",
                sa.Column(
                    "ai_style_preset",
                    sa.String(length=24),
                    nullable=False,
                    server_default="singra",
                ),
            )
        if "ai_custom_instructions" not in cols:
            op.add_column(
                "users",
                sa.Column("ai_custom_instructions", sa.Text(), nullable=True),
            )
        checks = _check_names(inspector, "users")
        if "ck_users_ai_style_preset" not in checks:
            op.create_check_constraint(
                "ck_users_ai_style_preset",
                "users",
                "ai_style_preset IN ('singra', 'casual', 'professional', 'concise')",
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "users" in tables:
        checks = _check_names(inspector, "users")
        if "ck_users_ai_style_preset" in checks:
            op.drop_constraint("ck_users_ai_style_preset", "users", type_="check")
        cols = _col_names(inspector, "users")
        if "ai_custom_instructions" in cols:
            op.drop_column("users", "ai_custom_instructions")
        if "ai_style_preset" in cols:
            op.drop_column("users", "ai_style_preset")

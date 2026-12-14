"""Kontextgroesse an der Pass-Stufe.

Der KI-Rechner liefert jetzt auch die Kontextgroesse. Sie kommt bei aktivem
Pass aus der Stufe und ohne Pass aus den Rollen, wie jede andere KI-Menge.

Revision ID: 20261214_04
Revises: 20261214_03
Create Date: 2026-12-14
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261214_04"
down_revision: Union[str, None] = "20261214_03"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(inspector, table: str) -> set[str]:
    return {col["name"] for col in inspector.get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "pass_plans" not in set(inspector.get_table_names()):
        return
    if "ai_max_context_tokens" in _columns(inspector, "pass_plans"):
        return
    op.add_column(
        "pass_plans",
        sa.Column("ai_max_context_tokens", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "pass_plans" not in set(inspector.get_table_names()):
        return
    if "ai_max_context_tokens" not in _columns(inspector, "pass_plans"):
        return
    op.drop_column("pass_plans", "ai_max_context_tokens")

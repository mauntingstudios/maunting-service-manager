"""Kosmetik-Zuweisungen an Pass-Stufen.

Eine Stufe kann feste globale Kosmetik-Artikel enthalten. Je Zuweisung wird
gespeichert, ob der Artikel beim Abo-Ende behalten werden darf.

Revision ID: 20261215_01
Revises: 20261214_04
Create Date: 2026-12-15
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261215_01"
down_revision: Union[str, None] = "20261214_04"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "pass_plan_cosmetics" in set(inspector.get_table_names()):
        return
    op.create_table(
        "pass_plan_cosmetics",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "plan_id",
            sa.Integer(),
            sa.ForeignKey("pass_plans.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "cosmetic_id",
            sa.Integer(),
            sa.ForeignKey("cosmetic_items.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "keep_on_end",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.UniqueConstraint(
            "plan_id", "cosmetic_id",
            name="uq_pass_plan_cosmetics_plan_cosmetic",
        ),
    )
    op.create_index(
        "ix_pass_plan_cosmetics_plan_id",
        "pass_plan_cosmetics",
        ["plan_id"],
    )
    op.create_index(
        "ix_pass_plan_cosmetics_cosmetic_id",
        "pass_plan_cosmetics",
        ["cosmetic_id"],
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "pass_plan_cosmetics" not in set(inspector.get_table_names()):
        return
    op.drop_table("pass_plan_cosmetics")

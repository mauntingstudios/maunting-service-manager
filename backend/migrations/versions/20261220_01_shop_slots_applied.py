"""Merkt sich, wie viele Extra-Slots ein Add-on schon auf den Server gelegt hat.

Ohne diesen Wert laesst sich bei Servern ohne aktiven Server-Vertrag nicht
zwischen Basis-Slots und bereits geschriebenen Add-on-Slots unterscheiden.
Analog zu ``disk_applied_gb`` (Migration 20261214_03).

Revision ID: 20261220_01
Revises: 20261219_02
Create Date: 2026-12-20
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261220_01"
down_revision: Union[str, None] = "20261219_02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(inspector, table: str) -> set[str]:
    return {col["name"] for col in inspector.get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "shop_entitlements" not in set(inspector.get_table_names()):
        return
    if "slots_applied" in _columns(inspector, "shop_entitlements"):
        return
    op.add_column(
        "shop_entitlements",
        sa.Column("slots_applied", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "shop_entitlements" not in set(inspector.get_table_names()):
        return
    if "slots_applied" not in _columns(inspector, "shop_entitlements"):
        return
    op.drop_column("shop_entitlements", "slots_applied")

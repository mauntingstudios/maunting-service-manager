"""Merkt sich, wie viel Platte ein Add-on schon auf den Server gelegt hat.

Ohne diesen Wert wuerde ein zweiter Aufruf die Platte erneut erhoehen. Die
Spalte zaehlt nur die GB, die aus dem Add-on kommen, nicht die Grundplatte.

Revision ID: 20261214_03
Revises: 20261214_02
Create Date: 2026-12-14
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261214_03"
down_revision: Union[str, None] = "20261214_02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(inspector, table: str) -> set[str]:
    return {col["name"] for col in inspector.get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "shop_entitlements" not in set(inspector.get_table_names()):
        return
    if "disk_applied_gb" in _columns(inspector, "shop_entitlements"):
        return
    op.add_column(
        "shop_entitlements",
        sa.Column("disk_applied_gb", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "shop_entitlements" not in set(inspector.get_table_names()):
        return
    if "disk_applied_gb" not in _columns(inspector, "shop_entitlements"):
        return
    op.drop_column("shop_entitlements", "disk_applied_gb")

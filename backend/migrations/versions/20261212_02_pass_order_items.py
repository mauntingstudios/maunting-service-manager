"""Erlaubt kind='pass' in shop_order_items für gemeinsame Pass-/Shop-Abrechnung.

Revision ID: 20261212_02
Revises: 20261212_01
Create Date: 2026-12-12
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261212_02"
down_revision: Union[str, None] = "20261212_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "shop_order_items" not in set(inspector.get_table_names()):
        return

    if bind.dialect.name == "postgresql":
        op.execute(
            "ALTER TABLE shop_order_items DROP CONSTRAINT IF EXISTS ck_shop_order_items_kind"
        )
        op.create_check_constraint(
            "ck_shop_order_items_kind",
            "shop_order_items",
            "kind IN ('plan', 'addon', 'pass')",
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "shop_order_items" not in set(inspector.get_table_names()):
        return

    if bind.dialect.name == "postgresql":
        op.execute(
            "ALTER TABLE shop_order_items DROP CONSTRAINT IF EXISTS ck_shop_order_items_kind"
        )
        op.create_check_constraint(
            "ck_shop_order_items_kind",
            "shop_order_items",
            "kind IN ('plan', 'addon')",
        )

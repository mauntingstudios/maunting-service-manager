"""Gutschein-Geltungsbereich um den Mounting Pass erweitern.

Revision ID: 20261215_03
Revises: 20261215_02
Create Date: 2026-12-15
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261215_03"
down_revision: Union[str, None] = "20261215_02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(inspector, table: str) -> bool:
    return table in set(inspector.get_table_names())


def _check_names(inspector, table: str) -> set[str]:
    return {
        ck["name"]
        for ck in inspector.get_check_constraints(table)
        if ck.get("name")
    }


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not _table_exists(inspector, "shop_coupons"):
        return
    if "ck_shop_coupons_scope" in _check_names(inspector, "shop_coupons"):
        op.drop_constraint("ck_shop_coupons_scope", "shop_coupons", type_="check")
    op.create_check_constraint(
        "ck_shop_coupons_scope",
        "shop_coupons",
        "scope IN ('all', 'plans', 'addons', 'pass')",
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not _table_exists(inspector, "shop_coupons"):
        return
    op.execute("UPDATE shop_coupons SET scope = 'all' WHERE scope = 'pass'")
    if "ck_shop_coupons_scope" in _check_names(inspector, "shop_coupons"):
        op.drop_constraint("ck_shop_coupons_scope", "shop_coupons", type_="check")
    op.create_check_constraint(
        "ck_shop_coupons_scope",
        "shop_coupons",
        "scope IN ('all', 'plans', 'addons')",
    )

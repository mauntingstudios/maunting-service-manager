"""Widerrufsverzicht-Nachweis (§ 356 Abs. 5 BGB) an shop_orders.

Revision ID: 20261219_01
Revises: 20261217_03
Create Date: 2026-12-19
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261219_01"
down_revision: Union[str, None] = "20261217_03"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return set()
    return {col["name"] for col in inspector.get_columns(table)}


def upgrade() -> None:
    cols = _columns("shop_orders")
    if not cols:
        return
    if "withdrawal_immediate_consent_at" not in cols:
        op.add_column(
            "shop_orders",
            sa.Column(
                "withdrawal_immediate_consent_at",
                sa.DateTime(timezone=True),
                nullable=True,
            ),
        )
    if "withdrawal_consent_text_version" not in cols:
        op.add_column(
            "shop_orders",
            sa.Column(
                "withdrawal_consent_text_version",
                sa.String(length=32),
                nullable=True,
            ),
        )


def downgrade() -> None:
    cols = _columns("shop_orders")
    if "withdrawal_consent_text_version" in cols:
        op.drop_column("shop_orders", "withdrawal_consent_text_version")
    if "withdrawal_immediate_consent_at" in cols:
        op.drop_column("shop_orders", "withdrawal_immediate_consent_at")

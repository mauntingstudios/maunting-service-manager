"""Shop-Haertung: Dispute-Grund, Order-Idempotenz und Abo-Folgerechnungen.

Revision ID: 20261202_01
Revises: 20261201_01
Create Date: 2026-12-02
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261202_01"
down_revision: Union[str, None] = "20261201_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _col_names(inspector: sa.Inspector, table: str) -> set[str]:
    return {c["name"] for c in inspector.get_columns(table)}


def _check_names(inspector: sa.Inspector, table: str) -> set[str]:
    return {c["name"] for c in inspector.get_check_constraints(table) if c.get("name")}


def _unique_names(inspector: sa.Inspector, table: str) -> set[str]:
    return {c["name"] for c in inspector.get_unique_constraints(table) if c.get("name")}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "shop_entitlements" in tables:
        checks = _check_names(inspector, "shop_entitlements")
        if "ck_shop_entitlements_purge_reason" in checks:
            op.drop_constraint(
                "ck_shop_entitlements_purge_reason",
                "shop_entitlements",
                type_="check",
            )
        op.create_check_constraint(
            "ck_shop_entitlements_purge_reason",
            "shop_entitlements",
            "purge_reason IS NULL OR purge_reason IN "
            "('voluntary_cancel', 'unpaid', 'refund', 'dispute_lost')",
        )

    if "shop_orders" in tables:
        cols = _col_names(inspector, "shop_orders")
        if "idempotency_key" not in cols:
            op.add_column(
                "shop_orders",
                sa.Column("idempotency_key", sa.String(length=128), nullable=True),
            )
        uniques = _unique_names(inspector, "shop_orders")
        if "uq_shop_orders_user_idempotency" not in uniques:
            op.create_unique_constraint(
                "uq_shop_orders_user_idempotency",
                "shop_orders",
                ["user_id", "idempotency_key"],
            )

    if "shop_invoices" in tables:
        cols = _col_names(inspector, "shop_invoices")
        if "stripe_invoice_id" not in cols:
            op.add_column(
                "shop_invoices",
                sa.Column("stripe_invoice_id", sa.String(length=128), nullable=True),
            )
        uniques = _unique_names(inspector, "shop_invoices")
        if "uq_shop_invoices_stripe_invoice_id" not in uniques:
            op.create_unique_constraint(
                "uq_shop_invoices_stripe_invoice_id",
                "shop_invoices",
                ["stripe_invoice_id"],
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "shop_invoices" in tables:
        uniques = _unique_names(inspector, "shop_invoices")
        if "uq_shop_invoices_stripe_invoice_id" in uniques:
            op.drop_constraint(
                "uq_shop_invoices_stripe_invoice_id",
                "shop_invoices",
                type_="unique",
            )
        cols = _col_names(inspector, "shop_invoices")
        if "stripe_invoice_id" in cols:
            op.drop_column("shop_invoices", "stripe_invoice_id")

    if "shop_orders" in tables:
        uniques = _unique_names(inspector, "shop_orders")
        if "uq_shop_orders_user_idempotency" in uniques:
            op.drop_constraint(
                "uq_shop_orders_user_idempotency",
                "shop_orders",
                type_="unique",
            )
        cols = _col_names(inspector, "shop_orders")
        if "idempotency_key" in cols:
            op.drop_column("shop_orders", "idempotency_key")

    if "shop_entitlements" in tables:
        op.execute(
            sa.text(
                "UPDATE shop_entitlements SET purge_reason = 'refund' "
                "WHERE purge_reason = 'dispute_lost'"
            )
        )
        checks = _check_names(inspector, "shop_entitlements")
        if "ck_shop_entitlements_purge_reason" in checks:
            op.drop_constraint(
                "ck_shop_entitlements_purge_reason",
                "shop_entitlements",
                type_="check",
            )
        op.create_check_constraint(
            "ck_shop_entitlements_purge_reason",
            "shop_entitlements",
            "purge_reason IS NULL OR purge_reason IN ('voluntary_cancel', 'unpaid', 'refund')",
        )

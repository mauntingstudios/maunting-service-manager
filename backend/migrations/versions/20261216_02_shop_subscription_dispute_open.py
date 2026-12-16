"""Merkt sich einen offenen Stripe-Dispute am Shop-Abo.

Ein offener Chargeback sperrt das Abo samt Pass. Bis zur Entscheidung darf ein
spaeteres `customer.subscription.updated` oder `invoice.paid` die Sperre nicht
aufheben.

Revision ID: 20261216_02
Revises: 20261216_01
Create Date: 2026-12-16
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261216_02"
down_revision: Union[str, None] = "20261216_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(inspector, table: str) -> set[str]:
    return {col["name"] for col in inspector.get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "shop_subscriptions" not in set(inspector.get_table_names()):
        return
    if "dispute_open" in _columns(inspector, "shop_subscriptions"):
        return
    op.add_column(
        "shop_subscriptions",
        sa.Column(
            "dispute_open",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "shop_subscriptions" not in set(inspector.get_table_names()):
        return
    if "dispute_open" not in _columns(inspector, "shop_subscriptions"):
        return
    op.drop_column("shop_subscriptions", "dispute_open")

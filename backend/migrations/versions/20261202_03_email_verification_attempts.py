"""Fuegt attempts-Zaehler fuer E-Mail-Verifikationscodes hinzu.

Revision ID: 20261202_03
Revises: 20261202_02
Create Date: 2026-12-02
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261202_03"
down_revision: Union[str, None] = "20261202_02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _col_names(inspector: sa.Inspector, table: str) -> set[str]:
    return {c["name"] for c in inspector.get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "email_verifications" in tables:
        cols = _col_names(inspector, "email_verifications")
        if "attempts" not in cols:
            op.add_column(
                "email_verifications",
                sa.Column(
                    "attempts",
                    sa.Integer(),
                    nullable=False,
                    server_default="0",
                ),
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "email_verifications" in tables:
        cols = _col_names(inspector, "email_verifications")
        if "attempts" in cols:
            op.drop_column("email_verifications", "attempts")

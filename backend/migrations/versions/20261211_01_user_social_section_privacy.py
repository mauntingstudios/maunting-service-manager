"""Ergaenzt bereichsbezogene Sichtbarkeits-Schalter fuer das oeffentliche Profil.

Revision ID: 20261211_01
Revises: 20261210_01
Create Date: 2026-12-11
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261211_01"
down_revision: Union[str, None] = "20261210_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMNS = (
    "social_show_info",
    "social_show_activity",
    "social_show_achievements",
)


def _col_names(inspector: sa.Inspector, table: str) -> set[str]:
    return {c["name"] for c in inspector.get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "users" in tables:
        cols = _col_names(inspector, "users")
        for col_name in _COLUMNS:
            if col_name not in cols:
                op.add_column(
                    "users",
                    sa.Column(
                        col_name,
                        sa.Boolean(),
                        nullable=False,
                        server_default=sa.true(),
                    ),
                )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "users" in tables:
        cols = _col_names(inspector, "users")
        for col_name in reversed(_COLUMNS):
            if col_name in cols:
                op.drop_column("users", col_name)

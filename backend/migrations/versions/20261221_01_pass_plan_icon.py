"""add pass plan custom icon columns

Revision ID: 20261221_01
Revises: 20261220_02
Create Date: 2026-12-21
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261221_01"
down_revision: Union[str, None] = "20261220_02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {col["name"] for col in inspector.get_columns("pass_plans")}

    if "icon_filename" not in columns:
        op.add_column(
            "pass_plans",
            sa.Column("icon_filename", sa.String(length=160), nullable=True),
        )
    if "icon_static_filename" not in columns:
        op.add_column(
            "pass_plans",
            sa.Column("icon_static_filename", sa.String(length=160), nullable=True),
        )
    if "icon_is_animated" not in columns:
        op.add_column(
            "pass_plans",
            sa.Column(
                "icon_is_animated",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
        )
    if "icon_version" not in columns:
        op.add_column(
            "pass_plans",
            sa.Column("icon_version", sa.String(length=32), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {col["name"] for col in inspector.get_columns("pass_plans")}

    for name in ("icon_version", "icon_is_animated", "icon_static_filename", "icon_filename"):
        if name in columns:
            op.drop_column("pass_plans", name)

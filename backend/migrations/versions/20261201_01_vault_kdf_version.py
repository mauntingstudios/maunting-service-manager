"""Add KDF version tracking columns to vault_user_settings.

Revision ID: 20261201_01
Revises: 20261128_01
Create Date: 2026-12-01
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261201_01"
down_revision: Union[str, None] = "20261128_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "vault_user_settings" not in set(inspector.get_table_names()):
        return

    cols = {c["name"] for c in inspector.get_columns("vault_user_settings")}
    if "kdf_version" not in cols:
        op.add_column(
            "vault_user_settings",
            sa.Column("kdf_version", sa.Integer(), nullable=False, server_default="1"),
        )
    if "pending_kdf_version" not in cols:
        op.add_column(
            "vault_user_settings",
            sa.Column("pending_kdf_version", sa.Integer(), nullable=True),
        )
    if "old_kdf_version" not in cols:
        op.add_column(
            "vault_user_settings",
            sa.Column("old_kdf_version", sa.Integer(), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "vault_user_settings" not in set(inspector.get_table_names()):
        return

    cols = {c["name"] for c in inspector.get_columns("vault_user_settings")}
    for name in ("old_kdf_version", "pending_kdf_version", "kdf_version"):
        if name in cols:
            op.drop_column("vault_user_settings", name)

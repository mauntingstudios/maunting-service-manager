"""Haertung von Blind-Sync-Freeze, E2EE-Signaturen, Notizschluessel-Umschlag und KI-Projekt-DB-Bindung.

Revision ID: 20261202_02
Revises: 20261202_01
Create Date: 2026-12-02
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261202_02"
down_revision: Union[str, None] = "20261202_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _col_names(inspector: sa.Inspector, table: str) -> set[str]:
    return {c["name"] for c in inspector.get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "vault_blind_buckets" in tables:
        cols = _col_names(inspector, "vault_blind_buckets")
        if "freeze_state" not in cols:
            op.add_column(
                "vault_blind_buckets",
                sa.Column("freeze_state", sa.String(length=24), nullable=True),
            )

    if "e2ee_account_key_vault" in tables:
        cols = _col_names(inspector, "e2ee_account_key_vault")
        if "sender_device_id" not in cols:
            op.add_column(
                "e2ee_account_key_vault",
                sa.Column("sender_device_id", sa.String(length=64), nullable=True),
            )
        if "bundle_signature" not in cols:
            op.add_column(
                "e2ee_account_key_vault",
                sa.Column("bundle_signature", sa.Text(), nullable=True),
            )

    if "e2ee_chat_keys" in tables:
        cols = _col_names(inspector, "e2ee_chat_keys")
        if "sender_user_id" not in cols:
            op.add_column(
                "e2ee_chat_keys",
                sa.Column(
                    "sender_user_id",
                    sa.Integer(),
                    sa.ForeignKey("users.id", ondelete="SET NULL"),
                    nullable=True,
                ),
            )
        if "key_signature" not in cols:
            op.add_column(
                "e2ee_chat_keys",
                sa.Column("key_signature", sa.Text(), nullable=True),
            )

    if "e2ee_message_reactions" in tables:
        cols = _col_names(inspector, "e2ee_message_reactions")
        if "key_version" not in cols:
            op.add_column(
                "e2ee_message_reactions",
                sa.Column("key_version", sa.Integer(), nullable=True),
            )

    if "users" in tables:
        cols = _col_names(inspector, "users")
        if "notes_key_envelope" not in cols:
            op.add_column(
                "users",
                sa.Column("notes_key_envelope", sa.Text(), nullable=True),
            )
        if "notes_key_envelope_device" not in cols:
            op.add_column(
                "users",
                sa.Column("notes_key_envelope_device", sa.String(length=64), nullable=True),
            )
        if "notes_key_envelope_sig" not in cols:
            op.add_column(
                "users",
                sa.Column("notes_key_envelope_sig", sa.Text(), nullable=True),
            )

    if "ai_projects" in tables:
        cols = _col_names(inspector, "ai_projects")
        for col_name in (
            "bound_dev_server_id",
            "bound_dev_database_id",
            "bound_prod_server_id",
            "bound_prod_database_id",
        ):
            if col_name not in cols:
                op.add_column(
                    "ai_projects",
                    sa.Column(col_name, sa.Integer(), nullable=True),
                )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "ai_projects" in tables:
        cols = _col_names(inspector, "ai_projects")
        for col_name in (
            "bound_prod_database_id",
            "bound_prod_server_id",
            "bound_dev_database_id",
            "bound_dev_server_id",
        ):
            if col_name in cols:
                op.drop_column("ai_projects", col_name)

    if "users" in tables:
        cols = _col_names(inspector, "users")
        for col_name in (
            "notes_key_envelope_sig",
            "notes_key_envelope_device",
            "notes_key_envelope",
        ):
            if col_name in cols:
                op.drop_column("users", col_name)

    if "e2ee_message_reactions" in tables:
        cols = _col_names(inspector, "e2ee_message_reactions")
        if "key_version" in cols:
            op.drop_column("e2ee_message_reactions", "key_version")

    if "e2ee_chat_keys" in tables:
        cols = _col_names(inspector, "e2ee_chat_keys")
        if "key_signature" in cols:
            op.drop_column("e2ee_chat_keys", "key_signature")
        if "sender_user_id" in cols:
            op.drop_column("e2ee_chat_keys", "sender_user_id")

    if "e2ee_account_key_vault" in tables:
        cols = _col_names(inspector, "e2ee_account_key_vault")
        if "bundle_signature" in cols:
            op.drop_column("e2ee_account_key_vault", "bundle_signature")
        if "sender_device_id" in cols:
            op.drop_column("e2ee_account_key_vault", "sender_device_id")

    if "vault_blind_buckets" in tables:
        cols = _col_names(inspector, "vault_blind_buckets")
        if "freeze_state" in cols:
            op.drop_column("vault_blind_buckets", "freeze_state")

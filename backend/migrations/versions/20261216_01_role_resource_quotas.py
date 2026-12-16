"""Rollen-Kontingente fuer Backups & Cosmetics (Pass aus) und nullable max_custom_cosmetics.

Revision ID: 20261216_01
Revises: 20261215_03
Create Date: 2026-12-16
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261216_01"
down_revision: Union[str, None] = "20261215_03"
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

    if not _table_exists(inspector, "role_resource_quotas"):
        op.create_table(
            "role_resource_quotas",
            sa.Column(
                "role_id",
                sa.Integer(),
                sa.ForeignKey("roles.id", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column("max_backups_per_server", sa.Integer(), nullable=True),
            sa.Column("max_backup_storage_mb", sa.Integer(), nullable=True),
            sa.Column("max_custom_cosmetics", sa.Integer(), nullable=True),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
        )

    if _table_exists(inspector, "pass_plans"):
        with op.batch_alter_table("pass_plans") as batch:
            if "ck_pass_plans_max_custom_cosmetics" in _check_names(
                inspector, "pass_plans"
            ):
                batch.drop_constraint("ck_pass_plans_max_custom_cosmetics", type_="check")
            batch.alter_column(
                "max_custom_cosmetics",
                existing_type=sa.Integer(),
                nullable=True,
            )
            batch.create_check_constraint(
                "ck_pass_plans_max_custom_cosmetics",
                "max_custom_cosmetics IS NULL OR max_custom_cosmetics >= 0",
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if _table_exists(inspector, "pass_plans"):
        op.execute(
            sa.text(
                "UPDATE pass_plans SET max_custom_cosmetics = 0 "
                "WHERE max_custom_cosmetics IS NULL"
            )
        )
        with op.batch_alter_table("pass_plans") as batch:
            if "ck_pass_plans_max_custom_cosmetics" in _check_names(
                inspector, "pass_plans"
            ):
                batch.drop_constraint("ck_pass_plans_max_custom_cosmetics", type_="check")
            batch.alter_column(
                "max_custom_cosmetics",
                existing_type=sa.Integer(),
                nullable=False,
                server_default="0",
            )
            batch.create_check_constraint(
                "ck_pass_plans_max_custom_cosmetics",
                "max_custom_cosmetics >= 0",
            )

    if _table_exists(inspector, "role_resource_quotas"):
        op.drop_table("role_resource_quotas")

"""Mounting Docs: Recht docs.edit, RoleDocsQuota und PassPlan.docs_storage_mb.

Revision ID: 20261219_02
Revises: 20261219_01
Create Date: 2026-12-19
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261219_02"
down_revision: Union[str, None] = "20261219_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return set()
    return {col["name"] for col in inspector.get_columns(table)}


def _checks(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return set()
    return {
        chk["name"]
        for chk in inspector.get_check_constraints(table)
        if chk.get("name")
    }


def upgrade() -> None:
    tables = _tables()

    if "role_docs_quotas" not in tables:
        op.create_table(
            "role_docs_quotas",
            sa.Column("role_id", sa.Integer(), nullable=False),
            sa.Column("docs_storage_mb", sa.Integer(), nullable=True),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("CURRENT_TIMESTAMP"),
                nullable=False,
            ),
            sa.CheckConstraint(
                "docs_storage_mb IS NULL OR docs_storage_mb >= 0",
                name="ck_role_docs_quotas_storage_mb",
            ),
            sa.ForeignKeyConstraint(["role_id"], ["roles.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("role_id"),
        )

    if "pass_plans" in tables:
        cols = _columns("pass_plans")
        if "docs_storage_mb" not in cols:
            op.add_column(
                "pass_plans",
                sa.Column("docs_storage_mb", sa.Integer(), nullable=True),
            )
        checks = _checks("pass_plans")
        if "ck_pass_plans_docs_storage_mb" not in checks:
            op.create_check_constraint(
                "ck_pass_plans_docs_storage_mb",
                "pass_plans",
                "docs_storage_mb IS NULL OR docs_storage_mb >= 0",
            )
        # Bestehende Stufen erhalten die Standardwerte aus
        # `pass_entitlement_service`, sonst waere ihr Docs-Limit still
        # unbegrenzt (NULL wird als unbegrenzt gelesen).
        bind = op.get_bind()
        for slug, wert in (("free", 100), ("plus", 512), ("pro", 2048), ("max", 10_240)):
            bind.execute(
                sa.text(
                    "UPDATE pass_plans SET docs_storage_mb = :wert "
                    "WHERE slug = :slug AND docs_storage_mb IS NULL"
                ),
                {"wert": wert, "slug": slug},
            )

    # Bestehende Rollen mit `docs.use` erhalten `docs.edit`, damit ein Upgrade
    # vorhandene Bearbeitungsrechte nicht stillschweigend entzieht.
    if "role_permissions" in tables:
        bind = op.get_bind()
        role_ids = [
            row[0]
            for row in bind.execute(
                sa.text(
                    "SELECT role_id FROM role_permissions "
                    "WHERE permission_key = 'docs.use'"
                )
            ).fetchall()
        ]
        for role_id in role_ids:
            exists = bind.execute(
                sa.text(
                    "SELECT 1 FROM role_permissions "
                    "WHERE role_id = :role_id AND permission_key = 'docs.edit'"
                ),
                {"role_id": role_id},
            ).first()
            if exists is None:
                bind.execute(
                    sa.text(
                        "INSERT INTO role_permissions (role_id, permission_key) "
                        "VALUES (:role_id, 'docs.edit')"
                    ),
                    {"role_id": role_id},
                )


def downgrade() -> None:
    tables = _tables()

    if "role_permissions" in tables:
        op.get_bind().execute(
            sa.text("DELETE FROM role_permissions WHERE permission_key = 'docs.edit'")
        )

    if "pass_plans" in tables:
        checks = _checks("pass_plans")
        if "ck_pass_plans_docs_storage_mb" in checks:
            op.drop_constraint("ck_pass_plans_docs_storage_mb", "pass_plans", type_="check")
        cols = _columns("pass_plans")
        if "docs_storage_mb" in cols:
            op.drop_column("pass_plans", "docs_storage_mb")

    if "role_docs_quotas" in tables:
        op.drop_table("role_docs_quotas")

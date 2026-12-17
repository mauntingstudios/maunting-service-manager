"""Zentrale Domain-Verwaltung: user_domains, domain_assignments, Rollen-Kontingent.

Legt die beiden zentralen Domain-Tabellen samt Constraints/Indizes an,
ergaenzt ``pass_plans.max_domains`` samt Werks-Presets und fuehrt
``role_domain_quotas`` als Fallback ein (Pass aus).

Revision ID: 20261217_02
Revises: 20261217_01
Create Date: 2026-12-17
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261217_02"
down_revision: Union[str, None] = "20261217_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_PASS_PLAN_PRESETS = (
    ("free", 0),
    ("plus", 1),
    ("pro", 5),
    ("max", None),
)


def _tables(inspector) -> set[str]:
    return set(inspector.get_table_names())


def _columns(inspector, table: str) -> set[str]:
    return {col["name"] for col in inspector.get_columns(table)}


def _check_names(inspector, table: str) -> set[str]:
    return {
        ck["name"]
        for ck in inspector.get_check_constraints(table)
        if ck.get("name")
    }


def _create_index_if_missing(inspector, name: str, table: str, columns: list[str]) -> None:
    if name not in {idx["name"] for idx in inspector.get_indexes(table)}:
        op.create_index(name, table, columns)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = _tables(inspector)

    if "user_domains" not in tables:
        op.create_table(
            "user_domains",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column(
                "owner_user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("domain", sa.String(length=253), nullable=False),
            sa.Column("verify_token", sa.String(length=128), nullable=False),
            sa.Column(
                "verified",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("domain", name="uq_user_domains_domain"),
            sa.CheckConstraint(
                "length(domain) > 0", name="ck_user_domains_domain_nonempty"
            ),
            sa.CheckConstraint(
                "length(verify_token) > 0", name="ck_user_domains_token_nonempty"
            ),
        )
        inspector = sa.inspect(bind)
        _create_index_if_missing(
            inspector, "ix_user_domains_owner", "user_domains", ["owner_user_id"]
        )

    if "domain_assignments" not in tables:
        op.create_table(
            "domain_assignments",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column(
                "domain_id",
                sa.Integer(),
                sa.ForeignKey("user_domains.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("purpose", sa.String(length=32), nullable=False),
            sa.Column("hostname", sa.String(length=253), nullable=False),
            sa.Column("label", sa.String(length=63), nullable=True),
            sa.Column("target_type", sa.String(length=32), nullable=False),
            sa.Column("target_id", sa.String(length=64), nullable=False),
            sa.Column(
                "state",
                sa.String(length=24),
                nullable=False,
                server_default="pending_dns",
            ),
            sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("provider_zone_id", sa.String(length=64), nullable=True),
            sa.Column("provider_record_ids", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("hostname", name="uq_domain_assignments_hostname"),
            sa.UniqueConstraint(
                "target_type",
                "target_id",
                "purpose",
                name="uq_domain_assignments_target_purpose",
            ),
            sa.CheckConstraint(
                "purpose IN ('ai_project_prod', 'server_connect', 'server_web', 'monitoring_status')",
                name="ck_domain_assignments_purpose",
            ),
            sa.CheckConstraint(
                "target_type IN ('server', 'ai_project', 'status_page')",
                name="ck_domain_assignments_target_type",
            ),
            sa.CheckConstraint(
                "state IN ('pending_dns', 'active', 'error', 'disabled')",
                name="ck_domain_assignments_state",
            ),
            sa.CheckConstraint(
                "length(hostname) > 0",
                name="ck_domain_assignments_hostname_nonempty",
            ),
        )
        inspector = sa.inspect(bind)
        _create_index_if_missing(
            inspector, "ix_domain_assignments_domain", "domain_assignments", ["domain_id"]
        )

    if "role_domain_quotas" not in tables:
        op.create_table(
            "role_domain_quotas",
            sa.Column(
                "role_id",
                sa.Integer(),
                sa.ForeignKey("roles.id", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column(
                "domains_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            ),
            sa.Column("max_domains", sa.Integer(), nullable=True),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.CheckConstraint(
                "max_domains IS NULL OR max_domains >= 0",
                name="ck_role_domain_quotas_max_domains",
            ),
        )

    inspector = sa.inspect(bind)
    if "pass_plans" in _tables(inspector):
        added = False
        if "max_domains" not in _columns(inspector, "pass_plans"):
            op.add_column(
                "pass_plans", sa.Column("max_domains", sa.Integer(), nullable=True)
            )
            added = True
        inspector = sa.inspect(bind)
        checks = _check_names(inspector, "pass_plans")
        if "ck_pass_plans_max_domains" not in checks:
            op.create_check_constraint(
                "ck_pass_plans_max_domains",
                "pass_plans",
                "max_domains IS NULL OR max_domains >= 0",
            )
        if added:
            for slug, max_domains in _PASS_PLAN_PRESETS:
                op.execute(
                    sa.text(
                        "UPDATE pass_plans SET max_domains = :value WHERE slug = :slug"
                    ).bindparams(value=max_domains, slug=slug)
                )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = _tables(inspector)

    if "pass_plans" in tables:
        checks = _check_names(inspector, "pass_plans")
        if "ck_pass_plans_max_domains" in checks:
            op.drop_constraint("ck_pass_plans_max_domains", "pass_plans", type_="check")
        if "max_domains" in _columns(sa.inspect(bind), "pass_plans"):
            op.drop_column("pass_plans", "max_domains")

    for table in ("domain_assignments", "user_domains", "role_domain_quotas"):
        if table in _tables(sa.inspect(bind)):
            op.drop_table(table)

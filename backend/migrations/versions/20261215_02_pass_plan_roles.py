"""Rollenbindung an Pass-Stufen.

Eine Stufe kann intern eine oder mehrere Rollen tragen. Die Bindung speichert
ihre Herkunft; die Rechte wirken nur, solange die Stufe aktiv ist. Eigene
Rollen der Nutzer bleiben unberührt.

Revision ID: 20261215_02
Revises: 20261215_01
Create Date: 2026-12-15
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261215_02"
down_revision: Union[str, None] = "20261215_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "pass_plan_roles" not in tables:
        op.create_table(
            "pass_plan_roles",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "plan_id",
                sa.Integer(),
                sa.ForeignKey("pass_plans.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "role_id",
                sa.Integer(),
                sa.ForeignKey("roles.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "origin",
                sa.String(length=24),
                nullable=False,
                server_default="operator",
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.UniqueConstraint(
                "plan_id", "role_id", name="uq_pass_plan_roles_plan_role"
            ),
        )
        op.create_index("ix_pass_plan_roles_plan_id", "pass_plan_roles", ["plan_id"])
        op.create_index("ix_pass_plan_roles_role_id", "pass_plan_roles", ["role_id"])

    # Die bisherige Free-Standardstufe trug zwei eigene Teams. Free ist ab jetzt
    # 0 eigene Teams; nur der alte Standardwert wird angepasst, damit eine
    # bewusst abweichende Betreiber-Konfiguration erhalten bleibt.
    if "pass_plans" in tables:
        op.execute(
            sa.text(
                "UPDATE pass_plans SET max_teams_owned = 0 "
                "WHERE is_default_free IS TRUE AND max_teams_owned = 2"
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "pass_plan_roles" not in set(inspector.get_table_names()):
        return
    op.drop_table("pass_plan_roles")

"""Pass-Aufgabensystem v2: Beschreibung, Ziel-Zaehler, Fortschritt & Betreiber-Aufgaben.

Revision ID: 20261213_03
Revises: 20261213_02
Create Date: 2026-12-13
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261213_03"
down_revision: Union[str, Sequence[str], None] = "20261213_02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_NEW_TYPES_SQL = (
    "quest_type IN ("
    "'daily_checkin', 'profile_update', "
    "'server_start', 'server_command', 'backup_action', 'mod_install', "
    "'ai_chat', 'ai_voice', "
    "'social_message', 'social_story', 'social_friend', "
    "'docs_action', 'notes_action', 'calendar_action', 'team_action', "
    "'vault_check', 'shop_order', "
    "'link_visit', 'secret_code', 'manual'"
    ")"
)

_OLD_TYPES_SQL = (
    "quest_type IN ('daily_checkin', 'backup_action', 'ai_chat', 'docs_action', "
    "'shop_order', 'vault_check', 'manual')"
)

_NEW_MODULES_SQL = (
    "required_module IS NULL OR required_module IN ("
    "'vault', 'docs', 'ai', 'shop', 'social', 'server', 'notes', 'calendar', 'teams'"
    ")"
)

_OLD_MODULES_SQL = (
    "required_module IS NULL OR required_module IN ("
    "'vault', 'docs', 'ai', 'shop', 'social', 'server'"
    ")"
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "pass_quests" in tables:
        quest_cols = {c["name"] for c in inspector.get_columns("pass_quests")}
        quest_checks = {c["name"] for c in inspector.get_check_constraints("pass_quests")}

        if "description" not in quest_cols:
            op.add_column("pass_quests", sa.Column("description", sa.Text(), nullable=True))
        if "target_count" not in quest_cols:
            op.add_column(
                "pass_quests",
                sa.Column("target_count", sa.Integer(), nullable=False, server_default="1"),
            )
        if "config_json" not in quest_cols:
            op.add_column("pass_quests", sa.Column("config_json", sa.Text(), nullable=True))
        if "sort_order" not in quest_cols:
            op.add_column(
                "pass_quests",
                sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            )

        if "ck_pass_quests_target_count" not in quest_checks:
            op.create_check_constraint("ck_pass_quests_target_count", "pass_quests", "target_count >= 1")
        if "ck_pass_quests_type" in quest_checks:
            op.drop_constraint("ck_pass_quests_type", "pass_quests", type_="check")
        op.create_check_constraint("ck_pass_quests_type", "pass_quests", _NEW_TYPES_SQL)
        if "ck_pass_quests_module" in quest_checks:
            op.drop_constraint("ck_pass_quests_module", "pass_quests", type_="check")
        op.create_check_constraint("ck_pass_quests_module", "pass_quests", _NEW_MODULES_SQL)

    if "pass_quest_completions" in tables:
        comp_cols = {c["name"] for c in inspector.get_columns("pass_quest_completions")}
        comp_checks = {c["name"] for c in inspector.get_check_constraints("pass_quest_completions")}
        if "current_progress" not in comp_cols:
            op.add_column(
                "pass_quest_completions",
                sa.Column("current_progress", sa.Integer(), nullable=False, server_default="0"),
            )
        if "ck_pass_quest_completions_progress" not in comp_checks:
            op.create_check_constraint(
                "ck_pass_quest_completions_progress",
                "pass_quest_completions",
                "current_progress >= 0",
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "pass_quest_completions" in tables:
        comp_cols = {c["name"] for c in inspector.get_columns("pass_quest_completions")}
        comp_checks = {c["name"] for c in inspector.get_check_constraints("pass_quest_completions")}
        if "ck_pass_quest_completions_progress" in comp_checks:
            op.drop_constraint(
                "ck_pass_quest_completions_progress",
                "pass_quest_completions",
                type_="check",
            )
        if "current_progress" in comp_cols:
            op.drop_column("pass_quest_completions", "current_progress")

    if "pass_quests" in tables:
        quest_cols = {c["name"] for c in inspector.get_columns("pass_quests")}
        quest_checks = {c["name"] for c in inspector.get_check_constraints("pass_quests")}
        if "ck_pass_quests_module" in quest_checks:
            op.drop_constraint("ck_pass_quests_module", "pass_quests", type_="check")
        op.create_check_constraint("ck_pass_quests_module", "pass_quests", _OLD_MODULES_SQL)
        if "ck_pass_quests_type" in quest_checks:
            op.drop_constraint("ck_pass_quests_type", "pass_quests", type_="check")
        op.create_check_constraint("ck_pass_quests_type", "pass_quests", _OLD_TYPES_SQL)
        if "ck_pass_quests_target_count" in quest_checks:
            op.drop_constraint("ck_pass_quests_target_count", "pass_quests", type_="check")
        for col in ("sort_order", "config_json", "target_count", "description"):
            if col in quest_cols:
                op.drop_column("pass_quests", col)

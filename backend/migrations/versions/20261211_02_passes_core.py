"""Fuehrt das modulare Pass-System (Stufe 3a) sowie social_show_passes ein.

Revision ID: 20261211_02
Revises: 20261211_01
Create Date: 2026-12-11
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261211_02"
down_revision: Union[str, None] = "20261211_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _col_names(inspector: sa.Inspector, table: str) -> set[str]:
    return {c["name"] for c in inspector.get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "users" in tables and "social_show_passes" not in _col_names(inspector, "users"):
        op.add_column(
            "users",
            sa.Column(
                "social_show_passes",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            ),
        )

    if "passes" not in tables:
        op.create_table(
            "passes",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column("slug", sa.String(length=80), nullable=False),
            sa.Column("title", sa.String(length=160), nullable=False),
            sa.Column("season_name", sa.String(length=80), nullable=False),
            sa.Column("chapter_name", sa.String(length=80), nullable=True),
            sa.Column(
                "token_name",
                sa.String(length=64),
                nullable=False,
                server_default="Pass-Token",
            ),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column(
                "status",
                sa.String(length=16),
                nullable=False,
                server_default="draft",
            ),
            sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "paid_price_cents",
                sa.Integer(),
                nullable=False,
                server_default="0",
            ),
            sa.Column(
                "level_price_cents",
                sa.Integer(),
                nullable=False,
                server_default="0",
            ),
            sa.Column(
                "currency",
                sa.String(length=3),
                nullable=False,
                server_default="EUR",
            ),
            sa.Column(
                "max_level",
                sa.Integer(),
                nullable=False,
                server_default="50",
            ),
            sa.Column(
                "xp_per_level",
                sa.Integer(),
                nullable=False,
                server_default="100",
            ),
            sa.Column(
                "daily_checkin_xp",
                sa.Integer(),
                nullable=False,
                server_default="25",
            ),
            sa.Column(
                "streak_bonus_xp",
                sa.Integer(),
                nullable=False,
                server_default="50",
            ),
            sa.Column("instant_perks_json", sa.Text(), nullable=True),
            sa.Column(
                "is_featured",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column(
                "created_by",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.UniqueConstraint("slug", name="uq_passes_slug"),
            sa.CheckConstraint(
                "status IN ('draft', 'active', 'ended', 'archived')",
                name="ck_passes_status",
            ),
            sa.CheckConstraint("paid_price_cents >= 0", name="ck_passes_paid_price"),
            sa.CheckConstraint("level_price_cents >= 0", name="ck_passes_level_price"),
            sa.CheckConstraint("max_level >= 1", name="ck_passes_max_level"),
            sa.CheckConstraint("xp_per_level >= 1", name="ck_passes_xp_per_level"),
            sa.CheckConstraint(
                "daily_checkin_xp >= 0", name="ck_passes_daily_checkin_xp"
            ),
            sa.CheckConstraint(
                "streak_bonus_xp >= 0", name="ck_passes_streak_bonus_xp"
            ),
        )
        op.create_index("ix_passes_slug", "passes", ["slug"])
        op.create_index("ix_passes_status", "passes", ["status"])
        op.create_index(
            "ix_passes_status_featured", "passes", ["status", "is_featured"]
        )

    if "pass_tiers" not in tables:
        op.create_table(
            "pass_tiers",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column(
                "pass_id",
                sa.Integer(),
                sa.ForeignKey("passes.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("level", sa.Integer(), nullable=False),
            sa.Column("track", sa.String(length=16), nullable=False),
            sa.Column("reward_type", sa.String(length=32), nullable=False),
            sa.Column("reward_label", sa.String(length=160), nullable=False),
            sa.Column("reward_value", sa.Text(), nullable=True),
            sa.Column("icon_name", sa.String(length=64), nullable=True),
            sa.UniqueConstraint(
                "pass_id", "level", "track", name="uq_pass_tiers_pass_level_track"
            ),
            sa.CheckConstraint("level >= 1", name="ck_pass_tiers_level"),
            sa.CheckConstraint(
                "track IN ('free', 'paid')", name="ck_pass_tiers_track"
            ),
            sa.CheckConstraint(
                "reward_type IN ('coupon', 'vault_quota_mb', 'ai_quota_mb', 'xp_boost', 'badge', 'title')",
                name="ck_pass_tiers_reward_type",
            ),
        )
        op.create_index("ix_pass_tiers_pass_id", "pass_tiers", ["pass_id"])

    if "pass_quests" not in tables:
        op.create_table(
            "pass_quests",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column(
                "pass_id",
                sa.Integer(),
                sa.ForeignKey("passes.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("title", sa.String(length=160), nullable=False),
            sa.Column("quest_type", sa.String(length=32), nullable=False),
            sa.Column("required_module", sa.String(length=32), nullable=True),
            sa.Column("xp_reward", sa.Integer(), nullable=False),
            sa.Column(
                "max_completions_per_period",
                sa.Integer(),
                nullable=False,
                server_default="1",
            ),
            sa.Column(
                "period",
                sa.String(length=16),
                nullable=False,
                server_default="daily",
            ),
            sa.Column(
                "active",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            ),
            sa.CheckConstraint(
                "quest_type IN ('daily_checkin', 'backup_action', 'ai_chat', 'docs_action', 'shop_order', 'vault_check', 'manual')",
                name="ck_pass_quests_type",
            ),
            sa.CheckConstraint(
                "required_module IS NULL OR required_module IN ('vault', 'docs', 'ai', 'shop', 'social', 'server')",
                name="ck_pass_quests_module",
            ),
            sa.CheckConstraint("xp_reward > 0", name="ck_pass_quests_xp_reward"),
            sa.CheckConstraint(
                "max_completions_per_period >= 1",
                name="ck_pass_quests_max_completions",
            ),
            sa.CheckConstraint(
                "period IN ('daily', 'weekly', 'season')",
                name="ck_pass_quests_period",
            ),
        )
        op.create_index("ix_pass_quests_pass_id", "pass_quests", ["pass_id"])

    if "pass_user_progress" not in tables:
        op.create_table(
            "pass_user_progress",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column(
                "pass_id",
                sa.Integer(),
                sa.ForeignKey("passes.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("xp", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("level", sa.Integer(), nullable=False, server_default="0"),
            sa.Column(
                "has_paid",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column("paid_source", sa.String(length=16), nullable=True),
            sa.Column(
                "gifted_by_user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("last_checkin_date", sa.Date(), nullable=True),
            sa.Column(
                "checkin_streak", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.Column(
                "first_seen_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.UniqueConstraint(
                "pass_id", "user_id", name="uq_pass_user_progress_pass_user"
            ),
            sa.CheckConstraint("xp >= 0", name="ck_pass_user_progress_xp"),
            sa.CheckConstraint("level >= 0", name="ck_pass_user_progress_level"),
            sa.CheckConstraint(
                "checkin_streak >= 0", name="ck_pass_user_progress_streak"
            ),
            sa.CheckConstraint(
                "paid_source IS NULL OR paid_source IN ('purchase', 'gift', 'admin')",
                name="ck_pass_user_progress_paid_source",
            ),
        )
        op.create_index(
            "ix_pass_user_progress_pass_id", "pass_user_progress", ["pass_id"]
        )
        op.create_index(
            "ix_pass_user_progress_user_id", "pass_user_progress", ["user_id"]
        )

    if "pass_quest_completions" not in tables:
        op.create_table(
            "pass_quest_completions",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column(
                "quest_id",
                sa.Integer(),
                sa.ForeignKey("pass_quests.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("period_key", sa.String(length=32), nullable=False),
            sa.Column(
                "completion_count", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.UniqueConstraint(
                "quest_id",
                "user_id",
                "period_key",
                name="uq_pass_quest_completions_key",
            ),
            sa.CheckConstraint(
                "completion_count >= 0", name="ck_pass_quest_completions_count"
            ),
        )
        op.create_index(
            "ix_pass_quest_completions_quest_id",
            "pass_quest_completions",
            ["quest_id"],
        )
        op.create_index(
            "ix_pass_quest_completions_user_id",
            "pass_quest_completions",
            ["user_id"],
        )

    if "user_pass_rewards" not in tables:
        op.create_table(
            "user_pass_rewards",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "pass_id",
                sa.Integer(),
                sa.ForeignKey("passes.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "pass_tier_id",
                sa.Integer(),
                sa.ForeignKey("pass_tiers.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("season_name", sa.String(length=80), nullable=False),
            sa.Column("pass_title", sa.String(length=160), nullable=False),
            sa.Column("reward_type", sa.String(length=32), nullable=False),
            sa.Column("reward_label", sa.String(length=160), nullable=False),
            sa.Column("reward_value", sa.Text(), nullable=True),
            sa.Column(
                "granted_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "revoked_by",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("revoked_reason", sa.Text(), nullable=True),
            sa.Column(
                "coupon_id",
                sa.Integer(),
                sa.ForeignKey("shop_coupons.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.UniqueConstraint(
                "user_id", "pass_tier_id", name="uq_user_pass_rewards_user_tier"
            ),
        )
        op.create_index(
            "ix_user_pass_rewards_user_id", "user_pass_rewards", ["user_id"]
        )
        op.create_index(
            "ix_user_pass_rewards_pass_id", "user_pass_rewards", ["pass_id"]
        )
        op.create_index(
            "ix_user_pass_rewards_pass_tier_id",
            "user_pass_rewards",
            ["pass_tier_id"],
        )
        op.create_index(
            "ix_user_pass_rewards_user_type",
            "user_pass_rewards",
            ["user_id", "reward_type"],
        )

    if "pass_orders" not in tables:
        op.create_table(
            "pass_orders",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column(
                "order_id",
                sa.Integer(),
                sa.ForeignKey("shop_orders.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "target_user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "pass_id",
                sa.Integer(),
                sa.ForeignKey("passes.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("kind", sa.String(length=16), nullable=False),
            sa.Column(
                "levels_count", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.Column(
                "status",
                sa.String(length=16),
                nullable=False,
                server_default="pending",
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.UniqueConstraint("order_id", name="uq_pass_orders_order_id"),
            sa.CheckConstraint(
                "kind IN ('paid_pass', 'levels', 'gift_pass')",
                name="ck_pass_orders_kind",
            ),
            sa.CheckConstraint(
                "levels_count >= 0", name="ck_pass_orders_levels_count"
            ),
            sa.CheckConstraint(
                "status IN ('pending', 'granted', 'refunded')",
                name="ck_pass_orders_status",
            ),
        )
        op.create_index("ix_pass_orders_order_id", "pass_orders", ["order_id"])
        op.create_index("ix_pass_orders_user_id", "pass_orders", ["user_id"])
        op.create_index(
            "ix_pass_orders_target_user_id", "pass_orders", ["target_user_id"]
        )
        op.create_index("ix_pass_orders_pass_id", "pass_orders", ["pass_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    for table_name in (
        "pass_orders",
        "user_pass_rewards",
        "pass_quest_completions",
        "pass_user_progress",
        "pass_quests",
        "pass_tiers",
        "passes",
    ):
        if table_name in tables:
            op.drop_table(table_name)

    if "users" in tables and "social_show_passes" in _col_names(inspector, "users"):
        op.drop_column("users", "social_show_passes")

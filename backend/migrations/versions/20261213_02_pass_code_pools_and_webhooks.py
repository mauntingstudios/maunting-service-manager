"""Pass-Erweiterungen: Code-Pools und signierte Outbound-Webhooks.

Revision ID: 20261213_02
Revises: 20261213_01
Create Date: 2026-12-13
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261213_02"
down_revision: Union[str, Sequence[str], None] = "20261213_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "pass_code_pools" not in tables:
        op.create_table(
            "pass_code_pools",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("code_format_hint", sa.String(length=120), nullable=True),
            sa.Column(
                "created_by_user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("CURRENT_TIMESTAMP"),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("CURRENT_TIMESTAMP"),
                nullable=False,
            ),
        )
        op.create_index("ix_pass_code_pools_id", "pass_code_pools", ["id"])
        op.create_index(
            "ix_pass_code_pools_created_by_user_id",
            "pass_code_pools",
            ["created_by_user_id"],
        )

    if "pass_code_entries" not in tables:
        op.create_table(
            "pass_code_entries",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "pool_id",
                sa.Integer(),
                sa.ForeignKey("pass_code_pools.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("code_encrypted", sa.Text(), nullable=False),
            sa.Column("code_hash", sa.String(length=64), nullable=False),
            sa.Column("code_hint", sa.String(length=16), nullable=False),
            sa.Column(
                "claimed_by_user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "claimed_reward_id",
                sa.Integer(),
                sa.ForeignKey("user_pass_rewards.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("CURRENT_TIMESTAMP"),
                nullable=False,
            ),
            sa.UniqueConstraint("pool_id", "code_hash", name="uq_pass_code_entries_pool_hash"),
            sa.UniqueConstraint(
                "claimed_reward_id", name="uq_pass_code_entries_claimed_reward_id"
            ),
        )
        op.create_index("ix_pass_code_entries_id", "pass_code_entries", ["id"])
        op.create_index("ix_pass_code_entries_pool_id", "pass_code_entries", ["pool_id"])
        op.create_index(
            "ix_pass_code_entries_claimed_by_user_id",
            "pass_code_entries",
            ["claimed_by_user_id"],
        )
        op.create_index(
            "ix_pass_code_entries_pool_available",
            "pass_code_entries",
            ["pool_id", "claimed_by_user_id", "id"],
        )

    if "pass_webhook_endpoints" not in tables:
        op.create_table(
            "pass_webhook_endpoints",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("url", sa.String(length=500), nullable=False),
            sa.Column("secret_encrypted", sa.Text(), nullable=False),
            sa.Column("secret_hint", sa.String(length=16), nullable=False),
            sa.Column("events", sa.JSON(), nullable=False),
            sa.Column(
                "pass_id",
                sa.Integer(),
                sa.ForeignKey("passes.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("CURRENT_TIMESTAMP"),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("CURRENT_TIMESTAMP"),
                nullable=False,
            ),
        )
        op.create_index("ix_pass_webhook_endpoints_id", "pass_webhook_endpoints", ["id"])
        op.create_index(
            "ix_pass_webhook_endpoints_pass_id", "pass_webhook_endpoints", ["pass_id"]
        )

    if "pass_webhook_deliveries" not in tables:
        op.create_table(
            "pass_webhook_deliveries",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "endpoint_id",
                sa.Integer(),
                sa.ForeignKey("pass_webhook_endpoints.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("event_type", sa.String(length=64), nullable=False),
            sa.Column("payload", sa.Text(), nullable=False),
            sa.Column("payload_hash", sa.String(length=64), nullable=False),
            sa.Column(
                "status", sa.String(length=16), nullable=False, server_default="pending"
            ),
            sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_http_status", sa.Integer(), nullable=True),
            sa.Column("last_error", sa.String(length=500), nullable=True),
            sa.Column("correlation_id", sa.String(length=64), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("CURRENT_TIMESTAMP"),
                nullable=False,
            ),
            sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
            sa.CheckConstraint(
                "status IN ('pending', 'delivered', 'failed')",
                name="ck_pass_webhook_deliveries_status",
            ),
        )
        op.create_index("ix_pass_webhook_deliveries_id", "pass_webhook_deliveries", ["id"])
        op.create_index(
            "ix_pass_webhook_deliveries_endpoint_id",
            "pass_webhook_deliveries",
            ["endpoint_id"],
        )
        op.create_index(
            "ix_pass_webhook_deliveries_due",
            "pass_webhook_deliveries",
            ["status", "next_attempt_at"],
        )

    if "pass_tiers" in tables and bind.dialect.name == "postgresql":
        op.execute("ALTER TABLE pass_tiers DROP CONSTRAINT IF EXISTS ck_pass_tiers_reward_type")
        op.create_check_constraint(
            "ck_pass_tiers_reward_type",
            "pass_tiers",
            "reward_type IN ('coupon', 'vault_quota_mb', 'ai_quota_mb', 'xp_boost', 'badge', 'title', 'cosmetic', 'code_pool')",
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "pass_tiers" in tables and bind.dialect.name == "postgresql":
        op.execute("ALTER TABLE pass_tiers DROP CONSTRAINT IF EXISTS ck_pass_tiers_reward_type")
        op.create_check_constraint(
            "ck_pass_tiers_reward_type",
            "pass_tiers",
            "reward_type IN ('coupon', 'vault_quota_mb', 'ai_quota_mb', 'xp_boost', 'badge', 'title', 'cosmetic')",
        )

    for tbl in (
        "pass_webhook_deliveries",
        "pass_webhook_endpoints",
        "pass_code_entries",
        "pass_code_pools",
    ):
        if tbl in tables:
            op.drop_table(tbl)

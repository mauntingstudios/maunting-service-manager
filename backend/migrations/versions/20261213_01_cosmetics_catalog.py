"""Kosmetik-Katalog: CosmeticItem, UserCosmetic sowie Pass-/Shop-/User-Verknüpfungen.

Revision ID: 20261213_01
Revises: 20261212_02
Create Date: 2026-12-13
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261213_01"
down_revision: Union[str, None] = "20261212_02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "cosmetic_items" not in tables:
        op.create_table(
            "cosmetic_items",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("slug", sa.String(length=80), nullable=False),
            sa.Column("title", sa.String(length=160), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("kind", sa.String(length=32), nullable=False),
            sa.Column("file_name", sa.String(length=160), nullable=False),
            sa.Column("static_file_name", sa.String(length=160), nullable=False),
            sa.Column("is_animated", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("width", sa.Integer(), nullable=False),
            sa.Column("height", sa.Integer(), nullable=False),
            sa.Column("shop_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("price_cents", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("currency", sa.String(length=8), nullable=False, server_default="EUR"),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column(
                "created_by",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("slug", name="uq_cosmetic_items_slug"),
            sa.CheckConstraint(
                "kind IN ('avatar_frame', 'profile_banner', 'profile_background')",
                name="ck_cosmetic_items_kind",
            ),
            sa.CheckConstraint("price_cents >= 0", name="ck_cosmetic_items_price_cents"),
        )
        op.create_index("ix_cosmetic_items_kind_active", "cosmetic_items", ["kind", "active"])

    if "user_cosmetics" not in tables:
        op.create_table(
            "user_cosmetics",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "cosmetic_id",
                sa.Integer(),
                sa.ForeignKey("cosmetic_items.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("source", sa.String(length=16), nullable=False),
            sa.Column("source_ref_id", sa.Integer(), nullable=True),
            sa.Column("granted_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "revoked_by",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("revoked_reason", sa.String(length=500), nullable=True),
            sa.PrimaryKeyConstraint("id"),
            sa.CheckConstraint(
                "source IN ('pass', 'shop', 'admin')",
                name="ck_user_cosmetics_source",
            ),
        )
        op.create_index("ix_user_cosmetics_user_id", "user_cosmetics", ["user_id"])
        op.create_index("ix_user_cosmetics_cosmetic_id", "user_cosmetics", ["cosmetic_id"])
        op.create_index(
            "ix_user_cosmetics_user_cosmetic",
            "user_cosmetics",
            ["user_id", "cosmetic_id"],
        )

    if "users" in tables:
        user_cols = {c["name"] for c in inspector.get_columns("users")}
        for col_name, fk_name in (
            ("equipped_frame_id", "fk_users_equipped_frame_id"),
            ("equipped_banner_id", "fk_users_equipped_banner_id"),
            ("equipped_background_id", "fk_users_equipped_background_id"),
        ):
            if col_name not in user_cols:
                op.add_column("users", sa.Column(col_name, sa.Integer(), nullable=True))
                op.create_foreign_key(
                    fk_name,
                    "users",
                    "cosmetic_items",
                    [col_name],
                    ["id"],
                    ondelete="SET NULL",
                )

    if "pass_tiers" in tables and bind.dialect.name == "postgresql":
        op.execute(
            "ALTER TABLE pass_tiers DROP CONSTRAINT IF EXISTS ck_pass_tiers_reward_type"
        )
        op.create_check_constraint(
            "ck_pass_tiers_reward_type",
            "pass_tiers",
            "reward_type IN ('coupon', 'vault_quota_mb', 'ai_quota_mb', 'xp_boost', 'badge', 'title', 'cosmetic')",
        )

    if "shop_order_items" in tables:
        order_item_cols = {c["name"] for c in inspector.get_columns("shop_order_items")}
        if "cosmetic_id" not in order_item_cols:
            op.add_column(
                "shop_order_items",
                sa.Column("cosmetic_id", sa.Integer(), nullable=True),
            )
            op.create_foreign_key(
                "fk_shop_order_items_cosmetic_id",
                "shop_order_items",
                "cosmetic_items",
                ["cosmetic_id"],
                ["id"],
                ondelete="SET NULL",
            )
        if bind.dialect.name == "postgresql":
            op.execute(
                "ALTER TABLE shop_order_items DROP CONSTRAINT IF EXISTS ck_shop_order_items_kind"
            )
            op.create_check_constraint(
                "ck_shop_order_items_kind",
                "shop_order_items",
                "kind IN ('plan', 'addon', 'pass', 'cosmetic')",
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "shop_order_items" in tables:
        if bind.dialect.name == "postgresql":
            op.execute(
                "ALTER TABLE shop_order_items DROP CONSTRAINT IF EXISTS ck_shop_order_items_kind"
            )
            op.create_check_constraint(
                "ck_shop_order_items_kind",
                "shop_order_items",
                "kind IN ('plan', 'addon', 'pass')",
            )
        order_item_cols = {c["name"] for c in inspector.get_columns("shop_order_items")}
        if "cosmetic_id" in order_item_cols:
            for fk in inspector.get_foreign_keys("shop_order_items"):
                if fk.get("name") and (
                    fk.get("referred_table") == "cosmetic_items"
                    or fk.get("constrained_columns") == ["cosmetic_id"]
                ):
                    op.drop_constraint(fk["name"], "shop_order_items", type_="foreignkey")
            op.drop_column("shop_order_items", "cosmetic_id")

    if "pass_tiers" in tables and bind.dialect.name == "postgresql":
        op.execute(
            "ALTER TABLE pass_tiers DROP CONSTRAINT IF EXISTS ck_pass_tiers_reward_type"
        )
        op.create_check_constraint(
            "ck_pass_tiers_reward_type",
            "pass_tiers",
            "reward_type IN ('coupon', 'vault_quota_mb', 'ai_quota_mb', 'xp_boost', 'badge', 'title')",
        )

    if "users" in tables:
        user_cols = {c["name"] for c in inspector.get_columns("users")}
        user_fks = {fk["name"] for fk in inspector.get_foreign_keys("users") if fk.get("name")}
        for col_name, fk_name in (
            ("equipped_background_id", "fk_users_equipped_background_id"),
            ("equipped_banner_id", "fk_users_equipped_banner_id"),
            ("equipped_frame_id", "fk_users_equipped_frame_id"),
        ):
            if fk_name in user_fks:
                op.drop_constraint(fk_name, "users", type_="foreignkey")
            if col_name in user_cols:
                op.drop_column("users", col_name)

    if "user_cosmetics" in tables:
        op.drop_index("ix_user_cosmetics_user_cosmetic", table_name="user_cosmetics")
        op.drop_index("ix_user_cosmetics_cosmetic_id", table_name="user_cosmetics")
        op.drop_index("ix_user_cosmetics_user_id", table_name="user_cosmetics")
        op.drop_table("user_cosmetics")

    if "cosmetic_items" in tables:
        op.drop_index("ix_cosmetic_items_kind_active", table_name="cosmetic_items")
        op.drop_table("cosmetic_items")

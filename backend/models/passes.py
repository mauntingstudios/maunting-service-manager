"""Modulares Pass-System (Stufe 3a): Paesse, Stufen, Quests, Fortschritt, Sammlung & Bestellungen."""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


PASS_STATUSES = ("draft", "active", "ended", "archived")
PASS_TRACKS = ("free", "paid")
PASS_REWARD_TYPES = (
    "coupon",
    "vault_quota_mb",
    "ai_quota_mb",
    "xp_boost",
    "badge",
    "title",
    "cosmetic",
    "code_pool",
)
PASS_QUEST_TYPES = (
    # Allgemein / Pass
    "daily_checkin",
    "profile_update",
    # Server
    "server_start",
    "server_command",
    "backup_action",
    "mod_install",
    # Singra KI
    "ai_chat",
    "ai_voice",
    # Messenger & Social
    "social_message",
    "social_story",
    "social_friend",
    # Docs / Notizen / Kalender / Teams / Tresor / Shop
    "docs_action",
    "notes_action",
    "calendar_action",
    "team_action",
    "vault_check",
    "shop_order",
    # Eigene Betreiber-Aufgaben (auch ausserhalb des Oekosystems)
    "link_visit",
    "secret_code",
    "manual",
)
PASS_QUEST_MODULES = ("vault", "docs", "ai", "shop", "social", "server", "notes", "calendar", "teams")
PASS_QUEST_PERIODS = ("daily", "weekly", "season")
PASS_PAID_SOURCES = ("purchase", "gift", "admin")
PASS_ORDER_KINDS = ("paid_pass", "levels", "gift_pass")
PASS_ORDER_STATUSES = ("pending", "granted", "refunded")


class Pass(Base):
    """Ein modularer Pass mit eigener Season, optionalem Kapitel und Free/Paid-Spur."""

    __tablename__ = "passes"
    __table_args__ = (
        UniqueConstraint("slug", name="uq_passes_slug"),
        CheckConstraint(
            "status IN ('draft', 'active', 'ended', 'archived')",
            name="ck_passes_status",
        ),
        CheckConstraint("paid_price_cents >= 0", name="ck_passes_paid_price"),
        CheckConstraint("level_price_cents >= 0", name="ck_passes_level_price"),
        CheckConstraint("max_level >= 1", name="ck_passes_max_level"),
        CheckConstraint("xp_per_level >= 1", name="ck_passes_xp_per_level"),
        CheckConstraint("daily_checkin_xp >= 0", name="ck_passes_daily_checkin_xp"),
        CheckConstraint("streak_bonus_xp >= 0", name="ck_passes_streak_bonus_xp"),
        Index("ix_passes_status_featured", "status", "is_featured"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    slug: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    season_name: Mapped[str] = mapped_column(String(80), nullable=False)
    chapter_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    token_name: Mapped[str] = mapped_column(
        String(64), nullable=False, default="Pass-Token", server_default="Pass-Token"
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft", index=True
    )
    starts_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    ends_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    paid_price_cents: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    level_price_cents: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, default="EUR", server_default="EUR"
    )
    max_level: Mapped[int] = mapped_column(
        Integer, nullable=False, default=50, server_default="50"
    )
    xp_per_level: Mapped[int] = mapped_column(
        Integer, nullable=False, default=100, server_default="100"
    )
    daily_checkin_xp: Mapped[int] = mapped_column(
        Integer, nullable=False, default=25, server_default="25"
    )
    streak_bonus_xp: Mapped[int] = mapped_column(
        Integer, nullable=False, default=50, server_default="50"
    )
    instant_perks_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_featured: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    created_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now, nullable=False
    )


class PassTier(Base):
    """Einzelne Stufen-Belohnung auf der Free- oder Paid-Spur eines Passes."""

    __tablename__ = "pass_tiers"
    __table_args__ = (
        UniqueConstraint("pass_id", "level", "track", name="uq_pass_tiers_pass_level_track"),
        CheckConstraint("level >= 1", name="ck_pass_tiers_level"),
        CheckConstraint("track IN ('free', 'paid')", name="ck_pass_tiers_track"),
        CheckConstraint(
            "reward_type IN ('coupon', 'vault_quota_mb', 'ai_quota_mb', 'xp_boost', 'badge', 'title', 'cosmetic', 'code_pool')",
            name="ck_pass_tiers_reward_type",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    pass_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("passes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    level: Mapped[int] = mapped_column(Integer, nullable=False)
    track: Mapped[str] = mapped_column(String(16), nullable=False)
    reward_type: Mapped[str] = mapped_column(String(32), nullable=False)
    reward_label: Mapped[str] = mapped_column(String(160), nullable=False)
    reward_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    icon_name: Mapped[str | None] = mapped_column(String(64), nullable=True)


class PassQuest(Base):
    """Gedeckelte Aufgabe fuer XP im Pass-System, optional an ein Modul gekoppelt."""

    __tablename__ = "pass_quests"
    __table_args__ = (
        CheckConstraint(
            "quest_type IN ('daily_checkin', 'profile_update', 'server_start', 'server_command', 'backup_action', 'mod_install', 'ai_chat', 'ai_voice', 'social_message', 'social_story', 'social_friend', 'docs_action', 'notes_action', 'calendar_action', 'team_action', 'vault_check', 'shop_order', 'link_visit', 'secret_code', 'manual')",
            name="ck_pass_quests_type",
        ),
        CheckConstraint(
            "required_module IS NULL OR required_module IN ('vault', 'docs', 'ai', 'shop', 'social', 'server', 'notes', 'calendar', 'teams')",
            name="ck_pass_quests_module",
        ),
        CheckConstraint("xp_reward > 0", name="ck_pass_quests_xp_reward"),
        CheckConstraint("target_count >= 1", name="ck_pass_quests_target_count"),
        CheckConstraint(
            "max_completions_per_period >= 1",
            name="ck_pass_quests_max_completions",
        ),
        CheckConstraint(
            "period IN ('daily', 'weekly', 'season')",
            name="ck_pass_quests_period",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    pass_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("passes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    quest_type: Mapped[str] = mapped_column(String(32), nullable=False)
    required_module: Mapped[str | None] = mapped_column(String(32), nullable=True)
    xp_reward: Mapped[int] = mapped_column(Integer, nullable=False)
    target_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    max_completions_per_period: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    period: Mapped[str] = mapped_column(
        String(16), nullable=False, default="daily", server_default="daily"
    )
    config_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    sort_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )


class PassUserProgress(Base):
    """Fortschritt, Paid-Status und Check-in-Serie eines Kontos in einem Pass."""

    __tablename__ = "pass_user_progress"
    __table_args__ = (
        UniqueConstraint("pass_id", "user_id", name="uq_pass_user_progress_pass_user"),
        CheckConstraint("xp >= 0", name="ck_pass_user_progress_xp"),
        CheckConstraint("level >= 0", name="ck_pass_user_progress_level"),
        CheckConstraint("checkin_streak >= 0", name="ck_pass_user_progress_streak"),
        CheckConstraint(
            "paid_source IS NULL OR paid_source IN ('purchase', 'gift', 'admin')",
            name="ck_pass_user_progress_paid_source",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    pass_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("passes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    xp: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    level: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    has_paid: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    paid_source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    gifted_by_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    last_checkin_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    checkin_streak: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now, nullable=False
    )


class PassQuestCompletion(Base):
    """Zaehlt Quest-Abschluesse je Periode gegen XP-Spamming."""

    __tablename__ = "pass_quest_completions"
    __table_args__ = (
        UniqueConstraint(
            "quest_id", "user_id", "period_key", name="uq_pass_quest_completions_key"
        ),
        CheckConstraint(
            "current_progress >= 0", name="ck_pass_quest_completions_progress"
        ),
        CheckConstraint(
            "completion_count >= 0", name="ck_pass_quest_completions_count"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    quest_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("pass_quests.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    period_key: Mapped[str] = mapped_column(String(32), nullable=False)
    current_progress: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    completion_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )


class UserPassReward(Base):
    """Dauerhafte Konto-Sammlung aller eingeloessten Pass-Belohnungen inkl. Entzug."""

    __tablename__ = "user_pass_rewards"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "pass_tier_id", name="uq_user_pass_rewards_user_tier"
        ),
        Index("ix_user_pass_rewards_user_type", "user_id", "reward_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    pass_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("passes.id", ondelete="SET NULL"), nullable=True, index=True
    )
    pass_tier_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("pass_tiers.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    season_name: Mapped[str] = mapped_column(String(80), nullable=False)
    pass_title: Mapped[str] = mapped_column(String(160), nullable=False)
    reward_type: Mapped[str] = mapped_column(String(32), nullable=False)
    reward_label: Mapped[str] = mapped_column(String(160), nullable=False)
    reward_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    revoked_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    coupon_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("shop_coupons.id", ondelete="SET NULL"), nullable=True
    )


class PassOrder(Base):
    """Verknuepfung einer ShopOrder mit Paid-Pass, Level-Kauf oder Pass-Geschenk."""

    __tablename__ = "pass_orders"
    __table_args__ = (
        UniqueConstraint("order_id", name="uq_pass_orders_order_id"),
        CheckConstraint(
            "kind IN ('paid_pass', 'levels', 'gift_pass')",
            name="ck_pass_orders_kind",
        ),
        CheckConstraint("levels_count >= 0", name="ck_pass_orders_levels_count"),
        CheckConstraint(
            "status IN ('pending', 'granted', 'refunded')",
            name="ck_pass_orders_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    order_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("shop_orders.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    target_user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    pass_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("passes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    levels_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now, nullable=False
    )

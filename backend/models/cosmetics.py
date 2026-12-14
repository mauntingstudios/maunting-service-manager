"""Datenbankmodelle für den Kosmetik-Katalog (Stufe 3b — Teil 1)."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


COSMETIC_KINDS = ("avatar_frame", "profile_banner", "profile_background")
COSMETIC_SOURCES = ("pass", "shop", "admin", "custom")


class CosmeticItem(Base):
    """Zentrale Definition eines freischaltbaren oder käuflichen Kosmetik-Artikels."""

    __tablename__ = "cosmetic_items"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('avatar_frame', 'profile_banner', 'profile_background')",
            name="ck_cosmetic_items_kind",
        ),
        CheckConstraint("price_cents >= 0", name="ck_cosmetic_items_price_cents"),
        Index("ix_cosmetic_items_kind_active", "kind", "active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    file_name: Mapped[str] = mapped_column(String(160), nullable=False)
    static_file_name: Mapped[str] = mapped_column(String(160), nullable=False)
    is_animated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    width: Mapped[int] = mapped_column(Integer, nullable=False)
    height: Mapped[int] = mapped_column(Integer, nullable=False)
    shop_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    price_cents: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="EUR", nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    owner_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class UserCosmetic(Base):
    """Besitz- und Widerrufsprotokoll eines Kosmetik-Artikels je Benutzer."""

    __tablename__ = "user_cosmetics"
    __table_args__ = (
        CheckConstraint(
            "source IN ('pass', 'shop', 'admin', 'custom')",
            name="ck_user_cosmetics_source",
        ),
        Index("ix_user_cosmetics_user_cosmetic", "user_id", "cosmetic_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    cosmetic_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("cosmetic_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    source_ref_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    revoked_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)

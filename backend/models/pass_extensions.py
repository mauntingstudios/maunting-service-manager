"""Erweiterungsmodelle fuer das Pass-System: Code-Pools und Outbound-Webhooks."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base

PASS_WEBHOOK_EVENTS: tuple[str, ...] = (
    "pass.tier_claimed",
    "pass.level_up",
    "pass.completed",
    "pass.paid_unlocked",
)
PASS_WEBHOOK_TEST_EVENT = "pass.test"
PASS_WEBHOOK_DELIVERY_STATUSES: tuple[str, ...] = ("pending", "delivered", "failed")


def _now() -> datetime:
    return datetime.now(timezone.utc)


class PassCodePool(Base):
    """Wiederverwendbarer Gutschein-/Key-Vorrat fuer Pass-Stufen (DIS-verschluesselt)."""

    __tablename__ = "pass_code_pools"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    code_format_hint: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now, nullable=False
    )

    entries: Mapped[list["PassCodeEntry"]] = relationship(
        "PassCodeEntry", back_populates="pool", cascade="all, delete-orphan"
    )


class PassCodeEntry(Base):
    """Einzelner Code innerhalb eines PassCodePool (Klartext niemals im Klartext-DB-Feld)."""

    __tablename__ = "pass_code_entries"
    __table_args__ = (
        UniqueConstraint("pool_id", "code_hash", name="uq_pass_code_entries_pool_hash"),
        Index(
            "ix_pass_code_entries_pool_available",
            "pool_id",
            "claimed_by_user_id",
            "id",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    pool_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("pass_code_pools.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    code_hint: Mapped[str] = mapped_column(String(16), nullable=False)
    claimed_by_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    claimed_reward_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("user_pass_rewards.id", ondelete="SET NULL"), nullable=True, unique=True
    )
    claimed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )

    pool: Mapped["PassCodePool"] = relationship("PassCodePool", back_populates="entries")


class PassWebhookEndpoint(Base):
    """Signierter Outbound-HTTPS-Webhook-Endpunkt fuer Pass-Ereignisse."""

    __tablename__ = "pass_webhook_endpoints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    secret_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    secret_hint: Mapped[str] = mapped_column(String(16), nullable=False)
    events: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    pass_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("passes.id", ondelete="SET NULL"), nullable=True, index=True
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now, nullable=False
    )

    deliveries: Mapped[list["PassWebhookDelivery"]] = relationship(
        "PassWebhookDelivery", back_populates="endpoint", cascade="all, delete-orphan"
    )


class PassWebhookDelivery(Base):
    """Zustellprotokoll und Retry-Warteschlange fuer Pass-Webhooks."""

    __tablename__ = "pass_webhook_deliveries"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'delivered', 'failed')",
            name="ck_pass_webhook_deliveries_status",
        ),
        Index("ix_pass_webhook_deliveries_due", "status", "next_attempt_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    endpoint_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("pass_webhook_endpoints.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    endpoint: Mapped["PassWebhookEndpoint"] = relationship(
        "PassWebhookEndpoint", back_populates="deliveries"
    )

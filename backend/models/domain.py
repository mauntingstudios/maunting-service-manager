"""Zentrale Domain-Verwaltung: Nutzer-Basisdomains und Zuordnungen.

``UserDomain`` ist die von einem Konto hinterlegte, per TXT-Nachweis
verifizierte Basisdomain. ``DomainAssignment`` ordnet einen Hostnamen dieser
Domain einem Zweck und Ziel zu. Betreiber-Domains stehen nicht in diesen
Tabellen; ihre Trennung sichert ``services.domain_service`` symmetrisch ab.
"""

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


DOMAIN_PURPOSES = (
    "ai_project_prod",
    "server_connect",
    "server_web",
    "monitoring_status",
)
DOMAIN_TARGET_TYPES = ("server", "ai_project", "status_page")
DOMAIN_ASSIGNMENT_STATES = ("pending_dns", "active", "error", "disabled")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _sql_in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


class UserDomain(Base):
    """Zentrale, vom Inhaber hinterlegte Basisdomain mit Verifikations-Token."""

    __tablename__ = "user_domains"
    __table_args__ = (
        CheckConstraint("length(domain) > 0", name="ck_user_domains_domain_nonempty"),
        CheckConstraint("length(verify_token) > 0", name="ck_user_domains_token_nonempty"),
        UniqueConstraint("domain", name="uq_user_domains_domain"),
        Index("ix_user_domains_owner", "owner_user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    domain: Mapped[str] = mapped_column(String(253), nullable=False)
    verify_token: Mapped[str] = mapped_column(String(128), nullable=False)
    verified: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now, nullable=False
    )

    assignments: Mapped[list["DomainAssignment"]] = relationship(
        "DomainAssignment",
        back_populates="domain",
        cascade="all, delete-orphan",
        order_by="DomainAssignment.id",
    )


class DomainAssignment(Base):
    """Zuordnung eines Hostnamens zu Zweck und Zielressource."""

    __tablename__ = "domain_assignments"
    __table_args__ = (
        CheckConstraint(
            f"purpose IN ({_sql_in(DOMAIN_PURPOSES)})",
            name="ck_domain_assignments_purpose",
        ),
        CheckConstraint(
            f"target_type IN ({_sql_in(DOMAIN_TARGET_TYPES)})",
            name="ck_domain_assignments_target_type",
        ),
        CheckConstraint(
            f"state IN ({_sql_in(DOMAIN_ASSIGNMENT_STATES)})",
            name="ck_domain_assignments_state",
        ),
        CheckConstraint(
            "length(hostname) > 0", name="ck_domain_assignments_hostname_nonempty"
        ),
        UniqueConstraint("hostname", name="uq_domain_assignments_hostname"),
        UniqueConstraint(
            "target_type",
            "target_id",
            "purpose",
            name="uq_domain_assignments_target_purpose",
        ),
        Index("ix_domain_assignments_domain", "domain_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    domain_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("user_domains.id", ondelete="CASCADE"), nullable=False
    )
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)
    hostname: Mapped[str] = mapped_column(String(253), nullable=False)
    label: Mapped[str | None] = mapped_column(String(63), nullable=True)
    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(
        String(24), default="pending_dns", server_default="pending_dns", nullable=False
    )
    last_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider_zone_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    provider_record_ids: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now, nullable=False
    )

    domain: Mapped[UserDomain] = relationship(
        "UserDomain", back_populates="assignments"
    )

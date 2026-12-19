"""Mounting-Docs-Speicherkontingent je globaler Rolle (Fallback bei Pass = aus).

Spiegelbild der Spalte ``docs_storage_mb`` auf ``PassPlan``. Die Rolle traegt
das Limit nur, solange ``passes_enabled`` aus ist; bei aktivem Pass kommen die
Werte ausschliesslich aus der Pass-Stufe. Die Aufloesung und Durchsetzung steht
einmalig in ``services/docs_quota_service``.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class RoleDocsQuota(Base):
    """Konfigurierbares Docs-Speicherlimit einer Rolle in MiB (``None`` = unbegrenzt)."""

    __tablename__ = "role_docs_quotas"
    __table_args__ = (
        CheckConstraint(
            "docs_storage_mb IS NULL OR docs_storage_mb >= 0",
            name="ck_role_docs_quotas_storage_mb",
        ),
    )

    role_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("roles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    docs_storage_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

"""Domain-Kontingent je globaler Rolle (Fallback bei Pass = aus).

Spiegelbild der Domain-Kontingent-Felder auf ``PassPlan``. Die Rolle traegt
das Kontingent nur, solange ``passes_enabled`` aus ist; bei aktivem Pass kommen
die Werte aus der Pass-Stufe. Die Aufloesung steht einmalig in
``services/domain_quota_service``.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class RoleDomainQuota(Base):
    """Konfigurierbare Domain-Grenzen einer Rolle (``None`` = unbegrenzt)."""

    __tablename__ = "role_domain_quotas"
    __table_args__ = (
        CheckConstraint(
            "max_domains IS NULL OR max_domains >= 0",
            name="ck_role_domain_quotas_max_domains",
        ),
    )

    role_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("roles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    domains_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true", nullable=False
    )
    max_domains: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

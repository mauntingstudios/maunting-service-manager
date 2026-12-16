"""Ressourcen-Kontingente je globaler Rolle fuer Backups und Cosmetics (Pass aus)."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class RoleResourceQuota(Base):
    """Konfigurierbare Backup- und Cosmetic-Mengenlimits je Rolle bei deaktiviertem Pass.

    `None` bedeutet jeweils unbegrenzt; bei `max_custom_cosmetics` bedeutet `0`
    keine eigenen Uploads.
    """

    __tablename__ = "role_resource_quotas"

    role_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("roles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    max_backups_per_server: Mapped[int | None] = mapped_column(
        Integer, nullable=True, default=None
    )
    max_backup_storage_mb: Mapped[int | None] = mapped_column(
        Integer, nullable=True, default=None
    )
    max_custom_cosmetics: Mapped[int | None] = mapped_column(
        Integer, nullable=True, default=None
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

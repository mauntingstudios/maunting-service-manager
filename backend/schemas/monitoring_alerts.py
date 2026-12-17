"""Schemas fuer Monitoring-Alarmkanaele und Zustellprotokoll (Phase 4.4)."""

from __future__ import annotations

from pydantic import BaseModel, Field


class AlertChannelCreate(BaseModel):
    scope: str = "customer"
    channel_type: str
    label: str | None = Field(default=None, max_length=120)
    email_address: str | None = Field(default=None, max_length=254)
    webhook_url: str | None = Field(default=None, max_length=512)
    enabled: bool = True


class AlertChannelUpdate(BaseModel):
    label: str | None = Field(default=None, max_length=120)
    email_address: str | None = Field(default=None, max_length=254)
    webhook_url: str | None = Field(default=None, max_length=512)
    enabled: bool | None = None

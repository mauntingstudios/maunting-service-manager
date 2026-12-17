"""Schemas fuer die Verwaltung oeffentlicher Monitoring-Statusseiten."""

from __future__ import annotations

from pydantic import BaseModel, Field


class MonitoringStatusPageUpdate(BaseModel):
    published: bool | None = None
    title: str | None = Field(default=None, max_length=160)
    description: str | None = Field(default=None, max_length=500)


class MonitoringStatusDomainUpdate(BaseModel):
    domain: str | None = None

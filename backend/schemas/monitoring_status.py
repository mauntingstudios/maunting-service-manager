"""Schemas fuer die Verwaltung oeffentlicher Monitoring-Statusseiten."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

MonitoringIncidentImpact = Literal["none", "minor", "major", "critical"]
MonitoringIncidentStatus = Literal["investigating", "identified", "monitoring", "resolved"]


class MonitoringStatusPageUpdate(BaseModel):
    published: bool | None = None
    title: str | None = Field(default=None, max_length=160)
    description: str | None = Field(default=None, max_length=500)
    alert_failure_threshold: int | None = Field(default=None, ge=1, le=100)
    alert_recovery_threshold: int | None = Field(default=None, ge=1, le=100)
    alert_cooldown_seconds: int | None = Field(default=None, ge=0, le=86_400)


class MonitoringStatusDomainUpdate(BaseModel):
    domain: str | None = None


class MonitoringIncidentCreate(BaseModel):
    scope: Literal["customer", "operator"] = "customer"
    title: str = Field(min_length=1, max_length=160)
    summary: str | None = Field(default=None, max_length=1000)
    impact: MonitoringIncidentImpact = "minor"
    status: MonitoringIncidentStatus = "investigating"
    started_at: datetime | None = None


class MonitoringIncidentUpdateRequest(BaseModel):
    status: MonitoringIncidentStatus
    message: str | None = Field(default=None, max_length=1000)

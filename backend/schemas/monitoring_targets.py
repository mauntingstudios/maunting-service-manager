"""Schemas fuer Kunden- und freie Betreiber-Monitoring-Ziele."""

from __future__ import annotations

from pydantic import BaseModel, Field


class MonitoringTargetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    probe_type: str = Field(max_length=32)
    target_url: str | None = Field(default=None, max_length=1024)
    target_host: str | None = Field(default=None, max_length=255)
    target_port: int | None = Field(default=None, ge=1, le=65535)
    check_interval_seconds: int | None = Field(default=None, ge=1, le=86_400)
    timeout_seconds: int = Field(default=10, ge=1, le=300)
    enabled: bool = True
    public_visible: bool = False
    alert_failure_threshold: int | None = Field(default=None, ge=1, le=100)
    alert_recovery_threshold: int | None = Field(default=None, ge=1, le=100)
    alert_cooldown_seconds: int | None = Field(default=None, ge=0, le=86_400)


class MonitoringTargetUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    probe_type: str | None = Field(default=None, max_length=32)
    target_url: str | None = Field(default=None, max_length=1024)
    target_host: str | None = Field(default=None, max_length=255)
    target_port: int | None = Field(default=None, ge=1, le=65535)
    check_interval_seconds: int | None = Field(default=None, ge=1, le=86_400)
    timeout_seconds: int | None = Field(default=None, ge=1, le=300)
    enabled: bool | None = None
    public_visible: bool | None = None
    alert_failure_threshold: int | None = Field(default=None, ge=1, le=100)
    alert_recovery_threshold: int | None = Field(default=None, ge=1, le=100)
    alert_cooldown_seconds: int | None = Field(default=None, ge=0, le=86_400)

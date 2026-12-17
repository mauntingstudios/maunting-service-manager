"""Schemas fuer die zentrale Domain-Verwaltung."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

DomainPurpose = Literal[
    "ai_project_prod", "server_connect", "server_web", "monitoring_status"
]
DomainTargetType = Literal["server", "ai_project", "status_page"]


class DomainCreateRequest(BaseModel):
    domain: str = Field(min_length=1, max_length=253)


class DomainAssignmentCreateRequest(BaseModel):
    purpose: DomainPurpose
    target_type: DomainTargetType
    target_id: str = Field(min_length=1, max_length=64)
    hostname: str | None = Field(default=None, max_length=253)
    label: str | None = Field(default=None, max_length=63)
    provider_zone_id: str | None = Field(default=None, max_length=64)

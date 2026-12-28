"""Pydantic-Schemas für das Konto-Abo-Pass-System (`Maunting Pass` / `<Marke> Pass`)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, StrictBool, StrictInt

from schemas._billing import BuyerBillingCheckoutBase, BuyerBillingDefaults
from schemas.ai_settings import RoleAiModelAccessItem, RoleAiModelAccessResponse
from services.ai_limit_service import MAX_MEMORY_ENTRIES_MAX


PassBillingInterval = Literal["month", "year"]
PassSubBillingInterval = Literal["month", "year", "unlimited"]
PassSubStatus = Literal["active", "past_due", "cancelled", "expired"]
PassSubSource = Literal["stripe", "prepaid", "admin", "gift"]
PassPaymentMode = Literal["stripe", "demo", "unconfigured"]


class PassPlanCosmeticAssignment(BaseModel):
    cosmetic_id: StrictInt = Field(..., ge=1)
    keep_on_end: StrictBool = False


class PassPlanCosmeticAssignmentResponse(PassPlanCosmeticAssignment):
    title: str | None = None
    kind: str | None = None
    is_animated: bool = False
    active: bool = True


class PassAiProviderOption(BaseModel):
    id: int
    name: str
    provider_kind: str
    default_model: str | None = None
    enabled_models: list[str] = Field(default_factory=list)
    allow_all_models: bool = False


class PassPlanRoleInfo(BaseModel):
    id: int
    name: str
    description: str | None = None
    color: str | None = None
    icon: str | None = None
    is_system: bool = False
    has_ai_permission: bool = False


class PassPlanCapabilityItem(BaseModel):
    key: str
    label: str
    group: str = ""


class PassPlanCapabilitiesResponse(BaseModel):
    plan_id: int
    permissions: list[PassPlanCapabilityItem] = Field(default_factory=list)


class PassPlanBase(BaseModel):
    slug: str | None = Field(default=None, max_length=64)
    name: str = Field(..., min_length=1, max_length=120)
    tagline: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    accent_color: str = Field(default="#10b981", min_length=4, max_length=24)
    badge_label: str | None = Field(default=None, max_length=64)
    sort_order: StrictInt = Field(default=0, ge=0, le=1000)
    is_default_free: StrictBool = False
    is_featured: StrictBool = False
    active: StrictBool = True

    monthly_price_cents: StrictInt = Field(default=0, ge=0, le=10_000_000)
    yearly_price_cents: StrictInt | None = Field(default=None, ge=0, le=50_000_000)
    currency: str = Field(default="EUR", min_length=3, max_length=8)
    tax_rate_percent: StrictInt = Field(default=19, ge=0, le=100)

    # KI-Kontingent (None = unbegrenzt)
    ai_five_hour_token_limit: StrictInt | None = Field(default=None, ge=0, le=100_000_000)
    ai_daily_token_limit: StrictInt | None = Field(default=None, ge=0, le=100_000_000)
    ai_weekly_token_limit: StrictInt | None = Field(default=None, ge=0, le=500_000_000)
    ai_monthly_token_limit: StrictInt | None = Field(default=None, ge=0, le=2_000_000_000)
    ai_monthly_realtime_minutes_limit: StrictInt | None = Field(default=None, ge=0, le=100_000)
    ai_monthly_dictation_minutes_limit: StrictInt | None = Field(default=None, ge=0, le=100_000)
    ai_max_reasoning_effort: StrictInt | None = Field(default=None, ge=0, le=5)
    ai_max_context_tokens: StrictInt | None = Field(default=None, ge=1024, le=2_000_000)
    ai_max_memory_entries: StrictInt | None = Field(default=None, ge=0, le=MAX_MEMORY_ENTRIES_MAX)
    ai_max_attachment_storage_mb: StrictInt | None = Field(default=None, ge=0, le=102_400)
    ai_router_only: StrictBool = False
    ai_soft_cap_downgrade: StrictBool = False
    ai_allow_all_models: StrictBool = True
    ai_model_access: list[RoleAiModelAccessItem] = Field(default_factory=list)
    # Altformat; wird beim Lesen in `ai_model_access` umgesetzt.
    ai_allowed_models: dict[str, list[str] | str] | None = None

    # Speicher & Builds
    vault_quota_mb: StrictInt | None = Field(default=None, ge=0, le=10_485_760)
    ai_max_projects: StrictInt | None = Field(default=None, ge=0, le=1000)
    ai_project_storage_mb: StrictInt | None = Field(default=None, ge=0, le=102_400)
    frontend_max_cpu_cores: StrictInt = Field(default=2, ge=1, le=32)
    frontend_max_memory_mb: StrictInt = Field(default=2048, ge=512, le=65_536)
    frontend_build_timeout_seconds: StrictInt = Field(default=900, ge=60, le=7200)
    frontend_max_concurrent_builds: StrictInt = Field(default=1, ge=1, le=20)
    frontend_max_previews_per_server: StrictInt = Field(default=5, ge=1, le=100)

    # Backups & Lifetime
    max_backups_per_server: StrictInt | None = Field(default=None, ge=1, le=500)
    max_backup_storage_mb: StrictInt | None = Field(default=None, ge=0, le=100_000_000)
    auto_backups_enabled: StrictBool = False
    max_active_lifetime_servers: StrictInt | None = Field(default=None, ge=0, le=1000)

    # Teams
    max_teams_owned: StrictInt | None = Field(default=None, ge=0, le=500)
    max_team_members: StrictInt | None = Field(default=None, ge=1, le=1000)

    # Profil & Kosmetik
    can_use_animated_cosmetics: StrictBool = False
    can_upload_custom_cosmetics: StrictBool = False
    max_custom_cosmetics: StrictInt | None = Field(default=0, ge=0, le=500)
    includes_catalog_cosmetics: StrictBool = False
    profile_badge_text: str | None = Field(default=None, max_length=40)
    # Monitoring & Statusseiten (Phase 4): None bei Servern/Endpunkten = unbegrenzt.
    monitoring_min_interval_seconds: StrictInt = Field(default=300, ge=1, le=86_400)
    monitoring_max_servers: StrictInt | None = Field(default=None, ge=0, le=10_000)
    monitoring_max_endpoints: StrictInt | None = Field(default=None, ge=0, le=10_000)
    monitoring_custom_domain_enabled: StrictBool = False
    monitoring_uptime_history_days: StrictInt = Field(default=7, ge=1, le=3650)
    monitoring_discord_alerts_enabled: StrictBool = False
    max_domains: StrictInt | None = Field(default=None, ge=0, le=10_000)
    docs_storage_mb: StrictInt | None = Field(default=None, ge=0, le=1_048_576)
    assigned_cosmetics: list[PassPlanCosmeticAssignment] | None = None
    role_ids: list[StrictInt] = Field(default_factory=list, max_length=32)


class PassPlanCreateRequest(PassPlanBase):
    pass


class PassPlanUpdateRequest(BaseModel):
    slug: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    tagline: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    accent_color: str | None = Field(default=None, min_length=4, max_length=24)
    badge_label: str | None = Field(default=None, max_length=64)
    sort_order: StrictInt | None = Field(default=None, ge=0, le=1000)
    is_default_free: StrictBool | None = None
    is_featured: StrictBool | None = None
    active: StrictBool | None = None

    monthly_price_cents: StrictInt | None = Field(default=None, ge=0, le=10_000_000)
    yearly_price_cents: StrictInt | None = Field(default=None, ge=0, le=50_000_000)
    currency: str | None = Field(default=None, min_length=3, max_length=8)
    tax_rate_percent: StrictInt | None = Field(default=None, ge=0, le=100)

    ai_five_hour_token_limit: StrictInt | None = Field(default=None, ge=0, le=100_000_000)
    ai_daily_token_limit: StrictInt | None = Field(default=None, ge=0, le=100_000_000)
    ai_weekly_token_limit: StrictInt | None = Field(default=None, ge=0, le=500_000_000)
    ai_monthly_token_limit: StrictInt | None = Field(default=None, ge=0, le=2_000_000_000)
    ai_monthly_realtime_minutes_limit: StrictInt | None = Field(default=None, ge=0, le=100_000)
    ai_monthly_dictation_minutes_limit: StrictInt | None = Field(default=None, ge=0, le=100_000)
    ai_max_reasoning_effort: StrictInt | None = Field(default=None, ge=0, le=5)
    ai_max_context_tokens: StrictInt | None = Field(default=None, ge=1024, le=2_000_000)
    ai_max_memory_entries: StrictInt | None = Field(default=None, ge=0, le=MAX_MEMORY_ENTRIES_MAX)
    ai_max_attachment_storage_mb: StrictInt | None = Field(default=None, ge=0, le=102_400)
    ai_router_only: StrictBool | None = None
    ai_soft_cap_downgrade: StrictBool | None = None
    ai_allow_all_models: StrictBool | None = None
    ai_model_access: list[RoleAiModelAccessItem] | None = None
    ai_allowed_models: dict[str, list[str] | str] | None = None

    vault_quota_mb: StrictInt | None = Field(default=None, ge=0, le=10_485_760)
    ai_max_projects: StrictInt | None = Field(default=None, ge=0, le=1000)
    ai_project_storage_mb: StrictInt | None = Field(default=None, ge=0, le=102_400)
    frontend_max_cpu_cores: StrictInt | None = Field(default=None, ge=1, le=32)
    frontend_max_memory_mb: StrictInt | None = Field(default=None, ge=512, le=65_536)
    frontend_build_timeout_seconds: StrictInt | None = Field(default=None, ge=60, le=7200)
    frontend_max_concurrent_builds: StrictInt | None = Field(default=None, ge=1, le=20)
    frontend_max_previews_per_server: StrictInt | None = Field(default=None, ge=1, le=100)

    max_backups_per_server: StrictInt | None = Field(default=None, ge=1, le=500)
    max_backup_storage_mb: StrictInt | None = Field(default=None, ge=0, le=100_000_000)
    auto_backups_enabled: StrictBool | None = None
    max_active_lifetime_servers: StrictInt | None = Field(default=None, ge=0, le=1000)

    max_teams_owned: StrictInt | None = Field(default=None, ge=0, le=500)
    max_team_members: StrictInt | None = Field(default=None, ge=1, le=1000)

    can_use_animated_cosmetics: StrictBool | None = None
    can_upload_custom_cosmetics: StrictBool | None = None
    max_custom_cosmetics: StrictInt | None = Field(default=None, ge=0, le=500)
    includes_catalog_cosmetics: StrictBool | None = None
    profile_badge_text: str | None = Field(default=None, max_length=40)
    monitoring_min_interval_seconds: StrictInt | None = Field(default=None, ge=1, le=86_400)
    monitoring_max_servers: StrictInt | None = Field(default=None, ge=0, le=10_000)
    monitoring_max_endpoints: StrictInt | None = Field(default=None, ge=0, le=10_000)
    monitoring_custom_domain_enabled: StrictBool | None = None
    monitoring_uptime_history_days: StrictInt | None = Field(default=None, ge=1, le=3650)
    monitoring_discord_alerts_enabled: StrictBool | None = None
    max_domains: StrictInt | None = Field(default=None, ge=0, le=10_000)
    docs_storage_mb: StrictInt | None = Field(default=None, ge=0, le=1_048_576)
    assigned_cosmetics: list[PassPlanCosmeticAssignment] | None = None
    role_ids: list[StrictInt] | None = Field(default=None, max_length=32)


class PassPlanResponse(BaseModel):
    id: int
    slug: str
    name: str
    tagline: str | None = None
    description: str | None = None
    accent_color: str
    badge_label: str | None = None
    icon_url: str | None = None
    icon_static_url: str | None = None
    icon_is_animated: bool = False
    icon_version: str | None = None
    sort_order: int
    is_default_free: bool
    is_featured: bool
    active: bool

    monthly_price_cents: int
    yearly_price_cents: int | None = None
    currency: str
    tax_rate_percent: int

    ai_five_hour_token_limit: int | None = None
    ai_daily_token_limit: int | None = None
    ai_weekly_token_limit: int | None = None
    ai_monthly_token_limit: int | None = None
    ai_monthly_realtime_minutes_limit: int | None = None
    ai_monthly_dictation_minutes_limit: int | None = None
    ai_max_reasoning_effort: int | None = None
    ai_max_context_tokens: int | None = None
    ai_max_memory_entries: int | None = None
    ai_max_attachment_storage_mb: int | None = None
    ai_router_only: bool
    ai_soft_cap_downgrade: bool
    ai_allow_all_models: bool
    ai_model_access: list[RoleAiModelAccessResponse] = Field(default_factory=list)

    vault_quota_mb: int | None = None
    ai_max_projects: int | None = None
    ai_project_storage_mb: int | None = None
    frontend_max_cpu_cores: int
    frontend_max_memory_mb: int
    frontend_build_timeout_seconds: int
    frontend_max_concurrent_builds: int
    frontend_max_previews_per_server: int

    max_backups_per_server: int | None = None
    max_backup_storage_mb: int | None = None
    auto_backups_enabled: bool
    max_active_lifetime_servers: int | None = None

    max_teams_owned: int | None = None
    max_team_members: int | None = None

    can_use_animated_cosmetics: bool
    can_upload_custom_cosmetics: bool
    max_custom_cosmetics: int | None = None
    includes_catalog_cosmetics: bool
    profile_badge_text: str | None = None
    monitoring_min_interval_seconds: int = 300
    monitoring_max_servers: int | None = None
    monitoring_max_endpoints: int | None = None
    monitoring_custom_domain_enabled: bool = False
    monitoring_uptime_history_days: int = 7
    monitoring_discord_alerts_enabled: bool = False
    max_domains: int | None = None
    docs_storage_mb: int | None = None
    assigned_cosmetics: list[PassPlanCosmeticAssignmentResponse] = Field(default_factory=list)
    role_ids: list[int] = Field(default_factory=list)
    roles: list[PassPlanRoleInfo] = Field(default_factory=list)
    has_ai_role: bool = False
    has_linked_roles: bool = False

    subscriber_count: int = 0
    created_at: datetime
    updated_at: datetime


class PassSubscriptionSummary(BaseModel):
    id: int
    plan_id: int
    plan_slug: str
    plan_name: str
    status: PassSubStatus
    source: PassSubSource
    billing_interval: PassSubBillingInterval
    started_at: datetime
    current_period_end: datetime | None = None
    cancel_at_period_end: bool = False
    can_cancel: bool = False
    can_reactivate: bool = False
    admin_note: str | None = None


class PassUsageSummary(BaseModel):
    ai_monthly_tokens_used: int = 0
    ai_monthly_tokens_limit: int | None = None
    vault_used_bytes: int = 0
    vault_quota_bytes: int | None = None
    docs_used_bytes: int = 0
    docs_quota_bytes: int | None = None
    ai_projects_count: int = 0
    ai_projects_limit: int | None = None
    ai_project_used_bytes: int = 0
    ai_project_quota_bytes: int | None = None
    lifetime_servers_active: int = 0
    lifetime_servers_limit: int | None = None
    custom_cosmetics_count: int = 0
    custom_cosmetics_limit: int | None = 0


class PassesOverviewResponse(BaseModel):
    enabled: bool
    brand_name: str
    is_owner: bool = False
    active_modules: dict[str, bool] = Field(default_factory=dict)
    current_plan: PassPlanResponse | None = None
    subscription: PassSubscriptionSummary | None = None
    usage: PassUsageSummary
    plans: list[PassPlanResponse] = Field(default_factory=list)
    payment_mode: PassPaymentMode = "unconfigured"
    billing_defaults: BuyerBillingDefaults | None = None


class PublicPassesCatalogResponse(BaseModel):
    enabled: bool
    brand_name: str
    active_modules: dict[str, bool] = Field(default_factory=dict)
    plans: list[PassPlanResponse] = Field(default_factory=list)


class PassCheckoutRequest(BuyerBillingCheckoutBase):
    plan_id: StrictInt = Field(..., ge=1)
    billing_interval: PassBillingInterval = "month"
    target_username: str | None = Field(default=None, max_length=64)


class PassCheckoutResponse(BaseModel):
    order_id: int
    order_number: str
    status: str
    gross_cents: int
    currency: str
    checkout_url: str | None = None


class PassAdminSubscriberEntry(BaseModel):
    subscription_id: int
    user_id: int
    username: str
    avatar_url: str | None = None
    plan_id: int
    plan_name: str
    plan_slug: str
    status: PassSubStatus
    source: PassSubSource
    billing_interval: PassSubBillingInterval
    started_at: datetime
    current_period_end: datetime | None = None
    cancel_at_period_end: bool = False
    admin_note: str | None = None


class PassUserLookupEntry(BaseModel):
    username: str
    is_active: bool
    current_plan_name: str | None = None


class PassAdminAssignRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    plan_id: StrictInt = Field(..., ge=1)
    duration_days: StrictInt | None = Field(default=None, ge=1, le=3650)
    note: str | None = Field(default=None, max_length=500)


class PassAdminRevokeRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    reason: str = Field(..., min_length=3, max_length=500)


class AccountLevelResponse(BaseModel):
    account_level: int = 1
    earned_points: int = 0
    current_level_points: int = 0
    next_level_points: int = 200


class PassProfileSummaryResponse(BaseModel):
    brand_name: str
    plan_name: str
    plan_slug: str
    badge_text: str | None = None
    accent_color: str = "#10b981"
    is_paid: bool = False
    icon_url: str | None = None
    icon_static_url: str | None = None
    icon_is_animated: bool = False
    icon_version: str | None = None

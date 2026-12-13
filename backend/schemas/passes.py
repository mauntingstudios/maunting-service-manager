"""Pydantic-Schemas fuer das modulare Pass-System (Stufe 3a)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, StrictBool, StrictInt, model_validator

from schemas._billing import BuyerBillingCheckoutBase, BuyerBillingDefaults


PassStatus = Literal["draft", "active", "ended", "archived"]
PassTrack = Literal["free", "paid"]
PassRewardType = Literal[
    "coupon",
    "vault_quota_mb",
    "ai_quota_mb",
    "xp_boost",
    "badge",
    "title",
    "cosmetic",
    "code_pool",
]
PassQuestType = Literal[
    "daily_checkin",
    "profile_update",
    "server_start",
    "server_command",
    "backup_action",
    "mod_install",
    "ai_chat",
    "ai_voice",
    "social_message",
    "social_story",
    "social_friend",
    "docs_action",
    "notes_action",
    "calendar_action",
    "team_action",
    "vault_check",
    "shop_order",
    "link_visit",
    "secret_code",
    "manual",
]
PassQuestModule = Literal[
    "vault",
    "docs",
    "ai",
    "shop",
    "social",
    "server",
    "notes",
    "calendar",
    "teams",
]
PassQuestPeriod = Literal["daily", "weekly", "season"]
PassOrderKind = Literal["paid_pass", "levels", "gift_pass"]
PassPaymentMode = Literal["stripe", "demo", "unconfigured"]


class AccountLevelResponse(BaseModel):
    account_level: int = 1
    earned_points: int = 0
    current_level_points: int = 0
    next_level_points: int = 200


class PassBadgeItem(BaseModel):
    reward_id: int
    reward_label: str
    season_name: str
    pass_title: str
    badge_key: str | None = None
    granted_at: datetime


class PassProfileSummaryResponse(BaseModel):
    member_since_season: str | None = None
    completed_passes_count: int = 0
    active_passes_count: int = 0
    badges: list[PassBadgeItem] = Field(default_factory=list)
    earned_rewards_count: int = 0


class PassTierWrite(BaseModel):
    level: StrictInt = Field(..., ge=1, le=500)
    track: PassTrack
    reward_type: PassRewardType
    reward_label: str = Field(..., min_length=1, max_length=160)
    reward_value: str | dict[str, Any] | None = None
    icon_name: str | None = Field(default=None, max_length=64)


class PassTierUpdate(BaseModel):
    level: StrictInt | None = Field(default=None, ge=1, le=500)
    track: PassTrack | None = None
    reward_type: PassRewardType | None = None
    reward_label: str | None = Field(default=None, min_length=1, max_length=160)
    reward_value: str | dict[str, Any] | None = None
    icon_name: str | None = Field(default=None, max_length=64)


class PassTierResponse(BaseModel):
    id: int
    pass_id: int
    level: int
    track: PassTrack
    reward_type: PassRewardType
    reward_label: str
    reward_value: str | None = None
    icon_name: str | None = None
    cosmetic_id: int | None = None
    cosmetic_kind: str | None = None
    cosmetic_asset_url: str | None = None
    code_pool_id: int | None = None
    code_pool_name: str | None = None
    claimed: bool = False
    revoked: bool = False
    claimable: bool = False


class PassQuestWrite(BaseModel):
    title: str = Field(..., min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=500)
    quest_type: PassQuestType
    required_module: PassQuestModule | None = None
    xp_reward: StrictInt = Field(..., ge=1, le=100_000)
    target_count: StrictInt = Field(default=1, ge=1, le=1000)
    max_completions_per_period: StrictInt = Field(default=1, ge=1, le=100)
    period: PassQuestPeriod = "daily"
    sort_order: StrictInt = Field(default=0, ge=0, le=10_000)
    active: StrictBool = True
    action_url: str | None = Field(default=None, max_length=500)
    action_label: str | None = Field(default=None, max_length=64)
    secret_code: str | None = Field(default=None, max_length=64)


class PassQuestUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=500)
    quest_type: PassQuestType | None = None
    required_module: PassQuestModule | None = None
    xp_reward: StrictInt | None = Field(default=None, ge=1, le=100_000)
    target_count: StrictInt | None = Field(default=None, ge=1, le=1000)
    max_completions_per_period: StrictInt | None = Field(default=None, ge=1, le=100)
    period: PassQuestPeriod | None = None
    sort_order: StrictInt | None = Field(default=None, ge=0, le=10_000)
    active: StrictBool | None = None
    action_url: str | None = Field(default=None, max_length=500)
    action_label: str | None = Field(default=None, max_length=64)
    secret_code: str | None = Field(default=None, max_length=64)


class PassQuestResponse(BaseModel):
    id: int
    pass_id: int
    title: str
    description: str | None = None
    quest_type: PassQuestType
    required_module: PassQuestModule | None = None
    xp_reward: int
    target_count: int = 1
    max_completions_per_period: int
    period: PassQuestPeriod
    sort_order: int = 0
    active: bool
    current_progress: int = 0
    completion_count: int = 0
    completed: bool = False
    period_key: str | None = None
    action_url: str | None = None
    action_label: str | None = None
    has_secret_code: bool = False
    route_hint: str | None = None


class PassQuestCompleteRequest(BaseModel):
    code: str | None = Field(default=None, max_length=64)


class PassQuestCompleteResponse(BaseModel):
    quest: PassQuestResponse
    xp_gained: int = 0
    leveled_up: bool = False
    progress: PassProgressResponse


class PassCreateRequest(BaseModel):
    slug: str = Field(..., min_length=2, max_length=80, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    title: str = Field(..., min_length=1, max_length=160)
    season_name: str = Field(..., min_length=1, max_length=80)
    chapter_name: str | None = Field(default=None, max_length=80)
    token_name: str = Field(default="Pass-Token", min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=4000)
    status: PassStatus = "draft"
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    paid_price_cents: StrictInt = Field(default=0, ge=0)
    level_price_cents: StrictInt = Field(default=0, ge=0)
    currency: str = Field(default="EUR", min_length=3, max_length=3)
    max_level: StrictInt = Field(default=50, ge=1, le=500)
    xp_per_level: StrictInt = Field(default=100, ge=1, le=100_000)
    daily_checkin_xp: StrictInt = Field(default=25, ge=0, le=100_000)
    streak_bonus_xp: StrictInt = Field(default=50, ge=0, le=100_000)
    instant_perks: dict[str, Any] | None = None
    is_featured: StrictBool = False


class PassUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    season_name: str | None = Field(default=None, min_length=1, max_length=80)
    chapter_name: str | None = Field(default=None, max_length=80)
    token_name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=4000)
    status: PassStatus | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    paid_price_cents: StrictInt | None = Field(default=None, ge=0)
    level_price_cents: StrictInt | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    max_level: StrictInt | None = Field(default=None, ge=1, le=500)
    xp_per_level: StrictInt | None = Field(default=None, ge=1, le=100_000)
    daily_checkin_xp: StrictInt | None = Field(default=None, ge=0, le=100_000)
    streak_bonus_xp: StrictInt | None = Field(default=None, ge=0, le=100_000)
    instant_perks: dict[str, Any] | None = None
    is_featured: StrictBool | None = None
    notify_users: StrictBool = True


class PassProgressResponse(BaseModel):
    xp: int = 0
    level: int = 0
    has_paid: bool = False
    paid_source: str | None = None
    gifted_by_user_id: int | None = None
    last_checkin_date: date | None = None
    checkin_streak: int = 0
    checked_in_today: bool = False


class PassDetailResponse(BaseModel):
    id: int
    slug: str
    title: str
    season_name: str
    chapter_name: str | None = None
    token_name: str
    description: str | None = None
    status: PassStatus
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    paid_price_cents: int
    level_price_cents: int
    currency: str
    max_level: int
    xp_per_level: int
    daily_checkin_xp: int
    streak_bonus_xp: int
    instant_perks: dict[str, Any] | None = None
    is_featured: bool
    is_currently_open: bool = False
    created_at: datetime
    updated_at: datetime
    progress: PassProgressResponse = Field(default_factory=PassProgressResponse)
    tiers: list[PassTierResponse] = Field(default_factory=list)
    quests: list[PassQuestResponse] = Field(default_factory=list)


PassBillingDefaultsResponse = BuyerBillingDefaults


class PassesOverviewResponse(BaseModel):
    default_pass_name: str
    payment_mode: PassPaymentMode = "unconfigured"
    billing_defaults: PassBillingDefaultsResponse | None = None
    account_level: AccountLevelResponse
    active_modules: dict[str, bool]
    passes: list[PassDetailResponse] = Field(default_factory=list)


class PassCheckinResponse(BaseModel):
    pass_id: int
    xp_gained: int
    streak_bonus_applied: bool = False
    leveled_up: bool = False
    progress: PassProgressResponse


class UserPassRewardResponse(BaseModel):
    id: int
    user_id: int
    pass_id: int | None = None
    pass_tier_id: int | None = None
    season_name: str
    pass_title: str
    reward_type: str
    reward_label: str
    reward_value: str | None = None
    granted_at: datetime
    revoked_at: datetime | None = None
    revoked_by: int | None = None
    revoked_reason: str | None = None
    status: Literal["active", "revoked"] = "active"
    coupon_id: int | None = None
    coupon_code: str | None = None
    coupon_active: bool | None = None
    coupon_redeemed: bool | None = None
    cosmetic_id: int | None = None
    cosmetic_kind: str | None = None
    cosmetic_asset_url: str | None = None
    code_pool_id: int | None = None
    code_pool_name: str | None = None
    revealed_code: str | None = None


class PassCollectionResponse(BaseModel):
    member_since_season: str | None = None
    completed_passes_count: int = 0
    total_vault_bonus_mb: int = 0
    total_ai_bonus_mb: int = 0
    account_level: AccountLevelResponse
    rewards: list[UserPassRewardResponse] = Field(default_factory=list)


class PassClaimResponse(BaseModel):
    claimed: list[UserPassRewardResponse] = Field(default_factory=list)
    progress: PassProgressResponse


class PassCheckoutRequest(BuyerBillingCheckoutBase):
    kind: PassOrderKind
    levels_count: StrictInt = Field(default=1, ge=1, le=500)
    target_user_id: StrictInt | None = Field(default=None, ge=1)
    target_username: str | None = Field(default=None, max_length=64)


class PassCheckoutResponse(BaseModel):
    order_id: int
    order_number: str
    status: str
    pass_order_status: str
    gross_cents: int
    currency: str
    checkout_url: str | None = None


class PassAdminUserOption(BaseModel):
    id: int
    username: str
    display_name: str | None = None


class PassAdminGrantRequest(BaseModel):
    user_id: StrictInt | None = Field(default=None, ge=1)
    target_username: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def _validate_target(self) -> "PassAdminGrantRequest":
        if self.user_id is None and not (self.target_username or "").strip():
            raise ValueError("Benutzername oder Benutzer-ID erforderlich")
        return self


class PassRewardRevokeRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=500)


class PassCodePoolCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    code_format_hint: str | None = Field(default=None, max_length=120)


class PassCodePoolUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    code_format_hint: str | None = Field(default=None, max_length=120)


class PassCodePoolResponse(BaseModel):
    id: int
    name: str
    description: str | None = None
    code_format_hint: str | None = None
    created_by_user_id: int | None = None
    total_codes: int = 0
    available_codes: int = 0
    claimed_codes: int = 0
    referenced_tiers_count: int = 0
    created_at: datetime
    updated_at: datetime


class PassCodeBulkImportRequest(BaseModel):
    codes: str = Field(..., min_length=1, max_length=2_000_000)


class PassCodeBulkImportResponse(BaseModel):
    added: int
    duplicates_skipped: int
    invalid_skipped: int
    total_codes: int
    available_codes: int


PassWebhookEvent = Literal[
    "pass.tier_claimed",
    "pass.level_up",
    "pass.completed",
    "pass.paid_unlocked",
]


class PassWebhookCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    url: str = Field(..., min_length=8, max_length=500)
    events: list[PassWebhookEvent] = Field(..., min_length=1, max_length=10)
    pass_id: StrictInt | None = Field(default=None, ge=1)
    active: StrictBool = True


class PassWebhookUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    url: str | None = Field(default=None, min_length=8, max_length=500)
    events: list[PassWebhookEvent] | None = Field(default=None, min_length=1, max_length=10)
    pass_id: StrictInt | None = Field(default=None, ge=1)
    active: StrictBool | None = None


class PassWebhookEndpointResponse(BaseModel):
    id: int
    name: str
    url: str
    secret_hint: str
    events: list[str]
    pass_id: int | None = None
    pass_title: str | None = None
    active: bool
    created_at: datetime
    updated_at: datetime


class PassWebhookCreatedResponse(PassWebhookEndpointResponse):
    secret: str


class PassWebhookSecretRotateResponse(BaseModel):
    endpoint_id: int
    secret_hint: str
    secret: str


class PassWebhookDeliveryResponse(BaseModel):
    id: int
    endpoint_id: int
    event_type: str
    payload_hash: str
    status: str
    attempt: int
    next_attempt_at: datetime | None = None
    last_http_status: int | None = None
    last_error: str | None = None
    correlation_id: str
    created_at: datetime
    delivered_at: datetime | None = None

"""Pydantic-Schemas für den Kosmetik-Katalog (Stufe 3b — Teil 1)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, StrictBool, StrictInt

from schemas._billing import BuyerBillingCheckoutBase, BuyerBillingDefaults


CosmeticKind = Literal["avatar_frame", "profile_banner", "profile_background"]
CosmeticSource = Literal["pass", "shop", "admin", "custom"]
CosmeticPaymentMode = Literal["stripe", "demo", "unconfigured"]


class CosmeticItemResponse(BaseModel):
    id: int
    slug: str
    title: str
    description: str | None = None
    kind: CosmeticKind
    is_animated: bool
    width: int
    height: int
    asset_url: str
    static_asset_url: str
    shop_enabled: bool
    price_cents: int
    currency: str
    active: bool
    created_at: datetime
    updated_at: datetime


class CosmeticShopItemResponse(CosmeticItemResponse):
    owned: bool = False


class CosmeticShopListResponse(BaseModel):
    items: list[CosmeticShopItemResponse] = Field(default_factory=list)
    payment_mode: CosmeticPaymentMode = "unconfigured"
    billing_defaults: BuyerBillingDefaults | None = None


class CosmeticAdminUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    shop_enabled: StrictBool | None = None
    price_cents: StrictInt | None = Field(default=None, ge=0, le=1_000_000)
    currency: str | None = Field(default=None, min_length=3, max_length=8)
    active: StrictBool | None = None


class UserCosmeticEntryResponse(BaseModel):
    id: int
    cosmetic_id: int
    slug: str
    title: str
    description: str | None = None
    kind: CosmeticKind
    is_animated: bool
    width: int
    height: int
    asset_url: str
    static_asset_url: str
    active: bool
    source: CosmeticSource
    source_ref_id: int | None = None
    granted_at: datetime
    equipped: bool = False
    is_custom: bool = False


class CosmeticRightsResponse(BaseModel):
    passes_enabled: bool = False
    can_use_cosmetics: bool = True
    can_use_animated_cosmetics: bool = True
    can_upload_custom_cosmetics: bool = False
    max_custom_cosmetics: int | None = 0
    custom_count: int = 0
    includes_catalog_cosmetics: bool = False
    profile_badge_text: str | None = None


class CosmeticEquippedState(BaseModel):
    frame_id: int | None = None
    banner_id: int | None = None
    background_id: int | None = None
    avatar_frame_url: str | None = None
    profile_banner_url: str | None = None
    profile_background_url: str | None = None


class CosmeticMeResponse(BaseModel):
    items: list[UserCosmeticEntryResponse] = Field(default_factory=list)
    equipped: CosmeticEquippedState
    rights: CosmeticRightsResponse | None = None


class CosmeticEquipRequest(BaseModel):
    frame_id: StrictInt | None = Field(default=None, ge=1)
    banner_id: StrictInt | None = Field(default=None, ge=1)
    background_id: StrictInt | None = Field(default=None, ge=1)


class CosmeticCheckoutRequest(BuyerBillingCheckoutBase):
    pass


class CosmeticCheckoutResponse(BaseModel):
    order_id: int
    order_number: str
    status: str
    cosmetic_id: int
    gross_cents: int
    currency: str
    checkout_url: str | None = None

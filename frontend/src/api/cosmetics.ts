/**
 * API-Client für den gemeinsamen Kosmetik-Katalog (Stufe 3b — Teil 1).
 * Spiegelt backend/schemas/cosmetics.py und backend/routers/cosmetics.py.
 */
import { api, apiStream } from './client'
import type { PassBillingDefaults, PassPaymentMode } from './passes'

export type CosmeticKind = 'avatar_frame' | 'profile_banner' | 'profile_background'
export type CosmeticSource = 'pass' | 'shop' | 'admin' | 'custom'

export interface CosmeticItemDto {
  id: number
  slug: string
  title: string
  description?: string | null
  kind: CosmeticKind
  is_animated: boolean
  width: number
  height: number
  asset_url: string
  static_asset_url: string
  shop_enabled: boolean
  price_cents: number
  currency: string
  active: boolean
  created_at: string
  updated_at: string
}

export interface CosmeticShopItemDto extends CosmeticItemDto {
  owned: boolean
}

export interface CosmeticShopListResponse {
  items: CosmeticShopItemDto[]
  payment_mode: PassPaymentMode
  billing_defaults?: PassBillingDefaults | null
}

export interface UserCosmeticEntryDto {
  id: number
  cosmetic_id: number
  slug: string
  title: string
  description?: string | null
  kind: CosmeticKind
  is_animated: boolean
  width: number
  height: number
  asset_url: string
  static_asset_url: string
  active: boolean
  source: CosmeticSource
  source_ref_id?: number | null
  granted_at: string
  equipped: boolean
  is_custom?: boolean
}

export interface CosmeticRightsDto {
  passes_enabled: boolean
  can_use_cosmetics?: boolean
  can_use_animated_cosmetics: boolean
  can_upload_custom_cosmetics: boolean
  max_custom_cosmetics: number | null
  custom_count: number
  includes_catalog_cosmetics: boolean
  profile_badge_text?: string | null
}

export interface CosmeticEquippedState {
  frame_id?: number | null
  banner_id?: number | null
  background_id?: number | null
  avatar_frame_url?: string | null
  profile_banner_url?: string | null
  profile_background_url?: string | null
}

export interface CosmeticMeResponse {
  items: UserCosmeticEntryDto[]
  equipped: CosmeticEquippedState
  rights?: CosmeticRightsDto | null
}

export interface CosmeticEquipRequest {
  frame_id?: number | null
  banner_id?: number | null
  background_id?: number | null
}

export interface CosmeticAdminUpdateRequest {
  title?: string
  description?: string | null
  shop_enabled?: boolean
  price_cents?: number
  currency?: string
  active?: boolean
}

export interface CosmeticCheckoutRequest {
  use_demo?: boolean
  coupon_code?: string | null
  buyer_name?: string | null
  buyer_street?: string | null
  buyer_postal_code?: string | null
  buyer_city?: string | null
  buyer_country?: string | null
  buyer_email?: string | null
  return_url?: string | null
  cancel_url?: string | null
  confirm_immediate_execution: boolean
  confirm_withdrawal_loss: boolean
}

export interface CosmeticCheckoutResponse {
  order_id: number
  order_number: string
  status: string
  cosmetic_id: number
  gross_cents: number
  currency: string
  checkout_url?: string | null
}

export function listCosmeticsShop(): Promise<CosmeticShopListResponse> {
  return api<CosmeticShopListResponse>('/cosmetics/shop')
}

export function getMyCosmetics(): Promise<CosmeticMeResponse> {
  return api<CosmeticMeResponse>('/cosmetics/me')
}

export function equipMyCosmetics(payload: CosmeticEquipRequest): Promise<CosmeticMeResponse> {
  return api<CosmeticMeResponse>('/cosmetics/me/equip', {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}

export function uploadMyCustomCosmetic(formData: FormData): Promise<UserCosmeticEntryDto> {
  return api<UserCosmeticEntryDto>('/cosmetics/me/custom', {
    method: 'POST',
    body: formData,
  })
}

export function deleteMyCustomCosmetic(cosmeticId: number): Promise<void> {
  return api<void>(`/cosmetics/me/custom/${cosmeticId}`, {
    method: 'DELETE',
  })
}

export function cosmeticSlotKey(kind?: string | null): keyof CosmeticEquipRequest | null {
  if (kind === 'avatar_frame') return 'frame_id'
  if (kind === 'profile_banner') return 'banner_id'
  if (kind === 'profile_background') return 'background_id'
  return null
}

export function equippedCosmeticUrlsPatch(equipped: CosmeticEquippedState) {
  return {
    avatar_frame_url: equipped.avatar_frame_url ?? null,
    profile_banner_url: equipped.profile_banner_url ?? null,
    profile_background_url: equipped.profile_background_url ?? null,
  }
}

export function checkoutCosmetic(
  cosmeticId: number,
  payload: CosmeticCheckoutRequest,
): Promise<CosmeticCheckoutResponse> {
  return api<CosmeticCheckoutResponse>(`/cosmetics/${cosmeticId}/checkout`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function listCosmeticsAdmin(): Promise<CosmeticItemDto[]> {
  return api<CosmeticItemDto[]>('/cosmetics/admin')
}

export function createCosmeticAdmin(formData: FormData): Promise<CosmeticItemDto> {
  return api<CosmeticItemDto>('/cosmetics/admin', {
    method: 'POST',
    body: formData,
  })
}

export function updateCosmeticAdmin(
  cosmeticId: number,
  payload: CosmeticAdminUpdateRequest,
): Promise<CosmeticItemDto> {
  return api<CosmeticItemDto>(`/cosmetics/admin/${cosmeticId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}

export function deleteCosmeticAdmin(cosmeticId: number): Promise<void> {
  return api<void>(`/cosmetics/admin/${cosmeticId}`, {
    method: 'DELETE',
  })
}

export async function downloadCosmeticTemplate(kind: CosmeticKind): Promise<void> {
  const res = await apiStream(`/cosmetics/templates/${kind}`, { method: 'GET' })
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}`)
  }
  const blob = await res.blob()
  const objectUrl = URL.createObjectURL(blob)
  try {
    const a = document.createElement('a')
    a.href = objectUrl
    a.download = `${kind}-template.png`
    document.body.appendChild(a)
    a.click()
    a.remove()
  } finally {
    URL.revokeObjectURL(objectUrl)
  }
}

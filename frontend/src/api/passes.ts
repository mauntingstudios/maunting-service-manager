import { api } from './client'
import type { RoleAiModelAccessItem } from '@/api/ai'

export type PassBillingInterval = 'month' | 'year'
export type PassSubBillingInterval = 'month' | 'year' | 'unlimited'
export type PassSubStatus = 'active' | 'past_due' | 'cancelled' | 'expired'
export type PassSubSource = 'stripe' | 'prepaid' | 'admin' | 'gift'
export type PassPaymentMode = 'stripe' | 'demo' | 'unconfigured'

/** Maximale Anzahl an Pass-Stufen (Backend erzwingt denselben Wert). */
export const MAX_PASS_PLANS = 6

export interface PassBillingDefaults {
  buyer_name?: string | null
  buyer_street?: string | null
  buyer_postal_code?: string | null
  buyer_city?: string | null
  buyer_country?: string | null
  buyer_email?: string | null
}

export interface AccountLevelResponse {
  account_level: number
  earned_points: number
  current_level_points: number
  next_level_points: number
}

export interface PassProfileSummaryResponse {
  brand_name: string
  plan_name: string
  plan_slug: string
  badge_text?: string | null
  accent_color: string
  is_paid: boolean
  icon_url?: string | null
  icon_static_url?: string | null
  icon_is_animated?: boolean
  icon_version?: string | null
}

export interface PassPlanCosmeticAssignment {
  cosmetic_id: number
  keep_on_end: boolean
  title?: string | null
  kind?: string | null
  is_animated?: boolean
  active?: boolean
}

export interface PassPlanRoleInfo {
  id: number
  name: string
  description?: string | null
  color?: string | null
  icon?: string | null
  is_system: boolean
  has_ai_permission: boolean
}

export interface PassPlanCapabilityItem {
  key: string
  label: string
  group: string
}

export interface PassPlanCapabilitiesResponse {
  plan_id: number
  permissions: PassPlanCapabilityItem[]
}

export interface PassAiProviderOption {
  id: number
  name: string
  provider_kind: string
  default_model?: string | null
  enabled_models?: string[]
  allow_all_models?: boolean
}

export interface PassPlanDto {
  id: number
  slug: string
  name: string
  tagline?: string | null
  description?: string | null
  accent_color: string
  badge_label?: string | null
  icon_url?: string | null
  icon_static_url?: string | null
  icon_is_animated?: boolean
  icon_version?: string | null
  sort_order: number
  is_default_free: boolean
  is_featured: boolean
  active: boolean

  monthly_price_cents: number
  yearly_price_cents?: number | null
  currency: string
  tax_rate_percent: number

  ai_five_hour_token_limit?: number | null
  ai_daily_token_limit?: number | null
  ai_weekly_token_limit?: number | null
  ai_monthly_token_limit?: number | null
  ai_monthly_realtime_minutes_limit?: number | null
  ai_monthly_dictation_minutes_limit?: number | null
  ai_max_reasoning_effort?: number | null
  ai_max_context_tokens?: number | null
  ai_max_memory_entries?: number | null
  ai_max_attachment_storage_mb?: number | null
  ai_router_only: boolean
  ai_soft_cap_downgrade: boolean
  ai_allow_all_models: boolean
  ai_model_access?: RoleAiModelAccessItem[]

  vault_quota_mb?: number | null
  ai_max_projects?: number | null
  ai_project_storage_mb?: number | null
  frontend_max_cpu_cores: number
  frontend_max_memory_mb: number
  frontend_build_timeout_seconds: number
  frontend_max_concurrent_builds: number
  frontend_max_previews_per_server: number

  max_backups_per_server?: number | null
  max_backup_storage_mb?: number | null
  auto_backups_enabled: boolean
  max_active_lifetime_servers?: number | null

  max_teams_owned?: number | null
  max_team_members?: number | null

  can_use_animated_cosmetics: boolean
  can_upload_custom_cosmetics: boolean
  max_custom_cosmetics: number | null
  includes_catalog_cosmetics: boolean
  profile_badge_text?: string | null
  monitoring_min_interval_seconds?: number
  monitoring_max_servers?: number | null
  monitoring_max_endpoints?: number | null
  monitoring_custom_domain_enabled?: boolean
  monitoring_uptime_history_days?: number
  monitoring_discord_alerts_enabled?: boolean
  max_domains?: number | null
  docs_storage_mb?: number | null
  assigned_cosmetics?: PassPlanCosmeticAssignment[]
  role_ids?: number[]
  roles?: PassPlanRoleInfo[]
  has_ai_role?: boolean
  has_linked_roles?: boolean

  subscriber_count: number
  created_at: string
  updated_at: string
}

export type PassPlanWritePayload = Omit<
  PassPlanDto,
  | 'id'
  | 'subscriber_count'
  | 'created_at'
  | 'updated_at'
  | 'roles'
  | 'has_ai_role'
  | 'has_linked_roles'
  | 'icon_url'
  | 'icon_static_url'
  | 'icon_is_animated'
  | 'icon_version'
>

export interface PassSubscriptionDto {
  id: number
  plan_id: number
  plan_slug: string
  plan_name: string
  status: PassSubStatus
  source: PassSubSource
  billing_interval: PassSubBillingInterval
  started_at: string
  current_period_end?: string | null
  cancel_at_period_end: boolean
  can_cancel: boolean
  can_reactivate: boolean
  admin_note?: string | null
}

export interface PassUsageDto {
  ai_monthly_tokens_used: number
  ai_monthly_tokens_limit?: number | null
  vault_used_bytes: number
  vault_quota_bytes?: number | null
  docs_used_bytes?: number
  docs_quota_bytes?: number | null
  ai_projects_count: number
  ai_projects_limit?: number | null
  ai_project_used_bytes: number
  ai_project_quota_bytes?: number | null
  lifetime_servers_active: number
  lifetime_servers_limit?: number | null
  custom_cosmetics_count: number
  custom_cosmetics_limit: number | null
}

export interface PassesOverviewResponse {
  enabled: boolean
  brand_name: string
  is_owner: boolean
  active_modules: Record<string, boolean>
  current_plan?: PassPlanDto | null
  subscription?: PassSubscriptionDto | null
  usage: PassUsageDto
  plans: PassPlanDto[]
  payment_mode: PassPaymentMode
  billing_defaults?: PassBillingDefaults | null
}

export interface PublicPassesCatalogResponse {
  enabled: boolean
  brand_name: string
  active_modules: Record<string, boolean>
  plans: PassPlanDto[]
}

export interface PassCheckoutRequest {
  plan_id: number
  billing_interval: PassBillingInterval
  target_username?: string | null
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

export interface PassCheckoutResponse {
  order_id: number
  order_number: string
  status: string
  gross_cents: number
  currency: string
  checkout_url?: string | null
}

export interface PassAdminSubscriberEntry {
  subscription_id: number
  user_id: number
  username: string
  avatar_url?: string | null
  plan_id: number
  plan_name: string
  plan_slug: string
  status: PassSubStatus
  source: PassSubSource
  billing_interval: PassSubBillingInterval
  started_at: string
  current_period_end?: string | null
  cancel_at_period_end: boolean
  admin_note?: string | null
}

export interface PassUserLookupEntry {
  username: string
  is_active: boolean
  current_plan_name?: string | null
}

export function getPublicPassCatalog(): Promise<PublicPassesCatalogResponse> {
  return api<PublicPassesCatalogResponse>('/passes/public')
}

export function getPassesOverview(): Promise<PassesOverviewResponse> {
  return api<PassesOverviewResponse>('/passes/overview')
}

export function getPassPlanCapabilities(
  planId: number,
): Promise<PassPlanCapabilitiesResponse> {
  return api<PassPlanCapabilitiesResponse>(`/passes/plans/${planId}/capabilities`)
}

export function checkoutPassPlan(payload: PassCheckoutRequest): Promise<PassCheckoutResponse> {
  return api<PassCheckoutResponse>('/passes/checkout', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function cancelMyPassSubscription(): Promise<PassSubscriptionDto> {
  return api<PassSubscriptionDto>('/passes/cancel', { method: 'POST' })
}

export function reactivateMyPassSubscription(): Promise<PassSubscriptionDto> {
  return api<PassSubscriptionDto>('/passes/reactivate', { method: 'POST' })
}

export function listPassPlansAdmin(): Promise<PassPlanDto[]> {
  return api<PassPlanDto[]>('/passes/admin/plans')
}

export function listPassAiProvidersAdmin(): Promise<PassAiProviderOption[]> {
  return api<PassAiProviderOption[]>('/passes/admin/ai-providers')
}

export function createPassPlanAdmin(payload: PassPlanWritePayload): Promise<PassPlanDto> {
  return api<PassPlanDto>('/passes/admin/plans', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function updatePassPlanAdmin(
  planId: number,
  payload: Partial<PassPlanWritePayload>,
): Promise<PassPlanDto> {
  return api<PassPlanDto>(`/passes/admin/plans/${planId}`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
}

export function deletePassPlanAdmin(planId: number): Promise<void> {
  return api<void>(`/passes/admin/plans/${planId}`, { method: 'DELETE' })
}

export function uploadPassPlanIconAdmin(planId: number, file: File): Promise<PassPlanDto> {
  const form = new FormData()
  form.append('file', file)
  return api<PassPlanDto>(`/passes/admin/plans/${planId}/icon`, {
    method: 'POST',
    body: form,
  })
}

export function deletePassPlanIconAdmin(planId: number): Promise<PassPlanDto> {
  return api<PassPlanDto>(`/passes/admin/plans/${planId}/icon`, {
    method: 'DELETE',
  })
}

export function resetDefaultPassPlansAdmin(): Promise<PassPlanDto[]> {
  return api<PassPlanDto[]>('/passes/admin/plans/reset-defaults', { method: 'POST' })
}

export function listPassSubscribersAdmin(): Promise<PassAdminSubscriberEntry[]> {
  return api<PassAdminSubscriberEntry[]>('/passes/admin/subscribers')
}

export function searchPassUsersAdmin(query = '', limit = 20): Promise<PassUserLookupEntry[]> {
  const params = new URLSearchParams()
  if (query.trim()) params.set('q', query.trim())
  params.set('limit', String(limit))
  return api<PassUserLookupEntry[]>(`/passes/admin/users?${params.toString()}`)
}

export function assignPassPlanAdmin(payload: {
  username: string
  plan_id: number
  duration_days?: number | null
  note?: string | null
}): Promise<PassAdminSubscriberEntry> {
  return api<PassAdminSubscriberEntry>('/passes/admin/assign', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function revokePassPlanAdmin(payload: {
  username: string
  reason: string
}): Promise<{ revoked: boolean; username: string }> {
  return api<{ revoked: boolean; username: string }>('/passes/admin/revoke', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

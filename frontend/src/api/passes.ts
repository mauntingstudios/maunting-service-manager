/**
 * API-Client für das modulare Pass-System (Stufe 3a).
 * Spiegelt exakt backend/schemas/passes.py und backend/routers/passes.py.
 */
import { api } from './client'

export type PassStatus = 'draft' | 'active' | 'ended' | 'archived'
export type PassTrack = 'free' | 'paid'
export type PassRewardType =
  | 'coupon'
  | 'vault_quota_mb'
  | 'ai_quota_mb'
  | 'xp_boost'
  | 'badge'
  | 'title'
  | 'cosmetic'
  | 'code_pool'
export type PassQuestType =
  | 'daily_checkin'
  | 'profile_update'
  | 'server_start'
  | 'server_command'
  | 'backup_action'
  | 'mod_install'
  | 'ai_chat'
  | 'ai_voice'
  | 'social_message'
  | 'social_story'
  | 'social_friend'
  | 'docs_action'
  | 'notes_action'
  | 'calendar_action'
  | 'team_action'
  | 'vault_check'
  | 'shop_order'
  | 'link_visit'
  | 'secret_code'
  | 'manual'
export type PassQuestModule =
  | 'vault'
  | 'docs'
  | 'ai'
  | 'shop'
  | 'social'
  | 'server'
  | 'notes'
  | 'calendar'
  | 'teams'
export type PassQuestPeriod = 'daily' | 'weekly' | 'season'
export type PassOrderKind = 'paid_pass' | 'levels' | 'gift_pass'
export type PassPaymentMode = 'stripe' | 'demo' | 'unconfigured'

export interface AccountLevelResponse {
  account_level: number
  earned_points: number
  current_level_points: number
  next_level_points: number
}

export interface PassBadgeItem {
  reward_id: number
  reward_label: string
  season_name: string
  pass_title: string
  badge_key?: string | null
  granted_at: string
}

export interface PassProfileSummaryResponse {
  member_since_season?: string | null
  completed_passes_count: number
  active_passes_count: number
  badges: PassBadgeItem[]
  earned_rewards_count: number
}

export interface PassTierWrite {
  level: number
  track: PassTrack
  reward_type: PassRewardType
  reward_label: string
  reward_value?: string | Record<string, unknown> | null
  icon_name?: string | null
}

export interface PassTierUpdate {
  level?: number
  track?: PassTrack
  reward_type?: PassRewardType
  reward_label?: string
  reward_value?: string | Record<string, unknown> | null
  icon_name?: string | null
}

export interface PassTierResponse {
  id: number
  pass_id: number
  level: number
  track: PassTrack
  reward_type: PassRewardType
  reward_label: string
  reward_value?: string | null
  icon_name?: string | null
  claimed: boolean
  revoked: boolean
  claimable: boolean
  cosmetic_id?: number | null
  cosmetic_kind?: string | null
  cosmetic_asset_url?: string | null
  code_pool_id?: number | null
  code_pool_name?: string | null
}

export interface PassQuestWrite {
  title: string
  description?: string | null
  quest_type: PassQuestType
  required_module?: PassQuestModule | null
  xp_reward: number
  target_count?: number
  max_completions_per_period?: number
  period?: PassQuestPeriod
  sort_order?: number
  active?: boolean
  action_url?: string | null
  action_label?: string | null
  secret_code?: string | null
}

export interface PassQuestUpdate {
  title?: string
  description?: string | null
  quest_type?: PassQuestType
  required_module?: PassQuestModule | null
  xp_reward?: number
  target_count?: number
  max_completions_per_period?: number
  period?: PassQuestPeriod
  sort_order?: number
  active?: boolean
  action_url?: string | null
  action_label?: string | null
  secret_code?: string | null
}

export interface PassQuestResponse {
  id: number
  pass_id: number
  title: string
  description?: string | null
  quest_type: PassQuestType
  required_module?: PassQuestModule | null
  xp_reward: number
  target_count: number
  max_completions_per_period: number
  period: PassQuestPeriod
  sort_order: number
  active: boolean
  current_progress: number
  completion_count: number
  completed: boolean
  period_key?: string | null
  action_url?: string | null
  action_label?: string | null
  has_secret_code: boolean
  route_hint?: string | null
}

export interface PassQuestCompleteResponse {
  quest: PassQuestResponse
  xp_gained: number
  leveled_up: boolean
  progress: PassProgressResponse
}

export interface PassCreateRequest {
  slug: string
  title: string
  season_name: string
  chapter_name?: string | null
  token_name?: string
  description?: string | null
  status?: PassStatus
  starts_at?: string | null
  ends_at?: string | null
  paid_price_cents?: number
  level_price_cents?: number
  currency?: string
  max_level?: number
  xp_per_level?: number
  daily_checkin_xp?: number
  streak_bonus_xp?: number
  instant_perks?: Record<string, unknown> | null
  is_featured?: boolean
}

export interface PassUpdateRequest {
  title?: string
  season_name?: string
  chapter_name?: string | null
  token_name?: string
  description?: string | null
  status?: PassStatus
  starts_at?: string | null
  ends_at?: string | null
  paid_price_cents?: number
  level_price_cents?: number
  currency?: string
  max_level?: number
  xp_per_level?: number
  daily_checkin_xp?: number
  streak_bonus_xp?: number
  instant_perks?: Record<string, unknown> | null
  is_featured?: boolean
  notify_users?: boolean
}

export interface PassProgressResponse {
  xp: number
  level: number
  has_paid: boolean
  paid_source?: string | null
  gifted_by_user_id?: number | null
  last_checkin_date?: string | null
  checkin_streak: number
  checked_in_today: boolean
}

export interface PassDetailResponse {
  id: number
  slug: string
  title: string
  season_name: string
  chapter_name?: string | null
  token_name: string
  description?: string | null
  status: PassStatus
  starts_at?: string | null
  ends_at?: string | null
  paid_price_cents: number
  level_price_cents: number
  currency: string
  max_level: number
  xp_per_level: number
  daily_checkin_xp: number
  streak_bonus_xp: number
  instant_perks?: Record<string, unknown> | null
  is_featured: boolean
  is_currently_open: boolean
  created_at: string
  updated_at: string
  progress: PassProgressResponse
  tiers: PassTierResponse[]
  quests: PassQuestResponse[]
}

export interface PassBillingDefaults {
  buyer_name?: string | null
  buyer_street?: string | null
  buyer_postal_code?: string | null
  buyer_city?: string | null
  buyer_country?: string | null
  buyer_email?: string | null
}

export interface PassesOverviewResponse {
  default_pass_name: string
  payment_mode?: PassPaymentMode
  billing_defaults?: PassBillingDefaults | null
  account_level: AccountLevelResponse
  active_modules: Record<string, boolean>
  passes: PassDetailResponse[]
}

export interface PassAdminUserOption {
  id: number
  username: string
  display_name?: string | null
}

export interface PassCheckinResponse {
  pass_id: number
  xp_gained: number
  streak_bonus_applied: boolean
  leveled_up: boolean
  progress: PassProgressResponse
}

export interface UserPassRewardResponse {
  id: number
  user_id: number
  pass_id?: number | null
  pass_tier_id?: number | null
  season_name: string
  pass_title: string
  reward_type: string
  reward_label: string
  reward_value?: string | null
  granted_at: string
  revoked_at?: string | null
  revoked_by?: number | null
  revoked_reason?: string | null
  status: 'active' | 'revoked'
  coupon_id?: number | null
  coupon_code?: string | null
  coupon_active?: boolean | null
  coupon_redeemed?: boolean | null
  cosmetic_id?: number | null
  cosmetic_kind?: string | null
  cosmetic_asset_url?: string | null
  code_pool_id?: number | null
  code_pool_name?: string | null
  revealed_code?: string | null
}

export interface PassCollectionResponse {
  member_since_season?: string | null
  completed_passes_count: number
  total_vault_bonus_mb: number
  total_ai_bonus_mb: number
  account_level: AccountLevelResponse
  rewards: UserPassRewardResponse[]
}

export interface PassClaimResponse {
  claimed: UserPassRewardResponse[]
  progress: PassProgressResponse
}

export interface PassCheckoutRequest {
  kind: PassOrderKind
  levels_count?: number
  target_user_id?: number | null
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
}

export interface PassCheckoutResponse {
  order_id: number
  order_number: string
  status: string
  pass_order_status: string
  gross_cents: number
  currency: string
  checkout_url?: string | null
}

export async function getPassesOverview(includeArchived = false): Promise<PassesOverviewResponse> {
  const query = includeArchived ? '?include_archived=true' : ''
  return api<PassesOverviewResponse>(`/passes${query}`)
}

export async function getPassCollection(): Promise<PassCollectionResponse> {
  return api<PassCollectionResponse>('/passes/collection')
}

export async function checkinPass(passId: number): Promise<PassCheckinResponse> {
  return api<PassCheckinResponse>(`/passes/${passId}/checkin`, { method: 'POST' })
}

export async function completePassQuest(
  passId: number,
  questId: number,
  payload?: { code?: string },
): Promise<PassQuestCompleteResponse> {
  return api<PassQuestCompleteResponse>(`/passes/${passId}/quests/${questId}/complete`, {
    method: 'POST',
    body: JSON.stringify(payload ?? {}),
  })
}

export async function claimPassTier(passId: number, tierId: number): Promise<PassClaimResponse> {
  return api<PassClaimResponse>(`/passes/${passId}/claims/${tierId}`, { method: 'POST' })
}

export async function claimAllPassTiers(passId: number): Promise<PassClaimResponse> {
  return api<PassClaimResponse>(`/passes/${passId}/claim-all`, { method: 'POST' })
}

export async function checkoutPass(
  passId: number,
  payload: PassCheckoutRequest,
): Promise<PassCheckoutResponse> {
  return api<PassCheckoutResponse>(`/passes/${passId}/checkout`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function listPassesAdmin(): Promise<PassDetailResponse[]> {
  return api<PassDetailResponse[]>('/passes/admin/passes')
}

export async function searchPassUsersAdmin(query = ''): Promise<PassAdminUserOption[]> {
  const qs = query.trim() ? `?q=${encodeURIComponent(query.trim())}` : ''
  return api<PassAdminUserOption[]>(`/passes/admin/users${qs}`)
}

export async function listUserRewardsAdmin(userId: number): Promise<UserPassRewardResponse[]> {
  return api<UserPassRewardResponse[]>(`/passes/admin/users/${userId}/rewards`)
}

export async function createPassAdmin(payload: PassCreateRequest): Promise<PassDetailResponse> {
  return api<PassDetailResponse>('/passes/admin/passes', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function updatePassAdmin(
  passId: number,
  payload: PassUpdateRequest,
): Promise<PassDetailResponse> {
  return api<PassDetailResponse>(`/passes/admin/passes/${passId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}

export async function deletePassAdmin(passId: number): Promise<void> {
  await api<void>(`/passes/admin/passes/${passId}`, { method: 'DELETE' })
}

export async function createTierAdmin(
  passId: number,
  payload: PassTierWrite,
): Promise<PassTierResponse> {
  return api<PassTierResponse>(`/passes/admin/passes/${passId}/tiers`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function updateTierAdmin(
  tierId: number,
  payload: PassTierUpdate,
): Promise<PassTierResponse> {
  return api<PassTierResponse>(`/passes/admin/tiers/${tierId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}

export async function deleteTierAdmin(tierId: number): Promise<void> {
  await api<void>(`/passes/admin/tiers/${tierId}`, { method: 'DELETE' })
}

export async function createQuestAdmin(
  passId: number,
  payload: PassQuestWrite,
): Promise<PassQuestResponse> {
  return api<PassQuestResponse>(`/passes/admin/passes/${passId}/quests`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function updateQuestAdmin(
  questId: number,
  payload: PassQuestUpdate,
): Promise<PassQuestResponse> {
  return api<PassQuestResponse>(`/passes/admin/quests/${questId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}

export async function deleteQuestAdmin(questId: number): Promise<void> {
  await api<void>(`/passes/admin/quests/${questId}`, { method: 'DELETE' })
}

export async function grantQuestAdmin(
  questId: number,
  userIdOrUsername: number | string,
): Promise<PassQuestCompleteResponse> {
  const body =
    typeof userIdOrUsername === 'number'
      ? { user_id: userIdOrUsername }
      : { target_username: userIdOrUsername.trim() }
  return api<PassQuestCompleteResponse>(`/passes/admin/quests/${questId}/grant`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export async function grantPaidPassAdmin(
  passId: number,
  userIdOrUsername: number | string,
): Promise<PassProgressResponse> {
  const body =
    typeof userIdOrUsername === 'number'
      ? { user_id: userIdOrUsername }
      : { target_username: userIdOrUsername.trim() }
  return api<PassProgressResponse>(`/passes/admin/passes/${passId}/grant`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export async function revokeRewardAdmin(
  rewardId: number,
  reason: string,
): Promise<UserPassRewardResponse> {
  return api<UserPassRewardResponse>(`/passes/admin/rewards/${rewardId}/revoke`, {
    method: 'POST',
    body: JSON.stringify({ reason }),
  })
}

export interface PassCodePoolResponse {
  id: number
  name: string
  description?: string | null
  code_format_hint?: string | null
  created_by_user_id?: number | null
  total_codes: number
  available_codes: number
  claimed_codes: number
  referenced_tiers_count: number
  created_at: string
  updated_at: string
}

export interface PassCodePoolCreateRequest {
  name: string
  description?: string | null
  code_format_hint?: string | null
}

export interface PassCodePoolUpdateRequest {
  name?: string
  description?: string | null
  code_format_hint?: string | null
}

export interface PassCodeBulkImportResponse {
  added: number
  duplicates_skipped: number
  invalid_skipped: number
  total_codes: number
  available_codes: number
}

export type PassWebhookEvent =
  | 'pass.tier_claimed'
  | 'pass.level_up'
  | 'pass.completed'
  | 'pass.paid_unlocked'

export interface PassWebhookEndpointResponse {
  id: number
  name: string
  url: string
  secret_hint: string
  events: PassWebhookEvent[]
  pass_id?: number | null
  pass_title?: string | null
  active: boolean
  created_at: string
  updated_at: string
}

export interface PassWebhookCreatedResponse extends PassWebhookEndpointResponse {
  secret: string
}

export interface PassWebhookSecretRotateResponse {
  endpoint_id: number
  secret_hint: string
  secret: string
}

export interface PassWebhookDeliveryResponse {
  id: number
  endpoint_id: number
  event_type: string
  payload_hash: string
  status: 'pending' | 'delivered' | 'failed'
  attempt: number
  next_attempt_at?: string | null
  last_http_status?: number | null
  last_error?: string | null
  correlation_id: string
  created_at: string
  delivered_at?: string | null
}

export interface PassWebhookCreateRequest {
  name: string
  url: string
  events: PassWebhookEvent[]
  pass_id?: number | null
  active?: boolean
}

export interface PassWebhookUpdateRequest {
  name?: string
  url?: string
  events?: PassWebhookEvent[]
  pass_id?: number | null
  active?: boolean
}

export async function listCodePoolsAdmin(): Promise<PassCodePoolResponse[]> {
  return api<PassCodePoolResponse[]>('/passes/admin/code-pools')
}

export async function createCodePoolAdmin(
  payload: PassCodePoolCreateRequest,
): Promise<PassCodePoolResponse> {
  return api<PassCodePoolResponse>('/passes/admin/code-pools', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function updateCodePoolAdmin(
  poolId: number,
  payload: PassCodePoolUpdateRequest,
): Promise<PassCodePoolResponse> {
  return api<PassCodePoolResponse>(`/passes/admin/code-pools/${poolId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}

export async function deleteCodePoolAdmin(poolId: number): Promise<void> {
  return api<void>(`/passes/admin/code-pools/${poolId}`, { method: 'DELETE' })
}

export async function bulkImportPoolCodesAdmin(
  poolId: number,
  codes: string,
): Promise<PassCodeBulkImportResponse> {
  return api<PassCodeBulkImportResponse>(`/passes/admin/code-pools/${poolId}/codes`, {
    method: 'POST',
    body: JSON.stringify({ codes }),
  })
}

export async function listPassWebhooksAdmin(): Promise<PassWebhookEndpointResponse[]> {
  return api<PassWebhookEndpointResponse[]>('/passes/admin/webhooks')
}

export async function createPassWebhookAdmin(
  payload: PassWebhookCreateRequest,
): Promise<PassWebhookCreatedResponse> {
  return api<PassWebhookCreatedResponse>('/passes/admin/webhooks', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function updatePassWebhookAdmin(
  endpointId: number,
  payload: PassWebhookUpdateRequest,
): Promise<PassWebhookEndpointResponse> {
  return api<PassWebhookEndpointResponse>(`/passes/admin/webhooks/${endpointId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}

export async function rotatePassWebhookSecretAdmin(
  endpointId: number,
): Promise<PassWebhookSecretRotateResponse> {
  return api<PassWebhookSecretRotateResponse>(
    `/passes/admin/webhooks/${endpointId}/rotate-secret`,
    { method: 'POST' },
  )
}

export async function testPassWebhookAdmin(
  endpointId: number,
): Promise<PassWebhookDeliveryResponse> {
  return api<PassWebhookDeliveryResponse>(`/passes/admin/webhooks/${endpointId}/test`, {
    method: 'POST',
  })
}

export async function listPassWebhookDeliveriesAdmin(
  endpointId: number,
  limit = 30,
): Promise<PassWebhookDeliveryResponse[]> {
  return api<PassWebhookDeliveryResponse[]>(
    `/passes/admin/webhooks/${endpointId}/deliveries?limit=${limit}`,
  )
}

export async function deletePassWebhookAdmin(endpointId: number): Promise<void> {
  return api<void>(`/passes/admin/webhooks/${endpointId}`, { method: 'DELETE' })
}

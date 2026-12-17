import { api } from './client'

/** Monitoring-Endpunkte (Phase 4.1/4.3/4.4/4.5) — nur vorhandene Backend-Routen. */

export type MonitoringScope = 'customer' | 'operator'

export interface MonitoringQuota {
  monitoring_min_interval_seconds: number
  /** `null` heißt unbegrenzt. */
  monitoring_max_servers: number | null
  /** `null` heißt unbegrenzt. */
  monitoring_max_endpoints: number | null
  monitoring_custom_domain_enabled: boolean
  monitoring_uptime_history_days: number
  monitoring_discord_alerts_enabled: boolean
}

export interface MonitoringQuotaResponse {
  passes_enabled: boolean
  monitoring_operator_enabled: boolean
  monitoring_customer_enabled: boolean
  quota: MonitoringQuota
}

export interface MonitoringStatusPage {
  id: number
  scope: MonitoringScope
  slug: string | null
  title: string
  description: string
  published: boolean
  alert_failure_threshold: number | null
  alert_recovery_threshold: number | null
  alert_cooldown_seconds: number | null
  path_url: string | null
  canonical_url: string
  auto_subdomain: string | null
  custom_domain: string | null
  custom_domain_verified: boolean
  custom_domain_verification_token: string | null
  custom_domain_enabled: boolean
  expected_txt_host: string | null
  expected_txt_value: string | null
}

export interface MonitoringStatusPageUpdate {
  published?: boolean
  title?: string
  description?: string
  alert_failure_threshold?: number | null
  alert_recovery_threshold?: number | null
  alert_cooldown_seconds?: number | null
}

export interface MonitoringDomainVerifyResult {
  verified: boolean
  txt_ok: boolean
  a_ok: boolean
  actual_ips: string[]
  expected_ips: string[]
  expected_txt_host: string | null
  expected_txt_value: string | null
  caddy_applied: boolean
  caddy_error: string | null
}

export type AlertChannelType = 'email' | 'discord_webhook'

export interface MonitoringAlertChannel {
  id: number
  scope: MonitoringScope
  channel_type: AlertChannelType
  label: string | null
  email_address: string | null
  enabled: boolean
  webhook_configured: boolean
  last_tested_at: string | null
  created_at: string | null
  updated_at: string | null
}

export interface MonitoringAlertChannelCreate {
  scope: MonitoringScope
  channel_type: AlertChannelType
  label?: string | null
  email_address?: string | null
  webhook_url?: string | null
  enabled?: boolean
}

export interface MonitoringAlertChannelUpdate {
  label?: string | null
  email_address?: string | null
  webhook_url?: string | null
  enabled?: boolean
}

export interface MonitoringAlertDelivery {
  id: number
  channel_id: number | null
  channel_type: AlertChannelType
  scope: MonitoringScope
  event_type: string | null
  subject: string | null
  status: string
  attempt: number | null
  response_code: number | null
  error: string | null
  target_id: number | null
  maintenance_window_id: number | null
  status_incident_id: number | null
  created_at: string | null
  sent_at: string | null
}

export type MaintenanceScope = 'server' | 'node' | 'component' | 'panel'

export interface MonitoringMaintenanceWindow {
  id: number
  scope: MaintenanceScope
  status: string
  active: boolean
  title: string | null
  public_reason: string | null
  starts_at: string | null
  ends_at: string | null
  restart_on_end: boolean
  shutdown_servers: boolean
  server_id: number | null
  node_id: number | null
  component_key: string | null
  user_id: number | null
  created_by_user_id: number | null
  created_at: string | null
  updated_at: string | null
  operator_note?: string | null
}

export interface ServerMaintenanceResponse {
  server_id: number
  in_maintenance: boolean
  windows: MonitoringMaintenanceWindow[]
}

export interface PublicMaintenanceEntry {
  id: number
  scope: MaintenanceScope
  status: string
  title: string | null
  public_reason: string | null
  starts_at: string | null
  ends_at: string | null
  server_id: number | null
  node_id: number | null
  component_key: string | null
  server_name?: string | null
  node_name?: string | null
}

export interface PublicMaintenanceSnapshot {
  active: PublicMaintenanceEntry[]
  scheduled: PublicMaintenanceEntry[]
  component_badges?: Record<string, PublicMaintenanceEntry | null>
  panel?: unknown
  nodes_in_maintenance?: Array<{
    node_id: number | null
    node_name?: string | null
    title: string | null
    ends_at: string | null
  }>
}

export interface OperatorMaintenanceComponent {
  key: string
  label: string
  maintenance: boolean
  window: MonitoringMaintenanceWindow | null
}

export interface OperatorMaintenanceServerTarget {
  id: number
  name: string
  status: string | null
  node_id: number | null
}

export interface OperatorMaintenanceNodeTarget {
  id: number
  name: string
  status: string
}

export interface OperatorMaintenanceOverview {
  servers: OperatorMaintenanceServerTarget[]
  nodes: OperatorMaintenanceNodeTarget[]
  windows: MonitoringMaintenanceWindow[]
  public_status: PublicMaintenanceSnapshot
  panel_maintenance: unknown
  panel_drain: unknown
  components: OperatorMaintenanceComponent[]
  maintenance_status: {
    panel: boolean
    components: Record<string, boolean>
  }
}

export interface MaintenanceStartPayload {
  title?: string | null
  public_reason?: string | null
  ends_at?: string | null
  restart_on_end?: boolean
  operator_note?: string | null
  shutdown_servers?: boolean
}

export interface MaintenanceSchedulePayload extends MaintenanceStartPayload {
  starts_at: string
}

export interface MaintenanceEndPayload {
  restart?: boolean
  restart_servers?: boolean
}

export type OperatorMaintenanceTarget =
  | { scope: 'server'; id: number }
  | { scope: 'node'; id: number }
  | { scope: 'component'; id: string }
  | { scope: 'panel' }

function statusPagePath(scope: MonitoringScope): string {
  return scope === 'operator' ? '/monitoring/operator/status-page' : '/monitoring/status-page'
}

export function getMonitoringQuota(): Promise<MonitoringQuotaResponse> {
  return api<MonitoringQuotaResponse>('/monitoring/quota')
}

export function getStatusPage(scope: MonitoringScope): Promise<MonitoringStatusPage> {
  return api<MonitoringStatusPage>(statusPagePath(scope))
}

export function updateStatusPage(
  scope: MonitoringScope,
  payload: MonitoringStatusPageUpdate,
): Promise<MonitoringStatusPage> {
  return api<MonitoringStatusPage>(statusPagePath(scope), {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
}

export function setStatusDomain(scope: MonitoringScope, domain: string): Promise<MonitoringStatusPage> {
  return api<MonitoringStatusPage>(`${statusPagePath(scope)}/domain`, {
    method: 'PUT',
    body: JSON.stringify({ domain }),
  })
}

export function verifyStatusDomain(scope: MonitoringScope): Promise<MonitoringDomainVerifyResult> {
  return api<MonitoringDomainVerifyResult>(`${statusPagePath(scope)}/domain/verify`, {
    method: 'POST',
  })
}

export function removeStatusDomain(scope: MonitoringScope): Promise<MonitoringStatusPage> {
  return api<MonitoringStatusPage>(`${statusPagePath(scope)}/domain`, {
    method: 'DELETE',
  })
}

export function listAlertChannels(scope: MonitoringScope): Promise<MonitoringAlertChannel[]> {
  return api<MonitoringAlertChannel[]>(`/monitoring/alert-channels?scope=${scope}`)
}

export function createAlertChannel(
  payload: MonitoringAlertChannelCreate,
): Promise<MonitoringAlertChannel> {
  return api<MonitoringAlertChannel>('/monitoring/alert-channels', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function updateAlertChannel(
  channelId: number,
  payload: MonitoringAlertChannelUpdate,
): Promise<MonitoringAlertChannel> {
  return api<MonitoringAlertChannel>(`/monitoring/alert-channels/${channelId}`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
}

export function deleteAlertChannel(channelId: number): Promise<void> {
  return api<void>(`/monitoring/alert-channels/${channelId}`, { method: 'DELETE' })
}

export function testAlertChannel(channelId: number): Promise<MonitoringAlertDelivery> {
  return api<MonitoringAlertDelivery>(`/monitoring/alert-channels/${channelId}/test`, {
    method: 'POST',
  })
}

export function listAlertDeliveries(
  scope: MonitoringScope,
  options: { channelId?: number | null; limit?: number } = {},
): Promise<MonitoringAlertDelivery[]> {
  const params = new URLSearchParams()
  params.set('scope', scope)
  if (options.channelId != null) params.set('channel_id', String(options.channelId))
  params.set('limit', String(options.limit ?? 50))
  return api<MonitoringAlertDelivery[]>(`/monitoring/alert-deliveries?${params.toString()}`)
}

export function getServerMaintenance(serverId: number): Promise<ServerMaintenanceResponse> {
  return api<ServerMaintenanceResponse>(`/monitoring/servers/${serverId}/maintenance`)
}

export function startServerMaintenance(
  serverId: number,
  payload: MaintenanceStartPayload,
): Promise<MonitoringMaintenanceWindow> {
  return api<MonitoringMaintenanceWindow>(`/monitoring/servers/${serverId}/maintenance/start`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function scheduleServerMaintenance(
  serverId: number,
  payload: MaintenanceSchedulePayload,
): Promise<MonitoringMaintenanceWindow> {
  return api<MonitoringMaintenanceWindow>(`/monitoring/servers/${serverId}/maintenance/schedule`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function endServerMaintenance(
  serverId: number,
  restart: boolean,
): Promise<MonitoringMaintenanceWindow> {
  return api<MonitoringMaintenanceWindow>(`/monitoring/servers/${serverId}/maintenance/end`, {
    method: 'POST',
    body: JSON.stringify({ restart }),
  })
}

export function getOperatorMaintenance(): Promise<OperatorMaintenanceOverview> {
  return api<OperatorMaintenanceOverview>('/monitoring/operator/maintenance')
}

export function getPublicMaintenance(): Promise<PublicMaintenanceSnapshot> {
  return api<PublicMaintenanceSnapshot>('/monitoring/maintenance/public')
}

function operatorTargetPath(target: OperatorMaintenanceTarget): string {
  switch (target.scope) {
    case 'server':
      return `/monitoring/operator/maintenance/servers/${target.id}`
    case 'node':
      return `/monitoring/operator/maintenance/nodes/${target.id}`
    case 'component':
      return `/monitoring/operator/maintenance/components/${encodeURIComponent(target.id)}`
    case 'panel':
      return '/monitoring/operator/maintenance/panel'
  }
}

export function startOperatorMaintenance(
  target: OperatorMaintenanceTarget,
  payload: MaintenanceStartPayload,
): Promise<MonitoringMaintenanceWindow> {
  return api<MonitoringMaintenanceWindow>(`${operatorTargetPath(target)}/start`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function scheduleOperatorMaintenance(
  target: OperatorMaintenanceTarget,
  payload: MaintenanceSchedulePayload,
): Promise<MonitoringMaintenanceWindow> {
  return api<MonitoringMaintenanceWindow>(`${operatorTargetPath(target)}/schedule`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function endOperatorMaintenance(
  target: OperatorMaintenanceTarget,
  payload: MaintenanceEndPayload,
): Promise<MonitoringMaintenanceWindow> {
  return api<MonitoringMaintenanceWindow>(`${operatorTargetPath(target)}/end`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function endOperatorMaintenanceWindow(
  windowId: number,
  payload: MaintenanceEndPayload,
): Promise<MonitoringMaintenanceWindow> {
  return api<MonitoringMaintenanceWindow>(`/monitoring/operator/maintenance/windows/${windowId}/end`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export type MonitoringProbeType =
  | 'http'
  | 'tcp'
  | 'udp_mapping'
  | 'process'
  | 'minecraft_status'
  | 'minecraft_query'
  | 'source_query'

export interface MonitoringTarget {
  id: number
  scope: MonitoringScope
  probe_type: MonitoringProbeType
  name: string
  target_key: string | null
  managed: boolean
  user_id: number | null
  server_id: number | null
  status_page_id: number | null
  public_visible: boolean
  target_url: string | null
  target_host: string | null
  target_port: number | null
  check_interval_seconds: number | null
  timeout_seconds: number
  enabled: boolean
  last_checked_at: string | null
  last_status: string | null
  last_latency_ms: number | null
  last_error_code: string | null
  last_success: boolean | null
  alert_failure_threshold: number | null
  alert_recovery_threshold: number | null
  alert_cooldown_seconds: number | null
  created_at: string | null
  updated_at: string | null
}

export interface MonitoringTargetPayload {
  name: string
  probe_type: MonitoringProbeType
  target_url?: string | null
  target_host?: string | null
  target_port?: number | null
  check_interval_seconds?: number | null
  timeout_seconds?: number
  enabled?: boolean
  public_visible?: boolean
}

export function listServerTargets(serverId: number): Promise<MonitoringTarget[]> {
  return api<MonitoringTarget[]>(`/monitoring/servers/${serverId}/targets`)
}

export function createServerTarget(
  serverId: number,
  payload: MonitoringTargetPayload,
): Promise<MonitoringTarget> {
  return api<MonitoringTarget>(`/monitoring/servers/${serverId}/targets`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function updateServerTarget(
  serverId: number,
  targetId: number,
  payload: Partial<MonitoringTargetPayload>,
): Promise<MonitoringTarget> {
  return api<MonitoringTarget>(`/monitoring/servers/${serverId}/targets/${targetId}`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
}

export function deleteServerTarget(serverId: number, targetId: number): Promise<void> {
  return api<void>(`/monitoring/servers/${serverId}/targets/${targetId}`, { method: 'DELETE' })
}

export function listOperatorTargets(): Promise<MonitoringTarget[]> {
  return api<MonitoringTarget[]>('/monitoring/operator/targets')
}

export function createOperatorTarget(payload: MonitoringTargetPayload): Promise<MonitoringTarget> {
  return api<MonitoringTarget>('/monitoring/operator/targets', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function updateOperatorTarget(
  targetId: number,
  payload: Partial<MonitoringTargetPayload>,
): Promise<MonitoringTarget> {
  return api<MonitoringTarget>(`/monitoring/operator/targets/${targetId}`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
}

export function deleteOperatorTarget(targetId: number): Promise<void> {
  return api<void>(`/monitoring/operator/targets/${targetId}`, { method: 'DELETE' })
}

export type MonitoringIncidentStatus = 'investigating' | 'identified' | 'monitoring' | 'resolved'
export type MonitoringIncidentImpact = 'none' | 'minor' | 'major' | 'critical'

export interface MonitoringIncidentUpdate {
  id: number
  status: MonitoringIncidentStatus
  message: string
  created_at: string | null
}

export interface MonitoringIncident {
  id: number
  uuid: string
  scope: MonitoringScope
  status_page_id: number | null
  target_id: number | null
  server_id: number | null
  title: string
  summary: string
  impact: MonitoringIncidentImpact
  status: MonitoringIncidentStatus
  is_automatic: boolean
  started_at: string | null
  resolved_at: string | null
  created_at: string | null
  updated_at: string | null
  updates: MonitoringIncidentUpdate[]
}

export interface MonitoringIncidentCreate {
  scope: MonitoringScope
  title: string
  summary?: string | null
  impact?: MonitoringIncidentImpact
  status?: MonitoringIncidentStatus
}

export function listIncidents(scope: MonitoringScope): Promise<MonitoringIncident[]> {
  return api<MonitoringIncident[]>(`/monitoring/incidents?scope=${scope}`)
}

export function createIncident(payload: MonitoringIncidentCreate): Promise<MonitoringIncident> {
  return api<MonitoringIncident>('/monitoring/incidents', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function addIncidentUpdate(
  incidentId: number,
  payload: { status: MonitoringIncidentStatus; message?: string | null },
): Promise<MonitoringIncident> {
  return api<MonitoringIncident>(`/monitoring/incidents/${incidentId}/updates`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

import { api } from '@/api/client'

export type DomainPurpose =
  | 'ai_project_prod'
  | 'server_connect'
  | 'server_web'
  | 'monitoring_status'

export type DomainTargetType = 'server' | 'ai_project' | 'status_page'

export type DomainAssignmentState = 'pending_dns' | 'active' | 'error' | 'disabled'

export interface DomainAssignment {
  id: number
  domain_id: number
  purpose: DomainPurpose
  hostname: string
  label: string | null
  target_type: DomainTargetType
  target_id: string
  state: DomainAssignmentState
  last_checked_at: string | null
  last_error: string | null
  provider_zone_id: string | null
  provider_record_ids: Record<string, string> | null
  created_at: string | null
  updated_at: string | null
}

export interface UserDomain {
  id: number
  domain: string
  verified: boolean
  verified_at: string | null
  last_checked_at: string | null
  last_error: string | null
  verify_token: string
  expected_txt_host: string
  expected_txt_value: string
  created_at: string | null
  updated_at: string | null
  assignments: DomainAssignment[]
}

export interface DomainQuota {
  domains_enabled: boolean
  max_domains: number | null
}

export interface DomainQuotaResponse {
  passes_enabled: boolean
  can_manage: boolean
  used_domains: number
  quota: DomainQuota
}

export interface DomainTargets {
  servers: Array<{
    id: number
    name: string
    game_type: string | null
    public_hostname: string | null
  }>
  ai_projects: Array<{ id: string; name: string }>
  status_pages: Array<{
    id: number
    scope: 'customer' | 'operator'
    label: string
    custom_domain_enabled: boolean
  }>
}

export interface DomainVerifyResult {
  verified: boolean
  txt_ok?: boolean
  a_ok?: boolean
  actual_ips?: string[]
  expected_ips?: string[]
  expected_txt_host?: string | null
  expected_txt_value?: string | null
  caddy_applied?: boolean
  caddy_error?: string | null
  error?: string | null
}

export interface DomainAssignmentCreate {
  purpose: DomainPurpose
  target_type: DomainTargetType
  target_id: string
  hostname?: string | null
  label?: string | null
  provider_zone_id?: string | null
}

export const domainsApi = {
  quota: () => api<DomainQuotaResponse>('/domains/quota'),
  list: () => api<UserDomain[]>('/domains'),
  targets: () => api<DomainTargets>('/domains/targets'),
  create: (domain: string) =>
    api<UserDomain>('/domains', {
      method: 'POST',
      body: JSON.stringify({ domain }),
    }),
  verify: (domainId: number) =>
    api<DomainVerifyResult>(`/domains/${domainId}/verify`, { method: 'POST' }),
  remove: (domainId: number) =>
    api<void>(`/domains/${domainId}`, { method: 'DELETE' }),
  createAssignment: (domainId: number, payload: DomainAssignmentCreate) =>
    api<DomainAssignment>(`/domains/${domainId}/assignments`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  verifyAssignment: (domainId: number, assignmentId: number) =>
    api<DomainVerifyResult>(
      `/domains/${domainId}/assignments/${assignmentId}/verify`,
      { method: 'POST' },
    ),
  removeAssignment: (domainId: number, assignmentId: number) =>
    api<void>(`/domains/${domainId}/assignments/${assignmentId}`, {
      method: 'DELETE',
    }),
}

export function domainPurposeLabelKey(purpose: DomainPurpose): string {
  return `domains.purposes.${purpose}`
}

export function domainStateLabelKey(state: DomainAssignmentState): string {
  return `domains.assignmentStates.${state}`
}

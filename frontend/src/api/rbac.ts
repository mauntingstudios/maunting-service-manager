import { api } from './client'
import type {
  MePermissions,
  PermissionCatalog,
  Role,
  RoleCreate,
  RoleUpdate,
  ServerPermissionsResponse,
} from '@/types/permissions'
import type { User } from '@/types'

export interface RoleAiProjectQuota {
  max_projects: number
  max_storage_mb: number
}

export interface RoleResourceQuota {
  max_backups_per_server: number | null
  max_backup_storage_mb: number | null
  max_custom_cosmetics: number | null
}

export interface RoleMonitoringQuota {
  monitoring_min_interval_seconds: number
  monitoring_max_servers: number | null
  monitoring_max_endpoints: number | null
  monitoring_custom_domain_enabled: boolean
  monitoring_uptime_history_days: number
  monitoring_discord_alerts_enabled: boolean
}

export interface RoleDomainQuota {
  domains_enabled: boolean
  max_domains: number | null
}

export interface RoleDocsQuota {
  docs_storage_mb: number | null
}

export interface RoleFrontendQuota {
  max_cpu_cores: number
  max_memory_mb: number
  build_timeout_seconds: number
  max_concurrent_builds: number
  max_previews_per_server: number
}

export const rbacApi = {
  catalog: () => api<PermissionCatalog>('/permissions/catalog'),
  me: () => api<MePermissions>('/permissions/me'),

  listRoles: () => api<Role[]>('/roles'),
  getRole: (id: number) => api<Role>(`/roles/${id}`),
  createRole: (body: RoleCreate) =>
    api<Role>('/roles', { method: 'POST', body: JSON.stringify(body) }),
  updateRole: (id: number, body: RoleUpdate) =>
    api<Role>(`/roles/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  deleteRole: (id: number) =>
    api<void>(`/roles/${id}`, { method: 'DELETE' }),
  getRoleAiProjectQuota: (id: number) =>
    api<RoleAiProjectQuota>(`/roles/${id}/ai-project-quota`),
  setRoleAiProjectQuota: (id: number, body: RoleAiProjectQuota) =>
    api<RoleAiProjectQuota>(`/roles/${id}/ai-project-quota`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  getRoleResourceQuota: (id: number) =>
    api<RoleResourceQuota>(`/roles/${id}/resource-quota`),
  setRoleResourceQuota: (id: number, body: RoleResourceQuota) =>
    api<RoleResourceQuota>(`/roles/${id}/resource-quota`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  getRoleMonitoringQuota: (id: number) =>
    api<RoleMonitoringQuota>(`/roles/${id}/monitoring-quota`),
  setRoleMonitoringQuota: (id: number, body: RoleMonitoringQuota) =>
    api<RoleMonitoringQuota>(`/roles/${id}/monitoring-quota`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  getRoleDomainQuota: (id: number) =>
    api<RoleDomainQuota>(`/roles/${id}/domain-quota`),
  setRoleDomainQuota: (id: number, body: RoleDomainQuota) =>
    api<RoleDomainQuota>(`/roles/${id}/domain-quota`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  getRoleDocsQuota: (id: number) =>
    api<RoleDocsQuota>(`/roles/${id}/docs-quota`),
  setRoleDocsQuota: (id: number, body: RoleDocsQuota) =>
    api<RoleDocsQuota>(`/roles/${id}/docs-quota`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  getRoleFrontendQuota: (id: number) =>
    api<RoleFrontendQuota>(`/roles/${id}/frontend-quota`),
  setRoleFrontendQuota: (id: number, body: RoleFrontendQuota) =>
    api<RoleFrontendQuota>(`/roles/${id}/frontend-quota`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),

  assignRole: (userId: number, roleId: number | null) =>
    api<void>(`/admin/users/${userId}/role`, {
      method: 'PATCH',
      body: JSON.stringify({ role_id: roleId }),
    }),

  assignRoles: (userId: number, roleIds: number[]) =>
    api<User>(`/admin/users/${userId}/roles`, {
      method: 'PUT',
      body: JSON.stringify({ role_ids: roleIds }),
    }),

  getServerPermissions: (userId: number, serverId: number) =>
    api<ServerPermissionsResponse>(
      `/admin/users/${userId}/server-permissions/${serverId}`,
    ),
  setServerPermissions: (userId: number, serverId: number, permissions: string[]) =>
    api<ServerPermissionsResponse>(
      `/admin/users/${userId}/server-permissions/${serverId}`,
      { method: 'PUT', body: JSON.stringify({ permissions }) },
    ),
  revokeServerPermissions: (userId: number, serverId: number) =>
    api<void>(`/admin/users/${userId}/server-permissions/${serverId}`, {
      method: 'DELETE',
    }),
  listServerPermissionsForUser: (userId: number) =>
    api<ServerPermissionsResponse[]>(`/admin/users/${userId}/server-permissions`),
}

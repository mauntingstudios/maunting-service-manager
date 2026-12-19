import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { Activity, Eye, Plus, SlidersHorizontal, Shield, Trash2, Pencil, X } from 'lucide-react'
import { api } from '@/api/client'
import type { AiProviderAdmin, AiRoleLimitsResponse } from '@/api/ai/providerTypes'
import {
  rbacApi,
  type RoleAiProjectQuota,
  type RoleDocsQuota,
  type RoleDomainQuota,
  type RoleFrontendQuota,
  type RoleMonitoringQuota,
  type RoleResourceQuota,
} from '@/api/rbac'
import {
  RoleLimitsTabContent,
  RoleMonitoringTabContent,
  type RoleAiLimitsDraft,
  type RoleVaultQuotaDraft,
} from '@/features/roles/RoleLimitsPanels'
import { PassActiveQuotaBanner } from '@/components/passes/PassActiveQuotaBanner'
import { toast } from '@/stores/toastStore'
import { confirm } from '@/stores/confirmStore'
import { useHasPermission } from '@/hooks/useHasPermission'
import { useRolePreviewStore } from '@/stores/rolePreviewStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import type { PermissionCatalog, Role } from '@/types/permissions'
import { PermissionEditor } from '@/features/permissions/PermissionEditor'
import { PANEL_HOME } from '@/lib/panelWege'
import { PageHeader, TabBar, type TabDef } from '@maunting/ui'
import { Button, ColorPicker, IconPicker, Input, Kurzinfo, RoleBadge, renderRoleIcon } from '@maunting/ui'

import { Spinner } from '@maunting/ui'
/**
 * Erlaubte Rollennamen — dieselbe Sprache wie `backend/schemas/role.py`.
 *
 * Der Bindestrich ist hier **maskiert**, im Backend steht er unmaskiert
 * (`^[a-zA-Z0-9_-]+$`). Beide beschreiben dieselbe Menge; der Unterschied ist
 * nur die Schreibweise, die der jeweilige Regex-Dialekt verlangt.
 *
 * Chrome uebersetzt das `pattern`-Attribut mit dem `v`-Flag, und dort ist ein
 * unmaskierter Bindestrich in einer Zeichenklasse reserviert. Die Folge war
 * kein stiller Fehler, sondern ein harter, gemeldet am 18.08.2026:
 *
 *   Pattern attribute value ^[a-zA-Z0-9_-]+$ is not a valid regular
 *   expression: Invalid character in character class
 *
 * Ein `pattern`, das der Browser nicht uebersetzen kann, wird nicht
 * grosszuegig ausgelegt — es faellt ganz aus. Die Maske nahm damit Namen an,
 * die das Backend danach mit 422 abwies, und der Betreiber sah nur, dass
 * Speichern nicht geht.
 *
 * Als Konstante und nicht als Literal im Attribut: `Roles.test.tsx` prueft
 * damit beide Richtungen — dass der Browser den Ausdruck uebersetzen kann und
 * dass er dieselben Namen annimmt wie das Backend.
 */
export const ROLLENNAME_MUSTER = '^[a-zA-Z0-9_\\-]+$'

type RoleFormTab = 'general' | 'limits' | 'monitoring'

const DEFAULT_AI_PROJECT_QUOTA: RoleAiProjectQuota = { max_projects: 3, max_storage_mb: 256 }
const DEFAULT_RESOURCE_QUOTA: RoleResourceQuota = {
  max_backups_per_server: null,
  max_backup_storage_mb: null,
  max_custom_cosmetics: null,
}
const DEFAULT_MONITORING_QUOTA: RoleMonitoringQuota = {
  monitoring_min_interval_seconds: 300,
  monitoring_max_servers: null,
  monitoring_max_endpoints: null,
  monitoring_custom_domain_enabled: false,
  monitoring_uptime_history_days: 7,
  monitoring_discord_alerts_enabled: false,
}
const DEFAULT_DOMAIN_QUOTA: RoleDomainQuota = { domains_enabled: true, max_domains: null }
const DEFAULT_DOCS_QUOTA: RoleDocsQuota = { docs_storage_mb: null }
const DEFAULT_FRONTEND_QUOTA: RoleFrontendQuota = {
  max_cpu_cores: 2,
  max_memory_mb: 2048,
  build_timeout_seconds: 900,
  max_concurrent_builds: 1,
  max_previews_per_server: 5,
}
const EMPTY_AI_LIMITS: RoleAiLimitsDraft = {
  loaded: false,
  canEdit: false,
  five_hour_token_limit: null,
  daily_token_limit: null,
  weekly_token_limit: null,
  monthly_token_limit: null,
  monthly_realtime_minutes_limit: null,
  monthly_dictation_minutes_limit: null,
  max_reasoning_effort: null,
  max_memory_entries: null,
  max_attachment_storage_mb: null,
  max_context_tokens: null,
  allow_all_models: true,
  router_only: false,
  soft_cap_downgrade: false,
  model_access: [],
}
const EMPTY_VAULT_QUOTA: RoleVaultQuotaDraft = {
  loaded: false,
  canEdit: false,
  quotaBytes: null,
  exakt: false,
}

interface RoleQuotaSubmitBundle {
  aiProjectQuota?: RoleAiProjectQuota
  resourceQuota?: RoleResourceQuota
  monitoringQuota?: RoleMonitoringQuota
  domainQuota?: RoleDomainQuota
  docsQuota?: RoleDocsQuota
  frontendQuota?: RoleFrontendQuota
  aiLimits?: RoleAiLimitsDraft
  vaultQuota?: RoleVaultQuotaDraft
}

interface RoleFormProps {
  catalog: PermissionCatalog
  initial: Role | null
  onSubmit: (
    name: string,
    description: string | null,
    permissions: string[],
    color?: string,
    icon?: string | null,
    aiProjectQuota?: RoleAiProjectQuota,
    resourceQuota?: RoleResourceQuota,
    monitoringQuota?: RoleMonitoringQuota,
    domainQuota?: RoleDomainQuota,
    extraQuotas?: Omit<RoleQuotaSubmitBundle, 'aiProjectQuota' | 'resourceQuota' | 'monitoringQuota' | 'domainQuota'>,
  ) => Promise<void>
  onCancel: () => void
}

interface TresorSpeicherRow {
  role_id: number
  quota_bytes: number | null
}

const ROLE_FORM_TABS: TabDef<RoleFormTab>[] = [
  { id: 'general', labelKey: 'roles.tabs.general', icon: Shield },
  { id: 'limits', labelKey: 'roles.tabs.limits', icon: SlidersHorizontal },
  { id: 'monitoring', labelKey: 'roles.tabs.monitoring', icon: Activity },
]

function RoleForm({ catalog, initial, onSubmit, onCancel }: RoleFormProps) {
  const { t } = useTranslation()
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const canReadSettings = useHasPermission('panel.settings.read')
  const canWriteSettings = useHasPermission('panel.settings.write')
  const isAdminRole = Boolean(initial?.is_system && initial?.name === 'admin')
  const [activeTab, setActiveTab] = useState<RoleFormTab>('general')
  const [name, setName] = useState(initial?.name ?? '')
  const [description, setDescription] = useState(initial?.description ?? '')
  const [color, setColor] = useState(initial?.color || '#3b82f6')
  const [icon, setIcon] = useState<string | null>(initial?.icon || null)
  const [selected, setSelected] = useState<Set<string>>(
    new Set(initial?.permissions ?? []),
  )
  const [aiProjectQuota, setAiProjectQuota] = useState<RoleAiProjectQuota>(DEFAULT_AI_PROJECT_QUOTA)
  const [resourceQuota, setResourceQuota] = useState<RoleResourceQuota>(DEFAULT_RESOURCE_QUOTA)
  const [monitoringQuota, setMonitoringQuota] = useState<RoleMonitoringQuota>(DEFAULT_MONITORING_QUOTA)
  const [domainQuota, setDomainQuota] = useState<RoleDomainQuota>(DEFAULT_DOMAIN_QUOTA)
  const [docsQuota, setDocsQuota] = useState<RoleDocsQuota>(DEFAULT_DOCS_QUOTA)
  const [frontendQuota, setFrontendQuota] = useState<RoleFrontendQuota>(DEFAULT_FRONTEND_QUOTA)
  const [aiLimits, setAiLimits] = useState<RoleAiLimitsDraft>(EMPTY_AI_LIMITS)
  const [aiProviders, setAiProviders] = useState<AiProviderAdmin[]>([])
  const [vaultQuota, setVaultQuota] = useState<RoleVaultQuotaDraft>(EMPTY_VAULT_QUOTA)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    setActiveTab('general')
    if (!initial?.id) {
      setAiProjectQuota(DEFAULT_AI_PROJECT_QUOTA)
      setResourceQuota(DEFAULT_RESOURCE_QUOTA)
      setMonitoringQuota(DEFAULT_MONITORING_QUOTA)
      setDomainQuota(DEFAULT_DOMAIN_QUOTA)
      setDocsQuota(DEFAULT_DOCS_QUOTA)
      setFrontendQuota(DEFAULT_FRONTEND_QUOTA)
      setAiLimits(EMPTY_AI_LIMITS)
      setVaultQuota(EMPTY_VAULT_QUOTA)
      setAiProviders([])
      return
    }
    if (passesEnabled) return
    let active = true
    const roleId = initial.id
    Promise.all([
      rbacApi.getRoleAiProjectQuota(roleId),
      rbacApi.getRoleResourceQuota(roleId),
      rbacApi.getRoleMonitoringQuota(roleId),
      rbacApi.getRoleDomainQuota(roleId),
      rbacApi.getRoleDocsQuota ? rbacApi.getRoleDocsQuota(roleId) : Promise.resolve(DEFAULT_DOCS_QUOTA),
      rbacApi.getRoleFrontendQuota ? rbacApi.getRoleFrontendQuota(roleId) : Promise.resolve(DEFAULT_FRONTEND_QUOTA),
    ])
      .then(([q, rq, mq, dq, docq, feq]) => {
        if (!active) return
        setAiProjectQuota(q)
        setResourceQuota(rq)
        setMonitoringQuota(mq)
        setDomainQuota(dq)
        setDocsQuota(docq ?? DEFAULT_DOCS_QUOTA)
        setFrontendQuota(feq ?? DEFAULT_FRONTEND_QUOTA)
      })
      .catch((err: unknown) => {
        if (!active) return
        void err
      })

    if (canReadSettings) {
      Promise.all([
        api<AiRoleLimitsResponse[]>('/ai/settings/role-limits'),
        api<AiProviderAdmin[]>('/ai/settings/providers'),
        api<TresorSpeicherRow[]>('/settings/tresor-speicher'),
      ])
        .then(([limitRows, providers, vaultRows]) => {
          if (!active) return
          setAiProviders(Array.isArray(providers) ? providers : [])
          const hit = Array.isArray(limitRows) ? limitRows.find((r) => r.role_id === roleId) : undefined
          setAiLimits({
            loaded: true,
            canEdit: canWriteSettings,
            five_hour_token_limit: hit?.five_hour_token_limit ?? null,
            daily_token_limit: hit?.daily_token_limit ?? null,
            weekly_token_limit: hit?.weekly_token_limit ?? null,
            monthly_token_limit: hit?.monthly_token_limit ?? null,
            monthly_realtime_minutes_limit: hit?.monthly_realtime_minutes_limit ?? null,
            monthly_dictation_minutes_limit: hit?.monthly_dictation_minutes_limit ?? null,
            max_reasoning_effort: hit?.max_reasoning_effort ?? null,
            max_memory_entries: hit?.max_memory_entries ?? null,
            max_attachment_storage_mb: hit?.max_attachment_storage_mb ?? null,
            max_context_tokens: hit?.max_context_tokens ?? null,
            allow_all_models: hit?.allow_all_models ?? true,
            router_only: hit?.router_only ?? false,
            soft_cap_downgrade: hit?.soft_cap_downgrade ?? false,
            model_access: hit?.model_access ?? [],
          })
          const vHit = Array.isArray(vaultRows) ? vaultRows.find((r) => r.role_id === roleId) : undefined
          const bytes = vHit?.quota_bytes ?? null
          setVaultQuota({
            loaded: true,
            canEdit: canWriteSettings,
            quotaBytes: bytes,
            exakt: bytes != null && bytes % (1024 ** 3) !== 0,
          })
        })
        .catch(() => {
          if (!active) return
          setAiLimits(EMPTY_AI_LIMITS)
          setVaultQuota(EMPTY_VAULT_QUOTA)
        })
    } else {
      setAiLimits(EMPTY_AI_LIMITS)
      setVaultQuota(EMPTY_VAULT_QUOTA)
    }
    return () => {
      active = false
    }
  }, [initial?.id, passesEnabled, canReadSettings, canWriteSettings])

  const allPerms = useMemo(() => [
    ...catalog.global_permissions,
    ...catalog.server_permissions,
  ], [catalog])

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setSaving(true)
    try {
      await onSubmit(
        name.trim(),
        description.trim() || null,
        Array.from(selected).sort(),
        color,
        icon || null,
        passesEnabled ? undefined : aiProjectQuota,
        passesEnabled ? undefined : resourceQuota,
        passesEnabled ? undefined : monitoringQuota,
        passesEnabled ? undefined : domainQuota,
        passesEnabled
          ? undefined
          : {
              docsQuota,
              frontendQuota,
              aiLimits: aiLimits.loaded && aiLimits.canEdit ? aiLimits : undefined,
              vaultQuota: vaultQuota.loaded && vaultQuota.canEdit && !vaultQuota.exakt ? vaultQuota : undefined,
            },
      )
    } finally {
      setSaving(false)
    }
  }

  return (
    <form onSubmit={handleSubmit} className="min-w-0 rounded-2xl border border-outline-variant/35 bg-surface-container/60 p-4 sm:p-6 shadow-sm space-y-5">
      <div className="flex items-center justify-between gap-2 border-b border-outline-variant/20 pb-3">
        <div className="flex min-w-0 items-center gap-3">
          <div
            className="grid h-9 w-9 shrink-0 place-items-center rounded-xl text-white shadow-sm"
            style={{ backgroundColor: color }}
          >
            {renderRoleIcon(icon, 'h-4 w-4 text-white')}
          </div>
          <div className="min-w-0">
            <h3 className="truncate font-headline text-body-md font-bold text-primary">
              {initial ? `${t('common.edit')}: ${initial.name}` : t('roles.create')}
            </h3>
            <p className="truncate text-xs text-on-surface-variant">
              {t('roles.subtitle')}
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={onCancel}
          className="shrink-0 p-1.5 rounded-lg text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors"
          aria-label={t('common.close')}
        >
          <X className="w-4 h-4" />
        </button>
      </div>

      {isAdminRole && (
        <div className="msm-alert-warning text-sm">{t('roles.adminLocked')}</div>
      )}

      <TabBar
        tabs={ROLE_FORM_TABS}
        active={activeTab}
        onChange={setActiveTab}
        ariaLabel={t('roles.tabs.ariaLabel')}
        embedded
        einzeilig
      />

      {activeTab === 'general' && (
        <div className="min-w-0 space-y-5">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <Input
              label={t('common.name')}
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={t('roles.namePlaceholder')}
              disabled={!!initial?.is_system}
              required
              minLength={2}
              maxLength={64}
              pattern={ROLLENNAME_MUSTER}
            />
            <div>
              <label className="block font-label-md text-label-md text-on-surface-variant mb-1.5 uppercase tracking-wider">
                Farbe
              </label>
              <ColorPicker
                value={color}
                onChange={setColor}
                disabled={saving}
              />
            </div>
          </div>

          <div>
            <label className="block font-label-md text-label-md text-on-surface-variant mb-1.5 uppercase tracking-wider">
              Rollen-Icon
            </label>
            <IconPicker
              value={icon}
              onChange={setIcon}
              disabled={saving}
            />
          </div>

          <Input
            label={t('common.description')}
            type="text"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder={t('roles.descriptionPlaceholder')}
            maxLength={255}
          />

          <div className="space-y-2">
            <span className="block font-label-md text-label-md text-on-surface-variant uppercase tracking-wider">
              {t('roles.permissions')} ({selected.size})
            </span>
            <PermissionEditor
              permissions={allPerms}
              selected={selected}
              onChange={setSelected}
              disabled={isAdminRole}
            />
          </div>
        </div>
      )}

      {activeTab === 'limits' && (
        passesEnabled ? (
          <PassActiveQuotaBanner scope="roles" />
        ) : (
          <RoleLimitsTabContent
            disabled={saving || isAdminRole}
            aiProjectQuota={aiProjectQuota}
            onChangeAiProjectQuota={setAiProjectQuota}
            aiLimits={aiLimits}
            onChangeAiLimits={setAiLimits}
            aiProviders={aiProviders.map((p) => ({
              id: p.id,
              name: p.name,
              provider_kind: p.provider_kind,
              default_model: p.default_model,
              enabled_models: p.enabled_models,
              allow_all_models: p.allow_all_models,
            }))}
            roleName={name || initial?.name || ''}
            vaultQuota={vaultQuota}
            onChangeVaultQuota={setVaultQuota}
            resourceQuota={resourceQuota}
            onChangeResourceQuota={setResourceQuota}
            docsQuota={docsQuota}
            onChangeDocsQuota={setDocsQuota}
            domainQuota={domainQuota}
            onChangeDomainQuota={setDomainQuota}
            frontendQuota={frontendQuota}
            onChangeFrontendQuota={setFrontendQuota}
          />
        )
      )}

      {activeTab === 'monitoring' && (
        passesEnabled ? (
          <PassActiveQuotaBanner scope="roles" />
        ) : (
          <RoleMonitoringTabContent
            disabled={saving || isAdminRole}
            monitoringQuota={monitoringQuota}
            onChangeMonitoringQuota={setMonitoringQuota}
          />
        )
      )}

      <div className="flex flex-wrap gap-3 pt-2">
        <Button variant="secondary" type="button" onClick={onCancel}>
          {t('common.cancel')}
        </Button>
        <Button
          type="submit"
          disabled={saving || isAdminRole}
          className="disabled:opacity-50"
        >
          {saving ? t('common.loading') : t('common.save')}
        </Button>
      </div>
    </form>
  )
}

export function Roles() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const canManage = useHasPermission('roles.manage')
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const startPanelRolePreview = useRolePreviewStore((s) => s.startPanelRolePreview)
  const [catalog, setCatalog] = useState<PermissionCatalog | null>(null)
  const [roles, setRoles] = useState<Role[]>([])
  const [loading, setLoading] = useState(true)
  const [editing, setEditing] = useState<Role | null>(null)
  const [creating, setCreating] = useState(false)

  const refresh = async () => {
    try {
      const [cat, list] = await Promise.all([rbacApi.catalog(), rbacApi.listRoles()])
      setCatalog(cat)
      setRoles(list)
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : String(err))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void refresh()
  }, [])

  const saveExtraQuotas = async (
    roleId: number,
    extraQuotas?: Omit<RoleQuotaSubmitBundle, 'aiProjectQuota' | 'resourceQuota' | 'monitoringQuota' | 'domainQuota'>,
  ) => {
    if (!extraQuotas) return
    if (extraQuotas.docsQuota && rbacApi.setRoleDocsQuota) {
      await rbacApi.setRoleDocsQuota(roleId, extraQuotas.docsQuota)
    }
    if (extraQuotas.frontendQuota && rbacApi.setRoleFrontendQuota) {
      await rbacApi.setRoleFrontendQuota(roleId, extraQuotas.frontendQuota)
    }
    if (extraQuotas.aiLimits) {
      const { loaded: _l, canEdit: _c, ...payload } = extraQuotas.aiLimits
      await api(`/ai/settings/role-limits/${roleId}`, {
        method: 'PUT',
        body: JSON.stringify(payload),
      })
      window.dispatchEvent(new CustomEvent('msm:ai-context-settings-changed'))
    }
    if (extraQuotas.vaultQuota) {
      await api(`/settings/tresor-speicher/${roleId}`, {
        method: 'PUT',
        body: JSON.stringify({ quota_bytes: extraQuotas.vaultQuota.quotaBytes }),
      })
    }
  }

  const handleCreate = async (
    name: string,
    description: string | null,
    permissions: string[],
    color?: string,
    icon?: string | null,
    aiProjectQuota?: RoleAiProjectQuota,
    resourceQuota?: RoleResourceQuota,
    monitoringQuota?: RoleMonitoringQuota,
    domainQuota?: RoleDomainQuota,
    extraQuotas?: Omit<RoleQuotaSubmitBundle, 'aiProjectQuota' | 'resourceQuota' | 'monitoringQuota' | 'domainQuota'>,
  ) => {
    try {
      const created = await rbacApi.createRole({ name, description, permissions, color, icon })
      if (!passesEnabled) {
        if (aiProjectQuota) await rbacApi.setRoleAiProjectQuota(created.id, aiProjectQuota)
        if (resourceQuota) await rbacApi.setRoleResourceQuota(created.id, resourceQuota)
        if (monitoringQuota) await rbacApi.setRoleMonitoringQuota(created.id, monitoringQuota)
        if (domainQuota) await rbacApi.setRoleDomainQuota(created.id, domainQuota)
        await saveExtraQuotas(created.id, extraQuotas)
      }
      toast.success(t('roles.created'))
      setCreating(false)
      await refresh()
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : String(err))
    }
  }

  const handleUpdate = async (
    role: Role,
    name: string,
    description: string | null,
    permissions: string[],
    color?: string,
    icon?: string | null,
    aiProjectQuota?: RoleAiProjectQuota,
    resourceQuota?: RoleResourceQuota,
    monitoringQuota?: RoleMonitoringQuota,
    domainQuota?: RoleDomainQuota,
    extraQuotas?: Omit<RoleQuotaSubmitBundle, 'aiProjectQuota' | 'resourceQuota' | 'monitoringQuota' | 'domainQuota'>,
  ) => {
    try {
      await rbacApi.updateRole(role.id, {
        name: role.is_system ? null : name,
        description,
        permissions,
        color,
        icon,
      })
      if (!passesEnabled && !(role.is_system && role.name === 'admin')) {
        if (aiProjectQuota) await rbacApi.setRoleAiProjectQuota(role.id, aiProjectQuota)
        if (resourceQuota) await rbacApi.setRoleResourceQuota(role.id, resourceQuota)
        if (monitoringQuota) await rbacApi.setRoleMonitoringQuota(role.id, monitoringQuota)
        if (domainQuota) await rbacApi.setRoleDomainQuota(role.id, domainQuota)
        await saveExtraQuotas(role.id, extraQuotas)
      }
      toast.success(t('roles.updated'))
      setEditing(null)
      await refresh()
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : String(err))
    }
  }

  const handleDelete = async (role: Role) => {
    if (!(await confirm({ message: t('roles.confirmDelete'), danger: true, confirmText: t('common.delete') }))) return
    try {
      await rbacApi.deleteRole(role.id)
      toast.success(t('roles.deleted'))
      await refresh()
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : String(err))
    }
  }

  const sortedRoles = useMemo(
    () => [...roles].sort((a, b) => Number(b.is_system) - Number(a.is_system) || a.name.localeCompare(b.name)),
    [roles],
  )

  const handlePreviewRole = (role: Role) => {
    const displayName = role.is_system
      ? t(`roles.systemNames.${role.name}`, { defaultValue: role.name })
      : role.name
    startPanelRolePreview(role, '/roles')
    toast.success(t('rolePreview.started', { name: displayName }))
    navigate(PANEL_HOME)
  }

  if (loading) {
    return (
      <div className="flex items-center justify-center h-64">
        <Spinner size="lg" className="text-primary" />
      </div>
    )
  }

  if (!catalog) {
    return null
  }

  return (
    <div className="msm-page">
      <PageHeader eyebrow={t('pageContext.administration')} title={t('roles.title')} description={t('roles.subtitle')} status={<span className="msm-badge-info">{roles.length} {t('roles.title')}</span>} actions={canManage ? (
          <Button
            onClick={() => {
              setEditing(null)
              setCreating(true)
            }}
            className="min-h-11 inline-flex items-center gap-2"
          >
            <Plus className="w-4 h-4" />
            {t('roles.create')}
          </Button>) : undefined} />

      {creating && (
        <RoleForm
          catalog={catalog}
          initial={null}
          onSubmit={handleCreate}
          onCancel={() => setCreating(false)}
        />
      )}

      <div className="rounded-2xl border border-outline-variant/35 bg-surface-container-high/55 shadow-sm backdrop-blur-xl overflow-hidden">
        <table className="w-full">
          <thead>
            <tr className="border-b border-outline-variant/50">
              <th className="text-left font-label-md text-label-md text-on-surface-variant p-4 uppercase tracking-wider">
                {t('common.name')}
              </th>
              <th className="text-left font-label-md text-label-md text-on-surface-variant p-4 uppercase tracking-wider">
                {t('common.description')}
              </th>
              <th className="text-left font-label-md text-label-md text-on-surface-variant p-4 uppercase tracking-wider">
                {t('roles.permissions')}
              </th>
              <th className="text-right font-label-md text-label-md text-on-surface-variant p-4 uppercase tracking-wider">
                {t('users.actions')}
              </th>
            </tr>
          </thead>
          <tbody>
            {sortedRoles.length === 0 ? (
              <tr>
                <td colSpan={4} className="p-8 text-center text-sm text-on-surface-variant font-body-md">
                  {t('roles.noRoles', { defaultValue: 'Keine Rollen vorhanden.' })}
                </td>
              </tr>
            ) : (
              sortedRoles.map((role) => {
              const displayName = role.is_system
                ? t(`roles.systemNames.${role.name}`, { defaultValue: role.name })
                : role.name
              return (
              <tr key={role.id} className="border-b border-outline-variant/30 hover:bg-surface-container-high/50 transition-colors">
                <td className="p-4">
                  <div className="flex items-center gap-2">
                    <Kurzinfo text={t('rolePreview.previewAction')} seite="anfang">
                      <button
                        type="button"
                        onClick={() => handlePreviewRole(role)}
                        className="group inline-flex items-center gap-1.5 rounded-full focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
                        aria-label={`${t('rolePreview.previewAction')}: ${displayName}`}
                      >
                        <RoleBadge
                          name={displayName}
                          color={role.color}
                          icon={role.icon}
                          size="sm"
                        />
                        <Eye className="h-3.5 w-3.5 text-on-surface-variant opacity-0 group-hover:opacity-100 group-focus-visible:opacity-100 transition-opacity" aria-hidden="true" />
                      </button>
                    </Kurzinfo>
                    {role.is_system ? (
                      <span className="text-xs px-1.5 py-0.5 rounded bg-status-warning/10 text-status-warning border border-status-warning/30">
                        {t('roles.system')}
                      </span>
                    ) : (
                      <span className="text-xs px-1.5 py-0.5 rounded bg-primary/10 text-primary border border-primary/30">
                        {t('roles.custom')}
                      </span>
                    )}
                  </div>
                </td>
                <td className="p-4 text-on-surface-variant font-body-md text-sm">
                  {role.description || '—'}
                </td>
                <td className="p-4 font-mono-sm text-mono-sm text-on-surface-variant">
                  {role.permissions.length}
                </td>
                <td className="p-4 text-right space-x-3">
                  <Kurzinfo text={t('rolePreview.previewAction')} seite="ende">
                    <button
                      type="button"
                      onClick={() => handlePreviewRole(role)}
                      className="text-secondary hover:text-secondary/80 transition-colors inline-flex items-center"
                      aria-label={`${t('rolePreview.previewAction')} (${displayName})`}
                    >
                      <Eye className="w-4 h-4" />
                    </button>
                  </Kurzinfo>
                  {canManage && (
                    <Kurzinfo text={t('common.edit')} seite="ende">
                      <button
                        type="button"
                        onClick={() => {
                          setCreating(false)
                          setEditing(role)
                        }}
                        className="text-primary hover:text-primary/80 transition-colors inline-flex items-center"
                        aria-label={t('common.edit')}
                      >
                        <Pencil className="w-4 h-4" />
                      </button>
                    </Kurzinfo>
                  )}
                  {canManage && !role.is_system && (
                    <Kurzinfo text={t('common.delete')} seite="ende">
                      <button
                        type="button"
                        onClick={() => handleDelete(role)}
                        className="text-status-destructive hover:text-status-destructive/80 transition-colors inline-flex items-center"
                        aria-label={t('common.delete')}
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    </Kurzinfo>
                  )}
                </td>
              </tr>
              )
            })
          )}
          </tbody>
        </table>
      </div>

      {editing && (
        <RoleForm
          key={editing.id}
          catalog={catalog}
          initial={editing}
          onSubmit={(n, d, p, c, i, q, rq, mq, dq, extra) => handleUpdate(editing, n, d, p, c, i, q, rq, mq, dq, extra)}
          onCancel={() => setEditing(null)}
        />
      )}
    </div>
  )
}

import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { Eye, Plus, Trash2, Pencil, X } from 'lucide-react'
import { rbacApi, type RoleAiProjectQuota, type RoleDomainQuota, type RoleMonitoringQuota, type RoleResourceQuota } from '@/api/rbac'
import { PassActiveQuotaBanner } from '@/components/passes/PassActiveQuotaBanner'
import { toast } from '@/stores/toastStore'
import { confirm } from '@/stores/confirmStore'
import { useHasPermission } from '@/hooks/useHasPermission'
import { useRolePreviewStore } from '@/stores/rolePreviewStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import type { PermissionCatalog, Role } from '@/types/permissions'
import { PermissionEditor } from '@/features/permissions/PermissionEditor'
import { PANEL_HOME } from '@/lib/panelWege'
import { PageHeader } from '@maunting/ui'
import { Button, ColorPicker, IconPicker, Input, Kurzinfo, RoleBadge, Switch, renderRoleIcon } from '@maunting/ui'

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
  ) => Promise<void>
  onCancel: () => void
}

function RoleForm({ catalog, initial, onSubmit, onCancel }: RoleFormProps) {
  const { t } = useTranslation()
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const isAdminRole = initial?.is_system && initial?.name === 'admin'
  const [name, setName] = useState(initial?.name ?? '')
  const [description, setDescription] = useState(initial?.description ?? '')
  const [color, setColor] = useState(initial?.color || '#3b82f6')
  const [icon, setIcon] = useState<string | null>(initial?.icon || null)
  const [selected, setSelected] = useState<Set<string>>(
    new Set(initial?.permissions ?? []),
  )
  const [maxProjects, setMaxProjects] = useState<number>(3)
  const [maxStorageMb, setMaxStorageMb] = useState<number>(256)
  const [maxBackupsPerServer, setMaxBackupsPerServer] = useState<string>('')
  const [maxBackupStorageMb, setMaxBackupStorageMb] = useState<string>('')
  const [maxCustomCosmetics, setMaxCustomCosmetics] = useState<string>('')
  const [monitoringMinInterval, setMonitoringMinInterval] = useState('300')
  const [monitoringMaxServers, setMonitoringMaxServers] = useState('')
  const [monitoringMaxEndpoints, setMonitoringMaxEndpoints] = useState('')
  const [monitoringCustomDomain, setMonitoringCustomDomain] = useState(false)
  const [monitoringUptimeDays, setMonitoringUptimeDays] = useState('7')
  const [monitoringDiscordAlerts, setMonitoringDiscordAlerts] = useState(false)
  const [domainsEnabled, setDomainsEnabled] = useState(true)
  const [maxDomains, setMaxDomains] = useState('')
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!initial?.id) {
      setMaxProjects(3)
      setMaxStorageMb(256)
      setMaxBackupsPerServer('')
      setMaxBackupStorageMb('')
      setMaxCustomCosmetics('')
      setMonitoringMinInterval('300')
      setMonitoringMaxServers('')
      setMonitoringMaxEndpoints('')
      setMonitoringCustomDomain(false)
      setMonitoringUptimeDays('7')
      setMonitoringDiscordAlerts(false)
      setDomainsEnabled(true)
      setMaxDomains('')
      return
    }
    if (passesEnabled) return
    let active = true
    Promise.all([
      rbacApi.getRoleAiProjectQuota(initial.id),
      rbacApi.getRoleResourceQuota(initial.id),
      rbacApi.getRoleMonitoringQuota(initial.id),
      rbacApi.getRoleDomainQuota(initial.id),
    ])
      .then(([q, rq, mq, dq]) => {
        if (!active) return
        setMaxProjects(q.max_projects)
        setMaxStorageMb(q.max_storage_mb)
        setMaxBackupsPerServer(rq.max_backups_per_server != null ? String(rq.max_backups_per_server) : '')
        setMaxBackupStorageMb(rq.max_backup_storage_mb != null ? String(rq.max_backup_storage_mb) : '')
        setMaxCustomCosmetics(rq.max_custom_cosmetics != null ? String(rq.max_custom_cosmetics) : '')
        setMonitoringMinInterval(String(mq.monitoring_min_interval_seconds))
        setMonitoringMaxServers(
          mq.monitoring_max_servers != null ? String(mq.monitoring_max_servers) : '',
        )
        setMonitoringMaxEndpoints(
          mq.monitoring_max_endpoints != null ? String(mq.monitoring_max_endpoints) : '',
        )
        setMonitoringCustomDomain(Boolean(mq.monitoring_custom_domain_enabled))
        setMonitoringUptimeDays(String(mq.monitoring_uptime_history_days))
        setMonitoringDiscordAlerts(Boolean(mq.monitoring_discord_alerts_enabled))
        setDomainsEnabled(Boolean(dq.domains_enabled))
        setMaxDomains(dq.max_domains != null ? String(dq.max_domains) : '')
      })
      .catch((err: unknown) => {
        if (!active) return
        void err
      })
    return () => {
      active = false
    }
  }, [initial?.id, passesEnabled])

  const allPerms = useMemo(() => [
    ...catalog.global_permissions,
    ...catalog.server_permissions,
  ], [catalog])

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    const parseOptionalInt = (raw: string): number | null => {
      const trimmed = raw.trim()
      if (!trimmed) return null
      const parsed = Number(trimmed)
      return Number.isFinite(parsed) ? Math.max(0, Math.floor(parsed)) : null
    }
    const parseLimit = (raw: string): number | null => {
      const parsed = parseOptionalInt(raw)
      return parsed == null ? null : Math.min(10000, parsed)
    }
    const parseRequired = (raw: string, fallback: number, max: number): number => {
      const parsed = parseOptionalInt(raw)
      return parsed == null ? fallback : Math.min(max, Math.max(1, parsed))
    }
    setSaving(true)
    try {
      await onSubmit(
        name.trim(),
        description.trim() || null,
        Array.from(selected).sort(),
        color,
        icon || null,
        passesEnabled ? undefined : { max_projects: maxProjects, max_storage_mb: maxStorageMb },
        passesEnabled
          ? undefined
          : {
              max_backups_per_server: parseOptionalInt(maxBackupsPerServer),
              max_backup_storage_mb: parseOptionalInt(maxBackupStorageMb),
              max_custom_cosmetics: parseOptionalInt(maxCustomCosmetics),
            },
        passesEnabled
          ? undefined
          : {
              monitoring_min_interval_seconds: parseRequired(monitoringMinInterval, 300, 86400),
              monitoring_max_servers: parseLimit(monitoringMaxServers),
              monitoring_max_endpoints: parseLimit(monitoringMaxEndpoints),
              monitoring_custom_domain_enabled: monitoringCustomDomain,
              monitoring_uptime_history_days: parseRequired(monitoringUptimeDays, 7, 3650),
              monitoring_discord_alerts_enabled: monitoringDiscordAlerts,
            },
        passesEnabled
          ? undefined
          : {
              domains_enabled: domainsEnabled,
              max_domains: parseLimit(maxDomains),
            },
      )
    } finally {
      setSaving(false)
    }
  }

  return (
    <form onSubmit={handleSubmit} className="rounded-2xl border border-outline-variant/35 bg-surface-container/60 p-5 sm:p-6 shadow-sm space-y-6">
      <div className="flex items-center justify-between border-b border-outline-variant/20 pb-3">
        <div className="flex items-center gap-3">
          <div
            className="grid h-9 w-9 place-items-center rounded-xl text-white shadow-sm"
            style={{ backgroundColor: color }}
          >
            {renderRoleIcon(icon, 'h-4 w-4 text-white')}
          </div>
          <div>
            <h3 className="font-headline text-body-md font-bold text-primary">
              {initial ? `${t('common.edit')}: ${initial.name}` : t('roles.create')}
            </h3>
            <p className="text-xs text-on-surface-variant">
              {t('roles.subtitle')}
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={onCancel}
          className="p-1.5 rounded-lg text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors"
          aria-label={t('common.close')}
        >
          <X className="w-4 h-4" />
        </button>
      </div>

      {isAdminRole && (
        <div className="msm-alert-warning text-sm">{t('roles.adminLocked')}</div>
      )}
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

      {passesEnabled ? (
        <PassActiveQuotaBanner scope="roles" />
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 rounded-xl border border-outline-variant/30 bg-surface-container-low/40 p-4">
          <Input
            label={t('roles.aiProjectQuota.maxProjects')}
            type="number"
            min={0}
            max={1000}
            value={String(maxProjects)}
            onChange={(e) => setMaxProjects(Math.max(0, Number(e.target.value) || 0))}
            disabled={saving || isAdminRole}
          />
          <Input
            label={t('roles.aiProjectQuota.maxStorageMb')}
            type="number"
            min={0}
            max={102400}
            value={String(maxStorageMb)}
            onChange={(e) => setMaxStorageMb(Math.max(0, Number(e.target.value) || 0))}
            disabled={saving || isAdminRole}
          />
          <p className="md:col-span-2 text-xs text-on-surface-variant">
            {t('roles.aiProjectQuota.hint')}
          </p>
          <Input
            label={t('roles.resourceQuota.maxBackupsPerServer')}
            type="number"
            min={1}
            max={500}
            value={maxBackupsPerServer}
            placeholder={t('passes.unlimited')}
            onChange={(e) => setMaxBackupsPerServer(e.target.value)}
            disabled={saving || isAdminRole}
          />
          <Input
            label={t('roles.resourceQuota.maxBackupStorageMb')}
            type="number"
            min={0}
            max={100000000}
            value={maxBackupStorageMb}
            placeholder={t('passes.unlimited')}
            onChange={(e) => setMaxBackupStorageMb(e.target.value)}
            disabled={saving || isAdminRole}
          />
          <Input
            label={t('roles.resourceQuota.maxCustomCosmetics')}
            type="number"
            min={0}
            max={500}
            value={maxCustomCosmetics}
            placeholder={t('passes.unlimited')}
            onChange={(e) => setMaxCustomCosmetics(e.target.value)}
            disabled={saving || isAdminRole}
          />
          <p className="md:col-span-2 text-xs text-on-surface-variant">
            {t('roles.resourceQuota.hint')}
          </p>
          <div className="md:col-span-2 space-y-1 border-t border-outline-variant/20 pt-4">
            <p className="font-headline text-body-md font-semibold text-primary">
              {t('roles.monitoringQuota.section')}
            </p>
            <p className="text-xs text-on-surface-variant">{t('roles.monitoringQuota.hint')}</p>
          </div>
          <Input
            label={t('roles.monitoringQuota.minInterval')}
            type="number"
            min={1}
            max={86400}
            value={monitoringMinInterval}
            onChange={(e) => setMonitoringMinInterval(e.target.value)}
            disabled={saving || isAdminRole}
          />
          <Input
            label={t('roles.monitoringQuota.uptimeHistoryDays')}
            type="number"
            min={1}
            max={3650}
            value={monitoringUptimeDays}
            onChange={(e) => setMonitoringUptimeDays(e.target.value)}
            disabled={saving || isAdminRole}
          />
          <Input
            label={t('roles.monitoringQuota.maxServers')}
            type="number"
            min={0}
            max={10000}
            value={monitoringMaxServers}
            placeholder={t('passes.unlimited')}
            onChange={(e) => setMonitoringMaxServers(e.target.value)}
            disabled={saving || isAdminRole}
          />
          <Input
            label={t('roles.monitoringQuota.maxEndpoints')}
            type="number"
            min={0}
            max={10000}
            value={monitoringMaxEndpoints}
            placeholder={t('passes.unlimited')}
            onChange={(e) => setMonitoringMaxEndpoints(e.target.value)}
            disabled={saving || isAdminRole}
          />
          <div className="flex items-center justify-between gap-3 rounded-xl border border-outline-variant/30 bg-surface-container-lowest/50 p-3">
            <span className="text-sm font-medium text-on-surface">
              {t('roles.monitoringQuota.customDomain')}
            </span>
            <Switch
              checked={monitoringCustomDomain}
              onCheckedChange={setMonitoringCustomDomain}
              disabled={saving || isAdminRole}
              aria-label={t('roles.monitoringQuota.customDomain')}
            />
          </div>
          <div className="flex items-center justify-between gap-3 rounded-xl border border-outline-variant/30 bg-surface-container-lowest/50 p-3">
            <span className="text-sm font-medium text-on-surface">
              {t('roles.monitoringQuota.discordAlerts')}
            </span>
            <Switch
              checked={monitoringDiscordAlerts}
              onCheckedChange={setMonitoringDiscordAlerts}
              disabled={saving || isAdminRole}
              aria-label={t('roles.monitoringQuota.discordAlerts')}
            />
          </div>
          <div className="md:col-span-2 space-y-1 border-t border-outline-variant/20 pt-4">
            <p className="font-headline text-body-md font-semibold text-primary">
              {t('roles.domainQuota.section')}
            </p>
            <p className="text-xs text-on-surface-variant">{t('roles.domainQuota.hint')}</p>
          </div>
          <Input
            label={t('roles.domainQuota.maxDomains')}
            type="number"
            min={0}
            max={10000}
            value={maxDomains}
            placeholder={t('passes.unlimited')}
            onChange={(e) => setMaxDomains(e.target.value)}
            disabled={saving || isAdminRole}
          />
          <div className="flex items-center justify-between gap-3 rounded-xl border border-outline-variant/30 bg-surface-container-lowest/50 p-3">
            <span className="text-sm font-medium text-on-surface">
              {t('roles.domainQuota.enabled')}
            </span>
            <Switch
              checked={domainsEnabled}
              onCheckedChange={setDomainsEnabled}
              disabled={saving || isAdminRole}
              aria-label={t('roles.domainQuota.enabled')}
            />
          </div>
        </div>
      )}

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

      <div className="flex gap-3 pt-2">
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
  ) => {
    try {
      const created = await rbacApi.createRole({ name, description, permissions, color, icon })
      if (!passesEnabled) {
        if (aiProjectQuota) await rbacApi.setRoleAiProjectQuota(created.id, aiProjectQuota)
        if (resourceQuota) await rbacApi.setRoleResourceQuota(created.id, resourceQuota)
        if (monitoringQuota) await rbacApi.setRoleMonitoringQuota(created.id, monitoringQuota)
        if (domainQuota) await rbacApi.setRoleDomainQuota(created.id, domainQuota)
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
          catalog={catalog}
          initial={editing}
          onSubmit={(n, d, p, c, i, q, rq, mq, dq) => handleUpdate(editing, n, d, p, c, i, q, rq, mq, dq)}
          onCancel={() => setEditing(null)}
        />
      )}
    </div>
  )
}

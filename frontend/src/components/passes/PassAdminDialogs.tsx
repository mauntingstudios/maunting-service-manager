import { useEffect, useMemo, useRef, useState, type ChangeEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Award, Cpu, HardDrive, RotateCcw, Sparkles, Upload, X } from 'lucide-react'
import {
  Badge,
  Button,
  ColorPicker,
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Dropdown,
  Input,
  NumberStepper,
  Switch,
  TabBar,
  type TabDef,
} from '@maunting/ui'
import {
  assignPassPlanAdmin,
  createPassPlanAdmin,
  deletePassPlanIconAdmin,
  listPassAiProvidersAdmin,
  revokePassPlanAdmin,
  searchPassUsersAdmin,
  updatePassPlanAdmin,
  uploadPassPlanIconAdmin,
  type PassAdminSubscriberEntry,
  type PassAiProviderOption,
  type PassPlanCosmeticAssignment,
  type PassPlanDto,
  type PassPlanWritePayload,
  type PassUserLookupEntry,
} from '@/api/passes'
import { listCosmeticsAdmin, type CosmeticItemDto } from '@/api/cosmetics'
import type { RoleAiModelAccessItem } from '@/api/ai'
import { rbacApi } from '@/api/rbac'
import type { Role } from '@/types/permissions'
import { ModellFreigabeEditor } from '@/components/ai/ModellFreigabeEditor'
import { PassPlanIcon } from './PassPlanIcon'
import {
  SuchMehrfachauswahl,
  type SuchMehrfachauswahlOption,
} from '@/components/shared/SuchMehrfachauswahl'
import { SanitizedApiError } from '@/api/client'
import { still } from '@/lib/still'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { toast } from '@/stores/toastStore'

function parseEuroToCents(raw: string): number {
  const normalized = raw.replace(',', '.').trim()
  if (!normalized) return 0
  const val = Number(normalized)
  if (!Number.isFinite(val) || val < 0) return 0
  return Math.round(val * 100)
}

function formatCentsInput(cents: number | null | undefined): string {
  if (cents === null || cents === undefined) return ''
  return (cents / 100).toFixed(2)
}

function parseOptionalInt(raw: string): number | null {
  const clean = raw.trim()
  if (!clean) return null
  const num = Number(clean)
  if (!Number.isFinite(num) || num < 0) return null
  return Math.floor(num)
}

function parseLimitInt(raw: string): number | null {
  const num = parseOptionalInt(raw)
  return num === null ? null : Math.min(10000, num)
}

function parseBoundedInt(raw: string, fallback: number, min: number, max: number): number {
  const num = parseOptionalInt(raw)
  return num === null ? fallback : Math.min(max, Math.max(min, num))
}

function roleHasAiPermission(role: Role): boolean {
  return role.permissions.some((key) => key.startsWith('ai.'))
}

function PlanField({
  id,
  label,
  children,
  className = '',
}: {
  id: string
  label: string
  children: ReactNode
  className?: string
}) {
  return (
    <div className={`min-w-0 ${className}`}>
      <label
        htmlFor={id}
        className="mb-1.5 block min-h-10 text-sm font-medium leading-5 text-foreground"
      >
        {label}
      </label>
      {children}
    </div>
  )
}

const MAX_PLAN_ICON_BYTES = 5 * 1024 * 1024
const ALLOWED_PLAN_ICON_TYPES = new Set(['image/png', 'image/jpeg', 'image/webp', 'image/gif'])

export interface PlanFormDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  initial: PassPlanDto | null
  onSaved: () => void
}

type PlanFormTab = 'basis' | 'ai' | 'resources' | 'extras'

const PLAN_FORM_TABS: TabDef<PlanFormTab>[] = [
  { id: 'basis', labelKey: 'passes.admin.dialogTabs.basis', icon: Award },
  { id: 'ai', labelKey: 'passes.admin.dialogTabs.ai', icon: Cpu },
  { id: 'resources', labelKey: 'passes.admin.dialogTabs.resources', icon: HardDrive },
  { id: 'extras', labelKey: 'passes.admin.dialogTabs.extras', icon: Sparkles },
]

export function PlanFormDialog({
  open,
  onOpenChange,
  initial,
  onSaved,
}: PlanFormDialogProps) {
  const { t } = useTranslation()
  const [activeTab, setActiveTab] = useState<PlanFormTab>('basis')
  const currency = initial?.currency ?? 'EUR'
  const vaultEnabled = usePublicSettingsStore((s) => s.vault_enabled !== false)
  const [name, setName] = useState('')
  const [tagline, setTagline] = useState('')
  const [badgeLabel, setBadgeLabel] = useState('')
  const [accentColor, setAccentColor] = useState('#10b981')
  const [sortOrder, setSortOrder] = useState(1)
  const [isFeatured, setIsFeatured] = useState(false)
  const [active, setActive] = useState(true)
  const [monthlyEuro, setMonthlyEuro] = useState('4.99')
  const [yearlyEuro, setYearlyEuro] = useState('49.90')

  const [aiFiveHourTokens, setAiFiveHourTokens] = useState('')
  const [aiDailyTokens, setAiDailyTokens] = useState('200000')
  const [aiWeeklyTokens, setAiWeeklyTokens] = useState('')
  const [aiMonthlyTokens, setAiMonthlyTokens] = useState('2000000')
  const [aiRealtimeMin, setAiRealtimeMin] = useState('45')
  const [aiDictationMin, setAiDictationMin] = useState('')
  const [aiMaxReasoning, setAiMaxReasoning] = useState('2')
  const [aiMaxMemory, setAiMaxMemory] = useState('200')
  const [aiMaxAttachmentMb, setAiMaxAttachmentMb] = useState('256')
  const [aiMaxContextTokens, setAiMaxContextTokens] = useState('')
  const [aiRouterOnly, setAiRouterOnly] = useState(false)
  const [aiSoftCap, setAiSoftCap] = useState(true)
  const [aiAllowAllModels, setAiAllowAllModels] = useState(true)
  const [aiModelAccess, setAiModelAccess] = useState<RoleAiModelAccessItem[]>([])
  const [aiProviders, setAiProviders] = useState<PassAiProviderOption[]>([])
  const [linkedRoleIds, setLinkedRoleIds] = useState<number[]>([])
  const [roleCatalog, setRoleCatalog] = useState<Role[]>([])
  const [rolesLoading, setRolesLoading] = useState(false)
  const [roleSearch, setRoleSearch] = useState('')

  const [vaultQuotaMb, setVaultQuotaMb] = useState('1024')
  const [docsStorageMb, setDocsStorageMb] = useState('512')
  const [aiMaxProjects, setAiMaxProjects] = useState('5')
  const [aiProjectStorageMb, setAiProjectStorageMb] = useState('512')

  const [maxBackupsPerServer, setMaxBackupsPerServer] = useState('5')
  const [maxBackupStorageMb, setMaxBackupStorageMb] = useState('51200')
  const [maxLifetimeServers, setMaxLifetimeServers] = useState('3')

  const [monitoringMinInterval, setMonitoringMinInterval] = useState('300')
  const [monitoringMaxServers, setMonitoringMaxServers] = useState('')
  const [monitoringMaxEndpoints, setMonitoringMaxEndpoints] = useState('')
  const [monitoringCustomDomain, setMonitoringCustomDomain] = useState(false)
  const [monitoringUptimeDays, setMonitoringUptimeDays] = useState('7')
  const [monitoringDiscordAlerts, setMonitoringDiscordAlerts] = useState(false)
  const [maxDomains, setMaxDomains] = useState('')

  const [maxTeamsOwned, setMaxTeamsOwned] = useState('5')
  const [maxTeamMembers, setMaxTeamMembers] = useState('15')

  const [maxCustomCosmetics, setMaxCustomCosmetics] = useState('5')
  const [includesCatalog, setIncludesCatalog] = useState(false)
  const [profileBadgeText, setProfileBadgeText] = useState('')
  const [assignedCosmetics, setAssignedCosmetics] = useState<PassPlanCosmeticAssignment[]>([])
  const [cosmeticCatalog, setCosmeticCatalog] = useState<CosmeticItemDto[]>([])
  const [cosmeticSearch, setCosmeticSearch] = useState('')
  const [cosmeticsLoading, setCosmeticsLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const iconInputRef = useRef<HTMLInputElement | null>(null)
  const [iconUrl, setIconUrl] = useState<string | null>(null)
  const [iconIsAnimated, setIconIsAnimated] = useState(false)
  const [pendingIconFile, setPendingIconFile] = useState<File | null>(null)
  const [pendingIconPreviewUrl, setPendingIconPreviewUrl] = useState<string | null>(null)
  const [iconBusy, setIconBusy] = useState(false)

  useEffect(() => {
    return () => {
      if (pendingIconPreviewUrl) URL.revokeObjectURL(pendingIconPreviewUrl)
    }
  }, [pendingIconPreviewUrl])

  useEffect(() => {
    if (!open) return
    if (initial) {
      setName(initial.name)
      setTagline(initial.tagline ?? '')
      setBadgeLabel(initial.badge_label ?? '')
      setAccentColor(initial.accent_color || '#10b981')
      setSortOrder(initial.sort_order ?? 0)
      setIsFeatured(Boolean(initial.is_featured))
      setActive(Boolean(initial.active))
      setMonthlyEuro(formatCentsInput(initial.monthly_price_cents))
      setYearlyEuro(
        initial.yearly_price_cents != null ? formatCentsInput(initial.yearly_price_cents) : '',
      )
      setAiFiveHourTokens(
        initial.ai_five_hour_token_limit != null ? String(initial.ai_five_hour_token_limit) : '',
      )
      setAiMonthlyTokens(
        initial.ai_monthly_token_limit != null ? String(initial.ai_monthly_token_limit) : '',
      )
      setAiDailyTokens(
        initial.ai_daily_token_limit != null ? String(initial.ai_daily_token_limit) : '',
      )
      setAiWeeklyTokens(
        initial.ai_weekly_token_limit != null ? String(initial.ai_weekly_token_limit) : '',
      )
      setAiRealtimeMin(
        initial.ai_monthly_realtime_minutes_limit != null
          ? String(initial.ai_monthly_realtime_minutes_limit)
          : '',
      )
      setAiDictationMin(
        initial.ai_monthly_dictation_minutes_limit != null
          ? String(initial.ai_monthly_dictation_minutes_limit)
          : '',
      )
      setAiMaxReasoning(
        initial.ai_max_reasoning_effort != null ? String(initial.ai_max_reasoning_effort) : '',
      )
      setAiMaxMemory(
        initial.ai_max_memory_entries != null ? String(initial.ai_max_memory_entries) : '',
      )
      setAiMaxAttachmentMb(
        initial.ai_max_attachment_storage_mb != null
          ? String(initial.ai_max_attachment_storage_mb)
          : '',
      )
      setAiMaxContextTokens(
        initial.ai_max_context_tokens != null ? String(initial.ai_max_context_tokens) : '',
      )
      setLinkedRoleIds(
        initial.role_ids ?? initial.roles?.map((role) => role.id) ?? [],
      )
      setAiRouterOnly(Boolean(initial.ai_router_only))
      setAiSoftCap(Boolean(initial.ai_soft_cap_downgrade))
      setAiAllowAllModels(initial.ai_allow_all_models ?? true)
      setAiModelAccess(initial.ai_model_access ?? [])
      setVaultQuotaMb(initial.vault_quota_mb != null ? String(initial.vault_quota_mb) : '')
      setDocsStorageMb(initial.docs_storage_mb != null ? String(initial.docs_storage_mb) : '')
      setAiMaxProjects(initial.ai_max_projects != null ? String(initial.ai_max_projects) : '')
      setAiProjectStorageMb(
        initial.ai_project_storage_mb != null ? String(initial.ai_project_storage_mb) : '',
      )
      setMaxBackupsPerServer(
        initial.max_backups_per_server != null ? String(initial.max_backups_per_server) : '',
      )
      setMaxBackupStorageMb(
        initial.max_backup_storage_mb != null ? String(initial.max_backup_storage_mb) : '',
      )
      setMaxLifetimeServers(
        initial.max_active_lifetime_servers != null
          ? String(initial.max_active_lifetime_servers)
          : '',
      )
      setMaxTeamsOwned(initial.max_teams_owned != null ? String(initial.max_teams_owned) : '')
      setMaxTeamMembers(initial.max_team_members != null ? String(initial.max_team_members) : '')
      setMonitoringMinInterval(
        initial.monitoring_min_interval_seconds != null
          ? String(initial.monitoring_min_interval_seconds)
          : '300',
      )
      setMonitoringMaxServers(
        initial.monitoring_max_servers != null ? String(initial.monitoring_max_servers) : '',
      )
      setMonitoringMaxEndpoints(
        initial.monitoring_max_endpoints != null ? String(initial.monitoring_max_endpoints) : '',
      )
      setMonitoringCustomDomain(Boolean(initial.monitoring_custom_domain_enabled))
      setMonitoringUptimeDays(
        initial.monitoring_uptime_history_days != null
          ? String(initial.monitoring_uptime_history_days)
          : '7',
      )
      setMonitoringDiscordAlerts(Boolean(initial.monitoring_discord_alerts_enabled))
      setMaxDomains(initial.max_domains != null ? String(initial.max_domains) : '')
      setMaxCustomCosmetics(
        initial.max_custom_cosmetics != null ? String(initial.max_custom_cosmetics) : '',
      )
      setIncludesCatalog(Boolean(initial.includes_catalog_cosmetics))
      setProfileBadgeText(initial.profile_badge_text ?? '')
      setAssignedCosmetics(initial.assigned_cosmetics ?? [])
    } else {
      setName('')
      setTagline('')
      setBadgeLabel('')
      setAccentColor('#10b981')
      setSortOrder(4)
      setIsFeatured(false)
      setActive(true)
      setMonthlyEuro('4.99')
      setYearlyEuro('49.90')
      setAiFiveHourTokens('')
      setAiMonthlyTokens('2000000')
      setAiDailyTokens('200000')
      setAiWeeklyTokens('')
      setAiRealtimeMin('45')
      setAiDictationMin('')
      setAiMaxReasoning('2')
      setAiMaxMemory('200')
      setAiMaxAttachmentMb('256')
      setAiMaxContextTokens('')
      setLinkedRoleIds([])
      setAiRouterOnly(false)
      setAiSoftCap(true)
      setAiAllowAllModels(true)
      setAiModelAccess([])
      setVaultQuotaMb('1024')
      setDocsStorageMb('512')
      setAiMaxProjects('5')
      setAiProjectStorageMb('512')
      setMaxBackupsPerServer('5')
      setMaxBackupStorageMb('51200')
      setMaxLifetimeServers('3')
      setMaxTeamsOwned('5')
      setMaxTeamMembers('15')
      setMonitoringMinInterval('300')
      setMonitoringMaxServers('')
      setMonitoringMaxEndpoints('')
      setMonitoringCustomDomain(false)
      setMonitoringUptimeDays('7')
      setMonitoringDiscordAlerts(false)
      setMaxDomains('')
      setMaxCustomCosmetics('5')
      setIncludesCatalog(false)
      setProfileBadgeText('')
      setAssignedCosmetics([])
    }
    setCosmeticSearch('')
    setRoleSearch('')
    setPendingIconFile(null)
    setPendingIconPreviewUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev)
      return null
    })
    setIconUrl(initial?.icon_url ?? null)
    setIconIsAnimated(Boolean(initial?.icon_is_animated))
  }, [open, initial])

  useEffect(() => {
    if (!open) return
    let activeRequest = true
    listPassAiProvidersAdmin()
      .then((rows) => {
        if (activeRequest) setAiProviders(rows)
      })
      .catch((err: unknown) => {
        if (activeRequest) still(err, 'PlanFormDialog.loadAiProviders')
      })
    setRolesLoading(true)
    rbacApi
      .listRoles()
      .then((rows) => {
        if (activeRequest) setRoleCatalog(rows)
      })
      .catch((err: unknown) => {
        if (activeRequest) still(err, 'PlanFormDialog.loadRoles')
      })
      .finally(() => {
        if (activeRequest) setRolesLoading(false)
      })
    setCosmeticsLoading(true)
    listCosmeticsAdmin()
      .then((rows) => {
        if (activeRequest) setCosmeticCatalog(rows)
      })
      .catch((err: unknown) => {
        if (activeRequest) still(err, 'PlanFormDialog.loadCosmetics')
      })
      .finally(() => {
        if (activeRequest) setCosmeticsLoading(false)
      })
    return () => {
      activeRequest = false
    }
  }, [open])

  const rolesForPicker = useMemo<Role[]>(() => {
    if (roleCatalog.length > 0) return roleCatalog
    return (initial?.roles ?? []).map((role) => ({
      id: role.id,
      name: role.name,
      description: role.description ?? null,
      color: role.color ?? undefined,
      icon: role.icon ?? null,
      is_system: role.is_system,
      permissions: role.has_ai_permission ? ['ai.chat.use'] : [],
      created_at: '',
    }))
  }, [roleCatalog, initial])

  const selectedRoles = useMemo(
    () => rolesForPicker.filter((role) => linkedRoleIds.includes(role.id)),
    [rolesForPicker, linkedRoleIds],
  )
  const linkedHasAiRole = selectedRoles.some(roleHasAiPermission)
  const selectedRoleOptions: SuchMehrfachauswahlOption[] = selectedRoles.map((role) => ({
    value: String(role.id),
    label: role.name,
    description:
      role.description ??
      (roleHasAiPermission(role)
        ? t('passes.admin.roleHasAi')
        : t('passes.admin.roleNoAi')),
  }))

  const roleOptions: SuchMehrfachauswahlOption[] = useMemo(() => {
    const selectedSet = new Set(linkedRoleIds)
    const clean = roleSearch.trim().toLowerCase()
    return rolesForPicker
      .filter((role) => {
        if (selectedSet.has(role.id)) return false
        if (!clean) return true
        return (
          role.name.toLowerCase().includes(clean) ||
          (role.description ?? '').toLowerCase().includes(clean)
        )
      })
      .map((role) => ({
        value: String(role.id),
        label: role.name,
        description:
          role.description ??
          (roleHasAiPermission(role)
            ? t('passes.admin.roleHasAi')
            : t('passes.admin.roleNoAi')),
      }))
  }, [rolesForPicker, linkedRoleIds, roleSearch, t])

  const handleToggleRole = (option: SuchMehrfachauswahlOption) => {
    const roleId = Number(option.value)
    if (!Number.isFinite(roleId)) return
    setLinkedRoleIds((current) =>
      current.includes(roleId) ? current : [...current, roleId],
    )
    setRoleSearch('')
  }

  const removeRole = (value: string) => {
    const roleId = Number(value)
    if (!Number.isFinite(roleId)) return
    setLinkedRoleIds((current) => current.filter((id) => id !== roleId))
  }

  const catalogById = useMemo(
    () => new Map(cosmeticCatalog.map((item) => [item.id, item])),
    [cosmeticCatalog],
  )

  const cosmeticOptions: SuchMehrfachauswahlOption[] = useMemo(() => {
    const assignedIds = new Set(assignedCosmetics.map((item) => item.cosmetic_id))
    const clean = cosmeticSearch.trim().toLowerCase()
    return cosmeticCatalog
      .filter((item) => {
        if (assignedIds.has(item.id)) return false
        if (!clean) return true
        return (
          item.title.toLowerCase().includes(clean) ||
          item.slug.toLowerCase().includes(clean)
        )
      })
      .map((item) => ({
        value: String(item.id),
        label: item.title,
        description: t(`cosmetics.kinds.${item.kind}`),
      }))
  }, [assignedCosmetics, cosmeticCatalog, cosmeticSearch, t])

  const cosmeticTitle = (item: PassPlanCosmeticAssignment): string => {
    const catalogItem = catalogById.get(item.cosmetic_id)
    return catalogItem?.title ?? item.title ?? `#${item.cosmetic_id}`
  }

  const handleToggleCosmetic = (option: SuchMehrfachauswahlOption) => {
    const cosmeticId = Number(option.value)
    if (!Number.isFinite(cosmeticId)) return
    const item = catalogById.get(cosmeticId)
    setAssignedCosmetics((current) => {
      if (current.some((entry) => entry.cosmetic_id === cosmeticId)) return current
      return [
        ...current,
        {
          cosmetic_id: cosmeticId,
          keep_on_end: false,
          title: item?.title ?? option.label,
        },
      ]
    })
    setCosmeticSearch('')
  }

  const removeCosmetic = (cosmeticId: number) => {
    setAssignedCosmetics((current) =>
      current.filter((item) => item.cosmetic_id !== cosmeticId),
    )
  }

  const setCosmeticKeep = (cosmeticId: number, keepOnEnd: boolean) => {
    setAssignedCosmetics((current) =>
      current.map((item) =>
        item.cosmetic_id === cosmeticId ? { ...item, keep_on_end: keepOnEnd } : item,
      ),
    )
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!name.trim() || saving) return
    setSaving(true)
    const isFree = Boolean(initial?.is_default_free)
    const autoSlug =
      initial?.slug ||
      name
        .trim()
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, '-')
        .replace(/^-|-$/g, '') ||
      'plan'
    const payload: PassPlanWritePayload = {
      slug: autoSlug,
      name: name.trim(),
      tagline: tagline.trim() || null,
      description: initial?.description ?? null,
      accent_color: accentColor,
      badge_label: badgeLabel.trim() || null,
      sort_order: sortOrder,
      is_default_free: isFree,
      is_featured: isFeatured,
      active: isFree ? true : active,
      monthly_price_cents: isFree ? 0 : parseEuroToCents(monthlyEuro),
      yearly_price_cents: isFree || !yearlyEuro.trim() ? null : parseEuroToCents(yearlyEuro),
      currency: initial?.currency ?? 'EUR',
      tax_rate_percent: initial?.tax_rate_percent ?? 19,
      ai_five_hour_token_limit: parseOptionalInt(aiFiveHourTokens),
      ai_daily_token_limit: parseOptionalInt(aiDailyTokens),
      ai_weekly_token_limit: parseOptionalInt(aiWeeklyTokens),
      ai_monthly_token_limit: parseOptionalInt(aiMonthlyTokens),
      ai_monthly_realtime_minutes_limit: parseOptionalInt(aiRealtimeMin),
      ai_monthly_dictation_minutes_limit: parseOptionalInt(aiDictationMin),
      ai_max_reasoning_effort: parseOptionalInt(aiMaxReasoning),
      ai_max_context_tokens: parseOptionalInt(aiMaxContextTokens),
      ai_max_memory_entries: parseOptionalInt(aiMaxMemory),
      ai_max_attachment_storage_mb: parseOptionalInt(aiMaxAttachmentMb),
      ai_router_only: aiRouterOnly,
      ai_soft_cap_downgrade: aiSoftCap,
      ai_allow_all_models: aiAllowAllModels,
      ai_model_access: aiModelAccess.map(({ provider_id, allow_all, allowed_models }) => ({
        provider_id,
        allow_all,
        allowed_models,
      })),
      vault_quota_mb: parseOptionalInt(vaultQuotaMb),
      docs_storage_mb: parseOptionalInt(docsStorageMb),
      ai_max_projects: parseOptionalInt(aiMaxProjects),
      ai_project_storage_mb: parseOptionalInt(aiProjectStorageMb),
      frontend_max_cpu_cores: initial?.frontend_max_cpu_cores ?? 2,
      frontend_max_memory_mb: initial?.frontend_max_memory_mb ?? 4096,
      frontend_build_timeout_seconds: initial?.frontend_build_timeout_seconds ?? 900,
      frontend_max_concurrent_builds: initial?.frontend_max_concurrent_builds ?? 2,
      frontend_max_previews_per_server: initial?.frontend_max_previews_per_server ?? 5,
      max_backups_per_server: parseOptionalInt(maxBackupsPerServer),
      max_backup_storage_mb: parseOptionalInt(maxBackupStorageMb),
      auto_backups_enabled: initial?.auto_backups_enabled ?? false,
      max_active_lifetime_servers: parseOptionalInt(maxLifetimeServers),
      max_teams_owned: parseOptionalInt(maxTeamsOwned),
      max_team_members: parseOptionalInt(maxTeamMembers),
      can_use_animated_cosmetics: initial?.can_use_animated_cosmetics ?? false,
      can_upload_custom_cosmetics: initial?.can_upload_custom_cosmetics ?? false,
      max_custom_cosmetics: parseOptionalInt(maxCustomCosmetics),
      includes_catalog_cosmetics: includesCatalog,
      profile_badge_text: profileBadgeText.trim() || null,
      monitoring_min_interval_seconds: parseBoundedInt(
        monitoringMinInterval,
        300,
        1,
        86400,
      ),
      monitoring_max_servers: parseLimitInt(monitoringMaxServers),
      monitoring_max_endpoints: parseLimitInt(monitoringMaxEndpoints),
      monitoring_custom_domain_enabled: monitoringCustomDomain,
      monitoring_uptime_history_days: parseBoundedInt(monitoringUptimeDays, 7, 1, 3650),
      monitoring_discord_alerts_enabled: monitoringDiscordAlerts,
      max_domains: parseLimitInt(maxDomains),
      assigned_cosmetics: assignedCosmetics.map(({ cosmetic_id, keep_on_end }) => ({
        cosmetic_id,
        keep_on_end,
      })),
      role_ids: linkedRoleIds,
    }

    try {
      if (initial) {
        await updatePassPlanAdmin(initial.id, payload)
        toast.success(t('passes.admin.planUpdated'))
      } else {
        const created = await createPassPlanAdmin(payload)
        if (pendingIconFile) {
          try {
            await uploadPassPlanIconAdmin(created.id, pendingIconFile)
          } catch (uploadErr: unknown) {
            toast.error(
              uploadErr instanceof SanitizedApiError
                ? uploadErr.message
                : t('passes.admin.icon.uploadAfterCreateFailed'),
            )
          }
        }
        toast.success(t('passes.admin.planCreated'))
      }
      onOpenChange(false)
      onSaved()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('common.saveFailed'))
    } finally {
      setSaving(false)
    }
  }

  const handleSelectIconFile = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    if (file.type && !ALLOWED_PLAN_ICON_TYPES.has(file.type)) {
      toast.error(t('passes.admin.icon.invalidType'))
      return
    }
    if (file.size > MAX_PLAN_ICON_BYTES) {
      toast.error(t('passes.admin.icon.tooLarge'))
      return
    }

    if (initial) {
      setIconBusy(true)
      try {
        const updated = await uploadPassPlanIconAdmin(initial.id, file)
        setIconUrl(updated.icon_url ?? null)
        setIconIsAnimated(Boolean(updated.icon_is_animated))
        toast.success(t('passes.admin.icon.uploaded'))
        onSaved()
      } catch (err: unknown) {
        toast.error(err instanceof SanitizedApiError ? err.message : t('common.saveFailed'))
      } finally {
        setIconBusy(false)
      }
      return
    }

    setPendingIconFile(file)
    setIconIsAnimated(file.type === 'image/gif')
    setPendingIconPreviewUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev)
      return URL.createObjectURL(file)
    })
  }

  const handleRemoveIcon = async () => {
    if (pendingIconFile) {
      setPendingIconFile(null)
      setIconIsAnimated(false)
      setPendingIconPreviewUrl((prev) => {
        if (prev) URL.revokeObjectURL(prev)
        return null
      })
      return
    }
    if (!initial || !iconUrl) return
    setIconBusy(true)
    try {
      const updated = await deletePassPlanIconAdmin(initial.id)
      setIconUrl(updated.icon_url ?? null)
      setIconIsAnimated(Boolean(updated.icon_is_animated))
      toast.success(t('passes.admin.icon.removed'))
      onSaved()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('common.deleteFailed'))
    } finally {
      setIconBusy(false)
    }
  }

  useEffect(() => {
    if (open) setActiveTab('basis')
  }, [open, initial?.id])

  const effectivePreviewIconUrl = pendingIconPreviewUrl ?? iconUrl
  const effectivePreviewSlug = initial?.slug ?? name.trim().toLowerCase()
  const hasCustomOrPendingIcon = Boolean(pendingIconFile || iconUrl)

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-3xl" aria-labelledby="plan-dialog-title">
        <DialogHeader>
          <DialogTitle id="plan-dialog-title">
            {initial ? t('passes.admin.editPlanTitle', { name: initial.name }) : t('passes.admin.createPlanTitle')}
          </DialogTitle>
        </DialogHeader>

        <div className="border-b border-outline-variant/25 px-6 pb-1">
          <TabBar
            tabs={PLAN_FORM_TABS}
            active={activeTab}
            onChange={setActiveTab}
            variante="underline"
            einzeilig
            ariaLabel={t('passes.admin.dialogTabsAriaLabel')}
          />
        </div>

        <form onSubmit={(e) => void handleSubmit(e)}>
          <div className="max-h-[62vh] space-y-5 overflow-y-auto p-6 text-sm">
            {/* Tab 1: Basis & Preise */}
            {activeTab === 'basis' && (
              <>
                <section className="space-y-4 rounded-xl border border-outline-variant/25 bg-surface-container-low/60 p-4">
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                    {t('passes.admin.sectionBasic')}
                  </h3>
                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                    <PlanField id="plan-name" label={t('passes.admin.fieldName')}>
                      <Input
                        id="plan-name"
                        value={name}
                        onChange={(e) => setName(e.target.value)}
                        maxLength={120}
                        required
                      />
                    </PlanField>
                    <PlanField id="plan-badge" label={t('passes.admin.fieldBadge')}>
                      <Input
                        id="plan-badge"
                        value={badgeLabel}
                        onChange={(e) => setBadgeLabel(e.target.value)}
                        maxLength={64}
                      />
                    </PlanField>
                    <PlanField
                      id="plan-tagline"
                      label={t('passes.admin.fieldTagline')}
                      className="sm:col-span-2"
                    >
                      <Input
                        id="plan-tagline"
                        value={tagline}
                        onChange={(e) => setTagline(e.target.value)}
                        maxLength={200}
                      />
                    </PlanField>
                  </div>
                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                    <PlanField id="plan-monthly" label={t('passes.admin.fieldMonthlyPrice', { currency })}>
                      <Input
                        id="plan-monthly"
                        type="number"
                        step="0.01"
                        min={0}
                        disabled={Boolean(initial?.is_default_free)}
                        value={monthlyEuro}
                        onChange={(e) => setMonthlyEuro(e.target.value)}
                      />
                    </PlanField>
                    <PlanField id="plan-yearly" label={t('passes.admin.fieldYearlyPrice', { currency })}>
                      <Input
                        id="plan-yearly"
                        type="number"
                        step="0.01"
                        min={0}
                        disabled={Boolean(initial?.is_default_free)}
                        value={yearlyEuro}
                        placeholder={t('passes.admin.optionalPlaceholder')}
                        onChange={(e) => setYearlyEuro(e.target.value)}
                      />
                    </PlanField>
                    <PlanField id="plan-sort" label={t('passes.admin.fieldSortOrder')}>
                      <NumberStepper
                        id="plan-sort"
                        min={0}
                        max={1000}
                        value={sortOrder}
                        onValueChange={(v) => setSortOrder(Math.max(0, Number(v) || 0))}
                      />
                    </PlanField>
                  </div>
                  <div className="flex flex-wrap items-center gap-6 pt-1">
                    <div className="flex items-center gap-2">
                      <span className="text-xs text-on-surface-variant">{t('passes.admin.fieldColor')}</span>
                      <ColorPicker value={accentColor} onChange={setAccentColor} />
                    </div>
                    <label className="flex items-center gap-2 text-xs font-medium text-on-surface">
                      <Switch
                        checked={isFeatured}
                        onCheckedChange={setIsFeatured}
                        aria-label={t('passes.admin.fieldFeatured')}
                      />
                      <span>{t('passes.admin.fieldFeatured')}</span>
                    </label>
                    {!initial?.is_default_free && (
                      <label className="flex items-center gap-2 text-xs font-medium text-on-surface">
                        <Switch
                          checked={active}
                          onCheckedChange={setActive}
                          aria-label={t('passes.admin.fieldActive')}
                        />
                        <span>{t('passes.admin.fieldActive')}</span>
                      </label>
                    )}
                  </div>
                </section>

                {/* Stufen-Icon */}
                <section className="space-y-3 rounded-xl border border-outline-variant/25 bg-surface-container-low/60 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                  {t('passes.admin.icon.title')}
                </h3>
                {iconIsAnimated && (
                  <Badge variant="info">{t('passes.admin.icon.animatedBadge')}</Badge>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-4">
                <div className="grid h-16 w-16 shrink-0 place-items-center overflow-hidden rounded-2xl border border-outline-variant/40 bg-surface-container p-1.5">
                  <PassPlanIcon
                    iconUrl={effectivePreviewIconUrl}
                    planSlug={effectivePreviewSlug}
                    planName={name || initial?.name}
                    size="lg"
                    className="h-full w-full"
                    iconClassName="text-primary"
                    decorative
                  />
                </div>
                <div className="min-w-0 flex-1 space-y-2">
                  <input
                    ref={iconInputRef}
                    type="file"
                    accept="image/png,image/jpeg,image/webp,image/gif"
                    className="sr-only"
                    aria-label={t('passes.admin.icon.title')}
                    onChange={(e) => void handleSelectIconFile(e)}
                  />
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      disabled={saving || iconBusy}
                      className="gap-1.5"
                      onClick={() => iconInputRef.current?.click()}
                    >
                      <Upload className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>
                        {hasCustomOrPendingIcon
                          ? t('passes.admin.icon.replace')
                          : t('passes.admin.icon.upload')}
                      </span>
                    </Button>
                    {hasCustomOrPendingIcon && (
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        disabled={saving || iconBusy}
                        className="gap-1.5 text-status-destructive hover:bg-status-destructive/10"
                        onClick={() => void handleRemoveIcon()}
                      >
                        <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{t('passes.admin.icon.reset')}</span>
                      </Button>
                    )}
                  </div>
                  <p className="text-xs text-on-surface-variant">
                    {t('passes.admin.icon.hint')}
                  </p>
                </div>
              </div>
            </section>
              </>
            )}

            {/* KI-Einstellungen */}
            {activeTab === 'ai' && (
            <section className="space-y-4 rounded-xl border border-outline-variant/25 bg-surface-container-low/60 p-4">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                {t('passes.admin.sectionAi')}
              </h3>
              <div className="space-y-3 rounded-xl border border-outline-variant/20 bg-surface-container/40 p-3">
                <div className="space-y-1">
                  <h4 className="text-sm font-semibold text-on-surface">
                    {t('passes.admin.linkedRoles')}
                  </h4>
                  <p className="text-xs text-on-surface-variant">
                    {t('passes.admin.linkedRolesHint')}
                  </p>
                </div>
                <SuchMehrfachauswahl
                  inputId="plan-role-search"
                  inputLabel={t('passes.admin.linkedRolesSearch')}
                  placeholder={t('passes.admin.linkedRolesPlaceholder')}
                  searchValue={roleSearch}
                  onSearchChange={setRoleSearch}
                  options={roleOptions}
                  selected={selectedRoleOptions}
                  onToggle={handleToggleRole}
                  onRemove={removeRole}
                  removeLabel={(option) =>
                    t('passes.admin.removeRole', { name: option.label })
                  }
                  selectedLabel={t('passes.admin.linkedRolesSelected')}
                  emptyText={t('passes.admin.linkedRolesNoResults')}
                  loading={rolesLoading}
                  disabled={saving}
                  maxResults={50}
                />
                {!rolesLoading && !linkedHasAiRole && (
                  <p
                    role="alert"
                    className="rounded-lg border border-status-warning/35 bg-status-warning/10 px-3 py-2 text-xs text-on-surface"
                  >
                    {t('passes.admin.noAiRoleWarning')}
                  </p>
                )}
              </div>
              <p className="text-xs text-on-surface-variant">{t('passes.admin.emptyUnlimitedHint')}</p>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                <PlanField id="plan-ai-5h" label={t('passes.admin.fieldAi5h')}>
                  <Input
                    id="plan-ai-5h"
                    type="number"
                    min={0}
                    value={aiFiveHourTokens}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setAiFiveHourTokens(e.target.value)}
                  />
                </PlanField>
                <PlanField id="plan-ai-daily" label={t('passes.admin.fieldAiDaily')}>
                  <Input
                    id="plan-ai-daily"
                    type="number"
                    min={0}
                    value={aiDailyTokens}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setAiDailyTokens(e.target.value)}
                  />
                </PlanField>
                <PlanField id="plan-ai-weekly" label={t('passes.admin.fieldAiWeekly')}>
                  <Input
                    id="plan-ai-weekly"
                    type="number"
                    min={0}
                    value={aiWeeklyTokens}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setAiWeeklyTokens(e.target.value)}
                  />
                </PlanField>
                <PlanField id="plan-ai-monthly" label={t('passes.admin.fieldAiMonthly')}>
                  <Input
                    id="plan-ai-monthly"
                    type="number"
                    min={0}
                    value={aiMonthlyTokens}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setAiMonthlyTokens(e.target.value)}
                  />
                </PlanField>
                <PlanField id="plan-ai-realtime" label={t('passes.admin.fieldAiRealtime')}>
                  <Input
                    id="plan-ai-realtime"
                    type="number"
                    min={0}
                    value={aiRealtimeMin}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setAiRealtimeMin(e.target.value)}
                  />
                </PlanField>
                <PlanField id="plan-ai-dictation" label={t('passes.admin.fieldAiDictation')}>
                  <Input
                    id="plan-ai-dictation"
                    type="number"
                    min={0}
                    value={aiDictationMin}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setAiDictationMin(e.target.value)}
                  />
                </PlanField>
                <PlanField id="plan-ai-reasoning" label={t('passes.admin.fieldAiReasoning')}>
                  <Input
                    id="plan-ai-reasoning"
                    type="number"
                    min={0}
                    max={5}
                    value={aiMaxReasoning}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setAiMaxReasoning(e.target.value)}
                  />
                </PlanField>
                <PlanField id="plan-ai-memory" label={t('passes.admin.fieldAiMemory')}>
                  <Input
                    id="plan-ai-memory"
                    type="number"
                    min={0}
                    max={5000}
                    value={aiMaxMemory}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setAiMaxMemory(e.target.value)}
                  />
                </PlanField>
                <PlanField id="plan-ai-attachment-mb" label={t('passes.admin.fieldAiAttachmentMb')}>
                  <Input
                    id="plan-ai-attachment-mb"
                    type="number"
                    min={0}
                    value={aiMaxAttachmentMb}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setAiMaxAttachmentMb(e.target.value)}
                  />
                </PlanField>
                <PlanField id="plan-ai-context" label={t('passes.admin.fieldAiContext')}>
                  <Input
                    id="plan-ai-context"
                    type="number"
                    min={1024}
                    value={aiMaxContextTokens}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setAiMaxContextTokens(e.target.value)}
                  />
                </PlanField>
                <PlanField id="plan-ai-projects" label={t('passes.admin.fieldAiProjects')}>
                  <Input
                    id="plan-ai-projects"
                    type="number"
                    min={0}
                    value={aiMaxProjects}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setAiMaxProjects(e.target.value)}
                  />
                </PlanField>
                <PlanField id="plan-ai-project-mb" label={t('passes.admin.fieldAiProjectMb')}>
                  <Input
                    id="plan-ai-project-mb"
                    type="number"
                    min={0}
                    value={aiProjectStorageMb}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setAiProjectStorageMb(e.target.value)}
                  />
                </PlanField>
              </div>
              <div className="grid gap-3 sm:grid-cols-2">
                <div className="flex items-start justify-between gap-4 rounded-xl border border-outline-variant/30 bg-surface-container-low/50 p-4">
                  <div className="space-y-1">
                    <h4 className="text-xs font-semibold text-on-surface">
                      {t('passes.admin.fieldAiRouterOnly')}
                    </h4>
                    <p className="text-xs leading-5 text-on-surface-variant">
                      {t('passes.admin.fieldAiRouterOnlyHint')}
                    </p>
                  </div>
                  <Switch
                    checked={aiRouterOnly}
                    onCheckedChange={setAiRouterOnly}
                    aria-label={t('passes.admin.fieldAiRouterOnly')}
                  />
                </div>
                <div className="flex items-start justify-between gap-4 rounded-xl border border-outline-variant/30 bg-surface-container-low/50 p-4">
                  <div className="space-y-1">
                    <h4 className="text-xs font-semibold text-on-surface">
                      {t('passes.admin.fieldAiSoftCap')}
                    </h4>
                    <p className="text-xs leading-5 text-on-surface-variant">
                      {t('passes.admin.fieldAiSoftCapHint')}
                    </p>
                  </div>
                  <Switch
                    checked={aiSoftCap}
                    onCheckedChange={setAiSoftCap}
                    aria-label={t('passes.admin.fieldAiSoftCap')}
                  />
                </div>
              </div>
              {!aiRouterOnly && (
                <div className="pt-2">
                  <ModellFreigabeEditor
                    providers={aiProviders}
                    allowAllModels={aiAllowAllModels}
                    onAllowAllModelsChange={setAiAllowAllModels}
                    modelAccess={aiModelAccess}
                    onModelAccessChange={setAiModelAccess}
                    disabled={saving}
                    ariaSuffix={name.trim() || t('passes.admin.newPlan')}
                  />
                  <p className="mt-2 text-xs text-on-surface-variant/80">
                    {t('passes.admin.modelAccessFallbackHint')}
                  </p>
                </div>
              )}
            </section>
            )}

            {/* Tresor & Mounting Docs Speicher */}
            {activeTab === 'resources' && (
              <>
            <section className="space-y-4 rounded-xl border border-outline-variant/25 bg-surface-container-low/60 p-4">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                {t('passes.admin.sectionStorage')}
              </h3>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                {vaultEnabled && (
                  <PlanField id="plan-vault" label={t('passes.admin.fieldVaultMb')}>
                    <Input
                      id="plan-vault"
                      type="number"
                      min={0}
                      value={vaultQuotaMb}
                      placeholder={t('passes.unlimited')}
                      onChange={(e) => setVaultQuotaMb(e.target.value)}
                    />
                  </PlanField>
                )}
                <PlanField id="plan-docs-storage" label={t('passes.admin.fieldDocsStorageMb')}>
                  <Input
                    id="plan-docs-storage"
                    type="number"
                    min={0}
                    value={docsStorageMb}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setDocsStorageMb(e.target.value)}
                  />
                </PlanField>
              </div>
            </section>

            {/* Backups */}
            <section className="space-y-4 rounded-xl border border-outline-variant/25 bg-surface-container-low/60 p-4">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                {t('passes.admin.sectionServers')}
              </h3>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <PlanField id="plan-backup-slots" label={t('passes.admin.fieldBackupSlots')}>
                  <Input
                    id="plan-backup-slots"
                    type="number"
                    min={1}
                    value={maxBackupsPerServer}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setMaxBackupsPerServer(e.target.value)}
                  />
                </PlanField>
                <PlanField id="plan-backup-mb" label={t('passes.admin.fieldBackupStorageMb')}>
                  <Input
                    id="plan-backup-mb"
                    type="number"
                    min={0}
                    value={maxBackupStorageMb}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setMaxBackupStorageMb(e.target.value)}
                  />
                </PlanField>
              </div>
              <p className="text-xs text-on-surface-variant">
                {t('passes.admin.autoBackupsRoleHint')}
              </p>
            </section>

            {/* Monitoring */}
            <section className="space-y-4 rounded-xl border border-outline-variant/25 bg-surface-container-low/60 p-4">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                {t('passes.admin.sectionMonitoring')}
              </h3>
              <p className="text-xs text-on-surface-variant">{t('passes.admin.monitoringHint')}</p>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <PlanField
                  id="plan-monitoring-interval"
                  label={t('passes.admin.fieldMonitoringMinInterval')}
                >
                  <Input
                    id="plan-monitoring-interval"
                    type="number"
                    min={1}
                    max={86400}
                    value={monitoringMinInterval}
                    onChange={(e) => setMonitoringMinInterval(e.target.value)}
                  />
                </PlanField>
                <PlanField
                  id="plan-monitoring-uptime"
                  label={t('passes.admin.fieldMonitoringUptimeHistoryDays')}
                >
                  <Input
                    id="plan-monitoring-uptime"
                    type="number"
                    min={1}
                    max={3650}
                    value={monitoringUptimeDays}
                    onChange={(e) => setMonitoringUptimeDays(e.target.value)}
                  />
                </PlanField>
                <PlanField
                  id="plan-monitoring-max-servers"
                  label={t('passes.admin.fieldMonitoringMaxServers')}
                >
                  <Input
                    id="plan-monitoring-max-servers"
                    type="number"
                    min={0}
                    max={10000}
                    value={monitoringMaxServers}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setMonitoringMaxServers(e.target.value)}
                  />
                </PlanField>
                <PlanField
                  id="plan-monitoring-max-endpoints"
                  label={t('passes.admin.fieldMonitoringMaxEndpoints')}
                >
                  <Input
                    id="plan-monitoring-max-endpoints"
                    type="number"
                    min={0}
                    max={10000}
                    value={monitoringMaxEndpoints}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setMonitoringMaxEndpoints(e.target.value)}
                  />
                </PlanField>
                <PlanField id="plan-max-domains" label={t('passes.admin.fieldMaxDomains')}>
                  <Input
                    id="plan-max-domains"
                    type="number"
                    min={0}
                    max={10000}
                    value={maxDomains}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setMaxDomains(e.target.value)}
                  />
                </PlanField>
              </div>
              <div className="grid gap-3 sm:grid-cols-2">
                <div className="flex items-center justify-between gap-3 rounded-xl border border-outline-variant/30 bg-surface-container-low/50 p-4">
                  <span className="text-sm font-medium text-on-surface">
                    {t('passes.admin.fieldMonitoringCustomDomain')}
                  </span>
                  <Switch
                    checked={monitoringCustomDomain}
                    onCheckedChange={setMonitoringCustomDomain}
                    disabled={saving}
                    aria-label={t('passes.admin.fieldMonitoringCustomDomain')}
                  />
                </div>
                <div className="flex items-center justify-between gap-3 rounded-xl border border-outline-variant/30 bg-surface-container-low/50 p-4">
                  <span className="text-sm font-medium text-on-surface">
                    {t('passes.admin.fieldMonitoringDiscordAlerts')}
                  </span>
                  <Switch
                    checked={monitoringDiscordAlerts}
                    onCheckedChange={setMonitoringDiscordAlerts}
                    disabled={saving}
                    aria-label={t('passes.admin.fieldMonitoringDiscordAlerts')}
                  />
                </div>
              </div>
            </section>

            {/* Lifetime-Slots & Teams */}
            <section className="space-y-4 rounded-xl border border-outline-variant/25 bg-surface-container-low/60 p-4">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                <PlanField id="plan-lifetime" label={t('passes.admin.fieldLifetimeSlots')}>
                  <Input
                    id="plan-lifetime"
                    type="number"
                    min={0}
                    value={maxLifetimeServers}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setMaxLifetimeServers(e.target.value)}
                  />
                </PlanField>
                <PlanField id="plan-max-teams" label={t('passes.admin.fieldMaxTeams')}>
                  <Input
                    id="plan-max-teams"
                    type="number"
                    min={0}
                    value={maxTeamsOwned}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setMaxTeamsOwned(e.target.value)}
                  />
                </PlanField>
                <PlanField id="plan-max-team-members" label={t('passes.admin.fieldMaxTeamMembers')}>
                  <Input
                    id="plan-max-team-members"
                    type="number"
                    min={1}
                    value={maxTeamMembers}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setMaxTeamMembers(e.target.value)}
                  />
                </PlanField>
              </div>
            </section>
              </>
            )}

            {/* Tab 4: Extras & Optik (Cosmetics) */}
            {activeTab === 'extras' && (
            <section className="space-y-4 rounded-xl border border-outline-variant/25 bg-surface-container-low/60 p-4">
              <div className="space-y-4">
                <h4 className="text-sm font-semibold text-on-surface">
                  {t('passes.admin.sectionCosmetics')}
                </h4>
                <div className="flex flex-wrap gap-6">
                  <label className="flex items-center gap-2 text-xs font-medium text-on-surface">
                    <Switch
                      checked={includesCatalog}
                      onCheckedChange={setIncludesCatalog}
                      aria-label={t('passes.admin.fieldIncludesCatalog')}
                    />
                    <span>{t('passes.admin.fieldIncludesCatalog')}</span>
                  </label>
                </div>
                <p className="text-xs text-on-surface-variant">
                  {t('passes.admin.cosmeticsRoleHint')}
                </p>
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                  <PlanField
                    id="plan-max-custom"
                    label={t('passes.admin.fieldMaxCustomCosmetics')}
                  >
                    <Input
                      id="plan-max-custom"
                      type="number"
                      min={0}
                      max={500}
                      value={maxCustomCosmetics}
                      placeholder={t('passes.unlimited')}
                      onChange={(e) => setMaxCustomCosmetics(e.target.value)}
                    />
                  </PlanField>
                  <PlanField id="plan-profile-badge" label={t('passes.admin.fieldProfileBadge')}>
                  <Input
                    id="plan-profile-badge"
                    value={profileBadgeText}
                    onChange={(e) => setProfileBadgeText(e.target.value)}
                    maxLength={40}
                  />
                </PlanField>
              </div>

              <div className="space-y-3 border-t border-outline-variant/20 pt-4">
                <div className="space-y-1">
                  <h4 className="text-sm font-semibold text-on-surface">
                    {t('passes.admin.assignedCosmetics')}
                  </h4>
                  <p className="text-xs text-on-surface-variant">
                    {t('passes.admin.assignedCosmeticsHint')}
                  </p>
                </div>
                <SuchMehrfachauswahl
                  inputId="plan-cosmetic-search"
                  inputLabel={t('passes.admin.assignedCosmeticsAdd')}
                  placeholder={t('passes.admin.assignedCosmeticsSearch')}
                  searchValue={cosmeticSearch}
                  onSearchChange={setCosmeticSearch}
                  options={cosmeticOptions}
                  selected={[]}
                  onToggle={handleToggleCosmetic}
                  onRemove={(value) => removeCosmetic(Number(value))}
                  removeLabel={(option) =>
                    t('passes.admin.removeCosmetic', { title: option.label })
                  }
                  emptyText={t('passes.admin.assignedCosmeticsNoResults')}
                  loading={cosmeticsLoading}
                  disabled={saving}
                  showSelectedChips={false}
                  maxResults={50}
                />
                {assignedCosmetics.length > 0 && (
                  <div className="space-y-2">
                    {assignedCosmetics.map((item) => {
                      const title = cosmeticTitle(item)
                      return (
                        <div
                          key={item.cosmetic_id}
                          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-outline-variant/30 bg-surface-container-low/40 p-3"
                        >
                          <span className="min-w-0 truncate text-sm font-medium text-on-surface">
                            {title}
                          </span>
                          <div className="flex flex-wrap items-center gap-3">
                            <label className="flex items-center gap-2 text-xs font-medium text-on-surface">
                              <Switch
                                checked={Boolean(item.keep_on_end)}
                                onCheckedChange={(next) => setCosmeticKeep(item.cosmetic_id, next)}
                                aria-label={`${t('passes.admin.keepCosmeticsOnEnd')}: ${title}`}
                              />
                              <span>{t('passes.admin.keepCosmeticsOnEnd')}</span>
                            </label>
                            <Button
                              type="button"
                              variant="ghost"
                              size="icon"
                              onClick={() => removeCosmetic(item.cosmetic_id)}
                              aria-label={t('passes.admin.removeCosmetic', { title })}
                            >
                              <X className="h-4 w-4" aria-hidden="true" />
                            </Button>
                          </div>
                        </div>
                      )
                    })}
                  </div>
                )}
                <p className="text-xs text-on-surface-variant">
                  {t('passes.admin.keepCosmeticsOnEndHint')}
                </p>
              </div>
              </div>
            </section>
            )}
          </div>

          <DialogFooter>
            <Button
              type="button"
              variant="ghost"
              disabled={saving}
              onClick={() => onOpenChange(false)}
            >
              {t('common.cancel')}
            </Button>
            <Button type="submit" variant="primary" disabled={saving || !name.trim()}>
              {saving ? t('common.saving') : t('common.save')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

export interface AssignPlanDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  plans: PassPlanDto[]
  onAssigned: () => void
}

export function AssignPlanDialog({
  open,
  onOpenChange,
  plans,
  onAssigned,
}: AssignPlanDialogProps) {
  const { t } = useTranslation()
  const assignablePlans = plans.filter((p) => p.active && !p.is_default_free)
  const [username, setUsername] = useState('')
  const [planId, setPlanId] = useState('')
  const [durationDays, setDurationDays] = useState('')
  const [note, setNote] = useState('')
  const [suggestions, setSuggestions] = useState<PassUserLookupEntry[]>([])
  const [selectedUsers, setSelectedUsers] = useState<PassUserLookupEntry[]>([])
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!open) return
    setUsername('')
    setSelectedUsers([])
    setPlanId(assignablePlans[0] ? String(assignablePlans[0].id) : '')
    setDurationDays('')
    setNote('')
    setSuggestions([])
  }, [open]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!open) return
    let active = true
    const timer = setTimeout(() => {
      searchPassUsersAdmin(username, 20)
        .then((rows) => {
          if (active) setSuggestions(rows)
        })
        .catch((err: unknown) => {
          if (active) still(err, 'AssignPlanDialog.searchUsers')
        })
    }, 180)
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [open, username])

  const userOptions: SuchMehrfachauswahlOption[] = suggestions.map((u) => ({
    value: u.username,
    label: u.username,
    description: u.current_plan_name ?? undefined,
  }))

  const selectedOptions: SuchMehrfachauswahlOption[] = selectedUsers.map((u) => ({
    value: u.username,
    label: u.username,
    description: u.current_plan_name ?? undefined,
  }))

  const toggleUser = (option: SuchMehrfachauswahlOption) => {
    setSelectedUsers((current) => {
      if (current.some((u) => u.username === option.value)) {
        return current.filter((u) => u.username !== option.value)
      }
      const found = suggestions.find((u) => u.username === option.value)
      return [
        ...current,
        found ?? { username: option.value, is_active: true, current_plan_name: null },
      ]
    })
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (selectedUsers.length === 0 || !planId || saving) return
    setSaving(true)
    try {
      const days = durationDays.trim() ? Number(durationDays.trim()) : null
      const duration =
        days && Number.isFinite(days) && days > 0 ? Math.floor(days) : null
      let assignedCount = 0
      let lastError: unknown = null
      const zugewiesen: string[] = []
      for (const user of selectedUsers) {
        try {
          await assignPassPlanAdmin({
            username: user.username,
            plan_id: Number(planId),
            duration_days: duration,
            note: note.trim() || null,
          })
          assignedCount += 1
          zugewiesen.push(user.username)
        } catch (err: unknown) {
          lastError = err
          break
        }
      }
      if (zugewiesen.length > 0) {
        setSelectedUsers((current) =>
          current.filter((user) => !zugewiesen.includes(user.username)),
        )
      }
      if (assignedCount > 0) {
        if (selectedUsers.length === 1) {
          toast.success(t('passes.admin.assignSuccess', { username: selectedUsers[0].username }))
        } else {
          toast.success(t('passes.admin.assignSuccessMulti', { count: assignedCount }))
        }
        onAssigned()
      }
      if (lastError) {
        toast.error(
          lastError instanceof SanitizedApiError
            ? lastError.message
            : t('common.saveFailed'),
        )
        return
      }
      onOpenChange(false)
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg" aria-labelledby="assign-plan-title">
        <DialogHeader>
          <DialogTitle id="assign-plan-title">{t('passes.admin.assignTitle')}</DialogTitle>
        </DialogHeader>

        <form onSubmit={(e) => void handleSubmit(e)}>
          <div className="space-y-4 p-6">
            <SuchMehrfachauswahl
              inputId="assign-plan-username"
              inputLabel={t('passes.admin.assignUsername')}
              placeholder={t('passes.admin.assignUsernamePlaceholder')}
              searchValue={username}
              onSearchChange={setUsername}
              options={userOptions}
              selected={selectedOptions}
              onToggle={toggleUser}
              onRemove={(value) =>
                setSelectedUsers((current) => current.filter((u) => u.username !== value))
              }
              emptyText={t('passes.admin.assignNoResults')}
              selectedLabel={t('passes.admin.assignSelected')}
              removeLabel={(option) => t('passes.admin.assignRemoveUser', { username: option.label })}
              disabled={saving}
              maxResults={20}
              inputMaxLength={64}
            />

            <div>
              <label
                htmlFor="pass-assign-plan"
                className="mb-1 block text-sm font-medium text-foreground"
              >
                {t('passes.admin.assignSelectPlan')}
              </label>
              <Dropdown
                id="pass-assign-plan"
                aria-label={t('passes.admin.assignSelectPlan')}
                value={planId}
                onChange={setPlanId}
                options={assignablePlans.map((p) => ({
                  value: String(p.id),
                  label: p.name,
                }))}
              />
            </div>

            <Input
              label={t('passes.admin.assignDurationDays')}
              type="number"
              min={1}
              max={3650}
              value={durationDays}
              placeholder={t('passes.admin.assignUnlimitedPlaceholder')}
              onChange={(e) => setDurationDays(e.target.value)}
            />

            <Input
              label={t('passes.admin.assignNote')}
              value={note}
              onChange={(e) => setNote(e.target.value)}
              maxLength={500}
            />
          </div>

          <DialogFooter>
            <Button
              type="button"
              variant="ghost"
              disabled={saving}
              onClick={() => onOpenChange(false)}
            >
              {t('common.cancel')}
            </Button>
            <Button
              type="submit"
              variant="primary"
              disabled={saving || selectedUsers.length === 0 || !planId}
            >
              {saving ? t('common.saving') : t('passes.admin.assignSubmit')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

export interface RevokePlanDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  subscriber: PassAdminSubscriberEntry | null
  onRevoked: () => void
}

export function RevokePlanDialog({
  open,
  onOpenChange,
  subscriber,
  onRevoked,
}: RevokePlanDialogProps) {
  const { t } = useTranslation()
  const [reason, setReason] = useState('')
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (open) {
      setReason('')
      setSaving(false)
    }
  }, [open, subscriber?.subscription_id])

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!subscriber || reason.trim().length < 3 || saving) return
    setSaving(true)
    try {
      await revokePassPlanAdmin({
        username: subscriber.username,
        reason: reason.trim(),
      })
      toast.success(t('passes.admin.revokeSuccess', { username: subscriber.username }))
      onOpenChange(false)
      onRevoked()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('common.saveFailed'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md" aria-labelledby="revoke-plan-title">
        <DialogHeader>
          <DialogTitle id="revoke-plan-title">
            {t('passes.admin.revokeTitle', { username: subscriber?.username ?? '' })}
          </DialogTitle>
        </DialogHeader>

        <form onSubmit={(e) => void handleSubmit(e)}>
          <div className="space-y-4 p-6">
            <p className="text-xs text-on-surface-variant">
              {t('passes.admin.revokeHint', { plan: subscriber?.plan_name ?? '' })}
            </p>
            <Input
              label={t('passes.admin.revokeReason')}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              minLength={3}
              maxLength={500}
              required
            />
          </div>
          <DialogFooter>
            <Button
              type="button"
              variant="ghost"
              disabled={saving}
              onClick={() => onOpenChange(false)}
            >
              {t('common.cancel')}
            </Button>
            <Button
              type="submit"
              variant="destructive"
              disabled={saving || reason.trim().length < 3}
            >
              {saving ? t('common.saving') : t('passes.admin.revokeSubmit')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

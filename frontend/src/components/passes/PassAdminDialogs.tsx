import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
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
} from '@maunting/ui'
import {
  assignPassPlanAdmin,
  createPassPlanAdmin,
  revokePassPlanAdmin,
  searchPassUsersAdmin,
  updatePassPlanAdmin,
  type PassAdminSubscriberEntry,
  type PassPlanDto,
  type PassPlanWritePayload,
  type PassUserLookupEntry,
} from '@/api/passes'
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

export interface PlanFormDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  initial: PassPlanDto | null
  onSaved: () => void
}

export function PlanFormDialog({
  open,
  onOpenChange,
  initial,
  onSaved,
}: PlanFormDialogProps) {
  const { t } = useTranslation()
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

  const [aiMonthlyTokens, setAiMonthlyTokens] = useState('2000000')
  const [aiDailyTokens, setAiDailyTokens] = useState('200000')
  const [aiRealtimeMin, setAiRealtimeMin] = useState('45')
  const [aiRouterOnly, setAiRouterOnly] = useState(false)
  const [aiSoftCap, setAiSoftCap] = useState(true)

  const [vaultQuotaMb, setVaultQuotaMb] = useState('1024')
  const [aiMaxProjects, setAiMaxProjects] = useState('5')
  const [aiProjectStorageMb, setAiProjectStorageMb] = useState('512')

  const [maxBackupsPerServer, setMaxBackupsPerServer] = useState('5')
  const [maxBackupStorageMb, setMaxBackupStorageMb] = useState('51200')
  const [autoBackupsEnabled, setAutoBackupsEnabled] = useState(true)
  const [maxLifetimeServers, setMaxLifetimeServers] = useState('3')

  const [maxTeamsOwned, setMaxTeamsOwned] = useState('5')
  const [maxTeamMembers, setMaxTeamMembers] = useState('15')

  const [canAnimated, setCanAnimated] = useState(true)
  const [canCustomUpload, setCanCustomUpload] = useState(true)
  const [maxCustomCosmetics, setMaxCustomCosmetics] = useState(5)
  const [includesCatalog, setIncludesCatalog] = useState(false)
  const [profileBadgeText, setProfileBadgeText] = useState('')
  const [saving, setSaving] = useState(false)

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
      setAiMonthlyTokens(
        initial.ai_monthly_token_limit != null ? String(initial.ai_monthly_token_limit) : '',
      )
      setAiDailyTokens(
        initial.ai_daily_token_limit != null ? String(initial.ai_daily_token_limit) : '',
      )
      setAiRealtimeMin(
        initial.ai_monthly_realtime_minutes_limit != null
          ? String(initial.ai_monthly_realtime_minutes_limit)
          : '',
      )
      setAiRouterOnly(Boolean(initial.ai_router_only))
      setAiSoftCap(Boolean(initial.ai_soft_cap_downgrade))
      setVaultQuotaMb(initial.vault_quota_mb != null ? String(initial.vault_quota_mb) : '')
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
      setAutoBackupsEnabled(Boolean(initial.auto_backups_enabled))
      setMaxLifetimeServers(
        initial.max_active_lifetime_servers != null
          ? String(initial.max_active_lifetime_servers)
          : '',
      )
      setMaxTeamsOwned(initial.max_teams_owned != null ? String(initial.max_teams_owned) : '')
      setMaxTeamMembers(initial.max_team_members != null ? String(initial.max_team_members) : '')
      setCanAnimated(Boolean(initial.can_use_animated_cosmetics))
      setCanCustomUpload(Boolean(initial.can_upload_custom_cosmetics))
      setMaxCustomCosmetics(initial.max_custom_cosmetics ?? 0)
      setIncludesCatalog(Boolean(initial.includes_catalog_cosmetics))
      setProfileBadgeText(initial.profile_badge_text ?? '')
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
      setAiMonthlyTokens('2000000')
      setAiDailyTokens('200000')
      setAiRealtimeMin('45')
      setAiRouterOnly(false)
      setAiSoftCap(true)
      setVaultQuotaMb('1024')
      setAiMaxProjects('5')
      setAiProjectStorageMb('512')
      setMaxBackupsPerServer('5')
      setMaxBackupStorageMb('51200')
      setAutoBackupsEnabled(true)
      setMaxLifetimeServers('3')
      setMaxTeamsOwned('5')
      setMaxTeamMembers('15')
      setCanAnimated(true)
      setCanCustomUpload(true)
      setMaxCustomCosmetics(5)
      setIncludesCatalog(false)
      setProfileBadgeText('')
    }
  }, [open, initial])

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
      ai_five_hour_token_limit: initial?.ai_five_hour_token_limit ?? null,
      ai_daily_token_limit: parseOptionalInt(aiDailyTokens),
      ai_weekly_token_limit: initial?.ai_weekly_token_limit ?? null,
      ai_monthly_token_limit: parseOptionalInt(aiMonthlyTokens),
      ai_monthly_realtime_minutes_limit: parseOptionalInt(aiRealtimeMin),
      ai_monthly_dictation_minutes_limit: initial?.ai_monthly_dictation_minutes_limit ?? null,
      ai_max_reasoning_effort: initial?.ai_max_reasoning_effort ?? 2,
      ai_max_memory_entries: initial?.ai_max_memory_entries ?? 200,
      ai_max_attachment_storage_mb: initial?.ai_max_attachment_storage_mb ?? 256,
      ai_router_only: aiRouterOnly,
      ai_soft_cap_downgrade: aiSoftCap,
      ai_allow_all_models: initial?.ai_allow_all_models ?? true,
      ai_allowed_models: initial?.ai_allowed_models ?? null,
      vault_quota_mb: parseOptionalInt(vaultQuotaMb),
      ai_max_projects: parseOptionalInt(aiMaxProjects),
      ai_project_storage_mb: parseOptionalInt(aiProjectStorageMb),
      frontend_max_cpu_cores: initial?.frontend_max_cpu_cores ?? 2,
      frontend_max_memory_mb: initial?.frontend_max_memory_mb ?? 4096,
      frontend_build_timeout_seconds: initial?.frontend_build_timeout_seconds ?? 900,
      frontend_max_concurrent_builds: initial?.frontend_max_concurrent_builds ?? 2,
      frontend_max_previews_per_server: initial?.frontend_max_previews_per_server ?? 5,
      max_backups_per_server: parseOptionalInt(maxBackupsPerServer),
      max_backup_storage_mb: parseOptionalInt(maxBackupStorageMb),
      auto_backups_enabled: autoBackupsEnabled,
      max_active_lifetime_servers: parseOptionalInt(maxLifetimeServers),
      max_teams_owned: parseOptionalInt(maxTeamsOwned),
      max_team_members: parseOptionalInt(maxTeamMembers),
      can_use_animated_cosmetics: canAnimated,
      can_upload_custom_cosmetics: canCustomUpload,
      max_custom_cosmetics: canCustomUpload ? Math.max(0, maxCustomCosmetics) : 0,
      includes_catalog_cosmetics: includesCatalog,
      profile_badge_text: profileBadgeText.trim() || null,
    }

    try {
      if (initial) {
        await updatePassPlanAdmin(initial.id, payload)
        toast.success(t('passes.admin.planUpdated'))
      } else {
        await createPassPlanAdmin(payload)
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

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl" aria-labelledby="plan-dialog-title">
        <DialogHeader>
          <DialogTitle id="plan-dialog-title">
            {initial ? t('passes.admin.editPlanTitle', { name: initial.name }) : t('passes.admin.createPlanTitle')}
          </DialogTitle>
        </DialogHeader>

        <form onSubmit={(e) => void handleSubmit(e)}>
          <div className="max-h-[72vh] space-y-5 overflow-y-auto p-6 text-sm">
            {/* Basis & Preise */}
            <section className="space-y-3 rounded-xl border border-outline-variant/25 bg-surface-container-low/60 p-4">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                {t('passes.admin.sectionBasic')}
              </h3>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <Input
                  label={t('passes.admin.fieldName')}
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  maxLength={120}
                  required
                />
                <Input
                  label={t('passes.admin.fieldBadge')}
                  value={badgeLabel}
                  onChange={(e) => setBadgeLabel(e.target.value)}
                  maxLength={64}
                />
              </div>
              <Input
                label={t('passes.admin.fieldTagline')}
                value={tagline}
                onChange={(e) => setTagline(e.target.value)}
                maxLength={200}
              />
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <Input
                  label={t('passes.admin.fieldMonthlyPrice')}
                  type="number"
                  step="0.01"
                  min={0}
                  disabled={Boolean(initial?.is_default_free)}
                  value={monthlyEuro}
                  onChange={(e) => setMonthlyEuro(e.target.value)}
                />
                <Input
                  label={t('passes.admin.fieldYearlyPrice')}
                  type="number"
                  step="0.01"
                  min={0}
                  disabled={Boolean(initial?.is_default_free)}
                  value={yearlyEuro}
                  placeholder={t('passes.admin.optionalPlaceholder')}
                  onChange={(e) => setYearlyEuro(e.target.value)}
                />
                <div>
                  <label
                    htmlFor="pass-plan-sort-order"
                    className="mb-1 block text-xs font-medium text-on-surface-variant"
                  >
                    {t('passes.admin.fieldSortOrder')}
                  </label>
                  <NumberStepper
                    id="pass-plan-sort-order"
                    min={0}
                    max={1000}
                    value={sortOrder}
                    onValueChange={(v) => setSortOrder(Math.max(0, Number(v) || 0))}
                  />
                </div>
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

            {/* KI-Kontingent */}
            <section className="space-y-3 rounded-xl border border-outline-variant/25 bg-surface-container-low/60 p-4">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                {t('passes.admin.sectionAi')}
              </h3>
              <p className="text-xs text-on-surface-variant">{t('passes.admin.emptyUnlimitedHint')}</p>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <Input
                  label={t('passes.admin.fieldAiMonthly')}
                  type="number"
                  min={0}
                  value={aiMonthlyTokens}
                  placeholder={t('passes.unlimited')}
                  onChange={(e) => setAiMonthlyTokens(e.target.value)}
                />
                <Input
                  label={t('passes.admin.fieldAiDaily')}
                  type="number"
                  min={0}
                  value={aiDailyTokens}
                  placeholder={t('passes.unlimited')}
                  onChange={(e) => setAiDailyTokens(e.target.value)}
                />
                <Input
                  label={t('passes.admin.fieldAiRealtime')}
                  type="number"
                  min={0}
                  value={aiRealtimeMin}
                  placeholder={t('passes.unlimited')}
                  onChange={(e) => setAiRealtimeMin(e.target.value)}
                />
              </div>
              <div className="flex flex-wrap gap-6">
                <label className="flex items-center gap-2 text-xs font-medium text-on-surface">
                  <Switch
                    checked={aiRouterOnly}
                    onCheckedChange={setAiRouterOnly}
                    aria-label={t('passes.admin.fieldAiRouterOnly')}
                  />
                  <span>{t('passes.admin.fieldAiRouterOnly')}</span>
                </label>
                <label className="flex items-center gap-2 text-xs font-medium text-on-surface">
                  <Switch
                    checked={aiSoftCap}
                    onCheckedChange={setAiSoftCap}
                    aria-label={t('passes.admin.fieldAiSoftCap')}
                  />
                  <span>{t('passes.admin.fieldAiSoftCap')}</span>
                </label>
              </div>
            </section>

            {/* Speicher */}
            <section className="space-y-3 rounded-xl border border-outline-variant/25 bg-surface-container-low/60 p-4">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                {t('passes.admin.sectionStorage')}
              </h3>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                {vaultEnabled && (
                  <Input
                    label={t('passes.admin.fieldVaultMb')}
                    type="number"
                    min={0}
                    value={vaultQuotaMb}
                    placeholder={t('passes.unlimited')}
                    onChange={(e) => setVaultQuotaMb(e.target.value)}
                  />
                )}
                <Input
                  label={t('passes.admin.fieldAiProjects')}
                  type="number"
                  min={0}
                  value={aiMaxProjects}
                  placeholder={t('passes.unlimited')}
                  onChange={(e) => setAiMaxProjects(e.target.value)}
                />
                <Input
                  label={t('passes.admin.fieldAiProjectMb')}
                  type="number"
                  min={0}
                  value={aiProjectStorageMb}
                  placeholder={t('passes.unlimited')}
                  onChange={(e) => setAiProjectStorageMb(e.target.value)}
                />
              </div>
            </section>

            {/* Server-Backups, Lifetime & Teams */}
            <section className="space-y-3 rounded-xl border border-outline-variant/25 bg-surface-container-low/60 p-4">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                {t('passes.admin.sectionServers')}
              </h3>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <Input
                  label={t('passes.admin.fieldBackupSlots')}
                  type="number"
                  min={1}
                  value={maxBackupsPerServer}
                  placeholder={t('passes.unlimited')}
                  onChange={(e) => setMaxBackupsPerServer(e.target.value)}
                />
                <Input
                  label={t('passes.admin.fieldBackupStorageMb')}
                  type="number"
                  min={0}
                  value={maxBackupStorageMb}
                  placeholder={t('passes.unlimited')}
                  onChange={(e) => setMaxBackupStorageMb(e.target.value)}
                />
                <Input
                  label={t('passes.admin.fieldLifetimeSlots')}
                  type="number"
                  min={0}
                  value={maxLifetimeServers}
                  placeholder={t('passes.unlimited')}
                  onChange={(e) => setMaxLifetimeServers(e.target.value)}
                />
              </div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <Input
                  label={t('passes.admin.fieldMaxTeams')}
                  type="number"
                  min={0}
                  value={maxTeamsOwned}
                  placeholder={t('passes.unlimited')}
                  onChange={(e) => setMaxTeamsOwned(e.target.value)}
                />
                <Input
                  label={t('passes.admin.fieldMaxTeamMembers')}
                  type="number"
                  min={1}
                  value={maxTeamMembers}
                  placeholder={t('passes.unlimited')}
                  onChange={(e) => setMaxTeamMembers(e.target.value)}
                />
              </div>
              <label className="flex items-center gap-2 text-xs font-medium text-on-surface">
                <Switch
                  checked={autoBackupsEnabled}
                  onCheckedChange={setAutoBackupsEnabled}
                  aria-label={t('passes.admin.fieldAutoBackups')}
                />
                <span>{t('passes.admin.fieldAutoBackups')}</span>
              </label>
            </section>

            {/* Profil & Kosmetik */}
            <section className="space-y-3 rounded-xl border border-outline-variant/25 bg-surface-container-low/60 p-4">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                {t('passes.admin.sectionCosmetics')}
              </h3>
              <div className="flex flex-wrap gap-6">
                <label className="flex items-center gap-2 text-xs font-medium text-on-surface">
                  <Switch
                    checked={canAnimated}
                    onCheckedChange={setCanAnimated}
                    aria-label={t('passes.admin.fieldAnimatedCosmetics')}
                  />
                  <span>{t('passes.admin.fieldAnimatedCosmetics')}</span>
                </label>
                <label className="flex items-center gap-2 text-xs font-medium text-on-surface">
                  <Switch
                    checked={includesCatalog}
                    onCheckedChange={setIncludesCatalog}
                    aria-label={t('passes.admin.fieldIncludesCatalog')}
                  />
                  <span>{t('passes.admin.fieldIncludesCatalog')}</span>
                </label>
                <label className="flex items-center gap-2 text-xs font-medium text-on-surface">
                  <Switch
                    checked={canCustomUpload}
                    onCheckedChange={setCanCustomUpload}
                    aria-label={t('passes.admin.fieldCustomUpload')}
                  />
                  <span>{t('passes.admin.fieldCustomUpload')}</span>
                </label>
              </div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                {canCustomUpload && (
                  <div>
                    <label
                      htmlFor="pass-plan-max-custom"
                      className="mb-1 block text-xs font-medium text-on-surface-variant"
                    >
                      {t('passes.admin.fieldMaxCustomCosmetics')}
                    </label>
                    <NumberStepper
                      id="pass-plan-max-custom"
                      min={0}
                      max={500}
                      value={maxCustomCosmetics}
                      onValueChange={(v) => setMaxCustomCosmetics(Math.max(0, Number(v) || 0))}
                    />
                  </div>
                )}
                <Input
                  label={t('passes.admin.fieldProfileBadge')}
                  value={profileBadgeText}
                  onChange={(e) => setProfileBadgeText(e.target.value)}
                  maxLength={40}
                />
              </div>
            </section>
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
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!open) return
    setUsername('')
    setPlanId(assignablePlans[0] ? String(assignablePlans[0].id) : '')
    setDurationDays('')
    setNote('')
    setSuggestions([])
  }, [open]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!open) return
    let active = true
    const timer = setTimeout(() => {
      searchPassUsersAdmin(username, 8)
        .then((rows) => {
          if (active) setSuggestions(rows)
        })
        .catch((err) => {
          still(err, 'AssignPlanDialog.searchUsers')
        })
    }, 180)
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [open, username])

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!username.trim() || !planId || saving) return
    setSaving(true)
    try {
      const days = durationDays.trim() ? Number(durationDays.trim()) : null
      await assignPassPlanAdmin({
        username: username.trim(),
        plan_id: Number(planId),
        duration_days: days && Number.isFinite(days) && days > 0 ? Math.floor(days) : null,
        note: note.trim() || null,
      })
      toast.success(t('passes.admin.assignSuccess', { username: username.trim() }))
      onOpenChange(false)
      onAssigned()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('common.saveFailed'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md" aria-labelledby="assign-plan-title">
        <DialogHeader>
          <DialogTitle id="assign-plan-title">{t('passes.admin.assignTitle')}</DialogTitle>
        </DialogHeader>

        <form onSubmit={(e) => void handleSubmit(e)}>
          <div className="space-y-4 p-6">
            <div className="space-y-2">
              <Input
                label={t('passes.admin.assignUsername')}
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder={t('passes.admin.assignUsernamePlaceholder')}
                maxLength={64}
                required
              />
              {suggestions.length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {suggestions.map((u) => (
                    <Button
                      key={u.username}
                      type="button"
                      size="sm"
                      variant={
                        username.trim().toLowerCase() === u.username.toLowerCase()
                          ? 'primary'
                          : 'ghost'
                      }
                      onClick={() => setUsername(u.username)}
                    >
                      {u.username}
                      {u.current_plan_name ? ` (${u.current_plan_name})` : ''}
                    </Button>
                  ))}
                </div>
              )}
            </div>

            <div>
              <label
                htmlFor="pass-assign-plan"
                className="mb-1 block text-xs font-medium text-on-surface-variant"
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
              disabled={saving || !username.trim() || !planId}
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

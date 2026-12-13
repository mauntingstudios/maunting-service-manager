import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Info, X } from 'lucide-react'
import {
  Button,
  DateTimePicker,
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Dropdown,
  IconPicker,
  Input,
  NumberStepper,
  Switch,
  Textarea,
} from '@maunting/ui'
import {
  createPassAdmin,
  createQuestAdmin,
  createTierAdmin,
  grantQuestAdmin,
  listCodePoolsAdmin,
  searchPassUsersAdmin,
  updatePassAdmin,
  updateQuestAdmin,
  updateTierAdmin,
  type PassAdminUserOption,
  type PassCodePoolResponse,
  type PassDetailResponse,
  type PassQuestPeriod,
  type PassQuestResponse,
  type PassQuestType,
  type PassRewardType,
  type PassStatus,
  type PassTierResponse,
  type PassTrack,
} from '@/api/passes'
import { SanitizedApiError } from '@/api/client'
import { listCosmeticsAdmin, type CosmeticItemDto } from '@/api/cosmetics'
import { CosmeticPreview } from '@/components/cosmetics/CosmeticPreview'
import { still } from '@/lib/still'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { toast } from '@/stores/toastStore'
import { parseInstantPerks } from './passHelpers'
import {
  findQuestCatalogEntry,
  isCategoryEnabled,
  QUEST_CATEGORY_ORDER,
  QUEST_TYPE_CATALOG,
  type QuestCategoryId,
} from './questCatalog'

function toSlug(raw: string): string {
  const ascii = raw
    .trim()
    .toLowerCase()
    .replace(/ä/g, 'ae')
    .replace(/ö/g, 'oe')
    .replace(/ü/g, 'ue')
    .replace(/ß/g, 'ss')
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[^a-z0-9_-]+/g, '-')
    .replace(/^-+|-+$/g, '')
  return ascii.slice(0, 80)
}

function toLocalInput(iso?: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function toIsoOrNull(val: string): string | null {
  const trimmed = val.trim()
  if (!trimmed) return null
  const d = new Date(trimmed)
  return Number.isNaN(d.getTime()) ? null : d.toISOString()
}

function parsePositiveIntFromRaw(raw: string | null | undefined, keys: string[], fallback: number): number {
  if (!raw) return fallback
  const trimmed = raw.trim()
  if (/^\d+$/.test(trimmed)) {
    const num = Number(trimmed)
    return num > 0 ? num : fallback
  }
  try {
    const parsed = JSON.parse(trimmed) as Record<string, unknown>
    if (parsed && typeof parsed === 'object') {
      for (const k of keys) {
        const val = Number(parsed[k] ?? 0)
        if (Number.isFinite(val) && val > 0) return Math.floor(val)
      }
    }
  } catch {
    return fallback
  }
  return fallback
}

type CouponScope = 'all' | 'plans' | 'addons'
type CouponMode = 'percent' | 'fixed_cents'

interface ParsedCouponSpec {
  mode: CouponMode
  percent: string
  fixedEuro: string
  scope: CouponScope
  minOrderEuro: string
  validDays: string
}

function parseCouponSpec(raw: string | null | undefined): ParsedCouponSpec {
  const defaults: ParsedCouponSpec = {
    mode: 'percent',
    percent: '15',
    fixedEuro: '5.00',
    scope: 'all',
    minOrderEuro: '',
    validDays: '30',
  }
  if (!raw) return defaults
  try {
    const parsed = JSON.parse(raw.trim()) as Record<string, unknown>
    if (!parsed || typeof parsed !== 'object') return defaults
    const isFixed =
      parsed.discount_type === 'fixed_cents' ||
      (parsed.fixed_cents !== undefined && parsed.discount_type !== 'percent')
    const rawPercent = Number(parsed.discount_value ?? parsed.discount_percent ?? parsed.percent ?? parsed.value ?? 15)
    const rawCents = Number(parsed.discount_value ?? parsed.fixed_cents ?? parsed.amount_cents ?? parsed.value ?? 500)
    const rawScope = String(parsed.scope ?? 'all')
    const scope: CouponScope =
      rawScope === 'plans' || rawScope === 'addons' ? rawScope : 'all'
    const minGross = Number(parsed.min_gross_cents ?? 0)
    const validDays = Number(parsed.valid_days ?? 0)
    return {
      mode: isFixed ? 'fixed_cents' : 'percent',
      percent: String(Math.min(99, Math.max(1, Number.isFinite(rawPercent) && rawPercent > 0 ? Math.floor(rawPercent) : 15))),
      fixedEuro: ((Number.isFinite(rawCents) && rawCents > 0 ? rawCents : 500) / 100).toFixed(2),
      scope,
      minOrderEuro: Number.isFinite(minGross) && minGross > 0 ? (minGross / 100).toFixed(2) : '',
      validDays: String(Number.isFinite(validDays) && validDays > 0 ? Math.floor(validDays) : 0),
    }
  } catch {
    return defaults
  }
}

function parseEuroInputToCents(raw: string): number {
  const num = Number(raw.trim().replace(',', '.'))
  if (!Number.isFinite(num) || num <= 0) return 0
  return Math.round(num * 100)
}

export interface PassFormDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  passToEdit: PassDetailResponse | null
  onSaved: (pass: PassDetailResponse) => void
}

export function PassFormDialog({ open, onOpenChange, passToEdit, onSaved }: PassFormDialogProps) {
  const { t, i18n } = useTranslation()
  const pickerLocale = i18n.language?.startsWith('en') ? 'en' : 'de'

  const [title, setTitle] = useState('')
  const [seasonName, setSeasonName] = useState('')
  const [chapterName, setChapterName] = useState('')
  const [tokenName, setTokenName] = useState('Pass-Punkte')
  const [description, setDescription] = useState('')
  const [status, setStatus] = useState<PassStatus>('active')
  const [startsAt, setStartsAt] = useState('')
  const [endsAt, setEndsAt] = useState('')
  const [paidPriceEuro, setPaidPriceEuro] = useState('9.99')
  const [levelPriceEuro, setLevelPriceEuro] = useState('1.99')
  const [maxLevel, setMaxLevel] = useState('50')
  const [xpPerLevel, setXpPerLevel] = useState('100')
  const [dailyCheckinXp, setDailyCheckinXp] = useState('25')
  const [streakBonusXp, setStreakBonusXp] = useState('50')
  const [perkVaultMb, setPerkVaultMb] = useState('0')
  const [perkAiMb, setPerkAiMb] = useState('0')
  const [perkXpMultiplier, setPerkXpMultiplier] = useState('1')
  const [isFeatured, setIsFeatured] = useState(false)
  const [notifyUsers, setNotifyUsers] = useState(true)
  const [formError, setFormError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!open) return
    setFormError(null)
    if (passToEdit) {
      const perks = parseInstantPerks(passToEdit.instant_perks)
      setTitle(passToEdit.title)
      setSeasonName(passToEdit.season_name)
      setChapterName(passToEdit.chapter_name ?? '')
      setTokenName(passToEdit.token_name)
      setDescription(passToEdit.description ?? '')
      setStatus(passToEdit.status)
      setStartsAt(toLocalInput(passToEdit.starts_at))
      setEndsAt(toLocalInput(passToEdit.ends_at))
      setPaidPriceEuro((passToEdit.paid_price_cents / 100).toFixed(2))
      setLevelPriceEuro((passToEdit.level_price_cents / 100).toFixed(2))
      setMaxLevel(String(passToEdit.max_level))
      setXpPerLevel(String(passToEdit.xp_per_level))
      setDailyCheckinXp(String(passToEdit.daily_checkin_xp))
      setStreakBonusXp(String(passToEdit.streak_bonus_xp))
      setPerkVaultMb(String(perks.vaultMb))
      setPerkAiMb(String(perks.aiMb))
      setPerkXpMultiplier(perks.xpMultiplier ? String(perks.xpMultiplier) : '1')
      setIsFeatured(passToEdit.is_featured)
      setNotifyUsers(true)
    } else {
      setTitle('')
      setSeasonName('')
      setChapterName('')
      setTokenName('Pass-Punkte')
      setDescription('')
      setStatus('active')
      setStartsAt('')
      setEndsAt('')
      setPaidPriceEuro('9.99')
      setLevelPriceEuro('1.99')
      setMaxLevel('50')
      setXpPerLevel('100')
      setDailyCheckinXp('25')
      setStreakBonusXp('50')
      setPerkVaultMb('0')
      setPerkAiMb('0')
      setPerkXpMultiplier('1')
      setIsFeatured(false)
      setNotifyUsers(true)
    }
  }, [open, passToEdit])

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setFormError(null)
    const effectiveSlug = toSlug(title)
    if (!title.trim() || !seasonName.trim()) {
      setFormError(t('passes.admin.errors.titleAndSeasonRequired'))
      return
    }
    if (!passToEdit && effectiveSlug.length < 2) {
      setFormError(t('passes.admin.errors.slugInvalid'))
      return
    }
    const startIso = toIsoOrNull(startsAt)
    const endIso = toIsoOrNull(endsAt)
    if (startIso && endIso && new Date(endIso).getTime() <= new Date(startIso).getTime()) {
      setFormError(t('passes.admin.errors.endBeforeStart'))
      return
    }

    const vaultMb = Math.max(0, Math.floor(Number(perkVaultMb) || 0))
    const aiMb = Math.max(0, Math.floor(Number(perkAiMb) || 0))
    const xpMult = Number(perkXpMultiplier) || 1
    const perksPayload: Record<string, unknown> = {}
    if (vaultMb > 0) perksPayload.vault_quota_mb = vaultMb
    if (aiMb > 0) perksPayload.ai_quota_mb = aiMb
    if (xpMult > 1) perksPayload.xp_multiplier = xpMult

    setSaving(true)
    try {
      const paidCents = Math.max(0, Math.round(Number(paidPriceEuro.replace(',', '.')) * 100) || 0)
      const levelCents = Math.max(0, Math.round(Number(levelPriceEuro.replace(',', '.')) * 100) || 0)
      const shared = {
        title: title.trim(),
        season_name: seasonName.trim(),
        chapter_name: chapterName.trim() || null,
        token_name: tokenName.trim() || 'Pass-Punkte',
        description: description.trim() || null,
        status,
        starts_at: startIso,
        ends_at: endIso,
        paid_price_cents: paidCents,
        level_price_cents: levelCents,
        max_level: Math.max(1, Number(maxLevel) || 50),
        xp_per_level: Math.max(1, Number(xpPerLevel) || 100),
        daily_checkin_xp: Math.max(0, Number(dailyCheckinXp) || 0),
        streak_bonus_xp: Math.max(0, Number(streakBonusXp) || 0),
        instant_perks: Object.keys(perksPayload).length > 0 ? perksPayload : null,
        is_featured: isFeatured,
      }
      const saved = passToEdit
        ? await updatePassAdmin(passToEdit.id, { ...shared, notify_users: notifyUsers })
        : await createPassAdmin({ ...shared, slug: effectiveSlug })
      toast.success(t('passes.admin.passSaved'))
      onSaved(saved)
      onOpenChange(false)
    } catch (err: unknown) {
      const message = err instanceof SanitizedApiError ? err.message : t('passes.loadFailed')
      setFormError(message)
      toast.error(message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl max-h-[90dvh]" aria-labelledby="pass-form-title">
        <DialogHeader>
          <DialogTitle id="pass-form-title">
            {passToEdit ? t('passes.admin.editPass') : t('passes.admin.createPass')}
          </DialogTitle>
        </DialogHeader>
        <form onSubmit={(e) => void handleSubmit(e)} className="flex min-h-0 flex-1 flex-col" noValidate>
          <div className="flex-1 space-y-6 overflow-y-auto p-6">
            {formError && (
              <div
                role="alert"
                className="rounded-xl border border-status-destructive/40 bg-status-destructive/10 px-3.5 py-2.5 text-sm text-status-destructive"
              >
                {formError}
              </div>
            )}

            <fieldset className="space-y-4">
              <legend className="font-headline text-xs font-semibold uppercase tracking-wider text-primary">
                {t('passes.admin.fieldsetBasis')}
              </legend>

              <div className="grid gap-3 sm:grid-cols-2">
                <Input
                  label={t('passes.admin.fields.title')}
                  value={title}
                  onChange={(e) => {
                    setTitle(e.target.value)
                    setFormError(null)
                  }}
                  maxLength={160}
                  required
                />
                <Input
                  label={t('passes.admin.fields.seasonName')}
                  value={seasonName}
                  onChange={(e) => {
                    setSeasonName(e.target.value)
                    setFormError(null)
                  }}
                  maxLength={80}
                  required
                />
                <div className="space-y-1.5">
                  <span className="block text-sm font-medium text-on-surface">
                    {t('passes.admin.fields.status')}
                  </span>
                  <Dropdown
                    value={status}
                    onChange={(v) => setStatus(v as PassStatus)}
                    options={(['active', 'draft', 'ended', 'archived'] as const).map((s) => ({
                      value: s,
                      label: t(`passes.status.${s}`),
                    }))}
                    aria-label={t('passes.admin.fields.status')}
                  />
                </div>
                <Input
                  label={t('passes.admin.fields.chapterName')}
                  value={chapterName}
                  onChange={(e) => setChapterName(e.target.value)}
                  maxLength={80}
                />
              </div>

              <div className="grid gap-3 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="block text-sm font-medium text-on-surface">
                      {t('passes.admin.fields.startsAt')}
                    </span>
                    {startsAt && (
                      <button
                        type="button"
                        onClick={() => setStartsAt('')}
                        className="inline-flex items-center gap-1 text-xs text-on-surface-variant hover:text-on-surface"
                        aria-label={t('passes.admin.fields.clearDate')}
                      >
                        <X className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{t('passes.admin.fields.clearDate')}</span>
                      </button>
                    )}
                  </div>
                  <DateTimePicker
                    value={startsAt}
                    onChange={(val) => {
                      setStartsAt(val)
                      setFormError(null)
                    }}
                    locale={pickerLocale}
                    aria-label={t('passes.admin.fields.startsAt')}
                    data-testid="pass-starts-at-picker"
                  />
                </div>

                <div className="space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="block text-sm font-medium text-on-surface">
                      {t('passes.admin.fields.endsAt')}
                    </span>
                    {endsAt && (
                      <button
                        type="button"
                        onClick={() => setEndsAt('')}
                        className="inline-flex items-center gap-1 text-xs text-on-surface-variant hover:text-on-surface"
                        aria-label={t('passes.admin.fields.clearDate')}
                      >
                        <X className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{t('passes.admin.fields.clearDate')}</span>
                      </button>
                    )}
                  </div>
                  <DateTimePicker
                    value={endsAt}
                    onChange={(val) => {
                      setEndsAt(val)
                      setFormError(null)
                    }}
                    locale={pickerLocale}
                    aria-label={t('passes.admin.fields.endsAt')}
                    data-testid="pass-ends-at-picker"
                  />
                </div>
              </div>

              <Textarea
                id="pass-form-description"
                label={t('passes.admin.fields.description')}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                rows={2}
              />
            </fieldset>

            <fieldset className="space-y-4 border-t border-outline-variant/25 pt-5">
              <legend className="font-headline text-xs font-semibold uppercase tracking-wider text-primary">
                {t('passes.admin.fieldsetPricing')}
              </legend>

              <div className="grid gap-3 sm:grid-cols-2">
                <Input
                  label={t('passes.admin.fields.paidPriceEuro')}
                  type="text"
                  inputMode="decimal"
                  value={paidPriceEuro}
                  onChange={(e) => setPaidPriceEuro(e.target.value)}
                />
                <Input
                  label={t('passes.admin.fields.levelPriceEuro')}
                  type="text"
                  inputMode="decimal"
                  value={levelPriceEuro}
                  onChange={(e) => setLevelPriceEuro(e.target.value)}
                />

                <div className="space-y-1.5">
                  <span className="block text-sm font-medium text-on-surface">
                    {t('passes.admin.fields.maxLevel')}
                  </span>
                  <NumberStepper
                    value={maxLevel}
                    onValueChange={setMaxLevel}
                    min={1}
                    max={500}
                    aria-label={t('passes.admin.fields.maxLevel')}
                  />
                </div>

                <div className="space-y-1.5">
                  <span className="block text-sm font-medium text-on-surface">
                    {t('passes.admin.fields.xpPerLevel')}
                  </span>
                  <NumberStepper
                    value={xpPerLevel}
                    onValueChange={setXpPerLevel}
                    min={1}
                    max={100000}
                    step={25}
                    aria-label={t('passes.admin.fields.xpPerLevel')}
                  />
                </div>
              </div>
            </fieldset>

            <fieldset className="space-y-4 border-t border-outline-variant/25 pt-5">
              <legend className="font-headline text-xs font-semibold uppercase tracking-wider text-primary">
                {t('passes.admin.fieldsetCheckin')}
              </legend>

              <div className="grid gap-3 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <span className="block text-sm font-medium text-on-surface">
                    {t('passes.admin.fields.dailyCheckinXp')}
                  </span>
                  <NumberStepper
                    value={dailyCheckinXp}
                    onValueChange={setDailyCheckinXp}
                    min={0}
                    max={10000}
                    step={5}
                    aria-label={t('passes.admin.fields.dailyCheckinXp')}
                  />
                </div>

                <div className="space-y-1.5">
                  <span className="block text-sm font-medium text-on-surface">
                    {t('passes.admin.fields.streakBonusXp')}
                  </span>
                  <NumberStepper
                    value={streakBonusXp}
                    onValueChange={setStreakBonusXp}
                    min={0}
                    max={10000}
                    step={5}
                    aria-label={t('passes.admin.fields.streakBonusXp')}
                  />
                </div>

                <Input
                  label={t('passes.admin.fields.tokenName')}
                  placeholder={t('passes.admin.fields.tokenNamePlaceholder')}
                  value={tokenName}
                  onChange={(e) => setTokenName(e.target.value)}
                  maxLength={64}
                />
              </div>

              <div className="space-y-3 rounded-2xl border border-outline-variant/25 bg-surface-container-low/60 p-4">
                <p className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                  {t('passes.admin.fieldsetPerks')}
                </p>
                <div className="grid gap-3 sm:grid-cols-3">
                  <div className="space-y-1.5">
                    <span className="block text-xs font-medium text-on-surface">
                      {t('passes.admin.fields.perkVaultMb')}
                    </span>
                    <NumberStepper
                      value={perkVaultMb}
                      onValueChange={setPerkVaultMb}
                      min={0}
                      max={100000}
                      step={100}
                      aria-label={t('passes.admin.fields.perkVaultMb')}
                    />
                  </div>
                  <div className="space-y-1.5">
                    <span className="block text-xs font-medium text-on-surface">
                      {t('passes.admin.fields.perkAiMb')}
                    </span>
                    <NumberStepper
                      value={perkAiMb}
                      onValueChange={setPerkAiMb}
                      min={0}
                      max={100000}
                      step={100}
                      aria-label={t('passes.admin.fields.perkAiMb')}
                    />
                  </div>
                  <div className="space-y-1.5">
                    <span className="block text-xs font-medium text-on-surface">
                      {t('passes.admin.fields.perkXpMultiplier')}
                    </span>
                    <Dropdown
                      value={perkXpMultiplier}
                      onChange={setPerkXpMultiplier}
                      options={[
                        { value: '1', label: t('passes.admin.fields.perkXpOptions.none') },
                        { value: '1.25', label: t('passes.admin.fields.perkXpOptions.x125') },
                        { value: '1.5', label: t('passes.admin.fields.perkXpOptions.x150') },
                        { value: '2', label: t('passes.admin.fields.perkXpOptions.x200') },
                      ]}
                      aria-label={t('passes.admin.fields.perkXpMultiplier')}
                    />
                  </div>
                </div>
              </div>

              <div className="grid gap-3 sm:grid-cols-2">
                <label className="flex items-center justify-between gap-3 rounded-xl border border-outline-variant/30 bg-surface-container p-3">
                  <span className="text-sm font-medium text-on-surface">
                    {t('passes.admin.fields.isFeatured')}
                  </span>
                  <Switch
                    checked={isFeatured}
                    onCheckedChange={setIsFeatured}
                    aria-label={t('passes.admin.fields.isFeatured')}
                  />
                </label>
                {passToEdit && (
                  <label className="flex items-center justify-between gap-3 rounded-xl border border-outline-variant/30 bg-surface-container p-3">
                    <span className="text-sm font-medium text-on-surface">
                      {t('passes.admin.fields.notifyUsers')}
                    </span>
                    <Switch
                      checked={notifyUsers}
                      onCheckedChange={setNotifyUsers}
                      aria-label={t('passes.admin.fields.notifyUsers')}
                    />
                  </label>
                )}
              </div>
            </fieldset>
          </div>

          <DialogFooter>
            <Button type="button" variant="secondary" onClick={() => onOpenChange(false)} disabled={saving}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" variant="primary" disabled={saving}>
              {t('common.save')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

export interface TierFormDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  passId: number
  maxLevel: number
  tierToEdit: PassTierResponse | null
  onSaved: () => void
}

export function TierFormDialog({
  open,
  onOpenChange,
  passId,
  maxLevel,
  tierToEdit,
  onSaved,
}: TierFormDialogProps) {
  const { t } = useTranslation()
  const [level, setLevel] = useState('1')
  const [track, setTrack] = useState<PassTrack>('free')
  const [rewardType, setRewardType] = useState<PassRewardType>('badge')
  const [rewardLabel, setRewardLabel] = useState('')
  const [labelEditedManually, setLabelEditedManually] = useState(false)

  // Strukturierte Belohnungsfelder — kein JSON nötig
  const [couponMode, setCouponMode] = useState<CouponMode>('percent')
  const [couponPercent, setCouponPercent] = useState('15')
  const [couponFixedEuro, setCouponFixedEuro] = useState('5.00')
  const [couponScope, setCouponScope] = useState<CouponScope>('all')
  const [couponMinOrderEuro, setCouponMinOrderEuro] = useState('')
  const [couponValidDays, setCouponValidDays] = useState('30')

  const [quotaMb, setQuotaMb] = useState('250')
  const [xpAmount, setXpAmount] = useState('100')
  const [titleValue, setTitleValue] = useState('')
  const [preservedBadgeKey, setPreservedBadgeKey] = useState<string | null>(null)

  const [cosmetics, setCosmetics] = useState<CosmeticItemDto[]>([])
  const [selectedCosmeticId, setSelectedCosmeticId] = useState('')
  const [codePools, setCodePools] = useState<PassCodePoolResponse[]>([])
  const [selectedPoolId, setSelectedPoolId] = useState('')
  const [iconName, setIconName] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!open) return
    if (tierToEdit) {
      setLevel(String(tierToEdit.level))
      setTrack(tierToEdit.track)
      setRewardType(tierToEdit.reward_type)
      setRewardLabel(tierToEdit.reward_label)
      setLabelEditedManually(true)

      const coupon = parseCouponSpec(tierToEdit.reward_value)
      setCouponMode(coupon.mode)
      setCouponPercent(coupon.percent)
      setCouponFixedEuro(coupon.fixedEuro)
      setCouponScope(coupon.scope)
      setCouponMinOrderEuro(coupon.minOrderEuro)
      setCouponValidDays(coupon.validDays)

      setQuotaMb(String(parsePositiveIntFromRaw(tierToEdit.reward_value, ['amount_mb', 'mb', 'value'], 250)))
      setXpAmount(String(parsePositiveIntFromRaw(tierToEdit.reward_value, ['xp', 'amount', 'value'], 100)))

      let extractedTitle = tierToEdit.reward_label
      let extractedBadgeKey: string | null = null
      if (tierToEdit.reward_value) {
        try {
          const parsed = JSON.parse(tierToEdit.reward_value) as Record<string, unknown>
          if (typeof parsed.title === 'string' && parsed.title.trim()) {
            extractedTitle = parsed.title.trim()
          }
          if (typeof parsed.badge_key === 'string' && parsed.badge_key.trim()) {
            extractedBadgeKey = parsed.badge_key.trim()
          }
        } catch {
          if (tierToEdit.reward_type === 'title') {
            extractedTitle = tierToEdit.reward_value
          }
        }
      }
      setTitleValue(tierToEdit.reward_type === 'title' ? extractedTitle : '')
      setPreservedBadgeKey(extractedBadgeKey)

      setSelectedCosmeticId(tierToEdit.cosmetic_id ? String(tierToEdit.cosmetic_id) : '')
      setSelectedPoolId(tierToEdit.code_pool_id ? String(tierToEdit.code_pool_id) : '')
      setIconName(tierToEdit.icon_name ?? null)
    } else {
      setLevel('1')
      setTrack('free')
      setRewardType('badge')
      setRewardLabel('')
      setLabelEditedManually(false)

      setCouponMode('percent')
      setCouponPercent('15')
      setCouponFixedEuro('5.00')
      setCouponScope('all')
      setCouponMinOrderEuro('')
      setCouponValidDays('30')

      setQuotaMb('250')
      setXpAmount('100')
      setTitleValue('')
      setPreservedBadgeKey(null)

      setSelectedCosmeticId('')
      setSelectedPoolId('')
      setIconName(null)
    }
  }, [open, tierToEdit])

  useEffect(() => {
    if (!open || rewardType !== 'cosmetic') return
    let active = true
    void listCosmeticsAdmin()
      .then((rows) => {
        if (active) setCosmetics(Array.isArray(rows) ? rows : [])
      })
      .catch((err) => {
        still(err, 'TierFormDialog.listCosmeticsAdmin')
      })
    return () => {
      active = false
    }
  }, [open, rewardType])

  useEffect(() => {
    if (!open || rewardType !== 'code_pool') return
    let active = true
    void listCodePoolsAdmin()
      .then((rows) => {
        if (active) setCodePools(Array.isArray(rows) ? rows : [])
      })
      .catch((err) => {
        still(err, 'TierFormDialog.listCodePoolsAdmin')
      })
    return () => {
      active = false
    }
  }, [open, rewardType])

  // Schlägt bei neuen Stufen automatisch einen klaren Spielernamen vor, solange nicht manuell editiert.
  useEffect(() => {
    if (!open || labelEditedManually || tierToEdit) return
    if (rewardType === 'coupon') {
      const prefix =
        couponMode === 'percent'
          ? `${Math.min(99, Math.max(1, Number(couponPercent) || 10))} %`
          : `${((parseEuroInputToCents(couponFixedEuro) || 500) / 100).toFixed(2).replace('.', ',')} €`
      setRewardLabel(`${prefix} ${t('passes.rewardTypes.coupon')}`)
    } else if (rewardType === 'vault_quota_mb' || rewardType === 'ai_quota_mb') {
      const mb = Math.max(1, Number(quotaMb) || 250)
      setRewardLabel(`+${mb} MB ${t(`passes.rewardTypes.${rewardType}`)}`)
    } else if (rewardType === 'xp_boost') {
      const xp = Math.max(1, Number(xpAmount) || 100)
      setRewardLabel(`+${xp} XP ${t('passes.rewardTypes.xp_boost')}`)
    } else if (rewardType === 'title' && titleValue.trim()) {
      setRewardLabel(titleValue.trim())
    }
  }, [
    open,
    tierToEdit,
    labelEditedManually,
    rewardType,
    couponMode,
    couponPercent,
    couponFixedEuro,
    quotaMb,
    xpAmount,
    titleValue,
    t,
  ])

  const selectedCosmetic = cosmetics.find((c) => String(c.id) === selectedCosmeticId) ?? null

  const buildRewardValuePayload = (): string | Record<string, unknown> | null => {
    switch (rewardType) {
      case 'cosmetic':
        return { cosmetic_id: Number(selectedCosmeticId) }
      case 'code_pool':
        return { code_pool_id: Number(selectedPoolId) }
      case 'coupon': {
        const spec: Record<string, unknown> = {
          discount_type: couponMode,
          discount_value:
            couponMode === 'percent'
              ? Math.min(99, Math.max(1, Math.floor(Number(couponPercent) || 10)))
              : Math.max(1, parseEuroInputToCents(couponFixedEuro) || 500),
          scope: couponScope,
        }
        const minCents = parseEuroInputToCents(couponMinOrderEuro)
        if (minCents > 0) spec.min_gross_cents = minCents
        const days = Math.floor(Number(couponValidDays) || 0)
        if (days > 0) spec.valid_days = days
        return spec
      }
      case 'vault_quota_mb':
      case 'ai_quota_mb':
        return { amount_mb: Math.max(1, Math.floor(Number(quotaMb) || 250)) }
      case 'xp_boost':
        return { xp: Math.max(1, Math.floor(Number(xpAmount) || 100)) }
      case 'title': {
        const cleanTitle = (titleValue || rewardLabel).trim()
        return cleanTitle ? { title: cleanTitle } : null
      }
      case 'badge':
        return preservedBadgeKey ? { badge_key: preservedBadgeKey } : null
      default:
        return null
    }
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!rewardLabel.trim()) return
    if (rewardType === 'cosmetic' && !selectedCosmeticId) return
    if (rewardType === 'code_pool' && !selectedPoolId) return
    setSaving(true)
    try {
      const payload = {
        level: Math.min(maxLevel, Math.max(1, Number(level) || 1)),
        track,
        reward_type: rewardType,
        reward_label: rewardLabel.trim(),
        reward_value: buildRewardValuePayload(),
        icon_name: iconName,
      }
      if (tierToEdit) {
        await updateTierAdmin(tierToEdit.id, payload)
      } else {
        await createTierAdmin(passId, payload)
      }
      toast.success(t('passes.admin.tierSaved'))
      onSaved()
      onOpenChange(false)
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setSaving(false)
    }
  }

  const scopeLabel =
    couponScope === 'plans'
      ? t('passes.admin.tierFields.couponScopePlans')
      : couponScope === 'addons'
        ? t('passes.admin.tierFields.couponScopeAddons')
        : t('passes.admin.tierFields.couponScopeAll')

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg max-h-[90dvh]" aria-labelledby="tier-form-title">
        <DialogHeader>
          <DialogTitle id="tier-form-title">
            {tierToEdit ? t('passes.admin.editTier') : t('passes.admin.addTier')}
          </DialogTitle>
        </DialogHeader>
        <form onSubmit={(e) => void handleSubmit(e)} className="flex min-h-0 flex-1 flex-col">
          <div className="flex-1 space-y-4 overflow-y-auto p-6">
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <span className="block text-sm font-medium text-on-surface">
                  {t('passes.admin.tierFields.level')}
                </span>
                <NumberStepper
                  value={level}
                  onValueChange={setLevel}
                  min={1}
                  max={maxLevel}
                  aria-label={t('passes.admin.tierFields.level')}
                />
              </div>

              <div className="space-y-1.5">
                <span className="block text-sm font-medium text-on-surface">
                  {t('passes.admin.tierFields.track')}
                </span>
                <Dropdown
                  value={track}
                  onChange={(v) => setTrack(v as PassTrack)}
                  options={[
                    { value: 'free', label: t('passes.tiers.trackFree') },
                    { value: 'paid', label: t('passes.tiers.trackPaid') },
                  ]}
                  aria-label={t('passes.admin.tierFields.track')}
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <span className="block text-sm font-medium text-on-surface">
                {t('passes.admin.tierFields.rewardType')}
              </span>
              <Dropdown
                value={rewardType}
                onChange={(v) => setRewardType(v as PassRewardType)}
                options={(
                  [
                    'badge',
                    'coupon',
                    'vault_quota_mb',
                    'ai_quota_mb',
                    'xp_boost',
                    'title',
                    'cosmetic',
                    'code_pool',
                  ] as const
                ).map((rt) => ({
                  value: rt,
                  label: t(`passes.rewardTypes.${rt}`),
                }))}
                aria-label={t('passes.admin.tierFields.rewardType')}
              />
            </div>

            {rewardType === 'cosmetic' && (
              <div className="space-y-3">
                <div className="space-y-1.5">
                  <span className="block text-sm font-medium text-on-surface">
                    {t('cosmetics.admin.tierSelectLabel')}
                  </span>
                  <Dropdown
                    value={selectedCosmeticId}
                    onChange={(val) => {
                      setSelectedCosmeticId(val)
                      const chosen = cosmetics.find((c) => String(c.id) === val)
                      if (chosen && (!rewardLabel.trim() || !labelEditedManually)) {
                        setRewardLabel(chosen.title)
                      }
                    }}
                    options={cosmetics.map((c) => ({
                      value: String(c.id),
                      label: `${c.title} (${t(`cosmetics.kinds.${c.kind}`)})`,
                    }))}
                    searchable
                    placeholder={t('cosmetics.admin.tierSelectPlaceholder')}
                    emptyText={t('cosmetics.admin.emptyText')}
                    aria-label={t('cosmetics.admin.tierSelectLabel')}
                  />
                </div>
                {selectedCosmetic && (
                  <div className="flex items-center gap-3 rounded-xl border border-outline-variant/25 bg-surface-container-low/60 p-3">
                    <CosmeticPreview
                      kind={selectedCosmetic.kind}
                      assetUrl={selectedCosmetic.asset_url}
                      label={selectedCosmetic.title}
                      size="md"
                    />
                    <div className="min-w-0 text-xs">
                      <p className="font-semibold text-on-surface">{selectedCosmetic.title}</p>
                      <p className="text-on-surface-variant">{t(`cosmetics.kinds.${selectedCosmetic.kind}`)}</p>
                    </div>
                  </div>
                )}
              </div>
            )}

            {rewardType === 'code_pool' && (
              <div className="space-y-1.5">
                <span className="block text-sm font-medium text-on-surface">
                  {t('passes.codePools.tierSelectLabel')}
                </span>
                <Dropdown
                  value={selectedPoolId}
                  onChange={(val) => {
                    setSelectedPoolId(val)
                    const chosen = codePools.find((p) => String(p.id) === val)
                    if (chosen && (!rewardLabel.trim() || !labelEditedManually)) {
                      setRewardLabel(chosen.name)
                    }
                  }}
                  options={codePools.map((p) => ({
                    value: String(p.id),
                    label: t('passes.codePools.selectOption', {
                      name: p.name,
                      available: p.available_codes,
                    }),
                  }))}
                  searchable
                  placeholder={t('passes.codePools.tierSelectPlaceholder')}
                  emptyText={t('passes.codePools.emptyTitle')}
                  aria-label={t('passes.codePools.tierSelectLabel')}
                />
              </div>
            )}

            {rewardType === 'coupon' && (
              <div className="space-y-3 rounded-2xl border border-outline-variant/30 bg-surface-container-low/60 p-4">
                <div className="grid gap-3 sm:grid-cols-2">
                  <div className="space-y-1.5">
                    <span className="block text-sm font-medium text-on-surface">
                      {t('passes.admin.tierFields.couponMode')}
                    </span>
                    <Dropdown
                      value={couponMode}
                      onChange={(v) => setCouponMode(v as CouponMode)}
                      options={[
                        { value: 'percent', label: t('passes.admin.tierFields.couponPercentMode') },
                        { value: 'fixed_cents', label: t('passes.admin.tierFields.couponFixedMode') },
                      ]}
                      aria-label={t('passes.admin.tierFields.couponMode')}
                    />
                  </div>

                  {couponMode === 'percent' ? (
                    <div className="space-y-1.5">
                      <span className="block text-sm font-medium text-on-surface">
                        {t('passes.admin.tierFields.couponPercentAmount')}
                      </span>
                      <NumberStepper
                        value={couponPercent}
                        onValueChange={setCouponPercent}
                        min={1}
                        max={99}
                        step={5}
                        aria-label={t('passes.admin.tierFields.couponPercentAmount')}
                      />
                    </div>
                  ) : (
                    <Input
                      label={t('passes.admin.tierFields.couponFixedEuro')}
                      type="text"
                      inputMode="decimal"
                      value={couponFixedEuro}
                      onChange={(e) => setCouponFixedEuro(e.target.value)}
                    />
                  )}

                  <div className="space-y-1.5 sm:col-span-2">
                    <span className="block text-sm font-medium text-on-surface">
                      {t('passes.admin.tierFields.couponScope')}
                    </span>
                    <Dropdown
                      value={couponScope}
                      onChange={(v) => setCouponScope(v as CouponScope)}
                      options={[
                        { value: 'all', label: t('passes.admin.tierFields.couponScopeAll') },
                        { value: 'plans', label: t('passes.admin.tierFields.couponScopePlans') },
                        { value: 'addons', label: t('passes.admin.tierFields.couponScopeAddons') },
                      ]}
                      aria-label={t('passes.admin.tierFields.couponScope')}
                    />
                  </div>

                  <Input
                    label={t('passes.admin.tierFields.couponMinOrderEuro')}
                    type="text"
                    inputMode="decimal"
                    placeholder="0.00"
                    value={couponMinOrderEuro}
                    onChange={(e) => setCouponMinOrderEuro(e.target.value)}
                  />

                  <div className="space-y-1.5">
                    <span className="block text-sm font-medium text-on-surface">
                      {t('passes.admin.tierFields.couponValidDays')}
                    </span>
                    <NumberStepper
                      value={couponValidDays}
                      onValueChange={setCouponValidDays}
                      min={0}
                      max={3650}
                      step={5}
                      aria-label={t('passes.admin.tierFields.couponValidDays')}
                    />
                  </div>
                </div>

                <p className="rounded-xl border border-outline-variant/25 bg-surface-container px-3 py-2 text-xs text-on-surface-variant">
                  {couponMode === 'percent'
                    ? t('passes.admin.tierFields.couponPreviewPercent', {
                        value: Math.min(99, Math.max(1, Number(couponPercent) || 10)),
                        scope: scopeLabel,
                      })
                    : t('passes.admin.tierFields.couponPreviewFixed', {
                        value: ((parseEuroInputToCents(couponFixedEuro) || 500) / 100).toFixed(2).replace('.', ','),
                        scope: scopeLabel,
                      })}
                </p>
              </div>
            )}

            {(rewardType === 'vault_quota_mb' || rewardType === 'ai_quota_mb') && (
              <div className="space-y-2.5 rounded-2xl border border-outline-variant/30 bg-surface-container-low/60 p-4">
                <span className="block text-sm font-medium text-on-surface">
                  {t('passes.admin.tierFields.quotaAmountMb')}
                </span>
                <NumberStepper
                  value={quotaMb}
                  onValueChange={setQuotaMb}
                  min={1}
                  max={100000}
                  step={50}
                  aria-label={t('passes.admin.tierFields.quotaAmountMb')}
                />
                <div className="flex flex-wrap gap-1.5">
                  {[
                    { val: '100', label: '+100 MB' },
                    { val: '250', label: '+250 MB' },
                    { val: '500', label: '+500 MB' },
                    { val: '1024', label: '+1 GB' },
                  ].map((preset) => (
                    <Button
                      key={preset.val}
                      type="button"
                      size="sm"
                      variant={quotaMb === preset.val ? 'primary' : 'secondary'}
                      onClick={() => setQuotaMb(preset.val)}
                    >
                      {preset.label}
                    </Button>
                  ))}
                </div>
              </div>
            )}

            {rewardType === 'xp_boost' && (
              <div className="space-y-2.5 rounded-2xl border border-outline-variant/30 bg-surface-container-low/60 p-4">
                <span className="block text-sm font-medium text-on-surface">
                  {t('passes.admin.tierFields.xpBoostAmount')}
                </span>
                <NumberStepper
                  value={xpAmount}
                  onValueChange={setXpAmount}
                  min={1}
                  max={100000}
                  step={25}
                  aria-label={t('passes.admin.tierFields.xpBoostAmount')}
                />
                <div className="flex flex-wrap gap-1.5">
                  {['50', '100', '250', '500'].map((val) => (
                    <Button
                      key={val}
                      type="button"
                      size="sm"
                      variant={xpAmount === val ? 'primary' : 'secondary'}
                      onClick={() => setXpAmount(val)}
                    >
                      +{val} XP
                    </Button>
                  ))}
                </div>
              </div>
            )}

            {rewardType === 'title' && (
              <div className="space-y-1.5">
                <Input
                  label={t('passes.admin.tierFields.titleRewardValue')}
                  value={titleValue}
                  onChange={(e) => setTitleValue(e.target.value)}
                  maxLength={120}
                />
                <p className="text-xs text-on-surface-variant">
                  {t('passes.admin.tierFields.titleRewardHint')}
                </p>
              </div>
            )}

            {rewardType === 'badge' && (
              <p className="rounded-xl border border-outline-variant/25 bg-surface-container-low/60 px-3 py-2 text-xs text-on-surface-variant">
                {t('passes.admin.tierFields.badgeHint')}
              </p>
            )}

            <Input
              label={t('passes.admin.tierFields.rewardLabel')}
              value={rewardLabel}
              onChange={(e) => {
                setLabelEditedManually(true)
                setRewardLabel(e.target.value)
              }}
              maxLength={160}
              required
            />

            <IconPicker
              label={t('passes.admin.tierFields.icon')}
              value={iconName}
              onChange={setIconName}
            />
          </div>

          <DialogFooter>
            <Button type="button" variant="secondary" onClick={() => onOpenChange(false)} disabled={saving}>
              {t('common.cancel')}
            </Button>
            <Button
              type="submit"
              variant="primary"
              disabled={
                saving ||
                !rewardLabel.trim() ||
                (rewardType === 'cosmetic' && !selectedCosmeticId) ||
                (rewardType === 'code_pool' && !selectedPoolId)
              }
            >
              {t('common.save')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

export interface QuestFormDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  passId: number
  questToEdit: PassQuestResponse | null
  activeModules?: Record<string, boolean>
  onSaved: () => void
}

const XP_QUICK_CHIPS = ['25', '50', '100', '250'] as const

export function QuestFormDialog({
  open,
  onOpenChange,
  passId,
  questToEdit,
  activeModules,
  onSaved,
}: QuestFormDialogProps) {
  const { t } = useTranslation()
  const socialEnabled = usePublicSettingsStore((s) => s.social_enabled)
  const docsEnabled = usePublicSettingsStore((s) => s.docs_enabled)
  const vaultEnabled = usePublicSettingsStore((s) => s.vault_enabled)
  const shopEnabled = usePublicSettingsStore((s) => s.shop_enabled)
  const notesEnabled = usePublicSettingsStore((s) => s.notes_enabled)
  const calendarEnabled = usePublicSettingsStore((s) => s.calendar_enabled)

  const effectiveModules: Record<string, boolean> = activeModules ?? {
    social: socialEnabled,
    docs: docsEnabled,
    vault: vaultEnabled,
    shop: shopEnabled,
    notes: notesEnabled,
    calendar: calendarEnabled,
    teams: true,
    ai: true,
    server: true,
  }

  const [category, setCategory] = useState<QuestCategoryId>('general')
  const [questType, setQuestType] = useState<PassQuestType>('daily_checkin')
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [textEditedManually, setTextEditedManually] = useState(false)
  const [targetCount, setTargetCount] = useState('1')
  const [xpReward, setXpReward] = useState('50')
  const [maxCompletions, setMaxCompletions] = useState('1')
  const [period, setPeriod] = useState<PassQuestPeriod>('daily')
  const [actionUrl, setActionUrl] = useState('')
  const [actionLabel, setActionLabel] = useState('')
  const [secretCode, setSecretCode] = useState('')
  const [active, setActive] = useState(true)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!open) return
    if (questToEdit) {
      const meta = findQuestCatalogEntry(questToEdit.quest_type)
      setCategory(meta.category)
      setQuestType(questToEdit.quest_type)
      setTitle(questToEdit.title)
      setDescription(questToEdit.description ?? '')
      setTextEditedManually(true)
      setTargetCount(String(Math.max(1, questToEdit.target_count ?? 1)))
      setXpReward(String(questToEdit.xp_reward))
      setMaxCompletions(String(questToEdit.max_completions_per_period))
      setPeriod(questToEdit.period)
      setActionUrl(questToEdit.action_url ?? '')
      setActionLabel(questToEdit.action_label ?? '')
      setSecretCode('')
      setActive(questToEdit.active)
    } else {
      const firstMeta = findQuestCatalogEntry('daily_checkin')
      setCategory(firstMeta.category)
      setQuestType(firstMeta.questType)
      setTitle(t(`passes.admin.questSuggestions.${firstMeta.questType}.title`, { defaultValue: '' }))
      setDescription(t(`passes.admin.questSuggestions.${firstMeta.questType}.description`, { defaultValue: '' }))
      setTextEditedManually(false)
      setTargetCount(String(firstMeta.defaultTargetCount))
      setXpReward(String(firstMeta.defaultXp))
      setMaxCompletions('1')
      setPeriod(firstMeta.defaultPeriod)
      setActionUrl('')
      setActionLabel('')
      setSecretCode('')
      setActive(true)
    }
  }, [open, questToEdit, t])

  const selectedMeta = findQuestCatalogEntry(questType)

  const handleCategoryChange = (nextCategory: QuestCategoryId) => {
    setCategory(nextCategory)
    const firstInCat = QUEST_TYPE_CATALOG.find((e) => e.category === nextCategory)
    if (!firstInCat) return
    setQuestType(firstInCat.questType)
    if (!questToEdit) {
      setTargetCount(String(firstInCat.defaultTargetCount))
      setXpReward(String(firstInCat.defaultXp))
      setPeriod(firstInCat.defaultPeriod)
      if (!textEditedManually) {
        setTitle(t(`passes.admin.questSuggestions.${firstInCat.questType}.title`, { defaultValue: '' }))
        setDescription(t(`passes.admin.questSuggestions.${firstInCat.questType}.description`, { defaultValue: '' }))
      }
    }
  }

  const handleQuestTypeChange = (nextType: PassQuestType) => {
    setQuestType(nextType)
    const meta = findQuestCatalogEntry(nextType)
    if (!questToEdit) {
      setTargetCount(String(meta.defaultTargetCount))
      setXpReward(String(meta.defaultXp))
      setPeriod(meta.defaultPeriod)
      if (!textEditedManually) {
        setTitle(t(`passes.admin.questSuggestions.${nextType}.title`, { defaultValue: '' }))
        setDescription(t(`passes.admin.questSuggestions.${nextType}.description`, { defaultValue: '' }))
      }
    }
  }

  const categoryOptions = QUEST_CATEGORY_ORDER.filter(
    (cat) => cat === category || isCategoryEnabled(cat, effectiveModules),
  ).map((cat) => ({
    value: cat,
    label: t(`passes.admin.questCategories.${cat}`),
  }))

  const typeOptions = QUEST_TYPE_CATALOG.filter((e) => e.category === category).map((e) => ({
    value: e.questType,
    label: t(`passes.quests.types.${e.questType}`),
  }))

  const safeTargetCount = selectedMeta.supportsTargetCount
    ? Math.max(1, Math.min(1000, Number(targetCount) || 1))
    : 1
  const safeXp = Math.max(1, Number(xpReward) || 50)
  const safeMaxComp = Math.max(1, Number(maxCompletions) || 1)

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!title.trim()) return
    setSaving(true)
    try {
      const payload = {
        title: title.trim(),
        description: description.trim() || null,
        quest_type: questType,
        required_module: selectedMeta.requiredModule,
        xp_reward: safeXp,
        target_count: safeTargetCount,
        max_completions_per_period: safeMaxComp,
        period,
        active,
        ...(questType === 'link_visit'
          ? {
              action_url: actionUrl.trim(),
              action_label: actionLabel.trim() || null,
            }
          : {}),
        ...(questType === 'secret_code' && secretCode.trim()
          ? { secret_code: secretCode.trim() }
          : {}),
      }
      if (questToEdit) {
        await updateQuestAdmin(questToEdit.id, payload)
      } else {
        await createQuestAdmin(passId, payload)
      }
      toast.success(t('passes.admin.questSaved'))
      onSaved()
      onOpenChange(false)
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setSaving(false)
    }
  }

  const missingLinkUrl = questType === 'link_visit' && !actionUrl.trim().toLowerCase().startsWith('https://')
  const missingSecretOnCreate =
    questType === 'secret_code' &&
    (!questToEdit || !questToEdit.has_secret_code) &&
    secretCode.trim().length < 3

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg max-h-[90dvh]" aria-labelledby="quest-form-title">
        <DialogHeader>
          <DialogTitle id="quest-form-title">
            {questToEdit ? t('passes.admin.editQuest') : t('passes.admin.addQuest')}
          </DialogTitle>
        </DialogHeader>
        <form onSubmit={(e) => void handleSubmit(e)} className="flex min-h-0 flex-1 flex-col">
          <div className="flex-1 space-y-4 overflow-y-auto p-6">
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <span className="block text-sm font-medium text-on-surface">
                  {t('passes.admin.questFields.category')}
                </span>
                <Dropdown
                  value={category}
                  onChange={(v) => handleCategoryChange(v as QuestCategoryId)}
                  options={categoryOptions}
                  aria-label={t('passes.admin.questFields.category')}
                />
              </div>

              <div className="space-y-1.5">
                <span className="block text-sm font-medium text-on-surface">
                  {t('passes.admin.questFields.questType')}
                </span>
                <Dropdown
                  value={questType}
                  onChange={(v) => handleQuestTypeChange(v as PassQuestType)}
                  options={typeOptions}
                  aria-label={t('passes.admin.questFields.questType')}
                />
              </div>
            </div>

            <div className="flex items-start gap-2 rounded-xl border border-outline-variant/25 bg-surface-container-low/60 px-3 py-2 text-xs text-on-surface-variant">
              <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
              <span>{t(`passes.admin.questTypeHints.${questType}`)}</span>
            </div>

            <Input
              label={t('passes.admin.questFields.title')}
              value={title}
              onChange={(e) => {
                setTextEditedManually(true)
                setTitle(e.target.value)
              }}
              maxLength={160}
              required
            />

            <Textarea
              id="quest-form-description"
              label={t('passes.admin.questFields.description')}
              placeholder={t('passes.admin.questFields.descriptionPlaceholder')}
              value={description}
              onChange={(e) => {
                setTextEditedManually(true)
                setDescription(e.target.value)
              }}
              rows={2}
              maxLength={500}
            />

            {questType === 'link_visit' && (
              <div className="space-y-3 rounded-2xl border border-outline-variant/30 bg-surface-container-low/60 p-3.5">
                <Input
                  label={t('passes.admin.questFields.actionUrl')}
                  placeholder="https://discord.gg/..."
                  value={actionUrl}
                  onChange={(e) => setActionUrl(e.target.value)}
                  maxLength={500}
                  required
                />
                <Input
                  label={t('passes.admin.questFields.actionLabel')}
                  placeholder={t('passes.admin.questFields.actionLabelPlaceholder')}
                  value={actionLabel}
                  onChange={(e) => setActionLabel(e.target.value)}
                  maxLength={64}
                />
              </div>
            )}

            {questType === 'secret_code' && (
              <div className="space-y-1.5 rounded-2xl border border-outline-variant/30 bg-surface-container-low/60 p-3.5">
                <Input
                  label={t('passes.admin.questFields.secretCode')}
                  placeholder={
                    questToEdit?.has_secret_code
                      ? t('passes.admin.questFields.secretCodeKeepPlaceholder')
                      : t('passes.admin.questFields.secretCodePlaceholder')
                  }
                  value={secretCode}
                  onChange={(e) => setSecretCode(e.target.value)}
                  maxLength={64}
                  required={!questToEdit || !questToEdit.has_secret_code}
                />
                <p className="text-xs text-on-surface-variant">
                  {t('passes.admin.questFields.secretCodeHint')}
                </p>
              </div>
            )}

            <div className="space-y-2">
              <span className="block text-sm font-medium text-on-surface">
                {t('passes.admin.questFields.xpReward')}
              </span>
              <NumberStepper
                value={xpReward}
                onValueChange={setXpReward}
                min={1}
                max={100000}
                step={10}
                aria-label={t('passes.admin.questFields.xpReward')}
              />
              <div className="flex flex-wrap gap-1.5">
                {XP_QUICK_CHIPS.map((val) => (
                  <Button
                    key={val}
                    type="button"
                    size="sm"
                    variant={xpReward === val ? 'primary' : 'secondary'}
                    onClick={() => setXpReward(val)}
                  >
                    +{val} XP
                  </Button>
                ))}
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              {selectedMeta.supportsTargetCount && (
                <div className="space-y-1.5">
                  <span className="block text-sm font-medium text-on-surface">
                    {t('passes.admin.questFields.targetCount')}
                  </span>
                  <NumberStepper
                    value={targetCount}
                    onValueChange={setTargetCount}
                    min={1}
                    max={1000}
                    aria-label={t('passes.admin.questFields.targetCount')}
                  />
                </div>
              )}

              <div className="space-y-1.5">
                <span className="block text-sm font-medium text-on-surface">
                  {t('passes.admin.questFields.period')}
                </span>
                <Dropdown
                  value={period}
                  onChange={(v) => setPeriod(v as PassQuestPeriod)}
                  options={(['daily', 'weekly', 'season'] as const).map((p) => ({
                    value: p,
                    label: t(`passes.quests.period.${p}`),
                  }))}
                  aria-label={t('passes.admin.questFields.period')}
                />
              </div>

              <div className="space-y-1.5">
                <span className="block text-sm font-medium text-on-surface">
                  {t('passes.admin.questFields.maxCompletions')}
                </span>
                <NumberStepper
                  value={maxCompletions}
                  onValueChange={setMaxCompletions}
                  min={1}
                  max={100}
                  aria-label={t('passes.admin.questFields.maxCompletions')}
                />
              </div>
            </div>

            <label className="flex items-center justify-between gap-3 rounded-xl border border-outline-variant/30 bg-surface-container p-3">
              <span className="text-sm font-medium text-on-surface">
                {t('passes.admin.questFields.active')}
              </span>
              <Switch
                checked={active}
                onCheckedChange={setActive}
                aria-label={t('passes.admin.questFields.active')}
              />
            </label>

            <div className="rounded-xl border border-primary/25 bg-primary/5 px-3.5 py-2.5 text-xs text-on-surface">
              {t('passes.admin.questFields.liveSummary', {
                xp: safeXp,
                target: safeTargetCount,
                max: safeMaxComp,
                period: t(`passes.quests.period.${period}`),
                action: t(`passes.quests.types.${questType}`),
              })}
            </div>
          </div>

          <DialogFooter>
            <Button type="button" variant="secondary" onClick={() => onOpenChange(false)} disabled={saving}>
              {t('common.cancel')}
            </Button>
            <Button
              type="submit"
              variant="primary"
              disabled={saving || !title.trim() || missingLinkUrl || missingSecretOnCreate}
            >
              {t('common.save')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

export interface GrantQuestDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  quest: PassQuestResponse | null
  onGranted: () => void
}

export function GrantQuestDialog({
  open,
  onOpenChange,
  quest,
  onGranted,
}: GrantQuestDialogProps) {
  const { t } = useTranslation()
  const [users, setUsers] = useState<PassAdminUserOption[]>([])
  const [loadingUsers, setLoadingUsers] = useState(false)
  const [selectedUsername, setSelectedUsername] = useState('')
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!open) return
    setSelectedUsername('')
    setLoadingUsers(true)
    void searchPassUsersAdmin('')
      .then((rows) => setUsers(Array.isArray(rows) ? rows : []))
      .catch((err) => {
        still(err, 'GrantQuestDialog.searchPassUsersAdmin')
      })
      .finally(() => setLoadingUsers(false))
  }, [open])

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!quest || !selectedUsername.trim()) return
    setSaving(true)
    try {
      const res = await grantQuestAdmin(quest.id, selectedUsername.trim())
      toast.success(t('passes.admin.questGranted', { xp: res.xp_gained, username: selectedUsername }))
      onGranted()
      onOpenChange(false)
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md" aria-labelledby="grant-quest-title">
        <DialogHeader>
          <DialogTitle id="grant-quest-title">{t('passes.admin.grantQuestTitle')}</DialogTitle>
        </DialogHeader>
        <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4 p-6">
          {quest && (
            <div className="rounded-xl border border-outline-variant/25 bg-surface-container-low/70 px-3.5 py-2.5">
              <p className="text-sm font-semibold text-on-surface">{quest.title}</p>
              <p className="text-xs text-on-surface-variant">
                +{quest.xp_reward} XP · {t(`passes.quests.period.${quest.period}`)}
              </p>
            </div>
          )}

          <div className="space-y-1.5">
            <span className="block text-sm font-medium text-on-surface">
              {t('passes.admin.grantUsername')}
            </span>
            <Dropdown
              value={selectedUsername}
              onChange={setSelectedUsername}
              options={users.map((u) => ({
                value: u.username,
                label: u.display_name ? `${u.username} (${u.display_name})` : u.username,
              }))}
              searchable
              disabled={loadingUsers}
              placeholder={t('passes.admin.selectUserPlaceholder')}
              searchPlaceholder={t('passes.admin.searchUserPlaceholder')}
              emptyText={t('passes.admin.noUsersFound')}
              aria-label={t('passes.admin.grantUsername')}
            />
          </div>

          <DialogFooter className="p-0 pt-2">
            <Button type="button" variant="secondary" onClick={() => onOpenChange(false)} disabled={saving}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" variant="primary" disabled={saving || !selectedUsername.trim()}>
              {t('passes.admin.grantQuestSubmit')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

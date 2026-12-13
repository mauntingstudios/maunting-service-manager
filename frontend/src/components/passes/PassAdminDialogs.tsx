import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { X } from 'lucide-react'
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
  listCodePoolsAdmin,
  updatePassAdmin,
  updateQuestAdmin,
  updateTierAdmin,
  type PassCodePoolResponse,
  type PassDetailResponse,
  type PassQuestModule,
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
import { still } from '@/lib/still'
import { toast } from '@/stores/toastStore'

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

export interface PassFormDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  passToEdit: PassDetailResponse | null
  onSaved: (pass: PassDetailResponse) => void
}

export function PassFormDialog({ open, onOpenChange, passToEdit, onSaved }: PassFormDialogProps) {
  const { t, i18n } = useTranslation()
  const pickerLocale = i18n.language?.startsWith('en') ? 'en' : 'de'

  const [slug, setSlug] = useState('')
  const [slugEdited, setSlugEdited] = useState(false)
  const [title, setTitle] = useState('')
  const [seasonName, setSeasonName] = useState('')
  const [chapterName, setChapterName] = useState('')
  const [tokenName, setTokenName] = useState('Pass-Token')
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
  const [isFeatured, setIsFeatured] = useState(false)
  const [notifyUsers, setNotifyUsers] = useState(true)
  const [formError, setFormError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!open) return
    setFormError(null)
    if (passToEdit) {
      setSlug(passToEdit.slug)
      setSlugEdited(true)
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
      setIsFeatured(passToEdit.is_featured)
      setNotifyUsers(true)
    } else {
      setSlug('')
      setSlugEdited(false)
      setTitle('')
      setSeasonName('')
      setChapterName('')
      setTokenName('Pass-Token')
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
      setIsFeatured(false)
      setNotifyUsers(true)
    }
  }, [open, passToEdit])

  const handleTitleChange = (nextTitle: string) => {
    setTitle(nextTitle)
    setFormError(null)
    if (!passToEdit && !slugEdited) {
      setSlug(toSlug(nextTitle))
    }
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setFormError(null)
    const effectiveSlug = toSlug(slug || title)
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

    setSaving(true)
    try {
      const paidCents = Math.max(0, Math.round(Number(paidPriceEuro.replace(',', '.')) * 100) || 0)
      const levelCents = Math.max(0, Math.round(Number(levelPriceEuro.replace(',', '.')) * 100) || 0)
      const shared = {
        title: title.trim(),
        season_name: seasonName.trim(),
        chapter_name: chapterName.trim() || null,
        token_name: tokenName.trim() || 'Pass-Token',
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
                  onChange={(e) => handleTitleChange(e.target.value)}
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
                {!passToEdit && (
                  <div className="space-y-1">
                    <Input
                      label={t('passes.admin.fields.slug')}
                      value={slug}
                      onChange={(e) => {
                        setSlugEdited(true)
                        setSlug(e.target.value.toLowerCase().replace(/[^a-z0-9_-]/g, ''))
                        setFormError(null)
                      }}
                      maxLength={80}
                    />
                    <p className="text-xs text-on-surface-variant">
                      {t('passes.admin.fields.slugHint')}
                    </p>
                  </div>
                )}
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
                  value={tokenName}
                  onChange={(e) => setTokenName(e.target.value)}
                  maxLength={64}
                />
                <Input
                  label={t('passes.admin.fields.chapterName')}
                  value={chapterName}
                  onChange={(e) => setChapterName(e.target.value)}
                  maxLength={80}
                />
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
  const [rewardValue, setRewardValue] = useState('')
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
      setRewardValue(tierToEdit.reward_value ?? '')
      setSelectedCosmeticId(tierToEdit.cosmetic_id ? String(tierToEdit.cosmetic_id) : '')
      setSelectedPoolId(tierToEdit.code_pool_id ? String(tierToEdit.code_pool_id) : '')
      setIconName(tierToEdit.icon_name ?? null)
    } else {
      setLevel('1')
      setTrack('free')
      setRewardType('badge')
      setRewardLabel('')
      setRewardValue('')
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
        reward_value:
          rewardType === 'cosmetic'
            ? { cosmetic_id: Number(selectedCosmeticId) }
            : rewardType === 'code_pool'
              ? { code_pool_id: Number(selectedPoolId) }
              : rewardValue.trim() || null,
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
              <div className="space-y-1.5">
                <span className="block text-sm font-medium text-on-surface">
                  {t('cosmetics.admin.tierSelectLabel')}
                </span>
                <Dropdown
                  value={selectedCosmeticId}
                  onChange={(val) => {
                    setSelectedCosmeticId(val)
                    const chosen = cosmetics.find((c) => String(c.id) === val)
                    if (chosen && !rewardLabel.trim()) {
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
                    if (chosen && !rewardLabel.trim()) {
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

            <Input
              label={t('passes.admin.tierFields.rewardLabel')}
              value={rewardLabel}
              onChange={(e) => setRewardLabel(e.target.value)}
              maxLength={160}
              required
            />

            {rewardType !== 'cosmetic' && rewardType !== 'code_pool' && (
              <Input
                label={t('passes.admin.tierFields.rewardValue')}
                value={rewardValue}
                onChange={(e) => setRewardValue(e.target.value)}
              />
            )}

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
  onSaved: () => void
}

export function QuestFormDialog({
  open,
  onOpenChange,
  passId,
  questToEdit,
  onSaved,
}: QuestFormDialogProps) {
  const { t } = useTranslation()
  const [title, setTitle] = useState('')
  const [questType, setQuestType] = useState<PassQuestType>('daily_checkin')
  const [requiredModule, setRequiredModule] = useState<string>('none')
  const [xpReward, setXpReward] = useState('50')
  const [maxCompletions, setMaxCompletions] = useState('1')
  const [period, setPeriod] = useState<PassQuestPeriod>('daily')
  const [active, setActive] = useState(true)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!open) return
    if (questToEdit) {
      setTitle(questToEdit.title)
      setQuestType(questToEdit.quest_type)
      setRequiredModule(questToEdit.required_module ?? 'none')
      setXpReward(String(questToEdit.xp_reward))
      setMaxCompletions(String(questToEdit.max_completions_per_period))
      setPeriod(questToEdit.period)
      setActive(questToEdit.active)
    } else {
      setTitle('')
      setQuestType('daily_checkin')
      setRequiredModule('none')
      setXpReward('50')
      setMaxCompletions('1')
      setPeriod('daily')
      setActive(true)
    }
  }, [open, questToEdit])

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!title.trim()) return
    setSaving(true)
    try {
      const payload = {
        title: title.trim(),
        quest_type: questType,
        required_module: requiredModule === 'none' ? null : (requiredModule as PassQuestModule),
        xp_reward: Math.max(1, Number(xpReward) || 50),
        max_completions_per_period: Math.max(1, Number(maxCompletions) || 1),
        period,
        active,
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
            <Input
              label={t('passes.admin.questFields.title')}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              maxLength={160}
              required
            />

            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <span className="block text-sm font-medium text-on-surface">
                  {t('passes.admin.questFields.questType')}
                </span>
                <Dropdown
                  value={questType}
                  onChange={(v) => setQuestType(v as PassQuestType)}
                  options={(
                    [
                      'daily_checkin',
                      'backup_action',
                      'ai_chat',
                      'docs_action',
                      'shop_order',
                      'vault_check',
                      'manual',
                    ] as const
                  ).map((qt) => ({
                    value: qt,
                    label: t(`passes.quests.types.${qt}`),
                  }))}
                  aria-label={t('passes.admin.questFields.questType')}
                />
              </div>

              <div className="space-y-1.5">
                <span className="block text-sm font-medium text-on-surface">
                  {t('passes.admin.questFields.requiredModule')}
                </span>
                <Dropdown
                  value={requiredModule}
                  onChange={setRequiredModule}
                  options={(['none', 'vault', 'docs', 'ai', 'shop', 'social', 'server'] as const).map(
                    (mod) => ({
                      value: mod,
                      label: t(`passes.quests.modules.${mod}`),
                    }),
                  )}
                  aria-label={t('passes.admin.questFields.requiredModule')}
                />
              </div>

              <div className="space-y-1.5">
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

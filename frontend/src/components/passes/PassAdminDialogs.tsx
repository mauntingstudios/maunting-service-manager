import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Button,
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Dropdown,
  IconPicker,
  Input,
  Switch,
  Textarea,
} from '@maunting/ui'
import {
  createPassAdmin,
  createQuestAdmin,
  createTierAdmin,
  updatePassAdmin,
  updateQuestAdmin,
  updateTierAdmin,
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
import { toast } from '@/stores/toastStore'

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
  const { t } = useTranslation()
  const [slug, setSlug] = useState('')
  const [title, setTitle] = useState('')
  const [seasonName, setSeasonName] = useState('')
  const [chapterName, setChapterName] = useState('')
  const [tokenName, setTokenName] = useState('Pass-Token')
  const [description, setDescription] = useState('')
  const [status, setStatus] = useState<PassStatus>('draft')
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
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!open) return
    if (passToEdit) {
      setSlug(passToEdit.slug)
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
      setTitle('')
      setSeasonName('')
      setChapterName('')
      setTokenName('Pass-Token')
      setDescription('')
      setStatus('draft')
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

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!title.trim() || !seasonName.trim() || (!passToEdit && !slug.trim())) return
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
        starts_at: toIsoOrNull(startsAt),
        ends_at: toIsoOrNull(endsAt),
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
        : await createPassAdmin({ ...shared, slug: slug.trim().toLowerCase() })
      toast.success(t('passes.admin.passSaved'))
      onSaved(saved)
      onOpenChange(false)
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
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
        <form onSubmit={(e) => void handleSubmit(e)} className="flex min-h-0 flex-1 flex-col">
          <div className="flex-1 space-y-4 overflow-y-auto p-6">
            <div className="grid gap-3 sm:grid-cols-2">
              {!passToEdit && (
                <Input
                  label={t('passes.admin.fields.slug')}
                  value={slug}
                  onChange={(e) => setSlug(e.target.value.toLowerCase())}
                  maxLength={80}
                  required
                />
              )}
              <Input
                label={t('passes.admin.fields.title')}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                maxLength={160}
                required
              />
              <Input
                label={t('passes.admin.fields.seasonName')}
                value={seasonName}
                onChange={(e) => setSeasonName(e.target.value)}
                maxLength={80}
                required
              />
              <Input
                label={t('passes.admin.fields.chapterName')}
                value={chapterName}
                onChange={(e) => setChapterName(e.target.value)}
                maxLength={80}
              />
              <Input
                label={t('passes.admin.fields.tokenName')}
                value={tokenName}
                onChange={(e) => setTokenName(e.target.value)}
                maxLength={64}
              />
              <label className="space-y-1.5">
                <span className="block text-sm font-medium text-on-surface">
                  {t('passes.admin.fields.status')}
                </span>
                <Dropdown
                  value={status}
                  onChange={(v) => setStatus(v as PassStatus)}
                  options={(['draft', 'active', 'ended', 'archived'] as const).map((s) => ({
                    value: s,
                    label: t(`passes.status.${s}`),
                  }))}
                  aria-label={t('passes.admin.fields.status')}
                />
              </label>
            </div>

            <Textarea
              id="pass-form-description"
              label={t('passes.admin.fields.description')}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={2}
            />

            <div className="grid gap-3 sm:grid-cols-2">
              <Input
                label={t('passes.admin.fields.startsAt')}
                type="datetime-local"
                value={startsAt}
                onChange={(e) => setStartsAt(e.target.value)}
              />
              <Input
                label={t('passes.admin.fields.endsAt')}
                type="datetime-local"
                value={endsAt}
                onChange={(e) => setEndsAt(e.target.value)}
              />
              <Input
                label={t('passes.admin.fields.paidPriceEuro')}
                type="number"
                min="0"
                step="0.01"
                value={paidPriceEuro}
                onChange={(e) => setPaidPriceEuro(e.target.value)}
              />
              <Input
                label={t('passes.admin.fields.levelPriceEuro')}
                type="number"
                min="0"
                step="0.01"
                value={levelPriceEuro}
                onChange={(e) => setLevelPriceEuro(e.target.value)}
              />
              <Input
                label={t('passes.admin.fields.maxLevel')}
                type="number"
                min="1"
                max="500"
                value={maxLevel}
                onChange={(e) => setMaxLevel(e.target.value)}
              />
              <Input
                label={t('passes.admin.fields.xpPerLevel')}
                type="number"
                min="1"
                value={xpPerLevel}
                onChange={(e) => setXpPerLevel(e.target.value)}
              />
              <Input
                label={t('passes.admin.fields.dailyCheckinXp')}
                type="number"
                min="0"
                value={dailyCheckinXp}
                onChange={(e) => setDailyCheckinXp(e.target.value)}
              />
              <Input
                label={t('passes.admin.fields.streakBonusXp')}
                type="number"
                min="0"
                value={streakBonusXp}
                onChange={(e) => setStreakBonusXp(e.target.value)}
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
      setIconName(tierToEdit.icon_name ?? null)
    } else {
      setLevel('1')
      setTrack('free')
      setRewardType('badge')
      setRewardLabel('')
      setRewardValue('')
      setIconName(null)
    }
  }, [open, tierToEdit])

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!rewardLabel.trim()) return
    setSaving(true)
    try {
      const payload = {
        level: Math.min(maxLevel, Math.max(1, Number(level) || 1)),
        track,
        reward_type: rewardType,
        reward_label: rewardLabel.trim(),
        reward_value: rewardValue.trim() || null,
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
              <Input
                label={t('passes.admin.tierFields.level')}
                type="number"
                min="1"
                max={maxLevel}
                value={level}
                onChange={(e) => setLevel(e.target.value)}
                required
              />
              <label className="space-y-1.5">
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
              </label>
            </div>

            <label className="block space-y-1.5">
              <span className="block text-sm font-medium text-on-surface">
                {t('passes.admin.tierFields.rewardType')}
              </span>
              <Dropdown
                value={rewardType}
                onChange={(v) => setRewardType(v as PassRewardType)}
                options={(
                  ['badge', 'coupon', 'vault_quota_mb', 'ai_quota_mb', 'xp_boost', 'title'] as const
                ).map((rt) => ({
                  value: rt,
                  label: t(`passes.rewardTypes.${rt}`),
                }))}
                aria-label={t('passes.admin.tierFields.rewardType')}
              />
            </label>

            <Input
              label={t('passes.admin.tierFields.rewardLabel')}
              value={rewardLabel}
              onChange={(e) => setRewardLabel(e.target.value)}
              maxLength={160}
              required
            />

            <Input
              label={t('passes.admin.tierFields.rewardValue')}
              value={rewardValue}
              onChange={(e) => setRewardValue(e.target.value)}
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
            <Button type="submit" variant="primary" disabled={saving}>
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
              <label className="space-y-1.5">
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
              </label>

              <label className="space-y-1.5">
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
              </label>

              <Input
                label={t('passes.admin.questFields.xpReward')}
                type="number"
                min="1"
                value={xpReward}
                onChange={(e) => setXpReward(e.target.value)}
              />
              <Input
                label={t('passes.admin.questFields.maxCompletions')}
                type="number"
                min="1"
                max="100"
                value={maxCompletions}
                onChange={(e) => setMaxCompletions(e.target.value)}
              />
            </div>

            <label className="block space-y-1.5">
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
            </label>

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

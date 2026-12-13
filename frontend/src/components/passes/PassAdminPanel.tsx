import { useCallback, useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Ban,
  CheckCircle2,
  CreditCard,
  KeyRound,
  LayoutDashboard,
  Layers,
  Pencil,
  Play,
  Plus,
  ShieldAlert,
  Sparkles,
  Square,
  Target,
  Trash2,
  Unlock,
  Users,
  Webhook,
} from 'lucide-react'
import {
  Badge,
  Button,
  Dropdown,
  Spinner,
  TabBar,
  Textarea,
  Zustandsflaeche,
  type TabDef,
} from '@maunting/ui'
import {
  deletePassAdmin,
  deleteQuestAdmin,
  deleteTierAdmin,
  grantPaidPassAdmin,
  listUserRewardsAdmin,
  revokeRewardAdmin,
  searchPassUsersAdmin,
  updatePassAdmin,
  type PassAdminUserOption,
  type PassDetailResponse,
  type PassQuestResponse,
  type PassTierResponse,
  type UserPassRewardResponse,
} from '@/api/passes'
import type { CosmeticKind } from '@/api/cosmetics'
import { SanitizedApiError } from '@/api/client'
import { CosmeticPreview } from '@/components/cosmetics/CosmeticPreview'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'
import {
  GrantQuestDialog,
  PassFormDialog,
  QuestFormDialog,
  TierFormDialog,
} from './PassAdminDialogs'
import { PassCodePoolsTab } from './PassCodePoolsTab'
import { PassCosmeticsTab } from './PassCosmeticsTab'
import { PassWebhooksTab } from './PassWebhooksTab'
import { formatPassCurrency, renderPassRewardIcon, summarizeRewardValue } from './passHelpers'

type AdminSubTabId =
  | 'overview'
  | 'tiers'
  | 'quests'
  | 'cosmetics'
  | 'codePools'
  | 'webhooks'
  | 'users'

export interface PassAdminPanelProps {
  passes: PassDetailResponse[]
  stripeConfigured?: boolean | null
  onOpenShopSetup?: () => void
  onOpenShopCosmetics?: () => void
  onRefresh: () => Promise<void>
}

function statusBadgeVariant(status: PassDetailResponse['status']) {
  if (status === 'active') return 'success'
  if (status === 'draft') return 'info'
  if (status === 'ended') return 'warning'
  return 'default'
}

function formatSchedule(
  startsAt: string | null | undefined,
  endsAt: string | null | undefined,
  locale: string,
  fallback: string,
  t: (key: string, opts?: Record<string, unknown>) => string,
): string {
  if (!startsAt && !endsAt) return fallback
  const fmt = (iso: string) =>
    new Date(iso).toLocaleString(locale, {
      dateStyle: 'short',
      timeStyle: 'short',
    })
  if (startsAt && endsAt) return `${fmt(startsAt)} – ${fmt(endsAt)}`
  if (startsAt) return t('passes.admin.overviewScheduleFrom', { date: fmt(startsAt) })
  return t('passes.admin.overviewScheduleUntil', { date: fmt(endsAt!) })
}

export function PassAdminPanel({
  passes,
  stripeConfigured = null,
  onOpenShopSetup,
  onOpenShopCosmetics,
  onRefresh,
}: PassAdminPanelProps) {
  const { t, i18n } = useTranslation()
  const locale = i18n.language || 'de-DE'

  const [selectedId, setSelectedId] = useState<number | null>(() => passes[0]?.id ?? null)
  const selectedPass = passes.find((p) => p.id === selectedId) ?? passes[0] ?? null
  const [subTab, setSubTab] = useState<AdminSubTabId>('overview')

  const [passDialogOpen, setPassDialogOpen] = useState(false)
  const [editingPass, setEditingPass] = useState<PassDetailResponse | null>(null)

  const [tierDialogOpen, setTierDialogOpen] = useState(false)
  const [editingTier, setEditingTier] = useState<PassTierResponse | null>(null)

  const [questDialogOpen, setQuestDialogOpen] = useState(false)
  const [editingQuest, setEditingQuest] = useState<PassQuestResponse | null>(null)
  const [grantQuestTarget, setGrantQuestTarget] = useState<PassQuestResponse | null>(null)

  const [users, setUsers] = useState<PassAdminUserOption[]>([])
  const [usersLoading, setUsersLoading] = useState(false)
  const [selectedUsername, setSelectedUsername] = useState('')
  const [granting, setGranting] = useState(false)

  const [userRewards, setUserRewards] = useState<UserPassRewardResponse[]>([])
  const [rewardsLoading, setRewardsLoading] = useState(false)
  const [revokingRewardId, setRevokingRewardId] = useState<number | null>(null)
  const [revokeReason, setRevokeReason] = useState('')
  const [revoking, setRevoking] = useState(false)
  const [switchingStatus, setSwitchingStatus] = useState(false)

  const loadUsers = useCallback(async () => {
    setUsersLoading(true)
    try {
      const list = await searchPassUsersAdmin('')
      setUsers(list)
    } catch {
      setUsers([])
    } finally {
      setUsersLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadUsers()
  }, [loadUsers])

  const userDropdownOptions = useMemo(
    () =>
      users.map((u) => ({
        value: u.username,
        label: u.display_name ? `${u.display_name} (@${u.username})` : `@${u.username}`,
      })),
    [users],
  )

  const selectedUser = useMemo(
    () => users.find((u) => u.username === selectedUsername) ?? null,
    [users, selectedUsername],
  )

  const loadRewardsForUser = useCallback(
    async (userId: number) => {
      setRewardsLoading(true)
      try {
        const rewards = await listUserRewardsAdmin(userId)
        setUserRewards(rewards)
      } catch (err: unknown) {
        toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
        setUserRewards([])
      } finally {
        setRewardsLoading(false)
      }
    },
    [t],
  )

  useEffect(() => {
    setRevokingRewardId(null)
    setRevokeReason('')
    if (!selectedUser) {
      setUserRewards([])
      return
    }
    void loadRewardsForUser(selectedUser.id)
  }, [selectedUser, loadRewardsForUser])

  const tiersByLevel = useMemo(() => {
    if (!selectedPass) return []
    const map = new Map<number, { free?: PassTierResponse; paid?: PassTierResponse }>()
    for (const tier of selectedPass.tiers) {
      const entry = map.get(tier.level) ?? {}
      if (tier.track === 'free') entry.free = tier
      else entry.paid = tier
      map.set(tier.level, entry)
    }
    return Array.from(map.entries()).sort((a, b) => a[0] - b[0])
  }, [selectedPass])

  const subTabs: TabDef<AdminSubTabId>[] = useMemo(
    () => [
      { id: 'overview', labelKey: 'passes.admin.subtabs.overview', icon: LayoutDashboard },
      {
        id: 'tiers',
        labelKey: 'passes.admin.subtabs.tiers',
        icon: Layers,
        badge: selectedPass?.tiers.length ?? 0,
      },
      {
        id: 'quests',
        labelKey: 'passes.admin.subtabs.quests',
        icon: Target,
        badge: selectedPass?.quests.length ?? 0,
      },
      { id: 'cosmetics', labelKey: 'passes.admin.subtabs.cosmetics', icon: Sparkles },
      { id: 'codePools', labelKey: 'passes.admin.subtabs.codePools', icon: KeyRound },
      { id: 'webhooks', labelKey: 'passes.admin.subtabs.webhooks', icon: Webhook },
      { id: 'users', labelKey: 'passes.admin.subtabs.users', icon: Users },
    ],
    [selectedPass],
  )

  const handleQuickStatus = async (pass: PassDetailResponse, nextStatus: 'active' | 'ended') => {
    setSwitchingStatus(true)
    try {
      await updatePassAdmin(pass.id, { status: nextStatus, notify_users: nextStatus === 'active' })
      toast.success(t('passes.admin.passSaved'))
      await onRefresh()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setSwitchingStatus(false)
    }
  }

  const handleDeletePass = async (pass: PassDetailResponse) => {
    const ok = await confirm({
      title: t('passes.admin.deletePass'),
      message: t('passes.admin.deletePassConfirm', { title: pass.title }),
      danger: true,
    })
    if (!ok) return
    try {
      await deletePassAdmin(pass.id)
      toast.success(t('passes.admin.passDeleted'))
      setSelectedId(null)
      await onRefresh()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    }
  }

  const handleDeleteTier = async (tierId: number) => {
    try {
      await deleteTierAdmin(tierId)
      toast.success(t('passes.admin.tierDeleted'))
      await onRefresh()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    }
  }

  const handleDeleteQuest = async (questId: number) => {
    try {
      await deleteQuestAdmin(questId)
      toast.success(t('passes.admin.questDeleted'))
      await onRefresh()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    }
  }

  const handleGrantPaid = async () => {
    if (!selectedPass || !selectedUser) return
    setGranting(true)
    try {
      await grantPaidPassAdmin(selectedPass.id, selectedUser.username)
      toast.success(t('passes.admin.grantSuccess'))
      await onRefresh()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setGranting(false)
    }
  }

  const handleRevokeReward = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!revokingRewardId) return
    const cleanReason = revokeReason.trim()
    if (!cleanReason) {
      toast.error(t('passes.admin.revokeReasonRequired'))
      return
    }
    setRevoking(true)
    try {
      await revokeRewardAdmin(revokingRewardId, cleanReason)
      toast.success(t('passes.admin.revokeSuccess'))
      setRevokingRewardId(null)
      setRevokeReason('')
      if (selectedUser) {
        await loadRewardsForUser(selectedUser.id)
      }
      await onRefresh()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setRevoking(false)
    }
  }

  const renderTierSlot = (tier: PassTierResponse) => {
    const valueHint = summarizeRewardValue(tier.reward_type, tier.reward_value)
    return (
      <div className="flex items-center justify-between gap-2 rounded-xl border border-outline-variant/30 bg-surface-container/60 p-3">
        <div className="flex min-w-0 items-center gap-2.5">
          {tier.reward_type === 'cosmetic' && tier.cosmetic_asset_url ? (
            <CosmeticPreview
              kind={(tier.cosmetic_kind as CosmeticKind) ?? 'avatar_frame'}
              assetUrl={tier.cosmetic_asset_url}
              label={tier.reward_label}
              size="sm"
            />
          ) : (
            <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-surface-container-high text-primary">
              {renderPassRewardIcon(tier.icon_name, tier.reward_type)}
            </span>
          )}
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge variant={tier.track === 'paid' ? 'warning' : 'default'}>
                {tier.track === 'paid' ? t('passes.tiers.trackPaid') : t('passes.tiers.trackFree')}
              </Badge>
              <span className="truncate text-xs font-semibold text-on-surface">
                {tier.reward_label}
              </span>
            </div>
            <p className="mt-0.5 truncate text-xs text-on-surface-variant">
              {valueHint ??
                tier.code_pool_name ??
                t(`passes.rewardTypes.${tier.reward_type}`, { defaultValue: tier.reward_type })}
            </p>
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-1">
          <Button
            type="button"
            size="icon"
            variant="ghost"
            aria-label={t('passes.admin.editTier')}
            onClick={() => {
              setEditingTier(tier)
              setTierDialogOpen(true)
            }}
          >
            <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
          </Button>
          <Button
            type="button"
            size="icon"
            variant="ghost"
            aria-label={t('passes.admin.deleteTier')}
            onClick={() => void handleDeleteTier(tier.id)}
          >
            <Trash2 className="h-3.5 w-3.5 text-status-destructive" aria-hidden="true" />
          </Button>
        </div>
      </div>
    )
  }

  return (
    <div className="space-y-6">
      {/* Kompakte Auswahl- und Aktionszeile */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-outline-variant/35 bg-surface-container-low/75 p-4">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-3">
          {passes.length > 0 && (
            <div className="w-72 max-w-full">
              <Dropdown
                value={selectedPass ? String(selectedPass.id) : ''}
                onChange={(val) => setSelectedId(Number(val))}
                options={passes.map((p) => ({
                  value: String(p.id),
                  label: `${p.title} · ${p.season_name}`,
                }))}
                aria-label={t('passes.admin.passesList')}
              />
            </div>
          )}
          {selectedPass && (
            <Badge variant={statusBadgeVariant(selectedPass.status)}>
              {t(`passes.status.${selectedPass.status}`)}
            </Badge>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {selectedPass && selectedPass.status === 'draft' && (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={switchingStatus}
              className="gap-1.5"
              onClick={() => void handleQuickStatus(selectedPass, 'active')}
            >
              <Play className="h-3.5 w-3.5 text-status-success" aria-hidden="true" />
              <span>{t('passes.admin.activatePass')}</span>
            </Button>
          )}
          {selectedPass && selectedPass.status === 'active' && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={switchingStatus}
              className="gap-1.5"
              onClick={() => void handleQuickStatus(selectedPass, 'ended')}
            >
              <Square className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{t('passes.admin.endPass')}</span>
            </Button>
          )}
          {selectedPass && (
            <>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                className="gap-1.5"
                onClick={() => {
                  setEditingPass(selectedPass)
                  setPassDialogOpen(true)
                }}
              >
                <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{t('passes.admin.editPass')}</span>
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="gap-1.5 text-status-destructive hover:text-status-destructive"
                onClick={() => void handleDeletePass(selectedPass)}
              >
                <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{t('passes.admin.deletePass')}</span>
              </Button>
            </>
          )}
          <Button
            type="button"
            variant="primary"
            size="sm"
            className="gap-1.5"
            onClick={() => {
              setEditingPass(null)
              setPassDialogOpen(true)
            }}
          >
            <Plus className="h-4 w-4" aria-hidden="true" />
            <span>{t('passes.admin.createPass')}</span>
          </Button>
        </div>
      </div>

      <div className="space-y-6">
        <div className="border-b border-outline-variant/25 pb-1">
          <TabBar
            tabs={subTabs}
            active={subTab}
            onChange={setSubTab}
            variante="underline"
            einzeilig
            ariaLabel={t('passes.admin.subtabs.aria')}
          />
        </div>

        {!selectedPass &&
        subTab !== 'cosmetics' &&
        subTab !== 'codePools' &&
        subTab !== 'webhooks' ? (
          <Zustandsflaeche
            art="leer"
            titel={t('passes.admin.heading')}
            text={t('passes.admin.selectPassPrompt')}
          />
        ) : (
          <>
            {subTab === 'cosmetics' && (
              <PassCosmeticsTab onOpenShopCosmetics={onOpenShopCosmetics} />
            )}
            {subTab === 'codePools' && <PassCodePoolsTab />}
            {subTab === 'webhooks' && <PassWebhooksTab passes={passes} />}

          {/* 1. Übersicht & Eckdaten */}
          {selectedPass && subTab === 'overview' && (
            <div className="space-y-4">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <div className="rounded-xl border border-outline-variant/30 bg-surface-container-low/75 p-4">
                  <p className="text-xs text-on-surface-variant">{t('passes.admin.overviewTimeframe')}</p>
                  <p className="mt-1 text-sm font-semibold text-on-surface">
                    {formatSchedule(
                      selectedPass.starts_at,
                      selectedPass.ends_at,
                      locale,
                      t('passes.admin.overviewNoDates'),
                      t,
                    )}
                  </p>
                </div>

                <div className="rounded-xl border border-outline-variant/30 bg-surface-container-low/75 p-4">
                  <p className="text-xs text-on-surface-variant">{t('passes.admin.overviewPricing')}</p>
                  <p className="mt-1 text-sm font-semibold text-on-surface tabular-nums">
                    {t('passes.admin.overviewPricingValue', {
                      paid: formatPassCurrency(
                        selectedPass.paid_price_cents,
                        selectedPass.currency,
                        locale,
                      ),
                      level: formatPassCurrency(
                        selectedPass.level_price_cents,
                        selectedPass.currency,
                        locale,
                      ),
                    })}
                  </p>
                </div>

                <div className="rounded-xl border border-outline-variant/30 bg-surface-container-low/75 p-4">
                  <p className="text-xs text-on-surface-variant">{t('passes.admin.overviewProgress')}</p>
                  <p className="mt-1 text-sm font-semibold text-on-surface tabular-nums">
                    {t('passes.admin.overviewProgressValue', {
                      levels: selectedPass.max_level,
                      xp: selectedPass.xp_per_level,
                    })}
                  </p>
                </div>

                <div className="rounded-xl border border-outline-variant/30 bg-surface-container-low/75 p-4">
                  <p className="text-xs text-on-surface-variant">{t('passes.admin.overviewCheckin')}</p>
                  <p className="mt-1 text-sm font-semibold text-on-surface tabular-nums">
                    {t('passes.admin.overviewCheckinValue', {
                      daily: selectedPass.daily_checkin_xp,
                      streak: selectedPass.streak_bonus_xp,
                    })}
                  </p>
                </div>
              </div>

              {stripeConfigured !== null && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-outline-variant/30 bg-surface-container-low/60 p-4">
                  <div className="flex min-w-0 items-center gap-3">
                    <CreditCard className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-semibold text-on-surface">
                          {t('passes.admin.paymentLinkTitle')}
                        </span>
                        <Badge variant={stripeConfigured ? 'success' : 'warning'}>
                          {stripeConfigured
                            ? t('settings.shop.stripe.konfiguriert')
                            : t('settings.shop.stripe.nichtKonfiguriert')}
                        </Badge>
                      </div>
                      <p className="mt-0.5 text-xs text-on-surface-variant">
                        {t('passes.admin.paymentLinkHint')}
                      </p>
                    </div>
                  </div>
                  {onOpenShopSetup && (
                    <Button type="button" size="sm" variant="secondary" onClick={onOpenShopSetup}>
                      {t('passes.admin.openShopPaymentSettings')}
                    </Button>
                  )}
                </div>
              )}
            </div>
          )}

          {/* 2. Stufen & Belohnungen (nach Level gruppiert) */}
          {subTab === 'tiers' && (
            <div className="space-y-4">
              <div className="flex items-center justify-between gap-2">
                <h3 className="font-headline text-sm font-semibold text-on-surface">
                  {t('passes.admin.tiersHeading')}
                </h3>
                <Button
                  type="button"
                  size="sm"
                  variant="primary"
                  className="gap-1.5"
                  onClick={() => {
                    setEditingTier(null)
                    setTierDialogOpen(true)
                  }}
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{t('passes.admin.addTier')}</span>
                </Button>
              </div>

              {tiersByLevel.length === 0 ? (
                <Zustandsflaeche
                  art="leer"
                  titel={t('passes.admin.tiersHeading')}
                  text={t('passes.tiers.empty')}
                />
              ) : (
                <div className="space-y-3">
                  {tiersByLevel.map(([level, pair]) => (
                    <div
                      key={level}
                      className="rounded-2xl border border-outline-variant/30 bg-surface-container-low/70 p-3.5"
                    >
                      <div className="mb-2.5 flex items-center gap-2">
                        <Badge variant="default">
                          {t('passes.tiers.levelLabel', { level })}
                        </Badge>
                      </div>
                      <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
                        {pair.free ? (
                          renderTierSlot(pair.free)
                        ) : (
                          <div className="flex items-center justify-center rounded-xl border border-dashed border-outline-variant/30 p-3 text-xs text-on-surface-variant">
                            {t('passes.admin.emptyTrackFree')}
                          </div>
                        )}
                        {pair.paid ? (
                          renderTierSlot(pair.paid)
                        ) : (
                          <div className="flex items-center justify-center rounded-xl border border-dashed border-outline-variant/30 p-3 text-xs text-on-surface-variant">
                            {t('passes.admin.emptyTrackPaid')}
                          </div>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* 3. Aufgaben */}
          {subTab === 'quests' && (
            <div className="space-y-4">
              <div className="flex items-center justify-between gap-2">
                <h3 className="font-headline text-sm font-semibold text-on-surface">
                  {t('passes.admin.questsHeading')}
                </h3>
                <Button
                  type="button"
                  size="sm"
                  variant="primary"
                  className="gap-1.5"
                  onClick={() => {
                    setEditingQuest(null)
                    setQuestDialogOpen(true)
                  }}
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{t('passes.admin.addQuest')}</span>
                </Button>
              </div>

              {selectedPass.quests.length === 0 ? (
                <Zustandsflaeche
                  art="leer"
                  titel={t('passes.admin.questsHeading')}
                  text={t('passes.quests.empty')}
                />
              ) : (
                <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
                  {selectedPass.quests.map((quest) => (
                    <div
                      key={quest.id}
                      className="flex items-center justify-between gap-3 rounded-xl border border-outline-variant/30 bg-surface-container-low/75 p-3.5"
                    >
                      <div className="min-w-0 space-y-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Badge variant="default">
                            {t(`passes.quests.period.${quest.period}`)}
                          </Badge>
                          <Badge variant="info">
                            {t('passes.quests.xpBadge', { xp: quest.xp_reward })}
                          </Badge>
                          {quest.required_module && (
                            <Badge variant="default">
                              {t(`passes.quests.modules.${quest.required_module}`)}
                            </Badge>
                          )}
                          {!quest.active && (
                            <Badge variant="warning">{t('passes.admin.questInactive')}</Badge>
                          )}
                        </div>
                        <p className="truncate text-sm font-semibold text-on-surface">{quest.title}</p>
                        {quest.description && (
                          <p className="line-clamp-2 text-xs text-on-surface-variant">{quest.description}</p>
                        )}
                        <p className="text-xs text-on-surface-variant">
                          {t(`passes.quests.types.${quest.quest_type}`)}
                          {quest.target_count > 1
                            ? ` · ${t('passes.admin.questTargetSummary', { count: quest.target_count })}`
                            : ''}
                          {' · '}
                          {t('passes.admin.questMaxCount', {
                            count: quest.max_completions_per_period,
                          })}
                        </p>
                      </div>

                      <div className="flex shrink-0 items-center gap-1">
                        {quest.quest_type === 'manual' && quest.active && (
                          <Button
                            type="button"
                            size="sm"
                            variant="secondary"
                            className="gap-1"
                            onClick={() => setGrantQuestTarget(quest)}
                          >
                            <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>{t('passes.admin.grantQuestAction')}</span>
                          </Button>
                        )}
                        <Button
                          type="button"
                          size="icon"
                          variant="ghost"
                          aria-label={t('passes.admin.editQuest')}
                          onClick={() => {
                            setEditingQuest(quest)
                            setQuestDialogOpen(true)
                          }}
                        >
                          <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                        </Button>
                        <Button
                          type="button"
                          size="icon"
                          variant="ghost"
                          aria-label={t('passes.admin.deleteQuest')}
                          onClick={() => void handleDeleteQuest(quest.id)}
                        >
                          <Trash2 className="h-3.5 w-3.5 text-status-destructive" aria-hidden="true" />
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* 4. Einheitliche Benutzerverwaltung (1 Dropdown nach Benutzername -> Freischalten & Belohnungen) */}
          {subTab === 'users' && (
            <div className="space-y-5">
              <div className="max-w-md space-y-1.5">
                <span className="block text-sm font-medium text-on-surface">
                  {t('passes.admin.grantUsername')}
                </span>
                <Dropdown
                  value={selectedUsername}
                  onChange={setSelectedUsername}
                  options={userDropdownOptions}
                  searchable
                  disabled={usersLoading}
                  placeholder={t('passes.admin.selectUserPlaceholder')}
                  searchPlaceholder={t('passes.admin.searchUserPlaceholder')}
                  emptyText={t('passes.admin.noUsersFound')}
                  aria-label={t('passes.admin.grantUsername')}
                />
              </div>

              {!selectedUser ? (
                <p className="rounded-xl border border-outline-variant/25 bg-surface-container-low/50 p-4 text-sm text-on-surface-variant">
                  {t('passes.admin.selectUserToModerate')}
                </p>
              ) : (
                <div className="space-y-5">
                  <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-outline-variant/30 bg-surface-container-low/75 p-4">
                    <div className="flex items-center gap-2.5">
                      <Unlock className="h-4 w-4 text-primary" aria-hidden="true" />
                      <div>
                        <p className="font-headline text-sm font-semibold text-on-surface">
                          {t('passes.admin.grantHeading')}
                        </p>
                        <p className="text-xs text-on-surface-variant">
                          @{selectedUser.username} · {selectedPass.title}
                        </p>
                      </div>
                    </div>
                    <Button
                      type="button"
                      size="sm"
                      variant="primary"
                      disabled={granting}
                      onClick={() => void handleGrantPaid()}
                    >
                      {t('passes.admin.grantSubmit')}
                    </Button>
                  </div>

                  <div className="space-y-3 rounded-2xl border border-outline-variant/30 bg-surface-container-low/75 p-4">
                    <div className="flex items-center gap-2">
                      <ShieldAlert className="h-4 w-4 text-status-destructive" aria-hidden="true" />
                      <h3 className="font-headline text-sm font-semibold text-on-surface">
                        {t('passes.admin.revokeHeading')} (@{selectedUser.username})
                      </h3>
                    </div>

                    {rewardsLoading ? (
                      <div className="flex justify-center py-4">
                        <Spinner size="sm" />
                      </div>
                    ) : userRewards.length === 0 ? (
                      <p className="text-xs text-on-surface-variant">
                        {t('passes.admin.noUserRewards')}
                      </p>
                    ) : (
                      <div className="space-y-2">
                        {userRewards.map((rw) => {
                          const isRevoked = rw.status === 'revoked'
                          const isSelected = revokingRewardId === rw.id
                          return (
                            <div
                              key={rw.id}
                              className="space-y-2 rounded-xl border border-outline-variant/30 bg-surface-container/60 p-3"
                            >
                              <div className="flex items-center justify-between gap-2">
                                <div className="min-w-0">
                                  <p className="truncate text-sm font-semibold text-on-surface">
                                    {rw.reward_label}
                                  </p>
                                  <p className="truncate text-xs text-on-surface-variant">
                                    {rw.pass_title} · {rw.season_name} ·{' '}
                                    {new Date(rw.granted_at).toLocaleDateString(locale)}
                                  </p>
                                </div>
                                {isRevoked ? (
                                  <Badge variant="destructive">
                                    <Ban className="mr-1 h-3 w-3" aria-hidden="true" />
                                    {t('passes.collection.revokedBadge')}
                                  </Badge>
                                ) : (
                                  <Button
                                    type="button"
                                    size="sm"
                                    variant={isSelected ? 'secondary' : 'destructive'}
                                    onClick={() => {
                                      setRevokingRewardId(isSelected ? null : rw.id)
                                      setRevokeReason('')
                                    }}
                                  >
                                    {isSelected ? t('common.cancel') : t('passes.admin.revokeAction')}
                                  </Button>
                                )}
                              </div>

                              {isSelected && !isRevoked && (
                                <form
                                  onSubmit={(e) => void handleRevokeReward(e)}
                                  className="space-y-2 border-t border-outline-variant/25 pt-2.5"
                                >
                                  <Textarea
                                    id={`pass-admin-revoke-reason-${rw.id}`}
                                    label={t('passes.admin.revokeReason')}
                                    placeholder={t('passes.admin.revokeReasonPlaceholder')}
                                    value={revokeReason}
                                    onChange={(e) => setRevokeReason(e.target.value)}
                                    rows={2}
                                  />
                                  <div className="flex justify-end">
                                    <Button
                                      type="submit"
                                      size="sm"
                                      variant="destructive"
                                      disabled={revoking || !revokeReason.trim()}
                                    >
                                      {t('passes.admin.revokeSubmit')}
                                    </Button>
                                  </div>
                                </form>
                              )}
                            </div>
                          )
                        })}
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>
          )}
          </>
        )}
      </div>

      <PassFormDialog
        open={passDialogOpen}
        onOpenChange={setPassDialogOpen}
        passToEdit={editingPass}
        onSaved={(saved) => {
          setSelectedId(saved.id)
          void onRefresh()
        }}
      />

      {selectedPass && (
        <>
          <TierFormDialog
            open={tierDialogOpen}
            onOpenChange={setTierDialogOpen}
            passId={selectedPass.id}
            maxLevel={selectedPass.max_level}
            tierToEdit={editingTier}
            onSaved={() => void onRefresh()}
          />
          <QuestFormDialog
            open={questDialogOpen}
            onOpenChange={setQuestDialogOpen}
            passId={selectedPass.id}
            questToEdit={editingQuest}
            onSaved={() => void onRefresh()}
          />
          <GrantQuestDialog
            open={grantQuestTarget !== null}
            onOpenChange={(open) => {
              if (!open) setGrantQuestTarget(null)
            }}
            quest={grantQuestTarget}
            onGranted={() => void onRefresh()}
          />
        </>
      )}
    </div>
  )
}

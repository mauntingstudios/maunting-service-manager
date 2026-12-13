import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { Award, Layers, Target } from 'lucide-react'
import { Button, Dropdown, Spinner, TabBar, Zustandsflaeche, type TabDef } from '@maunting/ui'
import {
  checkinPass,
  claimAllPassTiers,
  claimPassTier,
  getPassesOverview,
  type PassOrderKind,
  type PassesOverviewResponse,
} from '@/api/passes'
import { SanitizedApiError } from '@/api/client'
import { PassCheckoutDialog } from '@/components/passes/PassCheckoutDialog'
import { PassHero } from '@/components/passes/PassHero'
import { PassQuestsPanel } from '@/components/passes/PassQuestsPanel'
import { PassTierRail } from '@/components/passes/PassTierRail'
import { useHasPermission } from '@/hooks/useHasPermission'
import { useAuthStore } from '@/stores/authStore'
import { selectPrimaryPass, usePassSummaryStore } from '@/stores/passSummaryStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { toast } from '@/stores/toastStore'

type PassTabId = 'active' | 'quests'

export function Passes() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const user = useAuthStore((s) => s.user)
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const defaultPassName = usePublicSettingsStore((s) => s.default_pass_name)
  const canUsePasses = useHasPermission('passes.use')
  const canManagePasses = useHasPermission('passes.manage')

  const [activeTab, setActiveTab] = useState<PassTabId>('active')
  const [overview, setOverview] = useState<PassesOverviewResponse | null>(null)
  const [selectedPassId, setSelectedPassId] = useState<number | null>(null)
  const [selectedTierId, setSelectedTierId] = useState<number | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [checkingIn, setCheckingIn] = useState(false)
  const [claimingAll, setClaimingAll] = useState(false)
  const [claimingTierId, setClaimingTierId] = useState<number | null>(null)
  const [checkoutKind, setCheckoutKind] = useState<PassOrderKind | null>(null)

  const loadPasses = useCallback(async () => {
    if (!passesEnabled || !canUsePasses) {
      setLoading(false)
      return
    }
    setLoading(true)
    setLoadError(null)
    try {
      const ov = await getPassesOverview()
      setOverview(ov)
      usePassSummaryStore.getState().setFromOverview(ov)
    } catch (err: unknown) {
      setLoadError(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setLoading(false)
    }
  }, [passesEnabled, canUsePasses, t])

  useEffect(() => {
    void loadPasses()
  }, [loadPasses])

  const passes = overview?.passes ?? []
  const selectedPass = useMemo(() => {
    if (passes.length === 0) return null
    if (selectedPassId !== null) {
      const hit = passes.find((p) => p.id === selectedPassId)
      if (hit) return hit
    }
    return selectPrimaryPass(passes)
  }, [passes, selectedPassId])

  const featuredTier = useMemo(() => {
    if (!selectedPass || selectedPass.tiers.length === 0) return null
    if (selectedTierId !== null) {
      const hit = selectedPass.tiers.find((tier) => tier.id === selectedTierId)
      if (hit) return hit
    }
    const sorted = [...selectedPass.tiers].sort((a, b) => a.level - b.level)
    return (
      sorted.find((tier) => tier.claimable) ??
      sorted.find((tier) => tier.level >= selectedPass.progress.level) ??
      sorted[0]
    )
  }, [selectedPass, selectedTierId])

  const claimableCount = useMemo(
    () => (selectedPass ? selectedPass.tiers.filter((tier) => tier.claimable).length : 0),
    [selectedPass],
  )

  const handleCheckin = async () => {
    if (!selectedPass || selectedPass.progress.checked_in_today) return
    setCheckingIn(true)
    try {
      const res = await checkinPass(selectedPass.id)
      let msg = t('passes.actions.checkinSuccess', { xp: res.xp_gained })
      if (res.streak_bonus_applied) msg += t('passes.actions.checkinStreakBonus')
      if (res.leveled_up) msg += ` ${t('passes.actions.checkinLevelUp', { level: res.progress.level })}`
      toast.success(msg)
      await loadPasses()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setCheckingIn(false)
    }
  }

  const handleClaimTier = async (tierId: number) => {
    if (!selectedPass) return
    setClaimingTierId(tierId)
    try {
      const res = await claimPassTier(selectedPass.id, tierId)
      toast.success(t('passes.actions.claimedSuccess', { count: res.claimed.length || 1 }))
      if (res.claimed.some((r) => Boolean(r.revealed_code))) {
        toast.info(t('passes.actions.codeInCollection'))
      }
      await loadPasses()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setClaimingTierId(null)
    }
  }

  const handleClaimAll = async () => {
    if (!selectedPass || claimableCount === 0) return
    setClaimingAll(true)
    try {
      const res = await claimAllPassTiers(selectedPass.id)
      toast.success(t('passes.actions.claimedSuccess', { count: res.claimed.length }))
      if (res.claimed.some((r) => Boolean(r.revealed_code))) {
        toast.info(t('passes.actions.codeInCollection'))
      }
      await loadPasses()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setClaimingAll(false)
    }
  }

  const tabs: TabDef<PassTabId>[] = [
    { id: 'active', labelKey: 'passes.tabs.active', icon: Award },
    { id: 'quests', labelKey: 'passes.tabs.quests', icon: Target },
  ]

  if (!passesEnabled) {
    return (
      <div className="mx-auto w-full max-w-4xl py-8">
        <Zustandsflaeche
          art="leer"
          titel={t('passes.emptyTitle')}
          text={t('passes.emptyHint')}
        />
      </div>
    )
  }

  if (!canUsePasses) {
    return (
      <div className="mx-auto w-full max-w-4xl space-y-4 py-8">
        <Zustandsflaeche
          art="leer"
          titel={t('passes.emptyTitle')}
          text={canManagePasses ? t('passes.manageMovedToSettingsHint') : t('passes.emptyHint')}
        />
        {canManagePasses && (
          <div className="flex justify-center">
            <Button type="button" variant="secondary" onClick={() => navigate('/settings?tab=passes')}>
              {t('passes.openAdminSettings')}
            </Button>
          </div>
        )}
      </div>
    )
  }

  if (loading && !overview) {
    return (
      <div className="flex min-h-[16rem] items-center justify-center">
        <Spinner size="lg" className="text-primary" />
      </div>
    )
  }

  if (loadError && !overview) {
    return (
      <div className="mx-auto w-full max-w-4xl py-8">
        <Zustandsflaeche
          art="fehler"
          titel={t('passes.loadFailed')}
          text={loadError}
          erneutLabel={t('common.retry')}
          onErneut={() => void loadPasses()}
        />
      </div>
    )
  }

  const effectiveDefaultName = overview?.default_pass_name || defaultPassName
  const paymentMode = overview?.payment_mode ?? 'unconfigured'
  const accountLevel = overview?.account_level ?? {
    account_level: 1,
    earned_points: 0,
    current_level_points: 0,
    next_level_points: 100,
  }

  return (
    <div className="mx-auto w-full max-w-6xl space-y-6 pb-10">
      {/* Topbar: Links Titel + Pass-Switcher, Mitte Tabs (Pässe | Aufgaben), Rechts Konto-Level & Sammlung */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="font-headline text-xl font-bold tracking-tight text-on-surface">
            {effectiveDefaultName}
          </h1>
          {passes.length > 1 && selectedPass && (
            <div className="w-60 max-w-full">
              <Dropdown
                value={String(selectedPass.id)}
                onChange={(val) => {
                  setSelectedPassId(Number(val))
                  setSelectedTierId(null)
                }}
                options={passes.map((p) => ({
                  value: String(p.id),
                  label: `${p.title} · ${p.season_name}`,
                }))}
                aria-label={t('passes.selectorLabel')}
              />
            </div>
          )}
        </div>

        <TabBar
          tabs={tabs}
          active={activeTab}
          onChange={setActiveTab}
          ariaLabel={t('passes.title')}
          einzeilig
        />

        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => navigate('/profile?tab=collection')}
            className="gap-1.5"
          >
            <Layers className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{t('passes.tabs.collection')}</span>
          </Button>
          <button
            type="button"
            onClick={() => navigate('/profile?tab=collection')}
            className="flex items-center gap-2 rounded-full border border-outline-variant/35 bg-surface-container-high/75 px-3 py-1.5 text-left transition-colors hover:border-primary/50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          >
            <span className="font-mono text-xs font-bold text-primary tabular-nums">
              {t('passes.hero.accountLevelShort', { level: accountLevel.account_level })}
            </span>
            {user?.username && (
              <span className="max-w-[8rem] truncate text-xs font-medium text-on-surface">
                {user.username}
              </span>
            )}
          </button>
        </div>
      </div>

      {activeTab === 'active' && (
        selectedPass ? (
          <div className="space-y-6">
            <PassHero
              pass={selectedPass}
              defaultPassName={effectiveDefaultName}
              featuredTier={featuredTier}
              checkingIn={checkingIn}
              claimingTierId={claimingTierId}
              onCheckin={() => void handleCheckin()}
              onClaimTier={(tierId) => void handleClaimTier(tierId)}
              onOpenCheckout={(kind) => setCheckoutKind(kind)}
            />

            <PassTierRail
              tiers={selectedPass.tiers}
              hasPaid={selectedPass.progress.has_paid}
              selectedTierId={featuredTier?.id ?? null}
              claimingTierId={claimingTierId}
              claimingAll={claimingAll}
              claimableCount={claimableCount}
              onSelectTier={setSelectedTierId}
              onClaimTier={(tierId) => void handleClaimTier(tierId)}
              onClaimAll={() => void handleClaimAll()}
            />

            {checkoutKind && (
              <PassCheckoutDialog
                open={true}
                onOpenChange={(open) => {
                  if (!open) setCheckoutKind(null)
                }}
                pass={selectedPass}
                kind={checkoutKind}
                paymentMode={paymentMode}
                billingDefaults={overview?.billing_defaults}
                currentUsername={user?.username}
                onCompleted={() => void loadPasses()}
              />
            )}
          </div>
        ) : (
          <Zustandsflaeche
            art="leer"
            titel={t('passes.emptyTitle')}
            text={t('passes.emptyHint')}
          />
        )
      )}

      {activeTab === 'quests' && (
        selectedPass ? (
          <PassQuestsPanel
            passId={selectedPass.id}
            isOpen={selectedPass.is_currently_open}
            checkedInToday={selectedPass.progress.checked_in_today}
            checkingIn={checkingIn}
            quests={selectedPass.quests}
            onCheckin={() => void handleCheckin()}
            onQuestCompleted={() => void loadPasses()}
          />
        ) : (
          <Zustandsflaeche
            art="leer"
            titel={t('passes.emptyTitle')}
            text={t('passes.emptyHint')}
          />
        )
      )}
    </div>
  )
}

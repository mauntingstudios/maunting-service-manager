import { useCallback, useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Award, Layers, Settings2, Target } from 'lucide-react'
import { Dropdown, Spinner, TabBar, Zustandsflaeche, type TabDef } from '@maunting/ui'
import {
  checkinPass,
  claimAllPassTiers,
  claimPassTier,
  getPassCollection,
  getPassesOverview,
  listPassesAdmin,
  type PassCollectionResponse,
  type PassDetailResponse,
  type PassOrderKind,
  type PassesOverviewResponse,
} from '@/api/passes'
import { SanitizedApiError } from '@/api/client'
import { PassAdminPanel } from '@/components/passes/PassAdminPanel'
import { PassCheckoutDialog } from '@/components/passes/PassCheckoutDialog'
import { PassCollectionPanel } from '@/components/passes/PassCollectionPanel'
import { PassHero } from '@/components/passes/PassHero'
import { PassQuestsPanel } from '@/components/passes/PassQuestsPanel'
import { PassTierRail } from '@/components/passes/PassTierRail'
import { useHasPermission } from '@/hooks/useHasPermission'
import { useAuthStore } from '@/stores/authStore'
import { selectPrimaryPass, usePassSummaryStore } from '@/stores/passSummaryStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { toast } from '@/stores/toastStore'

type PassTabId = 'active' | 'quests' | 'collection' | 'admin'

export function Passes() {
  const { t } = useTranslation()
  const user = useAuthStore((s) => s.user)
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const defaultPassName = usePublicSettingsStore((s) => s.default_pass_name)
  const canUsePasses = useHasPermission('passes.use')
  const canManagePasses = useHasPermission('passes.manage')

  const [activeTab, setActiveTab] = useState<PassTabId>(canUsePasses ? 'active' : 'admin')
  const [overview, setOverview] = useState<PassesOverviewResponse | null>(null)
  const [collection, setCollection] = useState<PassCollectionResponse | null>(null)
  const [adminPasses, setAdminPasses] = useState<PassDetailResponse[] | null>(null)
  const [selectedPassId, setSelectedPassId] = useState<number | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [checkingIn, setCheckingIn] = useState(false)
  const [claimingAll, setClaimingAll] = useState(false)
  const [claimingTierId, setClaimingTierId] = useState<number | null>(null)
  const [checkoutKind, setCheckoutKind] = useState<PassOrderKind | null>(null)

  const loadPasses = useCallback(async () => {
    if (!passesEnabled) {
      setLoading(false)
      return
    }
    setLoading(true)
    setLoadError(null)
    try {
      const [ov, col, adm] = await Promise.all([
        canUsePasses ? getPassesOverview() : Promise.resolve(null),
        canUsePasses ? getPassCollection().catch(() => null) : Promise.resolve(null),
        canManagePasses ? listPassesAdmin().catch(() => null) : Promise.resolve(null),
      ])
      setOverview(ov)
      usePassSummaryStore.getState().setFromOverview(ov)
      setCollection(col)
      setAdminPasses(adm)
    } catch (err: unknown) {
      setLoadError(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setLoading(false)
    }
  }, [passesEnabled, canUsePasses, canManagePasses, t])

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
      await loadPasses()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setClaimingAll(false)
    }
  }

  const tabs: TabDef<PassTabId>[] = [
    ...(canUsePasses
      ? [
          { id: 'active' as const, labelKey: 'passes.tabs.active', icon: Award },
          { id: 'quests' as const, labelKey: 'passes.tabs.quests', icon: Target },
          { id: 'collection' as const, labelKey: 'passes.tabs.collection', icon: Layers },
        ]
      : []),
    ...(canManagePasses
      ? [{ id: 'admin' as const, labelKey: 'passes.tabs.admin', icon: Settings2, group: 'admin' }]
      : []),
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
  const accountLevel = overview?.account_level ?? {
    account_level: 1,
    earned_points: 0,
    current_level_points: 0,
    next_level_points: 100,
  }

  return (
    <div className="mx-auto w-full max-w-6xl space-y-6 pb-10">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="font-headline text-2xl font-bold text-on-surface">
            {effectiveDefaultName}
          </h1>
        </div>

        <TabBar
          tabs={tabs}
          active={activeTab}
          onChange={setActiveTab}
          ariaLabel={t('passes.title')}
          einzeilig
        />
      </div>

      {activeTab === 'active' && (
        selectedPass ? (
          <div className="space-y-6">
            {passes.length > 1 && (
              <div className="flex flex-wrap items-center gap-3">
                <div className="w-72 max-w-full">
                  <Dropdown
                    value={String(selectedPass.id)}
                    onChange={(val) => setSelectedPassId(Number(val))}
                    options={passes.map((p) => ({
                      value: String(p.id),
                      label: `${p.title} · ${p.season_name}`,
                    }))}
                    aria-label={t('passes.selectorLabel')}
                  />
                </div>
              </div>
            )}

            <PassHero
              pass={selectedPass}
              defaultPassName={effectiveDefaultName}
              accountLevel={accountLevel}
              claimableCount={claimableCount}
              checkingIn={checkingIn}
              claimingAll={claimingAll}
              onCheckin={() => void handleCheckin()}
              onClaimAll={() => void handleClaimAll()}
              onOpenCheckout={(kind) => setCheckoutKind(kind)}
            />

            <PassTierRail
              tiers={selectedPass.tiers}
              userLevel={selectedPass.progress.level}
              hasPaid={selectedPass.progress.has_paid}
              claimingTierId={claimingTierId}
              onClaimTier={(tierId) => void handleClaimTier(tierId)}
            />

            {checkoutKind && (
              <PassCheckoutDialog
                open={true}
                onOpenChange={(open) => {
                  if (!open) setCheckoutKind(null)
                }}
                pass={selectedPass}
                kind={checkoutKind}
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
          <PassQuestsPanel quests={selectedPass.quests} />
        ) : (
          <Zustandsflaeche
            art="leer"
            titel={t('passes.emptyTitle')}
            text={t('passes.emptyHint')}
          />
        )
      )}

      {activeTab === 'collection' && (
        collection ? (
          <PassCollectionPanel collection={collection} />
        ) : (
          <Zustandsflaeche
            art="leer"
            titel={t('passes.collection.rewardsHeading')}
            text={t('passes.collection.empty')}
          />
        )
      )}

      {activeTab === 'admin' && canManagePasses && (
        <PassAdminPanel
          passes={adminPasses ?? passes}
          defaultPassName={effectiveDefaultName}
          accountLevel={accountLevel}
          onRefresh={loadPasses}
        />
      )}
    </div>
  )
}

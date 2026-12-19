import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Input,
  Zustandsflaeche,
} from '@maunting/ui'
import { SanitizedApiError } from '@/api/client'
import { getPassesOverview, type PassesOverviewResponse } from '@/api/passes'
import {
  createIdempotencyKey,
  shopCatalogApi,
  type ShortDurationDays,
  type ShopPublicPolicyDto,
  shopOrderApi,
} from '@/api/shop'
import {
  CheckoutWiderrufCheckboxen,
  type CheckoutWiderrufState,
} from '@/components/passes/CheckoutWiderrufCheckboxen'
import {
  formatPassSubscriptionStatus,
  usePassSubscriptionActions,
} from '@/components/passes/passSubscriptionActions'
import { still } from '@/lib/still'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { usePassSummaryStore } from '@/stores/passSummaryStore'
import { shopFehlerText } from '../../fehler'
import { shopApi } from '../../api/shopApi'
import type {
  Entitlement,
  GraceBackup,
  Subscription,
  SubscriptionDeletionMode,
} from '../../api/types'
import { formatEuro, kurzzeitPreisCent, RABATT_PROZENT } from '../../preis'
import { isSafeHttpUrl } from '../../safeUrl'
import { KONTO_WEGE } from '../../kontoWege'

export function KontoAbos() {
  const { t, i18n } = useTranslation()
  const locale = i18n.language || 'de-DE'
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const [abos, setAbos] = useState<{ subscriptions: Subscription[]; entitlements: Entitlement[] } | null>(null)
  const [passOverview, setPassOverview] = useState<PassesOverviewResponse | null>(null)
  const [bestaetigeAboId, setBestaetigeAboId] = useState<string | null>(null)
  const [deletionMode, setDeletionMode] = useState<SubscriptionDeletionMode>('grace_period')
  const [confirmServerName, setConfirmServerName] = useState('')
  const [laufendAboId, setLaufendAboId] = useState<string | null>(null)
  const [purgeEntId, setPurgeEntId] = useState<string | null>(null)
  const [purgeConfirmName, setPurgeConfirmName] = useState('')
  const [laufendPurgeId, setLaufendPurgeId] = useState<string | null>(null)
  const [extendingAboId, setExtendingAboId] = useState<string | null>(null)
  const extendingRef = useRef(false)
  const extendKeyRef = useRef<{ sig: string; key: string } | null>(null)
  const [extendDialogAboId, setExtendDialogAboId] = useState<string | null>(null)
  const [extendImmediateExecution, setExtendImmediateExecution] = useState(false)
  const [extendWithdrawalLoss, setExtendWithdrawalLoss] = useState(false)
  const [publicPolicy, setPublicPolicy] = useState<ShopPublicPolicyDto | null>(null)
  const [verlaengertInfo, setVerlaengertInfo] = useState<string | null>(null)
  const [openBackupsEntId, setOpenBackupsEntId] = useState<string | null>(null)
  const [backupsByEnt, setBackupsByEnt] = useState<Record<string, GraceBackup[]>>({})
  const [backupsLoadingId, setBackupsLoadingId] = useState<string | null>(null)
  const [backupsErrorId, setBackupsErrorId] = useState<string | null>(null)
  const [pauseBusyId, setPauseBusyId] = useState<string | null>(null)
  const [fehler, setFehler] = useState<string | null>(null)

  const togglePause = async (entitlement: Entitlement) => {
    if (pauseBusyId) return
    const fn = entitlement.pausedAt ? shopApi.resumeEntitlement : shopApi.pauseEntitlement
    if (!fn) return
    setFehler(null)
    setPauseBusyId(entitlement.id)
    try {
      const updated = await fn(entitlement.id)
      setAbos((prev) =>
        prev
          ? {
              ...prev,
              entitlements: prev.entitlements.map((row) =>
                row.id === entitlement.id ? updated : row,
              ),
            }
          : prev,
      )
    } catch (error) {
      still(error, 'kontoAbos.togglePause')
      setFehler(
        shopFehlerText(error, t('shop.konto.abos.pauseFehler')),
      )
    } finally {
      setPauseBusyId(null)
    }
  }

  async function platteAnwenden(entitlement: { id: string }) {
    if (!shopOrderApi.applyEntitlementDisk) return
    setFehler(null)
    try {
      await shopOrderApi.applyEntitlementDisk(entitlement.id)
      await neuladen()
    } catch (error) {
      setFehler(
        shopFehlerText(error, t('shop.konto.abos.platteFehler')),
      )
    }
  }

  const neuladen = useCallback(async () => {
    const [subscriptions, entitlements] = await Promise.all([
      shopApi.listSubscriptions(),
      shopApi.listEntitlements(),
    ])
    setAbos({ subscriptions, entitlements })
    if (passesEnabled && typeof getPassesOverview === 'function') {
      try {
        const ov = await getPassesOverview()
        setPassOverview(ov)
        if (ov) usePassSummaryStore.getState().setFromOverview(ov)
      } catch (err: unknown) {
        still(err, 'kontoAbos.passOverview')
      }
    }
  }, [passesEnabled])

  const passActions = usePassSubscriptionActions(neuladen)

  function schliesseExtendDialog() {
    setExtendDialogAboId(null)
    setExtendImmediateExecution(false)
    setExtendWithdrawalLoss(false)
    setFehler(null)
  }

  async function verlaengernAusfuehren(
    abo: Subscription,
    widerruf: CheckoutWiderrufState,
    months: 1 | 3 | 12 = 1,
    durationDays?: ShortDurationDays | null,
  ) {
    if (
      !shopApi.extendSubscription ||
      extendingRef.current ||
      extendingAboId ||
      !widerruf.confirm_immediate_execution ||
      !widerruf.confirm_withdrawal_loss
    ) {
      return
    }
    extendingRef.current = true
    setFehler(null)
    setVerlaengertInfo(null)
    setExtendingAboId(abo.id)
    let redirected = false
    try {
      const effectiveMonths = durationDays != null ? 1 : months
      const sig = `${abo.id}:${effectiveMonths}:${durationDays ?? ''}`
      if (extendKeyRef.current?.sig !== sig) {
        extendKeyRef.current = { sig, key: createIdempotencyKey() }
      }
      const idempotencyKey = extendKeyRef.current.key
      const ergebnis = await shopApi.extendSubscription(
        abo.id,
        effectiveMonths,
        durationDays ?? undefined,
        { idempotencyKey },
        widerruf,
      )
      if (ergebnis.checkoutUrl) {
        if (!isSafeHttpUrl(ergebnis.checkoutUrl)) {
          throw new SanitizedApiError(t('shop.konto.abos.verlaengernFehler'), { status: 502 })
        }
        redirected = true
        window.location.assign(ergebnis.checkoutUrl)
        return
      }
      extendKeyRef.current = null
      await neuladen()
      schliesseExtendDialog()
      setVerlaengertInfo(
        durationDays != null
          ? t('shop.konto.abos.verlaengertErfolgTage', { tage: durationDays })
          : t('shop.konto.abos.verlaengertErfolg'),
      )
    } catch (error) {
      setFehler(
        shopFehlerText(error, t('shop.konto.abos.verlaengernFehler')),
      )
    } finally {
      if (!redirected) {
        extendingRef.current = false
        setExtendingAboId(null)
      }
    }
  }

  async function toggleBackups(entId: string) {
    if (openBackupsEntId === entId) {
      setOpenBackupsEntId(null)
      return
    }
    setOpenBackupsEntId(entId)
    if (backupsByEnt[entId] || !shopApi.listEntitlementBackups) return
    setBackupsErrorId(null)
    setBackupsLoadingId(entId)
    try {
      const rows = await shopApi.listEntitlementBackups(entId)
      setBackupsByEnt((prev) => ({ ...prev, [entId]: rows }))
    } catch {
      setBackupsErrorId(entId)
    } finally {
      setBackupsLoadingId(null)
    }
  }

  useEffect(() => {
    let aktiv = true
    void Promise.all([shopApi.listSubscriptions(), shopApi.listEntitlements()])
      .then(([subscriptions, entitlements]) => {
        if (aktiv) setAbos({ subscriptions, entitlements })
      })
      .catch(() => {
        if (aktiv) setAbos({ subscriptions: [], entitlements: [] })
      })
    if (passesEnabled && typeof getPassesOverview === 'function') {
      const overviewPromise = getPassesOverview()
      if (overviewPromise && typeof overviewPromise.then === 'function') {
        void overviewPromise
          .then((ov) => {
            if (!aktiv || !ov) return
            setPassOverview(ov)
            usePassSummaryStore.getState().setFromOverview(ov)
          })
          .catch(() => {
            if (aktiv) setPassOverview(null)
          })
      }
    } else {
      setPassOverview(null)
    }
    shopCatalogApi
      .getPublicPolicy?.()
      .then((policy) => {
        if (aktiv) setPublicPolicy(policy)
      })
      .catch(() => {})
    return () => {
      aktiv = false
    }
  }, [passesEnabled])

  async function kuendigenAusfuehren(abo: Subscription) {
    setFehler(null)
    setLaufendAboId(abo.id)
    try {
      const aktualisiert = await shopApi.cancelSubscription(
        abo.id,
        deletionMode === 'grace_period'
          ? undefined
          : {
              deletionMode,
              confirmServerName: confirmServerName.trim() || undefined,
            },
      )
      setAbos((prev) =>
        prev
          ? {
              ...prev,
              subscriptions: prev.subscriptions.map((s) =>
                s.id === abo.id ? aktualisiert : s,
              ),
              entitlements:
                deletionMode === 'immediate' && abo.serverEntitlementId != null
                  ? prev.entitlements.map((e) =>
                      e.id === String(abo.serverEntitlementId)
                        ? {
                            ...e,
                            status: 'revoked',
                            serverId: undefined,
                            provisioningStatus: 'purged',
                            purgeAfter: null,
                            canCustomerPurgeNow: false,
                          }
                        : e,
                    )
                  : prev.entitlements,
            }
          : prev,
      )
      setBestaetigeAboId(null)
      setDeletionMode('grace_period')
      setConfirmServerName('')
    } catch (err) {
      setFehler(
        shopFehlerText(err, t('shop.konto.abos.kuendigenFehler')),
      )
    } finally {
      setLaufendAboId(null)
    }
  }

  async function entitlementSofortLoeschen(ent: Entitlement) {
    setFehler(null)
    setLaufendPurgeId(ent.id)
    try {
      const aktualisiert = await shopApi.purgeEntitlementNow(
        ent.id,
        purgeConfirmName.trim(),
      )
      setAbos((prev) =>
        prev
          ? {
              ...prev,
              entitlements: prev.entitlements.map((e) =>
                e.id === ent.id ? aktualisiert : e,
              ),
            }
          : prev,
      )
      setPurgeEntId(null)
      setPurgeConfirmName('')
    } catch (err) {
      setFehler(
        shopFehlerText(err, t('shop.konto.abos.sofortLoeschenFehler')),
      )
    } finally {
      setLaufendPurgeId(null)
    }
  }

  if (abos === null) {
    return <p className="text-sm text-on-surface-variant">{t('shop.konto.laedt')}</p>
  }

  const passSub = passOverview?.subscription ?? null
  const sichtbareSubscriptions = passSub
    ? abos.subscriptions.filter((s) => !(s.gameType ?? '').startsWith('pass:'))
    : abos.subscriptions

  if (
    !passSub &&
    sichtbareSubscriptions.length === 0 &&
    abos.entitlements.length === 0
  ) {
    return (
      <Zustandsflaeche
        art="leer"
        titel={t('shop.konto.abos.leer')}
        text={t('shop.konto.abos.leerText')}
      />
    )
  }

  const bestaetigeAbo = abos.subscriptions.find((s) => s.id === bestaetigeAboId) ?? null
  const purgeEnt = abos.entitlements.find((e) => e.id === purgeEntId) ?? null
  const extendDialogAbo = abos.subscriptions.find((s) => s.id === extendDialogAboId) ?? null
  const aktiveKurzzeitStufen = publicPolicy?.shop_short_durations_enabled
    ? (publicPolicy.shop_short_duration_tiers ?? [])
        .filter((tier) => tier.enabled)
        .sort((a, b) => a.days - b.days)
    : []
  const dialogOffen = Boolean(
    bestaetigeAbo || extendDialogAbo || (purgeEnt && purgeEnt.serverName),
  )
  const cancelConfirmMismatch =
    Boolean(bestaetigeAbo?.serverName) &&
    deletionMode === 'immediate' &&
    confirmServerName.trim() !== bestaetigeAbo?.serverName?.trim()
  const purgeNameMismatch =
    Boolean(purgeEnt?.serverName) &&
    purgeConfirmName.trim() !== purgeEnt?.serverName?.trim()

  return (
    <div className="space-y-6">
      <div className="space-y-3">
        <h2 className="font-headline text-lg font-bold text-on-surface">
          {t('shop.konto.abos.titel')}
        </h2>
        {verlaengertInfo && (
          <p role="status" className="text-sm text-status-success">
            {verlaengertInfo}
          </p>
        )}
        {!dialogOffen && fehler && (
          <p role="alert" className="text-sm text-status-destructive">
            {fehler}
          </p>
        )}
        {passSub && (
          <div
            data-testid="konto-pass-subscription-card"
            className="msm-card space-y-3 rounded-2xl border border-outline-variant/30 bg-surface-container-low/80 p-4"
          >
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex min-w-0 items-start gap-2.5">
                <span
                  aria-hidden="true"
                  className={`mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full ${
                    passSub.status === 'active'
                      ? 'bg-status-success'
                      : passSub.status === 'past_due'
                        ? 'bg-status-warning'
                        : 'bg-outline'
                  }`}
                />
                <div className="min-w-0">
                  <p className="font-headline text-sm font-semibold text-on-surface">
                    {passOverview?.brand_name} · {passSub.plan_name}
                  </p>
                  <p
                    className={`mt-1 text-xs ${
                      passSub.cancel_at_period_end
                        ? 'text-status-warning'
                        : 'text-on-surface-variant'
                    }`}
                  >
                    {formatPassSubscriptionStatus(passSub, t, locale)}
                  </p>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2.5">
                <Badge variant="default">
                  {passSub.billing_interval === 'year'
                    ? t('passes.interval.yearly')
                    : t('passes.interval.monthly')}
                </Badge>
                {passSub.cancel_at_period_end && passSub.status !== 'cancelled' && (
                  <Badge variant="warning">
                    {t('shop.konto.abos.kuendigungVorgemerkt')}
                  </Badge>
                )}
                <Badge
                  variant={
                    passSub.status === 'active'
                      ? 'success'
                      : passSub.status === 'past_due'
                        ? 'warning'
                        : 'default'
                  }
                >
                  {passSub.status === 'active'
                    ? t('shop.konto.status.aboActive')
                    : passSub.status === 'past_due'
                      ? t('shop.konto.status.aboPastDue')
                      : t('shop.konto.status.aboCancelled')}
                </Badge>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-outline-variant/25 pt-3">
              <Link to="/pass" className="text-xs font-medium text-primary hover:underline">
                {t('dashboard.passesOpen')}
              </Link>
              <div className="flex flex-wrap items-center gap-2">
                {passSub.can_reactivate && (
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={passActions.subBusy}
                    onClick={() => void passActions.handleReactivateSubscription()}
                  >
                    {t('passes.subscription.reactivateButton')}
                  </Button>
                )}
                {passSub.can_cancel && (
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={passActions.subBusy}
                    onClick={() => void passActions.handleCancelSubscription(passSub)}
                  >
                    {t('passes.subscription.cancelButton')}
                  </Button>
                )}
              </div>
            </div>
          </div>
        )}
        {sichtbareSubscriptions.map((abo) => {
          const kannVerlaengern =
            abo.status !== 'cancelled' &&
            abo.billingMode !== 'lifetime' &&
            (abo.billingMode === 'prepaid' || abo.cancelAtPeriodEnd) &&
            Boolean(shopApi.extendSubscription)
          const kannKuendigen =
            abo.status !== 'cancelled' &&
            !abo.cancelAtPeriodEnd &&
            (abo.billingMode !== 'lifetime' || Boolean(abo.canImmediateDelete && abo.serverName))
          const punktKlasse =
            abo.status === 'active'
              ? 'bg-status-success'
              : abo.status === 'past_due'
                ? 'bg-status-warning'
                : 'bg-outline'
          return (
            <div
              key={abo.id}
              className="msm-card space-y-3 rounded-2xl border border-outline-variant/30 bg-surface-container-low/80 p-4"
            >
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex min-w-0 items-start gap-2.5">
                  <span
                    aria-hidden="true"
                    className={`mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full ${punktKlasse}`}
                  />
                  <div className="min-w-0">
                    <p className="font-headline text-sm font-semibold text-on-surface">{abo.bezeichnung}</p>
                    <p className="mt-1 text-xs text-on-surface-variant">
                      {abo.billingMode === 'lifetime'
                        ? t('shop.konto.abos.lebenslangGueltig')
                        : t('shop.konto.abos.naechsteZahlung', { datum: abo.naechsteZahlung })}
                    </p>
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-2.5">
                  <Badge variant={abo.billingMode === 'lifetime' ? 'info' : 'default'}>
                    {(abo.billingMode ?? 'subscription') === 'lifetime'
                      ? t('shop.konto.abos.typLifetime')
                      : (abo.billingMode ?? 'subscription') === 'prepaid'
                        ? t('shop.konto.abos.typPrepaid')
                        : t('shop.konto.abos.typAbo')}
                  </Badge>
                  {abo.cancelAtPeriodEnd && abo.status !== 'cancelled' && (
                    <Badge variant="warning">
                      {abo.deleteServerOnEnd
                        ? t('shop.konto.abos.sofortLoeschungZumLaufzeitende')
                        : t('shop.konto.abos.kuendigungVorgemerkt')}
                    </Badge>
                  )}
                  <Badge variant={abo.status === 'active' ? 'success' : abo.status === 'past_due' ? 'warning' : 'default'}>
                    {abo.status === 'active'
                      ? t('shop.konto.status.aboActive')
                      : abo.status === 'past_due'
                        ? t('shop.konto.status.aboPastDue')
                        : t('shop.konto.status.aboCancelled')}
                  </Badge>
                  <span className="font-headline text-sm font-bold tabular-nums text-primary">
                    {abo.billingMode === 'lifetime'
                      ? t('shop.preis.einmalig')
                      : formatEuro(abo.preisCent)}
                  </span>
                </div>
              </div>

              {(kannVerlaengern || kannKuendigen) && (
                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-outline-variant/25 pt-3">
                  <div className="flex flex-wrap items-center gap-2">
                    {kannVerlaengern && (
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={extendingAboId === abo.id}
                        onClick={() => {
                          setFehler(null)
                          setExtendImmediateExecution(false)
                          setExtendWithdrawalLoss(false)
                          setExtendDialogAboId(abo.id)
                        }}
                      >
                        {extendingAboId === abo.id
                          ? t('shop.konto.abos.verlaengernLaeuft')
                          : t('shop.konto.abos.verlaengernAuswahl')}
                      </Button>
                    )}
                  </div>
                  {kannKuendigen && (
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => {
                        setFehler(null)
                        setDeletionMode('grace_period')
                        setConfirmServerName('')
                        setBestaetigeAboId(abo.id)
                      }}
                    >
                      {t('shop.konto.abos.kuendigen')}
                    </Button>
                  )}
                </div>
              )}
            </div>
          )
        })}
      </div>

      <div className="space-y-3">
        <h2 className="font-headline text-lg font-bold text-on-surface">
          {t('shop.konto.abos.entitlements')}
        </h2>
        {abos.entitlements.map((entitlement) => {
          const isPurged =
            entitlement.provisioningStatus === 'purged' || Boolean(entitlement.purgedAt)
          const purgeDateLabel = entitlement.purgeAfter
            ? entitlement.purgeAfter.slice(0, 10)
            : null
          const aktiverServer =
            entitlement.art === 'server' &&
            entitlement.serverId != null &&
            entitlement.status === 'active'
          const hatBackups =
            entitlement.art === 'server' &&
            entitlement.serverId != null &&
            !isPurged &&
            Boolean(shopApi.listEntitlementBackups)
          const zahlungsLink =
            entitlement.status === 'suspended' && entitlement.purgeReason === 'unpaid'
          const kannSofortLoeschen = Boolean(
            entitlement.canCustomerPurgeNow && entitlement.serverName,
          )
          const hatAktionen = aktiverServer || hatBackups || zahlungsLink || kannSofortLoeschen
          const punktKlasse =
            entitlement.status === 'active' && !entitlement.pausedAt
              ? 'bg-status-success'
              : entitlement.pausedAt || entitlement.status === 'suspended'
                ? 'bg-status-warning'
                : 'bg-outline'

          return (
            <div
              key={entitlement.id}
              className="msm-card space-y-3 rounded-2xl border border-outline-variant/30 bg-surface-container-low/80 p-4"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="flex min-w-0 items-start gap-2.5">
                  <span
                    aria-hidden="true"
                    className={`mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full ${punktKlasse}`}
                  />
                  <div className="min-w-0">
                    <p className="font-headline text-sm font-semibold text-on-surface">
                      {entitlement.bezeichnung}
                    </p>
                    <p className="mt-1 text-xs text-on-surface-variant">
                      {entitlement.art === 'server'
                        ? t('shop.konto.abos.artServer')
                        : entitlement.art === 'rolle'
                          ? t('shop.konto.abos.artRolle')
                          : t('shop.konto.abos.artAddon')}
                    </p>
                    {purgeDateLabel && !isPurged && (
                      <p
                        className={
                          entitlement.purgeReason === 'unpaid'
                            ? 'mt-1 text-xs text-status-warning'
                            : 'mt-1 text-xs text-on-surface-variant'
                        }
                      >
                        {entitlement.purgeReason === 'unpaid'
                          ? t('shop.konto.abos.zahlungsfristBis', { datum: purgeDateLabel })
                          : t('shop.konto.abos.loeschungAm', { datum: purgeDateLabel })}
                      </p>
                    )}
                    {entitlement.pausedAt && (
                      <p className="mt-1 text-xs text-status-warning">
                        {t('shop.konto.abos.pausiertHinweis')}
                      </p>
                    )}
                    {(entitlement.pauseDaysUsed ?? 0) > 0 && (
                      <p className="mt-0.5 text-xs text-on-surface-variant">
                        {t('shop.konto.abos.pausentageVerbraucht', { tage: entitlement.pauseDaysUsed })}
                      </p>
                    )}
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {entitlement.pausedAt && (
                    <Badge variant="warning">
                      {t('shop.konto.abos.pausiertStatus')}
                    </Badge>
                  )}
                  {entitlement.status === 'active' &&
                    entitlement.provisioningStatus === 'failed' && (
                      <Badge variant="destructive">
                        {t('shop.konto.abos.bereitstellungFehlgeschlagen')}
                      </Badge>
                    )}
                  {isPurged && (
                    <Badge variant="default">
                      {t('shop.konto.abos.endgueltigGeloescht')}
                    </Badge>
                  )}
                  <Badge
                    variant={
                      entitlement.status === 'active'
                        ? 'success'
                        : entitlement.status === 'suspended'
                          ? 'warning'
                          : 'default'
                    }
                  >
                    {entitlement.status === 'active'
                      ? t('shop.konto.status.entitlementActive')
                      : entitlement.status === 'suspended'
                        ? t('shop.konto.status.entitlementSuspended')
                        : t('shop.konto.status.entitlementRevoked')}
                  </Badge>
                </div>
              </div>

              {entitlement.art === 'addon' &&
                entitlement.status === 'active' &&
                entitlement.extraStorageMb != null &&
                entitlement.serverId != null && (
                  <div className="space-y-2 border-t border-outline-variant/25 pt-3">
                    <p className="text-xs text-on-surface-variant">
                      {t('shop.konto.abos.platteGebucht', {
                        gebucht: Math.floor(entitlement.extraStorageMb / 1024),
                        angekommen: entitlement.diskAppliedGb ?? 0,
                      })}
                    </p>
                    {entitlement.provisioningError === 'disk_over_quota' && (
                      <p className="text-xs text-status-warning">
                        {t('shop.konto.abos.platteZuVoll')}
                      </p>
                    )}
                    {entitlement.provisioningError === 'disk_pending' && (
                      <p className="text-xs text-status-warning">
                        {t('shop.konto.abos.platteAusstehend')}
                      </p>
                    )}
                    {(entitlement.diskAppliedGb ?? 0) !==
                      Math.floor(entitlement.extraStorageMb / 1024) && (
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => void platteAnwenden(entitlement)}
                      >
                        {t('shop.konto.abos.platteAnwenden')}
                      </Button>
                    )}
                  </div>
                )}

              {entitlement.art === 'addon' &&
                entitlement.status === 'active' &&
                entitlement.extraBackups != null &&
                entitlement.serverId != null && (
                  <div className="space-y-2 border-t border-outline-variant/25 pt-3">
                    <p className="text-xs text-on-surface-variant">
                      {t('shop.konto.abos.backupGebucht', {
                        gebucht: entitlement.extraBackups,
                        verbraucht: entitlement.backupUsed ?? 0,
                      })}
                    </p>
                  </div>
                )}

              {hatAktionen && (
                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-outline-variant/25 pt-3">
                  <div className="flex flex-wrap items-center gap-2">
                    {aktiverServer && (
                      <>
                        <Link
                          to={`/servers/${entitlement.serverId}`}
                          className="rounded-lg border border-primary/30 bg-primary/10 px-3 py-1.5 text-xs font-medium text-primary transition-colors hover:bg-primary/20"
                        >
                          {t('shop.konto.abos.serverOeffnen')}
                        </Link>
                        <Link
                          to={`/servers/${entitlement.serverId}?action=switch`}
                          className="rounded-lg border border-outline-variant/40 bg-surface-container px-3 py-1.5 text-xs font-medium text-on-surface transition-colors hover:bg-surface-container-high"
                        >
                          {t('shop.konto.abos.spielWechseln')}
                        </Link>
                        {shopApi.pauseEntitlement && shopApi.resumeEntitlement && (
                          <Button
                            variant="secondary"
                            size="sm"
                            disabled={pauseBusyId === entitlement.id}
                            onClick={() => void togglePause(entitlement)}
                          >
                            {pauseBusyId === entitlement.id
                              ? t('common.loading')
                              : entitlement.pausedAt
                                ? t('shop.konto.abos.fortsetzen')
                                : t('shop.konto.abos.pausieren')}
                          </Button>
                        )}
                      </>
                    )}
                    {hatBackups && (
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => void toggleBackups(entitlement.id)}
                      >
                        {openBackupsEntId === entitlement.id
                          ? t('shop.konto.abos.weltBackupsSchliessen')
                          : t('shop.konto.abos.weltBackupsLaden')}
                      </Button>
                    )}
                    {zahlungsLink && (
                      <Link
                        to={KONTO_WEGE.zahlungsmethoden}
                        className="rounded-lg border border-status-warning/40 bg-status-warning/10 px-3 py-1.5 text-xs font-medium text-status-warning transition-colors hover:bg-status-warning/20"
                      >
                        {t('shop.konto.abos.zahlungsmethodePruefen')}
                      </Link>
                    )}
                  </div>
                  {kannSofortLoeschen && (
                    <Button
                      variant="destructive"
                      size="sm"
                      onClick={() => {
                        setFehler(null)
                        setPurgeConfirmName('')
                        setPurgeEntId(entitlement.id)
                      }}
                    >
                      {t('shop.konto.abos.jetztSofortLoeschen')}
                    </Button>
                  )}
                </div>
              )}

              {openBackupsEntId === entitlement.id && (
                <div className="space-y-2 rounded-xl border border-outline-variant/30 bg-surface-container p-3 text-xs">
                  {backupsLoadingId === entitlement.id ? (
                    <p className="text-on-surface-variant">{t('common.loading')}</p>
                  ) : backupsErrorId === entitlement.id ? (
                    <p role="alert" className="text-status-destructive">
                      {t('shop.konto.abos.weltBackupsFehler')}
                    </p>
                  ) : (backupsByEnt[entitlement.id] ?? []).filter((b) => b.downloadable).length === 0 ? (
                    <p className="text-on-surface-variant">{t('shop.konto.abos.weltBackupsLeer')}</p>
                  ) : (
                    <ul className="space-y-1.5">
                      {(backupsByEnt[entitlement.id] ?? [])
                        .filter((b) => b.downloadable)
                        .map((backup) => (
                          <li key={backup.id} className="flex flex-wrap items-center justify-between gap-2">
                            <span className="font-medium text-on-surface">
                              {backup.name}
                              {backup.sizeMb != null ? ` (${backup.sizeMb} MB)` : ''}
                            </span>
                            {shopApi.entitlementBackupDownloadUrl && (
                              <a
                                href={shopApi.entitlementBackupDownloadUrl(entitlement.id, backup.id)}
                                download
                                className="rounded-lg border border-primary/30 bg-primary/10 px-2.5 py-1 text-xs font-medium text-primary hover:bg-primary/20"
                              >
                                {t('shop.konto.abos.weltBackupHerunterladen')}
                              </a>
                            )}
                          </li>
                        ))}
                    </ul>
                  )}
                </div>
              )}
            </div>
          )
        })}
      </div>

      <Dialog
        open={Boolean(bestaetigeAbo)}
        onOpenChange={(open) => {
          if (!open && !laufendAboId) {
            setBestaetigeAboId(null)
            setDeletionMode('grace_period')
            setConfirmServerName('')
            setFehler(null)
          }
        }}
      >
        <DialogContent
          aria-labelledby="abo-kuendigen-titel"
          className="flex max-h-[90dvh] max-w-lg flex-col overflow-hidden p-0"
        >
          <DialogHeader>
            <DialogTitle id="abo-kuendigen-titel">
              {t('shop.konto.abos.kuendigenDialogTitel')}
            </DialogTitle>
            <DialogDescription>
              {bestaetigeAbo
                ? `${bestaetigeAbo.bezeichnung} · ${t('shop.konto.abos.kuendigenDialogBeschreibung')}`
                : ''}
            </DialogDescription>
          </DialogHeader>
          {bestaetigeAbo && (
            <div className="space-y-4 overflow-y-auto px-6 py-5">
              {fehler && (
                <p role="alert" className="text-sm text-status-destructive">
                  {fehler}
                </p>
              )}
              <div className="space-y-2.5 text-xs text-on-surface">
                <label className="flex cursor-pointer items-start gap-2.5 rounded-xl border border-outline-variant/30 bg-surface-container-low p-3">
                  <input
                    type="radio"
                    name={`cancel-mode-${bestaetigeAbo.id}`}
                    checked={deletionMode === 'grace_period'}
                    onChange={() => {
                      setDeletionMode('grace_period')
                      setConfirmServerName('')
                    }}
                  />
                  <span>
                    <span className="block font-semibold">{t('shop.konto.abos.modusGrace')}</span>
                    <span className="mt-0.5 block text-on-surface-variant">
                      {t('shop.konto.abos.modusGraceHinweis')}
                    </span>
                  </span>
                </label>
                <label className="flex cursor-pointer items-start gap-2.5 rounded-xl border border-outline-variant/30 bg-surface-container-low p-3">
                  <input
                    type="radio"
                    name={`cancel-mode-${bestaetigeAbo.id}`}
                    checked={deletionMode === 'end_of_period_immediate'}
                    onChange={() => {
                      setDeletionMode('end_of_period_immediate')
                      setConfirmServerName('')
                    }}
                  />
                  <span className="font-semibold">{t('shop.konto.abos.modusEndOfPeriod')}</span>
                </label>
                {bestaetigeAbo.canImmediateDelete && bestaetigeAbo.serverName && (
                  <label className="flex cursor-pointer items-start gap-2.5 rounded-xl border border-status-destructive/30 bg-status-destructive/5 p-3">
                    <input
                      type="radio"
                      name={`cancel-mode-${bestaetigeAbo.id}`}
                      checked={deletionMode === 'immediate'}
                      onChange={() => setDeletionMode('immediate')}
                    />
                    <span>
                      <span className="block font-semibold text-status-destructive">
                        {t('shop.konto.abos.modusImmediate')}
                      </span>
                      <span className="mt-0.5 block text-on-surface-variant">
                        {t('shop.konto.abos.modusImmediateHinweis')}
                      </span>
                    </span>
                  </label>
                )}
              </div>

              {deletionMode === 'immediate' && bestaetigeAbo.serverName && (
                <div className="space-y-2 rounded-xl border border-status-destructive/30 bg-status-destructive/10 p-3 text-xs">
                  <p className="text-status-destructive">
                    {t('shop.konto.abos.sofortLoeschenWarnung')}
                  </p>
                  <label className="block space-y-1.5">
                    <span className="block font-medium text-on-surface">
                      {t('shop.konto.abos.serverNameBestaetigenLabel', {
                        name: bestaetigeAbo.serverName,
                      })}
                    </span>
                    <Input
                      value={confirmServerName}
                      onChange={(e) => setConfirmServerName(e.target.value)}
                      placeholder={bestaetigeAbo.serverName}
                      aria-label={t('shop.konto.abos.serverNameBestaetigenLabel', {
                        name: bestaetigeAbo.serverName,
                      })}
                    />
                  </label>
                </div>
              )}
            </div>
          )}
          {bestaetigeAbo && (
            <DialogFooter>
              <Button
                variant="ghost"
                size="sm"
                disabled={laufendAboId === bestaetigeAbo.id}
                onClick={() => {
                  setBestaetigeAboId(null)
                  setDeletionMode('grace_period')
                  setConfirmServerName('')
                  setFehler(null)
                }}
              >
                {t('shop.konto.abos.abbrechen')}
              </Button>
              <Button
                variant="destructive"
                size="sm"
                disabled={laufendAboId === bestaetigeAbo.id || cancelConfirmMismatch}
                onClick={() => void kuendigenAusfuehren(bestaetigeAbo)}
              >
                {t('shop.konto.abos.kuendigenBestaetigen')}
              </Button>
            </DialogFooter>
          )}
        </DialogContent>
      </Dialog>

      <Dialog
        open={Boolean(purgeEnt && purgeEnt.serverName)}
        onOpenChange={(open) => {
          if (!open && !laufendPurgeId) {
            setPurgeEntId(null)
            setPurgeConfirmName('')
            setFehler(null)
          }
        }}
      >
        <DialogContent
          aria-labelledby="entitlement-loeschen-titel"
          className="flex max-h-[90dvh] max-w-lg flex-col overflow-hidden p-0"
        >
          <DialogHeader>
            <DialogTitle id="entitlement-loeschen-titel">
              {t('shop.konto.abos.sofortLoeschenDialogTitel')}
            </DialogTitle>
            <DialogDescription>
              {purgeEnt?.serverName || purgeEnt?.bezeichnung || ''}
            </DialogDescription>
          </DialogHeader>
          {purgeEnt && purgeEnt.serverName && (
            <div className="space-y-4 overflow-y-auto px-6 py-5 text-xs">
              {fehler && (
                <p role="alert" className="text-sm text-status-destructive">
                  {fehler}
                </p>
              )}
              <div className="space-y-2 rounded-xl border border-status-destructive/30 bg-status-destructive/10 p-3">
                <p className="text-status-destructive">
                  {t('shop.konto.abos.sofortLoeschenWarnung')}
                </p>
                <label className="block space-y-1.5">
                  <span className="block font-medium text-on-surface">
                    {t('shop.konto.abos.serverNameBestaetigenLabel', {
                      name: purgeEnt.serverName,
                    })}
                  </span>
                  <Input
                    value={purgeConfirmName}
                    onChange={(e) => setPurgeConfirmName(e.target.value)}
                    placeholder={purgeEnt.serverName}
                    aria-label={t('shop.konto.abos.serverNameBestaetigenLabel', {
                      name: purgeEnt.serverName,
                    })}
                  />
                </label>
              </div>
            </div>
          )}
          {purgeEnt && purgeEnt.serverName && (
            <DialogFooter>
              <Button
                variant="ghost"
                size="sm"
                disabled={laufendPurgeId === purgeEnt.id}
                onClick={() => {
                  setPurgeEntId(null)
                  setPurgeConfirmName('')
                  setFehler(null)
                }}
              >
                {t('shop.konto.abos.abbrechen')}
              </Button>
              <Button
                variant="destructive"
                size="sm"
                disabled={laufendPurgeId === purgeEnt.id || purgeNameMismatch}
                onClick={() => void entitlementSofortLoeschen(purgeEnt)}
              >
                {t('shop.konto.abos.sofortLoeschenBestaetigen')}
              </Button>
            </DialogFooter>
          )}
        </DialogContent>
      </Dialog>

      <Dialog
        open={Boolean(extendDialogAbo)}
        onOpenChange={(open) => {
          if (!open && extendingAboId !== extendDialogAbo?.id) {
            schliesseExtendDialog()
          }
        }}
      >
        <DialogContent
          aria-labelledby="abo-verlaengern-titel"
          className="flex max-h-[90dvh] max-w-lg flex-col overflow-hidden p-0"
        >
          <DialogHeader>
            <DialogTitle id="abo-verlaengern-titel">
              {t('shop.konto.abos.verlaengernDialogTitel')}
            </DialogTitle>
            <DialogDescription>{extendDialogAbo?.bezeichnung || ''}</DialogDescription>
          </DialogHeader>
          {extendDialogAbo && (() => {
            const extendWiderruf: CheckoutWiderrufState = {
              confirm_immediate_execution: extendImmediateExecution,
              confirm_withdrawal_loss: extendWithdrawalLoss,
            }
            const extendButtonsDisabled =
              extendingAboId === extendDialogAbo.id ||
              !extendImmediateExecution ||
              !extendWithdrawalLoss
            const zeigeKurzzeit =
              aktiveKurzzeitStufen.length > 0 && extendDialogAbo.addonId == null
            return (
              <div className="space-y-4 overflow-y-auto px-6 py-5 text-sm">
                <p className="text-xs text-on-surface-variant">
                  {t('shop.konto.abos.verlaengernDialogText')}
                </p>
                <CheckoutWiderrufCheckboxen
                  idPrefix="konto-extend"
                  immediateExecution={extendImmediateExecution}
                  withdrawalLoss={extendWithdrawalLoss}
                  onImmediateExecutionChange={setExtendImmediateExecution}
                  onWithdrawalLossChange={setExtendWithdrawalLoss}
                  disabled={extendingAboId === extendDialogAbo.id}
                />
                {fehler && (
                  <p role="alert" className="text-sm text-status-destructive">
                    {fehler}
                  </p>
                )}
                {zeigeKurzzeit && (
                  <div className="grid gap-2 sm:grid-cols-3">
                    {aktiveKurzzeitStufen.map((tier) => (
                      <Button
                        key={`extend-${tier.days}`}
                        variant="secondary"
                        size="sm"
                        disabled={extendButtonsDisabled}
                        onClick={() =>
                          void verlaengernAusfuehren(extendDialogAbo, extendWiderruf, 1, tier.days)
                        }
                        className="flex h-auto flex-col items-start gap-0.5 py-2.5 text-left"
                      >
                        <span className="font-semibold text-on-surface">
                          {t('shop.spiel.tage', { count: tier.days })}
                        </span>
                        {extendDialogAbo.preisCent > 0 && (
                          <span className="text-xs tabular-nums text-primary">
                            {formatEuro(kurzzeitPreisCent(extendDialogAbo.preisCent, tier))}
                          </span>
                        )}
                      </Button>
                    ))}
                  </div>
                )}
                <div className="grid gap-2 sm:grid-cols-3">
                  {([1, 3, 12] as const).map((monate) => {
                    const rabatt = RABATT_PROZENT[monate]
                    const preisCent =
                      extendDialogAbo.preisCent > 0
                        ? Math.round(extendDialogAbo.preisCent * monate * (1 - rabatt / 100))
                        : 0
                    return (
                      <Button
                        key={`extend-m-${monate}`}
                        variant="secondary"
                        size="sm"
                        disabled={extendButtonsDisabled}
                        onClick={() =>
                          void verlaengernAusfuehren(extendDialogAbo, extendWiderruf, monate)
                        }
                        className="flex h-auto flex-col items-start gap-0.5 py-2.5 text-left"
                      >
                        <span className="font-semibold text-on-surface">
                          {t('shop.spiel.monate', { count: monate })}
                        </span>
                        {preisCent > 0 && (
                          <span className="text-xs tabular-nums text-primary">
                            {formatEuro(preisCent)}
                          </span>
                        )}
                      </Button>
                    )
                  })}
                </div>
              </div>
            )
          })()}
          <DialogFooter>
            <Button
              variant="ghost"
              size="sm"
              disabled={extendingAboId === extendDialogAbo?.id}
              onClick={schliesseExtendDialog}
            >
              {t('shop.konto.abos.abbrechen')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

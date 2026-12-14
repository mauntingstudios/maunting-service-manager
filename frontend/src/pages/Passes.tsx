import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { Sparkles } from 'lucide-react'
import { Badge, Button, Spinner, Zustandsflaeche } from '@maunting/ui'
import {
  cancelMyPassSubscription,
  getPassesOverview,
  reactivateMyPassSubscription,
  type PassBillingInterval,
  type PassesOverviewResponse,
  type PassPlanDto,
} from '@/api/passes'
import { SanitizedApiError } from '@/api/client'
import { PassCheckoutDialog } from '@/components/passes/PassCheckoutDialog'
import {
  PassFaqSection,
  PassFeatureExplorer,
  PassPricingSection,
} from '@/components/passes/PassShowcase'
import { useHasPermission } from '@/hooks/useHasPermission'
import { useAuthStore } from '@/stores/authStore'
import { confirm } from '@/stores/confirmStore'
import { getPassBrandName, usePassSummaryStore } from '@/stores/passSummaryStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { toast } from '@/stores/toastStore'

export function Passes() {
  const { t, i18n } = useTranslation()
  const navigate = useNavigate()
  const locale = i18n.language || 'de-DE'
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const customName = usePublicSettingsStore((s) => s.branding?.custom_name)
  const currentUser = useAuthStore((s) => s.user)
  const canManagePasses = useHasPermission('passes.manage')

  const [overview, setOverview] = useState<PassesOverviewResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [interval, setInterval] = useState<PassBillingInterval>('month')
  const [checkoutPlan, setCheckoutPlan] = useState<PassPlanDto | null>(null)
  const [subBusy, setSubBusy] = useState(false)

  const loadOverview = useCallback(async () => {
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
  }, [t])

  useEffect(() => {
    if (!passesEnabled) {
      setLoading(false)
      return
    }
    void loadOverview()
  }, [passesEnabled, loadOverview])

  if (!passesEnabled) {
    return (
      <div className="mx-auto max-w-4xl p-6">
        <Zustandsflaeche
          art="leer"
          titel={getPassBrandName(customName)}
          text={t('passes.disabledMessage')}
        />
      </div>
    )
  }

  if (loading && !overview) {
    return (
      <div className="flex min-h-[50vh] items-center justify-center">
        <Spinner size="lg" className="text-primary" />
      </div>
    )
  }

  if (loadError && !overview) {
    return (
      <div className="mx-auto max-w-4xl p-6">
        <Zustandsflaeche
          art="fehler"
          titel={t('passes.loadFailed')}
          text={loadError}
          erneutLabel={t('common.retry')}
          onErneut={() => void loadOverview()}
        />
      </div>
    )
  }

  if (!overview) return null

  const brandName = overview.brand_name || getPassBrandName(customName)
  const currentPlan = overview.current_plan ?? null
  const subscription = overview.subscription ?? null
  const mods = overview.active_modules ?? {}

  const handleCancelSubscription = async () => {
    const ok = await confirm({
      title: t('passes.subscription.cancelConfirmTitle'),
      message: t('passes.subscription.cancelConfirmMessage'),
      confirmText: t('passes.subscription.cancelButton'),
      danger: true,
    })
    if (!ok) return
    setSubBusy(true)
    try {
      await cancelMyPassSubscription()
      toast.success(t('passes.subscription.cancelSuccess'))
      await loadOverview()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setSubBusy(false)
    }
  }

  const handleReactivateSubscription = async () => {
    setSubBusy(true)
    try {
      await reactivateMyPassSubscription()
      toast.success(t('passes.subscription.reactivateSuccess'))
      await loadOverview()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setSubBusy(false)
    }
  }

  return (
    <div className="mx-auto max-w-6xl space-y-12 p-4 sm:p-6">
      {/* Kompakter Hero mit abgerundeter Aura-Fläche */}
      <header className="msm-pass-hero-aura flex flex-col items-center gap-4 overflow-hidden rounded-2xl border border-outline-variant/20 px-6 py-8 text-center sm:py-10">
        <div className="flex flex-wrap items-center justify-center gap-2.5">
          {currentPlan && (
            <Badge variant={currentPlan.is_default_free ? 'default' : 'success'}>
              {t('passes.currentTierPill', { plan: currentPlan.name })}
            </Badge>
          )}
          {overview.is_owner && <Badge variant="info">Owner</Badge>}
          {subscription && (
            <span className="text-xs text-on-surface-variant">
              {subscription.cancel_at_period_end && subscription.current_period_end
                ? t('passes.subscription.endsAt', {
                    date: new Date(subscription.current_period_end).toLocaleDateString(locale),
                  })
                : subscription.current_period_end
                  ? t('passes.subscription.renewsAt', {
                      date: new Date(subscription.current_period_end).toLocaleDateString(locale),
                    })
                  : t('passes.subscription.assignedUnlimited')}
            </span>
          )}
        </div>

        <h1 className="font-headline text-3xl font-bold tracking-tight text-on-surface sm:text-4xl">
          {brandName}
        </h1>
        <p className="max-w-xl text-sm leading-relaxed text-on-surface-variant">
          {t('passes.subtitle')}
        </p>

        <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
          {subscription?.can_cancel && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={subBusy}
              onClick={() => void handleCancelSubscription()}
            >
              {t('passes.subscription.cancelButton')}
            </Button>
          )}
          {subscription?.can_reactivate && (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={subBusy}
              onClick={() => void handleReactivateSubscription()}
            >
              {t('passes.subscription.reactivateButton')}
            </Button>
          )}
          <Button
            type="button"
            variant="secondary"
            size="sm"
            className="gap-1.5"
            onClick={() => navigate('/profile?tab=collection')}
          >
            <Sparkles className="h-4 w-4 text-primary" aria-hidden="true" />
            <span>{t('passes.openCosmetics')}</span>
          </Button>
          {canManagePasses && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => navigate('/settings?tab=passes')}
            >
              {t('passes.openAdminSettings')}
            </Button>
          )}
        </div>
      </header>

      {/* Stufen & Detailvergleich direkt im Fokus */}
      <PassPricingSection
        id="panel-pass-plans"
        brandName={brandName}
        plans={overview.plans}
        currentPlan={currentPlan}
        activeModules={mods}
        interval={interval}
        onIntervalChange={setInterval}
        onSelectPlan={(plan) => setCheckoutPlan(plan)}
        showHeading={false}
      />

      {/* Ruhiger Modulentdecker & FAQ */}
      <div className="space-y-12 border-t border-outline-variant/20 pt-12">
        <PassFeatureExplorer
          brandName={brandName}
          plans={overview.plans}
          activeModules={mods}
        />

        <PassFaqSection brandName={brandName} />
      </div>

      {checkoutPlan && (
        <PassCheckoutDialog
          open={Boolean(checkoutPlan)}
          onOpenChange={(open) => {
            if (!open) setCheckoutPlan(null)
          }}
          brandName={brandName}
          plan={checkoutPlan}
          billingInterval={
            interval === 'year' && checkoutPlan.yearly_price_cents != null ? 'year' : 'month'
          }
          paymentMode={overview.payment_mode}
          billingDefaults={overview.billing_defaults}
          currentUsername={currentUser?.username}
          onCompleted={() => void loadOverview()}
        />
      )}
    </div>
  )
}

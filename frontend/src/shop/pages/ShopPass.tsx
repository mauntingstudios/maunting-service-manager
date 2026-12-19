import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Navigate, useNavigate, useSearchParams } from 'react-router-dom'
import { ArrowRight, Check, Layers, ShieldCheck, Sparkles, Zap } from 'lucide-react'
import { Badge, Button, Spinner, Zustandsflaeche } from '@maunting/ui'
import {
  getPassesOverview,
  getPublicPassCatalog,
  type PassBillingInterval,
  type PassPlanDto,
  type PassSubscriptionDto,
} from '@/api/passes'
import { SanitizedApiError } from '@/api/client'
import { shopCatalogApi, type ShopPublicBadgePromo } from '@/api/shop'
import { TageszeitHintergrund } from '@/components/layout/TageszeitHintergrund'
import {
  PassFaqSection,
  PassFeatureExplorer,
  PassPricingSection,
} from '@/components/passes/PassShowcase'
import {
  formatPassSubscriptionStatus,
  usePassSubscriptionActions,
} from '@/components/passes/passSubscriptionActions'
import { useEffectivePermissions, useHasPermission } from '@/hooks/useHasPermission'
import { PANEL_HOME } from '@/lib/panelWege'
import { useTageszeitMotiv } from '@/lib/tageszeit'
import { still } from '@/lib/still'
import { findePassRabattLabel } from '@/shop/preis'
import { useShopReveal } from '@/shop/useShopReveal'
import { useAuthStore } from '@/stores/authStore'
import { getPassBrandName, usePassSummaryStore } from '@/stores/passSummaryStore'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'

export function ShopPass({ ohneHintergrund = false }: { ohneHintergrund?: boolean } = {}) {
  const { t, i18n } = useTranslation()
  const locale = i18n.language || 'de-DE'
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const headerMotiv = useTageszeitMotiv('dashboard')
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const shopEnabled = usePublicSettingsStore((s) => s.shop_enabled)
  const customName = usePublicSettingsStore((s) => s.branding?.custom_name)
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated)
  const me = useEffectivePermissions()
  const permLoading = usePermissionsStore((s) => s.isLoading)
  const permError = usePermissionsStore((s) => s.error)
  const refreshPermissions = usePermissionsStore((s) => s.refresh)
  const canManagePasses = useHasPermission('passes.manage')
  const hasPassUse = Boolean(me?.is_owner || me?.global_keys.includes('passes.use'))
  const needsPermCheck = passesEnabled && isAuthenticated

  const [brandName, setBrandName] = useState(() => getPassBrandName(customName))
  const [plans, setPlans] = useState<PassPlanDto[]>([])
  const [currentPlan, setCurrentPlan] = useState<PassPlanDto | null>(null)
  const [subscription, setSubscription] = useState<PassSubscriptionDto | null>(null)
  const [isOwner, setIsOwner] = useState(false)
  const [activeModules, setActiveModules] = useState<Record<string, boolean>>({})
  const [badges, setBadges] = useState<ShopPublicBadgePromo[]>([])
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [interval, setInterval] = useState<PassBillingInterval>('month')
  const couponParam = (searchParams.get('coupon') ?? '').trim().toUpperCase()

  useShopReveal(`${plans.length}-${loading ? '1' : '0'}`)

  const loadCatalog = useCallback(async () => {
    setLoading(true)
    setLoadError(null)
    try {
      if (isAuthenticated) {
        const ov = await getPassesOverview()
        usePassSummaryStore.getState().setFromOverview(ov)
        setBrandName(ov.brand_name || getPassBrandName(customName))
        setPlans(ov.plans)
        setCurrentPlan(ov.current_plan ?? null)
        setSubscription(ov.subscription ?? null)
        setIsOwner(Boolean(ov.is_owner))
        setActiveModules(ov.active_modules ?? {})
      } else {
        const cat = await getPublicPassCatalog()
        setBrandName(cat.brand_name || getPassBrandName(customName))
        setPlans(cat.plans)
        setCurrentPlan(null)
        setSubscription(null)
        setIsOwner(false)
        setActiveModules(cat.active_modules ?? {})
      }
    } catch (err: unknown) {
      setLoadError(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setLoading(false)
    }
  }, [isAuthenticated, customName, t])

  useEffect(() => {
    if (needsPermCheck && me === null && !permLoading && !permError) {
      void refreshPermissions()
    }
  }, [needsPermCheck, me, permLoading, permError, refreshPermissions])

  useEffect(() => {
    if (!passesEnabled) {
      setLoading(false)
      return
    }
    if (needsPermCheck && (me === null || !hasPassUse)) {
      return
    }
    void loadCatalog()
  }, [passesEnabled, needsPermCheck, me, hasPassUse, loadCatalog])

  useEffect(() => {
    if (!shopEnabled) {
      setBadges([])
      return
    }
    const fetchPromos = shopCatalogApi.getPromos
    if (!fetchPromos) return
    let aktiv = true
    void fetchPromos()
      .then((res) => {
        if (aktiv) setBadges(res?.badges ?? [])
      })
      .catch((err: unknown) => {
        still(err, 'shopPass.promos')
        if (aktiv) setBadges([])
      })
    return () => {
      aktiv = false
    }
  }, [shopEnabled])

  const scrollToPlans = () => {
    document.getElementById('pass-stufen')?.scrollIntoView({ behavior: 'smooth' })
  }

  const featuredPaidPlan =
    plans.find((p) => p.is_featured && !p.is_default_free) ??
    plans.find((p) => !p.is_default_free) ??
    null

  const passRabattLabel = findePassRabattLabel(badges)

  const { subBusy, handleCancelSubscription, handleReactivateSubscription } =
    usePassSubscriptionActions(loadCatalog)

  const handleSelectPlan = (plan: PassPlanDto) => {
    if (!isAuthenticated) {
      navigate('/login?redirect=/pass')
      return
    }
    const params = new URLSearchParams({
      plan: String(plan.id),
      interval,
    })
    if (couponParam) params.set('coupon', couponParam)
    navigate(`/pass/kasse?${params.toString()}`)
  }

  if (!passesEnabled) {
    return (
      <div className="mx-auto max-w-4xl px-4 py-16 sm:px-6">
        <Zustandsflaeche
          art="leer"
          titel={getPassBrandName(customName)}
          text={t('passes.disabledMessage')}
        />
      </div>
    )
  }

  if (needsPermCheck && permError && me === null) {
    return (
      <div className="mx-auto max-w-4xl px-4 py-16 sm:px-6">
        <Zustandsflaeche
          art="fehler"
          titel={t('routes.errorTitle')}
          text={t('routes.errorBody')}
          erneutLabel={t('common.retry')}
          onErneut={() => void refreshPermissions()}
        />
      </div>
    )
  }

  if (needsPermCheck && me === null) {
    return (
      <div className="flex min-h-[55vh] items-center justify-center">
        <Spinner size="lg" className="text-primary" />
      </div>
    )
  }

  if (needsPermCheck && !hasPassUse) {
    return <Navigate to={PANEL_HOME} replace />
  }

  if (loading && plans.length === 0) {
    return (
      <div className="flex min-h-[55vh] items-center justify-center">
        <Spinner size="lg" className="text-primary" />
      </div>
    )
  }

  if (loadError && plans.length === 0) {
    return (
      <div className="mx-auto max-w-4xl px-4 py-16 sm:px-6">
        <Zustandsflaeche
          art="fehler"
          titel={t('passes.loadFailed')}
          text={loadError}
          erneutLabel={t('common.retry')}
          onErneut={() => void loadCatalog()}
        />
      </div>
    )
  }

  return (
    <div className="relative isolate pb-16">
      {!ohneHintergrund && (
        <TageszeitHintergrund
          motiv={headerMotiv}
          hoehe="h-[520px] sm:h-[580px] lg:h-[640px]"
          deckkraft="opacity-55"
          ebene="-z-10"
        />
      )}
      {/* 1. Zentrierter Hero */}
      <section className="msm-pass-hero-aura border-b border-outline-variant/20">
        <div className="mx-auto flex max-w-3xl flex-col items-center gap-5 px-4 py-14 text-center sm:px-6 lg:py-20">
          <div className="flex flex-wrap items-center justify-center gap-2">
            <Badge variant="success">{brandName}</Badge>
            {currentPlan && (
              <Badge variant={currentPlan.is_default_free ? 'default' : 'success'}>
                {t('passes.currentTierPill', { plan: currentPlan.name })}
              </Badge>
            )}
            {isOwner && <Badge variant="info">{t('passes.ownerBadge')}</Badge>}
            {passRabattLabel && (
              <Badge variant="warning">{passRabattLabel}</Badge>
            )}
          </div>

          {subscription && (
            <p
              data-testid="pass-subscription-status"
              className={`max-w-xl text-xs leading-relaxed ${
                subscription.cancel_at_period_end
                  ? 'text-status-warning'
                  : 'text-on-surface-variant'
              }`}
            >
              {formatPassSubscriptionStatus(subscription, t, locale)}
            </p>
          )}

          <div className="space-y-3">
            <h1 className="font-headline text-4xl font-bold tracking-tight text-on-surface sm:text-5xl">
              {brandName}
            </h1>
            <p className="mx-auto max-w-xl text-base leading-relaxed text-on-surface-variant">
              {t('passes.storefront.heroLead', { brand: brandName })}
            </p>
          </div>

          <div className="flex flex-wrap items-center justify-center gap-3">
            {featuredPaidPlan && (
              <Button
                type="button"
                variant="primary"
                size="md"
                className="gap-2"
                onClick={() => handleSelectPlan(featuredPaidPlan)}
              >
                <span>{t('passes.storefront.heroPrimaryCta', { brand: brandName })}</span>
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Button>
            )}
            <Button type="button" variant="secondary" size="md" onClick={scrollToPlans}>
              {t('passes.storefront.heroSecondaryCta')}
            </Button>
          </div>

          {isAuthenticated && (
            <div className="flex flex-wrap items-center justify-center gap-2 pt-0.5">
              {subscription?.can_cancel && (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={subBusy}
                  onClick={() => void handleCancelSubscription(subscription)}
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
          )}

          <ul className="flex flex-wrap items-center justify-center gap-x-5 gap-y-2 pt-1 text-xs text-on-surface-variant">
            <li className="inline-flex items-center gap-1.5">
              <Check className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
              <span>{t('passes.storefront.heroFacts.instant')}</span>
            </li>
            <li className="inline-flex items-center gap-1.5">
              <Check className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
              <span>{t('passes.storefront.heroFacts.cancelAnytime')}</span>
            </li>
            <li className="inline-flex items-center gap-1.5">
              <Check className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
              <span>{t('passes.storefront.heroFacts.accountWide')}</span>
            </li>
          </ul>
        </div>
      </section>

      <div className="mx-auto max-w-7xl space-y-16 px-4 pt-12 sm:px-6 lg:px-8">
        {/* 2. Stufen & Detail-Vergleich direkt nach dem Hero */}
        <div data-shop-reveal className="msm-shop-reveal msm-shop-reveal-fallback">
          <PassPricingSection
            id="pass-stufen"
            brandName={brandName}
            plans={plans}
            currentPlan={currentPlan}
            activeModules={activeModules}
            interval={interval}
            onIntervalChange={setInterval}
            onSelectPlan={handleSelectPlan}
          />
        </div>

        {/* 3. Ruhige Prinzipien + interaktiver Feature-Entdecker */}
        <section
          data-shop-reveal
          className="msm-shop-reveal msm-shop-reveal-fallback space-y-8 border-t border-outline-variant/20 pt-12"
          aria-label={t('passes.storefront.whatIsHeading', { brand: brandName })}
        >
          <div className="mx-auto max-w-2xl space-y-2 text-center">
            <h2 className="font-headline text-2xl font-bold text-on-surface sm:text-3xl">
              {t('passes.storefront.whatIsHeading', { brand: brandName })}
            </h2>
            <p className="text-sm text-on-surface-variant">
              {t('passes.storefront.whatIsSubheading')}
            </p>
          </div>

          <div className="grid grid-cols-1 gap-6 border-y border-outline-variant/20 py-6 md:grid-cols-3">
            <div className="flex items-start gap-3">
              <Layers className="mt-0.5 h-5 w-5 shrink-0 text-primary" aria-hidden="true" />
              <div>
                <h3 className="text-sm font-semibold text-on-surface">
                  {t('passes.storefront.principles.one.title')}
                </h3>
                <p className="mt-1 text-xs leading-relaxed text-on-surface-variant">
                  {t('passes.storefront.principles.one.text')}
                </p>
              </div>
            </div>
            <div className="flex items-start gap-3">
              <Zap className="mt-0.5 h-5 w-5 shrink-0 text-primary" aria-hidden="true" />
              <div>
                <h3 className="text-sm font-semibold text-on-surface">
                  {t('passes.storefront.principles.two.title')}
                </h3>
                <p className="mt-1 text-xs leading-relaxed text-on-surface-variant">
                  {t('passes.storefront.principles.two.text')}
                </p>
              </div>
            </div>
            <div className="flex items-start gap-3">
              <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0 text-primary" aria-hidden="true" />
              <div>
                <h3 className="text-sm font-semibold text-on-surface">
                  {t('passes.storefront.principles.three.title')}
                </h3>
                <p className="mt-1 text-xs leading-relaxed text-on-surface-variant">
                  {t('passes.storefront.principles.three.text')}
                </p>
              </div>
            </div>
          </div>

          <PassFeatureExplorer
            brandName={brandName}
            plans={plans}
            activeModules={activeModules}
          />
        </section>

        {/* 4. Häufige Fragen */}
        <div
          data-shop-reveal
          className="msm-shop-reveal msm-shop-reveal-fallback border-t border-outline-variant/20 pt-12"
        >
          <PassFaqSection brandName={brandName} />
        </div>

        {/* 5. Abschluss-CTA */}
        <section
          data-shop-reveal
          className="msm-shop-reveal msm-shop-reveal-fallback msm-pass-hero-aura rounded-2xl border border-outline-variant/25 px-6 py-10 text-center"
        >
          <div className="mx-auto max-w-xl space-y-4">
            <h2 className="font-headline text-2xl font-bold text-on-surface sm:text-3xl">
              {t('passes.storefront.bottomCta.heading', { brand: brandName })}
            </h2>
            <p className="text-sm text-on-surface-variant">
              {t('passes.storefront.bottomCta.subheading')}
            </p>
            <div className="pt-1">
              <Button
                type="button"
                variant="primary"
                size="md"
                className="gap-2"
                onClick={() =>
                  featuredPaidPlan ? handleSelectPlan(featuredPaidPlan) : scrollToPlans()
                }
              >
                <span>{t('passes.storefront.heroPrimaryCta', { brand: brandName })}</span>
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Button>
            </div>
          </div>
        </section>
      </div>

    </div>
  )
}

import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { Button, Input, Spinner, Switch, Zustandsflaeche } from '@maunting/ui'
import {
  checkoutPassPlan,
  getPassesOverview,
  getPublicPassCatalog,
  type PassBillingDefaults,
  type PassBillingInterval,
  type PassPaymentMode,
  type PassPlanDto,
} from '@/api/passes'
import { SanitizedApiError } from '@/api/client'
import { useHasPermission } from '@/hooks/useHasPermission'
import { isSafeCheckoutRedirectUrl, isSelfGiftTarget } from '@/components/passes/passHelpers'
import { useAuthStore } from '@/stores/authStore'
import { getPassBrandName } from '@/stores/passSummaryStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { ShopKasseRahmen } from '../components/ShopKasseRahmen'

export function ShopPassKasse() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const customName = usePublicSettingsStore((s) => s.branding?.custom_name)
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated)
  const currentUser = useAuthStore((s) => s.user)
  const canOpenShopSettings = useHasPermission('panel.settings.write')
  const canUseAi = useHasPermission('ai.chat.use')

  const planIdParam = Number(searchParams.get('plan'))
  const intervalParam: PassBillingInterval =
    searchParams.get('interval') === 'year' ? 'year' : 'month'
  const queryCoupon = (searchParams.get('coupon') ?? '').trim().toUpperCase()

  const [brandName, setBrandName] = useState(() => getPassBrandName(customName))
  const [plans, setPlans] = useState<PassPlanDto[]>([])
  const [paymentMode, setPaymentMode] = useState<PassPaymentMode>('unconfigured')
  const [billingDefaults, setBillingDefaults] = useState<PassBillingDefaults | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [asGift, setAsGift] = useState(false)
  const [recipientUsername, setRecipientUsername] = useState('')

  const loadData = useCallback(async () => {
    setLoading(true)
    setLoadError(null)
    try {
      if (isAuthenticated) {
        const ov = await getPassesOverview()
        setBrandName(ov.brand_name || getPassBrandName(customName))
        setPlans(ov.plans)
        setPaymentMode(ov.payment_mode)
        setBillingDefaults(ov.billing_defaults ?? null)
      } else {
        const cat = await getPublicPassCatalog()
        setBrandName(cat.brand_name || getPassBrandName(customName))
        setPlans(cat.plans)
        setPaymentMode('unconfigured')
        setBillingDefaults(null)
      }
    } catch (err: unknown) {
      setLoadError(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setLoading(false)
    }
  }, [isAuthenticated, customName, t])

  useEffect(() => {
    if (!passesEnabled) {
      setLoading(false)
      return
    }
    void loadData()
  }, [passesEnabled, loadData])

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
          onErneut={() => void loadData()}
        />
      </div>
    )
  }

  const plan = plans.find((item) => item.id === planIdParam) ?? null
  if (!plan || plan.is_default_free) {
    return (
      <section className="mx-auto max-w-3xl px-4 py-20 sm:px-6">
        <Zustandsflaeche
          art="fehler"
          titel={t('passes.loadFailed')}
          text={t('passes.emptyHint')}
        />
        <div className="mt-6 text-center">
          <Link to="/pass" className="text-sm font-semibold text-primary hover:underline">
            {t('shop.kasse.zurueckPass')}
          </Link>
        </div>
      </section>
    )
  }

  const interval: PassBillingInterval =
    intervalParam === 'year' && plan.yearly_price_cents != null ? 'year' : 'month'
  const isYearly = interval === 'year'
  const basisSumme = isYearly
    ? Number(plan.yearly_price_cents ?? 0)
    : Number(plan.monthly_price_cents ?? 0)
  const paymentBlocked = paymentMode === 'unconfigured' && basisSumme > 0

  const produktAbschnitt = (
    <>
      {plan.has_ai_role && !canUseAi && (
        <p className="rounded-xl border border-status-warning/35 bg-status-warning/10 px-3.5 py-2.5 text-xs leading-relaxed text-on-surface">
          {t('passes.checkout.aiRoleMissingHint')}
        </p>
      )}

      <div className="flex items-center justify-between gap-3 rounded-xl border border-outline-variant/25 bg-surface-container-low/60 px-3.5 py-2.5">
        <div>
          <div className="text-sm font-medium text-on-surface">
            {t('passes.checkout.giftToggle')}
          </div>
          <div className="text-xs text-on-surface-variant">
            {t('passes.checkout.giftHint')}
          </div>
        </div>
        <Switch
          checked={asGift}
          onCheckedChange={setAsGift}
          aria-label={t('passes.checkout.giftToggle')}
        />
      </div>

      {asGift && (
        <Input
          label={t('passes.checkout.recipientLabel')}
          value={recipientUsername}
          onChange={(event) => setRecipientUsername(event.target.value)}
          placeholder={t('passes.checkout.recipientPlaceholder')}
          maxLength={64}
        />
      )}
    </>
  )

  const formHinweis = paymentBlocked ? (
    <div className="space-y-2 rounded-xl border border-status-warning/40 bg-status-warning/10 p-3 text-xs text-on-surface">
      <p>{t('passes.checkout.stripeMissingHint')}</p>
      {canOpenShopSettings && (
        <Button
          type="button"
          size="sm"
          variant="secondary"
          onClick={() => navigate('/settings?tab=shop')}
        >
          {t('passes.admin.openShopPaymentSettings')}
        </Button>
      )}
    </div>
  ) : undefined

  const zusammenfassung = (
    <>
      <p className="text-sm text-on-surface-variant">
        {plan.description || plan.tagline || brandName}
      </p>
      <dl className="space-y-2 text-sm">
        <div className="flex justify-between gap-3">
          <dt className="text-on-surface-variant">{t('shop.kasse.produkt')}</dt>
          <dd className="text-on-surface">
            {brandName} · {plan.name}
          </dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt className="text-on-surface-variant">{t('shop.kasse.laufzeit')}</dt>
          <dd className="text-on-surface">
            {isYearly ? t('passes.interval.yearly') : t('passes.interval.monthly')}
          </dd>
        </div>
        {asGift && (
          <div className="flex justify-between gap-3">
            <dt className="text-on-surface-variant">{t('passes.checkout.recipientLabel')}</dt>
            <dd className="text-on-surface">
              {recipientUsername.trim() || t('passes.checkout.recipientPlaceholder')}
            </dd>
          </div>
        )}
      </dl>
      {asGift && (
        <p className="text-xs text-on-surface-variant">{t('passes.checkout.giftSummary')}</p>
      )}
    </>
  )

  return (
    <ShopKasseRahmen
      zurueckLink="/pass"
      zurueckLabel={t('shop.kasse.zurueckPass')}
      erfolgZurueckLink="/pass"
      erfolgZurueckLabel={t('shop.kasse.zurueckPass')}
      zusammenfassung={zusammenfassung}
      basisSumme={basisSumme}
      couponKind="pass"
      couponPlanId={null}
      produktAbschnitt={produktAbschnitt}
      formHinweis={formHinweis}
      vorgabe={{
        email: billingDefaults?.buyer_email ?? currentUser?.email ?? '',
        name: billingDefaults?.buyer_name ?? '',
        strasse: billingDefaults?.buyer_street ?? '',
        plz: billingDefaults?.buyer_postal_code ?? '',
        stadt: billingDefaults?.buyer_city ?? '',
        land: billingDefaults?.buyer_country ?? 'DE',
      }}
      resetKey={`${plan.id}|${interval}|${asGift ? recipientUsername.trim().toLowerCase() : ''}|${paymentMode}|${queryCoupon}`}
      vorAbsenden={() => {
        if (asGift && !recipientUsername.trim()) {
          return t('passes.checkout.recipientRequired')
        }
        if (asGift && isSelfGiftTarget(recipientUsername, currentUser?.username)) {
          return t('passes.checkout.selfGiftError')
        }
        if (paymentBlocked) return t('passes.checkout.stripeMissingHint')
        return null
      }}
      onZahlen={async (daten) => {
        const res = await checkoutPassPlan({
          plan_id: plan.id,
          billing_interval: interval,
          ...(asGift ? { target_username: recipientUsername.trim() } : {}),
          use_demo: paymentMode === 'demo',
          ...(daten.gutscheinCode ? { coupon_code: daten.gutscheinCode } : {}),
          ...daten.adresse,
          ...daten.widerruf,
          return_url: '/pass?checkout=success',
          cancel_url: '/pass?checkout=cancel',
        })
        if (isSafeCheckoutRedirectUrl(res.checkout_url)) {
          window.location.assign(res.checkout_url)
          return { weitergeleitet: true }
        }
        return { orderNumber: res.order_number }
      }}
    />
  )
}

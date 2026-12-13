import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { ChevronDown, CreditCard, Info } from 'lucide-react'
import { Button, Input } from '@maunting/ui'
import type { PassBillingDefaults, PassPaymentMode } from '@/api/passes'

export function hasCompleteBillingDefaults(defaults?: PassBillingDefaults | null): boolean {
  if (!defaults) return false
  return Boolean(
    defaults.buyer_name?.trim() &&
      defaults.buyer_street?.trim() &&
      defaults.buyer_postal_code?.trim() &&
      defaults.buyer_city?.trim() &&
      defaults.buyer_country?.trim() &&
      defaults.buyer_email?.trim(),
  )
}

export function useCheckoutBillingState(
  open: boolean,
  billingDefaults?: PassBillingDefaults | null,
  resetKey?: string | number | null,
) {
  const [couponCode, setCouponCode] = useState('')
  const [showBilling, setShowBilling] = useState(false)
  const [buyerName, setBuyerName] = useState('')
  const [buyerStreet, setBuyerStreet] = useState('')
  const [buyerPostalCode, setBuyerPostalCode] = useState('')
  const [buyerCity, setBuyerCity] = useState('')
  const [buyerCountry, setBuyerCountry] = useState('DE')
  const [buyerEmail, setBuyerEmail] = useState('')

  useEffect(() => {
    if (!open) return
    const completeDefaults = hasCompleteBillingDefaults(billingDefaults)
    setCouponCode('')
    setShowBilling(completeDefaults)
    setBuyerName(billingDefaults?.buyer_name ?? '')
    setBuyerStreet(billingDefaults?.buyer_street ?? '')
    setBuyerPostalCode(billingDefaults?.buyer_postal_code ?? '')
    setBuyerCity(billingDefaults?.buyer_city ?? '')
    setBuyerCountry(billingDefaults?.buyer_country ?? (completeDefaults ? 'DE' : ''))
    setBuyerEmail(billingDefaults?.buyer_email ?? '')
  }, [open, resetKey, billingDefaults])

  const billingValues = [
    buyerName,
    buyerStreet,
    buyerPostalCode,
    buyerCity,
    buyerCountry,
    buyerEmail,
  ]
  const anyBillingFilled = showBilling && billingValues.some((v) => v.trim().length > 0)
  const allBillingFilled = showBilling && billingValues.every((v) => v.trim().length > 0)
  const billingIncomplete = anyBillingFilled && !allBillingFilled

  const buildPayloadFields = useCallback(
    () => ({
      coupon_code: couponCode.trim() ? couponCode.trim().toUpperCase() : undefined,
      ...(allBillingFilled
        ? {
            buyer_name: buyerName.trim(),
            buyer_street: buyerStreet.trim(),
            buyer_postal_code: buyerPostalCode.trim(),
            buyer_city: buyerCity.trim(),
            buyer_country: buyerCountry.trim().toUpperCase(),
            buyer_email: buyerEmail.trim(),
          }
        : {}),
    }),
    [
      couponCode,
      allBillingFilled,
      buyerName,
      buyerStreet,
      buyerPostalCode,
      buyerCity,
      buyerCountry,
      buyerEmail,
    ],
  )

  return {
    couponCode,
    setCouponCode,
    showBilling,
    setShowBilling,
    buyerName,
    setBuyerName,
    buyerStreet,
    setBuyerStreet,
    buyerPostalCode,
    setBuyerPostalCode,
    buyerCity,
    setBuyerCity,
    buyerCountry,
    setBuyerCountry,
    buyerEmail,
    setBuyerEmail,
    allBillingFilled,
    billingIncomplete,
    buildPayloadFields,
  }
}

export interface CheckoutBillingFieldsProps {
  state: ReturnType<typeof useCheckoutBillingState>
  paymentMode: PassPaymentMode
  canOpenShopSettings: boolean
  onCloseDialog: () => void
}

export function CheckoutBillingFields({
  state,
  paymentMode,
  canOpenShopSettings,
  onCloseDialog,
}: CheckoutBillingFieldsProps) {
  const { t } = useTranslation()
  const navigate = useNavigate()

  return (
    <>
      <Input
        label={t('passes.checkout.couponLabel')}
        placeholder={t('passes.checkout.couponPlaceholder')}
        value={state.couponCode}
        maxLength={48}
        autoComplete="off"
        autoCorrect="off"
        autoCapitalize="characters"
        spellCheck={false}
        onChange={(e) => state.setCouponCode(e.target.value)}
      />

      <div className="rounded-xl border border-outline-variant/30 bg-surface-container/40 p-3">
        <button
          type="button"
          aria-expanded={state.showBilling}
          onClick={() => {
            const next = !state.showBilling
            state.setShowBilling(next)
            if (next && !state.buyerCountry.trim()) state.setBuyerCountry('DE')
          }}
          className="flex w-full items-center justify-between text-left text-xs font-semibold text-on-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
        >
          <span>{t('passes.checkout.billingToggle')}</span>
          <ChevronDown
            className={`h-4 w-4 text-on-surface-variant transition-transform ${state.showBilling ? 'rotate-180' : ''}`}
            aria-hidden="true"
          />
        </button>

        {state.showBilling && (
          <fieldset className="mt-3 space-y-2.5 border-t border-outline-variant/25 pt-3">
            <legend className="sr-only">{t('passes.checkout.billingLegend')}</legend>
            <Input
              label={t('passes.checkout.buyerName')}
              value={state.buyerName}
              maxLength={160}
              autoComplete="name"
              onChange={(e) => state.setBuyerName(e.target.value)}
            />
            <Input
              label={t('passes.checkout.buyerStreet')}
              value={state.buyerStreet}
              maxLength={160}
              autoComplete="street-address"
              onChange={(e) => state.setBuyerStreet(e.target.value)}
            />
            <div className="grid grid-cols-3 gap-2">
              <Input
                label={t('passes.checkout.buyerPostalCode')}
                value={state.buyerPostalCode}
                maxLength={16}
                autoComplete="postal-code"
                autoCorrect="off"
                spellCheck={false}
                onChange={(e) => state.setBuyerPostalCode(e.target.value)}
              />
              <div className="col-span-2">
                <Input
                  label={t('passes.checkout.buyerCity')}
                  value={state.buyerCity}
                  maxLength={120}
                  autoComplete="address-level2"
                  onChange={(e) => state.setBuyerCity(e.target.value)}
                />
              </div>
            </div>
            <div className="grid grid-cols-3 gap-2">
              <Input
                label={t('passes.checkout.buyerCountry')}
                value={state.buyerCountry}
                maxLength={2}
                autoComplete="country"
                autoCorrect="off"
                autoCapitalize="characters"
                spellCheck={false}
                onChange={(e) => state.setBuyerCountry(e.target.value.toUpperCase())}
              />
              <div className="col-span-2">
                <Input
                  label={t('passes.checkout.buyerEmail')}
                  type="email"
                  value={state.buyerEmail}
                  maxLength={254}
                  autoComplete="email"
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                  onChange={(e) => state.setBuyerEmail(e.target.value)}
                />
              </div>
            </div>
            {state.billingIncomplete && (
              <p className="text-xs font-medium text-status-destructive" role="alert">
                {t('passes.checkout.billingIncomplete')}
              </p>
            )}
          </fieldset>
        )}
      </div>

      {paymentMode === 'stripe' && (
        <div className="flex items-start gap-2.5 rounded-xl border border-outline-variant/30 bg-surface-container/60 p-3 text-xs text-on-surface-variant">
          <CreditCard className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
          <span>{t('passes.checkout.stripeHint')}</span>
        </div>
      )}

      {paymentMode === 'demo' && (
        <div className="flex items-start gap-2.5 rounded-xl border border-primary/30 bg-primary/10 p-3 text-xs text-on-surface">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
          <span>{t('passes.checkout.devAutoModeHint')}</span>
        </div>
      )}

      {paymentMode === 'unconfigured' && (
        <div className="space-y-2 rounded-xl border border-status-warning/40 bg-status-warning/10 p-3 text-xs text-on-surface">
          <p>{t('passes.checkout.stripeMissingHint')}</p>
          {canOpenShopSettings && (
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => {
                onCloseDialog()
                navigate('/settings?tab=shop')
              }}
            >
              {t('passes.admin.openShopPaymentSettings')}
            </Button>
          )}
        </div>
      )}
    </>
  )
}

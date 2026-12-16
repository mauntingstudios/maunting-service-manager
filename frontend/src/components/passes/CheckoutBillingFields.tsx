import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { ChevronDown, CreditCard, Info } from 'lucide-react'
import { Button, Dropdown, Input } from '@maunting/ui'
import type { PassBillingDefaults, PassPaymentMode } from '@/api/passes'

/** Feste Länderliste für Kasse und Kosmetik-Checkout (ISO-2). */
export const CHECKOUT_LAENDER = ['DE', 'AT', 'CH'] as const
export const CHECKOUT_EMAIL_MUSTER = /^[^\s@]+@[^\s@]+\.[^\s@]+$/

export interface CheckoutAdresse {
  email: string
  name: string
  strasse: string
  plz: string
  stadt: string
  land: string
}

export interface CheckoutAdressePayload {
  buyer_email: string
  buyer_name?: string
  buyer_street?: string
  buyer_postal_code?: string
  buyer_city?: string
  buyer_country?: string
}

export function leereCheckoutAdresse(): CheckoutAdresse {
  return { email: '', name: '', strasse: '', plz: '', stadt: '', land: 'DE' }
}

/** Führt ein gespeichertes Land auf die feste Checkout-Liste zurück. */
export function normiereCheckoutLand(wert?: string | null): string {
  const code = (wert ?? '').trim().toUpperCase()
  return (CHECKOUT_LAENDER as readonly string[]).includes(code) ? code : 'DE'
}

/** Anzeigenamen der festen Länderliste in der Sprache der Oberfläche. */
export function checkoutLaenderOptionen(sprache: string): { value: string; label: string }[] {
  let namen: Intl.DisplayNames | null = null
  try {
    namen = new Intl.DisplayNames([sprache || 'de'], { type: 'region' })
  } catch {
    namen = null
  }
  return CHECKOUT_LAENDER.map((code) => ({ value: code, label: namen?.of(code) ?? code }))
}

function anschriftFelder(adresse: CheckoutAdresse): string[] {
  return [adresse.name, adresse.strasse, adresse.plz, adresse.stadt].map((wert) => wert.trim())
}

export function checkoutAdresseAngefangen(adresse: CheckoutAdresse): boolean {
  return anschriftFelder(adresse).some((wert) => wert.length > 0) || adresse.email.trim().length > 0
}

export function checkoutAdresseVollstaendig(adresse: CheckoutAdresse): boolean {
  return (
    anschriftFelder(adresse).every((wert) => wert.length > 0) &&
    CHECKOUT_EMAIL_MUSTER.test(adresse.email.trim())
  )
}

/** Prüft E-Mail und Anschrift; die Anschrift ist optional, aber nie halb ausgefüllt. */
export function pruefeCheckoutAdresse(
  adresse: CheckoutAdresse,
): 'emailFehlt' | 'emailUngueltig' | 'adresseFehlt' | null {
  const email = adresse.email.trim()
  if (!email) return 'emailFehlt'
  if (!CHECKOUT_EMAIL_MUSTER.test(email)) return 'emailUngueltig'
  const anschrift = anschriftFelder(adresse)
  if (anschrift.some((wert) => wert.length > 0) && !anschrift.every((wert) => wert.length > 0)) {
    return 'adresseFehlt'
  }
  return null
}

/** Baut die Bestellfelder aus der Anschrift; ohne volle Anschrift nur die E-Mail. */
export function checkoutAdresseZuPayload(adresse: CheckoutAdresse): CheckoutAdressePayload {
  const anschrift = anschriftFelder(adresse)
  return {
    buyer_email: adresse.email.trim(),
    ...(anschrift.every((wert) => wert.length > 0)
      ? {
          buyer_name: anschrift[0],
          buyer_street: anschrift[1],
          buyer_postal_code: anschrift[2],
          buyer_city: anschrift[3],
          buyer_country: normiereCheckoutLand(adresse.land),
        }
      : {}),
  }
}

export function CheckoutAdresseFelder({
  adresse,
  onChange,
  idPrefix,
}: {
  adresse: CheckoutAdresse
  onChange: (patch: Partial<CheckoutAdresse>) => void
  idPrefix: string
}) {
  const { t, i18n } = useTranslation()
  const laender = checkoutLaenderOptionen(i18n.language || 'de')
  return (
    <div className="space-y-3">
      <Input
        id={`${idPrefix}-email`}
        label={t('shop.kasse.email')}
        type="email"
        autoComplete="email"
        value={adresse.email}
        onChange={(event) => onChange({ email: event.target.value })}
        placeholder={t('shop.kasse.emailPlatzhalter')}
      />
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="sm:col-span-2">
          <Input
            id={`${idPrefix}-name`}
            label={t('shop.kasse.name')}
            autoComplete="name"
            value={adresse.name}
            onChange={(event) => onChange({ name: event.target.value })}
          />
        </div>
        <div className="sm:col-span-2">
          <Input
            id={`${idPrefix}-strasse`}
            label={t('shop.kasse.strasse')}
            autoComplete="street-address"
            value={adresse.strasse}
            onChange={(event) => onChange({ strasse: event.target.value })}
          />
        </div>
        <Input
          id={`${idPrefix}-plz`}
          label={t('shop.kasse.plz')}
          autoComplete="postal-code"
          value={adresse.plz}
          onChange={(event) => onChange({ plz: event.target.value })}
        />
        <Input
          id={`${idPrefix}-stadt`}
          label={t('shop.kasse.stadt')}
          autoComplete="address-level2"
          value={adresse.stadt}
          onChange={(event) => onChange({ stadt: event.target.value })}
        />
        <div className="space-y-1.5 sm:col-span-2">
          <span className="block text-sm font-semibold text-on-surface">
            {t('shop.kasse.land')}
          </span>
          <Dropdown
            value={adresse.land}
            onChange={(wert) => onChange({ land: wert })}
            aria-label={t('shop.kasse.land')}
            options={laender}
          />
        </div>
      </div>
    </div>
  )
}

export function CheckoutGutscheinFeld({
  id,
  wert,
  onWertChange,
  label,
  placeholder,
  aktion,
  fehler,
}: {
  id: string
  wert: string
  onWertChange: (wert: string) => void
  label: string
  placeholder: string
  aktion?: ReactNode
  fehler?: string
}) {
  return (
    <div className="space-y-1.5">
      <div className="flex items-end gap-2">
        <div className="min-w-0 flex-1">
          <Input
            id={id}
            label={label}
            value={wert}
            onChange={(event) => onWertChange(event.target.value.toUpperCase())}
            placeholder={placeholder}
            maxLength={48}
            autoComplete="off"
            autoCorrect="off"
            autoCapitalize="characters"
            spellCheck={false}
          />
        </div>
        {aktion}
      </div>
      {fehler && <p className="text-xs text-status-destructive">{fehler}</p>}
    </div>
  )
}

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
  const [adresse, setAdresse] = useState<CheckoutAdresse>(leereCheckoutAdresse)

  useEffect(() => {
    if (!open) return
    const completeDefaults = hasCompleteBillingDefaults(billingDefaults)
    setCouponCode('')
    setShowBilling(completeDefaults)
    setAdresse({
      email: billingDefaults?.buyer_email ?? '',
      name: billingDefaults?.buyer_name ?? '',
      strasse: billingDefaults?.buyer_street ?? '',
      plz: billingDefaults?.buyer_postal_code ?? '',
      stadt: billingDefaults?.buyer_city ?? '',
      land: normiereCheckoutLand(billingDefaults?.buyer_country),
    })
  }, [open, resetKey, billingDefaults])

  const updateAdresse = useCallback((patch: Partial<CheckoutAdresse>) => {
    setAdresse((alt) => ({ ...alt, ...patch }))
  }, [])

  const anyBillingFilled = showBilling && checkoutAdresseAngefangen(adresse)
  const allBillingFilled = showBilling && checkoutAdresseVollstaendig(adresse)
  const billingIncomplete = anyBillingFilled && !allBillingFilled

  const buildPayloadFields = useCallback(
    () => ({
      coupon_code: couponCode.trim() ? couponCode.trim().toUpperCase() : undefined,
      ...(allBillingFilled ? checkoutAdresseZuPayload(adresse) : {}),
    }),
    [couponCode, allBillingFilled, adresse],
  )

  return {
    couponCode,
    setCouponCode,
    showBilling,
    setShowBilling,
    adresse,
    updateAdresse,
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
      <CheckoutGutscheinFeld
        id="checkout-gutschein"
        wert={state.couponCode}
        onWertChange={state.setCouponCode}
        label={t('passes.checkout.couponLabel')}
        placeholder={t('passes.checkout.couponPlaceholder')}
      />

      <div className="rounded-xl border border-outline-variant/30 bg-surface-container/40 p-3">
        <button
          type="button"
          aria-expanded={state.showBilling}
          onClick={() => state.setShowBilling(!state.showBilling)}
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
            <CheckoutAdresseFelder
              adresse={state.adresse}
              onChange={state.updateAdresse}
              idPrefix="pass-billing"
            />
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

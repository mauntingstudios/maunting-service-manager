import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { ChevronDown, CreditCard, Info } from 'lucide-react'
import {
  Button,
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Input,
  NumberStepper,
} from '@maunting/ui'
import {
  checkoutPass,
  type PassBillingDefaults,
  type PassDetailResponse,
  type PassOrderKind,
  type PassPaymentMode,
} from '@/api/passes'
import { SanitizedApiError } from '@/api/client'
import { useHasPermission } from '@/hooks/useHasPermission'
import { toast } from '@/stores/toastStore'
import {
  formatPassCurrency,
  isSafeCheckoutRedirectUrl,
  isSelfGiftTarget,
  validateLevelPurchaseCount,
} from './passHelpers'

export interface PassCheckoutDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  pass: PassDetailResponse
  kind: PassOrderKind
  paymentMode: PassPaymentMode
  billingDefaults?: PassBillingDefaults | null
  currentUsername?: string | null
  onCompleted: () => void
}

function hasCompleteBillingDefaults(defaults?: PassBillingDefaults | null): boolean {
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

export function PassCheckoutDialog({
  open,
  onOpenChange,
  pass,
  kind,
  paymentMode,
  billingDefaults,
  currentUsername,
  onCompleted,
}: PassCheckoutDialogProps) {
  const { t, i18n } = useTranslation()
  const navigate = useNavigate()
  const canOpenShopSettings = useHasPermission('panel.settings.write')
  const locale = i18n.language || 'de-DE'
  const [levelsInput, setLevelsInput] = useState('1')
  const [recipientUsername, setRecipientUsername] = useState('')
  const [couponCode, setCouponCode] = useState('')
  const [showBilling, setShowBilling] = useState(false)
  const [buyerName, setBuyerName] = useState('')
  const [buyerStreet, setBuyerStreet] = useState('')
  const [buyerPostalCode, setBuyerPostalCode] = useState('')
  const [buyerCity, setBuyerCity] = useState('')
  const [buyerCountry, setBuyerCountry] = useState('DE')
  const [buyerEmail, setBuyerEmail] = useState('')
  const [submitting, setSubmitting] = useState(false)

  useEffect(() => {
    if (open) {
      const completeDefaults = hasCompleteBillingDefaults(billingDefaults)
      setLevelsInput('1')
      setRecipientUsername('')
      setCouponCode('')
      setShowBilling(completeDefaults)
      setBuyerName(billingDefaults?.buyer_name ?? '')
      setBuyerStreet(billingDefaults?.buyer_street ?? '')
      setBuyerPostalCode(billingDefaults?.buyer_postal_code ?? '')
      setBuyerCity(billingDefaults?.buyer_city ?? '')
      setBuyerCountry(billingDefaults?.buyer_country ?? (completeDefaults ? 'DE' : ''))
      setBuyerEmail(billingDefaults?.buyer_email ?? '')
      setSubmitting(false)
    }
  }, [open, kind, pass.id, billingDefaults])

  const levelValidation = validateLevelPurchaseCount(levelsInput, pass.progress.level, pass.max_level)
  const selfGift = kind === 'gift_pass' && isSelfGiftTarget(recipientUsername, currentUsername)
  const recipientMissing = kind === 'gift_pass' && !recipientUsername.trim()
  const paymentBlocked = paymentMode === 'unconfigured'

  const billingFields = [buyerName, buyerStreet, buyerPostalCode, buyerCity, buyerCountry, buyerEmail]
  const anyBillingFilled = showBilling && billingFields.some((v) => v.trim().length > 0)
  const allBillingFilled = showBilling && billingFields.every((v) => v.trim().length > 0)
  const billingIncomplete = anyBillingFilled && !allBillingFilled

  const grossCents =
    kind === 'levels'
      ? pass.level_price_cents * (levelValidation.valid ? levelValidation.count : 0)
      : pass.paid_price_cents

  const canSubmit =
    !submitting &&
    !paymentBlocked &&
    !billingIncomplete &&
    (kind === 'paid_pass' ||
      (kind === 'levels' && levelValidation.valid) ||
      (kind === 'gift_pass' && !recipientMissing && !selfGift))

  const titleKey =
    kind === 'paid_pass'
      ? 'passes.checkout.titlePaid'
      : kind === 'levels'
        ? 'passes.checkout.titleLevels'
        : 'passes.checkout.titleGift'

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!canSubmit) return
    setSubmitting(true)
    try {
      const res = await checkoutPass(pass.id, {
        kind,
        levels_count: kind === 'levels' ? levelValidation.count : 1,
        target_username: kind === 'gift_pass' ? recipientUsername.trim() : undefined,
        use_demo: paymentMode === 'demo',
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
        return_url: '/passes?checkout=success',
        cancel_url: '/passes?checkout=cancel',
      })

      if (isSafeCheckoutRedirectUrl(res.checkout_url)) {
        window.location.assign(res.checkout_url)
        return
      }

      toast.success(t('passes.checkout.success', { number: res.order_number }))
      onOpenChange(false)
      onCompleted()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.checkout.failed'))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md" aria-labelledby="pass-checkout-title">
        <DialogHeader>
          <DialogTitle id="pass-checkout-title">{t(titleKey)}</DialogTitle>
        </DialogHeader>

        <form onSubmit={(e) => void handleSubmit(e)}>
          <div className="max-h-[70vh] space-y-4 overflow-y-auto p-6">
            <div className="flex items-center justify-between rounded-xl border border-outline-variant/30 bg-surface-container/70 px-4 py-3 text-sm">
              <span className="text-on-surface-variant">{t('passes.checkout.priceLabel')}</span>
              <span className="font-headline text-base font-bold text-primary tabular-nums">
                {formatPassCurrency(grossCents, pass.currency, locale)}
              </span>
            </div>

            {kind === 'levels' && (
              <div className="space-y-1.5">
                <div className="space-y-1.5">
                  <span className="block text-sm font-medium text-on-surface">
                    {t('passes.checkout.levelsCountLabel')}
                  </span>
                  <NumberStepper
                    value={levelsInput}
                    onValueChange={setLevelsInput}
                    min={1}
                    max={Math.max(1, levelValidation.remaining)}
                    aria-label={t('passes.checkout.levelsCountLabel')}
                  />
                </div>
                {(levelValidation.remaining === 0 || !levelValidation.valid) && (
                  <p className="text-xs font-medium text-status-destructive" role="alert">
                    {levelValidation.remaining === 0
                      ? t('passes.checkout.noLevelsRemaining')
                      : t('passes.checkout.levelsInvalid', { remaining: levelValidation.remaining })}
                  </p>
                )}
                <p className="text-xs text-on-surface-variant">
                  {t('passes.checkout.levelsHint', {
                    current: pass.progress.level,
                    max: pass.max_level,
                    remaining: levelValidation.remaining,
                  })}
                </p>
              </div>
            )}

            {kind === 'gift_pass' && (
              <div className="space-y-1.5">
                <Input
                  label={t('passes.checkout.recipientLabel')}
                  placeholder={t('passes.checkout.recipientPlaceholder')}
                  value={recipientUsername}
                  maxLength={64}
                  autoComplete="off"
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                  onChange={(e) => setRecipientUsername(e.target.value)}
                  error={selfGift ? t('passes.checkout.selfGiftBlocked') : undefined}
                />
              </div>
            )}

            <Input
              label={t('passes.checkout.couponLabel')}
              placeholder={t('passes.checkout.couponPlaceholder')}
              value={couponCode}
              maxLength={48}
              autoComplete="off"
              autoCorrect="off"
              autoCapitalize="characters"
              spellCheck={false}
              onChange={(e) => setCouponCode(e.target.value)}
            />

            <div className="rounded-xl border border-outline-variant/30 bg-surface-container/40 p-3">
              <button
                type="button"
                aria-expanded={showBilling}
                onClick={() => {
                  const next = !showBilling
                  setShowBilling(next)
                  if (next && !buyerCountry.trim()) setBuyerCountry('DE')
                }}
                className="flex w-full items-center justify-between text-left text-xs font-semibold text-on-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
              >
                <span>{t('passes.checkout.billingToggle')}</span>
                <ChevronDown
                  className={`h-4 w-4 text-on-surface-variant transition-transform ${showBilling ? 'rotate-180' : ''}`}
                  aria-hidden="true"
                />
              </button>

              {showBilling && (
                <fieldset className="mt-3 space-y-2.5 border-t border-outline-variant/25 pt-3">
                  <legend className="sr-only">{t('passes.checkout.billingLegend')}</legend>
                  <Input
                    label={t('passes.checkout.buyerName')}
                    value={buyerName}
                    maxLength={160}
                    autoComplete="name"
                    onChange={(e) => setBuyerName(e.target.value)}
                  />
                  <Input
                    label={t('passes.checkout.buyerStreet')}
                    value={buyerStreet}
                    maxLength={160}
                    autoComplete="street-address"
                    onChange={(e) => setBuyerStreet(e.target.value)}
                  />
                  <div className="grid grid-cols-3 gap-2">
                    <Input
                      label={t('passes.checkout.buyerPostalCode')}
                      value={buyerPostalCode}
                      maxLength={16}
                      autoComplete="postal-code"
                      autoCorrect="off"
                      spellCheck={false}
                      onChange={(e) => setBuyerPostalCode(e.target.value)}
                    />
                    <div className="col-span-2">
                      <Input
                        label={t('passes.checkout.buyerCity')}
                        value={buyerCity}
                        maxLength={120}
                        autoComplete="address-level2"
                        onChange={(e) => setBuyerCity(e.target.value)}
                      />
                    </div>
                  </div>
                  <div className="grid grid-cols-3 gap-2">
                    <Input
                      label={t('passes.checkout.buyerCountry')}
                      value={buyerCountry}
                      maxLength={2}
                      autoComplete="country"
                      autoCorrect="off"
                      autoCapitalize="characters"
                      spellCheck={false}
                      onChange={(e) => setBuyerCountry(e.target.value.toUpperCase())}
                    />
                    <div className="col-span-2">
                      <Input
                        label={t('passes.checkout.buyerEmail')}
                        type="email"
                        value={buyerEmail}
                        maxLength={254}
                        autoComplete="email"
                        autoCorrect="off"
                        autoCapitalize="none"
                        spellCheck={false}
                        onChange={(e) => setBuyerEmail(e.target.value)}
                      />
                    </div>
                  </div>
                  {billingIncomplete && (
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
                      onOpenChange(false)
                      navigate('/settings?tab=shop')
                    }}
                  >
                    {t('passes.admin.openShopPaymentSettings')}
                  </Button>
                )}
              </div>
            )}
          </div>

          <DialogFooter>
            <Button
              type="button"
              variant="secondary"
              onClick={() => onOpenChange(false)}
              disabled={submitting}
            >
              {t('common.cancel')}
            </Button>
            <Button type="submit" variant="primary" disabled={!canSubmit}>
              {t('passes.checkout.submit')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

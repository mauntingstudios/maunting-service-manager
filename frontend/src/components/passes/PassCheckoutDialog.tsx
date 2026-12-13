import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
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
import { CheckoutBillingFields, useCheckoutBillingState } from './CheckoutBillingFields'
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
  const canOpenShopSettings = useHasPermission('panel.settings.write')
  const locale = i18n.language || 'de-DE'
  const [levelsInput, setLevelsInput] = useState('1')
  const [recipientUsername, setRecipientUsername] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const billing = useCheckoutBillingState(open, billingDefaults, `${pass.id}-${kind}`)

  useEffect(() => {
    if (open) {
      setLevelsInput('1')
      setRecipientUsername('')
      setSubmitting(false)
    }
  }, [open, pass.id, kind])

  const levelValidation = validateLevelPurchaseCount(levelsInput, pass.progress.level, pass.max_level)
  const selfGift = kind === 'gift_pass' && isSelfGiftTarget(recipientUsername, currentUsername)
  const recipientMissing = kind === 'gift_pass' && !recipientUsername.trim()
  const paymentBlocked = paymentMode === 'unconfigured'

  const grossCents =
    kind === 'levels'
      ? pass.level_price_cents * (levelValidation.valid ? levelValidation.count : 0)
      : pass.paid_price_cents

  const canSubmit =
    !submitting &&
    !paymentBlocked &&
    !billing.billingIncomplete &&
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
        ...billing.buildPayloadFields(),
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

            <CheckoutBillingFields
              state={billing}
              paymentMode={paymentMode}
              canOpenShopSettings={canOpenShopSettings}
              onCloseDialog={() => onOpenChange(false)}
            />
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

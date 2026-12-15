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
  Switch,
} from '@maunting/ui'
import {
  checkoutPassPlan,
  type PassBillingDefaults,
  type PassBillingInterval,
  type PassPaymentMode,
  type PassPlanDto,
} from '@/api/passes'
import { SanitizedApiError } from '@/api/client'
import { useHasPermission } from '@/hooks/useHasPermission'
import { toast } from '@/stores/toastStore'
import { CheckoutBillingFields, useCheckoutBillingState } from './CheckoutBillingFields'
import {
  formatPassCurrency,
  isSafeCheckoutRedirectUrl,
  isSelfGiftTarget,
} from './passHelpers'

export interface PassCheckoutDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  brandName: string
  plan: PassPlanDto
  billingInterval: PassBillingInterval
  paymentMode: PassPaymentMode
  billingDefaults?: PassBillingDefaults | null
  currentUsername?: string | null
  onCompleted: () => void
}

export function PassCheckoutDialog({
  open,
  onOpenChange,
  brandName,
  plan,
  billingInterval,
  paymentMode,
  billingDefaults,
  currentUsername,
  onCompleted,
}: PassCheckoutDialogProps) {
  const { t, i18n } = useTranslation()
  const canOpenShopSettings = useHasPermission('panel.settings.write')
  const canUseAi = useHasPermission('ai.chat.use')
  const locale = i18n.language || 'de-DE'
  const [asGift, setAsGift] = useState(false)
  const [recipientUsername, setRecipientUsername] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const billing = useCheckoutBillingState(open, billingDefaults, `${plan.id}-${billingInterval}`)

  useEffect(() => {
    if (open) {
      setAsGift(false)
      setRecipientUsername('')
      setSubmitting(false)
    }
  }, [open, plan.id, billingInterval])

  const isYearly = billingInterval === 'year' && plan.yearly_price_cents != null
  const grossCents = isYearly
    ? Number(plan.yearly_price_cents ?? 0)
    : Number(plan.monthly_price_cents ?? 0)

  const selfGift = asGift && isSelfGiftTarget(recipientUsername, currentUsername)
  const recipientMissing = asGift && !recipientUsername.trim()
  const paymentBlocked = paymentMode === 'unconfigured' && grossCents > 0

  const canSubmit =
    !submitting &&
    !paymentBlocked &&
    !billing.billingIncomplete &&
    (!asGift || (!recipientMissing && !selfGift))

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!canSubmit) return
    setSubmitting(true)
    try {
      const res = await checkoutPassPlan({
        plan_id: plan.id,
        billing_interval: isYearly ? 'year' : 'month',
        target_username: asGift ? recipientUsername.trim() : undefined,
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
          <DialogTitle id="pass-checkout-title">
            {t('passes.checkout.planTitle', { brand: brandName, plan: plan.name })}
          </DialogTitle>
        </DialogHeader>

        <form onSubmit={(e) => void handleSubmit(e)}>
          <div className="max-h-[70vh] space-y-4 overflow-y-auto p-6">
            <div className="flex items-center justify-between rounded-xl border border-outline-variant/30 bg-surface-container/70 px-4 py-3 text-sm">
              <div>
                <div className="font-medium text-on-surface">{plan.name}</div>
                <div className="text-xs text-on-surface-variant">
                  {asGift
                    ? t('passes.checkout.giftSummary')
                    : isYearly
                      ? t('passes.interval.yearly')
                      : t('passes.interval.monthly')}
                </div>
              </div>
              <span className="font-headline text-base font-bold text-primary tabular-nums">
                {formatPassCurrency(grossCents, plan.currency, locale)}
              </span>
            </div>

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
              <div className="space-y-1.5">
                <label
                  htmlFor="pass-gift-username"
                  className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant"
                >
                  {t('passes.checkout.recipientLabel')}
                </label>
                <Input
                  id="pass-gift-username"
                  value={recipientUsername}
                  onChange={(e) => setRecipientUsername(e.target.value)}
                  placeholder={t('passes.checkout.recipientPlaceholder')}
                  maxLength={64}
                  required
                />
                {selfGift && (
                  <p className="text-xs text-error">{t('passes.checkout.selfGiftError')}</p>
                )}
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
              variant="ghost"
              disabled={submitting}
              onClick={() => onOpenChange(false)}
            >
              {t('common.cancel')}
            </Button>
            <Button type="submit" variant="primary" disabled={!canSubmit}>
              {submitting ? t('common.saving') : t('passes.checkout.submit')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

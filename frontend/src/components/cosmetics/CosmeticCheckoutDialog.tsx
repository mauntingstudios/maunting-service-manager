import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Button,
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@maunting/ui'
import { checkoutCosmetic, type CosmeticShopItemDto } from '@/api/cosmetics'
import type { PassBillingDefaults, PassPaymentMode } from '@/api/passes'
import { SanitizedApiError } from '@/api/client'
import { CosmeticPreview } from '@/components/cosmetics/CosmeticPreview'
import {
  CheckoutBillingFields,
  useCheckoutBillingState,
} from '@/components/passes/CheckoutBillingFields'
import { CheckoutWiderrufCheckboxen } from '@/components/passes/CheckoutWiderrufCheckboxen'
import {
  formatPassCurrency,
  isSafeCheckoutRedirectUrl,
} from '@/components/passes/passHelpers'
import { useHasPermission } from '@/hooks/useHasPermission'
import { useAuthStore } from '@/stores/authStore'
import { toast } from '@/stores/toastStore'

export interface CosmeticCheckoutDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  item: CosmeticShopItemDto | null
  paymentMode: PassPaymentMode
  billingDefaults?: PassBillingDefaults | null
  onCompleted: () => void
}

export function CosmeticCheckoutDialog({
  open,
  onOpenChange,
  item,
  paymentMode,
  billingDefaults,
  onCompleted,
}: CosmeticCheckoutDialogProps) {
  const { t, i18n } = useTranslation()
  const locale = i18n.language || 'de-DE'
  const user = useAuthStore((s) => s.user)
  const canOpenShopSettings = useHasPermission('panel.settings.write')
  const [submitting, setSubmitting] = useState(false)
  const [immediateExecution, setImmediateExecution] = useState(false)
  const [withdrawalLoss, setWithdrawalLoss] = useState(false)
  const billing = useCheckoutBillingState(open, billingDefaults, item?.id ?? null)

  useEffect(() => {
    if (!open) return
    setImmediateExecution(false)
    setWithdrawalLoss(false)
  }, [open, item?.id])

  if (!item) return null

  const paymentBlocked = paymentMode === 'unconfigured'
  const widerrufOk = immediateExecution && withdrawalLoss
  const canSubmit = !submitting && !paymentBlocked && !billing.billingIncomplete && widerrufOk

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!canSubmit) return
    setSubmitting(true)
    try {
      const res = await checkoutCosmetic(item.id, {
        use_demo: paymentMode === 'demo',
        ...billing.buildPayloadFields(),
        confirm_immediate_execution: true,
        confirm_withdrawal_loss: true,
        return_url: '/shop?checkout=erfolg',
        cancel_url: '/shop?checkout=abgebrochen',
      })
      if (isSafeCheckoutRedirectUrl(res.checkout_url)) {
        window.location.assign(res.checkout_url)
        return
      }
      toast.success(t('cosmetics.checkout.success', { number: res.order_number }))
      onOpenChange(false)
      onCompleted()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('cosmetics.checkout.failed'))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md" aria-labelledby="cosmetic-checkout-title">
        <DialogHeader>
          <DialogTitle id="cosmetic-checkout-title">{item.title}</DialogTitle>
        </DialogHeader>

        <form onSubmit={(e) => void handleSubmit(e)}>
          <div className="max-h-[70vh] space-y-4 overflow-y-auto p-6">
            <div className="flex items-center gap-3 rounded-xl border border-outline-variant/30 bg-surface-container/60 p-3">
              <CosmeticPreview
                kind={item.kind}
                assetUrl={item.asset_url}
                label={item.title}
                avatarUrl={user?.avatar_url}
                avatarName={user?.username}
                size="sm"
              />
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-semibold text-on-surface">{item.title}</p>
                <p className="text-xs text-on-surface-variant">
                  {t(`cosmetics.kinds.${item.kind}`)}
                </p>
              </div>
              <span className="font-headline text-base font-bold text-primary tabular-nums">
                {formatPassCurrency(item.price_cents, item.currency, locale)}
              </span>
            </div>

            <CheckoutBillingFields
              state={billing}
              paymentMode={paymentMode}
              canOpenShopSettings={canOpenShopSettings}
              onCloseDialog={() => onOpenChange(false)}
            />

            <CheckoutWiderrufCheckboxen
              idPrefix="cosmetic-checkout"
              immediateExecution={immediateExecution}
              withdrawalLoss={withdrawalLoss}
              onImmediateExecutionChange={setImmediateExecution}
              onWithdrawalLossChange={setWithdrawalLoss}
              disabled={submitting}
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
              {t('cosmetics.checkout.submit')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

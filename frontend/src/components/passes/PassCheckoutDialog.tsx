import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { CreditCard, Info } from 'lucide-react'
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
  currentUsername?: string | null
  onCompleted: () => void
}

export function PassCheckoutDialog({
  open,
  onOpenChange,
  pass,
  kind,
  paymentMode,
  currentUsername,
  onCompleted,
}: PassCheckoutDialogProps) {
  const { t, i18n } = useTranslation()
  const navigate = useNavigate()
  const canOpenShopSettings = useHasPermission('panel.settings.write')
  const locale = i18n.language || 'de-DE'
  const [levelsInput, setLevelsInput] = useState('1')
  const [recipientUsername, setRecipientUsername] = useState('')
  const [submitting, setSubmitting] = useState(false)

  useEffect(() => {
    if (open) {
      setLevelsInput('1')
      setRecipientUsername('')
      setSubmitting(false)
    }
  }, [open, kind, pass.id])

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
          <div className="space-y-4 p-6">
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

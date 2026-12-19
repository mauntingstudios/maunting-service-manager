import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { Checkbox } from '@maunting/ui'

export interface CheckoutWiderrufState {
  confirm_immediate_execution: boolean
  confirm_withdrawal_loss: boolean
}

export interface CheckoutWiderrufCheckboxenProps {
  idPrefix: string
  immediateExecution: boolean
  withdrawalLoss: boolean
  onImmediateExecutionChange: (checked: boolean) => void
  onWithdrawalLossChange: (checked: boolean) => void
  disabled?: boolean
}

/**
 * Verbindliche Vorab-Bestätigungen vor der Weiterleitung zu Stripe (§ 356 Abs. 5 BGB).
 * Wird zentral von `ShopKasseRahmen` (Shop-Produkte & Pass-Abos) sowie
 * `CosmeticCheckoutDialog` genutzt.
 */
export function CheckoutWiderrufCheckboxen({
  idPrefix,
  immediateExecution,
  withdrawalLoss,
  onImmediateExecutionChange,
  onWithdrawalLossChange,
  disabled = false,
}: CheckoutWiderrufCheckboxenProps) {
  const { t } = useTranslation()
  const titleId = `${idPrefix}-widerruf-titel`

  return (
    <div
      role="group"
      aria-labelledby={titleId}
      className="min-w-0 max-w-full space-y-3 rounded-xl border border-outline-variant/40 bg-surface-container/60 p-3.5 text-xs leading-relaxed text-on-surface"
      data-testid={`${idPrefix}-widerruf-box`}
    >
      <p id={titleId} className="break-words font-semibold text-on-surface">
        {t('shop.kasse.widerruf.titel')}
      </p>

      <p className="break-words text-on-surface-variant">
        {t('shop.kasse.widerruf.hinweis')}{' '}
        <Link to="/privacy" className="font-medium text-primary hover:underline">
          {t('shop.kasse.widerruf.datenschutzLink')}
        </Link>
      </p>

      <label
        htmlFor={`${idPrefix}-immediate-execution`}
        className="flex min-w-0 cursor-pointer items-start gap-2.5"
      >
        <Checkbox
          id={`${idPrefix}-immediate-execution`}
          checked={immediateExecution}
          onCheckedChange={onImmediateExecutionChange}
          disabled={disabled}
          className="mt-0.5"
        />
        <span className="min-w-0 flex-1 break-words">
          {t('shop.kasse.widerruf.sofortBeginn')}
        </span>
      </label>

      <label
        htmlFor={`${idPrefix}-withdrawal-loss`}
        className="flex min-w-0 cursor-pointer items-start gap-2.5"
      >
        <Checkbox
          id={`${idPrefix}-withdrawal-loss`}
          checked={withdrawalLoss}
          onCheckedChange={onWithdrawalLossChange}
          disabled={disabled}
          className="mt-0.5"
        />
        <span className="min-w-0 flex-1 break-words">
          {t('shop.kasse.widerruf.verlustWiderruf')}
        </span>
      </label>
    </div>
  )
}

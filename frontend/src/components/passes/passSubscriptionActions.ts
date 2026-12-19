import { useCallback, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  cancelMyPassSubscription,
  reactivateMyPassSubscription,
  type PassSubscriptionDto,
} from '@/api/passes'
import { SanitizedApiError } from '@/api/client'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'

function formatEndDate(isoDate: string | null | undefined, locale: string): string | null {
  if (!isoDate) return null
  const parsed = new Date(isoDate)
  if (Number.isNaN(parsed.getTime())) return null
  return parsed.toLocaleDateString(locale)
}

/**
 * Einheitlicher Statustext für Pass-Abos auf `/pass` und im Profil unter Konto/Abos.
 */
export function formatPassSubscriptionStatus(
  subscription: PassSubscriptionDto,
  t: (key: string, options?: Record<string, unknown>) => string,
  locale: string,
): string {
  const dateLabel = formatEndDate(subscription.current_period_end, locale)
  if (subscription.cancel_at_period_end && dateLabel) {
    return t('passes.subscription.cancelledUntil', { date: dateLabel })
  }
  if (dateLabel) {
    return t('passes.subscription.renewsAt', { date: dateLabel })
  }
  return t('passes.subscription.assignedUnlimited')
}

/**
 * Gemeinsame Kündigungs- und Reaktivierungslogik für Pass-Abos (max. 2 Klicks).
 * Wird identisch von `ShopPass` (`/pass`) und `KontoAbos` (`/profile?tab=subscriptions`) genutzt.
 */
export function usePassSubscriptionActions(onUpdated: () => Promise<void> | void) {
  const { t, i18n } = useTranslation()
  const locale = i18n.language || 'de-DE'
  const [subBusy, setSubBusy] = useState(false)

  const handleCancelSubscription = useCallback(
    async (subscription: PassSubscriptionDto) => {
      if (subBusy) return
      const dateLabel = formatEndDate(subscription.current_period_end, locale)
      const ok = await confirm({
        title: t('passes.subscription.cancelConfirmTitle'),
        message: dateLabel
          ? t('passes.subscription.cancelConfirmMessageWithDate', { date: dateLabel })
          : t('passes.subscription.cancelConfirmMessage'),
        confirmText: t('passes.subscription.cancelConfirmButton'),
        danger: true,
      })
      if (!ok) return
      setSubBusy(true)
      try {
        const updated = await cancelMyPassSubscription()
        const endLabel = formatEndDate(updated.current_period_end ?? subscription.current_period_end, locale)
        toast.success(
          endLabel
            ? t('passes.subscription.cancelSuccessWithDate', { date: endLabel })
            : t('passes.subscription.cancelSuccess'),
        )
        await onUpdated()
      } catch (err: unknown) {
        toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
      } finally {
        setSubBusy(false)
      }
    },
    [subBusy, locale, t, onUpdated],
  )

  const handleReactivateSubscription = useCallback(async () => {
    if (subBusy) return
    setSubBusy(true)
    try {
      await reactivateMyPassSubscription()
      toast.success(t('passes.subscription.reactivateSuccess'))
      await onUpdated()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setSubBusy(false)
    }
  }, [subBusy, t, onUpdated])

  return {
    subBusy,
    handleCancelSubscription,
    handleReactivateSubscription,
  }
}

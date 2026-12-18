import { useTranslation } from 'react-i18next'
import { Clock, Power, Wrench } from 'lucide-react'
import { Button, Spinner } from '@maunting/ui'
import { SanitizedApiError } from '@/api/client'
import { usePanelWartungStore } from '@/stores/panelWartungStore'
import { usePanelWartungBeenden, wartungsEndeText } from './wartungUtils'

/**
 * Hinweisbanner über dem Panel für berechtigte Betreiber während einer
 * Panel-Wartung. Sie behalten Zugriff und können die Wartung direkt beenden.
 */
export function PanelWartungsBanner() {
  const { t, i18n } = useTranslation()
  const titel = usePanelWartungStore((s) => s.titel)
  const grund = usePanelWartungStore((s) => s.grund)
  const endsAt = usePanelWartungStore((s) => s.endsAt)
  const { beenden, laeuft, fehler } = usePanelWartungBeenden()

  const ende = wartungsEndeText(endsAt, i18n.language || undefined, t('wartungsseite.endsAt'))
  const fehlerText = fehler
    ? fehler instanceof SanitizedApiError
      ? fehler.message
      : t('wartungsseite.endFailed')
    : null

  return (
    <div
      role="status"
      data-testid="panel-wartung-banner"
      className="shrink-0 border-b border-status-warning/35 bg-status-warning/10 px-3.5 py-2.5 backdrop-blur-xl sm:px-6 z-30"
    >
      <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-2.5">
        <div className="flex min-w-0 items-start gap-2.5">
          <span className="mt-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-status-warning/35 bg-status-warning/15 text-status-warning">
            <Wrench className="h-3.5 w-3.5" aria-hidden="true" />
          </span>
          <div className="min-w-0">
            <p className="text-xs font-semibold text-on-surface sm:text-sm">
              {titel || t('wartungsseite.defaultTitle')}
            </p>
            <p className="text-xs text-on-surface-variant">
              {grund || t('wartungsseite.defaultReason')}
            </p>
            <p className="mt-0.5 inline-flex items-center gap-1 text-xs text-on-surface-variant">
              <Clock className="h-3.5 w-3.5" aria-hidden="true" />
              {ende ?? t('wartungsseite.openEnded')}
            </p>
            {fehlerText && (
              <p role="alert" className="mt-1 text-xs text-status-destructive">
                {fehlerText}
              </p>
            )}
          </div>
        </div>
        <Button
          type="button"
          size="sm"
          variant="primary"
          onClick={() => void beenden()}
          disabled={laeuft}
          className="shrink-0 gap-1.5"
        >
          {laeuft ? (
            <Spinner className="h-3.5 w-3.5" />
          ) : (
            <Power className="h-3.5 w-3.5" aria-hidden="true" />
          )}
          {laeuft ? t('wartungsseite.ending') : t('wartungsseite.endAction')}
        </Button>
      </div>
    </div>
  )
}

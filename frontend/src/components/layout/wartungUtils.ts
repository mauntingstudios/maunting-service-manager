import { useCallback, useState } from 'react'
import { endPanelMaintenance } from '@/api/monitoring'
import { refreshAuthSession, SanitizedApiError } from '@/api/client'
import { usePanelWartungStore } from '@/stores/panelWartungStore'

export function wartungsEndeText(
  wert: string | null,
  sprache: string | undefined,
  hinweis: string,
): string | null {
  if (!wert) return null
  const datum = new Date(wert)
  if (Number.isNaN(datum.getTime())) return null
  try {
    return hinweis.replace(
      '{zeit}',
      new Intl.DateTimeFormat(sprache, { dateStyle: 'medium', timeStyle: 'short' }).format(datum),
    )
  } catch {
    return null
  }
}

/**
 * Beendet die Panel-Wartung. Bei 401 wird zuerst die Sitzung erneuert und der
 * Aufruf einmal wiederholt; CSRF setzt der API-Client wie bei allen POSTs.
 */
export function usePanelWartungBeenden() {
  const [laeuft, setLaeuft] = useState(false)
  const [fehler, setFehler] = useState<unknown>(null)

  const beenden = useCallback(async (): Promise<boolean> => {
    if (laeuft) return false
    setLaeuft(true)
    setFehler(null)
    try {
      try {
        await endPanelMaintenance()
      } catch (err) {
        if (err instanceof SanitizedApiError && err.status === 401) {
          await refreshAuthSession()
          await endPanelMaintenance()
        } else {
          throw err
        }
      }
      usePanelWartungStore.getState().beende()
      return true
    } catch (err) {
      setFehler(err)
      return false
    } finally {
      setLaeuft(false)
    }
  }, [laeuft])

  return { beenden, laeuft, fehler }
}

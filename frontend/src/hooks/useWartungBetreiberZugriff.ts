import { useEffect, useRef } from 'react'
import { useEffectivePermissions } from '@/hooks/useHasPermission'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { hatWartungsBetreiberZugriff } from '@/stores/panelWartungStore'

/**
 * Betreiber mit Panel-Wartungszugriff bleiben während einer Wartung im Panel.
 * Fehlen die Rechte beim Aktivwerden noch, werden sie einmal sauber nachgeladen.
 * Schlägt das fehl (z. B. alte Volllsperre), bleibt die Wartungsseite sichtbar.
 */
export function useWartungBetreiberZugriff(aktiv: boolean): boolean {
  const me = usePermissionsStore((s) => s.me)
  const isLoading = usePermissionsStore((s) => s.isLoading)
  const effective = useEffectivePermissions()
  const versuchtRef = useRef(false)

  useEffect(() => {
    if (!aktiv) {
      versuchtRef.current = false
      return
    }
    if (me || isLoading || versuchtRef.current) return
    versuchtRef.current = true
    void usePermissionsStore.getState().refresh()
  }, [aktiv, me, isLoading])

  return hatWartungsBetreiberZugriff(effective)
}

import { Navigate } from 'react-router-dom'
import { PANEL_HOME } from '@/lib/panelWege'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { ShopRahmen } from './ShopRahmen'

/**
 * Oeffentliche Pass-Weiche fuer `/pass` und `/pass/kasse`.
 * Haelt Maunting-Pass auch dann erreichbar, wenn der Server-Shop selbst
 * abgeschaltet ist, und leitet nur bei deaktiviertem Pass-System ins Panel um.
 */
export function PassWeiche() {
  const aktiv = usePublicSettingsStore((s) => s.passes_enabled)

  if (!aktiv) {
    return <Navigate to={PANEL_HOME} replace />
  }

  return <ShopRahmen />
}

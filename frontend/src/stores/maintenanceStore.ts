import { create } from 'zustand'
import {
  getPublicMaintenance,
  type PublicMaintenanceEntry,
  type PublicMaintenanceSnapshot,
} from '@/api/monitoring'
import { still } from '@/lib/still'

const TTL_MS = 60_000

interface MaintenanceState {
  snapshot: PublicMaintenanceSnapshot | null
  loadedAt: number
  loading: boolean
  load: (force?: boolean) => Promise<void>
  reset: () => void
}

function istSnapshot(wert: unknown): wert is PublicMaintenanceSnapshot {
  return (
    !!wert &&
    typeof wert === 'object' &&
    Array.isArray((wert as PublicMaintenanceSnapshot).active)
  )
}

/**
 * Öffentliche Wartungsdaten (GET /api/monitoring/maintenance/public) für
 * Wartungs-Badges an Servern und Nodes. Einmal laden, 60 s zwischenspeichern;
 * nach eigenen Wartungsaktionen mit `load(true)` frisch ziehen.
 */
export const useMaintenanceStore = create<MaintenanceState>((set, get) => ({
  snapshot: null,
  loadedAt: 0,
  loading: false,
  load: async (force = false) => {
    const state = get()
    if (state.loading) return
    if (!force && state.loadedAt > 0 && Date.now() - state.loadedAt < TTL_MS) return
    set({ loading: true })
    try {
      const antwort = await getPublicMaintenance()
      set({
        snapshot: istSnapshot(antwort) ? antwort : null,
        loadedAt: Date.now(),
        loading: false,
      })
    } catch (err: unknown) {
      still(err, 'maintenanceStore.load')
      set({ loading: false })
    }
  },
  reset: () => set({ snapshot: null, loadedAt: 0, loading: false }),
}))

/** Aktives Server- oder Node-Wartungsfenster, das diesen Server betrifft. */
export function findServerMaintenance(
  snapshot: PublicMaintenanceSnapshot | null,
  server: { id: number; node_id?: number | null },
): PublicMaintenanceEntry | null {
  if (!snapshot) return null
  const active = snapshot.active ?? []
  const direkt = active.find((eintrag) => eintrag.scope === 'server' && eintrag.server_id === server.id)
  if (direkt) return direkt
  if (server.node_id != null) {
    const node = active.find((eintrag) => eintrag.scope === 'node' && eintrag.node_id === server.node_id)
    if (node) return node
  }
  return null
}

export function findNodeMaintenance(
  snapshot: PublicMaintenanceSnapshot | null,
  nodeId: number,
): PublicMaintenanceEntry | null {
  if (!snapshot) return null
  return (snapshot.active ?? []).find(
    (eintrag) => eintrag.scope === 'node' && eintrag.node_id === nodeId,
  ) ?? null
}

export function useServerMaintenance(server: {
  id: number
  node_id?: number | null
}): PublicMaintenanceEntry | null {
  return useMaintenanceStore((s) => findServerMaintenance(s.snapshot, server))
}

export function useNodeMaintenance(nodeId: number): PublicMaintenanceEntry | null {
  return useMaintenanceStore((s) => findNodeMaintenance(s.snapshot, nodeId))
}

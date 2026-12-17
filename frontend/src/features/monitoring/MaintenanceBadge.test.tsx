import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import type { PublicMaintenanceSnapshot } from '@/api/monitoring'
import {
  findNodeMaintenance,
  findServerMaintenance,
  useMaintenanceStore,
} from '@/stores/maintenanceStore'
import { MaintenanceBadge, NodeMaintenanceBadge } from './MaintenanceBadge'

vi.mock('@/api/client', () => ({
  api: vi.fn(),
  SanitizedApiError: class extends Error {},
}))

const snapshot: PublicMaintenanceSnapshot = {
  active: [
    {
      id: 1,
      scope: 'node',
      status: 'active',
      title: 'Node-Wartung',
      public_reason: null,
      starts_at: '2026-12-17T10:00:00Z',
      ends_at: '2026-12-17T12:00:00Z',
      server_id: null,
      node_id: 5,
      component_key: null,
    },
    {
      id: 2,
      scope: 'server',
      status: 'active',
      title: null,
      public_reason: null,
      starts_at: null,
      ends_at: null,
      server_id: 9,
      node_id: null,
      component_key: null,
    },
  ],
  scheduled: [],
}

describe('Wartungs-Badges und öffentlicher Wartungs-Store', () => {
  beforeEach(() => {
    vi.mocked(api).mockReset()
    useMaintenanceStore.getState().reset()
  })

  it('lädt den öffentlichen Snapshot einmal pro TTL und findet Server- und Node-Wartungen', async () => {
    vi.mocked(api).mockResolvedValue(snapshot)

    await useMaintenanceStore.getState().load()
    await useMaintenanceStore.getState().load()

    expect(api).toHaveBeenCalledTimes(1)
    expect(api).toHaveBeenCalledWith('/monitoring/maintenance/public')

    const state = useMaintenanceStore.getState()
    expect(findServerMaintenance(state.snapshot, { id: 9 })).toMatchObject({ id: 2 })
    // Node-Wartung gilt auch für Server auf diesem Node.
    expect(findServerMaintenance(state.snapshot, { id: 3, node_id: 5 })).toMatchObject({ id: 1 })
    expect(findServerMaintenance(state.snapshot, { id: 3, node_id: 6 })).toBeNull()
    expect(findNodeMaintenance(state.snapshot, 5)).toMatchObject({ id: 1 })
    expect(findNodeMaintenance(state.snapshot, 6)).toBeNull()
  })

  it('zieht mit force am TTL vorbei und bleibt bei einem Ladefehler leer', async () => {
    vi.mocked(api).mockResolvedValueOnce(snapshot).mockRejectedValueOnce(new Error('offline'))

    await useMaintenanceStore.getState().load(true)
    await useMaintenanceStore.getState().load(true)

    expect(api).toHaveBeenCalledTimes(2)
    expect(useMaintenanceStore.getState().snapshot).not.toBeNull()
    expect(useMaintenanceStore.getState().loading).toBe(false)
  })

  it('zeigt die Wartungs-Badge nur für passende Nodes', async () => {
    useMaintenanceStore.setState({ snapshot, loadedAt: Date.now(), loading: false })

    render(
      <>
        <NodeMaintenanceBadge nodeId={5} />
        <NodeMaintenanceBadge nodeId={6} />
      </>,
    )

    const badges = screen.getAllByTestId('maintenance-badge')
    expect(badges).toHaveLength(1)
    expect(badges[0]).toHaveTextContent('Wartung')
  })

  it('rendert eine Badge auch direkt für einen Eintrag', () => {
    render(<MaintenanceBadge entry={snapshot.active[0]} />)
    expect(screen.getByTestId('maintenance-badge')).toHaveTextContent('Wartung')
  })
})

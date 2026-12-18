import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import type {
  MonitoringMaintenanceWindow,
  MonitoringQuota,
  OperatorMaintenanceOverview,
} from '@/api/monitoring'
import { confirm } from '@/stores/confirmStore'
import { useMaintenanceStore } from '@/stores/maintenanceStore'
import { usePermissionsStore } from '@/stores/permissionsStore'
import type { Node, Server } from '@/types'
import { formatZeitpunkt } from '@/lib/format'
import { CustomerServersSection } from './CustomerServersSection'
import { OperatorMaintenanceSection } from './OperatorMaintenanceSection'

vi.mock('@/api/client', () => ({
  api: vi.fn(),
  SanitizedApiError: class extends Error {},
}))
vi.mock('@/stores/confirmStore', () => ({
  confirm: vi.fn(() => Promise.resolve(true)),
}))

const quota: MonitoringQuota = {
  monitoring_min_interval_seconds: 300,
  monitoring_max_servers: 5,
  monitoring_max_endpoints: 10,
  monitoring_custom_domain_enabled: true,
  monitoring_uptime_history_days: 14,
  monitoring_discord_alerts_enabled: false,
}

const server = {
  id: 1,
  name: 'Game Eins',
  status: 'running',
  node_id: 7,
  public_hostname: 'game.example.de',
  ports: [{ role: 'game', port: 25565, protocol: 'tcp' }],
  game_port: 25565,
  query_port: 25566,
} as unknown as Server

const node = { id: 7, name: 'Node Sieben', host: 'node.example.de' } as unknown as Node

function makeWindow(overrides: Partial<MonitoringMaintenanceWindow> = {}): MonitoringMaintenanceWindow {
  return {
    id: 77,
    scope: 'panel',
    status: 'active',
    active: true,
    title: null,
    public_reason: null,
    starts_at: '2026-12-17T10:00:00Z',
    ends_at: null,
    restart_on_end: false,
    shutdown_servers: false,
    server_id: null,
    node_id: null,
    component_key: null,
    user_id: null,
    created_by_user_id: null,
    created_at: null,
    updated_at: null,
    ...overrides,
  }
}

function mockApi(handler: (path: string, method: string, body: any) => unknown) {
  vi.mocked(api).mockImplementation(async (path, options) => {
    const method = ((options?.method as string | undefined) ?? 'GET').toUpperCase()
    const body = options?.body ? JSON.parse(String(options.body)) : null
    return handler(String(path), method, body) as never
  })
}

describe('Wartung im Kundenbereich', () => {
  beforeEach(() => {
    vi.mocked(api).mockReset()
    vi.mocked(confirm).mockReset().mockResolvedValue(true)
    useMaintenanceStore.getState().reset()
    usePermissionsStore.setState({
      isLoading: false,
      me: { is_owner: true, global_keys: [], server_keys: {} } as never,
    })
  })

  it('zeigt Server-Endpunkte, startet Wartung nur nach Bestätigung und beendet sie', async () => {
    let activeWindow: MonitoringMaintenanceWindow | null = null
    mockApi((path, method, body) => {
      if (path === '/servers' && method === 'GET') return [server]
      if (path === '/monitoring/servers/1/maintenance' && method === 'GET') {
        return {
          server_id: 1,
          in_maintenance: Boolean(activeWindow),
          windows: activeWindow ? [activeWindow] : [],
        }
      }
      if (path === '/monitoring/servers/1/maintenance/start' && method === 'POST') {
        activeWindow = makeWindow({ id: 21, scope: 'server', server_id: 1, title: body.title })
        return activeWindow
      }
      if (path === '/monitoring/servers/1/maintenance/end' && method === 'POST') {
        activeWindow = null
        return makeWindow({ id: 21, scope: 'server', server_id: 1, status: 'ended', active: false })
      }
      if (path === '/monitoring/maintenance/public' && method === 'GET') {
        return { active: [], scheduled: [] }
      }
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(
      <MemoryRouter>
        <CustomerServersSection quota={quota} />
      </MemoryRouter>,
    )

    expect(await screen.findByText('Game Eins')).toBeInTheDocument()
    expect(screen.getByText('game: TCP game.example.de:25565')).toBeInTheDocument()
    expect(screen.getByText('query: game.example.de:25566')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Wartung starten/ }))
    const dialog = await screen.findByRole('dialog', { name: 'Wartung starten' })
    expect(dialog).toHaveTextContent('Der Server Game Eins wird gestoppt')
    expect(dialog).toHaveTextContent('Ohne Enddatum läuft die Wartung bis zum manuellen Beenden.')
    fireEvent.click(
      within(dialog).getByRole('checkbox', {
        name: 'Mir ist bewusst: Die Wartung läuft ohne Enddatum bis zum manuellen Beenden.',
      }),
    )
    fireEvent.click(within(dialog).getByRole('button', { name: 'Jetzt starten' }))

    await waitFor(() => {
      expect(confirm).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Wartung starten?', danger: true }),
      )
      const start = vi.mocked(api).mock.calls.find(
        ([path, options]) =>
          path === '/monitoring/servers/1/maintenance/start' && options?.method === 'POST',
      )
      expect(start).toBeDefined()
      expect(JSON.parse(String(start?.[1]?.body))).toEqual({
        title: null,
        public_reason: null,
        ends_at: null,
        restart_on_end: false,
      })
    })

    expect(await screen.findByText('Aktiv')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Wartung beenden/ }))

    const endDialog = await screen.findByRole('dialog', { name: 'Wartung beenden' })
    fireEvent.click(within(endDialog).getByRole('button', { name: 'Beenden' }))

    await waitFor(() => {
      const end = vi.mocked(api).mock.calls.find(
        ([path, options]) =>
          path === '/monitoring/servers/1/maintenance/end' && options?.method === 'POST',
      )
      expect(end).toBeDefined()
      expect(JSON.parse(String(end?.[1]?.body))).toEqual({ restart: false })
    })
    expect(await screen.findByRole('button', { name: /Wartung starten/ })).toBeInTheDocument()
    expect(
      vi.mocked(api).mock.calls.some(([path]) => path === '/monitoring/maintenance/public'),
    ).toBe(true)
  })

  it('plant eine Wartung mit Startzeit', async () => {
    mockApi((path, method) => {
      if (path === '/servers' && method === 'GET') return [server]
      if (path === '/monitoring/servers/1/maintenance' && method === 'GET') {
        return { server_id: 1, in_maintenance: false, windows: [] }
      }
      if (path === '/monitoring/servers/1/maintenance/schedule' && method === 'POST') {
        return makeWindow({ id: 22, scope: 'server', server_id: 1, status: 'scheduled', active: false })
      }
      if (path === '/monitoring/maintenance/public' && method === 'GET') {
        return { active: [], scheduled: [] }
      }
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(
      <MemoryRouter>
        <CustomerServersSection quota={quota} />
      </MemoryRouter>,
    )

    await screen.findByText('Game Eins')
    fireEvent.click(screen.getByRole('button', { name: /Wartung planen/ }))
    const dialog = await screen.findByRole('dialog', { name: 'Wartung planen' })
    expect(dialog.querySelector('input[type="datetime-local"]')).toBeNull()
    const form = dialog.querySelector('form')
    expect(form?.className).toContain('p-6')
    fireEvent.click(within(dialog).getByLabelText('Startzeit'))
    const calendars = screen.getAllByRole('dialog')
    const calendar = calendars[calendars.length - 1]
    fireEvent.click(within(calendar).getByRole('button', { name: '15' }))
    fireEvent.click(
      within(dialog).getByRole('checkbox', {
        name: 'Mir ist bewusst: Die Wartung läuft ohne Enddatum bis zum manuellen Beenden.',
      }),
    )
    fireEvent.click(within(dialog).getByRole('button', { name: 'Einplanen' }))

    const now = new Date()
    const expectedStart = new Date(now.getFullYear(), now.getMonth(), 15, 12, 0).toISOString()
    await waitFor(() => {
      expect(confirm).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Wartung planen?', danger: true }),
      )
      const schedule = vi.mocked(api).mock.calls.find(
        ([path, options]) =>
          path === '/monitoring/servers/1/maintenance/schedule' && options?.method === 'POST',
      )
      expect(schedule).toBeDefined()
      const body = JSON.parse(String(schedule?.[1]?.body))
      expect(body.starts_at).toBe(expectedStart)
      expect(body.restart_on_end).toBe(false)
    })
  })
})

describe('Betreiber-Wartung', () => {
  beforeEach(() => {
    vi.mocked(api).mockReset()
    vi.mocked(confirm).mockReset().mockResolvedValue(true)
    useMaintenanceStore.getState().reset()
    usePermissionsStore.setState({
      isLoading: false,
      me: { is_owner: true, global_keys: [], server_keys: {} } as never,
    })
  })

  function makeOverview(): OperatorMaintenanceOverview {
    return {
      servers: [{ id: server.id, name: server.name, status: server.status, node_id: server.node_id }],
      nodes: [{ id: node.id, name: node.name, status: 'online' }],
      windows: [],
      public_status: { active: [], scheduled: [] },
      panel_maintenance: null,
      panel_drain: null,
      components: [{ key: 'shop', label: 'Shop', maintenance: false, window: null }],
      maintenance_status: { panel: false, components: { shop: false } },
    }
  }

  it('startet und beendet eine Panel-Wartung mit internem Hinweis und Bestätigung', async () => {
    let overview = makeOverview()
    mockApi((path, method, body) => {
      if (path === '/monitoring/operator/maintenance' && method === 'GET') return overview
      if (path === '/monitoring/operator/maintenance/panel/start' && method === 'POST') {
        const win = makeWindow({ id: 77, scope: 'panel' })
        overview = {
          ...overview,
          windows: [win],
          maintenance_status: { panel: true, components: {} },
        }
        return win
      }
      if (path === '/monitoring/operator/maintenance/windows/77/end' && method === 'POST') {
        overview = makeOverview()
        return makeWindow({ id: 77, scope: 'panel', status: 'ended', active: false })
      }
      if (path === '/monitoring/maintenance/public' && method === 'GET') {
        return { active: [], scheduled: [] }
      }
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(
      <MemoryRouter>
        <OperatorMaintenanceSection />
      </MemoryRouter>,
    )

    expect(await screen.findByRole('heading', { name: 'Betreiber-Wartung' })).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: 'Node auswählen' })).toBeInTheDocument()

    const panelCard = screen.getByRole('heading', { name: 'Panel' }).closest('.msm-card') as HTMLElement
    fireEvent.click(within(panelCard).getByRole('button', { name: /Wartung starten/ }))

    const dialog = await screen.findByRole('dialog', { name: 'Wartung starten' })
    const textareas = dialog.querySelectorAll('textarea')
    fireEvent.change(textareas[textareas.length - 1], {
      target: { value: 'Geplantes Update' },
    })
    const startButton = within(dialog).getByRole('button', { name: 'Jetzt starten' })
    expect(startButton).toBeDisabled()
    fireEvent.click(
      within(dialog).getByRole('checkbox', {
        name: 'Mir ist bewusst: Die Wartung läuft ohne Enddatum bis zum manuellen Beenden.',
      }),
    )
    expect(startButton).toBeEnabled()
    fireEvent.click(startButton)

    await waitFor(() => {
      expect(confirm).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Wartung starten?', danger: true }),
      )
      const start = vi.mocked(api).mock.calls.find(
        ([path, options]) =>
          path === '/monitoring/operator/maintenance/panel/start' && options?.method === 'POST',
      )
      expect(start).toBeDefined()
      const body = JSON.parse(String(start?.[1]?.body))
      expect(body.operator_note).toBe('Geplantes Update')
      expect(body.shutdown_servers).toBeUndefined()
    })

    expect(await within(panelCard).findByText(/bis auf Weiteres/)).toBeInTheDocument()
    expect(await within(panelCard).findByRole('button', { name: 'Beenden' })).toBeInTheDocument()
    fireEvent.click(within(panelCard).getByRole('button', { name: 'Beenden' }))

    const endDialog = await screen.findByRole('dialog', { name: 'Wartung beenden' })
    expect(within(endDialog).queryByRole('switch')).toBeNull()
    fireEvent.click(within(endDialog).getByRole('button', { name: 'Beenden' }))

    await waitFor(() => {
      const end = vi.mocked(api).mock.calls.find(
        ([path, options]) =>
          path === '/monitoring/operator/maintenance/windows/77/end' && options?.method === 'POST',
      )
      expect(end).toBeDefined()
      expect(JSON.parse(String(end?.[1]?.body))).toEqual({ restart: false })
    })
    expect(
      vi.mocked(api).mock.calls.some(
        ([path]) => path === '/servers' || path === '/nodes',
      ),
    ).toBe(false)
  })

  it('startet eine Node-Wartung mit Herunterfahren der Server', async () => {
    const overview = makeOverview()
    mockApi((path, method) => {
      if (path === '/monitoring/operator/maintenance' && method === 'GET') return overview
      if (path === '/monitoring/operator/maintenance/nodes/7/start' && method === 'POST') {
        return makeWindow({ id: 78, scope: 'node', node_id: 7, shutdown_servers: true })
      }
      if (path === '/monitoring/maintenance/public' && method === 'GET') {
        return { active: [], scheduled: [] }
      }
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(
      <MemoryRouter>
        <OperatorMaintenanceSection />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { name: 'Betreiber-Wartung' })
    fireEvent.click(await screen.findByRole('button', { name: 'Node auswählen' }))
    fireEvent.click(await screen.findByRole('option', { name: /Node Sieben/ }))

    const nodeCard = screen.getByRole('heading', { name: 'Node' }).closest('.msm-card') as HTMLElement
    fireEvent.click(within(nodeCard).getByRole('button', { name: /Wartung starten/ }))

    const dialog = await screen.findByRole('dialog', { name: 'Wartung starten' })
    const shutdownSwitch = within(dialog).getByRole('switch', {
      name: 'Laufende Server herunterfahren',
    })
    fireEvent.click(shutdownSwitch)
    fireEvent.click(
      within(dialog).getByRole('checkbox', {
        name: 'Mir ist bewusst: Die Wartung läuft ohne Enddatum bis zum manuellen Beenden.',
      }),
    )
    fireEvent.click(within(dialog).getByRole('button', { name: 'Jetzt starten' }))

    await waitFor(() => {
      expect(confirm).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'Wartung starten?',
          message: expect.stringContaining('laufenden Server'),
          danger: true,
        }),
      )
      const start = vi.mocked(api).mock.calls.find(
        ([path, options]) =>
          path === '/monitoring/operator/maintenance/nodes/7/start' && options?.method === 'POST',
      )
      expect(start).toBeDefined()
      expect(JSON.parse(String(start?.[1]?.body)).shutdown_servers).toBe(true)
    })
  })

  it('bietet Wartung für Komponenten an', async () => {
    const overview = makeOverview()
    mockApi((path, method) => {
      if (path === '/monitoring/operator/maintenance' && method === 'GET') return overview
      if (path === '/monitoring/operator/maintenance/components/shop/start' && method === 'POST') {
        return makeWindow({ id: 79, scope: 'component', component_key: 'shop' })
      }
      if (path === '/monitoring/maintenance/public' && method === 'GET') {
        return { active: [], scheduled: [] }
      }
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(
      <MemoryRouter>
        <OperatorMaintenanceSection />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { name: 'Betreiber-Wartung' })
    const componentCard = screen
      .getByRole('heading', { name: 'Komponenten' })
      .closest('.msm-card') as HTMLElement
    fireEvent.click(within(componentCard).getByRole('button', { name: /Wartung starten/ }))

    const dialog = await screen.findByRole('dialog', { name: 'Wartung starten' })
    fireEvent.click(
      within(dialog).getByRole('checkbox', {
        name: 'Mir ist bewusst: Die Wartung läuft ohne Enddatum bis zum manuellen Beenden.',
      }),
    )
    fireEvent.click(within(dialog).getByRole('button', { name: 'Jetzt starten' }))

    await waitFor(() => {
      const start = vi.mocked(api).mock.calls.find(
        ([path, options]) =>
          path === '/monitoring/operator/maintenance/components/shop/start' &&
          options?.method === 'POST',
      )
      expect(start).toBeDefined()
    })
  })

  it('zeigt geplante Panel-Fenster mit Zeitraum und sagt sie ohne Schalter ab', async () => {
    const startsAt = '2026-12-18T10:00:00Z'
    const endsAt = '2026-12-18T12:00:00Z'
    const scheduled = makeWindow({
      id: 88,
      scope: 'panel',
      status: 'scheduled',
      active: false,
      title: 'Geplantes Update',
      starts_at: startsAt,
      ends_at: endsAt,
    })
    const overview: OperatorMaintenanceOverview = {
      ...makeOverview(),
      windows: [scheduled],
      maintenance_status: { panel: false, components: { shop: false } },
    }
    mockApi((path, method) => {
      if (path === '/monitoring/operator/maintenance' && method === 'GET') return overview
      if (path === '/monitoring/operator/maintenance/windows/88/end' && method === 'POST') {
        return { ...scheduled, status: 'cancelled', active: false }
      }
      if (path === '/monitoring/maintenance/public' && method === 'GET') {
        return { active: [], scheduled: [] }
      }
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(
      <MemoryRouter>
        <OperatorMaintenanceSection />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { name: 'Betreiber-Wartung' })
    const panelCard = screen.getByRole('heading', { name: 'Panel' }).closest('.msm-card') as HTMLElement
    expect(within(panelCard).getByText('Geplant')).toBeInTheDocument()
    expect(panelCard).toHaveTextContent('Geplantes Update')
    const expectedRange = `${formatZeitpunkt(new Date(startsAt), 'de')} – ${formatZeitpunkt(new Date(endsAt), 'de')}`
    expect(panelCard).toHaveTextContent(expectedRange)
    fireEvent.click(within(panelCard).getByRole('button', { name: 'Absagen' }))

    const dialog = await screen.findByRole('dialog', { name: 'Wartung absagen' })
    expect(within(dialog).queryByRole('switch')).toBeNull()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Absagen' }))

    await waitFor(() => {
      const end = vi.mocked(api).mock.calls.find(
        ([path, options]) =>
          path === '/monitoring/operator/maintenance/windows/88/end' && options?.method === 'POST',
      )
      expect(end).toBeDefined()
      expect(JSON.parse(String(end?.[1]?.body))).toEqual({ restart: false })
    })
    expect(
      vi.mocked(api).mock.calls.some(([path]) => path === '/servers' || path === '/nodes'),
    ).toBe(false)
  })

  it('bietet bei aktiver Node-Wartung nur den Server-Neustart-Schalter an', async () => {
    const activeNode = makeWindow({
      id: 80,
      scope: 'node',
      status: 'active',
      active: true,
      node_id: node.id,
      title: 'Node-Wartung',
    })
    const overview: OperatorMaintenanceOverview = {
      ...makeOverview(),
      windows: [activeNode],
      maintenance_status: { panel: false, components: { shop: false } },
    }
    mockApi((path, method) => {
      if (path === '/monitoring/operator/maintenance' && method === 'GET') return overview
      if (path === '/monitoring/operator/maintenance/windows/80/end' && method === 'POST') {
        return { ...activeNode, status: 'ended', active: false }
      }
      if (path === '/monitoring/maintenance/public' && method === 'GET') {
        return { active: [], scheduled: [] }
      }
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(
      <MemoryRouter>
        <OperatorMaintenanceSection />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { name: 'Betreiber-Wartung' })
    fireEvent.click(await screen.findByRole('button', { name: 'Node auswählen' }))
    fireEvent.click(await screen.findByRole('option', { name: /Node Sieben/ }))
    const nodeCard = screen.getByRole('heading', { name: 'Node' }).closest('.msm-card') as HTMLElement
    fireEvent.click(within(nodeCard).getByRole('button', { name: 'Beenden' }))

    const dialog = await screen.findByRole('dialog', { name: 'Wartung beenden' })
    const switches = within(dialog).getAllByRole('switch')
    expect(switches).toHaveLength(1)
    expect(switches[0]).toHaveAccessibleName('Server auf dem Node wieder starten')
    fireEvent.click(switches[0])
    fireEvent.click(within(dialog).getByRole('button', { name: 'Beenden' }))

    await waitFor(() => {
      const end = vi.mocked(api).mock.calls.find(
        ([path, options]) =>
          path === '/monitoring/operator/maintenance/windows/80/end' && options?.method === 'POST',
      )
      expect(end).toBeDefined()
      expect(JSON.parse(String(end?.[1]?.body))).toEqual({
        restart: false,
        restart_servers: true,
      })
    })
  })

  it('zeigt bei aktiver Komponenten-Wartung keine Neustart-Schalter', async () => {
    const activeComponent = makeWindow({
      id: 81,
      scope: 'component',
      status: 'active',
      active: true,
      component_key: 'shop',
      title: 'Shop-Wartung',
    })
    const overview: OperatorMaintenanceOverview = {
      ...makeOverview(),
      windows: [activeComponent],
      components: [
        { key: 'shop', label: 'Shop', maintenance: true, window: activeComponent },
      ],
      maintenance_status: { panel: false, components: { shop: true } },
    }
    mockApi((path, method) => {
      if (path === '/monitoring/operator/maintenance' && method === 'GET') return overview
      if (path === '/monitoring/operator/maintenance/components/shop/end' && method === 'POST') {
        return { ...activeComponent, status: 'ended', active: false }
      }
      if (path === '/monitoring/maintenance/public' && method === 'GET') {
        return { active: [], scheduled: [] }
      }
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(
      <MemoryRouter>
        <OperatorMaintenanceSection />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { name: 'Betreiber-Wartung' })
    const componentCard = screen
      .getByRole('heading', { name: 'Komponenten' })
      .closest('.msm-card') as HTMLElement
    fireEvent.click(within(componentCard).getByRole('button', { name: 'Beenden' }))

    const dialog = await screen.findByRole('dialog', { name: 'Wartung beenden' })
    expect(within(dialog).queryByRole('switch')).toBeNull()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Beenden' }))

    await waitFor(() => {
      const end = vi.mocked(api).mock.calls.find(
        ([path, options]) =>
          path === '/monitoring/operator/maintenance/components/shop/end' &&
          options?.method === 'POST',
      )
      expect(end).toBeDefined()
      expect(JSON.parse(String(end?.[1]?.body))).toEqual({ restart: false })
    })
  })
})

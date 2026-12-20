import { act, render, screen, waitFor, fireEvent } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import type {
  MonitoringQuotaResponse,
  MonitoringScope,
  MonitoringStatusPage,
  OperatorMaintenanceOverview,
} from '@/api/monitoring'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { PANEL_HOME } from '@/lib/panelWege'
import { Monitoring } from './Monitoring'

vi.mock('@/api/client', () => ({
  api: vi.fn(),
  SanitizedApiError: class extends Error {},
}))
vi.mock('@/stores/confirmStore', () => ({
  confirm: vi.fn(() => Promise.resolve(true)),
}))

const baseQuotaResponse: MonitoringQuotaResponse = {
  passes_enabled: true,
  monitoring_operator_enabled: true,
  monitoring_customer_enabled: true,
  quota: {
    monitoring_min_interval_seconds: 300,
    monitoring_max_servers: 3,
    monitoring_max_endpoints: null,
    monitoring_custom_domain_enabled: true,
    monitoring_uptime_history_days: 7,
    monitoring_discord_alerts_enabled: false,
  },
}

function makePage(scope: MonitoringScope): MonitoringStatusPage {
  return {
    id: 1,
    scope,
    slug: scope === 'customer' ? 'kunde' : null,
    title: scope === 'customer' ? 'Kundenstatus' : 'Betreiberstatus',
    description: '',
    published: scope === 'customer',
    path_url: scope === 'customer' ? '/s/kunde' : '/status',
    canonical_url: '',
    auto_subdomain: null,
    custom_domain: null,
    custom_domain_verified: false,
    custom_domain_verification_token: null,
    custom_domain_enabled: true,
    expected_txt_host: null,
    expected_txt_value: null,
  }
}

const emptyOverview: OperatorMaintenanceOverview = {
  servers: [],
  nodes: [],
  windows: [],
  public_status: { active: [], scheduled: [] },
  panel_maintenance: null,
  panel_drain: null,
  components: [],
  maintenance_status: { panel: false, components: {} },
}

function mockApi(quotaResponse: MonitoringQuotaResponse = baseQuotaResponse) {
  vi.mocked(api).mockImplementation(async (path, options) => {
    const url = String(path)
    const method = ((options?.method as string | undefined) ?? 'GET').toUpperCase()
    if (url === '/monitoring/quota' && method === 'GET') return quotaResponse as never
    if (url === '/monitoring/status-page' && method === 'GET') return makePage('customer') as never
    if (url === '/monitoring/operator/status-page' && method === 'GET') {
      return makePage('operator') as never
    }
    if (url.startsWith('/monitoring/alert-channels?scope=') && method === 'GET') return [] as never
    if (url.startsWith('/monitoring/alert-deliveries?') && method === 'GET') return [] as never
    if (url === '/servers' && method === 'GET') return [] as never
    if (url === '/monitoring/maintenance/public' && method === 'GET') {
      return { active: [], scheduled: [] } as never
    }
    if (url === '/monitoring/operator/maintenance' && method === 'GET') return emptyOverview as never
    if (url === '/nodes' && method === 'GET') return [] as never
    if (url === '/passes/admin/plans' && method === 'GET') return [] as never
    if (url === '/roles' && method === 'GET') return [] as never
    throw new Error(`Unerwarteter Aufruf ${method} ${url}`)
  })
}

function setPermissions(me: { is_owner: boolean; global_keys: string[]; server_keys?: Record<string, string[]> }) {
  usePermissionsStore.setState({
    isLoading: false,
    me: { is_owner: me.is_owner, global_keys: me.global_keys, server_keys: me.server_keys ?? {} } as never,
  })
}

function setSwitches(customer: boolean, operator: boolean) {
  usePublicSettingsStore.setState({
    ...DEFAULT_PUBLIC_SETTINGS,
    monitoring_customer_enabled: customer,
    monitoring_operator_enabled: operator,
    isLoading: false,
    error: null,
  })
}

function renderMonitoring() {
  return render(
    <MemoryRouter initialEntries={['/monitoring']}>
      <Routes>
        <Route path="/monitoring" element={<Monitoring />} />
        <Route path={PANEL_HOME} element={<div>Dashboard-Ziel</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('Monitoring-Seite', () => {
  beforeEach(() => {
    vi.mocked(api).mockReset()
    setPermissions({ is_owner: false, global_keys: [] })
    setSwitches(true, true)
  })

  it('leitet ohne Recht auf das Dashboard um', async () => {
    mockApi()
    renderMonitoring()
    expect(await screen.findByText('Dashboard-Ziel')).toBeInTheDocument()
  })

  it('blendet beide Bereiche aus, wenn die Modulschalter aus sind', async () => {
    mockApi({
      ...baseQuotaResponse,
      monitoring_operator_enabled: false,
      monitoring_customer_enabled: false,
    })
    setPermissions({ is_owner: true, global_keys: [] })
    renderMonitoring()
    expect(await screen.findByText('Dashboard-Ziel')).toBeInTheDocument()
  })

  it('blendet Bereiche auch bei ausgeschaltetem öffentlichem Schalter aus', async () => {
    mockApi()
    setSwitches(false, false)
    setPermissions({ is_owner: true, global_keys: [] })
    renderMonitoring()
    expect(await screen.findByText('Dashboard-Ziel')).toBeInTheDocument()
  })

  it('zeigt Kundenbereich mit eigenen Tabs und ohne Betreiberbereich', async () => {
    mockApi()
    setPermissions({
      is_owner: false,
      global_keys: ['monitoring.status_page.manage'],
      server_keys: { '5': ['server.monitoring.manage'] },
    })
    renderMonitoring()

    expect(await screen.findByRole('heading', { name: 'Statusseite' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Server & Wartung' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Alarmkanäle' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Zustellprotokoll' })).toBeInTheDocument()
    expect(screen.queryByRole('tab', { name: 'Betreiberbereich' })).toBeNull()
    expect(screen.getByLabelText('Titel (SEO)')).toHaveValue('Kundenstatus')
  })

  it('zeigt Betreiberbereich mit Wartung und Kontingenten', async () => {
    mockApi()
    setPermissions({ is_owner: false, global_keys: ['monitoring.operator.manage'] })
    renderMonitoring()

    expect(await screen.findByRole('tab', { name: 'Kontingente' })).toBeInTheDocument()
    expect(screen.queryByRole('tab', { name: 'Kundenbereich' })).toBeNull()
    expect(await screen.findByLabelText('Titel (SEO)')).toHaveValue('Betreiberstatus')

    fireEvent.click(screen.getByRole('tab', { name: 'Wartung' }))
    expect(await screen.findByRole('heading', { name: 'Betreiber-Wartung' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('tab', { name: 'Kontingente' }))
    expect(
      await screen.findByRole('heading', { name: 'Kontingente je Pass-Stufe' }),
    ).toBeInTheDocument()
  })

  it('zeigt den Bereich für Server-Rechte am Server und wechselt zwischen Kunde und Betreiber', async () => {
    mockApi()
    setPermissions({
      is_owner: false,
      global_keys: ['monitoring.status_page.manage', 'monitoring.operator.manage'],
      server_keys: { '5': ['server.maintenance.manage'] },
    })
    renderMonitoring()

    expect(await screen.findByRole('tab', { name: 'Kundenbereich' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Betreiberbereich' })).toBeInTheDocument()

    await waitFor(() => {
      expect(screen.getByLabelText('Titel (SEO)')).toHaveValue('Kundenstatus')
    })

    fireEvent.click(screen.getByRole('tab', { name: 'Betreiberbereich' }))
    await waitFor(() => {
      expect(screen.getByLabelText('Titel (SEO)')).toHaveValue('Betreiberstatus')
    })
  })

  it('wechselt auf den sichtbaren Bereich, wenn der gewählte Bereich wegfällt', async () => {
    mockApi()
    setPermissions({
      is_owner: false,
      global_keys: ['monitoring.status_page.manage', 'monitoring.operator.manage'],
    })
    renderMonitoring()

    await waitFor(() => {
      expect(screen.getByLabelText('Titel (SEO)')).toHaveValue('Kundenstatus')
    })
    fireEvent.click(screen.getByRole('tab', { name: 'Betreiberbereich' }))
    await waitFor(() => {
      expect(screen.getByLabelText('Titel (SEO)')).toHaveValue('Betreiberstatus')
    })

    act(() => {
      setSwitches(true, false)
    })

    await waitFor(() => {
      expect(screen.getByLabelText('Titel (SEO)')).toHaveValue('Kundenstatus')
    })
  })

  it('wartet auf noch ladende Berechtigungen statt sofort zum Dashboard umzuleiten', async () => {
    mockApi()
    usePermissionsStore.setState({
      me: null,
      isLoading: true,
      error: null,
    })
    renderMonitoring()

    expect(screen.queryByText('Dashboard-Ziel')).toBeNull()

    act(() => {
      setPermissions({ is_owner: false, global_keys: ['monitoring.operator.manage'] })
    })

    expect(await screen.findByLabelText('Titel (SEO)')).toHaveValue('Betreiberstatus')
    expect(screen.queryByText('Dashboard-Ziel')).toBeNull()
  })

  it('zeigt bei Netzwerkfehler beim Laden der Rechte einen Fehler mit manuellem Retry statt Endlosschleife', async () => {
    localStorage.clear()
    let calls = 0
    vi.mocked(api).mockImplementation(async (path, options) => {
      const url = String(path)
      const method = ((options?.method as string | undefined) ?? 'GET').toUpperCase()
      if (url === '/permissions/me' && method === 'GET') {
        calls += 1
        if (calls === 1) {
          throw new TypeError('Failed to fetch')
        }
        return {
          is_owner: false,
          role_id: 2,
          role_name: 'Operator',
          global_keys: ['monitoring.operator.manage'],
          server_keys: {},
        } as never
      }
      if (url === '/monitoring/quota' && method === 'GET') return baseQuotaResponse as never
      if (url === '/monitoring/operator/status-page' && method === 'GET') return makePage('operator') as never
      if (url.startsWith('/monitoring/alert-channels?scope=') && method === 'GET') return [] as never
      if (url.startsWith('/monitoring/alert-deliveries?') && method === 'GET') return [] as never
      if (url === '/monitoring/operator/maintenance' && method === 'GET') return emptyOverview as never
      if (url === '/nodes' && method === 'GET') return [] as never
      if (url === '/passes/admin/plans' && method === 'GET') return [] as never
      if (url === '/roles' && method === 'GET') return [] as never
      throw new Error(`Unerwarteter Aufruf ${method} ${url}`)
    })
    usePermissionsStore.setState({ me: null, isLoading: false, error: null })

    renderMonitoring()

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Berechtigungen konnten nicht geladen werden')
    expect(calls).toBe(1)

    fireEvent.click(screen.getByRole('button', { name: 'Erneut versuchen' }))
    expect(await screen.findByLabelText('Titel (SEO)')).toHaveValue('Betreiberstatus')
    expect(calls).toBe(2)
  })
})

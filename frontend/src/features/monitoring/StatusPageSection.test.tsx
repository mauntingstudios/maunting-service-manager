import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import type {
  MonitoringDomainVerifyResult,
  MonitoringQuota,
  MonitoringScope,
  MonitoringStatusPage,
} from '@/api/monitoring'
import { confirm } from '@/stores/confirmStore'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { StatusPageSection } from './StatusPageSection'

vi.mock('@/api/client', () => ({
  api: vi.fn(),
  SanitizedApiError: class extends Error {},
}))
vi.mock('@/stores/confirmStore', () => ({
  confirm: vi.fn(() => Promise.resolve(true)),
}))

const quota: MonitoringQuota = {
  monitoring_min_interval_seconds: 300,
  monitoring_max_servers: 3,
  monitoring_max_endpoints: null,
  monitoring_custom_domain_enabled: true,
  monitoring_uptime_history_days: 14,
  monitoring_discord_alerts_enabled: false,
}

function makePage(
  scope: MonitoringScope,
  overrides: Partial<MonitoringStatusPage> = {},
): MonitoringStatusPage {
  return {
    id: 1,
    scope,
    slug: scope === 'customer' ? 'meine-statusseite' : null,
    title: 'Status',
    description: 'Beschreibung',
    published: true,
    alert_failure_threshold: null,
    alert_recovery_threshold: null,
    alert_cooldown_seconds: null,
    path_url: scope === 'customer' ? '/s/meine-statusseite' : '/status',
    canonical_url: '',
    auto_subdomain: scope === 'customer' ? 'meine-statusseite.status.example.de' : null,
    custom_domain: null,
    custom_domain_verified: false,
    custom_domain_verification_token: null,
    custom_domain_enabled: true,
    expected_txt_host: null,
    expected_txt_value: null,
    ...overrides,
  }
}

function setPermissions(keys: string[]) {
  usePermissionsStore.setState({
    isLoading: false,
    me: { is_owner: false, global_keys: keys, server_keys: {} } as never,
  })
}

function mockApi(handler: (path: string, method: string, body: unknown) => unknown) {
  vi.mocked(api).mockImplementation(async (path, options) => {
    const method = ((options?.method as string | undefined) ?? 'GET').toUpperCase()
    const body = options?.body ? JSON.parse(String(options.body)) : null
    return handler(String(path), method, body) as never
  })
}

describe('StatusPageSection', () => {
  beforeEach(() => {
    vi.mocked(api).mockReset()
    vi.mocked(confirm).mockReset().mockResolvedValue(true)
    setPermissions(['monitoring.status_page.manage'])
  })

  it('zeigt öffentlichen Link, Slug und Uptime-Hinweis und speichert Titel und Veröffentlichung', async () => {
    let page = makePage('customer')
    mockApi((path, method, body) => {
      if (path === '/monitoring/status-page' && method === 'GET') return page
      if (path === '/monitoring/status-page' && method === 'PUT') {
        page = { ...page, ...(body as Partial<MonitoringStatusPage>) }
        return page
      }
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(
      <MemoryRouter>
        <StatusPageSection scope="customer" quota={quota} />
      </MemoryRouter>,
    )

    expect(await screen.findByText(/\/s\/meine-statusseite/)).toBeInTheDocument()
    expect(screen.getByText(/meine-statusseite.status.example.de/)).toBeInTheDocument()
    expect(
      screen.getByText(/Die öffentliche Statusseite zeigt die Uptime der letzten 14 Tage/),
    ).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('Titel (SEO)'), { target: { value: 'Neuer Titel' } })
    fireEvent.click(screen.getByRole('switch', { name: 'Veröffentlicht' }))
    fireEvent.click(screen.getByRole('button', { name: 'Speichern' }))

    await waitFor(() => {
      const put = vi.mocked(api).mock.calls.find(([, options]) => options?.method === 'PUT')
      expect(put?.[0]).toBe('/monitoring/status-page')
      expect(JSON.parse(String(put?.[1]?.body))).toEqual({
        title: 'Neuer Titel',
        description: 'Beschreibung',
        published: false,
        alert_failure_threshold: null,
        alert_recovery_threshold: null,
        alert_cooldown_seconds: null,
      })
    })
  })

  it('zeigt im Betreiberbereich Badge, Embed- und Sitemap-Link sowie Einstellungs-Links', async () => {
    setPermissions(['monitoring.operator.manage', 'panel.settings.read'])
    const page = makePage('operator', { path_url: '/status', title: 'Betreiberstatus' })
    mockApi((path, method) => {
      if (path === '/monitoring/operator/status-page' && method === 'GET') return page
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(
      <MemoryRouter initialEntries={['/monitoring']}>
        <Routes>
          <Route
            path="/monitoring"
            element={<StatusPageSection scope="operator" quota={quota} />}
          />
          <Route path="/settings" element={<div>Einstellungen-Ziel</div>} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByAltText('Status-Badge')).toBeInTheDocument()
    expect(screen.getByText(/Uptime der letzten 90 Tage/)).toBeInTheDocument()
    const hrefs = screen.getAllByRole('link').map((link) => link.getAttribute('href') ?? '')
    expect(hrefs.some((href) => href.includes('/status/embed'))).toBe(true)
    expect(hrefs.some((href) => href.includes('/status/badge.svg'))).toBe(true)
    expect(hrefs.some((href) => href.includes('/status/sitemap.xml'))).toBe(true)
    expect(screen.getByLabelText('Titel (SEO)')).toHaveValue('Betreiberstatus')

    fireEvent.click(screen.getByRole('button', { name: 'Branding verwalten' }))
    expect(await screen.findByText('Einstellungen-Ziel')).toBeInTheDocument()
  })

  it('nutzt die vom Backend gelieferte kanonische URL unverändert als Link', async () => {
    const page = makePage('customer', {
      canonical_url: 'https://api.example.de/s/meine-statusseite',
    })
    mockApi((path, method) => {
      if (path === '/monitoring/status-page' && method === 'GET') return page
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(
      <MemoryRouter>
        <StatusPageSection scope="customer" quota={quota} />
      </MemoryRouter>,
    )

    const link = await screen.findByRole('link', { name: /api\.example\.de\/s\/meine-statusseite/ })
    expect(link).toHaveAttribute('href', 'https://api.example.de/s/meine-statusseite')
  })

  it('zeigt Kunden ohne Domain-Freigabe die Sperre statt des Domain-Formulars', async () => {
    const page = makePage('customer', { custom_domain_enabled: false })
    mockApi((path, method) => {
      if (path === '/monitoring/status-page' && method === 'GET') return page
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(
      <MemoryRouter>
        <StatusPageSection scope="customer" quota={quota} />
      </MemoryRouter>,
    )

    expect(
      await screen.findByText('Eigene Domains sind in deiner aktuellen Stufe nicht freigeschaltet.'),
    ).toBeInTheDocument()
    expect(screen.queryByLabelText('Domain')).toBeNull()
  })

  it('entfernt eine bestehende Domain auch ohne Freigabe nach einem Downgrade', async () => {
    let page = makePage('customer', {
      custom_domain_enabled: false,
      custom_domain: 'alt.example.de',
      custom_domain_verified: true,
    })
    mockApi((path, method) => {
      if (path === '/monitoring/status-page' && method === 'GET') return page
      if (path === '/monitoring/status-page/domain' && method === 'DELETE') {
        page = { ...page, custom_domain: null, custom_domain_verified: false }
        return page
      }
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(
      <MemoryRouter>
        <StatusPageSection scope="customer" quota={quota} />
      </MemoryRouter>,
    )

    expect(
      await screen.findByText('Eigene Domains sind in deiner aktuellen Stufe nicht freigeschaltet.'),
    ).toBeInTheDocument()
    expect(screen.getByText('alt.example.de')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Entfernen' }))

    await waitFor(() => {
      expect(confirm).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Domain entfernen?', danger: true }),
      )
      expect(
        vi.mocked(api).mock.calls.some(
          ([path, options]) =>
            path === '/monitoring/status-page/domain' && options?.method === 'DELETE',
        ),
      ).toBe(true)
    })
    await waitFor(() => {
      expect(screen.queryByText('alt.example.de')).toBeNull()
    })
  })

  it('zeigt bei Entwürfen keine Links und kein Badge auf die noch nicht erreichbare Seite', async () => {
    const page = makePage('operator', { published: false, path_url: '/status' })
    mockApi((path, method) => {
      if (path === '/monitoring/operator/status-page' && method === 'GET') return page
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(
      <MemoryRouter>
        <StatusPageSection scope="operator" quota={quota} />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Titel (SEO)')).toHaveValue('Status')
    expect(screen.queryByAltText('Status-Badge')).toBeNull()
    const statusLinks = screen
      .queryAllByRole('link')
      .filter((link) => (link.getAttribute('href') ?? '').includes('/status'))
    expect(statusLinks).toHaveLength(0)
    expect(screen.getByText(/Badge und Einbettung/)).toBeInTheDocument()
  })

  it('speichert, prüft und entfernt eine eigene Domain', async () => {
    let page = makePage('customer')
    const verifyResult: MonitoringDomainVerifyResult = {
      verified: true,
      txt_ok: true,
      a_ok: true,
      actual_ips: ['203.0.113.10'],
      expected_ips: ['203.0.113.10'],
      expected_txt_host: '_msm-status.status.example.com',
      expected_txt_value: 'msm-verify-token',
      caddy_applied: true,
      caddy_error: null,
    }
    mockApi((path, method) => {
      if (path === '/monitoring/status-page' && method === 'GET') return page
      if (path === '/monitoring/status-page/domain' && method === 'PUT') {
        page = {
          ...page,
          custom_domain: 'status.example.com',
          custom_domain_verified: false,
          expected_txt_host: '_msm-status.status.example.com',
          expected_txt_value: 'msm-verify-token',
        }
        return page
      }
      if (path === '/monitoring/status-page/domain/verify' && method === 'POST') {
        page = { ...page, custom_domain_verified: true }
        return verifyResult
      }
      if (path === '/monitoring/status-page/domain' && method === 'DELETE') {
        page = { ...page, custom_domain: null, custom_domain_verified: false }
        return page
      }
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(
      <MemoryRouter>
        <StatusPageSection scope="customer" quota={quota} />
      </MemoryRouter>,
    )

    const domainInput = await screen.findByLabelText('Domain')
    fireEvent.change(domainInput, { target: { value: 'status.example.com' } })
    fireEvent.click(screen.getByRole('button', { name: 'Domain speichern' }))

    expect(await screen.findByText('Nicht verifiziert')).toBeInTheDocument()
    expect(screen.getByText('_msm-status.status.example.com')).toBeInTheDocument()
    expect(screen.getByText('msm-verify-token')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Prüfen' }))

    const status = await screen.findByRole('status')
    expect(status).toHaveTextContent('Domain ist verifiziert.')
    expect(status).toHaveTextContent('TXT: OK')
    expect(status).toHaveTextContent('A-Record: OK')
    expect(status).toHaveTextContent('Gefundene IPs: 203.0.113.10')
    expect(await screen.findByText('Verifiziert')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Entfernen' }))

    await waitFor(() => {
      expect(confirm).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Domain entfernen?', danger: true }),
      )
      expect(
        vi.mocked(api).mock.calls.some(
          ([path, options]) =>
            path === '/monitoring/status-page/domain' && options?.method === 'DELETE',
        ),
      ).toBe(true)
    })
    await waitFor(() => {
      expect((screen.getByLabelText('Domain') as HTMLInputElement).value).toBe('')
    })
  })
})

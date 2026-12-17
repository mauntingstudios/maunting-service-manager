import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import type { MonitoringQuota, MonitoringQuotaResponse } from '@/api/monitoring'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { QuotaSection } from './QuotaSection'

vi.mock('@/api/client', () => ({
  api: vi.fn(),
  SanitizedApiError: class extends Error {},
}))

const quota: MonitoringQuota = {
  monitoring_min_interval_seconds: 300,
  monitoring_max_servers: 3,
  monitoring_max_endpoints: null,
  monitoring_custom_domain_enabled: true,
  monitoring_uptime_history_days: 7,
  monitoring_discord_alerts_enabled: false,
}

const response: MonitoringQuotaResponse = {
  passes_enabled: true,
  monitoring_operator_enabled: true,
  monitoring_customer_enabled: true,
  quota,
}

function setPermissions(keys: string[]) {
  usePermissionsStore.setState({
    isLoading: false,
    me: { is_owner: false, global_keys: keys, server_keys: {} } as never,
  })
}

function mockApi(handler: (path: string, method: string) => unknown) {
  vi.mocked(api).mockImplementation(async (path, options) => {
    const method = ((options?.method as string | undefined) ?? 'GET').toUpperCase()
    return handler(String(path), method) as never
  })
}

function renderAt(path: string, element: React.ReactNode) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path={path} element={element} />
        <Route path="/settings" element={<div>Pass-Verwaltung</div>} />
        <Route path="/roles" element={<div>Rollen-Verwaltung</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('QuotaSection', () => {
  beforeEach(() => {
    vi.mocked(api).mockReset()
    setPermissions(['passes.manage', 'roles.manage'])
  })

  it('zeigt eigene Kontingente und Pass-Stufen nur lesend mit Link zur Pass-Verwaltung', async () => {
    mockApi((path) => {
      if (path === '/passes/admin/plans') {
        return [
          {
            id: 1,
            name: 'Gold',
            active: true,
            monitoring_min_interval_seconds: 300,
            monitoring_max_servers: 10,
            monitoring_max_endpoints: 20,
            monitoring_custom_domain_enabled: true,
            monitoring_uptime_history_days: 30,
            monitoring_discord_alerts_enabled: true,
          },
          {
            id: 2,
            name: 'Alt',
            active: false,
            monitoring_min_interval_seconds: 60,
            monitoring_max_servers: null,
            monitoring_max_endpoints: 5,
            monitoring_custom_domain_enabled: false,
            monitoring_uptime_history_days: 7,
            monitoring_discord_alerts_enabled: false,
          },
        ]
      }
      throw new Error(`Unerwarteter Aufruf ${path}`)
    })

    renderAt('/', <QuotaSection quotaResponse={response} quota={quota} />)

    expect(await screen.findByText('Gold')).toBeInTheDocument()
    expect(screen.getByText('Alt')).toBeInTheDocument()
    expect(screen.getByText('Inaktiv')).toBeInTheDocument()
    expect(screen.getAllByText('7 Tage').length).toBeGreaterThan(0)
    expect(screen.getByText('30 Tage')).toBeInTheDocument()
    expect(screen.getAllByText('5 Min.').length).toBeGreaterThan(0)
    expect(screen.getAllByText('Unbegrenzt').length).toBeGreaterThan(0)

    fireEvent.click(screen.getByRole('button', { name: 'Pass-Stufen verwalten' }))
    expect(await screen.findByText('Pass-Verwaltung')).toBeInTheDocument()
  })

  it('zeigt bei ausgeschaltetem Pass-System Rollen-Kontingente nur lesend', async () => {
    mockApi((path) => {
      if (path === '/roles') return [{ id: 1, name: 'Support' }]
      if (path === '/roles/1/monitoring-quota') {
        return {
          monitoring_min_interval_seconds: 600,
          monitoring_max_servers: 2,
          monitoring_max_endpoints: 4,
          monitoring_custom_domain_enabled: false,
          monitoring_uptime_history_days: 14,
          monitoring_discord_alerts_enabled: false,
        }
      }
      throw new Error(`Unerwarteter Aufruf ${path}`)
    })

    renderAt(
      '/',
      <QuotaSection
        quotaResponse={{ ...response, passes_enabled: false }}
        quota={quota}
      />,
    )

    expect(await screen.findByText('Support')).toBeInTheDocument()
    expect(screen.getByText('10 Min.')).toBeInTheDocument()
    expect(screen.getByText('14 Tage')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Rollen verwalten' }))
    expect(await screen.findByText('Rollen-Verwaltung')).toBeInTheDocument()
  })

  it('verweist ohne Pass-Recht auf die Pass-Verwaltung und zeigt kein Kontingent-Raster ohne Daten', async () => {
    setPermissions([])
    mockApi((path) => {
      throw new Error(`Unerwarteter Aufruf ${path}`)
    })

    renderAt('/', <QuotaSection quotaResponse={response} quota={null} />)

    await waitFor(() => {
      expect(screen.getByText('Die Pass-Stufen verwaltet ein Betreiber mit Pass-Recht.')).toBeInTheDocument()
    })
    expect(screen.getByText('Kontingent nicht verfügbar.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Pass-Stufen verwalten' })).toBeNull()
  })
})

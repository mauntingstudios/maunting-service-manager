import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import type { MonitoringIncident } from '@/api/monitoring'
import i18n from '@/i18n'
import { useConfirmStore } from '@/stores/confirmStore'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { IncidentsSection } from './IncidentsSection'

vi.mock('@/api/client', () => ({
  api: vi.fn(),
  SanitizedApiError: class extends Error {},
}))

const sampleIncident: MonitoringIncident = {
  id: 12,
  uuid: 'inc-uuid-12',
  scope: 'operator',
  status_page_id: 1,
  target_id: null,
  server_id: null,
  title: 'Datenbank-Latenz',
  summary: 'Erhoehte Antwortzeiten',
  impact: 'minor',
  status: 'investigating',
  is_automatic: false,
  started_at: '2026-12-20T01:00:00Z',
  resolved_at: null,
  created_at: '2026-12-20T01:00:00Z',
  updated_at: '2026-12-20T01:00:00Z',
  updates: [],
}

describe('IncidentsSection Loeschen', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('de')
    useConfirmStore.setState({ pending: null })
    vi.mocked(api).mockReset().mockImplementation(async (path, opts) => {
      const url = String(path)
      const method = (opts?.method ?? 'GET').toUpperCase()
      if (url.startsWith('/monitoring/incidents?scope=') && method === 'GET') {
        return [sampleIncident] as never
      }
      if (url === '/monitoring/incidents/12' && method === 'DELETE') {
        return undefined as never
      }
      throw new Error(`Unerwartet: ${method} ${url}`)
    })
  })

  it('blendet den Loeschen-Knopf ohne passendes Recht aus', async () => {
    usePermissionsStore.setState({
      isLoading: false,
      me: { is_owner: false, global_keys: [], server_keys: {} } as never,
    })
    render(<IncidentsSection scope="operator" />)
    expect(await screen.findByText('Datenbank-Latenz')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: i18n.t('common.delete') })).toBeNull()
  })

  it('fragt mit Recht sicherheitsmaessig nach und loescht erst nach Bestaetigung', async () => {
    usePermissionsStore.setState({
      isLoading: false,
      me: { is_owner: false, global_keys: ['monitoring.operator.manage'], server_keys: {} } as never,
    })
    render(<IncidentsSection scope="operator" />)
    const delBtn = await screen.findByRole('button', { name: i18n.t('common.delete') })

    fireEvent.click(delBtn)
    expect(useConfirmStore.getState().pending?.danger).toBe(true)
    await act(async () => useConfirmStore.getState().resolve(false))
    expect(api).not.toHaveBeenCalledWith('/monitoring/incidents/12', { method: 'DELETE' })

    fireEvent.click(delBtn)
    await act(async () => useConfirmStore.getState().resolve(true))
    await waitFor(() => {
      expect(api).toHaveBeenCalledWith('/monitoring/incidents/12', { method: 'DELETE' })
    })
  })
})

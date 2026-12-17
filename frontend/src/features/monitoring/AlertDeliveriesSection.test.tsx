import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import type { MonitoringAlertChannel, MonitoringAlertDelivery } from '@/api/monitoring'
import { AlertDeliveriesSection } from './AlertDeliveriesSection'

vi.mock('@/api/client', () => ({
  api: vi.fn(),
  SanitizedApiError: class extends Error {},
}))

const channel: MonitoringAlertChannel = {
  id: 1,
  scope: 'customer',
  channel_type: 'email',
  label: 'Team',
  email_address: 'ops@example.de',
  enabled: true,
  webhook_configured: false,
  last_tested_at: null,
  created_at: null,
  updated_at: null,
}

const delivery: MonitoringAlertDelivery = {
  id: 11,
  channel_id: 1,
  channel_type: 'email',
  scope: 'customer',
  event_type: 'monitor.down',
  subject: 'Ausfall erkannt',
  status: 'sent',
  attempt: 1,
  response_code: 250,
  error: null,
  target_id: 5,
  maintenance_window_id: null,
  status_incident_id: null,
  created_at: '2026-12-17T09:00:00Z',
  sent_at: '2026-12-17T09:00:01Z',
}

function mockApi(handler: (path: string) => unknown) {
  vi.mocked(api).mockImplementation(async (path) => handler(String(path)) as never)
}

describe('AlertDeliveriesSection', () => {
  beforeEach(() => {
    vi.mocked(api).mockReset()
  })

  it('zeigt Zustellungen und filtert nach Kanal', async () => {
    const deliveryUrls: string[] = []
    mockApi((path) => {
      if (path === '/monitoring/alert-deliveries?scope=customer&limit=50') {
        deliveryUrls.push(path)
        return [delivery]
      }
      if (path === '/monitoring/alert-deliveries?scope=customer&channel_id=1&limit=50') {
        deliveryUrls.push(path)
        return [delivery]
      }
      if (path.startsWith('/monitoring/alert-channels?scope=customer')) {
        return [channel]
      }
      throw new Error(`Unerwarteter Aufruf ${path}`)
    })

    render(<AlertDeliveriesSection scope="customer" />)

    expect(await screen.findByText('Ausfall erkannt')).toBeInTheDocument()
    expect(screen.getByText('Gesendet')).toBeInTheDocument()
    expect(screen.getByText('E-Mail #1')).toBeInTheDocument()
    expect(screen.getByText('monitor.down')).toBeInTheDocument()
    expect(screen.getByText('1 (250)')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Kanal filtern' }))
    fireEvent.click(await screen.findByRole('option', { name: 'Team' }))

    await waitFor(() => {
      expect(deliveryUrls).toContain('/monitoring/alert-deliveries?scope=customer&channel_id=1&limit=50')
    })

    const callsBeforeRefresh = deliveryUrls.length
    fireEvent.click(screen.getByRole('button', { name: /Aktualisieren/ }))
    await waitFor(() => {
      expect(deliveryUrls.length).toBeGreaterThan(callsBeforeRefresh)
    })
  })

  it('übersetzt bekannte Fehlercodes und lässt technische Werte stehen', async () => {
    mockApi((path) => {
      if (path.startsWith('/monitoring/alert-deliveries')) {
        return [
          {
            ...delivery,
            id: 12,
            status: 'failed',
            response_code: null,
            error: 'email_not_configured',
          },
          {
            ...delivery,
            id: 13,
            status: 'failed',
            response_code: 500,
            error: 'HTTP 500',
          },
        ]
      }
      if (path.startsWith('/monitoring/alert-channels')) return [channel]
      throw new Error(`Unerwarteter Aufruf ${path}`)
    })

    render(<AlertDeliveriesSection scope="customer" />)

    expect(
      await screen.findByText('E-Mail-Versand ist im Panel nicht konfiguriert.'),
    ).toBeInTheDocument()
    expect(screen.queryByText('email_not_configured')).toBeNull()
    expect(screen.getByText('HTTP 500')).toBeInTheDocument()
  })

  it('zeigt den Leerzustand ohne Zustellungen', async () => {
    mockApi((path) => {
      if (path.startsWith('/monitoring/alert-deliveries')) return []
      if (path.startsWith('/monitoring/alert-channels')) return []
      throw new Error(`Unerwarteter Aufruf ${path}`)
    })

    render(<AlertDeliveriesSection scope="operator" />)

    expect(await screen.findByText('Noch keine Zustellungen')).toBeInTheDocument()
  })
})

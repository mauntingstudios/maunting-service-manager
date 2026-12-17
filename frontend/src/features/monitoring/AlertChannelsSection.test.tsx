import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import type { MonitoringAlertChannel } from '@/api/monitoring'
import { confirm } from '@/stores/confirmStore'
import { AlertChannelsSection } from './AlertChannelsSection'

vi.mock('@/api/client', () => ({
  api: vi.fn(),
  SanitizedApiError: class extends Error {},
}))
vi.mock('@/stores/confirmStore', () => ({
  confirm: vi.fn(() => Promise.resolve(true)),
}))

function makeChannel(overrides: Partial<MonitoringAlertChannel> = {}): MonitoringAlertChannel {
  return {
    id: 1,
    scope: 'customer',
    channel_type: 'email',
    label: 'Team',
    email_address: 'ops@example.de',
    enabled: true,
    webhook_configured: false,
    last_tested_at: null,
    created_at: '2026-12-01T10:00:00Z',
    updated_at: '2026-12-01T10:00:00Z',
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

describe('AlertChannelsSection', () => {
  beforeEach(() => {
    vi.mocked(api).mockReset()
    vi.mocked(confirm).mockReset().mockResolvedValue(true)
  })

  it('listet Kanäle, sendet einen Test und zeigt inaktive Kanäle an', async () => {
    let channels = [
      makeChannel(),
      makeChannel({
        id: 2,
        channel_type: 'discord_webhook',
        label: 'Discord',
        email_address: null,
        webhook_configured: true,
        enabled: false,
      }),
    ]
    mockApi((path, method) => {
      if (path.startsWith('/monitoring/alert-channels?scope=customer') && method === 'GET') {
        return channels
      }
      if (path === '/monitoring/alert-channels/1/test' && method === 'POST') {
        channels = [{ ...channels[0], last_tested_at: '2026-12-17T09:00:00Z' }, channels[1]]
        return { id: 9, status: 'sent', error: null }
      }
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(<AlertChannelsSection scope="customer" discordAllowed={false} />)

    expect(await screen.findByText('Team')).toBeInTheDocument()
    expect(screen.getByText(/ops@example.de/)).toBeInTheDocument()
    expect(screen.getByText('Discord')).toBeInTheDocument()
    expect(screen.getByText(/Webhook hinterlegt/)).toBeInTheDocument()
    expect(screen.getByText('Inaktiv')).toBeInTheDocument()
    expect(screen.getAllByText(/Noch nicht getestet/).length).toBeGreaterThan(0)

    const testButtons = screen.getAllByRole('button', { name: 'Test' })
    fireEvent.click(testButtons[0])

    await waitFor(() => {
      expect(api).toHaveBeenCalledWith('/monitoring/alert-channels/1/test', { method: 'POST' })
    })
  })

  it('legt einen E-Mail-Kanal an und sendet die erwarteten Felder', async () => {
    let channels: MonitoringAlertChannel[] = []
    mockApi((path, method, body) => {
      if (path.startsWith('/monitoring/alert-channels?scope=customer') && method === 'GET') {
        return channels
      }
      if (path === '/monitoring/alert-channels' && method === 'POST') {
        const created = makeChannel({
          id: 3,
          label: body.label,
          email_address: body.email_address,
          enabled: body.enabled,
        })
        channels = [created]
        return created
      }
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(<AlertChannelsSection scope="customer" discordAllowed={false} />)

    expect(await screen.findByText('Noch keine Alarmkanäle')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Kanal hinzufügen/ }))

    const dialog = await screen.findByRole('dialog', { name: 'Alarmkanal hinzufügen' })
    fireEvent.change(within(dialog).getByLabelText('Bezeichnung'), { target: { value: 'Ops' } })
    fireEvent.change(within(dialog).getByLabelText('E-Mail-Adresse'), {
      target: { value: 'ops@example.de' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Speichern' }))

    await waitFor(() => {
      const post = vi.mocked(api).mock.calls.find(
        ([path, options]) => path === '/monitoring/alert-channels' && options?.method === 'POST',
      )
      expect(post).toBeDefined()
      expect(JSON.parse(String(post?.[1]?.body))).toEqual({
        scope: 'customer',
        channel_type: 'email',
        label: 'Ops',
        email_address: 'ops@example.de',
        webhook_url: null,
        enabled: true,
      })
    })
    expect(await screen.findByText('Ops')).toBeInTheDocument()
  })

  it('sperrt Discord ohne Freigabe und legt mit Freigabe einen Webhook-Kanal an', async () => {
    mockApi((path, method, body) => {
      if (path.startsWith('/monitoring/alert-channels?scope=operator') && method === 'GET') {
        return []
      }
      if (path === '/monitoring/alert-channels' && method === 'POST') {
        return makeChannel({
          id: 4,
          scope: 'operator',
          channel_type: 'discord_webhook',
          label: body.label,
          email_address: null,
          webhook_configured: true,
        })
      }
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    const { unmount } = render(<AlertChannelsSection scope="operator" discordAllowed={false} />)
    await screen.findByText('Noch keine Alarmkanäle')
    fireEvent.click(screen.getByRole('button', { name: /Kanal hinzufügen/ }))
    fireEvent.click(await screen.findByRole('button', { name: 'Kanaltyp' }))
    expect(await screen.findByRole('option', { name: 'Discord-Webhook' })).toBeDisabled()
    unmount()

    render(<AlertChannelsSection scope="operator" discordAllowed />)
    await screen.findByText('Noch keine Alarmkanäle')
    fireEvent.click(screen.getByRole('button', { name: /Kanal hinzufügen/ }))
    fireEvent.click(await screen.findByRole('button', { name: 'Kanaltyp' }))
    const option = await screen.findByRole('option', { name: 'Discord-Webhook' })
    expect(option).not.toBeDisabled()
    fireEvent.click(option)

    const dialog = await screen.findByRole('dialog', { name: 'Alarmkanal hinzufügen' })
    const urlField = within(dialog).getByLabelText('Discord-Webhook-URL')
    fireEvent.change(urlField, {
      target: { value: 'https://discord.com/api/webhooks/123/abc' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Speichern' }))

    await waitFor(() => {
      const post = vi.mocked(api).mock.calls.find(
        ([path, options]) => path === '/monitoring/alert-channels' && options?.method === 'POST',
      )
      expect(JSON.parse(String(post?.[1]?.body))).toMatchObject({
        scope: 'operator',
        channel_type: 'discord_webhook',
        webhook_url: 'https://discord.com/api/webhooks/123/abc',
      })
    })
  })

  it('löscht einen Kanal nach Bestätigung', async () => {
    let channels = [makeChannel()]
    mockApi((path, method) => {
      if (path.startsWith('/monitoring/alert-channels?scope=customer') && method === 'GET') {
        return channels
      }
      if (path === '/monitoring/alert-channels/1' && method === 'DELETE') {
        channels = []
        return undefined
      }
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(<AlertChannelsSection scope="customer" discordAllowed={false} />)

    expect(await screen.findByText('Team')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Löschen/ }))

    await waitFor(() => {
      expect(confirm).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'Alarmkanal löschen?',
          message: expect.stringContaining('Team'),
        }),
      )
      expect(api).toHaveBeenCalledWith('/monitoring/alert-channels/1', { method: 'DELETE' })
    })
    expect(await screen.findByText('Noch keine Alarmkanäle')).toBeInTheDocument()
  })
})

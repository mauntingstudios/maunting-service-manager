import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import i18n from '@/i18n'
import * as passesApi from '@/api/passes'
import { confirm } from '@/stores/confirmStore'
import { PassWebhooksTab } from './PassWebhooksTab'

vi.mock('@/stores/confirmStore', () => ({
  confirm: vi.fn().mockResolvedValue(true),
}))

vi.mock('@/api/passes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/passes')>()
  return {
    ...actual,
    listPassWebhooksAdmin: vi.fn(),
    createPassWebhookAdmin: vi.fn(),
    updatePassWebhookAdmin: vi.fn(),
    rotatePassWebhookSecretAdmin: vi.fn(),
    testPassWebhookAdmin: vi.fn(),
    listPassWebhookDeliveriesAdmin: vi.fn(),
    deletePassWebhookAdmin: vi.fn(),
  }
})

const SAMPLE_ENDPOINT: passesApi.PassWebhookEndpointResponse = {
  id: 3,
  name: 'Community Bot',
  url: 'https://bot.example.com/hooks/pass',
  secret_hint: '...ABCD',
  events: ['pass.tier_claimed', 'pass.level_up'],
  pass_id: null,
  pass_title: null,
  active: true,
  created_at: '2026-12-01T10:00:00Z',
  updated_at: '2026-12-01T10:00:00Z',
}

describe('PassWebhooksTab', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(passesApi.listPassWebhooksAdmin).mockResolvedValue([SAMPLE_ENDPOINT])
    vi.mocked(passesApi.createPassWebhookAdmin).mockResolvedValue({
      ...SAMPLE_ENDPOINT,
      id: 4,
      name: 'Reward Relay',
      url: 'https://relay.example.com/hook',
      secret_hint: '...WXYZ',
      secret: 'whsec_once_created_secret_value',
    })
    vi.mocked(passesApi.updatePassWebhookAdmin).mockResolvedValue({
      ...SAMPLE_ENDPOINT,
      active: false,
    })
    vi.mocked(passesApi.rotatePassWebhookSecretAdmin).mockResolvedValue({
      endpoint_id: 3,
      secret_hint: '...NEW9',
      secret: 'whsec_once_rotated_secret_value',
    })
    vi.mocked(passesApi.testPassWebhookAdmin).mockResolvedValue({
      id: 88,
      endpoint_id: 3,
      event_type: 'pass.test',
      payload_hash: 'a'.repeat(64),
      status: 'delivered',
      attempt: 1,
      last_http_status: 200,
      last_error: null,
      correlation_id: 'corr-88',
      created_at: '2026-12-01T10:05:00Z',
      delivered_at: '2026-12-01T10:05:01Z',
    })
    vi.mocked(passesApi.listPassWebhookDeliveriesAdmin).mockResolvedValue([
      {
        id: 88,
        endpoint_id: 3,
        event_type: 'pass.test',
        payload_hash: 'a'.repeat(64),
        status: 'delivered',
        attempt: 1,
        last_http_status: 200,
        last_error: null,
        correlation_id: 'corr-88',
        created_at: '2026-12-01T10:05:00Z',
        delivered_at: '2026-12-01T10:05:01Z',
      },
    ])
    vi.mocked(passesApi.deletePassWebhookAdmin).mockResolvedValue(undefined)
  })

  it('zeigt Einmal-Secret beim Erstellen/Rotieren, schaltet Status und sendet Test-Webhook', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.assign(navigator, { clipboard: { writeText } })

    const { container } = render(
      <MemoryRouter>
        <PassWebhooksTab passes={[]} />
      </MemoryRouter>,
    )

    expect(await screen.findByText('Community Bot')).toBeInTheDocument()
    expect(screen.getByText('...ABCD')).toBeInTheDocument()
    expect(container.querySelector('select')).toBeNull()
    expect(container.querySelector('input[type="file"]')).toBeNull()
    expect(container.querySelector('[title]')).toBeNull()

    // Inline Switch
    const toggle = screen.getByRole('switch', {
      name: i18n.t('passes.webhooks.toggleActive', { name: 'Community Bot' }),
    })
    fireEvent.click(toggle)
    await waitFor(() =>
      expect(passesApi.updatePassWebhookAdmin).toHaveBeenCalledWith(3, { active: false }),
    )

    // Neuen Webhook erstellen -> Einmal-Secret wird gezeigt & kopierbar.
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.webhooks.create') }))
    fireEvent.change(await screen.findByLabelText(i18n.t('passes.webhooks.fields.name')), {
      target: { value: 'Reward Relay' },
    })
    fireEvent.change(screen.getByLabelText(i18n.t('passes.webhooks.fields.url')), {
      target: { value: 'https://relay.example.com/hook' },
    })
    fireEvent.click(screen.getByRole('button', { name: i18n.t('common.save') }))

    const secretBox = await screen.findByTestId('webhook-secret-once')
    expect(secretBox).toHaveTextContent('whsec_once_created_secret_value')
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.webhooks.copySecret') }))
    expect(writeText).toHaveBeenCalledWith('whsec_once_created_secret_value')

    // Test senden & Zustellungen pruefen.
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.webhooks.sendTest') }))
    await waitFor(() => expect(passesApi.testPassWebhookAdmin).toHaveBeenCalledWith(3))
    expect(await screen.findByTestId('webhook-deliveries-3')).toHaveTextContent(
      i18n.t('passes.webhooks.events.pass.test'),
    )

    // Secret-Rotation
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.webhooks.rotateSecret') }))
    await waitFor(() => expect(confirm).toHaveBeenCalled())
    await waitFor(() => expect(passesApi.rotatePassWebhookSecretAdmin).toHaveBeenCalledWith(3))
    expect(await screen.findByTestId('webhook-secret-once')).toHaveTextContent(
      'whsec_once_rotated_secret_value',
    )
  })
})

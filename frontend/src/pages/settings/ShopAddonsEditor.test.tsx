import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'

vi.mock('@/hooks/useHasPermission', () => ({
  useHasPermission: () => true,
}))

const { createAddonMock, listAddonsMock, listRolesMock } = vi.hoisted(() => ({
  createAddonMock: vi.fn(),
  listAddonsMock: vi.fn(),
  listRolesMock: vi.fn(),
}))

vi.mock('@/api/shop', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/shop')>()
  return {
    ...actual,
    shopAdminApi: {
      listAddons: listAddonsMock,
      createAddon: createAddonMock,
      updateAddon: vi.fn(),
      deleteAddon: vi.fn(),
    },
  }
})

vi.mock('@/api/rbac', () => ({
  rbacApi: {
    listRoles: listRolesMock,
  },
}))

vi.mock('@/api/client', () => ({
  api: vi.fn(async (path: string) => {
    if (path === '/settings/tresor-speicher') {
      return [{ role_id: 12, role_name: 'Supporter Plus', quota_bytes: 50 * 1024 * 1024 * 1024 }]
    }
    if (path === '/ai/settings/role-limits') {
      return [
        {
          role_id: 12,
          role_name: 'Supporter Plus',
          configured: true,
          daily_token_limit: null,
          weekly_token_limit: null,
          monthly_token_limit: 250000,
          monthly_realtime_minutes_limit: null,
          monthly_dictation_minutes_limit: null,
          allow_all_models: true,
          model_access: [],
        },
      ]
    }
    return []
  }),
}))

import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { ShopAddonsEditor } from './ShopAddonsEditor'

describe('ShopAddonsEditor', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    usePublicSettingsStore.setState({ passes_enabled: false })
    listAddonsMock.mockResolvedValue([
      {
        id: 4,
        slug: 'ai-pro',
        name: 'KI Pro Paket',
        description: 'Mehr KI-Budget im Monat',
        category: 'role',
        price_cents: 999,
        currency: 'EUR',
        billing_interval: 'month',
        tax_rate_percent: 19,
        extra_slots: null,
        extra_storage_mb: null,
        extra_backups: null,
        extra_ai_tokens: null,
        role_id: 12,
        role_benefits: {
          role_name: 'Supporter Plus',
          vault_quota_bytes: 50 * 1024 * 1024 * 1024,
          ai_daily_tokens: null,
          ai_weekly_tokens: null,
          ai_monthly_tokens: 250000,
          ai_realtime_minutes: null,
          ai_dictation_minutes: null,
          ai_model_count: 0,
        },
        active: true,
        sort_order: 1,
        created_at: '2026-11-21T00:00:00+00:00',
        updated_at: '2026-11-21T00:00:00+00:00',
      },
    ])
    listRolesMock.mockResolvedValue([
      {
        id: 1,
        name: 'System Admin',
        description: null,
        is_system: true,
        permissions: ['*'],
        created_at: '2026-11-21T00:00:00+00:00',
      },
      {
        id: 12,
        name: 'Supporter Plus',
        description: null,
        is_system: false,
        permissions: ['servers.view'],
        created_at: '2026-11-21T00:00:00+00:00',
      },
    ])
    createAddonMock.mockResolvedValue({})
  })

  it('listet rollenbasierte Add-ons mit Tresor/KI-Vorschau und legt neues Rollen-Paket an', async () => {
    render(<ShopAddonsEditor />)
    expect(await screen.findByText('KI Pro Paket')).toBeInTheDocument()
    expect(screen.getByText(/9,99/)).toBeInTheDocument()
    expect(screen.getByText(/50 GB Tresorspeicher inklusive/)).toBeInTheDocument()
    expect(screen.getByText(/250\.000 KI-Tokens im Monat/)).toBeInTheDocument()
    expect(screen.getByText('Supporter Plus')).toBeInTheDocument()

    fireEvent.click(
      screen.getByRole('button', { name: i18n.t('settings.shop.addons.neu') }),
    )
    expect(await screen.findByRole('dialog')).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText(i18n.t('settings.shop.addons.name')), {
      target: { value: 'KI Starter' },
    })
    fireEvent.click(
      screen.getByRole('button', { name: i18n.t('settings.shop.addons.speichern') }),
    )

    await waitFor(() => {
      expect(createAddonMock).toHaveBeenCalledWith(
        expect.objectContaining({
          name: 'KI Starter',
          slug: 'ki-starter',
          category: 'role',
          role_id: 12,
        }),
      )
    })
  })

  it('legt Extra-Slots nur servergebunden an und bietet keinen Konto-Umfang an', async () => {
    render(<ShopAddonsEditor />)
    fireEvent.click(
      screen.getByRole('button', { name: i18n.t('settings.shop.addons.neu') }),
    )
    const dialog = await screen.findByRole('dialog')

    fireEvent.click(
      within(dialog).getByRole('button', {
        name: i18n.t('settings.shop.addons.kategorie'),
      }),
    )
    fireEvent.click(
      await screen.findByRole('option', {
        name: i18n.t('settings.shop.addons.katSlots'),
      }),
    )

    expect(
      within(dialog).queryByText(i18n.t('settings.shop.addons.umfangKonto')),
    ).toBeNull()
    expect(
      within(dialog).getByText(i18n.t('settings.shop.addons.umfangServer')),
    ).toBeInTheDocument()
    expect(
      within(dialog).queryByRole('button', {
        name: i18n.t('settings.shop.addons.rolle'),
      }),
    ).toBeNull()

    fireEvent.change(within(dialog).getByLabelText(i18n.t('settings.shop.addons.name')), {
      target: { value: 'Extra Slots' },
    })
    fireEvent.change(
      within(dialog).getByLabelText(i18n.t('settings.shop.addons.extraSlots')),
      { target: { value: '5' } },
    )
    fireEvent.click(
      within(dialog).getByRole('button', {
        name: i18n.t('settings.shop.addons.speichern'),
      }),
    )

    await waitFor(() => {
      expect(createAddonMock).toHaveBeenCalledWith(
        expect.objectContaining({
          slug: 'extra-slots',
          category: 'slots',
          scope: 'server',
          role_id: null,
          extra_slots: 5,
        }),
      )
    })
  })

  it('erklaert bei aktivem Pass, dass Rollen nur Rechte vergeben', async () => {
    usePublicSettingsStore.setState({ passes_enabled: true })
    render(<ShopAddonsEditor />)
    fireEvent.click(
      await screen.findByRole('button', { name: i18n.t('settings.shop.addons.neu') }),
    )
    const dialog = await screen.findByRole('dialog')

    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('settings.shop.addons.rolle') }))
    fireEvent.click(await screen.findByRole('option', { name: /Supporter Plus/ }))

    expect(
      await within(dialog).findByText(i18n.t('settings.shop.addons.rollenKontingentTitel')),
    ).toBeInTheDocument()
    expect(
      within(dialog).getByText(i18n.t('settings.shop.addons.rollenKontingentHinweis')),
    ).toBeInTheDocument()
  })

  it('bietet bei neuen Add-ons keine Legacy-Kategorie storage mehr an', async () => {
    render(<ShopAddonsEditor />)
    fireEvent.click(
      await screen.findByRole('button', { name: i18n.t('settings.shop.addons.neu') }),
    )
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(
      within(dialog).getByRole('button', { name: i18n.t('settings.shop.addons.kategorie') }),
    )

    const optionen = await screen.findAllByRole('option')
    expect(
      optionen.some((option) => option.textContent === i18n.t('settings.shop.addons.katStorage')),
    ).toBe(false)
    expect(
      optionen.some((option) => option.textContent === i18n.t('settings.shop.addons.katVault')),
    ).toBe(true)
    expect(
      optionen.some((option) => option.textContent === i18n.t('settings.shop.addons.katMonitoring')),
    ).toBe(true)
  })

  it('legt ein Monitoring-Add-on mit Konto-Umfang und Extra-Servern/Endpunkten an', async () => {
    render(<ShopAddonsEditor />)
    fireEvent.click(
      await screen.findByRole('button', { name: i18n.t('settings.shop.addons.neu') }),
    )
    const dialog = await screen.findByRole('dialog')
    fireEvent.change(within(dialog).getByLabelText(i18n.t('settings.shop.addons.name')), {
      target: { value: 'Monitoring Plus' },
    })
    fireEvent.click(
      within(dialog).getByRole('button', { name: i18n.t('settings.shop.addons.kategorie') }),
    )
    fireEvent.click(
      await screen.findByRole('option', {
        name: i18n.t('settings.shop.addons.katMonitoring'),
      }),
    )
    // Rolle abwaehlen, damit die Monitoring-Mengen geprueft und gesendet werden
    fireEvent.click(
      within(dialog).getByRole('button', { name: i18n.t('settings.shop.addons.rolle') }),
    )
    fireEvent.click(
      await screen.findByRole('option', {
        name: i18n.t('settings.shop.addons.keineRolle'),
      }),
    )
    fireEvent.change(
      within(dialog).getByLabelText(i18n.t('settings.shop.addons.extraMonitoredServers')),
      { target: { value: '4' } },
    )
    fireEvent.change(
      within(dialog).getByLabelText(i18n.t('settings.shop.addons.extraMonitoringEndpoints')),
      { target: { value: '6' } },
    )
    fireEvent.click(
      within(dialog).getByRole('button', { name: i18n.t('settings.shop.addons.speichern') }),
    )

    await waitFor(() => {
      expect(createAddonMock).toHaveBeenCalledWith(
        expect.objectContaining({
          category: 'monitoring',
          scope: 'account',
          extra_monitored_servers: 4,
          extra_monitoring_endpoints: 6,
        }),
      )
    })
  })

  it('lehnt Monitoring-Add-on ohne Server/Endpunkte ab, auch wenn eine Rolle gewaehlt ist', async () => {
    render(<ShopAddonsEditor />)
    fireEvent.click(
      await screen.findByRole('button', { name: i18n.t('settings.shop.addons.neu') }),
    )
    const dialog = await screen.findByRole('dialog')
    fireEvent.change(within(dialog).getByLabelText(i18n.t('settings.shop.addons.name')), {
      target: { value: 'Monitoring mit Rolle' },
    })
    fireEvent.click(
      within(dialog).getByRole('button', { name: i18n.t('settings.shop.addons.kategorie') }),
    )
    fireEvent.click(
      await screen.findByRole('option', {
        name: i18n.t('settings.shop.addons.katMonitoring'),
      }),
    )
    // Standardrolle ("Supporter Plus") bleibt gesetzt, beide Monitoring-Felder bleiben leer
    fireEvent.click(
      within(dialog).getByRole('button', { name: i18n.t('settings.shop.addons.speichern') }),
    )

    expect(createAddonMock).not.toHaveBeenCalled()
  })

  it('meldet bestehende Add-ons mit falschem Umfang, ohne sie zu loeschen', async () => {
    listAddonsMock.mockResolvedValue([
      {
        id: 8,
        slug: 'slots-konto',
        name: 'Alte Extra-Slots',
        description: null,
        category: 'slots',
        price_cents: 299,
        currency: 'EUR',
        billing_interval: 'month',
        tax_rate_percent: 19,
        extra_slots: 5,
        extra_storage_mb: null,
        extra_backups: null,
        extra_ai_tokens: null,
        extra_vault_mb: null,
        ai_period: 'month',
        scope: 'account',
        role_id: null,
        role_benefits: null,
        active: true,
        sort_order: 0,
        created_at: '2026-11-21T00:00:00+00:00',
        updated_at: '2026-11-21T00:00:00+00:00',
      },
    ])
    render(<ShopAddonsEditor />)

    expect(await screen.findByText('Alte Extra-Slots')).toBeInTheDocument()
    expect(
      screen.getByText(i18n.t('settings.shop.addons.umfangFalsch')),
    ).toBeInTheDocument()
  })
})

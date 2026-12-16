import { render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'

vi.mock('@/hooks/useHasPermission', () => ({
  useHasPermission: () => true,
}))

const { listLegacyAddonsMock, updateAddonMock } = vi.hoisted(() => ({
  listLegacyAddonsMock: vi.fn(),
  updateAddonMock: vi.fn(),
}))

vi.mock('@/api/shop', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/shop')>()
  return {
    ...actual,
    shopAdminApi: {
      listLegacyAddons: listLegacyAddonsMock,
      updateAddon: updateAddonMock,
    },
  }
})

import { ShopLegacyAddons } from './ShopLegacyAddons'

describe('ShopLegacyAddons', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    listLegacyAddonsMock.mockResolvedValue([
      {
        id: 9,
        slug: 'alt-speicher',
        name: 'Alter Speicher',
        description: null,
        category: 'storage',
        price_cents: 299,
        currency: 'EUR',
        billing_interval: 'month',
        tax_rate_percent: 19,
        extra_slots: null,
        extra_storage_mb: 2048,
        extra_backups: null,
        extra_ai_tokens: null,
        extra_vault_mb: null,
        ai_period: 'month',
        scope: null,
        role_id: null,
        active: true,
        sort_order: 0,
        created_at: '2026-11-21T00:00:00+00:00',
        updated_at: '2026-11-21T00:00:00+00:00',
        buyers: [
          { user_id: 3, username: 'maik', server_id: 7, server_name: 'Survival' },
        ],
      },
    ])
    updateAddonMock.mockResolvedValue({})
  })

  it('zeigt Kunde und Server und speichert Umfang passend zur Kategorie', async () => {
    render(<ShopLegacyAddons />)

    expect(await screen.findByText('Alter Speicher')).toBeInTheDocument()
    expect(screen.getByText(i18n.t('settings.shop.addons.katStorage'))).toBeInTheDocument()
    expect(screen.queryByText('storage')).toBeNull()
    expect(screen.getByText(/maik/)).toBeInTheDocument()
    expect(screen.getByText(/Survival/)).toBeInTheDocument()

    screen
      .getAllByRole('button', { name: i18n.t('settings.shop.addons.legacy.uebernehmen') })
      .forEach((knopf) => knopf.click())

    await waitFor(() => {
      // Die Platte gilt pro Server; `account` lehnt das Backend mit 422 ab.
      expect(updateAddonMock).toHaveBeenCalledWith(9, {
        category: 'disk',
        scope: 'server',
      })
    })
  })
})

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import * as passesApi from '@/api/passes'
import type { PassDetailResponse } from '@/api/passes'
import { shopStripeApi } from '@/api/shop'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { PassSettingsTab } from './PassSettingsTab'

vi.mock('@/api/passes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/passes')>()
  return {
    ...actual,
    listPassesAdmin: vi.fn(),
    createPassAdmin: vi.fn(),
    updatePassAdmin: vi.fn(),
    deletePassAdmin: vi.fn(),
    searchPassUsersAdmin: vi.fn(),
    listUserRewardsAdmin: vi.fn(),
    grantPaidPassAdmin: vi.fn(),
    revokeRewardAdmin: vi.fn(),
  }
})

vi.mock('@/api/shop', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/shop')>()
  return {
    ...actual,
    shopStripeApi: {
      status: vi.fn(),
      setKeys: vi.fn(),
    },
  }
})

function makeDraftPass(overrides: Partial<PassDetailResponse> = {}): PassDetailResponse {
  return {
    id: 1,
    slug: 'season-1',
    title: 'Season 1 Pass',
    season_name: 'Season 1',
    chapter_name: null,
    token_name: 'Pass-Token',
    description: null,
    status: 'draft',
    starts_at: null,
    ends_at: null,
    paid_price_cents: 999,
    level_price_cents: 199,
    currency: 'EUR',
    max_level: 20,
    xp_per_level: 100,
    daily_checkin_xp: 25,
    streak_bonus_xp: 50,
    instant_perks: null,
    is_featured: false,
    is_currently_open: false,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    progress: {
      xp: 0,
      level: 0,
      has_paid: false,
      paid_source: null,
      gifted_by_user_id: null,
      last_checkin_date: null,
      checkin_streak: 0,
      checked_in_today: false,
    },
    tiers: [],
    quests: [],
    ...overrides,
  }
}

describe('PassSettingsTab', () => {
  beforeAll(async () => {
    await i18n.changeLanguage('de')
  })

  beforeEach(() => {
    vi.clearAllMocks()
    usePublicSettingsStore.setState({ ...DEFAULT_PUBLIC_SETTINGS, passes_enabled: true })
    usePermissionsStore.setState({
      isLoading: false,
      error: null,
      me: {
        is_owner: false,
        role_id: null,
        role_name: null,
        global_keys: ['passes.manage', 'panel.settings.write'],
        server_keys: {},
      },
    })
    vi.mocked(shopStripeApi.status).mockResolvedValue({ configured: true, mode: 'live', webhook_configured: true })
    vi.mocked(passesApi.listPassesAdmin).mockResolvedValue([makeDraftPass()])
    vi.mocked(passesApi.searchPassUsersAdmin).mockResolvedValue([
      { id: 42, username: 'kian_m', display_name: 'Kian' },
    ])
    vi.mocked(passesApi.listUserRewardsAdmin).mockResolvedValue([
      {
        id: 501,
        user_id: 42,
        pass_id: 1,
        pass_tier_id: 10,
        season_name: 'Season 1',
        pass_title: 'Season 1 Pass',
        reward_type: 'coupon',
        reward_label: '10% Shop-Gutschein',
        reward_value: null,
        granted_at: '2026-12-05T12:00:00Z',
        revoked_at: null,
        revoked_by: null,
        revoked_reason: null,
        status: 'active',
        coupon_id: 77,
        coupon_code: 'PASS-1',
        coupon_active: true,
        coupon_redeemed: false,
      },
    ])
  })

  it('verwaltet Pässe in Panel-Einstellungen mit DateTimePicker, Auto-Slug und Benutzernamen (ohne IDs)', async () => {
    const onOpenShopSetup = vi.fn()
    vi.mocked(passesApi.updatePassAdmin).mockResolvedValue(makeDraftPass({ status: 'active' }))
    vi.mocked(passesApi.grantPaidPassAdmin).mockResolvedValue({
      xp: 0,
      level: 0,
      has_paid: true,
      paid_source: 'admin',
      gifted_by_user_id: null,
      last_checkin_date: null,
      checkin_streak: 0,
      checked_in_today: false,
    })
    vi.mocked(passesApi.revokeRewardAdmin).mockResolvedValue({
      id: 501,
      user_id: 42,
      season_name: 'Season 1',
      pass_title: 'Season 1 Pass',
      reward_type: 'coupon',
      reward_label: '10% Shop-Gutschein',
      granted_at: '2026-12-05T12:00:00Z',
      revoked_reason: 'Missbrauch',
      status: 'revoked',
    })

    const { container } = render(<PassSettingsTab onOpenShopSetup={onOpenShopSetup} />)

    // Stripe-Status & Shop-Link in Übersicht sichtbar
    expect(await screen.findByText(i18n.t('settings.shop.stripe.konfiguriert'))).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.admin.openShopPaymentSettings') }))
    expect(onOpenShopSetup).toHaveBeenCalled()

    // Keine User-ID oder Reward-ID Felder
    expect(screen.queryByText(/Benutzer-ID/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/Belohnungs-ID/i)).not.toBeInTheDocument()

    // Pass mit 1 Klick starten
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.admin.activatePass') }))
    await waitFor(() =>
      expect(passesApi.updatePassAdmin).toHaveBeenCalledWith(1, { status: 'active', notify_users: true }),
    )

    // Dialog nutzt Design-DNA DateTimePicker statt nativem datetime-local + 3 Fieldsets
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.admin.createPass') }))
    const dialog = await screen.findByRole('dialog')
    expect(dialog.querySelectorAll('input[type="datetime-local"]')).toHaveLength(0)
    expect(within(dialog).getByTestId('pass-starts-at-picker')).toBeInTheDocument()
    expect(within(dialog).getByTestId('pass-ends-at-picker')).toBeInTheDocument()

    // Auto-Slug im Hintergrund (kein technisches Slug-Feld mehr sichtbar)
    vi.mocked(passesApi.createPassAdmin).mockResolvedValue(
      makeDraftPass({ id: 2, slug: 'winter-saison-2026', title: 'Winter Saison 2026' }),
    )
    expect(within(dialog).queryByLabelText(i18n.t('passes.admin.fields.slug'))).toBeNull()
    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.admin.fields.title')), {
      target: { value: 'Winter Saison 2026' },
    })
    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.admin.fields.seasonName')), {
      target: { value: 'Winter 2026' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('common.save') }))
    await waitFor(() =>
      expect(passesApi.createPassAdmin).toHaveBeenCalledWith(
        expect.objectContaining({ slug: 'winter-saison-2026', title: 'Winter Saison 2026' }),
      ),
    )

    // Auf Sub-Tab "Benutzer" wechseln: 1 Benutzername-Auswahl steuert Grant & Reward-Widerruf
    fireEvent.click(screen.getByRole('tab', { name: i18n.t('passes.admin.subtabs.users') }))
    const userDropdown = screen.getByRole('button', { name: i18n.t('passes.admin.grantUsername') })
    fireEvent.click(userDropdown)
    fireEvent.click(await screen.findByRole('option', { name: 'Kian (@kian_m)' }))

    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.admin.grantSubmit') }))
    await waitFor(() => expect(passesApi.grantPaidPassAdmin).toHaveBeenCalledWith(1, 'kian_m'))

    expect(await screen.findByText('10% Shop-Gutschein')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.admin.revokeAction') }))
    const submitRevoke = screen.getByRole('button', { name: i18n.t('passes.admin.revokeSubmit') })
    expect(submitRevoke).toBeDisabled()
    fireEvent.change(screen.getByLabelText(i18n.t('passes.admin.revokeReason')), {
      target: { value: 'Missbrauch' },
    })
    fireEvent.click(submitRevoke)
    await waitFor(() => expect(passesApi.revokeRewardAdmin).toHaveBeenCalledWith(501, 'Missbrauch'))

    expect(container.querySelectorAll('select')).toHaveLength(0)
  })
})

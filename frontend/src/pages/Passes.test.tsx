import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import * as passesApi from '@/api/passes'
import type { PassCollectionResponse, PassDetailResponse, PassesOverviewResponse } from '@/api/passes'
import { useAuthStore } from '@/stores/authStore'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { usePassSummaryStore } from '@/stores/passSummaryStore'
import { Passes } from './Passes'

vi.mock('@/api/passes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/passes')>()
  return {
    ...actual,
    getPassesOverview: vi.fn(),
    getPassCollection: vi.fn(),
    checkinPass: vi.fn(),
    claimPassTier: vi.fn(),
    claimAllPassTiers: vi.fn(),
    checkoutPass: vi.fn(),
    listPassesAdmin: vi.fn(),
    createPassAdmin: vi.fn(),
    updatePassAdmin: vi.fn(),
    deletePassAdmin: vi.fn(),
    createTierAdmin: vi.fn(),
    updateTierAdmin: vi.fn(),
    deleteTierAdmin: vi.fn(),
    createQuestAdmin: vi.fn(),
    updateQuestAdmin: vi.fn(),
    deleteQuestAdmin: vi.fn(),
    grantPaidPassAdmin: vi.fn(),
    revokeRewardAdmin: vi.fn(),
  }
})

function makePass(overrides: Partial<PassDetailResponse> = {}): PassDetailResponse {
  return {
    id: 1,
    slug: 'season-1',
    title: 'Season 1 Pass',
    season_name: 'Season 1',
    chapter_name: 'Kapitel 1',
    token_name: 'Stern-Token',
    description: 'Saisonale Belohnungen und Aufgaben',
    status: 'active',
    starts_at: '2026-12-01T00:00:00Z',
    ends_at: '2027-01-15T00:00:00Z',
    paid_price_cents: 999,
    level_price_cents: 199,
    currency: 'EUR',
    max_level: 10,
    xp_per_level: 100,
    daily_checkin_xp: 25,
    streak_bonus_xp: 50,
    instant_perks: { vault_quota_mb: 512, ai_quota_mb: 256, xp_multiplier: 1.5 },
    is_featured: true,
    is_currently_open: true,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    progress: {
      xp: 150,
      level: 1,
      has_paid: false,
      paid_source: null,
      gifted_by_user_id: null,
      last_checkin_date: null,
      checkin_streak: 3,
      checked_in_today: false,
    },
    tiers: [
      {
        id: 10,
        pass_id: 1,
        level: 1,
        track: 'free',
        reward_type: 'badge',
        reward_label: 'Gründer-Abzeichen',
        reward_value: '{"badge_key":"founder"}',
        icon_name: 'award',
        claimed: false,
        revoked: false,
        claimable: true,
      },
      {
        id: 11,
        pass_id: 1,
        level: 1,
        track: 'paid',
        reward_type: 'vault_quota_mb',
        reward_label: '+500 MB Tresor',
        reward_value: '{"amount_mb":500}',
        icon_name: 'lock',
        claimed: false,
        revoked: false,
        claimable: false,
      },
      {
        id: 12,
        pass_id: 1,
        level: 2,
        track: 'free',
        reward_type: 'coupon',
        reward_label: '10% Shop-Gutschein',
        reward_value: '{"discount_type":"percent","discount_value":10}',
        icon_name: null,
        claimed: false,
        revoked: false,
        claimable: false,
      },
    ],
    quests: [
      {
        id: 100,
        pass_id: 1,
        title: 'Täglicher Check-in',
        quest_type: 'daily_checkin',
        required_module: null,
        xp_reward: 50,
        max_completions_per_period: 1,
        period: 'daily',
        active: true,
        completion_count: 0,
        completed: false,
        period_key: '2026-12-12',
      },
    ],
    ...overrides,
  }
}

function makeOverview(passes: PassDetailResponse[] = [makePass()]): PassesOverviewResponse {
  return {
    default_pass_name: 'Maunting Pass',
    account_level: {
      account_level: 4,
      earned_points: 350,
      current_level_points: 50,
      next_level_points: 100,
    },
    active_modules: { vault: true, docs: true, social: true, shop: true, ai: true, server: true },
    passes,
  }
}

function makeCollection(): PassCollectionResponse {
  return {
    member_since_season: 'Season 1',
    completed_passes_count: 2,
    total_vault_bonus_mb: 1024,
    total_ai_bonus_mb: 512,
    account_level: {
      account_level: 4,
      earned_points: 350,
      current_level_points: 50,
      next_level_points: 100,
    },
    rewards: [
      {
        id: 501,
        user_id: 1,
        pass_id: 1,
        pass_tier_id: 10,
        season_name: 'Season 1',
        pass_title: 'Season 1 Pass',
        reward_type: 'coupon',
        reward_label: '10% Rabatt',
        reward_value: null,
        granted_at: '2026-12-05T12:00:00Z',
        revoked_at: null,
        revoked_by: null,
        revoked_reason: null,
        status: 'active',
        coupon_id: 77,
        coupon_code: 'PASS-1-2-ABCD',
        coupon_active: true,
        coupon_redeemed: false,
      },
      {
        id: 502,
        user_id: 1,
        pass_id: 1,
        pass_tier_id: 11,
        season_name: 'Season 1',
        pass_title: 'Season 1 Pass',
        reward_type: 'badge',
        reward_label: 'Entzogenes Abzeichen',
        reward_value: null,
        granted_at: '2026-12-04T12:00:00Z',
        revoked_at: '2026-12-06T12:00:00Z',
        revoked_by: 9,
        revoked_reason: 'Rückbuchung wegen Storno',
        status: 'revoked',
      },
    ],
  }
}

function setPermissions(keys: string[], isOwner = false) {
  usePermissionsStore.setState({
    isLoading: false,
    error: null,
    me: {
      is_owner: isOwner,
      role_id: null,
      role_name: null,
      global_keys: keys,
      server_keys: {},
    },
  })
}

function renderPasses() {
  return render(
    <MemoryRouter initialEntries={['/passes']}>
      <Passes />
    </MemoryRouter>,
  )
}

describe('Passes', () => {
  beforeAll(async () => {
    await i18n.changeLanguage('de')
  })

  beforeEach(() => {
    vi.clearAllMocks()
    usePassSummaryStore.getState().reset()
    usePublicSettingsStore.setState({
      ...DEFAULT_PUBLIC_SETTINGS,
      passes_enabled: true,
      default_pass_name: 'Maunting Pass',
    })
    useAuthStore.setState({
      user: { id: 1, username: 'alice', email: 'alice@example.invalid', is_owner: false } as never,
      isAuthenticated: true,
      isLoading: false,
    })
    setPermissions(['passes.use'])
    vi.mocked(passesApi.getPassesOverview).mockResolvedValue(makeOverview())
    vi.mocked(passesApi.getPassCollection).mockResolvedValue(makeCollection())
    vi.mocked(passesApi.listPassesAdmin).mockResolvedValue([makePass()])
  })

  it('rendert Hero, Konto-Level, XP-Fortschritt, Sofort-Vorteile und Stufen-Leiste ohne natives title oder select', async () => {
    const { container } = renderPasses()

    expect(await screen.findByRole('heading', { name: 'Season 1 Pass' })).toBeInTheDocument()
    expect(screen.getByText('Season 1')).toBeInTheDocument()
    expect(screen.getByText('Kapitel 1')).toBeInTheDocument()
    expect(screen.getByText('+512 MB Tresor')).toBeInTheDocument()
    expect(screen.getByText('+256 MB KI-Speicher')).toBeInTheDocument()
    expect(screen.getByText('1.5× XP')).toBeInTheDocument()
    expect(screen.getByText('Gründer-Abzeichen')).toBeInTheDocument()
    expect(screen.getByText('+500 MB Tresor')).toBeInTheDocument()
    expect(usePassSummaryStore.getState().activePassTitle).toBe('Season 1 Pass')
    expect(container.querySelectorAll('select')).toHaveLength(0)
    expect(container.querySelectorAll('[title]')).toHaveLength(0)
  })

  it('zeigt ruhigen Zustand und ruft keine API auf, wenn passes_enabled false ist (Negativtest)', async () => {
    usePublicSettingsStore.setState({ ...DEFAULT_PUBLIC_SETTINGS, passes_enabled: false })
    renderPasses()

    expect(await screen.findByText(i18n.t('passes.emptyTitle'))).toBeInTheDocument()
    expect(passesApi.getPassesOverview).not.toHaveBeenCalled()
  })

  it('fuehrt Tages-Check-in und 1-Klick-Claim sowie Alle-einsammeln aus', async () => {
    vi.mocked(passesApi.checkinPass).mockResolvedValue({
      pass_id: 1,
      xp_gained: 75,
      streak_bonus_applied: true,
      leveled_up: true,
      progress: {
        xp: 225,
        level: 2,
        has_paid: false,
        checkin_streak: 7,
        checked_in_today: true,
      },
    })
    vi.mocked(passesApi.claimPassTier).mockResolvedValue({
      claimed: [],
      progress: makePass().progress,
    })
    vi.mocked(passesApi.claimAllPassTiers).mockResolvedValue({
      claimed: [makeCollection().rewards[0]],
      progress: makePass().progress,
    })

    renderPasses()
    const checkinBtn = await screen.findByRole('button', { name: i18n.t('passes.actions.checkin') })
    fireEvent.click(checkinBtn)
    await waitFor(() => expect(passesApi.checkinPass).toHaveBeenCalledWith(1))

    const tierCard = screen.getByTestId('pass-tier-card-10')
    fireEvent.click(within(tierCard).getByRole('button', { name: i18n.t('passes.actions.claim') }))
    await waitFor(() => expect(passesApi.claimPassTier).toHaveBeenCalledWith(1, 10))

    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.actions.claimAll', { count: 1 }) }))
    await waitFor(() => expect(passesApi.claimAllPassTiers).toHaveBeenCalledWith(1))
  })

  it('deaktiviert Tages-Check-in bei checked_in_today (Negativtest)', async () => {
    const checkedPass = makePass({
      progress: {
        ...makePass().progress,
        checked_in_today: true,
      },
    })
    vi.mocked(passesApi.getPassesOverview).mockResolvedValue(makeOverview([checkedPass]))

    renderPasses()
    const btn = await screen.findByRole('button', { name: i18n.t('passes.actions.checkedInToday') })
    expect(btn).toBeDisabled()
    fireEvent.click(btn)
    expect(passesApi.checkinPass).not.toHaveBeenCalled()
  })

  it('blockt Self-Gifting und ungueltige Stufenanzahl im Checkout-Dialog (Negativtests)', async () => {
    renderPasses()
    await screen.findByRole('heading', { name: 'Season 1 Pass' })

    // 1. Self-Gifting blocken
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.actions.giftPass') }))
    const dialog = await screen.findByRole('dialog')
    const recipientInput = within(dialog).getByLabelText(i18n.t('passes.checkout.recipientLabel'))
    fireEvent.change(recipientInput, { target: { value: 'ALICE' } })

    expect(within(dialog).getByText(i18n.t('passes.checkout.selfGiftBlocked'))).toBeInTheDocument()
    const payBtn = within(dialog).getByRole('button', { name: i18n.t('passes.checkout.submit') })
    expect(payBtn).toBeDisabled()
    fireEvent.click(payBtn)
    expect(passesApi.checkoutPass).not.toHaveBeenCalled()

    // Schliessen
    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('common.cancel') }))

    // 2. Ungueltige Stufenanzahl blocken (current=1, max=10 -> remaining=9; 10 ist ungueltig)
    fireEvent.click(screen.getByRole('button', { name: new RegExp(i18n.t('passes.actions.buyLevels')) }))
    const levelsDialog = await screen.findByRole('dialog')
    const levelsInput = within(levelsDialog).getByLabelText(i18n.t('passes.checkout.levelsCountLabel'))
    fireEvent.change(levelsInput, { target: { value: '10' } })
    expect(within(levelsDialog).getByText(i18n.t('passes.checkout.levelsInvalid', { remaining: 9 }))).toBeInTheDocument()
    expect(within(levelsDialog).getByRole('button', { name: i18n.t('passes.checkout.submit') })).toBeDisabled()

    // 3. Gueltiger Stufenkauf mit Demo-Zahlung
    fireEvent.change(levelsInput, { target: { value: '2' } })
    fireEvent.click(within(levelsDialog).getByRole('switch', { name: i18n.t('passes.checkout.demoPayment') }))
    vi.mocked(passesApi.checkoutPass).mockResolvedValue({
      order_id: 99,
      order_number: 'MSM-2026-000099',
      status: 'paid',
      pass_order_status: 'granted',
      gross_cents: 398,
      currency: 'EUR',
      checkout_url: null,
    })
    fireEvent.click(within(levelsDialog).getByRole('button', { name: i18n.t('passes.checkout.submit') }))
    await waitFor(() =>
      expect(passesApi.checkoutPass).toHaveBeenCalledWith(
        1,
        expect.objectContaining({ kind: 'levels', levels_count: 2, use_demo: true }),
      ),
    )
  })

  it('zeigt Aufgaben und Meine Sammlung inkl. Coupon-Code und widerrufener Belohnung', async () => {
    renderPasses()
    await screen.findByRole('heading', { name: 'Season 1 Pass' })

    fireEvent.click(screen.getByRole('tab', { name: i18n.t('passes.tabs.quests') }))
    expect(await screen.findByText('Täglicher Check-in')).toBeInTheDocument()
    expect(screen.getByText('+50 XP')).toBeInTheDocument()
    expect(screen.getByText('0 / 1')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('tab', { name: i18n.t('passes.tabs.collection') }))
    expect(await screen.findByText('+1024 MB')).toBeInTheDocument()
    expect(screen.getByText('+512 MB')).toBeInTheDocument()
    expect(screen.getByText('PASS-1-2-ABCD')).toBeInTheDocument()
    expect(screen.getByText(i18n.t('passes.collection.revokedBadge'))).toBeInTheDocument()
    expect(
      screen.getByText(i18n.t('passes.collection.revokedReason', { reason: 'Rückbuchung wegen Storno' })),
    ).toBeInTheDocument()
  })

  it('versteckt Verwaltung ohne passes.manage und erzwingt Pflichtgrund beim Widerruf mit passes.manage', async () => {
    const { unmount } = renderPasses()
    await screen.findByRole('heading', { name: 'Season 1 Pass' })
    expect(screen.queryByRole('tab', { name: i18n.t('passes.tabs.admin') })).not.toBeInTheDocument()
    unmount()

    setPermissions(['passes.use', 'passes.manage'])
    vi.mocked(passesApi.revokeRewardAdmin).mockResolvedValue({
      ...makeCollection().rewards[0],
      status: 'revoked',
      revoked_reason: 'Missbrauch',
    })

    const { container } = renderPasses()
    const adminTab = await screen.findByRole('tab', { name: i18n.t('passes.tabs.admin') })
    fireEvent.click(adminTab)

    expect(await screen.findByText(i18n.t('passes.admin.previewHeading'))).toBeInTheDocument()
    const rewardIdInput = screen.getByLabelText(i18n.t('passes.admin.revokeRewardId'))
    const reasonInput = screen.getByLabelText(i18n.t('passes.admin.revokeReason'))
    const revokeBtn = screen.getByRole('button', { name: i18n.t('passes.admin.revokeSubmit') })

    // Negativ: ohne Grund bleibt Button gesperrt
    fireEvent.change(rewardIdInput, { target: { value: '501' } })
    expect(revokeBtn).toBeDisabled()
    expect(passesApi.revokeRewardAdmin).not.toHaveBeenCalled()

    // Mit Pflichtgrund wird entzogen
    fireEvent.change(reasonInput, { target: { value: 'Missbrauch' } })
    expect(revokeBtn).not.toBeDisabled()
    fireEvent.click(revokeBtn)
    await waitFor(() => expect(passesApi.revokeRewardAdmin).toHaveBeenCalledWith(501, 'Missbrauch'))

    expect(container.querySelectorAll('select')).toHaveLength(0)
    expect(container.querySelectorAll('[title]')).toHaveLength(0)
  })
})

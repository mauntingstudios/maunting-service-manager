import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import * as passesApi from '@/api/passes'
import type { PassDetailResponse, PassesOverviewResponse, PassPaymentMode } from '@/api/passes'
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
    checkinPass: vi.fn(),
    claimPassTier: vi.fn(),
    claimAllPassTiers: vi.fn(),
    checkoutPass: vi.fn(),
    completePassQuest: vi.fn(),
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
        reward_label: 'Tresor-Erweiterung',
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
        reward_label: 'Winter-Gutschein',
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
        description: 'Täglicher Bonus im Pass',
        quest_type: 'daily_checkin',
        required_module: null,
        xp_reward: 50,
        target_count: 1,
        max_completions_per_period: 1,
        period: 'daily',
        sort_order: 0,
        active: true,
        current_progress: 0,
        completion_count: 0,
        completed: false,
        period_key: '2026-12-12',
        has_secret_code: false,
        route_hint: '/paesse',
      },
    ],
    ...overrides,
  }
}

function makeOverview(
  passes: PassDetailResponse[] = [makePass()],
  paymentMode: PassPaymentMode = 'demo',
): PassesOverviewResponse {
  return {
    default_pass_name: 'Maunting Pass',
    payment_mode: paymentMode,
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
  })

  it('rendert Stage-Hero, Konto-Level-Pille, Podest-Auswahl und Stufenleiste ohne Admin-Tab oder natives title/select', async () => {
    const { container } = renderPasses()

    expect(await screen.findByRole('heading', { name: 'Season 1 Pass' })).toBeInTheDocument()
    expect(screen.getByText('Lv. 4')).toBeInTheDocument()
    expect(screen.getByText('alice')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Gründer-Abzeichen' })).toBeInTheDocument()
    expect(screen.queryByRole('tab', { name: 'Verwaltung' })).not.toBeInTheDocument()

    // Klick auf andere Belohnungs-Kachel wechselt die Podest-Vorschau rechts
    const secondCard = screen.getByTestId('pass-tier-card-11')
    fireEvent.click(within(secondCard).getByRole('button'))
    expect(screen.getByRole('heading', { name: 'Tresor-Erweiterung' })).toBeInTheDocument()

    expect(container.querySelectorAll('select')).toHaveLength(0)
    expect(container.querySelectorAll('[title]')).toHaveLength(0)
  })

  it('zeigt ruhigen Zustand und ruft keine API auf, wenn passes_enabled false ist (Negativtest)', async () => {
    usePublicSettingsStore.setState({ ...DEFAULT_PUBLIC_SETTINGS, passes_enabled: false })
    renderPasses()

    expect(await screen.findByText(i18n.t('passes.emptyTitle'))).toBeInTheDocument()
    expect(passesApi.getPassesOverview).not.toHaveBeenCalled()
  })

  it('blaettert in der Belohnungsleiste ueber Seiten-Buttons statt Scrollbar', async () => {
    const manyTiers = Array.from({ length: 9 }, (_, i) => ({
      id: 100 + i,
      pass_id: 1,
      level: i + 1,
      track: 'free' as const,
      reward_type: 'badge' as const,
      reward_label: `Stufe-${i + 1}-Reward`,
      reward_value: null,
      icon_name: null,
      claimed: false,
      revoked: false,
      claimable: false,
    }))
    vi.mocked(passesApi.getPassesOverview).mockResolvedValue(makeOverview([makePass({ tiers: manyTiers })]))

    renderPasses()
    expect(await screen.findByRole('status')).toHaveTextContent(
      i18n.t('passes.tiers.pageLabel', { page: 1, total: 2 }),
    )
    expect(screen.getByTestId('pass-tier-card-100')).toBeInTheDocument()
    expect(screen.queryByTestId('pass-tier-card-107')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.tiers.nextPage') }))
    expect(screen.getByRole('status')).toHaveTextContent(
      i18n.t('passes.tiers.pageLabel', { page: 2, total: 2 }),
    )
    expect(screen.getByTestId('pass-tier-card-107')).toBeInTheDocument()
  })

  it('fuehrt Tages-Check-in, 1-Klick-Claim und Alle-einsammeln aus', async () => {
    vi.mocked(passesApi.checkinPass).mockResolvedValue({
      pass_id: 1,
      xp_gained: 75,
      streak_bonus_applied: true,
      leveled_up: true,
      progress: { xp: 225, level: 2, has_paid: false, checkin_streak: 7, checked_in_today: true },
    })
    vi.mocked(passesApi.claimPassTier).mockResolvedValue({ claimed: [], progress: makePass().progress })
    vi.mocked(passesApi.claimAllPassTiers).mockResolvedValue({ claimed: [], progress: makePass().progress })

    renderPasses()
    const checkinBtn = await screen.findByRole('button', {
      name: i18n.t('passes.actions.checkinWithXp', { xp: 25 }),
    })
    fireEvent.click(checkinBtn)
    await waitFor(() => expect(passesApi.checkinPass).toHaveBeenCalledWith(1))

    const tierCard = screen.getByTestId('pass-tier-card-10')
    fireEvent.click(within(tierCard).getByRole('button', { name: i18n.t('passes.actions.claim') }))
    await waitFor(() => expect(passesApi.claimPassTier).toHaveBeenCalledWith(1, 10))

    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.actions.claimAll', { count: 1 }) }))
    await waitFor(() => expect(passesApi.claimAllPassTiers).toHaveBeenCalledWith(1))
  })

  it('enthaelt keinen Demo-Switch im Checkout, blockt unconfigured und Self-Gifting (Negativtests)', async () => {
    vi.mocked(passesApi.getPassesOverview).mockResolvedValue(makeOverview([makePass()], 'unconfigured'))
    renderPasses()
    await screen.findByRole('heading', { name: 'Season 1 Pass' })

    // Bei unconfigured ist Kaufen blockiert und Demo-Switch existiert gar nicht
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.actions.unlockPaid') }))
    const unconfDialog = await screen.findByRole('dialog')
    expect(within(unconfDialog).queryByRole('switch')).toBeNull()
    expect(within(unconfDialog).getByText(i18n.t('passes.checkout.stripeMissingHint'))).toBeInTheDocument()
    expect(within(unconfDialog).getByRole('button', { name: i18n.t('passes.checkout.submit') })).toBeDisabled()
    fireEvent.click(within(unconfDialog).getByRole('button', { name: i18n.t('common.cancel') }))

    // Mit payment_mode='demo' bucht der Dialog direkt ohne manuellen Switch
    vi.mocked(passesApi.getPassesOverview).mockResolvedValue(makeOverview([makePass()], 'demo'))
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.actions.giftPass') }))
    const giftDialog = await screen.findByRole('dialog')
    fireEvent.change(within(giftDialog).getByLabelText(i18n.t('passes.checkout.recipientLabel')), {
      target: { value: 'ALICE' },
    })
    expect(within(giftDialog).getByText(i18n.t('passes.checkout.selfGiftBlocked'))).toBeInTheDocument()
    expect(within(giftDialog).getByRole('button', { name: i18n.t('passes.checkout.submit') })).toBeDisabled()
  })

  it('sendet automatischen Checkout je payment_mode und blockt ungueltige Stufenzahl', async () => {
    renderPasses()
    await screen.findByRole('heading', { name: 'Season 1 Pass' })

    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.actions.buyLevels') }))
    const levelsDialog = await screen.findByRole('dialog')
    const levelsInput = within(levelsDialog).getByLabelText(i18n.t('passes.checkout.levelsCountLabel'))
    fireEvent.change(levelsInput, { target: { value: '10' } })
    expect(within(levelsDialog).getByText(i18n.t('passes.checkout.levelsInvalid', { remaining: 9 }))).toBeInTheDocument()
    expect(within(levelsDialog).getByRole('button', { name: i18n.t('passes.checkout.submit') })).toBeDisabled()

    fireEvent.change(levelsInput, { target: { value: '2' } })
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

  it('zeigt Aufgaben im Aufgaben-Tab', async () => {
    renderPasses()
    await screen.findByRole('heading', { name: 'Season 1 Pass' })

    fireEvent.click(screen.getByRole('tab', { name: i18n.t('passes.tabs.quests') }))
    expect(await screen.findByText('Täglicher Check-in')).toBeInTheDocument()
    expect(screen.getByText('+50 XP')).toBeInTheDocument()
    expect(screen.getByText('0 / 1')).toBeInTheDocument()
  })

  it('sendet Gutschein und Rechnungsanschrift im Pass-Checkout und blockt unvollstaendige Rechnungsdaten', async () => {
    vi.mocked(passesApi.getPassesOverview).mockResolvedValue({
      ...makeOverview([makePass()], 'demo'),
      billing_defaults: {
        buyer_name: 'Erika Beispiel',
        buyer_street: 'Ringstr. 12',
        buyer_postal_code: '50667',
        buyer_city: 'Köln',
        buyer_country: 'DE',
        buyer_email: 'erika@example.test',
      },
    })
    vi.mocked(passesApi.checkoutPass).mockResolvedValue({
      order_id: 105,
      order_number: 'MSM-2026-000105',
      status: 'paid',
      pass_order_status: 'granted',
      gross_cents: 799,
      currency: 'EUR',
      checkout_url: null,
    })

    renderPasses()
    await screen.findByRole('heading', { name: 'Season 1 Pass' })
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.actions.unlockPaid') }))
    const dialog = await screen.findByRole('dialog')

    // Vorbelegte Rechnungsdaten erkennen -> unvollstaendiges Leeren eines Feldes blockt Submit
    const nameInput = within(dialog).getByLabelText(i18n.t('passes.checkout.buyerName'))
    expect(nameInput).toHaveValue('Erika Beispiel')
    fireEvent.change(nameInput, { target: { value: '' } })
    expect(within(dialog).getByText(i18n.t('passes.checkout.billingIncomplete'))).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: i18n.t('passes.checkout.submit') })).toBeDisabled()

    // Wieder ausfuellen + Gutschein angeben -> Checkout uebernimmt beides
    fireEvent.change(nameInput, { target: { value: 'Erika Beispiel' } })
    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.checkout.couponLabel')), {
      target: { value: 'pass20' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('passes.checkout.submit') }))

    await waitFor(() =>
      expect(passesApi.checkoutPass).toHaveBeenCalledWith(
        1,
        expect.objectContaining({
          kind: 'paid_pass',
          coupon_code: 'PASS20',
          buyer_name: 'Erika Beispiel',
          buyer_street: 'Ringstr. 12',
          buyer_postal_code: '50667',
          buyer_city: 'Köln',
          buyer_country: 'DE',
          buyer_email: 'erika@example.test',
        }),
      ),
    )
  })

  it('zeigt Kosmetik-Stufe mit echter Grafik im Podest des Pass-Hero', async () => {
    vi.stubEnv('VITE_API_URL', '')
    useAuthStore.setState({
      user: {
        id: 1,
        username: 'testuser',
        email: 'test@example.de',
        is_owner: false,
        is_active: true,
        email_verified: true,
        two_factor_enabled: false,
        email_notifications: true,
        ai_notifications: true,
        role_id: null,
        avatar_url: '/api/auth/avatar/u.png',
        created_at: '2026-12-01T00:00:00Z',
      },
    })
    vi.mocked(passesApi.getPassesOverview).mockResolvedValue(
      makeOverview([
        makePass({
          tiers: [
            {
              id: 50,
              pass_id: 1,
              level: 1,
              track: 'free',
              reward_type: 'cosmetic',
              reward_label: 'Diamant-Rahmen',
              reward_value: '{"cosmetic_id":8}',
              icon_name: null,
              cosmetic_id: 8,
              cosmetic_kind: 'avatar_frame',
              cosmetic_asset_url: '/api/cosmetics/8/asset',
              claimed: false,
              revoked: false,
              claimable: true,
            },
          ],
        }),
      ]),
    )

    const { container } = renderPasses()
    expect(await screen.findByRole('heading', { name: 'Diamant-Rahmen' })).toBeInTheDocument()
    expect(container.querySelector('img[src="/api/cosmetics/8/asset"]')).toBeInTheDocument()
  })

  it('zeigt interaktive Betreiber-Aufgaben (Link & Codewort) sowie Schritt-Fortschritt und löst sie ein', async () => {
    const base = makePass()
    const passWithCustomQuests = makePass({
      quests: [
        ...base.quests,
        {
          id: 101,
          pass_id: 1,
          title: 'Discord beitreten',
          description: 'Besuche unseren Discord',
          quest_type: 'link_visit',
          required_module: null,
          xp_reward: 50,
          target_count: 1,
          max_completions_per_period: 1,
          period: 'season',
          sort_order: 1,
          active: true,
          current_progress: 0,
          completion_count: 0,
          completed: false,
          period_key: 'season',
          action_url: 'https://discord.example.org/invite',
          action_label: 'Discord öffnen',
          has_secret_code: false,
          route_hint: null,
        },
        {
          id: 102,
          pass_id: 1,
          title: 'Stream-Codewort',
          quest_type: 'secret_code',
          required_module: null,
          xp_reward: 100,
          target_count: 1,
          max_completions_per_period: 1,
          period: 'season',
          sort_order: 2,
          active: true,
          current_progress: 0,
          completion_count: 0,
          completed: false,
          period_key: 'season',
          has_secret_code: true,
          route_hint: null,
        },
        {
          id: 103,
          pass_id: 1,
          title: 'Im Messenger schreiben',
          quest_type: 'social_message',
          required_module: 'social',
          xp_reward: 60,
          target_count: 5,
          max_completions_per_period: 1,
          period: 'daily',
          sort_order: 3,
          active: true,
          current_progress: 2,
          completion_count: 0,
          completed: false,
          period_key: '2026-12-12',
          has_secret_code: false,
          route_hint: '/chat',
        },
      ],
    })
    vi.mocked(passesApi.getPassesOverview).mockResolvedValue(makeOverview([passWithCustomQuests]))
    vi.mocked(passesApi.completePassQuest).mockResolvedValue({
      quest: { ...passWithCustomQuests.quests[2], completion_count: 1, completed: true },
      xp_gained: 100,
      leveled_up: false,
      progress: passWithCustomQuests.progress,
    })

    const openSpy = vi.spyOn(window, 'open').mockImplementation(() => null)
    try {
      renderPasses()
      const questsTab = await screen.findByRole('tab', { name: i18n.t('passes.tabs.quests') })
      fireEvent.click(questsTab)

      expect(await screen.findByText('2 / 5 Schritte')).toBeInTheDocument()
      const linkBtn = screen.getByRole('button', { name: 'Discord öffnen' })
      fireEvent.click(linkBtn)
      expect(openSpy).toHaveBeenCalledWith(
        'https://discord.example.org/invite',
        '_blank',
        'noopener,noreferrer',
      )
      await waitFor(() =>
        expect(passesApi.completePassQuest).toHaveBeenCalledWith(1, 101, undefined),
      )

      const codeInput = screen.getByPlaceholderText(i18n.t('passes.quests.secretCodePlaceholder'))
      fireEvent.change(codeInput, { target: { value: 'WINTER27' } })
      fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.quests.redeemCode') }))
      await waitFor(() =>
        expect(passesApi.completePassQuest).toHaveBeenCalledWith(1, 102, { code: 'WINTER27' }),
      )
    } finally {
      openSpy.mockRestore()
    }
  })
})

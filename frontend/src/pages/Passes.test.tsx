import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import * as passesApi from '@/api/passes'
import type { PassesOverviewResponse, PassPlanDto } from '@/api/passes'
import { useAuthStore } from '@/stores/authStore'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { Passes } from './Passes'

vi.mock('@/api/passes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/passes')>()
  return {
    ...actual,
    getPassesOverview: vi.fn(),
    checkoutPassPlan: vi.fn(),
    cancelMyPassSubscription: vi.fn(),
    reactivateMyPassSubscription: vi.fn(),
  }
})

function makePlan(overrides: Partial<PassPlanDto> = {}): PassPlanDto {
  return {
    id: 1,
    slug: 'free',
    name: 'Free',
    tagline: 'Solide Grundausstattung',
    description: null,
    accent_color: '#64748b',
    badge_label: null,
    sort_order: 0,
    is_default_free: true,
    is_featured: false,
    active: true,
    monthly_price_cents: 0,
    yearly_price_cents: null,
    currency: 'EUR',
    tax_rate_percent: 19,
    ai_five_hour_token_limit: 25_000,
    ai_daily_token_limit: 60_000,
    ai_weekly_token_limit: 200_000,
    ai_monthly_token_limit: 500_000,
    ai_monthly_realtime_minutes_limit: 10,
    ai_monthly_dictation_minutes_limit: 20,
    ai_max_reasoning_effort: 1,
    ai_max_memory_entries: 50,
    ai_max_attachment_storage_mb: 100,
    ai_router_only: false,
    ai_soft_cap_downgrade: true,
    ai_allow_all_models: false,
    vault_quota_mb: 256,
    ai_max_projects: 2,
    ai_project_storage_mb: 128,
    frontend_max_cpu_cores: 1,
    frontend_max_memory_mb: 1024,
    frontend_build_timeout_seconds: 180,
    frontend_max_concurrent_builds: 1,
    frontend_max_previews_per_server: 2,
    max_backups_per_server: 2,
    max_backup_storage_mb: 512,
    auto_backups_enabled: false,
    max_active_lifetime_servers: 1,
    max_teams_owned: 1,
    max_team_members: 3,
    can_use_animated_cosmetics: false,
    can_upload_custom_cosmetics: false,
    max_custom_cosmetics: 0,
    includes_catalog_cosmetics: false,
    profile_badge_text: null,
    subscriber_count: 10,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    ...overrides,
  }
}

function makeOverview(overrides: Partial<PassesOverviewResponse> = {}): PassesOverviewResponse {
  const free = makePlan()
  const pro = makePlan({
    id: 3,
    slug: 'pro',
    name: 'Pro',
    tagline: 'Volle Power',
    accent_color: '#8b5cf6',
    is_default_free: false,
    is_featured: true,
    sort_order: 2,
    monthly_price_cents: 999,
    yearly_price_cents: 9990,
    ai_monthly_token_limit: 5_000_000,
    ai_allow_all_models: true,
    vault_quota_mb: 10240,
    max_backups_per_server: 15,
    auto_backups_enabled: true,
    max_active_lifetime_servers: 8,
    can_upload_custom_cosmetics: true,
    max_custom_cosmetics: 10,
    can_use_animated_cosmetics: true,
    includes_catalog_cosmetics: true,
    profile_badge_text: 'PRO',
  })
  return {
    enabled: true,
    brand_name: 'Maunting Pass',
    is_owner: false,
    active_modules: { vault: true, social: true, docs: true, shop: true },
    current_plan: free,
    subscription: null,
    plans: [free, pro],
    usage: {
      ai_monthly_tokens_used: 120_000,
      ai_monthly_tokens_limit: 500_000,
      vault_used_bytes: 64 * 1024 * 1024,
      vault_quota_bytes: 256 * 1024 * 1024,
      ai_projects_count: 1,
      ai_projects_limit: 2,
      ai_project_used_bytes: 0,
      ai_project_quota_bytes: 128 * 1024 * 1024,
      lifetime_servers_active: 1,
      lifetime_servers_limit: 1,
      custom_cosmetics_count: 0,
      custom_cosmetics_limit: 0,
    },
    payment_mode: 'demo',
    billing_defaults: null,
    ...overrides,
  }
}

describe('Passes Seite (Konto-Abo-Pass)', () => {
  beforeAll(async () => {
    await i18n.changeLanguage('de')
  })

  beforeEach(() => {
    vi.clearAllMocks()
    useAuthStore.setState({
      user: { id: 1, username: 'kian_m', is_owner: false } as never,
    })
    usePublicSettingsStore.setState({
      ...DEFAULT_PUBLIC_SETTINGS,
      passes_enabled: true,
      default_pass_name: 'Maunting Pass',
    })
    usePermissionsStore.setState({
      isLoading: false,
      error: null,
      me: {
        is_owner: false,
        role_id: null,
        role_name: null,
        global_keys: ['passes.use'],
        server_keys: {},
      },
    })
  })

  it('zeigt aktuellen Tarif, Verbrauchs-Balken, Monats-/Jahres-Wechsel und Whitelabel-Namen', async () => {
    usePublicSettingsStore.setState({
      ...DEFAULT_PUBLIC_SETTINGS,
      passes_enabled: true,
      default_pass_name: 'CloudForge Pass',
      branding: { ...DEFAULT_PUBLIC_SETTINGS.branding, custom_name: 'CloudForge' },
    })
    vi.mocked(passesApi.getPassesOverview).mockResolvedValue(
      makeOverview({ brand_name: 'CloudForge Pass' }),
    )

    render(
      <MemoryRouter>
        <Passes />
      </MemoryRouter>,
    )

    expect(await screen.findByRole('heading', { name: 'CloudForge Pass' })).toBeInTheDocument()
    expect(screen.getAllByText('Free').length).toBeGreaterThanOrEqual(1)
    expect(screen.getByRole('heading', { name: 'Pro' })).toBeInTheDocument()
    expect(screen.getByText(/9,99 €|9.99 €/)).toBeInTheDocument()
    expect(
      screen.getByText(i18n.t('passes.interval.saveUpTo', { percent: 17 })),
    ).toBeInTheDocument()

    // Auf jährliche Abrechnung wechseln
    fireEvent.click(screen.getByRole('tab', { name: i18n.t('passes.interval.yearly') }))
    expect(screen.getByText(/99,90 €|99.90 €/)).toBeInTheDocument()
  })

  it('öffnet Checkout-Dialog, lehnt Selbstgeschenk ab und bucht Geschenk per Benutzername', async () => {
    vi.mocked(passesApi.getPassesOverview).mockResolvedValue(makeOverview())
    vi.mocked(passesApi.checkoutPassPlan).mockResolvedValue({
      order_id: 90,
      order_number: 'ORD-PASS-90',
      status: 'paid',
      gross_cents: 999,
      currency: 'EUR',
      checkout_url: null,
    })

    render(
      <MemoryRouter>
        <Passes />
      </MemoryRouter>,
    )

    const chooseBtn = await screen.findByRole('button', { name: i18n.t('passes.choosePlan') })
    fireEvent.click(chooseBtn)

    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('switch', { name: i18n.t('passes.checkout.giftToggle') }))

    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.checkout.recipientLabel')), {
      target: { value: 'kian_m' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('passes.checkout.submit') }))
    expect(within(dialog).getByText(i18n.t('passes.checkout.selfGiftError'))).toBeInTheDocument()
    expect(passesApi.checkoutPassPlan).not.toHaveBeenCalled()

    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.checkout.recipientLabel')), {
      target: { value: 'mara' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('passes.checkout.submit') }))
    await waitFor(() =>
      expect(passesApi.checkoutPassPlan).toHaveBeenCalledWith(
        expect.objectContaining({
          plan_id: 3,
          billing_interval: 'month',
          target_username: 'mara',
        }),
      ),
    )
  })

  it('erlaubt Kündigungs-Rücknahme bei vorgemerkter Kündigung und zeigt Hinweis bei deaktiviertem Modul', async () => {
    const pro = makePlan({ id: 3, slug: 'pro', name: 'Pro', is_default_free: false, monthly_price_cents: 999 })
    vi.mocked(passesApi.getPassesOverview).mockResolvedValue(
      makeOverview({
        current_plan: pro,
        subscription: {
          id: 5,
          plan_id: 3,
          plan_slug: 'pro',
          plan_name: 'Pro',
          status: 'active',
          source: 'stripe',
          billing_interval: 'month',
          started_at: '2026-12-01T00:00:00Z',
          current_period_end: '2027-01-01T00:00:00Z',
          cancel_at_period_end: true,
          can_cancel: false,
          can_reactivate: true,
          admin_note: null,
        },
      }),
    )
    vi.mocked(passesApi.reactivateMyPassSubscription).mockResolvedValue({
      id: 5,
      plan_id: 3,
      plan_slug: 'pro',
      plan_name: 'Pro',
      status: 'active',
      source: 'stripe',
      billing_interval: 'month',
      started_at: '2026-12-01T00:00:00Z',
      current_period_end: '2027-01-01T00:00:00Z',
      cancel_at_period_end: false,
      can_cancel: true,
      can_reactivate: false,
      admin_note: null,
    })

    const { unmount } = render(
      <MemoryRouter>
        <Passes />
      </MemoryRouter>,
    )

    fireEvent.click(
      await screen.findByRole('button', { name: i18n.t('passes.subscription.reactivateButton') }),
    )
    await waitFor(() => expect(passesApi.reactivateMyPassSubscription).toHaveBeenCalled())
    unmount()

    usePublicSettingsStore.setState({
      ...DEFAULT_PUBLIC_SETTINGS,
      passes_enabled: false,
      default_pass_name: 'Maunting Pass',
    })
    render(
      <MemoryRouter>
        <Passes />
      </MemoryRouter>,
    )
    expect(screen.getByText(i18n.t('passes.disabledMessage'))).toBeInTheDocument()
  })

  it('zeigt unbegrenzte Kosmetik-Uploads ohne 0-Hinweis und öffnet Vergleich sowie Verbrauch per details', async () => {
    const base = makeOverview()
    const maxPlan = makePlan({
      id: 4,
      slug: 'max',
      name: 'Max',
      is_default_free: false,
      monthly_price_cents: 1999,
      yearly_price_cents: null,
      ai_max_attachment_storage_mb: 2048,
      can_upload_custom_cosmetics: true,
      max_custom_cosmetics: 0,
      can_use_animated_cosmetics: true,
      includes_catalog_cosmetics: true,
    })
    vi.mocked(passesApi.getPassesOverview).mockResolvedValue({
      ...base,
      plans: [...base.plans, maxPlan],
    })

    render(
      <MemoryRouter>
        <Passes />
      </MemoryRouter>,
    )

    const maxCard = (await screen.findByRole('heading', { name: 'Max' })).closest('article')!
    expect(within(maxCard).getByText(i18n.t('passes.unlimited'))).toBeInTheDocument()
    expect(
      within(maxCard).getByText(i18n.t('passes.highlights.customUploadsLabel')),
    ).toBeInTheDocument()
    expect(screen.queryByText(/0\s*=\s*unbegrenzt/i)).not.toBeInTheDocument()

    const compareSummary = screen.getByText(i18n.t('passes.details.compareSummary'))
    const compareDetails = compareSummary.closest('details') as HTMLDetailsElement
    expect(compareDetails.open).toBe(false)
    fireEvent.click(compareSummary)
    expect(within(compareDetails).getByRole('table')).toBeInTheDocument()
    expect(
      within(compareDetails).getByText(i18n.t('passes.details.rows.aiAttachments')),
    ).toBeInTheDocument()
    expect(within(compareDetails).getAllByText('100 MB').length).toBeGreaterThanOrEqual(1)
    expect(within(compareDetails).getByText('2 GB')).toBeInTheDocument()
  })
})

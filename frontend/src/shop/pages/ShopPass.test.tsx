import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import * as passesApi from '@/api/passes'
import type { PassPlanDto, PassesOverviewResponse, PublicPassesCatalogResponse } from '@/api/passes'
import { ConfirmDialog } from '@/components/app/ConfirmDialog'
import { useAuthStore } from '@/stores/authStore'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { ShopPass } from './ShopPass'

const shopHoisted = vi.hoisted(() => ({
  getPromos: vi.fn(),
}))

vi.mock('@/api/shop', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/shop')>()
  return {
    ...actual,
    shopCatalogApi: {
      ...actual.shopCatalogApi,
      getPromos: shopHoisted.getPromos,
    },
  }
})

vi.mock('@/api/passes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/passes')>()
  return {
    ...actual,
    getPublicPassCatalog: vi.fn(),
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
    tagline: 'Solider Start',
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
    ai_max_attachment_storage_mb: 64,
    ai_router_only: true,
    ai_soft_cap_downgrade: true,
    ai_allow_all_models: true,
    vault_quota_mb: 128,
    ai_max_projects: 2,
    ai_project_storage_mb: 128,
    frontend_max_cpu_cores: 2,
    frontend_max_memory_mb: 2048,
    frontend_build_timeout_seconds: 600,
    frontend_max_concurrent_builds: 1,
    frontend_max_previews_per_server: 2,
    max_backups_per_server: 2,
    max_backup_storage_mb: 5120,
    auto_backups_enabled: false,
    max_active_lifetime_servers: 1,
    max_teams_owned: 2,
    max_team_members: 5,
    can_use_animated_cosmetics: false,
    can_upload_custom_cosmetics: false,
    max_custom_cosmetics: 0,
    includes_catalog_cosmetics: false,
    profile_badge_text: null,
    subscriber_count: 0,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    ...overrides,
  }
}

function makeCatalog(overrides: Partial<PublicPassesCatalogResponse> = {}): PublicPassesCatalogResponse {
  const free = makePlan()
  const pro = makePlan({
    id: 3,
    slug: 'pro',
    name: 'Pro',
    tagline: 'Für aktive Communities',
    badge_label: 'Beliebt',
    is_default_free: false,
    is_featured: true,
    sort_order: 2,
    monthly_price_cents: 999,
    yearly_price_cents: 9990,
    ai_monthly_token_limit: 5_000_000,
    ai_max_attachment_storage_mb: 1024,
    ai_router_only: false,
    vault_quota_mb: 10240,
    max_backups_per_server: 15,
    auto_backups_enabled: true,
    max_active_lifetime_servers: 8,
    can_use_animated_cosmetics: true,
    can_upload_custom_cosmetics: true,
    max_custom_cosmetics: 10,
    includes_catalog_cosmetics: true,
    profile_badge_text: 'PRO',
  })
  return {
    enabled: true,
    brand_name: 'CloudForge Pass',
    active_modules: { ai: true, vault: true, server: true, teams: true },
    plans: [free, pro],
    ...overrides,
  }
}

describe('ShopPass (Öffentliche Pass-Storefront)', () => {
  beforeAll(async () => {
    await i18n.changeLanguage('de')
  })

  beforeEach(() => {
    vi.clearAllMocks()
    shopHoisted.getPromos.mockReset().mockResolvedValue({ banner: null, banners: [], badges: [] })
    useAuthStore.setState({ isAuthenticated: false, user: null })
    usePermissionsStore.setState({ me: null, isLoading: false, error: null })
    usePublicSettingsStore.setState({
      ...DEFAULT_PUBLIC_SETTINGS,
      shop_enabled: true,
      passes_enabled: true,
      default_pass_name: 'CloudForge Pass',
      branding: { ...DEFAULT_PUBLIC_SETTINGS.branding, custom_name: 'CloudForge' },
    })
  })

  it('rendert öffentlichen Whitelabel-Katalog, Explorer-Tabs, FAQ und leitet Gäste zum Login weiter', async () => {
    vi.mocked(passesApi.getPublicPassCatalog).mockResolvedValue(makeCatalog())

    render(
      <MemoryRouter initialEntries={['/pass']}>
        <Routes>
          <Route path="/pass" element={<ShopPass />} />
          <Route path="/login" element={<div>Login-Ziel</div>} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByRole('heading', { name: 'CloudForge Pass' })).toBeInTheDocument()
    expect(passesApi.getPublicPassCatalog).toHaveBeenCalled()

    // Interaktiver Feature-Explorer wechselt sauber auf Tresor
    const vaultTab = screen.getByRole('tab', {
      name: i18n.t('passes.storefront.explorer.vault.tab'),
    })
    fireEvent.click(vaultTab)
    expect(vaultTab).toHaveAttribute('aria-selected', 'true')
    expect(
      screen.getByText(i18n.t('passes.storefront.explorer.vault.title')),
    ).toBeInTheDocument()

    // FAQ lässt sich aufklappen
    const faqSummary = screen.getByText(
      i18n.t('passes.storefront.faq.items.downgrade.q', { brand: 'CloudForge Pass' }),
    )
    fireEvent.click(faqSummary)
    expect(
      screen.getByText(
        i18n.t('passes.storefront.faq.items.downgrade.a', { brand: 'CloudForge Pass' }),
      ),
    ).toBeInTheDocument()

    // Gast klickt auf "Tarif wählen" -> weiter zum Login
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.choosePlan') }))
    expect(await screen.findByText('Login-Ziel')).toBeInTheDocument()
  })

  it('führt angemeldete Nutzer mit Plan, Intervall und Coupon zur Shop-Pass-Kasse und zeigt Pass-Badges', async () => {
    shopHoisted.getPromos.mockResolvedValue({
      banner: null,
      banners: [],
      badges: [
        {
          code: 'PASS20',
          name: 'Pass-Aktion',
          discount_type: 'percent',
          discount_value: 20,
          scope: 'pass',
          target_plan_ids: [],
        },
        {
          code: 'PLANS10',
          name: 'Nur Tarife',
          discount_type: 'percent',
          discount_value: 10,
          scope: 'plans',
          target_plan_ids: [],
        },
      ],
    })
    vi.mocked(passesApi.getPassesOverview).mockResolvedValue({
      enabled: true,
      brand_name: 'CloudForge Pass',
      is_owner: false,
      active_modules: { ai: true, vault: true, server: true },
      current_plan: null,
      subscription: null,
      usage: {
        ai_monthly_tokens_used: 0,
        ai_monthly_tokens_limit: null,
        vault_used_bytes: 0,
        vault_quota_bytes: null,
        ai_projects_count: 0,
        ai_projects_limit: null,
        ai_project_used_bytes: 0,
        ai_project_quota_bytes: null,
        lifetime_servers_active: 0,
        lifetime_servers_limit: null,
        custom_cosmetics_count: 0,
        custom_cosmetics_limit: 0,
      },
      plans: makeCatalog().plans,
      payment_mode: 'demo',
      billing_defaults: null,
    })
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'kunde', is_owner: false } as never,
    })
    usePermissionsStore.setState({
      isLoading: false,
      error: null,
      me: {
        is_owner: false,
        role_id: 3,
        role_name: 'Kunde',
        global_keys: ['passes.use'],
        server_keys: {},
      },
    })

    render(
      <MemoryRouter initialEntries={['/pass?coupon=PASS20']}>
        <Routes>
          <Route path="/pass" element={<ShopPass />} />
          <Route path="/pass/kasse" element={<div>Pass-Kasse-Ziel</div>} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText('20 %')).toBeInTheDocument()
    expect(screen.queryByText('10 %')).not.toBeInTheDocument()
    fireEvent.click(await screen.findByRole('tab', { name: i18n.t('passes.interval.yearly') }))
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.choosePlan') }))
    expect(await screen.findByText('Pass-Kasse-Ziel')).toBeInTheDocument()
  })

  it('blendet Storefront sauber aus, wenn passes_enabled false ist', () => {
    usePublicSettingsStore.setState({
      ...DEFAULT_PUBLIC_SETTINGS,
      shop_enabled: true,
      passes_enabled: false,
    })

    render(
      <MemoryRouter initialEntries={['/pass']}>
        <ShopPass />
      </MemoryRouter>,
    )

    expect(screen.getByText(i18n.t('passes.disabledMessage'))).toBeInTheDocument()
    expect(passesApi.getPublicPassCatalog).not.toHaveBeenCalled()
  })

  it('rendert Dashboard-Tageszeit-Hintergrund, Kontoaktionen und kündigt/reaktiviert in max. 2 Klicks (auch bei shop_enabled: false)', async () => {
    const endDateIso = '2027-01-15T12:00:00Z'
    const formattedEnd = new Date(endDateIso).toLocaleDateString('de')
    const catalog = makeCatalog()
    const proPlan = catalog.plans[1]

    const makeOv = (cancelAtPeriodEnd: boolean): PassesOverviewResponse => ({
      enabled: true,
      brand_name: 'CloudForge Pass',
      is_owner: false,
      active_modules: { ai: true, vault: true, server: true },
      current_plan: proPlan,
      subscription: {
        id: 42,
        plan_id: proPlan.id,
        plan_slug: proPlan.slug,
        plan_name: proPlan.name,
        status: 'active',
        source: 'stripe',
        billing_interval: 'month',
        started_at: '2026-12-15T12:00:00Z',
        current_period_end: endDateIso,
        cancel_at_period_end: cancelAtPeriodEnd,
        can_cancel: !cancelAtPeriodEnd,
        can_reactivate: cancelAtPeriodEnd,
      },
      usage: {
        ai_monthly_tokens_used: 0,
        ai_monthly_tokens_limit: null,
        vault_used_bytes: 0,
        vault_quota_bytes: null,
        ai_projects_count: 0,
        ai_projects_limit: null,
        ai_project_used_bytes: 0,
        ai_project_quota_bytes: null,
        lifetime_servers_active: 0,
        lifetime_servers_limit: null,
        custom_cosmetics_count: 0,
        custom_cosmetics_limit: 10,
      },
      plans: catalog.plans,
      payment_mode: 'stripe',
      billing_defaults: null,
    })

    usePublicSettingsStore.setState({
      ...DEFAULT_PUBLIC_SETTINGS,
      shop_enabled: false,
      passes_enabled: true,
    })
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'admin', is_owner: false } as never,
    })
    usePermissionsStore.setState({
      isLoading: false,
      error: null,
      me: {
        is_owner: false,
        role_id: 2,
        role_name: 'Pass-Admin',
        global_keys: ['passes.use', 'passes.manage'],
        server_keys: {},
      },
    })

    vi.mocked(passesApi.getPassesOverview)
      .mockResolvedValueOnce(makeOv(false))
      .mockResolvedValueOnce(makeOv(true))
      .mockResolvedValueOnce(makeOv(false))
    vi.mocked(passesApi.cancelMyPassSubscription).mockResolvedValue(makeOv(true).subscription!)
    vi.mocked(passesApi.reactivateMyPassSubscription).mockResolvedValue(makeOv(false).subscription!)

    const { container } = render(
      <MemoryRouter initialEntries={['/pass']}>
        <ShopPass />
        <ConfirmDialog />
      </MemoryRouter>,
    )

    expect(await screen.findByRole('heading', { name: 'CloudForge Pass' })).toBeInTheDocument()
    // Hintergrund nutzt das dynamische Tageszeit-/Saison-Motiv
    const bgLayer = container.querySelector('[style*="background-image"]')
    expect(bgLayer).toBeInTheDocument()

    // Admin- und Kosmetik-Kontoaktionen sichtbar
    expect(
      screen.getByRole('button', { name: i18n.t('passes.openCosmetics') }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: i18n.t('passes.openAdminSettings') }),
    ).toBeInTheDocument()

    // Klick 1: "Abo kündigen" öffnet den gemeinsamen Bestätigungsdialog mit Datum
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.subscription.cancelButton') }))
    expect(await screen.findByRole('heading', { name: i18n.t('passes.subscription.cancelConfirmTitle') })).toBeInTheDocument()
    expect(
      screen.getByText(i18n.t('passes.subscription.cancelConfirmMessageWithDate', { date: formattedEnd })),
    ).toBeInTheDocument()

    // Klick 2: Bestätigen ruft cancelMyPassSubscription auf
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.subscription.cancelConfirmButton') }))
    await waitFor(() => {
      expect(passesApi.cancelMyPassSubscription).toHaveBeenCalledTimes(1)
    })

    // Klare Restlaufzeit-Anzeige + Reaktivieren
    expect(
      await screen.findByText(i18n.t('passes.subscription.cancelledUntil', { date: formattedEnd })),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.subscription.reactivateButton') }))
    await waitFor(() => {
      expect(passesApi.reactivateMyPassSubscription).toHaveBeenCalledTimes(1)
    })
  })

  it('leitet angemeldete Nutzer ohne passes.use sauber auf /dashboard um ohne Ladefehler', async () => {
    usePublicSettingsStore.setState({
      ...DEFAULT_PUBLIC_SETTINGS,
      shop_enabled: false,
      passes_enabled: true,
    })
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 9, username: 'ohne-pass', is_owner: false } as never,
    })
    usePermissionsStore.setState({
      isLoading: false,
      error: null,
      me: {
        is_owner: false,
        role_id: 5,
        role_name: 'Gast',
        global_keys: [],
        server_keys: {},
      },
    })

    render(
      <MemoryRouter initialEntries={['/pass']}>
        <Routes>
          <Route path="/pass" element={<ShopPass />} />
          <Route path="/dashboard" element={<div>Dashboard-Ziel</div>} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText('Dashboard-Ziel')).toBeInTheDocument()
    expect(passesApi.getPassesOverview).not.toHaveBeenCalled()
    expect(screen.queryByText(i18n.t('passes.loadFailed'))).not.toBeInTheDocument()
  })

  it('lokalisiert das Owner-Badge über i18n', async () => {
    const catalog = makeCatalog()
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'owner', is_owner: true } as never,
    })
    usePermissionsStore.setState({
      isLoading: false,
      error: null,
      me: {
        is_owner: true,
        role_id: 1,
        role_name: 'Owner',
        global_keys: [],
        server_keys: {},
      },
    })
    vi.mocked(passesApi.getPassesOverview).mockResolvedValue({
      enabled: true,
      brand_name: 'CloudForge Pass',
      is_owner: true,
      active_modules: { ai: true, vault: true, server: true },
      current_plan: catalog.plans[1],
      subscription: null,
      usage: {
        ai_monthly_tokens_used: 0,
        ai_monthly_tokens_limit: null,
        vault_used_bytes: 0,
        vault_quota_bytes: null,
        ai_projects_count: 0,
        ai_projects_limit: null,
        ai_project_used_bytes: 0,
        ai_project_quota_bytes: null,
        lifetime_servers_active: 0,
        lifetime_servers_limit: null,
        custom_cosmetics_count: 0,
        custom_cosmetics_limit: 0,
      },
      plans: catalog.plans,
      payment_mode: 'demo',
      billing_defaults: null,
    })

    render(
      <MemoryRouter initialEntries={['/pass']}>
        <ShopPass />
      </MemoryRouter>,
    )

    expect(await screen.findByText(i18n.t('passes.ownerBadge'))).toBeInTheDocument()
    expect(screen.queryByText('Owner')).not.toBeInTheDocument()
  })
})

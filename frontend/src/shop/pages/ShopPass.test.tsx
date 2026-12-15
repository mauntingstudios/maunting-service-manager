import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import * as passesApi from '@/api/passes'
import type { PassPlanDto, PublicPassesCatalogResponse } from '@/api/passes'
import { useAuthStore } from '@/stores/authStore'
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
})

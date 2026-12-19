import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import * as passesApi from '@/api/passes'
import type { PassesOverviewResponse, PassPlanDto } from '@/api/passes'
import { useAuthStore } from '@/stores/authStore'
import { usePublicSettingsStore, DEFAULT_PUBLIC_SETTINGS } from '@/stores/publicSettingsStore'

const hoisted = vi.hoisted(() => ({
  previewCoupon: vi.fn(),
}))

vi.mock('@/api/passes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/passes')>()
  return {
    ...actual,
    getPassesOverview: vi.fn(),
    getPublicPassCatalog: vi.fn(),
    checkoutPassPlan: vi.fn(),
  }
})

vi.mock('@/api/shop', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/shop')>()
  return {
    ...actual,
    shopCatalogApi: {
      ...actual.shopCatalogApi,
      previewCoupon: hoisted.previewCoupon,
    },
  }
})

import { ShopPassKasse } from './ShopPassKasse'

function makePlan(overrides: Partial<PassPlanDto> = {}): PassPlanDto {
  return {
    id: 3,
    slug: 'pro',
    name: 'Pro',
    tagline: 'Für aktive Communities',
    description: 'Alle Funktionen für dein Konto.',
    accent_color: '#8b5cf6',
    badge_label: null,
    sort_order: 2,
    is_default_free: false,
    is_featured: true,
    active: true,
    monthly_price_cents: 999,
    yearly_price_cents: 9990,
    currency: 'EUR',
    tax_rate_percent: 19,
    ai_five_hour_token_limit: 25_000,
    ai_daily_token_limit: 60_000,
    ai_weekly_token_limit: 200_000,
    ai_monthly_token_limit: 5_000_000,
    ai_monthly_realtime_minutes_limit: 10,
    ai_monthly_dictation_minutes_limit: 20,
    ai_max_reasoning_effort: 1,
    ai_max_memory_entries: 50,
    ai_max_attachment_storage_mb: 1024,
    ai_router_only: false,
    ai_soft_cap_downgrade: true,
    ai_allow_all_models: true,
    vault_quota_mb: 10240,
    ai_max_projects: 10,
    ai_project_storage_mb: 512,
    frontend_max_cpu_cores: 2,
    frontend_max_memory_mb: 2048,
    frontend_build_timeout_seconds: 600,
    frontend_max_concurrent_builds: 1,
    frontend_max_previews_per_server: 2,
    max_backups_per_server: 15,
    max_backup_storage_mb: 5120,
    auto_backups_enabled: true,
    max_active_lifetime_servers: 8,
    max_teams_owned: 2,
    max_team_members: 5,
    can_use_animated_cosmetics: true,
    can_upload_custom_cosmetics: true,
    max_custom_cosmetics: 10,
    includes_catalog_cosmetics: true,
    profile_badge_text: 'PRO',
    subscriber_count: 0,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    ...overrides,
  }
}

function makeOverview(overrides: Partial<PassesOverviewResponse> = {}): PassesOverviewResponse {
  return {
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
    plans: [makePlan()],
    payment_mode: 'demo',
    billing_defaults: null,
    ...overrides,
  }
}

function zeige(start = '/pass/kasse?plan=3&interval=month') {
  return render(
    <MemoryRouter initialEntries={[start]}>
      <Routes>
        <Route path="/pass/kasse" element={<ShopPassKasse />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('ShopPassKasse', () => {
  beforeAll(async () => {
    await i18n.changeLanguage('de')
  })

  beforeEach(() => {
    vi.clearAllMocks()
    usePublicSettingsStore.setState({
      ...DEFAULT_PUBLIC_SETTINGS,
      shop_enabled: true,
      passes_enabled: true,
      default_pass_name: 'CloudForge Pass',
    })
    useAuthStore.setState({ isAuthenticated: false, user: null, isLoading: false })
    hoisted.previewCoupon.mockReset()
  })

  it('zeigt Gaesten die bekannte Kassen-Anmeldung mit Produktzusammenfassung', async () => {
    vi.mocked(passesApi.getPublicPassCatalog).mockResolvedValue({
      enabled: true,
      brand_name: 'CloudForge Pass',
      active_modules: { ai: true, vault: true, server: true },
      plans: [makePlan()],
    })

    zeige()
    expect(await screen.findByText(i18n.t('shop.kasse.anmeldungTitel'))).toBeInTheDocument()
    expect(screen.getByText(/CloudForge Pass · Pro/)).toBeInTheDocument()
    expect(
      screen.getByRole('link', { name: i18n.t('shop.kopf.anmelden') }),
    ).toHaveAttribute(
      'href',
      '/login?redirect=%2Fpass%2Fkasse%3Fplan%3D3%26interval%3Dmonth',
    )
  })

  it('bucht den Pass mit denselben Kassenfeldern, optionaler Anschrift und Pass-Gutschein', async () => {
    hoisted.previewCoupon.mockResolvedValue({
      valid: true,
      code: 'PASS20',
      discount_type: 'percent',
      discount_value: 20,
      discount_cents: 200,
      final_gross_cents: 799,
      reason: null,
    })
    vi.mocked(passesApi.getPassesOverview).mockResolvedValue(makeOverview())
    vi.mocked(passesApi.checkoutPassPlan).mockResolvedValue({
      order_id: 90,
      order_number: 'ORD-PASS-90',
      status: 'paid',
      gross_cents: 799,
      currency: 'EUR',
      checkout_url: null,
    })
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'kunde', email: 'kunde@example.com', is_owner: false } as never,
      isLoading: false,
    })

    zeige('/pass/kasse?plan=3&interval=month&coupon=PASS20')
    expect(
      await screen.findByRole('heading', { name: i18n.t('shop.kasse.titel') }),
    ).toBeInTheDocument()
    expect(screen.getByText(/CloudForge Pass · Pro/)).toBeInTheDocument()
    expect(await screen.findByText(/-2,00\s*€/)).toBeInTheDocument()
    expect(hoisted.previewCoupon).toHaveBeenCalledWith({
      code: 'PASS20',
      kind: 'pass',
      plan_id: null,
      gross_cents: 999,
    })

    // Gleiche Felder wie in der Shop-Kasse, inklusive optionaler Rechnungsanschrift.
    expect(screen.getByLabelText(i18n.t('shop.kasse.name'))).toBeInTheDocument()
    expect(screen.getByLabelText(i18n.t('shop.kasse.strasse'))).toBeInTheDocument()
    expect(screen.getByLabelText(i18n.t('shop.kasse.plz'))).toBeInTheDocument()
    expect(screen.getByLabelText(i18n.t('shop.kasse.stadt'))).toBeInTheDocument()
    expect(screen.getByLabelText(i18n.t('shop.kasse.email'))).toHaveValue('kunde@example.com')

    // Beide Widerrufs-Checkboxen sind standardmäßig abgewählt und der Button gesperrt.
    const sofortCheckbox = screen.getByLabelText(i18n.t('shop.kasse.widerruf.sofortBeginn'))
    const verlustCheckbox = screen.getByLabelText(i18n.t('shop.kasse.widerruf.verlustWiderruf'))
    const zahlenBtn = screen.getByRole('button', { name: i18n.t('shop.kasse.zahlen') })
    expect(sofortCheckbox).not.toBeChecked()
    expect(verlustCheckbox).not.toBeChecked()
    expect(zahlenBtn).toBeDisabled()

    // Nur eine Checkbox reicht nicht.
    fireEvent.click(sofortCheckbox)
    expect(zahlenBtn).toBeDisabled()
    fireEvent.click(verlustCheckbox)
    expect(zahlenBtn).not.toBeDisabled()

    fireEvent.click(zahlenBtn)
    expect(await screen.findByText('ORD-PASS-90')).toBeInTheDocument()
    expect(passesApi.checkoutPassPlan).toHaveBeenCalledWith(
      expect.objectContaining({
        plan_id: 3,
        billing_interval: 'month',
        use_demo: true,
        coupon_code: 'PASS20',
        buyer_email: 'kunde@example.com',
        confirm_immediate_execution: true,
        confirm_withdrawal_loss: true,
      }),
    )
    const payload = vi.mocked(passesApi.checkoutPassPlan).mock.calls[0][0] as Record<string, unknown>
    expect(payload).not.toHaveProperty('buyer_name')
    expect(payload).not.toHaveProperty('target_username')
  })

  it('verhindert Selbstgeschenk und bucht ein Geschenk per Benutzername', async () => {
    vi.mocked(passesApi.getPassesOverview).mockResolvedValue(makeOverview())
    vi.mocked(passesApi.checkoutPassPlan).mockResolvedValue({
      order_id: 91,
      order_number: 'ORD-PASS-91',
      status: 'paid',
      gross_cents: 999,
      currency: 'EUR',
      checkout_url: null,
    })
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'kunde', email: 'kunde@example.com', is_owner: false } as never,
      isLoading: false,
    })

    zeige('/pass/kasse?plan=3&interval=year')
    expect(await screen.findByText(/CloudForge Pass · Pro/)).toBeInTheDocument()
    expect(screen.getByText(/99,90\s*€/)).toBeInTheDocument()

    fireEvent.click(
      screen.getByRole('switch', { name: i18n.t('passes.checkout.giftToggle') }),
    )
    fireEvent.change(screen.getByLabelText(i18n.t('passes.checkout.recipientLabel')), {
      target: { value: 'kunde' },
    })
    fireEvent.click(screen.getByLabelText(i18n.t('shop.kasse.widerruf.sofortBeginn')))
    fireEvent.click(screen.getByLabelText(i18n.t('shop.kasse.widerruf.verlustWiderruf')))
    fireEvent.click(screen.getByRole('button', { name: i18n.t('shop.kasse.zahlen') }))
    expect(
      await screen.findByText(i18n.t('passes.checkout.selfGiftError')),
    ).toBeInTheDocument()
    expect(passesApi.checkoutPassPlan).not.toHaveBeenCalled()

    fireEvent.change(screen.getByLabelText(i18n.t('passes.checkout.recipientLabel')), {
      target: { value: 'mara' },
    })
    // Durch geänderten Empfänger (resetKey) werden die Bestätigungen zurückgesetzt.
    fireEvent.click(screen.getByLabelText(i18n.t('shop.kasse.widerruf.sofortBeginn')))
    fireEvent.click(screen.getByLabelText(i18n.t('shop.kasse.widerruf.verlustWiderruf')))
    fireEvent.click(screen.getByRole('button', { name: i18n.t('shop.kasse.zahlen') }))
    expect(await screen.findByText('ORD-PASS-91')).toBeInTheDocument()
    expect(passesApi.checkoutPassPlan).toHaveBeenCalledWith(
      expect.objectContaining({
        plan_id: 3,
        billing_interval: 'year',
        target_username: 'mara',
      }),
    )
  })
})

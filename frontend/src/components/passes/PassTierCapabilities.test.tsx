import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import * as passesApi from '@/api/passes'
import type { PassesOverviewResponse, PassPlanDto } from '@/api/passes'
import { useAuthStore } from '@/stores/authStore'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { ShopPassKasse } from '@/shop/pages/ShopPassKasse'
import { PassPricingSection } from './PassShowcase'

const canUseAi = { value: false }

vi.mock('@/api/passes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/passes')>()
  return {
    ...actual,
    getPassPlanCapabilities: vi.fn(),
    checkoutPassPlan: vi.fn(),
    getPassesOverview: vi.fn(),
    getPublicPassCatalog: vi.fn(),
  }
})

vi.mock('@/hooks/useHasPermission', () => ({
  useHasPermission: (key: string) => (key === 'ai.chat.use' ? canUseAi.value : false),
}))

function makePlan(overrides: Partial<PassPlanDto> = {}): PassPlanDto {
  return {
    id: 5,
    slug: 'plus',
    name: 'Plus',
    tagline: null,
    description: null,
    accent_color: '#10b981',
    badge_label: null,
    sort_order: 1,
    is_default_free: false,
    is_featured: false,
    active: true,
    monthly_price_cents: 499,
    yearly_price_cents: 4990,
    currency: 'EUR',
    tax_rate_percent: 19,
    ai_five_hour_token_limit: 1000,
    ai_daily_token_limit: 2000,
    ai_weekly_token_limit: 5000,
    ai_monthly_token_limit: 20000,
    ai_monthly_realtime_minutes_limit: 10,
    ai_monthly_dictation_minutes_limit: 20,
    ai_max_reasoning_effort: 2,
    ai_max_memory_entries: 100,
    ai_max_attachment_storage_mb: 100,
    ai_router_only: false,
    ai_soft_cap_downgrade: true,
    ai_allow_all_models: true,
    vault_quota_mb: 1024,
    ai_max_projects: 2,
    ai_project_storage_mb: 128,
    frontend_max_cpu_cores: 2,
    frontend_max_memory_mb: 2048,
    frontend_build_timeout_seconds: 900,
    frontend_max_concurrent_builds: 1,
    frontend_max_previews_per_server: 2,
    max_backups_per_server: 2,
    max_backup_storage_mb: 5120,
    auto_backups_enabled: true,
    max_active_lifetime_servers: 1,
    max_teams_owned: 1,
    max_team_members: 5,
    can_use_animated_cosmetics: false,
    can_upload_custom_cosmetics: false,
    max_custom_cosmetics: 0,
    includes_catalog_cosmetics: false,
    profile_badge_text: null,
    has_linked_roles: true,
    subscriber_count: 0,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    ...overrides,
  } as PassPlanDto
}

describe('Stufen-Rechte und Kassen-Hinweis', () => {
  beforeAll(async () => {
    await i18n.changeLanguage('de')
  })

  beforeEach(() => {
    vi.clearAllMocks()
    canUseAi.value = false
    usePublicSettingsStore.setState({
      ...DEFAULT_PUBLIC_SETTINGS,
      shop_enabled: true,
      passes_enabled: true,
      default_pass_name: 'Maunting Pass',
    })
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'kunde', email: 'kunde@example.invalid', is_owner: false } as never,
      isLoading: false,
    })
  })

  it('lädt "Was darf ich?" erst beim Aufklappen und nur einmal', async () => {
    vi.mocked(passesApi.getPassPlanCapabilities).mockResolvedValue({
      plan_id: 5,
      permissions: [
        { key: 'ai.chat.use', label: 'KI-Chat verwenden', group: 'ai' },
        { key: 'teams.create', label: 'Eigene Teams gründen und verwalten', group: 'users' },
      ],
    })

    render(
      <PassPricingSection
        brandName="Maunting"
        plans={[makePlan()]}
        currentPlan={null}
        activeModules={{}}
        interval="month"
        onIntervalChange={vi.fn()}
        onSelectPlan={vi.fn()}
      />,
    )

    expect(passesApi.getPassPlanCapabilities).not.toHaveBeenCalled()
    const toggle = screen.getByRole('button', { name: i18n.t('passes.capabilities.toggle') })
    fireEvent.click(toggle)
    expect(await screen.findByText('KI-Chat verwenden')).toBeTruthy()
    await waitFor(() => expect(passesApi.getPassPlanCapabilities).toHaveBeenCalledWith(5))
    expect(passesApi.getPassPlanCapabilities).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.capabilities.hide') }))
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.capabilities.toggle') }))
    expect(screen.getByText('Eigene Teams gründen und verwalten')).toBeTruthy()
    expect(passesApi.getPassPlanCapabilities).toHaveBeenCalledTimes(1)
  })

  it('zeigt in der Kasse einen Hinweis, wenn dem Käufer die KI-Rolle fehlt', async () => {
    const overview: PassesOverviewResponse = {
      enabled: true,
      brand_name: 'Maunting Pass',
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
      plans: [makePlan({ has_ai_role: true })],
      payment_mode: 'demo',
      billing_defaults: null,
    }
    vi.mocked(passesApi.getPassesOverview).mockResolvedValue(overview)

    render(
      <MemoryRouter initialEntries={['/pass/kasse?plan=5&interval=month']}>
        <Routes>
          <Route path="/pass/kasse" element={<ShopPassKasse />} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText(i18n.t('passes.checkout.aiRoleMissingHint'))).toBeTruthy()
    const submit = screen.getByRole('button', { name: i18n.t('shop.kasse.zahlen') })
    expect((submit as HTMLButtonElement).disabled).toBe(false)
  })
})

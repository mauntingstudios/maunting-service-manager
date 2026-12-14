import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import * as passesApi from '@/api/passes'
import type { PassPlanDto } from '@/api/passes'
import { shopStripeApi } from '@/api/shop'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { PassSettingsTab } from './PassSettingsTab'

vi.mock('@/api/passes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/passes')>()
  return {
    ...actual,
    listPassPlansAdmin: vi.fn(),
    listPassSubscribersAdmin: vi.fn(),
    searchPassUsersAdmin: vi.fn(),
    assignPassPlanAdmin: vi.fn(),
    revokePassPlanAdmin: vi.fn(),
    resetDefaultPassPlansAdmin: vi.fn(),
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

function makePlan(overrides: Partial<PassPlanDto> = {}): PassPlanDto {
  return {
    id: 1,
    slug: 'pro',
    name: 'Pro',
    tagline: 'Volle Power',
    description: null,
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
    ai_five_hour_token_limit: null,
    ai_daily_token_limit: 500000,
    ai_weekly_token_limit: null,
    ai_monthly_token_limit: 5000000,
    ai_monthly_realtime_minutes_limit: 60,
    ai_monthly_dictation_minutes_limit: 120,
    ai_max_reasoning_effort: 2,
    ai_max_memory_entries: 500,
    ai_max_attachment_storage_mb: 1024,
    ai_router_only: false,
    ai_soft_cap_downgrade: true,
    ai_allow_all_models: true,
    vault_quota_mb: 10240,
    ai_max_projects: 15,
    ai_project_storage_mb: 2048,
    max_backups_per_server: 15,
    max_backup_storage_mb: 20480,
    auto_backups_enabled: true,
    max_active_lifetime_servers: 8,
    max_teams_owned: 8,
    max_team_members: 25,
    can_use_animated_cosmetics: true,
    can_upload_custom_cosmetics: true,
    max_custom_cosmetics: 10,
    includes_catalog_cosmetics: true,
    profile_badge_text: 'PRO',
    subscriber_count: 4,
    ...overrides,
  }
}

describe('PassSettingsTab (Panel-Einstellungen)', () => {
  beforeAll(async () => {
    await i18n.changeLanguage('de')
  })

  beforeEach(() => {
    vi.clearAllMocks()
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
        global_keys: ['passes.manage', 'panel.settings.write'],
        server_keys: {},
      },
    })
    vi.mocked(shopStripeApi.status).mockResolvedValue({
      configured: false,
      mode: 'unconfigured',
      webhook_configured: false,
    })
    vi.mocked(passesApi.listPassPlansAdmin).mockResolvedValue([makePlan()])
    vi.mocked(passesApi.listPassSubscribersAdmin).mockResolvedValue([
      {
        subscription_id: 99,
        user_id: 42,
        username: 'kian_m',
        display_name: 'Kian',
        plan_id: 1,
        plan_slug: 'pro',
        plan_name: 'Pro',
        status: 'active',
        source: 'admin',
        billing_interval: 'month',
        started_at: '2026-12-01T00:00:00Z',
        current_period_end: null,
        cancel_at_period_end: false,
        note: null,
      },
    ])
    vi.mocked(passesApi.searchPassUsersAdmin).mockResolvedValue([
      { id: 42, username: 'kian_m', display_name: 'Kian' },
    ])
  })

  it('zeigt Stripe-Link, Whitelabel-Titel, Stufenliste, Abonnenten und entzieht per Benutzername', async () => {
    const onOpenShopSetup = vi.fn()
    vi.mocked(passesApi.revokePassPlanAdmin).mockResolvedValue({
      ok: true,
      revoked_username: 'kian_m',
    })

    const { container } = render(<PassSettingsTab onOpenShopSetup={onOpenShopSetup} />)

    expect(
      await screen.findByRole('heading', {
        name: i18n.t('passes.admin.headingBrand', { brand: 'Maunting Pass' }),
      }),
    ).toBeInTheDocument()
    expect(await screen.findByText('Pro')).toBeInTheDocument()
    expect(screen.getByText(i18n.t('passes.admin.paymentLinkHint'))).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.admin.openShopPaymentSettings') }))
    expect(onOpenShopSetup).toHaveBeenCalled()

    // Auf Abonnenten-Tab wechseln und per Benutzername entziehen
    fireEvent.click(screen.getByRole('tab', { name: i18n.t('passes.admin.tabs.subscribers') }))
    expect(await screen.findByText('kian_m')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.admin.revokeButton') }))
    const submitRevoke = await screen.findByRole('button', { name: i18n.t('passes.admin.revokeSubmit') })
    expect(submitRevoke).toBeDisabled()
    fireEvent.change(screen.getByLabelText(i18n.t('passes.admin.revokeReason')), {
      target: { value: 'Rückbuchung' },
    })
    fireEvent.click(submitRevoke)
    await waitFor(() =>
      expect(passesApi.revokePassPlanAdmin).toHaveBeenCalledWith({
        username: 'kian_m',
        reason: 'Rückbuchung',
      }),
    )

    expect(container.querySelectorAll('select')).toHaveLength(0)
  })
})

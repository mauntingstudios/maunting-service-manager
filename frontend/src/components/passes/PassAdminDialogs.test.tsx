import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import * as passesApi from '@/api/passes'
import type { PassPlanDto } from '@/api/passes'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { AssignPlanDialog, PlanFormDialog, RevokePlanDialog } from './PassAdminDialogs'

vi.mock('@/api/passes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/passes')>()
  return {
    ...actual,
    createPassPlanAdmin: vi.fn(),
    updatePassPlanAdmin: vi.fn(),
    assignPassPlanAdmin: vi.fn(),
    revokePassPlanAdmin: vi.fn(),
    searchPassUsersAdmin: vi.fn(),
  }
})

function makePlan(overrides: Partial<PassPlanDto> = {}): PassPlanDto {
  return {
    id: 2,
    slug: 'plus',
    name: 'Plus',
    tagline: 'Für aktive Communities',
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
    ai_five_hour_token_limit: null,
    ai_daily_token_limit: 200000,
    ai_weekly_token_limit: null,
    ai_monthly_token_limit: 2000000,
    ai_monthly_realtime_minutes_limit: 30,
    ai_monthly_dictation_minutes_limit: 60,
    ai_max_reasoning_effort: 2,
    ai_max_memory_entries: 200,
    ai_max_attachment_storage_mb: 512,
    ai_router_only: false,
    ai_soft_cap_downgrade: true,
    ai_allow_all_models: false,
    vault_quota_mb: 2048,
    ai_max_projects: 5,
    ai_project_storage_mb: 512,
    max_backups_per_server: 5,
    max_backup_storage_mb: 4096,
    auto_backups_enabled: true,
    max_active_lifetime_servers: 3,
    max_teams_owned: 3,
    max_team_members: 10,
    can_use_animated_cosmetics: true,
    can_upload_custom_cosmetics: true,
    max_custom_cosmetics: 2,
    includes_catalog_cosmetics: false,
    profile_badge_text: 'PLUS',
    subscriber_count: 1,
    ...overrides,
  }
}

describe('PassAdminDialogs (Tarife & Benutzer-Moderation)', () => {
  beforeAll(async () => {
    await i18n.changeLanguage('de')
  })

  beforeEach(() => {
    vi.clearAllMocks()
    usePublicSettingsStore.setState({
      ...DEFAULT_PUBLIC_SETTINGS,
      passes_enabled: true,
      vault_enabled: true,
    })
  })

  it('PlanFormDialog erstellt neue Pass-Stufe mit klaren Feldern und ohne natives select', async () => {
    vi.mocked(passesApi.createPassPlanAdmin).mockResolvedValue(makePlan({ id: 9, name: 'Studio' }))

    render(<PlanFormDialog open onOpenChange={vi.fn()} initial={null} onSaved={vi.fn()} />)

    const dialog = await screen.findByRole('dialog')
    expect(dialog.querySelectorAll('select')).toHaveLength(0)

    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.admin.fieldName')), {
      target: { value: 'Studio' },
    })
    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.admin.fieldMonthlyPrice')), {
      target: { value: '19.99' },
    })
    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.admin.fieldLifetimeSlots')), {
      target: { value: '12' },
    })

    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('common.save') }))
    await waitFor(() =>
      expect(passesApi.createPassPlanAdmin).toHaveBeenCalledWith(
        expect.objectContaining({
          name: 'Studio',
          monthly_price_cents: 1999,
          max_active_lifetime_servers: 12,
        }),
      ),
    )
  })

  it('AssignPlanDialog und RevokePlanDialog arbeiten ausschließlich über Benutzernamen', async () => {
    vi.mocked(passesApi.searchPassUsersAdmin).mockResolvedValue([
      { id: 7, username: 'alice', display_name: 'Alice' },
    ])
    vi.mocked(passesApi.assignPassPlanAdmin).mockResolvedValue({} as never)
    vi.mocked(passesApi.revokePassPlanAdmin).mockResolvedValue({ ok: true, revoked_username: 'alice' })

    const { unmount } = render(
      <AssignPlanDialog open onOpenChange={vi.fn()} plans={[makePlan()]} onSaved={vi.fn()} />,
    )

    const assignDialog = await screen.findByRole('dialog')
    fireEvent.change(within(assignDialog).getByLabelText(i18n.t('passes.admin.assignUsername')), {
      target: { value: 'alice' },
    })
    fireEvent.click(within(assignDialog).getByRole('button', { name: i18n.t('passes.admin.assignSubmit') }))
    await waitFor(() =>
      expect(passesApi.assignPassPlanAdmin).toHaveBeenCalledWith(
        expect.objectContaining({ username: 'alice', plan_id: 2 }),
      ),
    )
    unmount()

    render(
      <RevokePlanDialog
        open
        subscriber={{
          subscription_id: 5,
          user_id: 7,
          username: 'alice',
          display_name: 'Alice',
          plan_id: 2,
          plan_slug: 'plus',
          plan_name: 'Plus',
          status: 'active',
          source: 'admin',
          billing_interval: 'month',
          started_at: '2026-12-01T00:00:00Z',
          current_period_end: null,
          cancel_at_period_end: false,
          note: null,
        }}
        onOpenChange={vi.fn()}
        onRevoked={vi.fn()}
      />,
    )

    const revokeDialog = await screen.findByRole('dialog')
    fireEvent.change(within(revokeDialog).getByLabelText(i18n.t('passes.admin.revokeReason')), {
      target: { value: 'Missbrauch' },
    })
    fireEvent.click(within(revokeDialog).getByRole('button', { name: i18n.t('passes.admin.revokeSubmit') }))
    await waitFor(() =>
      expect(passesApi.revokePassPlanAdmin).toHaveBeenCalledWith({
        username: 'alice',
        reason: 'Missbrauch',
      }),
    )
  })
})

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { SanitizedApiError } from '@/api/client'
import * as passesApi from '@/api/passes'
import type { PassPlanDto } from '@/api/passes'
import * as cosmeticsApi from '@/api/cosmetics'
import { rbacApi } from '@/api/rbac'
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
    listPassAiProvidersAdmin: vi.fn(),
  }
})

vi.mock('@/api/cosmetics', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/cosmetics')>()
  return {
    ...actual,
    listCosmeticsAdmin: vi.fn(),
  }
})

vi.mock('@/api/rbac', () => ({
  rbacApi: { listRoles: vi.fn() },
}))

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
    vi.mocked(passesApi.listPassAiProvidersAdmin).mockResolvedValue([])
    vi.mocked(cosmeticsApi.listCosmeticsAdmin).mockResolvedValue([])
    vi.mocked(rbacApi.listRoles).mockResolvedValue([])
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
    expect(within(dialog).queryByLabelText(i18n.t('passes.admin.fieldAutoBackups'))).toBeNull()
    expect(within(dialog).queryByLabelText(i18n.t('passes.admin.fieldAnimatedCosmetics'))).toBeNull()
    expect(within(dialog).queryByLabelText(i18n.t('passes.admin.fieldCustomUpload'))).toBeNull()

    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.admin.fieldName')), {
      target: { value: 'Studio' },
    })
    fireEvent.change(
      within(dialog).getByLabelText(i18n.t('passes.admin.fieldMonthlyPrice', { currency: 'EUR' })),
      {
      target: { value: '19.99' },
    })
    fireEvent.click(within(dialog).getByRole('tab', { name: i18n.t('passes.admin.dialogTabs.resources') }))
    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.admin.fieldLifetimeSlots')), {
      target: { value: '12' },
    })
    fireEvent.click(within(dialog).getByRole('tab', { name: i18n.t('passes.admin.dialogTabs.extras') }))
    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.admin.fieldMaxCustomCosmetics')), {
      target: { value: '' },
    })

    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('common.save') }))
    await waitFor(() =>
      expect(passesApi.createPassPlanAdmin).toHaveBeenCalledWith(
        expect.objectContaining({
          name: 'Studio',
          monthly_price_cents: 1999,
          max_active_lifetime_servers: 12,
          max_custom_cosmetics: null,
        }),
      ),
    )
  })

  it('PlanFormDialog lädt und speichert Monitoring-Kontingente', async () => {
    vi.mocked(passesApi.updatePassPlanAdmin).mockResolvedValue(makePlan())
    render(
      <PlanFormDialog
        open
        onOpenChange={vi.fn()}
        initial={makePlan({
          monitoring_min_interval_seconds: 120,
          monitoring_max_servers: 5,
          monitoring_max_endpoints: 20,
          monitoring_custom_domain_enabled: true,
          monitoring_uptime_history_days: 30,
          monitoring_discord_alerts_enabled: false,
        })}
        onSaved={vi.fn()}
      />,
    )

    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('tab', { name: i18n.t('passes.admin.dialogTabs.resources') }))
    const intervalInput = within(dialog).getByLabelText(
      i18n.t('passes.admin.fieldMonitoringMinInterval'),
    )
    const uptimeInput = within(dialog).getByLabelText(
      i18n.t('passes.admin.fieldMonitoringUptimeHistoryDays'),
    )
    const maxServersInput = within(dialog).getByLabelText(
      i18n.t('passes.admin.fieldMonitoringMaxServers'),
    )
    const maxEndpointsInput = within(dialog).getByLabelText(
      i18n.t('passes.admin.fieldMonitoringMaxEndpoints'),
    )
    const customDomainSwitch = within(dialog).getByRole('switch', {
      name: i18n.t('passes.admin.fieldMonitoringCustomDomain'),
    })
    const discordSwitch = within(dialog).getByRole('switch', {
      name: i18n.t('passes.admin.fieldMonitoringDiscordAlerts'),
    })

    expect(intervalInput).toHaveValue(120)
    expect(uptimeInput).toHaveValue(30)
    expect(maxServersInput).toHaveValue(5)
    expect(maxEndpointsInput).toHaveValue(20)
    expect(customDomainSwitch).toHaveAttribute('aria-checked', 'true')
    expect(discordSwitch).toHaveAttribute('aria-checked', 'false')

    fireEvent.change(intervalInput, { target: { value: '60' } })
    fireEvent.change(uptimeInput, { target: { value: '90' } })
    fireEvent.change(maxServersInput, { target: { value: '8' } })
    fireEvent.change(maxEndpointsInput, { target: { value: '' } })
    fireEvent.click(discordSwitch)
    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('common.save') }))

    await waitFor(() =>
      expect(passesApi.updatePassPlanAdmin).toHaveBeenCalledWith(
        2,
        expect.objectContaining({
          monitoring_min_interval_seconds: 60,
          monitoring_max_servers: 8,
          monitoring_max_endpoints: null,
          monitoring_custom_domain_enabled: true,
          monitoring_uptime_history_days: 90,
          monitoring_discord_alerts_enabled: true,
        }),
      ),
    )
  })

  it('PlanFormDialog zeigt alle KI-Felder, verknüpft Rollen und warnt ohne KI-Recht', async () => {
    vi.mocked(rbacApi.listRoles).mockResolvedValue([
      {
        id: 3,
        name: 'KI-Rolle',
        description: null,
        is_system: false,
        permissions: ['ai.chat.use'],
        created_at: '2026-12-01T00:00:00Z',
      },
      {
        id: 4,
        name: 'Basis-Rolle',
        description: 'Ohne KI',
        is_system: false,
        permissions: ['users.read'],
        created_at: '2026-12-01T00:00:00Z',
      },
    ])
    vi.mocked(passesApi.createPassPlanAdmin).mockResolvedValue(makePlan({ id: 10, name: 'KI Plus' }))

    render(<PlanFormDialog open onOpenChange={vi.fn()} initial={null} onSaved={vi.fn()} />)
    const dialog = await screen.findByRole('dialog')

    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.admin.fieldName')), {
      target: { value: 'KI Plus' },
    })
    fireEvent.click(within(dialog).getByRole('tab', { name: i18n.t('passes.admin.dialogTabs.ai') }))

    expect(within(dialog).getByText(i18n.t('passes.admin.fieldAiRouterOnlyHint'))).toBeInTheDocument()
    expect(within(dialog).getByText(i18n.t('passes.admin.fieldAiSoftCapHint'))).toBeInTheDocument()
    expect(within(dialog).getByText(i18n.t('passes.admin.modelAccessFallbackHint'))).toBeInTheDocument()

    const roleCheckbox = await within(dialog).findByRole('checkbox', { name: /KI-Rolle/i })
    expect(within(dialog).getByText(i18n.t('passes.admin.noAiRoleWarning'))).toBeTruthy()

    fireEvent.click(roleCheckbox)
    await waitFor(() =>
      expect(within(dialog).queryByText(i18n.t('passes.admin.noAiRoleWarning'))).toBeNull(),
    )

    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.admin.fieldAi5h')), {
      target: { value: '1000' },
    })
    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.admin.fieldAiWeekly')), {
      target: { value: '3000' },
    })
    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.admin.fieldAiDictation')), {
      target: { value: '12' },
    })
    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.admin.fieldAiReasoning')), {
      target: { value: '3' },
    })
    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.admin.fieldAiMemory')), {
      target: { value: '250' },
    })
    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.admin.fieldAiAttachmentMb')), {
      target: { value: '150' },
    })
    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.admin.fieldAiContext')), {
      target: { value: '8192' },
    })

    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('common.save') }))
    await waitFor(() =>
      expect(passesApi.createPassPlanAdmin).toHaveBeenCalledWith(
        expect.objectContaining({
          name: 'KI Plus',
          role_ids: [3],
          ai_five_hour_token_limit: 1000,
          ai_weekly_token_limit: 3000,
          ai_monthly_dictation_minutes_limit: 12,
          ai_max_reasoning_effort: 3,
          ai_max_memory_entries: 250,
          ai_max_attachment_storage_mb: 150,
          ai_max_context_tokens: 8192,
        }),
      ),
    )
  })

  it('PlanFormDialog speichert Provider-/Modellfreigaben und Kosmetik mit Behalten-Option', async () => {
    vi.mocked(passesApi.listPassAiProvidersAdmin).mockResolvedValue([
      {
        id: 1,
        name: 'OpenRouter',
        provider_kind: 'openrouter',
        default_model: 'openai/gpt-4o',
        enabled_models: ['openai/gpt-4o'],
        allow_all_models: false,
      },
    ])
    vi.mocked(cosmeticsApi.listCosmeticsAdmin).mockResolvedValue([
      {
        id: 11,
        slug: 'glanzrahmen',
        title: 'Glanzrahmen',
        description: null,
        kind: 'avatar_frame',
        is_animated: false,
        width: 512,
        height: 512,
        asset_url: '/api/cosmetics/11/asset',
        static_asset_url: '/api/cosmetics/11/asset/static',
        shop_enabled: false,
        price_cents: 0,
        currency: 'EUR',
        active: true,
        created_at: '2026-12-01T00:00:00Z',
        updated_at: '2026-12-01T00:00:00Z',
      },
    ])
    vi.mocked(passesApi.updatePassPlanAdmin).mockResolvedValue(makePlan())

    render(
      <PlanFormDialog
        open
        onOpenChange={vi.fn()}
        initial={makePlan({
          ai_allow_all_models: false,
          ai_model_access: [
            { provider_id: 1, allow_all: false, allowed_models: [] },
          ],
          assigned_cosmetics: [
            { cosmetic_id: 11, keep_on_end: false, title: 'Glanzrahmen', kind: 'avatar_frame' },
          ],
        })}
        onSaved={vi.fn()}
      />,
    )

    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('tab', { name: i18n.t('passes.admin.dialogTabs.ai') }))
    const chip = await within(dialog).findByRole('button', { name: /openai\/gpt-4o/i })
    fireEvent.click(chip)
    fireEvent.click(within(dialog).getByRole('tab', { name: i18n.t('passes.admin.dialogTabs.extras') }))
    fireEvent.click(
      within(dialog).getByRole('switch', { name: /Beim Abo-Ende behalten: Glanzrahmen/i }),
    )
    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('common.save') }))

    await waitFor(() =>
      expect(passesApi.updatePassPlanAdmin).toHaveBeenCalledWith(
        2,
        expect.objectContaining({
          ai_allow_all_models: false,
          ai_model_access: [
            { provider_id: 1, allow_all: false, allowed_models: ['openai/gpt-4o'] },
          ],
          assigned_cosmetics: [{ cosmetic_id: 11, keep_on_end: true }],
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
      <AssignPlanDialog open onOpenChange={vi.fn()} plans={[makePlan()]} onAssigned={vi.fn()} />,
    )

    const assignDialog = await screen.findByRole('dialog')
    fireEvent.change(within(assignDialog).getByLabelText(i18n.t('passes.admin.assignUsername')), {
      target: { value: 'alice' },
    })
    const aliceCheckbox = await within(assignDialog).findByRole('checkbox', { name: /alice/i })
    fireEvent.click(aliceCheckbox)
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

  it('AssignPlanDialog weist eine Stufe an mehrere ausgewählte Benutzer zu', async () => {
    vi.mocked(passesApi.searchPassUsersAdmin).mockResolvedValue([
      { username: 'alice', is_active: true, current_plan_name: 'Free' },
      { username: 'bob', is_active: true, current_plan_name: null },
    ])
    vi.mocked(passesApi.assignPassPlanAdmin).mockResolvedValue({} as never)

    render(<AssignPlanDialog open onOpenChange={vi.fn()} plans={[makePlan()]} onAssigned={vi.fn()} />)
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(await within(dialog).findByRole('checkbox', { name: /alice/i }))
    fireEvent.click(await within(dialog).findByRole('checkbox', { name: /bob/i }))
    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('passes.admin.assignSubmit') }))

    await waitFor(() => {
      expect(passesApi.assignPassPlanAdmin).toHaveBeenCalledTimes(2)
      expect(passesApi.assignPassPlanAdmin).toHaveBeenCalledWith(
        expect.objectContaining({ username: 'alice', plan_id: 2 }),
      )
      expect(passesApi.assignPassPlanAdmin).toHaveBeenCalledWith(
        expect.objectContaining({ username: 'bob', plan_id: 2 }),
      )
    })
  })

  it('AssignPlanDialog weist nach einem Teilfehler nur die offenen Benutzer erneut zu', async () => {
    vi.mocked(passesApi.searchPassUsersAdmin).mockResolvedValue([
      { username: 'alice', is_active: true, current_plan_name: 'Free' },
      { username: 'bob', is_active: true, current_plan_name: null },
    ])
    vi.mocked(passesApi.assignPassPlanAdmin)
      .mockResolvedValueOnce({} as never)
      .mockRejectedValueOnce(new SanitizedApiError('Fehler bei bob', { status: 500 }))
      .mockResolvedValueOnce({} as never)

    render(<AssignPlanDialog open onOpenChange={vi.fn()} plans={[makePlan()]} onAssigned={vi.fn()} />)
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(await within(dialog).findByRole('checkbox', { name: /alice/i }))
    fireEvent.click(await within(dialog).findByRole('checkbox', { name: /bob/i }))
    const submit = within(dialog).getByRole('button', { name: i18n.t('passes.admin.assignSubmit') })
    fireEvent.click(submit)

    await waitFor(() => expect(passesApi.assignPassPlanAdmin).toHaveBeenCalledTimes(2))

    fireEvent.click(submit)
    await waitFor(() => expect(passesApi.assignPassPlanAdmin).toHaveBeenCalledTimes(3))
    expect(
      vi.mocked(passesApi.assignPassPlanAdmin).mock.calls.filter(
        ([payload]) => payload.username === 'alice',
      ),
    ).toHaveLength(1)
  })
})

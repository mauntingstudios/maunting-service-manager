import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import * as cosmeticsApi from '@/api/cosmetics'
import * as passesApi from '@/api/passes'
import type { CosmeticItemDto } from '@/api/cosmetics'
import type { PassPlanDto } from '@/api/passes'
import { PassAdminPanel } from './PassAdminPanel'

vi.mock('@/api/cosmetics', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/cosmetics')>()
  return {
    ...actual,
    listCosmeticsAdmin: vi.fn(),
    createCosmeticAdmin: vi.fn(),
    updateCosmeticAdmin: vi.fn(),
    deleteCosmeticAdmin: vi.fn(),
    downloadCosmeticTemplate: vi.fn(),
  }
})

vi.mock('@/api/passes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/passes')>()
  return {
    ...actual,
    listPassSubscribersAdmin: vi.fn(),
    searchPassUsersAdmin: vi.fn(),
  }
})

const SAMPLE_COSMETIC: CosmeticItemDto = {
  id: 11,
  slug: 'neon-ring',
  title: 'Neon Ring',
  description: 'Leuchtender Rahmen',
  kind: 'avatar_frame',
  is_animated: false,
  width: 512,
  height: 512,
  asset_url: '/api/cosmetics/11/asset',
  static_asset_url: '/api/cosmetics/11/asset?static=1',
  shop_enabled: true,
  price_cents: 299,
  currency: 'EUR',
  active: true,
  created_at: '2026-12-12T00:00:00Z',
  updated_at: '2026-12-12T00:00:00Z',
}

function makePlan(): PassPlanDto {
  return {
    id: 1,
    slug: 'pro',
    name: 'Pro',
    tagline: null,
    description: null,
    accent_color: '#8b5cf6',
    badge_label: 'PRO',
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
    subscriber_count: 2,
  }
}

describe('PassAdminPanel Kosmetik-Verwaltung', () => {
  beforeAll(async () => {
    await i18n.changeLanguage('de')
  })

  beforeEach(() => {
    vi.clearAllMocks()
    vi.stubEnv('VITE_API_URL', '')
    vi.mocked(cosmeticsApi.listCosmeticsAdmin).mockResolvedValue([SAMPLE_COSMETIC])
    vi.mocked(cosmeticsApi.downloadCosmeticTemplate).mockResolvedValue(undefined)
    vi.mocked(cosmeticsApi.updateCosmeticAdmin).mockResolvedValue({
      ...SAMPLE_COSMETIC,
      active: false,
    })
    vi.mocked(passesApi.listPassSubscribersAdmin).mockResolvedValue([])
    vi.mocked(passesApi.searchPassUsersAdmin).mockResolvedValue([])
  })

  it('lädt Zonen-Vorlagen, lädt Pass-Kosmetik ohne Shop/Slug-Felder hoch und bearbeitet Einträge', async () => {
    const onRefresh = vi.fn().mockResolvedValue(undefined)
    const onOpenShopCosmetics = vi.fn()
    const { container } = render(
      <PassAdminPanel
        plans={[makePlan()]}
        onOpenShopCosmetics={onOpenShopCosmetics}
        onRefresh={onRefresh}
      />,
    )

    fireEvent.click(screen.getByRole('tab', { name: i18n.t('passes.admin.tabs.cosmetics') }))
    expect(await screen.findByText('Neon Ring')).toBeInTheDocument()

    expect(screen.queryByLabelText(i18n.t('cosmetics.admin.fields.slug'))).toBeNull()
    expect(screen.queryByLabelText(i18n.t('cosmetics.admin.fields.shopEnabled'))).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: i18n.t('cosmetics.admin.manageInShop') }))
    expect(onOpenShopCosmetics).toHaveBeenCalled()

    fireEvent.click(
      screen.getByRole('button', { name: i18n.t('cosmetics.admin.templateButton.avatar_frame') }),
    )
    await waitFor(() =>
      expect(cosmeticsApi.downloadCosmeticTemplate).toHaveBeenCalledWith('avatar_frame'),
    )

    const activeSwitch = screen.getByRole('switch', {
      name: `${i18n.t('cosmetics.admin.fields.activeToggle')}: Neon Ring`,
    })
    fireEvent.click(activeSwitch)
    await waitFor(() =>
      expect(cosmeticsApi.updateCosmeticAdmin).toHaveBeenCalledWith(11, { active: false }),
    )

    fireEvent.click(
      screen.getByRole('button', {
        name: `${i18n.t('cosmetics.admin.editAction')}: Neon Ring`,
      }),
    )
    const editDialog = await screen.findByRole('dialog')
    fireEvent.change(within(editDialog).getByLabelText(i18n.t('cosmetics.admin.fields.title')), {
      target: { value: 'Neon Ring Pro' },
    })
    fireEvent.click(within(editDialog).getByRole('button', { name: i18n.t('common.save') }))
    await waitFor(() =>
      expect(cosmeticsApi.updateCosmeticAdmin).toHaveBeenCalledWith(11, {
        title: 'Neon Ring Pro',
        description: 'Leuchtender Rahmen',
        active: false,
      }),
    )

    vi.mocked(cosmeticsApi.createCosmeticAdmin).mockResolvedValue({
      ...SAMPLE_COSMETIC,
      id: 12,
      title: 'Neuer Rahmen',
    })
    fireEvent.change(screen.getByLabelText(i18n.t('cosmetics.admin.fields.title')), {
      target: { value: 'Neuer Rahmen' },
    })
    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement
    const mockFile = new File(['png-bytes'], 'frame.png', { type: 'image/png' })
    fireEvent.change(fileInput, { target: { files: [mockFile] } })
    fireEvent.click(screen.getByRole('button', { name: i18n.t('cosmetics.admin.createSubmit') }))
    await waitFor(() => expect(cosmeticsApi.createCosmeticAdmin).toHaveBeenCalled())
  })
})

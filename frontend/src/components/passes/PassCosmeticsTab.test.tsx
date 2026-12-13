import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import * as cosmeticsApi from '@/api/cosmetics'
import * as passesApi from '@/api/passes'
import type { CosmeticItemDto } from '@/api/cosmetics'
import type { PassDetailResponse } from '@/api/passes'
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
    createTierAdmin: vi.fn(),
    searchPassUsersAdmin: vi.fn(),
    listUserRewardsAdmin: vi.fn(),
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

function makePass(): PassDetailResponse {
  return {
    id: 1,
    slug: 'season-1',
    title: 'Season 1 Pass',
    season_name: 'Season 1',
    chapter_name: null,
    token_name: 'Pass-Token',
    description: null,
    status: 'active',
    starts_at: null,
    ends_at: null,
    paid_price_cents: 999,
    level_price_cents: 199,
    currency: 'EUR',
    max_level: 10,
    xp_per_level: 100,
    daily_checkin_xp: 25,
    streak_bonus_xp: 50,
    instant_perks: null,
    is_featured: true,
    is_currently_open: true,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    progress: {
      xp: 0,
      level: 0,
      has_paid: false,
      paid_source: null,
      gifted_by_user_id: null,
      last_checkin_date: null,
      checkin_streak: 0,
      checked_in_today: false,
    },
    tiers: [],
    quests: [],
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
    vi.mocked(passesApi.searchPassUsersAdmin).mockResolvedValue([])
  })

  it('lädt Zonen-Vorlagen, lädt Pass-Kosmetik ohne Shop/Slug-Felder hoch, bearbeitet und wählt im Stufen-Dialog', async () => {
    const onRefresh = vi.fn().mockResolvedValue(undefined)
    const onOpenShopCosmetics = vi.fn()
    const { container } = render(
      <PassAdminPanel
        passes={[makePass()]}
        stripeConfigured={false}
        onOpenShopCosmetics={onOpenShopCosmetics}
        onRefresh={onRefresh}
      />,
    )

    fireEvent.click(screen.getByRole('tab', { name: i18n.t('passes.admin.subtabs.cosmetics') }))
    expect(await screen.findByText('Neon Ring')).toBeInTheDocument()

    // Im Pass-Bereich gibt es weder technisches Slug-Feld noch Shop-Preis-Schalter beim Upload
    expect(screen.queryByLabelText(i18n.t('cosmetics.admin.fields.slug'))).toBeNull()
    expect(screen.queryByLabelText(i18n.t('cosmetics.admin.fields.shopEnabled'))).toBeNull()

    // Sprung-Link ins Shop-Sortiment funktioniert
    fireEvent.click(screen.getByRole('button', { name: i18n.t('cosmetics.admin.manageInShop') }))
    expect(onOpenShopCosmetics).toHaveBeenCalled()

    // Template-Download
    fireEvent.click(
      screen.getByRole('button', { name: i18n.t('cosmetics.admin.templateButton.avatar_frame') }),
    )
    await waitFor(() =>
      expect(cosmeticsApi.downloadCosmeticTemplate).toHaveBeenCalledWith('avatar_frame'),
    )

    // Aktiv-Switch umschalten
    const activeSwitch = screen.getByRole('switch', {
      name: `${i18n.t('cosmetics.admin.fields.activeToggle')}: Neon Ring`,
    })
    fireEvent.click(activeSwitch)
    await waitFor(() =>
      expect(cosmeticsApi.updateCosmeticAdmin).toHaveBeenCalledWith(11, { active: false }),
    )

    // Bearbeiten-Dialog öffnet Titel & speichert über updateCosmeticAdmin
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

    // Upload-Formular via FileButton (Pass-Upload immer mit shop_enabled=false, price_cents=0)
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

    // Stufen-Tab: Kosmetik-Belohnung über Dropdown auswählen
    fireEvent.click(screen.getByRole('tab', { name: /Stufen/i }))
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.admin.addTier') }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(
      within(dialog).getByRole('button', { name: i18n.t('passes.admin.tierFields.rewardType') }),
    )
    fireEvent.click(
      await screen.findByRole('option', { name: i18n.t('passes.rewardTypes.cosmetic') }),
    )

    const cosDropdown = await within(dialog).findByRole('button', {
      name: i18n.t('cosmetics.admin.tierSelectLabel'),
    })
    fireEvent.click(cosDropdown)
    fireEvent.click(await screen.findByRole('option', { name: /Neon Ring/i }))

    vi.mocked(passesApi.createTierAdmin).mockResolvedValue({
      id: 99,
      pass_id: 1,
      level: 1,
      track: 'free',
      reward_type: 'cosmetic',
      reward_label: 'Neon Ring',
      reward_value: '{"cosmetic_id":11}',
      cosmetic_id: 11,
      cosmetic_kind: 'avatar_frame',
      cosmetic_asset_url: '/api/cosmetics/11/asset',
      claimed: false,
      revoked: false,
      claimable: false,
    })
    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('common.save') }))
    await waitFor(() =>
      expect(passesApi.createTierAdmin).toHaveBeenCalledWith(
        1,
        expect.objectContaining({
          reward_type: 'cosmetic',
          reward_value: { cosmetic_id: 11 },
        }),
      ),
    )
  })
})

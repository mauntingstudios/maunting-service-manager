import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import * as cosmeticsApi from '@/api/cosmetics'
import { useAuthStore } from '@/stores/authStore'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { SammlungTab } from './SammlungTab'

vi.mock('@/api/cosmetics', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/cosmetics')>()
  return {
    ...actual,
    getMyCosmetics: vi.fn(),
    equipMyCosmetics: vi.fn(),
    uploadMyCustomCosmetic: vi.fn(),
    deleteMyCustomCosmetic: vi.fn(),
    downloadCosmeticTemplate: vi.fn(),
  }
})

describe('SammlungTab (Kosmetik & eigene Uploads)', () => {
  beforeAll(async () => {
    await i18n.changeLanguage('de')
  })

  beforeEach(() => {
    vi.clearAllMocks()
    useAuthStore.setState({
      user: {
        id: 1,
        username: 'kian_m',
        email: 'kian@example.com',
        is_owner: false,
      } as never,
    })
    usePublicSettingsStore.setState({
      ...DEFAULT_PUBLIC_SETTINGS,
      passes_enabled: true,
      default_pass_name: 'Maunting Pass',
    })
    vi.mocked(cosmeticsApi.downloadCosmeticTemplate).mockResolvedValue(undefined)
  })

  it('zeigt eigene Kosmetik, erlaubt Ausrüsten/Löschen sowie 1:1-Vorlagen-Download', async () => {
    vi.mocked(cosmeticsApi.getMyCosmetics).mockResolvedValue({
      items: [
        {
          id: 1,
          cosmetic_id: 21,
          slug: 'custom-aura',
          title: 'Meine Aura',
          description: null,
          kind: 'avatar_frame',
          is_animated: true,
          width: 512,
          height: 512,
          asset_url: '/api/cosmetics/21/asset',
          static_asset_url: '/api/cosmetics/21/asset?static=1',
          active: true,
          source: 'custom',
          source_ref_id: null,
          granted_at: '2026-12-14T10:00:00Z',
          equipped: false,
          is_custom: true,
        },
      ],
      equipped: {
        frame_id: null,
        banner_id: null,
        background_id: null,
      },
      rights: {
        passes_enabled: true,
        can_use_animated_cosmetics: true,
        can_upload_custom_cosmetics: true,
        max_custom_cosmetics: 5,
        custom_count: 1,
        includes_catalog_cosmetics: false,
        profile_badge_text: 'PLUS',
      },
    })
    vi.mocked(cosmeticsApi.equipMyCosmetics).mockResolvedValue({
      items: [],
      equipped: {
        frame_id: 21,
        avatar_frame_url: '/api/cosmetics/21/asset',
      },
    })
    vi.mocked(cosmeticsApi.deleteMyCustomCosmetic).mockResolvedValue(undefined)

    render(
      <MemoryRouter>
        <SammlungTab />
      </MemoryRouter>,
    )

    expect(await screen.findByText('Meine Aura')).toBeInTheDocument()
    expect(screen.getByText('PLUS')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Maunting Pass' })).toBeInTheDocument()

    // 1:1-Vorlage herunterladen
    fireEvent.click(screen.getByRole('button', { name: i18n.t('profile.appearance.downloadTemplate') }))
    await waitFor(() =>
      expect(cosmeticsApi.downloadCosmeticTemplate).toHaveBeenCalledWith('avatar_frame'),
    )

    // Ausrüsten
    fireEvent.click(screen.getByRole('button', { name: i18n.t('profile.appearance.equip') }))
    await waitFor(() => expect(cosmeticsApi.equipMyCosmetics).toHaveBeenCalledWith({ frame_id: 21 }))

    // Eigenes Design löschen
    fireEvent.click(
      screen.getByRole('button', { name: `${i18n.t('common.delete')} Meine Aura` }),
    )
    await waitFor(() => expect(cosmeticsApi.deleteMyCustomCosmetic).toHaveBeenCalledWith(21))
  })

  it('blendet Pass-Link aus bei deaktiviertem Pass-Modul und zeigt Sperr-Hinweis ohne Upload-Recht', async () => {
    usePublicSettingsStore.setState({
      ...DEFAULT_PUBLIC_SETTINGS,
      passes_enabled: false,
      default_pass_name: 'Maunting Pass',
    })
    vi.mocked(cosmeticsApi.getMyCosmetics).mockResolvedValue({
      items: [],
      equipped: {},
      rights: {
        passes_enabled: false,
        can_use_animated_cosmetics: false,
        can_upload_custom_cosmetics: false,
        max_custom_cosmetics: 0,
        custom_count: 0,
        includes_catalog_cosmetics: false,
        profile_badge_text: null,
      },
    })

    render(
      <MemoryRouter>
        <SammlungTab />
      </MemoryRouter>,
    )

    expect(await screen.findByText(i18n.t('profile.collection.emptyTitle'))).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Maunting Pass' })).toBeNull()
    expect(
      screen.getByText(i18n.t('profile.appearance.customUploadLocked', { brand: 'Maunting Pass' })),
    ).toBeInTheDocument()
  })
})

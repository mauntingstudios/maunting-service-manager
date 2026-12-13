import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as cosmeticsApi from '@/api/cosmetics'
import * as socialApi from '@/api/social'
import i18n from '@/i18n'
import { useAuthStore } from '@/stores/authStore'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { ProfilTab } from './ProfilTab'

vi.mock('@/api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/client')>()
  return { ...actual, api: vi.fn() }
})
vi.mock('@/api/cosmetics', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/cosmetics')>()
  return {
    ...actual,
    getMyCosmetics: vi.fn(),
    equipMyCosmetics: vi.fn(),
  }
})
vi.mock('@/components/social/InfoKarte', () => ({ InfoKarte: () => <div>inhalt:info</div> }))
vi.mock('@/api/social', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/social')>()
  return {
    ...actual,
    updatePrivacy: vi.fn(),
  }
})

const t = (key: string) => i18n.t(key)

function setUser(overrides: Partial<ReturnType<typeof useAuthStore.getState>['user']> = {}) {
  useAuthStore.setState({
    user: {
      id: 1,
      username: 'test-user',
      email: 'test-user@example.invalid',
      is_owner: false,
      is_active: true,
      email_verified: true,
      two_factor_enabled: false,
      email_notifications: false,
      ai_notifications: false,
      role_id: null,
      created_at: '2026-08-28T00:00:00Z',
      social_privacy: 'friends',
      social_show_info: true,
      social_show_activity: true,
      social_show_achievements: true,
      social_show_passes: true,
      ...overrides,
    },
  })
}

function renderProfilTab(social = true) {
  return render(
    <MemoryRouter initialEntries={['/profile']}>
      <Routes>
        <Route path="/profile" element={<ProfilTab social={social} />} />
        <Route path="/user/:userId" element={<div>ziel:public-profile</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('Profil-Reiter', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    usePublicSettingsStore.setState({ ...DEFAULT_PUBLIC_SETTINGS, passes_enabled: true })
    setUser()
  })

  it('sagt neben der Profil-Sichtbarkeit, dass Anrufe Freunden vorbehalten bleiben', () => {
    // Der Irrtum entsteht genau hier: „Öffentlich" klingt danach, als dürfte
    // dann jeder anrufen. Das Backend weist solche Anrufe ab — die Oberfläche
    // muss es sagen, sonst erfährt man es nie.
    renderProfilTab()

    expect(screen.getByText(t('profile.privacyCallsFriendsOnly'))).toBeInTheDocument()
    expect(screen.getByText('inhalt:info')).toBeInTheDocument()
  })

  it('ohne Social gibt es weder Info, Sichtbarkeit noch öffentlichen Profil-Link', () => {
    renderProfilTab(false)

    expect(screen.queryByText('inhalt:info')).toBeNull()
    expect(screen.queryByText(t('profile.privacyCallsFriendsOnly'))).toBeNull()
    expect(screen.queryByRole('button', { name: t('profile.viewPublicProfile') })).toBeNull()
    expect(screen.getByRole('heading', { name: t('profile.tabs.profile') })).toBeInTheDocument()
  })

  it('öffnet über „Mein öffentliches Profil“ die eigene Profilseite', () => {
    renderProfilTab()

    const btn = screen.getByRole('button', { name: t('profile.viewPublicProfile') })
    fireEvent.click(btn)

    expect(screen.getByText('ziel:public-profile')).toBeInTheDocument()
  })

  it('schaltet einzelne Profilbereiche über Switch-Schalter um', async () => {
    vi.mocked(socialApi.updatePrivacy).mockResolvedValue({
      ok: true,
      social_privacy: 'friends',
      social_show_info: true,
      social_show_activity: false,
      social_show_achievements: true,
    })

    renderProfilTab()

    const activitySwitch = screen.getByRole('switch', { name: t('profile.privacySections.activityLabel') })
    expect(activitySwitch).toHaveAttribute('aria-checked', 'true')

    fireEvent.click(activitySwitch)

    await waitFor(() => {
      expect(socialApi.updatePrivacy).toHaveBeenCalledWith({ social_show_activity: false })
    })
    expect(useAuthStore.getState().user?.social_show_activity).toBe(false)
  })

  it('deaktiviert Bereichs-Schalter, wenn das Profil auf Privat steht', () => {
    setUser({ social_privacy: 'private' })
    renderProfilTab()

    expect(screen.getByText(t('profile.privacySections.privateHint'))).toBeInTheDocument()
    expect(screen.getByRole('switch', { name: t('profile.privacySections.infoLabel') })).toBeDisabled()
    expect(screen.getByRole('switch', { name: t('profile.privacySections.activityLabel') })).toBeDisabled()
    expect(screen.getByRole('switch', { name: t('profile.privacySections.achievementsLabel') })).toBeDisabled()
    expect(screen.getByRole('switch', { name: t('profile.privacySections.passesLabel') })).toBeDisabled()
  })

  it('schaltet social_show_passes um und blendet es bei deaktiviertem Pass-Modul aus', async () => {
    vi.mocked(socialApi.updatePrivacy).mockResolvedValue({
      ok: true,
      social_privacy: 'friends',
      social_show_passes: false,
    })

    const { unmount } = renderProfilTab()
    const passesSwitch = screen.getByRole('switch', { name: t('profile.privacySections.passesLabel') })
    expect(passesSwitch).toHaveAttribute('aria-checked', 'true')

    fireEvent.click(passesSwitch)
    await waitFor(() => {
      expect(socialApi.updatePrivacy).toHaveBeenCalledWith({ social_show_passes: false })
    })
    expect(useAuthStore.getState().user?.social_show_passes).toBe(false)
    unmount()

    usePublicSettingsStore.setState({ ...DEFAULT_PUBLIC_SETTINGS, passes_enabled: false })
    renderProfilTab()
    expect(screen.queryByRole('switch', { name: t('profile.privacySections.passesLabel') })).toBeNull()
  })

  it('lädt eigene Kosmetik und aktualisiert AuthStore sofort nach Auswahl', async () => {
    vi.mocked(cosmeticsApi.getMyCosmetics).mockResolvedValue({
      items: [
        {
          id: 1,
          cosmetic_id: 21,
          slug: 'gold-ring',
          title: 'Goldener Ring',
          description: null,
          kind: 'avatar_frame',
          is_animated: false,
          width: 512,
          height: 512,
          asset_url: '/api/cosmetics/21/asset',
          static_asset_url: '/api/cosmetics/21/asset?static=1',
          active: true,
          source: 'pass',
          source_ref_id: 1,
          granted_at: '2026-12-12T00:00:00Z',
          equipped: false,
        },
      ],
      equipped: {
        frame_id: null,
        banner_id: null,
        background_id: null,
        avatar_frame_url: null,
        profile_banner_url: null,
        profile_background_url: null,
      },
    })
    vi.mocked(cosmeticsApi.equipMyCosmetics).mockResolvedValue({
      items: [],
      equipped: {
        frame_id: 21,
        banner_id: null,
        background_id: null,
        avatar_frame_url: '/api/cosmetics/21/asset',
        profile_banner_url: null,
        profile_background_url: null,
      },
    })

    renderProfilTab()

    const frameDropdown = await screen.findByRole('button', {
      name: t('profile.appearance.frame'),
    })
    fireEvent.click(frameDropdown)
    fireEvent.click(await screen.findByRole('option', { name: 'Goldener Ring' }))

    await waitFor(() =>
      expect(cosmeticsApi.equipMyCosmetics).toHaveBeenCalledWith({ frame_id: 21 }),
    )
    expect(useAuthStore.getState().user?.avatar_frame_url).toBe('/api/cosmetics/21/asset')
  })
})

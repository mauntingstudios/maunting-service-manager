import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as cosmeticsApi from '@/api/cosmetics'
import * as socialApi from '@/api/social'
import i18n from '@/i18n'
import { useAuthStore } from '@/stores/authStore'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { ProfilTab, type ProfilZielTab } from './ProfilTab'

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
vi.mock('@/api/social', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/social')>()
  return {
    ...actual,
    getOwnInfo: vi.fn(),
    setOwnInfo: vi.fn(),
    getProfile: vi.fn(),
  }
})
vi.mock('@/hooks/useBildquelle', () => ({
  useBildquelle: (url?: string | null) => ({
    quelle: url ?? null,
    fehlgeschlagen: false,
    bildFehler: vi.fn(),
  }),
}))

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

function renderProfilTab(social = true, onOpenTab?: (tab: ProfilZielTab) => void) {
  return render(
    <MemoryRouter initialEntries={['/profile']}>
      <Routes>
        <Route path="/profile" element={<ProfilTab social={social} onOpenTab={onOpenTab} />} />
        <Route path="/user/:userId" element={<div>ziel:public-profile</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('ProfilTab (WYSIWYG-Profil)', () => {
  beforeEach(async () => {
    vi.clearAllMocks()
    await i18n.changeLanguage('de')
    usePublicSettingsStore.setState({ ...DEFAULT_PUBLIC_SETTINGS, passes_enabled: true })
    setUser()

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
        {
          id: 2,
          cosmetic_id: 31,
          slug: 'aurora-banner',
          title: 'Nordlicht Banner',
          description: null,
          kind: 'profile_banner',
          is_animated: false,
          width: 1200,
          height: 320,
          asset_url: '/api/cosmetics/31/asset',
          static_asset_url: '/api/cosmetics/31/asset?static=1',
          active: true,
          source: 'shop',
          source_ref_id: 2,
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
    vi.mocked(socialApi.getOwnInfo).mockResolvedValue({
      text: 'Zocke am liebsten Survival-Server.',
      visibility: 'public',
      expires_at: null,
    })
    vi.mocked(socialApi.getProfile).mockResolvedValue({
      user_id: 1,
      username: 'test-user',
      member_since: '2026-08-28',
      stats: {
        total_achievements: 1,
        unlocked_achievements: 1,
        total_points: 50,
        earned_points: 50,
        active_time_seconds: 3600,
        active_time_by_category: { ai_chat: 3600 },
        achievements_unlocked: 1,
        total_activity_seconds: 3600,
        categories: { ai_chat: 3600 },
      },
      achievements: [
        {
          id: 'ach-1',
          title: 'Erster Server',
          description: 'Server erstellt',
          category: 'server',
          points: 50,
          icon: 'server',
          unlocked: true,
        },
      ],
      account_level: {
        account_level: 7,
        earned_points: 1200,
        current_level_points: 120,
        next_level_points: 260,
      },
      pass_summary: {
        brand_name: 'Maunting Pass',
        plan_name: 'Pro',
        plan_slug: 'pro',
        badge_text: 'PRO',
        accent_color: '#8b5cf6',
        is_paid: true,
      },
    })
  })

  it('zeigt Banner, Profilbeschreibung und alle öffentlichen Sektionen im msm-panel ohne doppelten Hintergrund-Button', async () => {
    const { container } = renderProfilTab()

    expect(await screen.findByText('Zocke am liebsten Survival-Server.')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: t('social.profile.activityTitle') })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: t('social.profile.achievementsTitle') })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Maunting Pass' })).toBeInTheDocument()
    expect(screen.getByText('Erster Server')).toBeInTheDocument()
    expect(screen.getByText('PRO')).toBeInTheDocument()

    // msm-panel statt msm-card, damit .mui-settings die abgerundete Banner-Karte nicht plattdrückt
    expect(container.querySelector('section.msm-panel')).not.toBeNull()
    expect(container.querySelector('section.msm-card')).toBeNull()

    // Nur der eine „Banner & Hintergrund“-Button im Banner, kein doppelter „Hintergrund“-Button
    expect(screen.getByRole('button', { name: t('profile.appearance.editBannerButton') })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: t('profile.appearance.backgroundShort') })).toBeNull()

    // Keine Kosmetik-Text-Dropdowns mehr in der Profilansicht, und Maunting Card gehört in Sicherheit
    expect(screen.queryByRole('heading', { name: t('mss.card.sectionTitle') })).toBeNull()
    expect(screen.queryByRole('button', { name: t('profile.appearance.frame') })).toBeNull()
    expect(screen.queryByRole('button', { name: t('profile.appearance.banner') })).toBeNull()
    expect(screen.queryByRole('button', { name: t('profile.appearance.background') })).toBeNull()
  })

  it('ohne Social gibt es weder Bio noch öffentlichen Profil-Link und keinen doppelten Hintergrund-Button', () => {
    renderProfilTab(false)

    expect(screen.queryByRole('button', { name: t('profile.viewPublicProfile') })).toBeNull()
    expect(screen.queryByRole('button', { name: t('profile.bio.editButton') })).toBeNull()
    expect(screen.queryByRole('button', { name: t('profile.appearance.backgroundShort') })).toBeNull()
    expect(screen.getByRole('button', { name: t('profile.appearance.editBannerButton') })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: t('profile.appearance.editAvatarAria') })).toBeInTheDocument()
  })

  it('öffnet über „Mein öffentliches Profil“ die eigene Profilseite', () => {
    renderProfilTab()

    fireEvent.click(screen.getByRole('button', { name: t('profile.viewPublicProfile') }))
    expect(screen.getByText('ziel:public-profile')).toBeInTheDocument()
  })

  it('öffnet Avatar- & Rahmen-Dialog per Klick auf das Profilbild und rüstet einen Rahmen visuell aus', async () => {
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

    fireEvent.click(screen.getByRole('button', { name: t('profile.appearance.editAvatarAria') }))
    expect(
      await screen.findByRole('heading', { name: t('profile.appearance.avatarDialogTitle') }),
    ).toBeInTheDocument()

    fireEvent.click(await screen.findByRole('button', { name: /Goldener Ring/i }))
    await waitFor(() => {
      expect(cosmeticsApi.equipMyCosmetics).toHaveBeenCalledWith({ frame_id: 21 })
    })
    expect(useAuthStore.getState().user?.avatar_frame_url).toBe('/api/cosmetics/21/asset')
  })

  it('öffnet Banner- & Hintergrund-Galerie per Klick auf das Banner und speichert Banner', async () => {
    vi.mocked(cosmeticsApi.equipMyCosmetics).mockResolvedValue({
      items: [],
      equipped: {
        frame_id: null,
        banner_id: 31,
        background_id: null,
        avatar_frame_url: null,
        profile_banner_url: '/api/cosmetics/31/asset',
        profile_background_url: null,
      },
    })

    renderProfilTab()

    fireEvent.click(screen.getByRole('button', { name: t('profile.appearance.editBannerAria') }))
    expect(
      await screen.findByRole('heading', { name: t('profile.appearance.title') }),
    ).toBeInTheDocument()

    fireEvent.click(await screen.findByRole('button', { name: /Nordlicht Banner/i }))
    await waitFor(() => {
      expect(cosmeticsApi.equipMyCosmetics).toHaveBeenCalledWith({ banner_id: 31 })
    })
    expect(useAuthStore.getState().user?.profile_banner_url).toBe('/api/cosmetics/31/asset')
  })

  it('lädt die Kosmetikliste nach dem Ausrüsten nicht erneut', async () => {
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
    await waitFor(() => expect(cosmeticsApi.getMyCosmetics).toHaveBeenCalledTimes(1))

    fireEvent.click(screen.getByRole('button', { name: t('profile.appearance.editAvatarAria') }))
    fireEvent.click(await screen.findByRole('button', { name: /Goldener Ring/i }))
    await waitFor(() => {
      expect(cosmeticsApi.equipMyCosmetics).toHaveBeenCalledWith({ frame_id: 21 })
    })
    expect(cosmeticsApi.getMyCosmetics).toHaveBeenCalledTimes(1)
  })

  it('bearbeitet die Profilbeschreibung über den Bio-Dialog mit 500 Zeichen Limit', async () => {
    vi.mocked(socialApi.setOwnInfo).mockResolvedValue({
      text: 'Neuer Über-mich-Text',
      visibility: 'public',
      expires_at: null,
    })

    renderProfilTab()
    await screen.findByText('Zocke am liebsten Survival-Server.')

    fireEvent.click(screen.getByRole('button', { name: t('profile.bio.editButton') }))
    const textarea = await screen.findByLabelText(t('profile.bio.fieldLabel'))
    expect(textarea).toHaveAttribute('maxLength', '500')

    fireEvent.change(textarea, { target: { value: 'Neuer Über-mich-Text' } })
    fireEvent.click(screen.getByRole('button', { name: t('social.info.save') }))

    await waitFor(() => {
      expect(socialApi.setOwnInfo).toHaveBeenCalledWith({
        text: 'Neuer Über-mich-Text',
        visibility: 'public',
        dauer_sekunden: 0,
      })
    })
    expect(await screen.findByText('Neuer Über-mich-Text')).toBeInTheDocument()
  })

  it('springt vom Schaufenster über onOpenTab in Aktivität, Sammlung und Privatsphäre', async () => {
    const onOpenTab = vi.fn()
    renderProfilTab(true, onOpenTab)

    await screen.findByText('Erster Server')

    fireEvent.click(screen.getByRole('button', { name: t('profile.tabs.privacy') }))
    fireEvent.click(screen.getByRole('button', { name: t('profile.showcase.openActivity') }))
    fireEvent.click(screen.getByRole('button', { name: t('profile.showcase.openCollection') }))

    expect(onOpenTab).toHaveBeenCalledWith('privacy')
    expect(onOpenTab).toHaveBeenCalledWith('activity')
    expect(onOpenTab).toHaveBeenCalledWith('collection')
  })
})

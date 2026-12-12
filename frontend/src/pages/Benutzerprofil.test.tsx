/**
 * Die Profilseite eines anderen Kontos.
 *
 * Bis 09/2026 rief keine Oberfläche `getProfile` auf: Errungenschaften und
 * Nutzungszeit anderer waren nirgends zu sehen. Was die Seite zeigt, entscheidet
 * der Server; verborgen heißt 404, und die Seite sagt dann nicht, ob es das
 * Konto gibt.
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'

import { SanitizedApiError } from '@/api/client'
import type { PublicProfileResponse } from '@/api/social'
import i18n from '@/i18n'
import { useAuthStore } from '@/stores/authStore'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { Benutzerprofil } from './Benutzerprofil'

const { antwort, initiateCall } = vi.hoisted(() => ({
  antwort: { profil: null as PublicProfileResponse | null, fehler: null as Error | null },
  initiateCall: vi.fn(async () => undefined),
}))

vi.mock('@/api/social', () => ({
  getProfile: vi.fn(async () => {
    if (antwort.fehler) throw antwort.fehler
    return antwort.profil
  }),
  getFriends: vi.fn(async () => []),
  sendFriendRequest: vi.fn(async () => ({ id: 1, request_id: 1, status: 'pending', message: '' })),
}))

vi.mock('@/stores/useCallStore', () => ({
  useCallStore: { getState: () => ({ initiateCall }) },
}))

vi.mock('@/components/social/FunkenBadge', () => ({
  FunkenAbzeichen: () => null,
}))

function profil(teil: Partial<PublicProfileResponse> = {}): PublicProfileResponse {
  return {
    user_id: 7,
    username: 'mara',
    avatar_url: null,
    privacy: 'public',
    is_friend: false,
    member_since: '2026-03-01',
    info: { text: 'Im Feierabend', visibility: 'friends', expires_at: null },
    presence: { status: 'online', device_type: 'web', activity_label: null },
    stats: {
      total_achievements: 2,
      unlocked_achievements: 1,
      total_points: 30,
      earned_points: 10,
      active_time_seconds: 5400 + 600,
      active_time_by_category: { ai_chat: 5400, general: 600 },
      achievements_unlocked: 1,
      total_activity_seconds: 6000,
      categories: { ai_chat: 5400, general: 600 },
    },
    achievements: [
      { id: 'a', title: 'Erster Server', description: '', category: 'servers', points: 10, icon: 'server', unlocked: true },
      { id: 'b', title: 'Tausend Befehle', description: '', category: 'activity', points: 20, icon: 'zap', unlocked: false },
    ],
    ...teil,
  }
}

function zeige(pfad = '/user/7') {
  return render(
    <MemoryRouter initialEntries={[pfad]}>
      <Routes>
        <Route path="/user/:userId" element={<Benutzerprofil />} />
        <Route path="/chat" element={<p>Chat geöffnet</p>} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeAll(async () => {
  await i18n.changeLanguage('de')
})

beforeEach(() => {
  antwort.profil = profil()
  antwort.fehler = null
  initiateCall.mockClear()
  usePublicSettingsStore.setState({ ...DEFAULT_PUBLIC_SETTINGS, passes_enabled: true })
  useAuthStore.setState({ user: { id: 1, username: 'ich' } as never })
})

describe('Benutzerprofil', () => {
  it('findet das Profil auch ohne Routenparameter (Pontis)', async () => {
    // Pontis rendert die Oberfläche in einem MemoryRouter ohne `<Routes>`; dort
    // ist `useParams()` leer, obwohl die Adresse `/user/7` lautet. Bis
    // 27.10.2026 stand deshalb „Profil nicht verfügbar“.
    render(
      <MemoryRouter initialEntries={['/user/7']}>
        <Benutzerprofil />
      </MemoryRouter>,
    )

    expect(await screen.findByRole('heading', { name: 'mara' })).toBeInTheDocument()
  })

  it('zeigt Nutzungszeit je Bereich und nur die freigeschalteten Errungenschaften zuerst', async () => {
    zeige()
    expect(await screen.findByRole('heading', { name: 'mara' })).toBeInTheDocument()
    expect(screen.getByText(i18n.t('social.activityCategory.ai_chat'))).toBeInTheDocument()
    expect(screen.getByText(i18n.t('social.milestones.durationHours', { hours: 1, minutes: 30 }))).toBeInTheDocument()
    expect(screen.getByText('Erster Server')).toBeInTheDocument()
    expect(screen.queryByText('Tausend Befehle')).not.toBeInTheDocument()
    expect(screen.getByText(i18n.t('social.profile.memberSince', { date: 'März 2026' }))).toBeInTheDocument()
  })

  it('zeigt die Info unter dem Namen', async () => {
    zeige()
    expect(await screen.findByText('Im Feierabend')).toBeInTheDocument()
  })

  it('bietet Fremden keinen Anruf, aber Chat und Freundschaftsanfrage', async () => {
    zeige()
    await screen.findByRole('heading', { name: 'mara' })
    expect(screen.queryByText(i18n.t('social.profile.call'))).not.toBeInTheDocument()
    expect(screen.getByText(i18n.t('messenger.sendFriendRequest'))).toBeInTheDocument()
    fireEvent.click(screen.getByText(i18n.t('social.profile.chat')))
    expect(await screen.findByText('Chat geöffnet')).toBeInTheDocument()
  })

  it('ruft einen Freund an', async () => {
    antwort.profil = profil({ is_friend: true })
    zeige()
    fireEvent.click(await screen.findByText(i18n.t('social.profile.call')))
    await waitFor(() =>
      expect(initiateCall).toHaveBeenCalledWith({ userId: 7, username: 'mara', avatarUrl: null }, 'audio'),
    )
    // Der Videoknopf zeigt nur ein Symbol und nennt sich per aria-label und Kurzinfo.
    expect(screen.getByRole('button', { name: i18n.t('messenger.videoCall') })).toBeInTheDocument()
    expect(document.body.querySelectorAll('[title]')).toHaveLength(0)
  })

  it('sagt bei 404 nur „nicht verfügbar", ohne Namen', async () => {
    antwort.fehler = new SanitizedApiError('Benutzer nicht gefunden', { status: 404 })
    zeige()
    expect(await screen.findByText(i18n.t('social.profile.unavailableTitle'))).toBeInTheDocument()
    expect(screen.queryByText('mara')).not.toBeInTheDocument()
    expect(screen.queryByText(i18n.t('common.retry'))).not.toBeInTheDocument()
  })

  it('bietet bei anderen Fehlern einen neuen Versuch', async () => {
    antwort.fehler = new SanitizedApiError('Serverfehler', { status: 500 })
    zeige()
    expect(await screen.findByText(i18n.t('social.profile.loadFailed'))).toBeInTheDocument()
    antwort.fehler = null
    fireEvent.click(screen.getByText(i18n.t('common.retry')))
    expect(await screen.findByRole('heading', { name: 'mara' })).toBeInTheDocument()
  })

  it('übernimmt Info und Präsenz aus dem Echtzeitereignis', async () => {
    zeige()
    expect(await screen.findByText('Im Feierabend')).toBeInTheDocument()

    window.dispatchEvent(
      new CustomEvent('msm:sync-event', {
        detail: {
          type: 'friend_info_updated',
          friend_id: 7,
          info: { text: '🌙 Pause', expires_at: null, updated_at: null },
        },
      }),
    )
    expect(await screen.findByText('🌙 Pause')).toBeInTheDocument()

    window.dispatchEvent(
      new CustomEvent('msm:sync-event', {
        detail: {
          type: 'friend_presence_updated',
          friend_id: 7,
          presence: { status: 'away', device_type: 'desktop', client: 'mss', activity_key: null },
        },
      }),
    )
    expect(await screen.findByText(i18n.t('social.status.away'))).toBeInTheDocument()

    // Ein Ereignis zu einem anderen Konto lässt das offene Profil stehen.
    window.dispatchEvent(
      new CustomEvent('msm:sync-event', {
        detail: { type: 'friend_info_updated', friend_id: 8, info: { text: 'Fremd' } },
      }),
    )
    expect(screen.queryByText('Fremd')).not.toBeInTheDocument()
  })

  it('zeigt auf dem eigenen Profil „Profil bearbeiten“ statt Chat und Anruf', async () => {
    antwort.profil = profil({ user_id: 1, username: 'ich', is_friend: true })
    render(
      <MemoryRouter initialEntries={['/user/1']}>
        <Routes>
          <Route path="/user/:userId" element={<Benutzerprofil />} />
          <Route path="/profile" element={<p>Profileinstellungen</p>} />
        </Routes>
      </MemoryRouter>,
    )
    await screen.findByRole('heading', { name: 'ich' })
    expect(screen.queryByText(i18n.t('social.profile.chat'))).not.toBeInTheDocument()
    expect(screen.queryByText(i18n.t('social.profile.call'))).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: i18n.t('social.profile.edit') }))
    expect(await screen.findByText('Profileinstellungen')).toBeInTheDocument()
  })

  it('blendet verborgene Bereiche (Info, Nutzungszeit, Meilensteine) ohne Hinweis aus', async () => {
    antwort.profil = profil({
      info: null,
      presence: null,
      stats: null,
      achievements: null,
    })
    zeige()
    expect(await screen.findByRole('heading', { name: 'mara' })).toBeInTheDocument()
    expect(screen.queryByText('Im Feierabend')).not.toBeInTheDocument()
    expect(screen.queryByText(i18n.t('social.profile.activityTitle'))).not.toBeInTheDocument()
    expect(screen.queryByText(i18n.t('social.profile.achievementsTitle'))).not.toBeInTheDocument()
  })

  it('zeigt Konto-Level im Profilkopf und Pass- & Season-Karte bei aktivem Modul und gelieferter pass_summary', async () => {
    antwort.profil = profil({
      account_level: { account_level: 7, earned_points: 620, current_level_points: 20, next_level_points: 100 },
      pass_summary: {
        member_since_season: 'Season 1',
        completed_passes_count: 2,
        active_passes_count: 1,
        earned_rewards_count: 9,
        badges: [
          {
            reward_id: 1,
            reward_label: 'Saison-Pionier',
            season_name: 'Season 1',
            pass_title: 'Season 1 Pass',
            badge_key: 'pioneer',
            granted_at: '2026-12-01T00:00:00Z',
          },
        ],
      },
    })
    zeige()
    expect(await screen.findByText(i18n.t('social.profile.levelBadge', { level: 7 }))).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: i18n.t('social.profile.passesTitle') })).toBeInTheDocument()
    expect(screen.getByText(i18n.t('social.profile.passesSinceSeason', { season: 'Season 1' }))).toBeInTheDocument()
    expect(screen.getByText('Saison-Pionier')).toBeInTheDocument()
  })

  it('verbirgt Pass- & Season-Karte bei null pass_summary oder deaktiviertem Pass-Modul (Negativtest)', async () => {
    antwort.profil = profil({ pass_summary: null })
    const { unmount } = zeige()
    await screen.findByRole('heading', { name: 'mara' })
    expect(screen.queryByRole('heading', { name: i18n.t('social.profile.passesTitle') })).not.toBeInTheDocument()
    unmount()

    usePublicSettingsStore.setState({ ...DEFAULT_PUBLIC_SETTINGS, passes_enabled: false })
    antwort.profil = profil({
      pass_summary: {
        member_since_season: 'Season 1',
        completed_passes_count: 1,
        active_passes_count: 0,
        earned_rewards_count: 3,
        badges: [],
      },
    })
    zeige()
    await screen.findByRole('heading', { name: 'mara' })
    expect(screen.queryByRole('heading', { name: i18n.t('social.profile.passesTitle') })).not.toBeInTheDocument()
  })
})

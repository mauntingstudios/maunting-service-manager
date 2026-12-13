import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import i18n from '@/i18n'
import { SocialTab } from './SocialTab'
import * as socialApi from '@/api/social'

// Die Sprache festlegen: die Behauptungen unten prüfen deutsche Texte, und
// ohne diese Zeile entscheidet navigator.language der Testumgebung.
beforeAll(async () => {
  await i18n.changeLanguage('de')
})

vi.mock('@/api/social', () => ({
  getFriends: vi.fn(),
  getFriendRequests: vi.fn(),
  sendFriendRequest: vi.fn(),
  acceptFriendRequest: vi.fn(),
  declineFriendRequest: vi.fn(),
  removeFriend: vi.fn(),
}))

vi.mock('@/stores/toastStore', () => ({
  toast: {
    success: vi.fn(),
    error: vi.fn(),
  },
}))

describe('SocialTab (Profile page)', () => {
  beforeEach(() => {
    vi.clearAllMocks()

    vi.mocked(socialApi.getFriends).mockResolvedValue([
      {
        id: 101,
        user_id: 101,
        username: 'alice',
        avatar_url: null,
        status: 'accepted',
        is_requester: false,
        created_at: '2026-09-01T00:00:00Z',
        presence: {
          status: 'online',
          manual_status: 'auto',
          device_type: 'desktop',
          client: 'mss',
          activity_key: 'server',
        },
      },
    ])

    vi.mocked(socialApi.getFriendRequests).mockResolvedValue({
      incoming: [
        {
          id: 201,
          user_id: 201,
          username: 'bob',
          avatar_url: null,
          status: 'pending',
          is_requester: true,
          created_at: '2026-09-02T00:00:00Z',
          presence: null,
        },
      ],
      outgoing: [],
    })
  })

  it('rendert Freundesliste und Anfragen im eigenen Reiter ohne Privatsphäre-Ballast', async () => {
    render(
      <MemoryRouter>
        <SocialTab />
      </MemoryRouter>,
    )

    expect(screen.getByText(i18n.t('social.contacts.title'))).toBeInTheDocument()
    expect(screen.queryByText(i18n.t('social.milestones.title'))).not.toBeInTheDocument()
    expect(screen.queryByText(i18n.t('social.privacy.title'))).not.toBeInTheDocument()

    // Confirmed friend
    await waitFor(() => {
      expect(screen.getByText('alice')).toBeInTheDocument()
    })
    expect(screen.getByText(i18n.t('presence.aktivitaet.server'))).toBeInTheDocument()

    // Profil öffnen und Entfernen nennen sich per aria-label, nicht per nativem title.
    for (const knopf of [
      screen.getByRole('button', { name: i18n.t('social.profile.open', { name: 'alice' }) }),
      screen.getByRole('button', { name: i18n.t('social.contacts.remove') }),
    ]) {
      expect(knopf).not.toHaveAttribute('title')
    }

    // Incoming request lebt im Tab „Anfragen“
    fireEvent.click(screen.getByRole('tab', { name: i18n.t('social.contacts.tabRequests', { count: 1 }) }))
    expect(screen.getByText('bob')).toBeInTheDocument()
    expect(screen.getByText(i18n.t('social.contacts.pendingRequests', { count: 1 }))).toBeInTheDocument()
  })

  it('ermöglicht das Annehmen einer Freundschaftsanfrage', async () => {
    vi.mocked(socialApi.acceptFriendRequest).mockResolvedValueOnce({
      ok: true,
      status: 'accepted',
      message: 'Angenommen',
    })

    render(
      <MemoryRouter>
        <SocialTab />
      </MemoryRouter>,
    )

    fireEvent.click(await screen.findByRole('tab', { name: i18n.t('social.contacts.tabRequests', { count: 1 }) }))
    await waitFor(() => {
      expect(screen.getByText('bob')).toBeInTheDocument()
    })

    const acceptBtn = screen.getByRole('button', { name: i18n.t('social.contacts.accept') })
    fireEvent.click(acceptBtn)

    await waitFor(() => {
      expect(socialApi.acceptFriendRequest).toHaveBeenCalledWith(201)
    })
  })

  it('validiert das Hinzufügen von Freunden (ignoriert Whitespace und akzeptiert Benutzernamen)', async () => {
    vi.mocked(socialApi.sendFriendRequest).mockResolvedValueOnce({
      id: 1,
      request_id: 1,
      status: 'pending',
      message: 'Anfrage gesendet',
    })

    render(
      <MemoryRouter>
        <SocialTab />
      </MemoryRouter>,
    )

    const input = screen.getByPlaceholderText(i18n.t('social.contacts.usernamePlaceholder'))
    const submitBtn = screen.getByRole('button', { name: i18n.t('social.contacts.sendRequest') })

    // Whitespace only
    fireEvent.change(input, { target: { value: '   ' } })
    expect(submitBtn).toBeDisabled()
    fireEvent.click(submitBtn)
    expect(socialApi.sendFriendRequest).not.toHaveBeenCalled()

    // Valid username with special characters
    fireEvent.change(input, { target: { value: 'charlie_01-test' } })
    expect(submitBtn).not.toBeDisabled()
    fireEvent.click(submitBtn)

    await waitFor(() => {
      expect(socialApi.sendFriendRequest).toHaveBeenCalledWith('charlie_01-test')
    })
  })
})

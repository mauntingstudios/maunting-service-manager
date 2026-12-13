import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { Profile } from './Profile'
import i18n from '@/i18n'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'

vi.mock('@/api/client', () => ({ api: vi.fn() }))
vi.mock('./profile/ProfilTab', () => ({ ProfilTab: () => <div>inhalt:profil</div> }))
vi.mock('./profile/KontoTab', () => ({ KontoTab: () => <div>inhalt:konto</div> }))
vi.mock('./profile/AktivitaetTab', () => ({ AktivitaetTab: () => <div>inhalt:aktivitaet</div> }))
vi.mock('./profile/PasswordTab', () => ({ PasswordTab: () => <div>inhalt:passwort</div> }))
vi.mock('./profile/TwoFactorTab', () => ({ TwoFactorTab: () => <div>inhalt:2fa</div> }))
vi.mock('./profile/MessengerSicherheitTab', () => ({ MessengerSicherheitTab: () => <div>inhalt:messenger</div> }))
vi.mock('./profile/DevicesTab', () => ({ DevicesTab: () => <div>inhalt:geraete</div> }))
vi.mock('./profile/PrivatsphaereTab', () => ({ PrivatsphaereTab: () => <div>inhalt:privatsphaere</div> }))
vi.mock('./profile/SocialTab', () => ({ SocialTab: () => <div>inhalt:freunde</div> }))
vi.mock('./profile/VerbindungenTab', () => ({ VerbindungenTab: () => <div>inhalt:verbindungen</div> }))
vi.mock('./profile/AudioTab', () => ({ AudioTab: () => <div>inhalt:audio</div> }))
vi.mock('./profile/AiTab', () => ({ AiTab: () => <div>inhalt:ki</div> }))
vi.mock('./profile/DangerZoneTab', () => ({ DangerZoneTab: () => <div>inhalt:gefahr</div> }))

let suche = ''
function Adresse() {
  suche = useLocation().search
  return null
}

function renderProfile(pfad = '/profile') {
  return render(
    <MemoryRouter initialEntries={[pfad]}>
      <Profile />
      <Adresse />
    </MemoryRouter>,
  )
}

describe('Profile', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
    usePublicSettingsStore.setState({ social_enabled: true })
    usePermissionsStore.setState({
      me: {
        is_owner: true,
        role_id: null,
        role_name: null,
        global_keys: [],
        server_keys: {},
      },
      isLoading: false,
      error: null,
    })
  })

  it('trägt dieselbe Seitenhülle wie /settings: msm-page plus Abschnittsleiste', () => {
    const { container } = renderProfile()

    // Ohne msm-page verliert die Seite die Breitenbegrenzung aller anderen Panelseiten.
    expect(container.querySelector('.msm-page')).not.toBeNull()

    expect(screen.getByRole('heading', { level: 1, name: 'Profile' })).toBeInTheDocument()
    expect(screen.getByText('Your account')).toBeInTheDocument()
    const nav = screen.getByRole('navigation', { name: 'Profile' })
    expect(within(nav).getByText('Identity')).toBeInTheDocument()
  })

  it('zeigt den aktiven Abschnitt in der Leiste', () => {
    renderProfile()

    expect(screen.getByRole('tab', { name: 'Profile' })).toHaveAttribute('aria-selected', 'true')
  })

  it('entzerrt die Reiter inklusive Aktivität, Geräte und Privatsphäre und startet im Profil', () => {
    renderProfile()
    expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual([
      'Profile', 'Account', 'Activity', 'Collection', 'Security', 'Devices', 'Privacy', 'Social', 'Connections', 'Audio & video', 'AI', 'Danger zone',
    ])
    expect(screen.getByText('inhalt:profil')).toBeInTheDocument()
  })

  it('Geräte stehen als eigener Reiter bereit, getrennt von Passwort und 2FA', () => {
    renderProfile('/profile?tab=devices')

    expect(screen.getByText('inhalt:geraete')).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Devices' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.queryByText('inhalt:passwort')).toBeNull()
  })

  it.each([
    ['2fa', 'Security', ['inhalt:passwort', 'inhalt:2fa', 'inhalt:messenger']],
    ['password', 'Security', ['inhalt:passwort']],
    ['messenger', 'Security', ['inhalt:messenger']],
    ['devices', 'Devices', ['inhalt:geraete']],
    ['privacy', 'Privacy', ['inhalt:privatsphaere']],
    ['privatsphaere', 'Privacy', ['inhalt:privatsphaere']],
    ['account', 'Account', ['inhalt:konto']],
    ['social', 'Social', ['inhalt:freunde']],
    ['activity', 'Activity', ['inhalt:aktivitaet']],
    ['milestones', 'Activity', ['inhalt:aktivitaet']],
    ['linked', 'Connections', ['inhalt:verbindungen']],
    ['credentials', 'Connections', ['inhalt:verbindungen']],
  ])('Link ?tab=%s landet unter %s', (alt, reiter, inhalte) => {
    renderProfile(`/profile?tab=${alt}`)
    expect(screen.getByRole('tab', { name: reiter })).toHaveAttribute('aria-selected', 'true')
    for (const inhalt of inhalte) expect(screen.getByText(inhalt)).toBeInTheDocument()
  })

  it('ohne Social kein Soziales- oder Aktivitäts-Reiter und kein Messenger-PIN; der Link fällt auf Profil', () => {
    usePublicSettingsStore.setState({ social_enabled: false })
    renderProfile('/profile?tab=social')
    expect(screen.queryByRole('tab', { name: 'Social' })).toBeNull()
    expect(screen.queryByRole('tab', { name: 'Activity' })).toBeNull()
    expect(screen.getByRole('tab', { name: 'Profile' })).toHaveAttribute('aria-selected', 'true')
    fireEvent.click(screen.getByRole('tab', { name: 'Security' }))
    expect(screen.queryByText('inhalt:messenger')).toBeNull()
    fireEvent.click(screen.getByRole('tab', { name: 'Devices' }))
    // Geräte hängen an keinem Messenger: die Karten entscheiden selbst.
    expect(screen.getByText('inhalt:geraete')).toBeInTheDocument()
  })

  it('gruppiert die Abschnitte in Identität, Schutz, Arbeit und Gefahr', () => {
    renderProfile()
    const nav = screen.getByRole('navigation', { name: 'Profile' })
    for (const gruppe of ['Identity', 'Protection', 'Work', 'Danger']) {
      expect(within(nav).getByText(gruppe)).toBeInTheDocument()
    }
  })

  it('ein Klick auf einen Reiter schreibt ihn in die Adresse', () => {
    renderProfile()
    fireEvent.click(screen.getByRole('tab', { name: 'Connections' }))
    expect(suche).toBe('?tab=connections')
    expect(screen.getByText('inhalt:verbindungen')).toBeInTheDocument()
  })

  it('blendet Social, Audio & KI ohne passende Berechtigungen auch bei aktivem social_enabled aus', () => {
    usePublicSettingsStore.setState({ social_enabled: true })
    usePermissionsStore.setState({
      me: {
        is_owner: false,
        role_id: 2,
        role_name: 'user',
        global_keys: [],
        server_keys: {},
      },
      isLoading: false,
      error: null,
    })
    renderProfile('/profile?tab=security')
    expect(screen.queryByRole('tab', { name: 'Social' })).toBeNull()
    expect(screen.queryByRole('tab', { name: 'Activity' })).toBeNull()
    expect(screen.queryByRole('tab', { name: 'Audio & video' })).toBeNull()
    expect(screen.queryByRole('tab', { name: 'AI' })).toBeNull()
    expect(screen.queryByText('inhalt:messenger')).toBeNull()
    fireEvent.click(screen.getByRole('tab', { name: 'Devices' }))
    expect(screen.getByText('inhalt:geraete')).toBeInTheDocument()
  })
})

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const { listOrdersMock, listSubscriptionsMock, listInvoicesMock } = vi.hoisted(() => ({
  listOrdersMock: vi.fn(),
  listSubscriptionsMock: vi.fn(),
  listInvoicesMock: vi.fn(),
}))

vi.mock('@/api/client', () => ({ api: vi.fn() }))
vi.mock('@/api/shop', () => ({
  shopOrderApi: {
    listOrders: listOrdersMock,
    listSubscriptions: listSubscriptionsMock,
  },
  shopInvoiceApi: {
    list: listInvoicesMock,
  },
}))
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
vi.mock('./profile/DomainsTab', () => ({ DomainsTab: () => <div>inhalt:domains</div> }))
vi.mock('./profile/DangerZoneTab', () => ({ DangerZoneTab: () => <div>inhalt:gefahr</div> }))
vi.mock('@/shop/pages/konto/KontoBestellungen', () => ({ KontoBestellungen: () => <div>inhalt:bestellungen</div> }))
vi.mock('@/shop/pages/konto/KontoBestellungDetail', () => ({
  KontoBestellungDetail: ({ bestellungId }: { bestellungId: string }) => (
    <div>inhalt:bestellung:{bestellungId}</div>
  ),
}))
vi.mock('@/shop/pages/konto/KontoRechnungen', () => ({ KontoRechnungen: () => <div>inhalt:rechnungen</div> }))
vi.mock('@/shop/pages/konto/KontoZahlungsmethoden', () => ({
  KontoZahlungsmethoden: () => <div>inhalt:zahlungsmethoden</div>,
}))
vi.mock('@/shop/pages/konto/KontoAbos', () => ({ KontoAbos: () => <div>inhalt:abos</div> }))

import { Profile } from './Profile'
import i18n from '@/i18n'
import { useAuthStore } from '@/stores/authStore'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'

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
    listOrdersMock.mockReset().mockResolvedValue([])
    listSubscriptionsMock.mockReset().mockResolvedValue([])
    listInvoicesMock.mockReset().mockResolvedValue([])
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'owner', email: 'owner@example.com', is_owner: true } as never,
    })
    usePublicSettingsStore.setState({ social_enabled: true, shop_enabled: false })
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
      'Profile', 'Account', 'Activity', 'Collection', 'Security', 'Devices', 'Privacy', 'Social', 'Connections', 'Audio & video', 'AI', 'Domains', 'Danger zone',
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

  it('zeigt Bestellungen, Rechnungen, Zahlungsmethoden und Abos als eigene Shop-Gruppe im Profil', () => {
    usePublicSettingsStore.setState({ social_enabled: false, shop_enabled: true })
    renderProfile('/profile?tab=orders')

    expect(screen.getByText('inhalt:bestellungen')).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Orders' })).toHaveAttribute('aria-selected', 'true')
    const nav = screen.getByRole('navigation', { name: 'Profile' })
    expect(within(nav).getByText('Shop')).toBeInTheDocument()
    for (const reiter of ['Orders', 'Invoices', 'Payment methods', 'Subscriptions']) {
      expect(screen.getByRole('tab', { name: reiter })).toBeInTheDocument()
    }
    for (const [reiter, inhalt] of [
      ['Invoices', 'inhalt:rechnungen'],
      ['Payment methods', 'inhalt:zahlungsmethoden'],
      ['Subscriptions', 'inhalt:abos'],
    ]) {
      fireEvent.click(screen.getByRole('tab', { name: reiter }))
      expect(screen.getByText(inhalt)).toBeInTheDocument()
    }
  })

  it('öffnet ein Bestelldetail über die Adresse und wechselt von dort auf die anderen Reiter', () => {
    usePublicSettingsStore.setState({ social_enabled: false, shop_enabled: true })
    renderProfile('/profile?tab=orders&order=123')

    expect(screen.getByText('inhalt:bestellung:123')).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Orders' })).toHaveAttribute('aria-selected', 'true')
    fireEvent.click(screen.getByRole('tab', { name: 'Invoices' }))
    expect(suche).toBe('?tab=invoices')
    expect(screen.getByText('inhalt:rechnungen')).toBeInTheDocument()
  })

  it('blendet die Shop-Gruppe ohne aktiven Shop und ohne Belege aus und leitet ?tab=orders auf Profil', async () => {
    renderProfile('/profile?tab=orders')
    await waitFor(() => expect(listOrdersMock).toHaveBeenCalled())
    expect(screen.queryByRole('tab', { name: 'Orders' })).toBeNull()
    expect(screen.queryByText('inhalt:bestellungen')).toBeNull()
    expect(screen.getByRole('tab', { name: 'Profile' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByText('inhalt:profil')).toBeInTheDocument()
  })

  it('zeigt die Shop-Reiter bei deaktiviertem Shop sobald bestehende Belege vorliegen', async () => {
    listOrdersMock.mockResolvedValueOnce([{ id: 1, number: 'MSM-1' }])
    renderProfile('/profile?tab=orders')

    expect(await screen.findByRole('tab', { name: 'Orders' })).toBeInTheDocument()
    expect(await screen.findByText('inhalt:bestellungen')).toBeInTheDocument()
  })

  it.each([
    ['bestellungen', 'Orders', 'inhalt:bestellungen'],
    ['rechnungen', 'Invoices', 'inhalt:rechnungen'],
    ['zahlungsmethoden', 'Payment methods', 'inhalt:zahlungsmethoden'],
    ['abos', 'Subscriptions', 'inhalt:abos'],
  ])('alte Reiter-Adresse ?tab=%s landet unter %s', (alt, reiter, inhalt) => {
    usePublicSettingsStore.setState({ social_enabled: false, shop_enabled: true })
    renderProfile(`/profile?tab=${alt}`)
    expect(screen.getByRole('tab', { name: reiter })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByText(inhalt)).toBeInTheDocument()
  })

  it('zeigt dem Admin im Profil dieselben Reiter inklusive der Shop-Gruppe', () => {
    usePublicSettingsStore.setState({ social_enabled: true, shop_enabled: true })
    renderProfile()

    expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual([
      'Profile', 'Account', 'Activity', 'Collection', 'Security', 'Devices', 'Privacy', 'Social', 'Connections', 'Audio & video', 'AI', 'Domains', 'Orders', 'Invoices', 'Payment methods', 'Subscriptions', 'Danger zone',
    ])
  })

  it('zeigt im Profil in der Gruppe Arbeit den Reiter Domains', () => {
    renderProfile('/profile?tab=domains')
    expect(screen.getByRole('tab', { name: 'Domains' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByText('inhalt:domains')).toBeInTheDocument()
  })
})

/**
 * Der Boot-Ablauf des Hauptfensters: Konfiguration → Assistent oder Sitzung.
 *
 * Die KI-Seite selbst und die Glocke sind gemockt — sie haben eigene Tests
 * im Panel, und hier zaehlt nur die Weiche: wer landet wo, und was passiert,
 * wenn die stille Anmeldung scheitert.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { useAuthStore } from '@/stores/authStore'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { usePublicSettingsStore, DEFAULT_PUBLIC_SETTINGS } from '@/stores/publicSettingsStore'
import type { User } from '@/types'

const invokeMock = vi.fn()
vi.mock('@tauri-apps/api/core', () => ({
  invoke: (...args: unknown[]) => invokeMock(...args),
}))
type Listener = (event: { payload?: unknown }) => void
const eventListeners = new Map<string, Set<Listener>>()

function triggerTauriEvent(event: string, payload?: unknown) {
  const listeners = eventListeners.get(event)
  listeners?.forEach((cb) => cb({ payload }))
}

vi.mock('@tauri-apps/api/event', () => ({
  emit: vi.fn((event: string, payload?: unknown) => {
    triggerTauriEvent(event, payload)
    return Promise.resolve()
  }),
  listen: vi.fn((event: string, cb: Listener) => {
    if (!eventListeners.has(event)) {
      eventListeners.set(event, new Set())
    }
    eventListeners.get(event)!.add(cb)
    return Promise.resolve(() => {
      eventListeners.get(event)?.delete(cb)
    })
  }),
}))
vi.mock('@tauri-apps/plugin-autostart', () => ({
  enable: vi.fn(),
  disable: vi.fn(),
  isEnabled: vi.fn(() => Promise.resolve(false)),
}))
vi.mock('@tauri-apps/plugin-dialog', () => ({
  open: vi.fn(),
}))
// Die schweren Panel-Stuecke: hier zaehlt nur, DASS sie montiert werden.
vi.mock('@/pages/Ai', () => ({
  Ai: () => <div data-testid="ki-seite" />,
}))
// Die Server-Verwaltung sind die echten Panel-Seiten; hier zaehlt nur, welche
// davon unter welchem Pfad erscheint.
vi.mock('@/pages/Dashboard', () => ({
  Dashboard: () => <div data-testid="dashboard-seite" />,
}))
vi.mock('@/pages/Servers', () => ({
  Servers: () => <div data-testid="server-seite" />,
}))
vi.mock('@/pages/ServerDetail', () => ({
  ServerDetail: () => <div data-testid="server-detail-seite" />,
}))
vi.mock('@/pages/Users', () => ({
  Users: () => <div data-testid="benutzer-seite" />,
}))
vi.mock('@/pages/Roles', () => ({
  Roles: () => <div data-testid="rollen-seite" />,
}))
vi.mock('@/pages/Blueprints', () => ({
  Blueprints: () => <div data-testid="blueprints-seite" />,
}))
vi.mock('@/pages/AdminNodes', () => ({
  AdminNodes: () => <div data-testid="nodes-seite" />,
}))
vi.mock('@/pages/AdminAudit', () => ({
  AdminAudit: () => <div data-testid="audit-seite" />,
}))
vi.mock('@/pages/Settings', () => ({
  Settings: () => <div data-testid="panel-einstellungen-seite" />,
}))
vi.mock('@/pages/PanelBackups', () => ({
  PanelBackups: () => <div data-testid="panel-backups-seite" />,
}))
vi.mock('@/pages/PanelDatabase', () => ({
  PanelDatabase: () => <div data-testid="panel-datenbank-seite" />,
}))
vi.mock('@/pages/Docs', () => ({
  Docs: () => <div data-testid="hilfe-seite" />,
}))
vi.mock('@/docs/DocsEmbedded', () => ({
  DocsEmbedded: () => <div data-testid="dokumente-seite" />,
}))
vi.mock('@/pages/Messenger', () => ({
  Messenger: () => <div data-testid="messenger-seite" />,
}))
vi.mock('./vault/VaultView', () => ({
  VaultView: () => <div data-testid="tresor-seite" />,
}))
vi.mock('@/pages/Calendar', () => ({
  Calendar: () => <div data-testid="kalender-seite" />,
}))
vi.mock('@/pages/Notes', () => ({
  Notes: () => <div data-testid="notizen-seite" />,
}))
vi.mock('@/pages/Teams', () => ({
  Teams: () => <div data-testid="teams-seite" />,
}))
vi.mock('@/shop/pages/ShopPass', () => ({
  ShopPass: () => <div data-testid="paesse-seite" />,
}))
vi.mock('./Einstellungen', () => ({
  Einstellungen: ({ offline }: { offline?: boolean }) => (
    <div data-testid="einstellungen-seite" data-offline={String(Boolean(offline))} />
  ),
}))
vi.mock('@/components/ai/AiMemoryManager', () => ({
  AiMemoryManager: () => <div data-testid="gedaechtnis-seite" />,
}))
vi.mock('@/pages/profile/AiTab', () => ({
  AiTab: () => <div data-testid="gedaechtnis-seite" />,
}))
vi.mock('@/components/ai/AiRunNotice', () => ({
  AiRunNotice: () => null,
}))
// Der Ersatz muss selbst ein Hook sein: als blosse Funktion faellt nicht auf,
// wenn die App ihn nur unter einer Bedingung aufruft. Genau das liess die
// App bei jedem Netzwechsel abstuerzen, waehrend die Offline-Tests gruen waren.
vi.mock('@/hooks/useHasPermission', async (importOriginal) => {
  const { useRef } = await import('react')
  const actual = await importOriginal<typeof import('@/hooks/useHasPermission')>()
  return {
    ...actual,
    useHasPermission: () => {
      useRef(null)
      return true
    },
  }
})
// Der Splash wuerde jeden Test 10 Sekunden warten lassen.
vi.mock('./Splash', () => ({
  Splash: () => null,
}))
// Die Auftragsschleife pollt endlos — gemockt bleibt sie stumm. Womit sie
// aufgerufen wird, ist aber genau die Frage in einem der Tests unten.
const schleifeAktiv: boolean[] = []
vi.mock('./useAuftragsschleife', () => ({
  useAuftragsschleife: (aktiv: boolean) => {
    schleifeAktiv.push(aktiv)
    return null
  },
}))

import { abmelden } from './auth'
import { DesktopApp } from './DesktopApp'
import { setzeAccessToken } from './transport'

const BENUTZER: User = {
  id: 1,
  username: 'tester',
  email: 't@example.com',
  is_owner: false,
} as unknown as User

const LETZTE_ROUTE_KEY = 'mss:letzte_route'

/** Die App ist offline, ohne in den Tresor oder den Assistenten zu springen. */
async function erwarteOffline() {
  await waitFor(() => {
    expect(screen.getAllByText(i18n.t('common.offline')).length).toBeGreaterThan(0)
  })
}

function konfigMock(konfig: Record<string, unknown>) {
  invokeMock.mockImplementation((befehl: string) => {
    if (befehl === 'konfig_laden') return Promise.resolve(konfig)
    if (befehl === 'refresh_token_laden') return Promise.resolve('tresor-token')
    return Promise.resolve(null)
  })
}

describe('DesktopApp', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    invokeMock.mockReset()
    eventListeners.clear()
    schleifeAktiv.length = 0
    setzeAccessToken(null)
    localStorage.clear()
    usePublicSettingsStore.setState({ ...DEFAULT_PUBLIC_SETTINGS, isLoading: false, error: null })
    useAuthStore.setState({ user: null, isAuthenticated: false, isLoading: false })
  })

  it('ohne Einrichtung beginnt der Assistent beim Adress-Schritt', async () => {
    konfigMock({ backend_url: null, sandbox_pfad: null, eingerichtet: false })
    render(<DesktopApp />)
    await waitFor(() => {
      expect(screen.getByText(i18n.t('mss.wizard.adresseLabel'))).toBeInTheDocument()
    })
  })

  it('mit gueltigem Tresor-Token landet man in der Hauptansicht', async () => {
    konfigMock({
      backend_url: 'https://api.example.com',
      // Ein eingerichteter Sandbox-Ordner gehoert zu diesem Fall dazu: fehlt
      // er, bietet die App zuerst den Sandbox-Schritt an (siehe unten).
      sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
      eingerichtet: true,
    })
    vi.stubGlobal(
      'fetch',
      vi.fn((eingabe: RequestInfo | URL) => {
        const url = String(eingabe)
        if (url.includes('/auth/refresh')) {
          return Promise.resolve(
            new Response(JSON.stringify({ access_token: 'a', refresh_token: 'r' }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        }
        if (url.includes('/auth/me')) {
          return Promise.resolve(
            new Response(JSON.stringify(BENUTZER), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        }
        // Rechte-Refresh und alles Weitere: leer, aber gueltig.
        return Promise.resolve(
          new Response(JSON.stringify({ global_permissions: [], server_permissions: {} }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        )
      }),
    )

    render(<DesktopApp />)
    await waitFor(() => {
      // Wie im Web beginnt die App ohne gemerkte Ansicht in der Übersicht.
      expect(screen.getByTestId('dashboard-seite')).toBeInTheDocument()
    })
    expect(screen.getByRole('heading', { level: 1, name: i18n.t('nav.dashboard') })).toBeInTheDocument()
  })

  it('ohne Sandbox-Ordner bietet die App genau diesen Schritt noch einmal an', async () => {
    // Der Bestandsnutzer, dem `konfig.rs` beim Laden einen inzwischen
    // unzulaessigen Pfad vergessen hat. Das Feld dafuer gibt es nur im
    // Assistenten — kaeme der nicht wieder, verloere die KI ihren
    // Dateizugriff fuer immer, und ihre Absage („der Benutzer legt ihn fest")
    // verwiese ins Leere.
    konfigMock({ backend_url: 'https://api.example.com', sandbox_pfad: null, eingerichtet: true })
    vi.stubGlobal(
      'fetch',
      vi.fn((eingabe: RequestInfo | URL) => {
        const url = String(eingabe)
        if (url.includes('/auth/refresh')) {
          return Promise.resolve(
            new Response(JSON.stringify({ access_token: 'a', refresh_token: 'r' }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        }
        if (url.includes('/auth/me')) {
          return Promise.resolve(
            new Response(JSON.stringify(BENUTZER), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        }
        return Promise.resolve(
          new Response(JSON.stringify({ global_permissions: [], server_permissions: {} }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        )
      }),
    )

    render(<DesktopApp />)
    await waitFor(() => {
      expect(screen.getByText(i18n.t('mss.wizard.sandboxLabel'))).toBeInTheDocument()
    })
    // Nur dieser eine Schritt: die Kopplung ist laengst erledigt, ein zweiter
    // Code fuer einen Ordner waere absurd. Und wer nicht will, kommt vorbei.
    expect(screen.queryByText(i18n.t('mss.wizard.codeLabel'))).not.toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: i18n.t('mss.wizard.spaeterFestlegen') }),
    ).toBeInTheDocument()

    // Und waehrenddessen arbeitet der Rechner weiter. Das Wake-Word startet
    // die Sprachsitzung unabhaengig von diesem Schritt aus Rust; liefe die
    // Auftragsschleife hier nicht, koennte die KI reden, waehrend jeder
    // Werkzeugaufruf in die 60-Sekunden-Grenze laeuft und „nicht abgewartet"
    // meldet, obwohl ihn niemand abgeholt hat.
    expect(schleifeAktiv[schleifeAktiv.length - 1]).toBe(true)
  })

  it('vor der Anmeldung fragt der Rechner nicht nach Auftraegen', async () => {
    // Die Gegenprobe: ohne Kopplung gibt es kein Token, und jede Frage waere
    // ein 401 im Sekundentakt.
    konfigMock({ backend_url: null, sandbox_pfad: null, eingerichtet: false })
    render(<DesktopApp />)
    await waitFor(() => {
      expect(screen.getByText(i18n.t('mss.wizard.adresseLabel'))).toBeInTheDocument()
    })
    expect(schleifeAktiv[schleifeAktiv.length - 1]).toBe(false)
  })

  it('eine abgelehnte Rotation fuehrt zur Kopplung, nicht zu einer Passwortmaske', async () => {
    konfigMock({ backend_url: 'https://api.example.com', sandbox_pfad: null, eingerichtet: true })
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(new Response('{}', { status: 401 }))),
    )

    render(<DesktopApp />)
    await waitFor(() => {
      expect(screen.getByText(i18n.t('mss.wizard.codeLabel'))).toBeInTheDocument()
    })
    // Die Passwortstrecke ist geloescht, nicht versteckt.
    expect(screen.queryByLabelText(/passwor/i)).not.toBeInTheDocument()
  })

  it('nach dem Abmelden steht sofort wieder die Kopplung da, ohne Neustart', async () => {
    // Bis 5.0.3 fiel die App nach dem Abmelden in den Offline-Modus: Ohne
    // Tresor-Token meldete die stille Anmeldung „abgelehnt", und die Wache
    // im laufenden Betrieb deutete jede Ablehnung als vorübergehende Störung.
    let token: string | null = 'tresor-token'
    invokeMock.mockImplementation((befehl: string) => {
      if (befehl === 'konfig_laden') {
        return Promise.resolve({
          backend_url: 'https://api.example.com',
          sandbox_pfad: 'C:\Users\tester\MSS-Sandbox',
          eingerichtet: true,
        })
      }
      if (befehl === 'refresh_token_laden') return Promise.resolve(token)
      if (befehl === 'refresh_token_loeschen') {
        token = null
        return Promise.resolve(null)
      }
      return Promise.resolve(null)
    })
    vi.stubGlobal(
      'fetch',
      vi.fn((eingabe: RequestInfo | URL) => {
        const url = String(eingabe)
        if (url.includes('/auth/refresh')) {
          return Promise.resolve(
            new Response(JSON.stringify({ access_token: 'a', refresh_token: 'r' }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        }
        if (url.includes('/auth/me')) {
          return Promise.resolve(
            new Response(JSON.stringify(BENUTZER), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        }
        return Promise.resolve(
          new Response(JSON.stringify({ global_permissions: [], server_permissions: {} }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        )
      }),
    )

    render(<DesktopApp />)
    await waitFor(() => {
      expect(screen.getByTestId('dashboard-seite')).toBeInTheDocument()
    })
    // Derselbe Aufruf wie der Eintrag im Profilmenue.
    await act(async () => {
      await abmelden()
    })

    await waitFor(() => {
      expect(screen.getByText(i18n.t('mss.wizard.codeLabel'))).toBeInTheDocument()
    })
    expect(screen.queryByText(i18n.t('common.offline'))).not.toBeInTheDocument()
  })

  it('auch offline fuehrt Abmelden sofort zur Kopplung', async () => {
    // Offline pruefte die App nur alle 20 Sekunden nach. Genau dort landet ein
    // Geraet, dem das Panel den Zugang entzogen hat — und wer sich dann
    // abmeldet, stand bis 5.0.3 weiter in der Hauptansicht.
    let token: string | null = 'tresor-token'
    invokeMock.mockImplementation((befehl: string) => {
      if (befehl === 'konfig_laden') {
        return Promise.resolve({
          backend_url: 'https://api.example.com',
          sandbox_pfad: 'C:\Users\tester\MSS-Sandbox',
          eingerichtet: true,
        })
      }
      if (befehl === 'refresh_token_laden') return Promise.resolve(token)
      if (befehl === 'refresh_token_loeschen') {
        token = null
        return Promise.resolve(null)
      }
      return Promise.resolve(null)
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new TypeError('Failed to fetch (Offline / Flugmodus)'))),
    )

    render(<DesktopApp />)
    await erwarteOffline()
    await act(async () => {
      await abmelden()
    })

    await waitFor(() => {
      expect(screen.getByText(i18n.t('mss.wizard.codeLabel'))).toBeInTheDocument()
    })
  })

  it('beim Start ohne Internet/Server erreichbar oeffnet die App direkt den Offline-Modus', async () => {
    konfigMock({
      backend_url: 'https://api.example.com',
      sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
      eingerichtet: true,
    })
    // Server antwortet gar nicht / Offline
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new TypeError('Failed to fetch (Offline / Flugmodus)'))),
    )

    render(<DesktopApp />)
    // Landet direkt in der Hauptansicht (bereit), nicht im Wizard. Die zuletzt
    // offene oder die Standardroute bleibt stehen; nur der Offline-Hinweis kommt.
    await erwarteOffline()
    expect(screen.queryByText(i18n.t('mss.wizard.codeLabel'))).not.toBeInTheDocument()
  })

  it('erfolgreicher Refresh mit verzoegertem/fehlgeschlagenem checkAuth faellt nicht in Kopplung', async () => {
    konfigMock({
      backend_url: 'https://api.example.com',
      sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
      eingerichtet: true,
    })
    // Refresh gelingt (Token im Tresor gueltig), aber /auth/me scheitert (z.B. Timeout/Netzwerkabbruch)
    vi.stubGlobal(
      'fetch',
      vi.fn((eingabe: RequestInfo | URL) => {
        const url = String(eingabe)
        if (url.includes('/auth/refresh')) {
          return Promise.resolve(
            new Response(JSON.stringify({ access_token: 'valid-a', refresh_token: 'valid-r' }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        }
        return Promise.reject(new TypeError('Network dropped after token refresh'))
      }),
    )

    render(<DesktopApp />)
    // Bleibt in bereit (Offline-Modus), keine Kopplungs-Maske und kein Tresor-Zwang.
    await erwarteOffline()
    expect(screen.queryByText(i18n.t('mss.wizard.codeLabel'))).not.toBeInTheDocument()
  })

  it('blockiert den Kaltstart nicht mit Zwangs-Updates oder automatischem Neustart', async () => {
    invokeMock.mockImplementation((befehl: string) => {
      if (befehl === 'konfig_laden') {
        return Promise.resolve({
          backend_url: 'https://api.example.com',
          sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
          eingerichtet: true,
        })
      }
      if (befehl === 'refresh_token_laden') return Promise.resolve('tresor-token')
      return Promise.resolve(null)
    })
    vi.stubGlobal(
      'fetch',
      vi.fn((eingabe: RequestInfo | URL) => {
        const url = String(eingabe)
        if (url.includes('/auth/refresh')) {
          return Promise.resolve(
            new Response(JSON.stringify({ access_token: 'a', refresh_token: 'r' }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        }
        if (url.includes('/auth/me')) {
          return Promise.resolve(
            new Response(JSON.stringify(BENUTZER), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        }
        return Promise.resolve(
          new Response(JSON.stringify({ global_permissions: [], server_permissions: {} }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        )
      }),
    )

    render(<DesktopApp />)

    await waitFor(() => {
      expect(screen.getByTestId('dashboard-seite')).toBeInTheDocument()
    })
    expect(invokeMock).not.toHaveBeenCalledWith('update_installieren')
    expect(invokeMock).not.toHaveBeenCalledWith('app_neu_starten')
  })

  it('stellt die gemerkte letzte Ansicht aus dem localStorage wieder her', async () => {
    localStorage.setItem('mss:letzte_route', '/kalender')
    konfigMock({
      backend_url: 'https://api.example.com',
      sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
      eingerichtet: true,
    })
    vi.stubGlobal(
      'fetch',
      vi.fn((eingabe: RequestInfo | URL) => {
        const url = String(eingabe)
        if (url.includes('/auth/refresh')) {
          return Promise.resolve(
            new Response(JSON.stringify({ access_token: 'a', refresh_token: 'r' }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        }
        if (url.includes('/auth/me')) {
          return Promise.resolve(
            new Response(JSON.stringify(BENUTZER), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        }
        return Promise.resolve(
          new Response(JSON.stringify({ global_permissions: ['calendar.use', 'ai.calendar.use'], server_permissions: {} }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        )
      }),
    )

    render(<DesktopApp />)

    await waitFor(() => {
      // In der Kalenderansicht wird nicht die KI-Seite gerendert
      expect(screen.queryByTestId('ki-seite')).not.toBeInTheDocument()
    })
  })

  it('bereitet Updates still vor und fordert erst als fertiges Update zum Neustart auf', async () => {
    invokeMock.mockImplementation((befehl: string) => {
      if (befehl === 'konfig_laden') {
        return Promise.resolve({
          backend_url: 'https://api.example.com',
          sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
          eingerichtet: true,
        })
      }
      if (befehl === 'refresh_token_laden') return Promise.resolve('tresor-token')
      if (befehl === 'update_pruefen') {
        return Promise.resolve({
          verfuegbar: true,
          neue_version: '4.3.4',
          aktuelle_version: '4.3.3',
          download_url: null,
          notizen: null,
          ist_android: false,
        })
      }
      if (befehl === 'update_herunterladen') return Promise.resolve()
      if (befehl === 'update_installieren') return Promise.resolve()
      return Promise.resolve(null)
    })
    vi.stubGlobal(
      'fetch',
      vi.fn((eingabe: RequestInfo | URL) => {
        const url = String(eingabe)
        if (url.includes('/auth/refresh')) {
          return Promise.resolve(
            new Response(JSON.stringify({ access_token: 'a', refresh_token: 'r' }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        }
        if (url.includes('/auth/me')) {
          return Promise.resolve(
            new Response(JSON.stringify(BENUTZER), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        }
        return Promise.resolve(
          new Response(JSON.stringify({ global_permissions: [], server_permissions: {} }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        )
      }),
    )

    render(<DesktopApp />)

    await waitFor(() => {
      expect(screen.getByTestId('dashboard-seite')).toBeInTheDocument()
      expect(eventListeners.get('updater:bereit')?.size).toBeGreaterThan(0)
    })

    // Eine nur „verfügbare“ Version wird unter Windows nicht beworben: Rust
    // lädt still im Hintergrund, die Oberfläche fragt nichts ab.
    await act(async () => {
      triggerTauriEvent('updater:verfuegbar', { version: '4.3.4' })
    })
    expect(screen.queryByRole('button', { name: /version 4\.3\.4/i })).not.toBeInTheDocument()
    expect(invokeMock).not.toHaveBeenCalledWith('update_herunterladen')
    expect(invokeMock).not.toHaveBeenCalledWith('update_installieren')

    // Fertig vorbereitet: das Badge bietet nur noch den Neustart an.
    await act(async () => {
      triggerTauriEvent('updater:bereit', { version: '4.3.4' })
    })
    const knopf = await screen.findByRole('button', { name: /version 4\.3\.4 ist einsatzbereit/i })
    fireEvent.click(knopf)
    await waitFor(() => {
      expect(invokeMock).toHaveBeenCalledWith('update_installieren')
    })
    expect(invokeMock).not.toHaveBeenCalledWith('update_herunterladen')
  })

  it('zeigt im Offline-Modus nur Tresor, Notizen und Kalender und behält den lokalen Account', async () => {
    localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
    useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })

    konfigMock({
      backend_url: 'https://api.example.com',
      sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
      eingerichtet: true,
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new TypeError('Failed to fetch (Offline / Flugmodus)'))),
    )

    render(<DesktopApp />)

    // Offline gibt es keine KI: die App wechselt in den ersten erlaubten Bereich,
    // und die Kopfzeile nennt ihn. Bis 04.10.2026 erwartete der Test hier noch
    // den Namen des Assistenten und war nur grün, wenn er den Moment vor dem
    // Wechsel traf (auf dem Release-Runner rot).
    await erwarteOffline()

    // Nur Tresor, Notizen und Kalender stehen in der Navigation
    const navigation = screen.getByRole('navigation', { name: i18n.t('mss.app.bereiche') })
    for (const bereich of ['mss.app.tresor', 'mss.app.kalender', 'mss.app.notizen']) {
      expect(within(navigation).getByRole('button', { name: i18n.t(bereich) })).toBeInTheDocument()
    }

    // Singra, Messenger und Gedächtnis sind offline ausgeblendet
    expect(within(navigation).queryByRole('button', { name: i18n.t('mss.app.ki') })).not.toBeInTheDocument()
    expect(within(navigation).queryByRole('button', { name: i18n.t('mss.app.messenger') })).not.toBeInTheDocument()
    expect(within(navigation).queryByRole('button', { name: i18n.t('mss.app.gedaechtnis') })).not.toBeInTheDocument()
    expect(screen.queryByTestId('ki-seite')).not.toBeInTheDocument()
    expect(screen.queryByTestId('messenger-seite')).not.toBeInTheDocument()

    // Der lokale Account bleibt angemeldet
    expect(useAuthStore.getState().user).toEqual(BENUTZER)
    expect(localStorage.getItem('msm_cached_user')).not.toBeNull()
  })

  it('zeigt den Messenger-Reiter online und rendert die Messenger-Seite beim Navigieren zu /chat', async () => {
    localStorage.setItem(LETZTE_ROUTE_KEY, '/chat')
    localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
    useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })

    konfigMock({
      backend_url: 'https://api.example.com',
      sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
      eingerichtet: true,
    })

    vi.stubGlobal(
      'fetch',
      vi.fn((eingabe: RequestInfo | URL) => {
        const url = String(eingabe)
        if (url.includes('/auth/refresh')) {
          return Promise.resolve(
            new Response(JSON.stringify({ access_token: 'a', refresh_token: 'r' }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        }
        if (url.includes('/auth/me')) {
          return Promise.resolve(
            new Response(JSON.stringify(BENUTZER), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        }
        return Promise.resolve(new Response('{}', { status: 200 }))
      }),
    )

    render(<DesktopApp />)

    await waitFor(() => {
      expect(screen.getByTestId('messenger-seite')).toBeInTheDocument()
      // Die Kopfzeile nennt den offenen Bereich; bis 02.10.2026 stand dort immer der Assistent.
      expect(screen.getByRole('heading', { level: 1, name: i18n.t('mss.app.messenger') })).toBeInTheDocument()
    })
    expect(screen.queryByRole('heading', { level: 1, name: 'Singra' })).toBeNull()
  })

  it('zeigt das Beta-Badge von Maunting Docs am Titel und im mobilen Menü', async () => {
    localStorage.setItem(LETZTE_ROUTE_KEY, '/dokumente')
    localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
    useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })
    konfigMock({ backend_url: 'https://api.example.com', sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox', eingerichtet: true })
    vi.stubGlobal('fetch', vi.fn((eingabe: RequestInfo | URL) => {
      const url = String(eingabe)
      if (url.includes('/auth/refresh')) return Promise.resolve(new Response(JSON.stringify({ access_token: 'a', refresh_token: 'r' }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
      if (url.includes('/auth/me')) return Promise.resolve(new Response(JSON.stringify(BENUTZER), { status: 200, headers: { 'Content-Type': 'application/json' } }))
      return Promise.resolve(new Response('{}', { status: 200 }))
    }))

    render(<DesktopApp />)

    await screen.findByTestId('dokumente-seite')
    const titel = screen.getByRole('heading', { level: 1, name: i18n.t('mss.app.dokumente') })
    expect(titel.parentElement).toHaveTextContent(i18n.t('docs.betaBadge'))

    fireEvent.click(screen.getByRole('button', { name: i18n.t('mss.app.menueOeffnen') }))
    const mobilNavigation = screen.getAllByRole('navigation', { name: i18n.t('mss.app.bereiche') }).at(-1)!
    const docsButton = within(mobilNavigation).getByRole('button', { name: new RegExp(i18n.t('mss.app.dokumente')) })
    expect(within(docsButton).getByText(i18n.t('docs.betaBadge'))).toBeInTheDocument()
  })

  it('setzt in Kopfzeile und Navigation kein natives title; inaktive Reiter nennen ihren Namen per Kurzinfo', async () => {
    // Im Emulator (02.10.2026) zeigten die Reiter und die Glocke Tooltips des
    // Betriebssystems statt eines Bausteins der Design-DNA.
    localStorage.setItem(LETZTE_ROUTE_KEY, '/chat')
    localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
    useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })
    konfigMock({
      backend_url: 'https://api.example.com',
      sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
      eingerichtet: true,
    })
    vi.stubGlobal(
      'fetch',
      vi.fn((eingabe: RequestInfo | URL) => {
        const url = String(eingabe)
        if (url.includes('/auth/refresh')) {
          return Promise.resolve(new Response(JSON.stringify({ access_token: 'a', refresh_token: 'r' }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
        }
        if (url.includes('/auth/me')) {
          return Promise.resolve(new Response(JSON.stringify(BENUTZER), { status: 200, headers: { 'Content-Type': 'application/json' } }))
        }
        return Promise.resolve(new Response('{}', { status: 200 }))
      }),
    )

    render(<DesktopApp />)

    const navigation = await screen.findByRole('navigation', { name: i18n.t('mss.app.bereiche') })
    const kopf = navigation.closest('header')!
    await waitFor(() => expect(within(kopf).getByRole('button', { name: i18n.t('mss.app.kalender') })).toBeInTheDocument())
    expect(kopf.querySelectorAll('[title]')).toHaveLength(0)

    const kalender = within(navigation).getByRole('button', { name: i18n.t('mss.app.kalender') })
    const blase = kalender.parentElement!.querySelector(':scope > [data-kurzinfo]')
    expect(blase).toHaveAttribute('data-kurzinfo', i18n.t('mss.app.kalender'))
    expect(blase).toHaveClass('xl:!hidden')
  })

  describe('Server-Verwaltung', () => {
    /** Antworten, die eine angemeldete Sitzung mit Panel-Rechten nachstellen. */
    function panelFetch(me: Record<string, unknown>) {
      return vi.fn((eingabe: RequestInfo | URL) => {
        const url = String(eingabe)
        const json = (daten: unknown) =>
          Promise.resolve(
            new Response(JSON.stringify(daten), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        if (url.includes('/auth/refresh')) return json({ access_token: 'a', refresh_token: 'r' })
        if (url.includes('/auth/me')) return json(BENUTZER)
        if (url.includes('/permissions/me')) return json(me)
        return json({})
      })
    }

    const BETREIBER = {
      is_owner: true,
      role_id: 1,
      role_name: 'Owner',
      global_keys: [],
      server_keys: {},
    }

    it('öffnet die Übersicht und führt über Reiter und Mehr-Menü zu den Panel-Seiten', async () => {
      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })
      vi.stubGlobal('fetch', panelFetch(BETREIBER))

      render(<DesktopApp />)

      await waitFor(() => {
        expect(screen.getByTestId('dashboard-seite')).toBeInTheDocument()
      })
      expect(screen.getByRole('heading', { level: 1, name: i18n.t('nav.dashboard') })).toBeInTheDocument()

      fireEvent.click(screen.getByRole('tab', { name: i18n.t('nav.servers') }))
      await waitFor(() => {
        expect(screen.getByTestId('server-seite')).toBeInTheDocument()
      })
      expect(screen.getByRole('heading', { level: 1, name: i18n.t('nav.servers') })).toBeInTheDocument()

      // Administration und Panel liegen im „Mehr“-Menü.
      fireEvent.click(screen.getByRole('button', { name: i18n.t('mss.dashboard.mehr') }))
      const benutzer = await screen.findByRole('menuitem', { name: i18n.t('nav.users') })
      fireEvent.click(benutzer)
      await waitFor(() => {
        expect(screen.getByTestId('benutzer-seite')).toBeInTheDocument()
      })
      expect(screen.getByRole('heading', { level: 1, name: i18n.t('nav.users') })).toBeInTheDocument()
    })

    it('öffnet eine gemerkte Server-Detailseite und führt mit dem Zurück-Pfeil zur Liste', async () => {
      localStorage.setItem(LETZTE_ROUTE_KEY, '/servers/7')
      localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
      useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })
      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })
      vi.stubGlobal('fetch', panelFetch(BETREIBER))

      render(<DesktopApp />)

      await waitFor(() => {
        expect(screen.getByTestId('server-detail-seite')).toBeInTheDocument()
      })
      // Die Kopfzeile nennt die Liste, aus der die Seite kommt.
      expect(screen.getByRole('heading', { level: 1, name: i18n.t('nav.servers') })).toBeInTheDocument()

      fireEvent.click(screen.getByRole('button', { name: i18n.t('common.back') }))
      await waitFor(() => {
        expect(screen.getByTestId('server-seite')).toBeInTheDocument()
      })
      expect(screen.queryByRole('button', { name: i18n.t('common.back') })).not.toBeInTheDocument()
    })

    it('blendet die Server-Verwaltung offline aus dem Menü aus, ohne die offene Seite zu verwerfen', async () => {
      localStorage.setItem(LETZTE_ROUTE_KEY, '/servers')
      localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
      useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })
      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })
      vi.stubGlobal(
        'fetch',
        vi.fn(() => Promise.reject(new TypeError('Failed to fetch (Offline / Flugmodus)'))),
      )

      render(<DesktopApp />)

      await erwarteOffline()
      // Kein Rauswurf: die offene Seite mit ihren Eingaben bleibt stehen.
      expect(screen.getByTestId('server-seite')).toBeInTheDocument()

      // Der Einstieg in die Server-Verwaltung ist offline zu.
      const navigation = screen.getByRole('navigation', { name: i18n.t('mss.app.bereiche') })
      expect(within(navigation).queryByRole('button', { name: i18n.t('nav.dashboard') })).not.toBeInTheDocument()
    })
  })

  describe('Hilfe', () => {
    function hilfeFetch() {
      return vi.fn((eingabe: RequestInfo | URL) => {
        const url = String(eingabe)
        const json = (daten: unknown) =>
          Promise.resolve(
            new Response(JSON.stringify(daten), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        if (url.includes('/auth/refresh')) return json({ access_token: 'a', refresh_token: 'r' })
        if (url.includes('/auth/me')) return json(BENUTZER)
        return json({})
      })
    }

    it('zeigt den Hilfe-Reiter hinter Teams und öffnet die Dokumentation', async () => {
      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })
      vi.stubGlobal('fetch', hilfeFetch())

      render(<DesktopApp />)

      const navigation = await screen.findByRole('navigation', { name: i18n.t('mss.app.bereiche') })
      const hilfe = within(navigation).getByRole('button', { name: i18n.t('nav.docs') })
      const reiter = within(navigation).getAllByRole('button')
      const teams = within(navigation).getByRole('button', { name: i18n.t('teams.title') })
      expect(reiter.indexOf(hilfe)).toBeGreaterThan(reiter.indexOf(teams))

      fireEvent.click(hilfe)
      await waitFor(() => {
        expect(screen.getByTestId('hilfe-seite')).toBeInTheDocument()
      })
      expect(screen.getByRole('heading', { level: 1, name: i18n.t('nav.docs') })).toBeInTheDocument()
    })

    it('blendet die Hilfe ohne Netz aus', async () => {
      localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
      useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })
      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })
      vi.stubGlobal(
        'fetch',
        vi.fn(() => Promise.reject(new TypeError('Failed to fetch (Offline / Flugmodus)'))),
      )

      render(<DesktopApp />)

      await erwarteOffline()
      const navigation = screen.getByRole('navigation', { name: i18n.t('mss.app.bereiche') })
      expect(within(navigation).queryByRole('button', { name: i18n.t('nav.docs') })).not.toBeInTheDocument()
    })

    it('zeigt Hilfe auch normalen Nutzern ohne Betreiberrechte, aber keinen Pässe-Reiter bei aktivem Shop', async () => {
      const normalerNutzer = { ...BENUTZER, is_owner: false } as User
      usePublicSettingsStore.setState({ ...DEFAULT_PUBLIC_SETTINGS, shop_enabled: true, passes_enabled: true })
      usePermissionsStore.setState({
        me: { is_owner: false, role_id: 2, role_name: 'User', global_keys: ['passes.use'], server_keys: {} },
        isLoading: false,
        error: null,
      })
      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })
      vi.stubGlobal(
        'fetch',
        vi.fn((eingabe: RequestInfo | URL) => {
          const url = String(eingabe)
          const json = (daten: unknown) =>
            Promise.resolve(
              new Response(JSON.stringify(daten), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            )
          if (url.includes('/auth/refresh')) return json({ access_token: 'a', refresh_token: 'r' })
          if (url.includes('/auth/me')) return json(normalerNutzer)
          if (url.includes('/settings/public')) return json({ ...DEFAULT_PUBLIC_SETTINGS, shop_enabled: true, passes_enabled: true })
          return json({})
        }),
      )

      render(<DesktopApp />)

      const navigation = await screen.findByRole('navigation', { name: i18n.t('mss.app.bereiche') })
      expect(within(navigation).getByRole('button', { name: i18n.t('nav.docs') })).toBeInTheDocument()
      expect(within(navigation).queryByRole('button', { name: i18n.t('nav.passes') })).not.toBeInTheDocument()
    })

    it('zeigt den Pässe-Reiter als Fallback, wenn der Shop aus aber Pässe aktiviert sind', async () => {
      const normalerNutzer = { ...BENUTZER, is_owner: false } as User
      usePublicSettingsStore.setState({ ...DEFAULT_PUBLIC_SETTINGS, shop_enabled: false, passes_enabled: true })
      usePermissionsStore.setState({
        me: { is_owner: false, role_id: 2, role_name: 'User', global_keys: ['passes.use'], server_keys: {} },
        isLoading: false,
        error: null,
      })
      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })
      vi.stubGlobal(
        'fetch',
        vi.fn((eingabe: RequestInfo | URL) => {
          const url = String(eingabe)
          const json = (daten: unknown) =>
            Promise.resolve(
              new Response(JSON.stringify(daten), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            )
          if (url.includes('/auth/refresh')) return json({ access_token: 'a', refresh_token: 'r' })
          if (url.includes('/auth/me')) return json(normalerNutzer)
          if (url.includes('/settings/public')) return json({ ...DEFAULT_PUBLIC_SETTINGS, shop_enabled: false, passes_enabled: true })
          return json({})
        }),
      )

      render(<DesktopApp />)

      const navigation = await screen.findByRole('navigation', { name: i18n.t('mss.app.bereiche') })
      expect(within(navigation).getByRole('button', { name: i18n.t('nav.passes') })).toBeInTheDocument()
    })
  })

  describe('Negativtests & Missbrauchsschutz im Offline-Modus', () => {
    it('öffnet beim Start im Offline-Modus die gespeicherte KI-Route statt des Tresors', async () => {
      localStorage.setItem(LETZTE_ROUTE_KEY, '/ai')
      localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
      useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })

      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })

      vi.stubGlobal(
        'fetch',
        vi.fn(() => Promise.reject(new TypeError('Failed to fetch (Offline)'))),
      )

      render(<DesktopApp />)

      await erwarteOffline()
      expect(screen.queryByTestId('tresor-seite')).not.toBeInTheDocument()
      expect(localStorage.getItem(LETZTE_ROUTE_KEY)).toBe('/ai')
    })

    it('öffnet beim Start im Offline-Modus das gespeicherte Gedächtnis statt des Tresors', async () => {
      localStorage.setItem(LETZTE_ROUTE_KEY, '/gedaechtnis')
      localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
      useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })

      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })

      vi.stubGlobal(
        'fetch',
        vi.fn(() => Promise.reject(new TypeError('Failed to fetch (Offline)'))),
      )

      render(<DesktopApp />)

      await waitFor(() => {
        expect(screen.getByTestId('gedaechtnis-seite')).toBeInTheDocument()
      })
      expect(screen.queryByTestId('tresor-seite')).not.toBeInTheDocument()
    })

    it('stellt die zuletzt offene Chat-Route samt Kontakt wieder her', async () => {
      localStorage.setItem(LETZTE_ROUTE_KEY, '/chat?kontakt=42')
      localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
      useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })

      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })
      vi.stubGlobal(
        'fetch',
        vi.fn(() => Promise.resolve(new Response('{}', { status: 200 }))),
      )

      render(<DesktopApp />)

      await waitFor(() => {
        expect(screen.getByTestId('messenger-seite')).toBeInTheDocument()
      })
      expect(localStorage.getItem(LETZTE_ROUTE_KEY)).toContain('?kontakt=42')
    })

    it('öffnet beim Start im Offline-Modus die zuletzt offenen Einstellungen, im Offline-Zustand', async () => {
      // Bis 5.1.1 schob die App hier auf den Tresor: Audio, Wake-Word und
      // Hotkeys waren ohne Panel nicht zu erreichen, obwohl sie auf dem Gerät leben.
      localStorage.setItem(LETZTE_ROUTE_KEY, '/einstellungen')
      localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
      useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })

      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })

      vi.stubGlobal(
        'fetch',
        vi.fn(() => Promise.reject(new TypeError('Failed to fetch (Offline)'))),
      )

      render(<DesktopApp />)

      await waitFor(() => {
        expect(screen.getByTestId('einstellungen-seite')).toHaveAttribute('data-offline', 'true')
      })
      expect(screen.getByText('Offline')).toBeInTheDocument()
      expect(screen.queryByTestId('tresor-seite')).not.toBeInTheDocument()
    })

    it('erreicht die Einstellungen offline über das Profilmenü', async () => {
      localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
      useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })

      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })

      vi.stubGlobal(
        'fetch',
        vi.fn(() => Promise.reject(new TypeError('Failed to fetch (Offline)'))),
      )

      render(<DesktopApp />)
      await erwarteOffline()

      fireEvent.click(screen.getAllByRole('button', { name: i18n.t('common.openUserMenu') })[0])
      fireEvent.click(await screen.findByRole('menuitem', { name: i18n.t('common.settings') }))

      await waitFor(() => {
        expect(screen.getByTestId('einstellungen-seite')).toHaveAttribute('data-offline', 'true')
      })
    })

    it('neutralisiert manipulierte oder bösartige Routen im localStorage sicher ohne Absturz', async () => {
      localStorage.setItem(LETZTE_ROUTE_KEY, 'javascript:alert(1)')
      localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
      useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })

      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })

      vi.stubGlobal(
        'fetch',
        vi.fn(() => Promise.reject(new TypeError('Failed to fetch (Offline)'))),
      )

      render(<DesktopApp />)

      await erwarteOffline()
      // Die manipulierte Adresse wird nie geoeffnet: es bleibt bei der Uebersicht.
      expect(screen.getByTestId('dashboard-seite')).toBeInTheDocument()
      expect(screen.queryByTestId('tresor-seite')).not.toBeInTheDocument()
    })

    it('folgt ausdrücklichen Navigationsereignissen auch offline', async () => {
      localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
      useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })

      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })

      vi.stubGlobal(
        'fetch',
        vi.fn(() => Promise.reject(new TypeError('Failed to fetch (Offline)'))),
      )

      render(<DesktopApp />)

      await erwarteOffline()

      // Ein ausdrückliches Ziel bleibt stehen; die Seite zeigt ihren eigenen
      // Offline-Zustand, statt den Kontext gegen den Tresor zu tauschen.
      triggerTauriEvent('mss:navigiere-zu', '/ai')
      await erwarteOffline()
      expect(screen.queryByTestId('tresor-seite')).not.toBeInTheDocument()

      triggerTauriEvent('mss:navigiere-zu', '/gedaechtnis')
      await waitFor(() => {
        expect(screen.getByTestId('gedaechtnis-seite')).toBeInTheDocument()
      })

      // Die Einstellungen sind offline erlaubt, auch mit vorgewähltem Reiter.
      triggerTauriEvent('mss:navigiere-zu', '/einstellungen?tab=audio')
      await waitFor(() => {
        expect(screen.getByTestId('einstellungen-seite')).toHaveAttribute('data-offline', 'true')
      })

      triggerTauriEvent('mss:navigiere-zu', '/kalender')
      await waitFor(() => {
        expect(screen.getByTestId('kalender-seite')).toBeInTheDocument()
      })

      triggerTauriEvent('mss:navigiere-zu', '/notizen')
      await waitFor(() => {
        expect(screen.getByTestId('notizen-seite')).toBeInTheDocument()
      })

      // Ein unbekanntes Ziel fällt weiterhin auf eine erreichbare Route zurück.
      triggerTauriEvent('mss:navigiere-zu', '/gibt-es-nicht')
      await waitFor(() => {
        expect(screen.getByTestId('tresor-seite')).toBeInTheDocument()
      })
    })

    it('bleibt bei dynamischem Netzwerkverlust in der aktiven KI-Ansicht und zeigt Offline', async () => {
      localStorage.setItem(LETZTE_ROUTE_KEY, '/ai')
      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })

      vi.stubGlobal(
        'fetch',
        vi.fn((eingabe: RequestInfo | URL) => {
          const url = String(eingabe)
          if (url.includes('/auth/refresh')) {
            return Promise.resolve(
              new Response(JSON.stringify({ access_token: 'a', refresh_token: 'r' }), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            )
          }
          if (url.includes('/auth/me')) {
            return Promise.resolve(
              new Response(JSON.stringify(BENUTZER), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            )
          }
          return Promise.resolve(
            new Response(JSON.stringify({ global_permissions: [], server_permissions: {} }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        }),
      )

      render(<DesktopApp />)

      // Online ist die Hauptansicht bereit.
      await waitFor(() => {
        expect(screen.getByRole('navigation', { name: i18n.t('mss.app.bereiche') })).toBeInTheDocument()
      })

      // Plötzlicher Netzwerkausfall
      window.dispatchEvent(new Event('offline'))

      // Die Ansicht bleibt; nur der Offline-Hinweis kommt dazu.
      await erwarteOffline()
      expect(screen.queryByTestId('tresor-seite')).not.toBeInTheDocument()
    })

    it('bleibt bei Netzverlust in den Einstellungen und meldet ihnen den Offline-Zustand', async () => {
      localStorage.setItem(LETZTE_ROUTE_KEY, '/einstellungen')
      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })
      vi.stubGlobal(
        'fetch',
        vi.fn((eingabe: RequestInfo | URL) => {
          const url = String(eingabe)
          const json = (daten: unknown) =>
            Promise.resolve(new Response(JSON.stringify(daten), { status: 200, headers: { 'Content-Type': 'application/json' } }))
          if (url.includes('/auth/refresh')) return json({ access_token: 'a', refresh_token: 'r' })
          if (url.includes('/auth/me')) return json(BENUTZER)
          return json({ global_permissions: [], server_permissions: {} })
        }),
      )

      render(<DesktopApp />)
      await waitFor(() => {
        expect(screen.getByTestId('einstellungen-seite')).toHaveAttribute('data-offline', 'false')
      })

      window.dispatchEvent(new Event('offline'))

      await waitFor(() => {
        expect(screen.getByText('Offline')).toBeInTheDocument()
        expect(screen.getByTestId('einstellungen-seite')).toHaveAttribute('data-offline', 'true')
      })
      expect(screen.queryByTestId('tresor-seite')).not.toBeInTheDocument()
    })

    it('bleibt stabil bei extrem schnellem Wechsel (Flapping) zwischen online und offline Events', async () => {
      localStorage.setItem(LETZTE_ROUTE_KEY, '/ai')
      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })

      vi.stubGlobal(
        'fetch',
        vi.fn(() => Promise.reject(new TypeError('Failed to fetch'))),
      )

      localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
      useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })

      render(<DesktopApp />)

      await erwarteOffline()

      // Flapping-Sturm: 10 schnelle Wechsel
      for (let i = 0; i < 10; i++) {
        window.dispatchEvent(new Event('online'))
        window.dispatchEvent(new Event('offline'))
      }

      // App darf nicht abstürzen und bleibt im Offline-Zustand.
      await erwarteOffline()
      expect(screen.queryByTestId('tresor-seite')).not.toBeInTheDocument()
    })

    it('bleibt bei verfrühtem online-Event im Offline-Modus solange das Backend 502 liefert und erholt sich bei Erfolg mit msm:session-restored', async () => {
      localStorage.setItem(LETZTE_ROUTE_KEY, '/ai')
      localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
      useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })
      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })

      let backendBereit = false
      vi.stubGlobal(
        'fetch',
        vi.fn((eingabe: RequestInfo | URL) => {
          const url = String(eingabe)
          if (!backendBereit) {
            return Promise.resolve(new Response('Bad Gateway', { status: 502 }))
          }
          if (url.includes('/auth/refresh')) {
            return Promise.resolve(
              new Response(JSON.stringify({ access_token: 'acc-neu', refresh_token: 'ref-neu' }), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            )
          }
          if (url.includes('/auth/me')) {
            return Promise.resolve(
              new Response(JSON.stringify(BENUTZER), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            )
          }
          return Promise.resolve(
            new Response(JSON.stringify({ global_permissions: [], server_permissions: {} }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        }),
      )

      const restoredSpy = vi.fn()
      window.addEventListener('msm:session-restored', restoredSpy)
      try {
        render(<DesktopApp />)
        await erwarteOffline()

        // OS meldet online, aber Backend liefert noch 502: App muss offline bleiben!
        await act(async () => {
          window.dispatchEvent(new Event('online'))
          await Promise.resolve()
        })
        expect(screen.getAllByText(i18n.t('common.offline')).length).toBeGreaterThan(0)
        expect(restoredSpy).not.toHaveBeenCalled()

        // Jetzt antwortet das Backend wieder normal
        backendBereit = true
        await act(async () => {
          window.dispatchEvent(new Event('online'))
        })

        await waitFor(() => {
          expect(screen.queryByText(i18n.t('common.offline'))).not.toBeInTheDocument()
          expect(restoredSpy).toHaveBeenCalledTimes(1)
        })
      } finally {
        window.removeEventListener('msm:session-restored', restoredSpy)
      }
    })

    it('verbindet im Offline-Modus auch nach mehr als 10 fehlgeschlagenen Takten weiter unbegrenzt neu', async () => {
      vi.useFakeTimers()
      localStorage.setItem(LETZTE_ROUTE_KEY, '/ai')
      localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
      useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })
      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })

      let backendBereit = false
      vi.stubGlobal(
        'fetch',
        vi.fn((eingabe: RequestInfo | URL) => {
          const url = String(eingabe)
          if (!backendBereit) {
            return Promise.reject(new TypeError('Failed to fetch'))
          }
          if (url.includes('/auth/refresh')) {
            return Promise.resolve(
              new Response(JSON.stringify({ access_token: 'acc-15', refresh_token: 'ref-15' }), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            )
          }
          if (url.includes('/auth/me')) {
            return Promise.resolve(
              new Response(JSON.stringify(BENUTZER), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            )
          }
          return Promise.resolve(
            new Response(JSON.stringify({ global_permissions: [], server_permissions: {} }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
        }),
      )

      const restoredSpy = vi.fn()
      window.addEventListener('msm:session-restored', restoredSpy)
      try {
        render(<DesktopApp />)
        await act(async () => {
          await vi.advanceTimersByTimeAsync(50)
        })
        expect(screen.getAllByText(i18n.t('common.offline')).length).toBeGreaterThan(0)

        // 14 fehlgeschlagene 20s-Takte durchlaufen (> 10)
        for (let i = 0; i < 14; i++) {
          await act(async () => {
            await vi.advanceTimersByTimeAsync(20_000)
          })
        }
        expect(screen.getAllByText(i18n.t('common.offline')).length).toBeGreaterThan(0)

        // Beim 15. Takt ist das Backend wieder da
        backendBereit = true
        await act(async () => {
          await vi.advanceTimersByTimeAsync(20_000)
        })

        expect(screen.queryByText(i18n.t('common.offline'))).not.toBeInTheDocument()
        expect(restoredSpy).toHaveBeenCalled()
      } finally {
        window.removeEventListener('msm:session-restored', restoredSpy)
        vi.useRealTimers()
      }
    })

    it('lässt bei Offline-Start ohne gespeicherten Benutzer keinen unautorisierten Zugriff zu', async () => {
      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })

      vi.stubGlobal(
        'fetch',
        vi.fn(() => Promise.reject(new TypeError('Failed to fetch (Offline)'))),
      )

      // Kein Benutzer im Speicher
      localStorage.removeItem('msm_cached_user')
      useAuthStore.setState({ user: null, isAuthenticated: false })

      render(<DesktopApp />)

      // Tresor-Ansicht und Menüs dürfen für unautorisierte Nutzer nicht geöffnet werden
      await waitFor(() => {
        expect(screen.queryByTestId('tresor-seite')).not.toBeInTheDocument()
        expect(screen.queryByTestId('ki-seite')).not.toBeInTheDocument()
        expect(screen.queryByTestId('einstellungen-seite')).not.toBeInTheDocument()
      })
    })
  })

  describe("Feature-Flags & Deaktivierte Module ('Aus ist aus')", () => {
    it('blendet deaktivierten Tresor offline aus und fällt auf /kalender zurück', async () => {
      usePublicSettingsStore.setState({
        ...DEFAULT_PUBLIC_SETTINGS,
        vault_enabled: false,
        calendar_enabled: true,
      })
      localStorage.setItem(LETZTE_ROUTE_KEY, '/tresor')
      localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
      useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })

      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })

      vi.stubGlobal(
        'fetch',
        vi.fn(() => Promise.reject(new TypeError('Failed to fetch (Offline)'))),
      )

      render(<DesktopApp />)

      await erwarteOffline()
      expect(screen.queryByTestId('tresor-seite')).not.toBeInTheDocument()
      expect(screen.queryByText(i18n.t('mss.app.tresor'))).not.toBeInTheDocument()
    })

    it('verhindert Zugriff auf Messenger sowohl online als auch offline, wenn social_enabled: false', async () => {
      usePublicSettingsStore.setState({
        ...DEFAULT_PUBLIC_SETTINGS,
        social_enabled: false,
      })
      localStorage.setItem(LETZTE_ROUTE_KEY, '/chat')
      localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
      useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })

      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })

      vi.stubGlobal(
        'fetch',
        vi.fn((eingabe: RequestInfo | URL) => {
          const url = String(eingabe)
          if (url.includes('/auth/refresh')) {
            return Promise.resolve(
              new Response(JSON.stringify({ access_token: 'a', refresh_token: 'r' }), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            )
          }
          if (url.includes('/auth/me')) {
            return Promise.resolve(
              new Response(JSON.stringify(BENUTZER), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            )
          }
          if (url.includes('/settings/public')) {
            return Promise.resolve(
              new Response(JSON.stringify({ ...DEFAULT_PUBLIC_SETTINGS, social_enabled: false }), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            )
          }
          return Promise.resolve(new Response('{}', { status: 200 }))
        }),
      )

      render(<DesktopApp />)

      await waitFor(() => {
        // Ein abgeschalteter Chat faellt online auf die Uebersicht zurueck.
        expect(screen.getByTestId('dashboard-seite')).toBeInTheDocument()
      })
      expect(screen.queryByTestId('messenger-seite')).not.toBeInTheDocument()
      expect(screen.queryByText(i18n.t('mss.app.messenger'))).not.toBeInTheDocument()
    })

    it('rendert /passes online bei aktivem Modul und blockt bei passes_enabled: false', async () => {
      const passUser = { ...BENUTZER, is_owner: true } as User
      usePublicSettingsStore.setState({
        ...DEFAULT_PUBLIC_SETTINGS,
        passes_enabled: true,
      })
      localStorage.setItem(LETZTE_ROUTE_KEY, '/passes')
      localStorage.setItem('msm_cached_user', JSON.stringify(passUser))
      useAuthStore.setState({ user: passUser, isAuthenticated: true })

      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })

      vi.stubGlobal(
        'fetch',
        vi.fn((eingabe: RequestInfo | URL) => {
          const url = String(eingabe)
          if (url.includes('/auth/refresh')) {
            return Promise.resolve(
              new Response(JSON.stringify({ access_token: 'a', refresh_token: 'r' }), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            )
          }
          if (url.includes('/auth/me')) {
            return Promise.resolve(
              new Response(JSON.stringify(passUser), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            )
          }
          if (url.includes('/settings/public')) {
            return Promise.resolve(
              new Response(JSON.stringify({ ...DEFAULT_PUBLIC_SETTINGS, passes_enabled: true }), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            )
          }
          return Promise.resolve(new Response('{}', { status: 200 }))
        }),
      )

      const { unmount } = render(<DesktopApp />)
      expect(await screen.findByTestId('paesse-seite')).toBeInTheDocument()
      unmount()

      usePublicSettingsStore.setState({
        ...DEFAULT_PUBLIC_SETTINGS,
        passes_enabled: false,
      })
      vi.stubGlobal(
        'fetch',
        vi.fn((eingabe: RequestInfo | URL) => {
          const url = String(eingabe)
          if (url.includes('/auth/refresh')) {
            return Promise.resolve(
              new Response(JSON.stringify({ access_token: 'a', refresh_token: 'r' }), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            )
          }
          if (url.includes('/auth/me')) {
            return Promise.resolve(
              new Response(JSON.stringify(passUser), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            )
          }
          if (url.includes('/settings/public')) {
            return Promise.resolve(
              new Response(JSON.stringify({ ...DEFAULT_PUBLIC_SETTINGS, passes_enabled: false }), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            )
          }
          return Promise.resolve(new Response('{}', { status: 200 }))
        }),
      )

      render(<DesktopApp />)
      await waitFor(() => {
        expect(screen.getByTestId('dashboard-seite')).toBeInTheDocument()
      })
      expect(screen.queryByTestId('paesse-seite')).not.toBeInTheDocument()
    })

    it('fängt externe mss:navigiere-zu Events auf deaktivierte Module (/tresor, /chat) ab', async () => {
      usePublicSettingsStore.setState({
        ...DEFAULT_PUBLIC_SETTINGS,
        vault_enabled: false,
        social_enabled: false,
        calendar_enabled: true,
      })
      localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
      useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })

      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })

      vi.stubGlobal(
        'fetch',
        vi.fn(() => Promise.reject(new TypeError('Failed to fetch (Offline)'))),
      )

      render(<DesktopApp />)

      await erwarteOffline()

      // Missbrauchsversuch auf deaktivierten Tresor via Tauri Event
      triggerTauriEvent('mss:navigiere-zu', '/tresor')
      await erwarteOffline()
      expect(screen.queryByTestId('tresor-seite')).not.toBeInTheDocument()

      // Missbrauchsversuch auf deaktivierten Chat via Tauri Event
      triggerTauriEvent('mss:navigiere-zu', '/chat')
      await erwarteOffline()
      expect(screen.queryByTestId('messenger-seite')).not.toBeInTheDocument()
    })

    it('übernimmt gecachte Deaktivierungen (localStorage msm_cached_public_settings) beim Offline-Start', async () => {
      localStorage.setItem('msm_cached_public_settings', JSON.stringify({
        ...DEFAULT_PUBLIC_SETTINGS,
        vault_enabled: false,
        calendar_enabled: false,
        notes_enabled: true,
      }))
      // Initialisiere Store aus Cache
      usePublicSettingsStore.getState().initFromCache()

      localStorage.setItem(LETZTE_ROUTE_KEY, '/tresor')
      localStorage.setItem('msm_cached_user', JSON.stringify(BENUTZER))
      useAuthStore.setState({ user: BENUTZER, isAuthenticated: true })

      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })

      vi.stubGlobal(
        'fetch',
        vi.fn(() => Promise.reject(new TypeError('Failed to fetch (Offline)'))),
      )

      render(<DesktopApp />)

      // Tresor und Kalender sind deaktiviert; die App bleibt in einem
      // erlaubten Bereich und zeigt den Offline-Zustand.
      await erwarteOffline()
      expect(screen.queryByTestId('tresor-seite')).not.toBeInTheDocument()
      expect(screen.queryByTestId('kalender-seite')).not.toBeInTheDocument()
    })

    it('konsumiert Android-Chat-Intent beim Kaltstart via MsmRand und reagiert auf msm:open-chat', async () => {
      const chatUser = { ...BENUTZER, is_owner: true } as User
      usePublicSettingsStore.setState({
        ...DEFAULT_PUBLIC_SETTINGS,
        social_enabled: true,
      })
      usePermissionsStore.setState({
        me: {
          user_id: chatUser.id,
          is_owner: true,
          roles: [],
          global_keys: ['messenger.use'],
          server_keys: {},
        } as never,
      })
      localStorage.setItem('msm_cached_user', JSON.stringify(chatUser))
      useAuthStore.setState({ user: chatUser, isAuthenticated: true })

      let gespeicherteRoute: string | null = '/chat?type=direct&id=42'
      const verbrauchen = vi.fn(() => {
        const ziel = gespeicherteRoute
        gespeicherteRoute = null
        return ziel
      })
      ;(window as unknown as { MsmRand?: { chatRouteAngefordertVerbrauchen: () => string | null } }).MsmRand = {
        chatRouteAngefordertVerbrauchen: verbrauchen,
      }

      konfigMock({
        backend_url: 'https://api.example.com',
        sandbox_pfad: 'C:\\Users\\tester\\MSS-Sandbox',
        eingerichtet: true,
      })
      vi.stubGlobal(
        'fetch',
        vi.fn((eingabe: RequestInfo | URL) => {
          const url = String(eingabe)
          if (url.includes('/auth/refresh')) {
            return Promise.resolve(
              new Response(JSON.stringify({ access_token: 'a', refresh_token: 'r' }), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            )
          }
          if (url.includes('/auth/me')) {
            return Promise.resolve(
              new Response(JSON.stringify(chatUser), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            )
          }
          if (url.includes('/permissions')) {
            return Promise.resolve(
              new Response(
                JSON.stringify({
                  user_id: chatUser.id,
                  is_owner: true,
                  roles: [],
                  global_keys: ['messenger.use'],
                  server_keys: {},
                }),
                { status: 200, headers: { 'Content-Type': 'application/json' } },
              ),
            )
          }
          if (url.includes('/settings/public')) {
            return Promise.resolve(
              new Response(JSON.stringify({ ...DEFAULT_PUBLIC_SETTINGS, social_enabled: true }), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            )
          }
          return Promise.resolve(new Response('{}', { status: 200 }))
        }),
      )

      try {
        render(<DesktopApp />)

        await waitFor(() => {
          expect(verbrauchen).toHaveBeenCalled()
          expect(screen.getByTestId('messenger-seite')).toBeInTheDocument()
        })

        // Fremde Routen in msm:open-chat werden strikt ignoriert
        act(() => {
          window.dispatchEvent(new CustomEvent('msm:open-chat', { detail: { route: '/tresor' } }))
        })
        expect(screen.queryByTestId('tresor-seite')).not.toBeInTheDocument()
        expect(screen.getByTestId('messenger-seite')).toBeInTheDocument()
      } finally {
        delete (window as unknown as { MsmRand?: unknown }).MsmRand
        usePermissionsStore.setState({ me: null } as never)
      }
    })
  })
})

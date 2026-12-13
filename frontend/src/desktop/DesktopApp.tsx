/**
 * Hauptfenster der Desktop-App — die Panel-Oberfläche in einer Tauri-Hülle.
 *
 * Ablauf beim Start: Konfiguration laden → ohne Adresse oder Einrichtung den
 * Assistenten zeigen → sonst still über den OS-Tresor anmelden → gelingt das
 * nicht, nur den Kopplungsschritt zeigen; fehlt danach nur der Sandbox-Ordner,
 * nur diesen einen Schritt. Angemeldet rendert die App die
 * **echte** KI-Seite des Panels (`pages/Ai`) — Chat, Realtime, Guardian,
 * Aufgaben, Worker — plus die Desktop-Einstellungen.
 *
 * Der Router ist ein MemoryRouter. Er startet in der Server-Übersicht (`/`)
 * oder in der zuletzt geöffneten Ansicht; die Panel-Komponenten navigieren
 * mit ihren eigenen Pfaden (`/ai?ansicht=…`, `/servers/:id`), und genau diese
 * Routen gibt es hier. Eine Adressleiste hat das Fenster nicht.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { MemoryRouter, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { listen } from '@tauri-apps/api/event'
import { ArrowLeft, Award, BookOpen, Bot, Calendar as CalendarIcon, Eye, FileText, Globe, KeyRound, LayoutDashboard, LogOut, Menu, MessageSquare, QrCode, Settings as SettingsIcon, StickyNote, Users, WifiOff, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { api, isNetworkOrOfflineError } from '@/api/client'
import { istAbbruch, istZeitueberschreitung } from '@/lib/networkErrors'
import { syncNativeDuckingSettings } from '@/lib/audioSettings'
import { still } from '@/lib/still'
import { AiTab } from '@/pages/profile/AiTab'
import { AiRunNotice } from '@/components/ai/AiRunNotice'
import { ServerIncidentNotifier } from '@/components/notifications/ServerIncidentNotifier'
import { FreundschaftsWache } from '@/components/social/FreundschaftsWache'
import { MessengerHintergrund } from '@/browser/MessengerHintergrund'
import { BrowserBestaetigungDialog } from '@/components/BrowserBestaetigungDialog'
import { PasskeyFernBestaetigung } from '@/components/PasskeyFernBestaetigung'
import { ConfirmDialog } from '@/components/app/ConfirmDialog'
import { PromptDialog } from '@/components/app/PromptDialog'
import { ToastContainer } from '@/components/app/ToastContainer'
import { PanelPopupModal } from '@/components/popups/PanelPopupModal'
import { AnrufEbene } from '@/components/calling/AnrufEbene'
import { CrossDeviceCallBanner } from '@/components/calling/CrossDeviceCallBanner'
import { Avatar } from '@/components/app/Avatar'
import { BenachrichtigungsGlocke } from '@/components/notifications/BenachrichtigungsGlocke'
import { Button, Kurzinfo, UpdateBadge } from '@maunting/ui'
import { ProfileDropdown, ProfileDropdownItem } from '@/components/app/ProfileDropdown'
import { useEffectivePermissions, useHasPermission } from '@/hooks/useHasPermission'
import { KI_NAME } from '@/lib/kiName'
import { Ai } from '@/pages/Ai'
import { AI_IS_BETA } from '@/components/ai/AiBetaBanner'
import { Messenger } from '@/pages/Messenger'
import { MESSENGER_IS_BETA } from '@/components/social/MessengerBetaBanner'
import { DOCS_IS_BETA } from '@/docs/DocsBetaBanner'
import { chatIstOffen } from '@/lib/chatVollbild'
import { useAndroidChatOpen } from '@/lib/androidChatRoute'
import { Benutzerprofil } from '@/pages/Benutzerprofil'
import { SeitenTageszeitHintergrund } from '@/components/layout/TageszeitHintergrund'
import { Calendar } from '@/pages/Calendar'
import { DocsEmbedded } from '@/docs/DocsEmbedded'
import { Notes } from '@/pages/Notes'
import { Passes } from '@/pages/Passes'
import { Teams } from '@/pages/Teams'
import { Privacy } from '@/pages/Privacy'
import { useAuthStore } from '@/stores/authStore'
import { useAutoSperre } from '@/hooks/useAutoSperre'
import { useMessengerSperreBereitschaft } from '@/hooks/useMessengerSperre'
import { useKontoBundNachholen } from '@/hooks/useKontoBundNachholen'
import { useFensterRahmen } from '@/hooks/useFensterRahmen'
import { usePresenceAndActivity } from '@/hooks/usePresenceAndActivity'
import { useMessengerNotificationStore } from '@/stores/messengerNotificationStore'
import { useTeamInvitationStore } from '@/stores/teamInvitationStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { ABGEMELDET, abmelden } from './auth'
import { Einstellungen } from './Einstellungen'
import { Titelleiste } from './Titelleiste'
import { Splash } from './Splash'
import { OverlayFenster } from './OverlayFenster'
import { Aufraeumkarte } from './Aufraeumkarte'
import { DesktopAktionKarte } from './DesktopAktionKarte'
import { Uebernahmekarte } from './Uebernahmekarte'
import { Wizard } from './Wizard'
import { DashboardBereich } from './dashboard/DashboardBereich'
import { dashboardElternroute, dashboardTitelKey, istDashboardRoute } from './dashboard/dashboardWege'
import { HilfeBereich, istHilfeRoute } from './hilfe/HilfeBereich'
import { VaultView } from './vault/VaultView'
import { useTresorOeffnenAnfrage } from './vault/tresorOeffnenAnfrage'
import { SmartcardWalletModal } from './vault/SmartcardWalletModal'
import { kameraBeobachten } from './vault/kameraSicherung'
import { eingangBeobachten } from './vault/tresorEingang'
import { tresorAutoSperrQuelle, useVaultStore } from './vault/vaultStore'
import { sichererStickerZurueck } from '@/services/stickerTresor'
import { teamTresorAutoSperrQuelle, useTeamVaultStore } from './vault/teamVaultStore'
import {
  beiFremdemSprachstart,
  sprachstartMelden,
  sprachzustandVerdrahten,
} from './sprachKoordination'
import {
  appBeenden,
  hauptfensterVerstecken,
  konfigAendern,
  konfigLaden,
  oeffneBrowser,
  updateHerunterladen,
  updateInstallieren,
  type AppKonfig,
  type UpdateStatusEvent,
} from './tauri'
import { KalibrierungsHinweis } from './KalibrierungsHinweis'
import {
  benachrichtigeSitzungWiederhergestellt,
  registriereSitzungsReconnect,
  sitzungNeuVerbinden,
  stillAnmeldenDetail,
} from './transport'
import { useAuftragsschleife } from './useAuftragsschleife'

import { Spinner } from '@maunting/ui'
type Phase = 'laedt' | 'einrichtung' | 'kopplung' | 'sandbox' | 'bereit'

const isAndroid = typeof navigator !== 'undefined' && /android/i.test(navigator.userAgent)
const SPLASH_GESEHEN_KEY = 'mss:splash_gesehen'
const LETZTE_ROUTE_KEY = 'mss:letzte_route'
const ERLAUBTE_ROUTEN = ['/ai', '/chat', '/kalender', '/notizen', '/dokumente', '/gedaechtnis', '/tresor', '/passes', '/paesse', '/teams', '/einstellungen']

/** Bereiche, die die App als letzte Ansicht merkt und beim Start wieder öffnet. */
function istMerkbareRoute(pathname: string): boolean {
  return ERLAUBTE_ROUTEN.includes(pathname) || istDashboardRoute(pathname) || istHilfeRoute(pathname)
}

/**
 * Bereiche, die ohne Panel arbeiten. Die Einstellungen stehen immer darin:
 * Audio, Wake-Word, Hotkeys und Autostart leben auf diesem Gerät, und wer
 * offline ein Mikrofon umstellen will, darf nicht vor der Tür stehen. Sie
 * stehen zuletzt, damit der Rückfall ein Inhaltsbereich bleibt.
 */
export function getErlaubteOfflineRouten(settings = usePublicSettingsStore.getState()): string[] {
  const routen: string[] = []
  if (settings.vault_enabled) routen.push('/tresor')
  if (settings.calendar_enabled) routen.push('/kalender')
  if (settings.notes_enabled) routen.push('/notizen')
  if (settings.docs_enabled) routen.push('/dokumente')
  routen.push('/einstellungen')
  return routen
}

export function getFallbackOfflineRoute(settings = usePublicSettingsStore.getState()): string {
  const offlineRouten = getErlaubteOfflineRouten(settings)
  return offlineRouten[0] || '/einstellungen'
}

function getInitialRoute(offline = false): string {
  try {
    const settings = usePublicSettingsStore.getState()
    const gespeichert = localStorage.getItem(LETZTE_ROUTE_KEY)
    // Die zuletzt offene Route bleibt stehen, auch offline. Nur ein
    // abgeschaltetes Modul fällt auf einen erreichbaren Bereich zurück.
    const pfad = gespeichert?.split(/[?#]/)[0] ?? ''
    if (gespeichert && istMerkbareRoute(pfad)) {
      // Die Server-Verwaltung braucht das Panel; offline bleibt der lokale Bereich.
      if (offline && istDashboardRoute(pfad)) return getFallbackOfflineRoute(settings)
      if (pfad === '/chat' && !settings.social_enabled) return offline ? getFallbackOfflineRoute(settings) : '/'
      if (pfad === '/kalender' && !settings.calendar_enabled) return offline ? getFallbackOfflineRoute(settings) : '/'
      if (pfad === '/notizen' && !settings.notes_enabled) return offline ? getFallbackOfflineRoute(settings) : '/'
      if (pfad === '/dokumente' && !settings.docs_enabled) return offline ? getFallbackOfflineRoute(settings) : '/'
      if (pfad === '/tresor' && !settings.vault_enabled) return offline ? getFallbackOfflineRoute(settings) : '/'
      if ((pfad === '/passes' || pfad === '/paesse') && (!settings.passes_enabled || offline)) return offline ? getFallbackOfflineRoute(settings) : '/'
      if (pfad === '/teams' && offline) return getFallbackOfflineRoute(settings)
      return gespeichert
    }
  } catch {}
  // Wie im Web beginnt die App in der Übersicht; ohne Panel bleibt es beim
  // lokalen Bereich.
  return offline ? getFallbackOfflineRoute() : '/'
}

export function DesktopApp() {
  useFensterRahmen()
  const { t } = useTranslation()
  const [phase, setPhase] = useState<Phase>('laedt')
  const [konfig, setKonfig] = useState<AppKonfig | null>(null)
  const [isOffline, setIsOffline] = useState(() => (typeof navigator !== 'undefined' ? !navigator.onLine : false))
  const [splash, setSplash] = useState(() => {
    try {
      return localStorage.getItem(SPLASH_GESEHEN_KEY) !== 'true'
    } catch {
      return false
    }
  })
  const angemeldet = useAuthStore((s) => s.isAuthenticated)
  useKontoBundNachholen(angemeldet)
  const sitzungSteht = phase === 'bereit' || phase === 'sandbox'
  const offeneUebernahme = useAuftragsschleife(sitzungSteht && !isAndroid)

  const isUnlocked = useVaultStore((s) => s.isUnlocked)
  const isTeamVaultUnlocked = useTeamVaultStore((s) => s.isUnlocked)
  const [walletOffen, setWalletOffen] = useState(false)

  useEffect(() => {
    if (!isAndroid) return
    const oeffneWallet = () => setWalletOffen(true)
    window.addEventListener('msm:open-wallet', oeffneWallet)
    try {
      const msmRand = (window as unknown as { MsmRand?: { walletAngefordertVerbrauchen?: () => boolean } }).MsmRand
      if (msmRand?.walletAngefordertVerbrauchen?.()) {
        setWalletOffen(true)
      }
    } catch (err) {
      still(err, 'DesktopApp.walletAngefordertVerbrauchen')
    }
    return () => window.removeEventListener('msm:open-wallet', oeffneWallet)
  }, [])

  // Automatische Sperre bei Inaktivität oder Fensterwechsel. Tresor und
  // Messenger haben eigene Fristen und eigene Schlösser, aber dieselbe
  // Mechanik — siehe `services/autoSperre`.
  useAutoSperre(tresorAutoSperrQuelle, isUnlocked)
  useAutoSperre(teamTresorAutoSperrQuelle, isTeamVaultUnlocked)
  useMessengerSperreBereitschaft()

  // Kamera-Sicherung: sieht bei offenem Tresor nach neuen Aufnahmen.
  useEffect(() => (isAndroid ? kameraBeobachten() : undefined), [])
  // Jedes Gerät übernimmt, was ein Telefon bei gesperrtem Tresor gesichert hat.
  useEffect(() => eingangBeobachten(), [])

  const ladeKonfigNeu = useCallback(async () => {
    try {
      const geladen = await konfigLaden()
      syncNativeDuckingSettings(geladen.audio_ducking_aktiv, geladen.audio_ducking_prozent)
      setKonfig(geladen)
    } catch (err) {
      still(err, 'desktop.ladeKonfigNeu')
    }
  }, [])

  const splashBeenden = useCallback(() => {
    setSplash(false)
    try {
      localStorage.setItem(SPLASH_GESEHEN_KEY, 'true')
    } catch {}
    void konfigAendern({ splash_gesehen: true }).catch(() => {})
  }, [])

  const isOfflineRef = useRef(isOffline)
  isOfflineRef.current = isOffline
  const phaseRef = useRef(phase)
  phaseRef.current = phase
  const reconnectLaeuftRef = useRef<Promise<boolean> | null>(null)

  const verbindeErneut = useCallback((): Promise<boolean> => {
    if (reconnectLaeuftRef.current) {
      return reconnectLaeuftRef.current
    }
    const istSetupPhase = () => phaseRef.current === 'kopplung' || phaseRef.current === 'einrichtung'
    const lauf = (async (): Promise<boolean> => {
      const pruefung = await stillAnmeldenDetail()
      if (istSetupPhase()) {
        return false
      }
      if (pruefung.grund === 'kein_token') {
        setIsOffline(false)
        setPhase('kopplung')
        return false
      }
      if (pruefung.status !== 'erfolg') {
        if (phaseRef.current === 'bereit' || phaseRef.current === 'sandbox') {
          setIsOffline(true)
        }
        return false
      }
      try {
        await Promise.race([
          useAuthStore.getState().checkAuth(),
          new Promise((_, reject) => setTimeout(() => reject(new Error('timeout')), 15_000)),
        ])
      } catch {
        setIsOffline(true)
        return false
      }
      if (istSetupPhase()) {
        return false
      }
      const auth = useAuthStore.getState()
      if (!auth.isAuthenticated || !auth.user) {
        setIsOffline(true)
        return false
      }
      setIsOffline(false)
      void usePublicSettingsStore.getState().refresh()
      benachrichtigeSitzungWiederhergestellt()
      return true
    })().finally(() => {
      if (reconnectLaeuftRef.current === lauf) {
        reconnectLaeuftRef.current = null
      }
    })
    reconnectLaeuftRef.current = lauf
    return lauf
  }, [])

  useEffect(() => {
    registriereSitzungsReconnect(verbindeErneut)
    return () => registriereSitzungsReconnect(null)
  }, [verbindeErneut])

  useEffect(() => {
    void usePublicSettingsStore.getState().refresh()
    const handleOnline = () => {
      void usePublicSettingsStore.getState().refresh()
      if (isOfflineRef.current) {
        void verbindeErneut()
      }
    }
    const handleOffline = () => {
      setIsOffline(true)
    }
    window.addEventListener('online', handleOnline)
    window.addEventListener('offline', handleOffline)
    window.addEventListener('msm:network-online', handleOnline)
    window.addEventListener('msm:network-offline', handleOffline)
    return () => {
      window.removeEventListener('online', handleOnline)
      window.removeEventListener('offline', handleOffline)
      window.removeEventListener('msm:network-online', handleOnline)
      window.removeEventListener('msm:network-offline', handleOffline)
    }
  }, [verbindeErneut])

  useEffect(() => {
    void (async () => {
      try {
        const geladen = await konfigLaden()
        syncNativeDuckingSettings(geladen.audio_ducking_aktiv, geladen.audio_ducking_prozent)
        setKonfig(geladen)
        if (geladen.splash_gesehen) {
          setSplash(false)
          try {
            localStorage.setItem(SPLASH_GESEHEN_KEY, 'true')
          } catch {}
        }
        if (!geladen.backend_url) {
          setPhase('einrichtung')
          return
        }

        // Stille Anmeldung über OS-Tresor mit gemeinsamem Standard-Timeout (15s)
        const anmeldung = await stillAnmeldenDetail()
        if (anmeldung.status === 'abgelehnt') {
          setPhase('kopplung')
          return
        }

        if (anmeldung.status === 'offline') {
          setIsOffline(true)
          if (!isAndroid && !geladen.sandbox_pfad) {
            setPhase('sandbox')
            return
          }
          setPhase('bereit')
          return
        }

        // Bei 'erfolg': Konfiguration als eingerichtet absichern
        if (!geladen.eingerichtet) {
          setKonfig({ ...geladen, eingerichtet: true })
          void konfigAendern({ eingerichtet: true }).then(setKonfig).catch(() => {})
        }

        // checkAuth mit Timeout absichern (analog 15s-Standardtimeout in transport.ts)
        let authOk = false
        try {
          await Promise.race([
            useAuthStore.getState().checkAuth(),
            new Promise((_, reject) => setTimeout(() => reject(new Error('timeout')), 15_000)),
          ])
          const auth = useAuthStore.getState()
          authOk = auth.isAuthenticated && Boolean(auth.user)
        } catch {
          authOk = false
        }
        if (!authOk) {
          setIsOffline(true)
        } else {
          benachrichtigeSitzungWiederhergestellt()
        }

        // Zero-Delay Kaltstart: Die Update-Prüfung erfolgt nicht-blockierend
        // im Hintergrund (updater_core). Kein Kaltstart-Verzug und kein Auto-Restart.

        if (!isAndroid && !geladen.sandbox_pfad) {
          setPhase('sandbox')
          return
        }
        setPhase('bereit')
      } catch {
        setPhase('einrichtung')
      }
    })()
  }, [t])

  // Abgemeldet: zurück zur Kopplung, gleich ob online oder offline.
  useEffect(() => {
    const zurKopplung = () => {
      setIsOffline(false)
      setPhase('kopplung')
    }
    window.addEventListener(ABGEMELDET, zurKopplung)
    return () => window.removeEventListener(ABGEMELDET, zurKopplung)
  }, [])

  // Regelmäßiges Lebenszeichen des gekoppelten Geräts an das Backend.
  // Ein einzelner Aussetzer ist noch kein Offline: erst zwei Fehlschläge in
  // Folge schalten die Anzeige um. Sonst reichte ein kurzer Funkloch-Moment,
  // um die Oberfläche aus dem Tritt zu bringen.
  const herzschlagFehler = useRef(0)
  useEffect(() => {
    if (!sitzungSteht || isOffline) return
    const interval = setInterval(() => {
      api('/auth/devices/heartbeat', { method: 'POST' })
        .then(() => {
          herzschlagFehler.current = 0
        })
        .catch((err) => {
          const zeit = istZeitueberschreitung(err)
          if (!zeit && (!isNetworkOrOfflineError(err) || istAbbruch(err))) return
          herzschlagFehler.current += 1
          if (herzschlagFehler.current >= 2) setIsOffline(true)
        })
    }, 45000)
    return () => clearInterval(interval)
  }, [sitzungSteht, isOffline])

  /**
   * Aus dem Offline-Zustand von selbst wieder herausfinden.
   *
   * Der Zustand wird an vier Stellen gesetzt, darunter `navigator.onLine` und
   * das `offline`-Ereignis des Fensters. Beides ist eine Auskunft des
   * Betriebssystems über Netzadapter, keine über die Erreichbarkeit des
   * Backends: unter Windows genügt ein virtueller Adapter, damit sie falsch
   * ist. Herausgeführt hat bis 09/2026 nur das `online`-Ereignis oder eine
   * geglückte Anfrage — kam beides nicht, half nur ein Neustart der App, und
   * genau so ist es beim Betreiber aufgetreten. Die Nachprüfung darunter ist
   * durch `!isOffline` gesperrt und griff deshalb nie.
   *
   * Also fragt die App selbst nach, bis es klappt. Der Takt ist bewusst träge:
   * ein Versuch alle 20 Sekunden fällt bei stehender Verbindung nicht ins
   * Gewicht und dreht das Refresh-Token höchstens einmal, weil der Erfolg die
   * Schleife sofort beendet.
   */
  useEffect(() => {
    if (!isOffline) return
    const beiSichtbarkeit = () => {
      if (document.visibilityState === 'visible') {
        void verbindeErneut()
      }
    }
    const takt = setInterval(() => void verbindeErneut(), 20_000)
    document.addEventListener('visibilitychange', beiSichtbarkeit)
    return () => {
      clearInterval(takt)
      document.removeEventListener('visibilitychange', beiSichtbarkeit)
    }
  }, [isOffline, verbindeErneut])

  useEffect(() => {
    if (phase === 'bereit' && !angemeldet && !isOffline) {
      // Wenn das authStore-Flag im laufenden Betrieb nicht gesetzt ist, transiente
      // Fehler abfangen: Statt sofort zur Neukopplung zu zwingen, in den Offline-Modus
      // wechseln, damit Tresor, Kalender und Notizen lokal benutzbar bleiben.
      void verbindeErneut()
    }
  }, [phase, angemeldet, isOffline, verbindeErneut])

  // Gerätebenachrichtigungen sind am Konto an: den Android-Dienst nach dem
  // Start sicherstellen. Er überlebt danach Neustart und Update.
  useEffect(() => {
    if (!isAndroid || !angemeldet || isOffline) return
    const user = useAuthStore.getState().user
    if (!user) return
    void import('@/services/hintergrunddienst')
      .then((m) => m.sicherstellen(user.device_notifications !== false))
      .catch(() => {})
  }, [angemeldet, isOffline])

  // Die Android-Berechtigung gehört an den Anfang, nicht an eine Testmeldung:
  // ohne sie läuft der Dienst, aber keine Meldung erscheint.
  useEffect(() => {
    if (!isAndroid || !angemeldet) return
    const user = useAuthStore.getState().user
    if (!user || user.device_notifications === false) return
    // Nach dem Start, nicht während des Aufbaus: die Activity muss für den
    // Systemdialog bereits vorne stehen.
    const timer = window.setTimeout(() => {
      void import('@/lib/benachrichtigung')
        .then((m) => m.pruefeUndFrageGeraeteBerechtigung())
        .catch(() => {})
    }, 1500)
    return () => window.clearTimeout(timer)
  }, [angemeldet])

  useEffect(() => {
    if (!sitzungSteht) return
    return sprachzustandVerdrahten()
  }, [sitzungSteht])

  function fertig(neueKonfig?: AppKonfig) {
    if (neueKonfig) setKonfig(neueKonfig)
    setPhase('bereit')
  }

  const publicSettings = usePublicSettingsStore()
  const canUseMessenger = useHasPermission('messenger.use')
  const canAccessSocial = publicSettings.social_enabled && canUseMessenger
  const fallbackRoute = isOffline ? getFallbackOfflineRoute(publicSettings) : '/ai'

  let inhalt: ReactNode
  if (phase === 'laedt' || konfig === null) {
    inhalt = <Startbild />
  } else if (phase === 'einrichtung' || phase === 'kopplung' || phase === 'sandbox') {
    inhalt = (
      <Wizard
        konfig={konfig}
        startSchritt={
          phase === 'sandbox'
            ? 'sandbox'
            : phase === 'kopplung' || konfig.backend_url
              ? 'kopplung'
              : 'backend'
        }
        nurDieserSchritt={phase !== 'einrichtung'}
        onFertig={fertig}
      />
    )
  } else {
    inhalt = (
      <Routes>
        <Route
          path="/ai"
          element={
            <Hauptseite
              bereich="ki"
              konfig={konfig}
              offeneUebernahme={offeneUebernahme}
              onKonfigAenderung={ladeKonfigNeu}
              isOffline={isOffline}
            />
          }
        />
        <Route
          path="/chat"
          element={
            publicSettings.social_enabled ? (
              <Hauptseite
                bereich="chat"
                konfig={konfig}
                offeneUebernahme={offeneUebernahme}
                onKonfigAenderung={ladeKonfigNeu}
                isOffline={isOffline}
              />
            ) : (
              <Navigate to={fallbackRoute} replace />
            )
          }
        />
        <Route
          path="/chat/join/:inviteCode"
          element={
            publicSettings.social_enabled ? (
              <Hauptseite
                bereich="chat"
                konfig={konfig}
                offeneUebernahme={offeneUebernahme}
                onKonfigAenderung={ladeKonfigNeu}
                isOffline={isOffline}
              />
            ) : (
              <Navigate to={fallbackRoute} replace />
            )
          }
        />
        <Route path="/messenger" element={<Navigate to={publicSettings.social_enabled ? '/chat' : fallbackRoute} replace />} />
        {/* Ein fremdes Profil, geöffnet aus Chat oder Freundesliste. Keine
            Startseite: steht deshalb nicht in ERLAUBTE_ROUTEN. */}
        <Route
          path="/user/:userId"
          element={
            publicSettings.social_enabled ? (
              <Hauptseite
                bereich="profil"
                konfig={konfig}
                offeneUebernahme={offeneUebernahme}
                onKonfigAenderung={ladeKonfigNeu}
                isOffline={isOffline}
              />
            ) : (
              <Navigate to={fallbackRoute} replace />
            )
          }
        />
        <Route
          path="/kalender"
          element={
            publicSettings.calendar_enabled ? (
              <Hauptseite
                bereich="kalender"
                konfig={konfig}
                offeneUebernahme={offeneUebernahme}
                onKonfigAenderung={ladeKonfigNeu}
                isOffline={isOffline}
              />
            ) : (
              <Navigate to={fallbackRoute} replace />
            )
          }
        />
        <Route path="/calendar" element={<Navigate to={publicSettings.calendar_enabled ? '/kalender' : fallbackRoute} replace />} />
        <Route
          path="/notizen"
          element={
            publicSettings.notes_enabled ? (
              <Hauptseite
                bereich="notizen"
                konfig={konfig}
                offeneUebernahme={offeneUebernahme}
                onKonfigAenderung={ladeKonfigNeu}
                isOffline={isOffline}
              />
            ) : (
              <Navigate to={fallbackRoute} replace />
            )
          }
        />
        <Route path="/notes" element={<Navigate to={publicSettings.notes_enabled ? '/notizen' : fallbackRoute} replace />} />
        <Route
          path="/dokumente"
          element={
            publicSettings.docs_enabled ? (
              <Hauptseite
                bereich="dokumente"
                konfig={konfig}
                offeneUebernahme={offeneUebernahme}
                onKonfigAenderung={ladeKonfigNeu}
                isOffline={isOffline}
              />
            ) : (
              <Navigate to={fallbackRoute} replace />
            )
          }
        />
        <Route
          path="/dokumente/:uid"
          element={
            publicSettings.docs_enabled ? (
              <Hauptseite
                bereich="dokumente"
                konfig={konfig}
                offeneUebernahme={offeneUebernahme}
                onKonfigAenderung={ladeKonfigNeu}
                isOffline={isOffline}
              />
            ) : (
              <Navigate to={fallbackRoute} replace />
            )
          }
        />
        <Route
          path="/gedaechtnis"
          element={
            <Hauptseite
              bereich="gedaechtnis"
              konfig={konfig}
              offeneUebernahme={offeneUebernahme}
              onKonfigAenderung={ladeKonfigNeu}
              isOffline={isOffline}
            />
          }
        />
        <Route
          path="/einstellungen"
          element={
            <Hauptseite
              bereich="einstellungen"
              konfig={konfig}
              offeneUebernahme={offeneUebernahme}
              onKonfigAenderung={ladeKonfigNeu}
              isOffline={isOffline}
            />
          }
        />
        <Route path="/profile" element={<ProfilUmleitung />} />
        <Route
          path="/tresor"
          element={
            publicSettings.vault_enabled ? (
              <Hauptseite
                bereich="tresor"
                konfig={konfig}
                offeneUebernahme={offeneUebernahme}
                onKonfigAenderung={ladeKonfigNeu}
                isOffline={isOffline}
              />
            ) : (
              <Navigate to={fallbackRoute} replace />
            )
          }
        />
        <Route path="/vault" element={<Navigate to={publicSettings.vault_enabled ? '/tresor' : fallbackRoute} replace />} />
        <Route
          path="/passes"
          element={
            publicSettings.passes_enabled && !isOffline ? (
              <Hauptseite
                bereich="paesse"
                konfig={konfig}
                offeneUebernahme={offeneUebernahme}
                onKonfigAenderung={ladeKonfigNeu}
                isOffline={isOffline}
              />
            ) : (
              <Navigate to={fallbackRoute} replace />
            )
          }
        />
        <Route
          path="/paesse"
          element={
            publicSettings.passes_enabled && !isOffline ? (
              <Hauptseite
                bereich="paesse"
                konfig={konfig}
                offeneUebernahme={offeneUebernahme}
                onKonfigAenderung={ladeKonfigNeu}
                isOffline={isOffline}
              />
            ) : (
              <Navigate to={fallbackRoute} replace />
            )
          }
        />
        <Route
          path="/teams"
          element={
            !isOffline ? (
              <Hauptseite
                bereich="teams"
                konfig={konfig}
                offeneUebernahme={offeneUebernahme}
                onKonfigAenderung={ladeKonfigNeu}
                isOffline={isOffline}
              />
            ) : (
              <Navigate to={fallbackRoute} replace />
            )
          }
        />
        <Route path="/team" element={<Navigate to="/teams" replace />} />
        <Route
          path="/privacy"
          element={
            // Die Hülle schneidet ab (`overflow-hidden`); scrollen muss die
            // Seite selbst. Bis 04.10.2026 fehlte das, der Text blieb stehen.
            <div className="min-h-0 w-full flex-1 overflow-y-auto overscroll-contain">
              <div className="mx-auto w-full max-w-4xl p-4 md:p-6">
                <Privacy zurueck="/einstellungen?tab=rechtliches" />
              </div>
            </div>
          }
        />
        {/* Server-Verwaltung und Hilfe: dieselben Seiten wie im Panel, nur in
            der Hülle der App. Der Splat ist nötig, damit die verschachtelten
            Routen in `DashboardBereich` und `HilfeBereich` greifen;
            unbekannte Pfade fallen wie bisher auf den erreichbaren Bereich
            zurück. Eine offene Seite bleibt auch ohne Netz stehen — ein
            einzelner fehlgeschlagener Abruf darf niemanden samt Eingaben
            hinauswerfen. */}
        <Route
          path="/*"
          element={
            <SeitenWeiche
              konfig={konfig}
              offeneUebernahme={offeneUebernahme}
              onKonfigAenderung={ladeKonfigNeu}
              isOffline={isOffline}
              fallbackRoute={fallbackRoute}
            />
          }
        />
      </Routes>
    )
  }

  return (
    <MemoryRouter initialEntries={[getInitialRoute(isOffline)]}>
      <NavigationEmpfaenger isOffline={isOffline} />
      <div className={`${isAndroid ? '' : 'mui-window'} relative h-[100dvh] max-h-[100dvh] w-full overflow-hidden bg-background text-on-surface pb-[var(--msm-unten-sicher)] pl-[env(safe-area-inset-left,0px)] pr-[env(safe-area-inset-right,0px)] flex flex-col`}>
        <Titelleiste />
        {phase === 'bereit' && canAccessSocial && <CrossDeviceCallBanner />}
        <div className="relative z-10 flex h-full max-h-full min-h-0 flex-1 flex-col overflow-hidden">{inhalt}</div>

        {phase === 'bereit' && (
          <>
            <SprachwacheHaupt />
            <KalibrierungsHinweis />
            <AiRunNotice />
            <ServerIncidentNotifier />
            {canAccessSocial && <FreundschaftsWache />}
            <PanelPopupModal />
            {canAccessSocial && <AnrufEbene />}
            {isAndroid && <OverlayFenster inApp={true} />}
          </>
        )}
        <DesktopAktionKarte offenerAuftragId={offeneUebernahme} />
        <Uebernahmekarte offenerAuftragId={offeneUebernahme} />
        <Aufraeumkarte offenerAuftragId={offeneUebernahme} />
        <SchliessenDialog />
        <ToastContainer />
        <ConfirmDialog />
        <BrowserBestaetigungDialog />
        <PasskeyFernBestaetigung />
        <PromptDialog />
        {isAndroid && <SmartcardWalletModal isOpen={walletOffen} onClose={() => setWalletOffen(false)} />}
        {splash && <Splash onFertig={splashBeenden} />}
      </div>
    </MemoryRouter>
  )
}

function NavigationEmpfaenger({ isOffline }: { isOffline: boolean }) {
  const navigate = useNavigate()
  const location = useLocation()
  const publicSettings = usePublicSettingsStore()
  const canUseMessenger = useHasPermission('messenger.use')
  const canUsePasses = useHasPermission('passes.use')
  const canManagePasses = useHasPermission('passes.manage')
  const vaultUnlocked = useVaultStore((s) => s.isUnlocked)

  /*
   * Der Foto-Sticker schickt zum Tresor, damit dort die Smartcard entsperrt.
   * Sobald der private Tresor offen ist, geht es zurück in den Chat; der
   * Merker `fotoSticker=tresor` steht im Rückweg. Die automatische Sperre
   * bleibt die des Tresors (`useAutoSperre` in `DesktopApp`), dieser Weg
   * entsperrt nichts selbst.
   */
  const stickerZurueck = sichererStickerZurueck(
    new URLSearchParams(location.search).get('zurueck'),
  )
  useEffect(() => {
    if (location.pathname !== '/tresor' || !vaultUnlocked || !stickerZurueck) return
    navigate(stickerZurueck, { replace: true })
  }, [location.pathname, location.search, vaultUnlocked, stickerZurueck, navigate])

  useEffect(() => {
    if (istMerkbareRoute(location.pathname) || location.pathname.startsWith('/dokumente/')) {
      try {
        // Mit Suche: der offene Chatkontakt steht in `?kontakt=…` und soll
        // beim nächsten Start nicht verloren gehen.
        localStorage.setItem(LETZTE_ROUTE_KEY, location.pathname + location.search)
      } catch {}
    }
  }, [location.pathname, location.search])

  useEffect(() => {
    if (!isAndroid) return
    type MsmRandMitVault = {
      vaultAngefordertVerbrauchen?: () => boolean
      vaultAufnahmeUriVerbrauchen?: () => string | null
    }
    const msmRand = () => (window as unknown as { MsmRand?: MsmRandMitVault }).MsmRand
    const oeffneTresor = (event: Event) => {
      const detailUri = (event as CustomEvent<{ uri?: unknown }>).detail?.uri
      let uri = typeof detailUri === 'string' && detailUri.trim() ? detailUri.trim() : undefined
      try {
        // Aufbewahrte URI und Flag aus MainActivity mit abräumen, damit ein späteres Remount nicht doppelt feuert.
        const bridge = msmRand()
        bridge?.vaultAngefordertVerbrauchen?.()
        const gespeichert = bridge?.vaultAufnahmeUriVerbrauchen?.()
        if (!uri && typeof gespeichert === 'string' && gespeichert.trim()) {
          uri = gespeichert.trim()
        }
      } catch (err) {
        still(err, 'NavigationEmpfaenger.vaultAufnahmeUriVerbrauchen')
      }
      useTresorOeffnenAnfrage.getState().anfordern({
        ansicht: 'fotos',
        aufnahmeUri: uri,
        vonKamera: true,
      })
      navigate('/tresor')
    }
    window.addEventListener('msm:open-vault', oeffneTresor)
    try {
      const bridge = msmRand()
      if (bridge?.vaultAngefordertVerbrauchen?.()) {
        const gespeichert = bridge.vaultAufnahmeUriVerbrauchen?.()
        const uri = typeof gespeichert === 'string' && gespeichert.trim() ? gespeichert.trim() : undefined
        useTresorOeffnenAnfrage.getState().anfordern({
          ansicht: 'fotos',
          aufnahmeUri: uri,
          vonKamera: true,
        })
        navigate('/tresor')
      }
    } catch (err) {
      still(err, 'NavigationEmpfaenger.vaultAngefordertVerbrauchen')
    }
    return () => window.removeEventListener('msm:open-vault', oeffneTresor)
  }, [navigate])

  useAndroidChatOpen(true, publicSettings.social_enabled && canUseMessenger, navigate)

  useEffect(() => {
    const unlisten = listen<string>('mss:navigiere-zu', (event) => {
      if (event.payload) {
        const ziel = event.payload
        // Die Server-Verwaltung braucht das Panel; offline bleibt sie zu.
        if (isOffline && istDashboardRoute(ziel.split(/[?#]/)[0])) return
        if (ziel.startsWith('/chat') && (!publicSettings.social_enabled || !canUseMessenger)) return
        if (ziel.startsWith('/kalender') && !publicSettings.calendar_enabled) return
        if (ziel.startsWith('/notizen') && !publicSettings.notes_enabled) return
        if (ziel.startsWith('/dokumente') && !publicSettings.docs_enabled) return
        if (ziel.startsWith('/tresor') && !publicSettings.vault_enabled) return
        if ((ziel.startsWith('/passes') || ziel.startsWith('/paesse')) && (!publicSettings.passes_enabled || isOffline || !(canUsePasses || canManagePasses))) return
        if (ziel.startsWith('/teams') && isOffline) return

        // Eine ausdrückliche Navigation bleibt eine Navigation, auch offline.
        // Die Zielseite zeigt ihren eigenen Offline-Zustand; ein Umweg über
        // den Tresor würde den Kontext verlieren.
        navigate(ziel)
      }
    })
    return () => {
      void unlisten.then((u) => u())
    }
  }, [navigate, publicSettings, canUseMessenger, canUsePasses, canManagePasses, isOffline])
  return !isOffline && publicSettings.social_enabled && canUseMessenger && !location.pathname.startsWith('/chat')
    ? <MessengerHintergrund />
    : null
}

function Startbild({ text, progress }: { text?: string | null; progress?: number | null }) {
  const { t } = useTranslation()
  return (
    <main className="flex flex-1 flex-col items-center justify-center gap-4 text-on-surface-variant px-6 max-w-sm mx-auto text-center animate-fade-in">
      <Spinner size="lg" className="text-primary" />
      <p className="text-sm font-medium text-on-surface">{text || t('mss.app.startet')}</p>
      {typeof progress === 'number' && (
        <div className="w-full bg-surface-container-high rounded-full h-2 overflow-hidden mt-1 border border-outline-variant/30">
          <div
            className="bg-primary h-2 rounded-full transition-all duration-300 ease-out"
            style={{ width: `${Math.max(5, Math.min(100, progress))}%` }}
          />
        </div>
      )}
    </main>
  )
}

/**
 * Der kleine Dialog hinter dem X. Rust hält das Fenster an
 * (`mss:schliessen-angefragt`) und hier entscheidet der Mensch: in den
 * Hintergrund (Standard — ein Companion, der beim Wegklicken stirbt, wäre
 * keiner) oder wirklich beenden. Escape heißt: nichts von beidem.
 */
function SchliessenDialog() {
  const { t } = useTranslation()
  const [offen, setOffen] = useState(false)

  useEffect(() => {
    const abo = listen('mss:schliessen-angefragt', () => setOffen(true))
    return () => {
      void abo.then((weg) => weg())
    }
  }, [])

  useEffect(() => {
    if (!offen) return
    const taste = (ereignis: KeyboardEvent) => {
      if (ereignis.key === 'Escape') setOffen(false)
    }
    window.addEventListener('keydown', taste)
    return () => window.removeEventListener('keydown', taste)
  }, [offen])

  if (!offen) return null

  function hintergrund() {
    setOffen(false)
    void hauptfensterVerstecken()
  }

  return (
    <div
      className="msm-modal-overlay"
      role="dialog"
      aria-modal="true"
      aria-label={t('mss.schliessen.titel')}
    >
      <div className="msm-card w-full max-w-md p-5">
        <h2 className="text-sm font-medium text-on-surface">{t('mss.schliessen.titel')}</h2>
        <p className="mt-1 text-xs text-on-surface-variant">{t('mss.schliessen.frage')}</p>
        <div className="mt-4 flex items-center justify-between gap-2">
          <Button variant="ghost" size="sm" onClick={() => setOffen(false)}>
            {t('common.cancel')}
          </Button>
          <Button variant="destructive" size="sm" onClick={() => void appBeenden()}>
            {t('mss.schliessen.beenden')}
          </Button>
          <Button autoFocus size="sm" onClick={hintergrund}>
            {t('mss.schliessen.hintergrund')}
          </Button>
        </div>
      </div>
    </div>
  )
}

function SprachwacheHaupt() {
  const ort = useLocation()
  const navigate = useNavigate()
  const inSprache =
    ort.pathname.startsWith('/ai') &&
    new URLSearchParams(ort.search).get('ansicht') === 'sprache'

  useEffect(() => {
    if (inSprache) {
      void sprachstartMelden('haupt')
    }
  }, [inSprache])

  useEffect(
    () =>
      beiFremdemSprachstart('haupt', () => {
        if (inSprache) {
          navigate('/ai', { replace: true })
        }
      }),
    [inSprache, navigate],
  )

  return null
}

/**
 * Server-Verwaltung, Hilfe oder der Rückfall.
 *
 * Der Router-Pfad ist ein Splat (`/*`): nur dann finden die Seiten aus
 * `pages/` ihre eigenen Unterrouten wie `/servers/:id` oder
 * `/docs/self-hosting` im Speicherrouter. Alles, was keine Panel-Seite ist,
 * landet wie bisher im erreichbaren Bereich.
 */
function SeitenWeiche({
  konfig,
  offeneUebernahme,
  onKonfigAenderung,
  isOffline,
  fallbackRoute,
}: {
  konfig: AppKonfig | null
  offeneUebernahme: string | null
  onKonfigAenderung?: () => void
  isOffline?: boolean
  fallbackRoute: string
}) {
  const location = useLocation()
  const bereich = istHilfeRoute(location.pathname)
    ? 'hilfe'
    : istDashboardRoute(location.pathname)
      ? 'dashboard'
      : null
  if (!bereich) {
    return <Navigate to={fallbackRoute} replace />
  }
  return (
    <Hauptseite
      bereich={bereich}
      konfig={konfig}
      offeneUebernahme={offeneUebernahme}
      onKonfigAenderung={onKonfigAenderung}
      isOffline={isOffline}
    />
  )
}

/**
 * Kopfleiste + Inhalt.
 * Aufgeräumte Topbar mit Profil-Avatar-Dropdown und daumenfreundlicher Bedienung.
 */
function Hauptseite({
  bereich,
  konfig,
  offeneUebernahme,
  onKonfigAenderung,
  isOffline = false,
}: {
  bereich: 'dashboard' | 'ki' | 'chat' | 'profil' | 'kalender' | 'notizen' | 'dokumente' | 'gedaechtnis' | 'tresor' | 'paesse' | 'teams' | 'hilfe' | 'einstellungen'
  konfig: AppKonfig | null
  offeneUebernahme: string | null
  onKonfigAenderung?: () => void
  isOffline?: boolean
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const location = useLocation()
  const user = useAuthStore((s) => s.user)
  const publicSettings = usePublicSettingsStore()
  // Alle Rechteabfragen laufen immer, auch offline. Hinter `!isOffline &&`
  // aendert sich beim Netzwechsel die Zahl der Hooks, React bricht ab und
  // uebrig bleibt nur die Karte "Neu laden".
  const hasPermissionChat = useHasPermission('ai.chat.use')
  const hasPermissionKalender = useHasPermission('calendar.use')
  const hasPermissionNotizen = useHasPermission('notes.use')
  const hasPermissionDokumente = useHasPermission('docs.use')
  const hasPermissionMessenger = useHasPermission('messenger.use')
  const hasPermissionPassesUse = useHasPermission('passes.use')
  const hasPermissionPassesManage = useHasPermission('passes.manage')
  const hasPermissionSkills = useHasPermission('ai.skills.use')
  const hasPermissionTeamsCreate = useHasPermission('teams.create')
  const hasPermissionPanelSettings = useHasPermission('panel.settings.read')
  const hasPermissionBlueprints = useHasPermission('blueprints.manage')
  const hasPermissionNodes = useHasPermission('nodes.read')
  const hasPermissionServersCreate = useHasPermission('servers.create')
  const hasPermissionHosterRead = useHasPermission('panel.hoster.read')
  const hasPermissionShopRead = useHasPermission('shop.read')
  const effectivePermissions = useEffectivePermissions()
  const hasTeamMembership = Boolean(effectivePermissions?.has_team_membership)
  const teamInvitationCount = useTeamInvitationStore((s) => s.count)
  const darfChatten = !isOffline && hasPermissionChat
  const darfKalender = publicSettings.calendar_enabled && (isOffline || hasPermissionKalender)
  const darfNotizen = publicSettings.notes_enabled && (isOffline || hasPermissionNotizen)
  const darfDokumente = publicSettings.docs_enabled && (isOffline || hasPermissionDokumente)
  const darfTresor = publicSettings.vault_enabled
  const darfPaesse = !isOffline && publicSettings.passes_enabled && (hasPermissionPassesUse || hasPermissionPassesManage)
  const darfTeams = !isOffline && (hasPermissionSkills || hasPermissionTeamsCreate || hasTeamMembership || teamInvitationCount > 0)
  const darfMessenger = publicSettings.social_enabled && hasPermissionMessenger
  const darfHilfe =
    !isOffline &&
    (hasPermissionPanelSettings ||
      hasPermissionBlueprints ||
      hasPermissionNodes ||
      hasPermissionServersCreate ||
      hasPermissionHosterRead ||
      hasPermissionShopRead)
  const [mobileMenuOffen, setMobileMenuOffen] = useState(false)
  const totalMessengerUnread = useMessengerNotificationStore((s) => s.totalUnreadCount)

  const offlineRouten = useMemo(() => {
    const routen: string[] = []
    if (darfTresor) routen.push('/tresor')
    if (darfKalender) routen.push('/kalender')
    if (darfNotizen) routen.push('/notizen')
    if (darfDokumente) routen.push('/dokumente')
    routen.push('/einstellungen')
    return routen
  }, [darfTresor, darfKalender, darfNotizen, darfDokumente])

  const fallbackRoute = isOffline
    ? (offlineRouten[0] || '/einstellungen')
    : '/ai'

  useEffect(() => {
    if (!darfTresor && bereich === 'tresor') {
      navigate(fallbackRoute, { replace: true })
    }
    if (!darfMessenger && (bereich === 'chat' || bereich === 'profil')) {
      navigate(fallbackRoute, { replace: true })
    }
    if (!darfKalender && bereich === 'kalender') {
      navigate(fallbackRoute, { replace: true })
    }
    if (!darfNotizen && bereich === 'notizen') {
      navigate(fallbackRoute, { replace: true })
    }
    if (!darfDokumente && bereich === 'dokumente') {
      navigate(fallbackRoute, { replace: true })
    }
    if (!darfPaesse && bereich === 'paesse') {
      navigate(fallbackRoute, { replace: true })
    }
    if (!darfTeams && bereich === 'teams') {
      navigate(fallbackRoute, { replace: true })
    }
    if (!darfHilfe && bereich === 'hilfe') {
      navigate(fallbackRoute, { replace: true })
    }
  }, [darfTresor, darfMessenger, darfKalender, darfNotizen, darfDokumente, darfPaesse, darfTeams, darfHilfe, bereich, navigate, fallbackRoute])

  // Am Handy fehlt die Reiterleiste; die Kopfzeile nennt deshalb den offenen Bereich.
  const kopfTitel = bereich === 'ki'
    ? KI_NAME
    : bereich === 'dashboard'
      ? t(dashboardTitelKey(location.pathname))
      : t(BEREICH_TITEL[bereich])
  const dashboardEltern = bereich === 'dashboard' ? dashboardElternroute(location.pathname) : null
  const isAndroid = typeof navigator !== 'undefined' && /android/i.test(navigator.userAgent)
  /* Am Handy beginnt der offene Chat ganz oben: die MSM-Leiste faellt weg,
     der Chat-Kopf traegt den Zurueck-Pfeil. Zurueck fuehrt in die Liste. */
  const chatVollbild = isAndroid && bereich === 'chat' && chatIstOffen(location.search)
  const { status: presenceStatus, effectiveStatus: presenceEffektiv, changeStatus: handlePresenceChange } = usePresenceAndActivity(
    !isOffline && darfMessenger,
    !isOffline && darfMessenger,
  )

  const profileItems: ProfileDropdownItem[] = [
    ...(darfPaesse
      ? [
          {
            key: 'passes',
            label: publicSettings.default_pass_name || t('nav.passes'),
            icon: <Award className="h-4 w-4" />,
            onClick: () => navigate('/passes'),
          },
        ]
      : []),
    {
      key: 'settings',
      label: t('common.settings'),
      icon: <SettingsIcon className="h-4 w-4" />,
      onClick: () => navigate('/einstellungen'),
    },
    {
      key: 'browser',
      label: isAndroid ? t('mss.app.browserLadenAndroid') : t('mss.app.browserInstallieren'),
      icon: <Globe className="h-4 w-4" />,
      onClick: () => {
        const downloadUrl = isAndroid
          ? 'https://github.com/mauntingstudios/maunting-service-manager/releases/latest/download/MauntingSecureBrowser.apk'
          : 'https://github.com/mauntingstudios/maunting-service-manager/releases/latest/download/MauntingPontis-Setup.exe'
        void oeffneBrowser(downloadUrl)
      },
    },
    {
      key: 'logout',
      label: t('mss.app.abmelden'),
      icon: <LogOut className="h-4 w-4" />,
      onClick: () => void abmelden(),
      tone: 'danger',
    },
  ]

  const [updateInfo, setUpdateInfo] = useState<{ version: string } | null>(null)
  const [updatePhase, setUpdatePhase] = useState<'verfuegbar' | 'laedt' | 'bereit' | 'installiert_android' | 'fehler'>('verfuegbar')
  const [updateProzent, setUpdateProzent] = useState(0)
  const [updateFehler, setUpdateFehler] = useState<string | null>(null)

  useEffect(() => {
    let unlistenVerfuegbar: (() => void) | undefined
    let unlistenBereit: (() => void) | undefined
    let unlistenStatus: (() => void) | undefined

    void (async () => {
      unlistenVerfuegbar = await listen<{ version: string }>('updater:verfuegbar', (e) => {
        setUpdateInfo({ version: e.payload.version })
        setUpdatePhase('verfuegbar')
      })
      unlistenBereit = await listen<{ version: string }>('updater:bereit', (e) => {
        setUpdateInfo({ version: e.payload.version })
        setUpdatePhase('bereit')
      })
      unlistenStatus = await listen<UpdateStatusEvent>('updater:status', (e) => {
        if (e.payload.status === 'laedt') {
          setUpdatePhase('laedt')
          if (e.payload.prozent !== undefined) setUpdateProzent(e.payload.prozent)
        } else if (e.payload.status === 'bereit') {
          setUpdatePhase('bereit')
        } else if (e.payload.status === 'installiert_android') {
          setUpdatePhase('installiert_android')
        } else if (e.payload.status === 'fehler') {
          setUpdatePhase('fehler')
          setUpdateFehler(e.payload.fehler ?? 'Fehler beim Update')
        }
      })
    })()

    return () => {
      if (unlistenVerfuegbar) unlistenVerfuegbar()
      if (unlistenBereit) unlistenBereit()
      if (unlistenStatus) unlistenStatus()
    }
  }, [])

  // Unter Windows hat Rust das Update längst still vorbereitet; der Klick
  // startet nur den Neustart. Unter Android gibt es diesen Weg nicht, dort
  // lädt und installiert derselbe Klick die APK (`updater_core::android`).
  async function handleUpdateClick() {
    if (updatePhase === 'bereit') {
      await updateInstallieren()
      return
    }
    if (!isAndroid) return
    setUpdatePhase('laedt')
    setUpdateProzent(0)
    setUpdateFehler(null)
    try {
      await updateHerunterladen()
    } catch (e) {
      setUpdatePhase('fehler')
      setUpdateFehler(e instanceof Error ? e.message : String(e))
    }
  }

  useEffect(() => {
    onKonfigAenderung?.()
  }, [location.pathname, onKonfigAenderung])

  return (
    <>
      {!chatVollbild && (
        <header className="msm-topbar flex pt-[var(--msm-oben-sicher)] h-[calc(3.5rem+var(--msm-oben-sicher))] sm:h-[calc(4rem+var(--msm-oben-sicher))] items-center justify-between px-3 sm:px-4 md:px-6">
          {/* Linke Seite: Agent-Name & Aktivitätsanzeige */}
          <div className="flex min-w-0 items-center gap-2 sm:gap-3">
            {dashboardEltern && (
              <Kurzinfo text={t('common.back')} seite="anfang">
                <button
                  type="button"
                  onClick={() => navigate(dashboardEltern)}
                  aria-label={t('common.back')}
                  className="grid h-8 w-8 shrink-0 place-items-center rounded-lg border border-outline-variant/40 bg-surface-container-low text-on-surface transition-colors hover:bg-surface-container max-sm:min-h-11 max-sm:min-w-11"
                >
                  <ArrowLeft className="h-4 w-4" aria-hidden="true" />
                </button>
              </Kurzinfo>
            )}
            <div className="flex min-w-0 items-center gap-2">
              <h1 className="truncate font-headline text-base sm:text-title-lg font-bold text-on-surface">{kopfTitel}</h1>
              {((bereich === 'ki' && AI_IS_BETA) || ((bereich === 'chat' || bereich === 'profil') && MESSENGER_IS_BETA) || (bereich === 'dokumente' && DOCS_IS_BETA)) && (
                <span className="hidden md:inline-flex px-1.5 py-0.5 rounded bg-status-warning/15 text-status-warning border border-status-warning/30 text-label-sm font-bold uppercase tracking-wider shrink-0">
                  {t(bereich === 'dokumente' ? 'docs.betaBadge' : bereich === 'chat' || bereich === 'profil' ? 'messenger.betaBadge' : 'ai.betaBadge', 'Beta')}
                </span>
              )}
            </div>
            {isOffline && (
              <button
                type="button"
                onClick={() => void sitzungNeuVerbinden()}
                className="flex items-center gap-1 rounded-full border border-outline-variant/50 bg-surface-container-high/60 px-2 py-0.5 text-label-sm font-medium text-on-surface-variant transition-colors hover:bg-surface-container-high hover:text-on-surface"
              >
                <WifiOff className="h-3 w-3" aria-hidden="true" />
                <span>{t('common.offline')}</span>
              </button>
            )}
            {offeneUebernahme && !isOffline && (
              <div className="flex items-center gap-1 rounded-full border border-status-warning/40 bg-status-warning/10 px-2 py-0.5 text-label-sm font-medium text-status-warning animate-pulse">
                <Eye className="h-3 w-3" aria-hidden="true" />
                <span>{t('mss.einstellungen.banner.aktivitaetLaeuft')}</span>
              </div>
            )}
          </div>

          {/* Desktop-Navigation mit ruhiger, zusammenhängender Segment-Leiste */}
          <nav
            className="hidden md:flex items-center rounded-xl border border-outline-variant/30 bg-surface-container-low/60 p-1 backdrop-blur-sm"
            aria-label={t('mss.app.bereiche')}
          >
            {!isOffline && (
              <Reiter
                aktiv={bereich === 'dashboard'}
                onClick={() => navigate('/')}
                icon={<LayoutDashboard className="h-4 w-4 shrink-0" />}
                label={t('nav.dashboard')}
              />
            )}
            {!isOffline && (
              <Reiter
                aktiv={bereich === 'ki'}
                onClick={() => navigate('/ai')}
                icon={<Bot className="h-4 w-4 shrink-0" />}
                label={t('mss.app.ki', t('nav.ai'))}
              />
            )}
            {!isOffline && darfMessenger && (
              <Reiter
                aktiv={bereich === 'chat'}
                onClick={() => navigate('/chat')}
                icon={<MessageSquare className="h-4 w-4 shrink-0" />}
                label={t('mss.app.messenger', t('nav.chat'))}
                badge={totalMessengerUnread}
                pulse={totalMessengerUnread > 0}
              />
            )}
            {darfKalender && (
              <Reiter
                aktiv={bereich === 'kalender'}
                onClick={() => navigate('/kalender')}
                icon={<CalendarIcon className="h-4 w-4 shrink-0" />}
                label={t('mss.app.kalender')}
              />
            )}
            {darfNotizen && (
              <Reiter
                aktiv={bereich === 'notizen'}
                onClick={() => navigate('/notizen')}
                icon={<StickyNote className="h-4 w-4 shrink-0" />}
                label={t('mss.app.notizen')}
              />
            )}
            {darfDokumente && (
            <Reiter
              aktiv={bereich === 'dokumente'}
              onClick={() => navigate('/dokumente')}
              icon={<FileText className="h-4 w-4 shrink-0" />}
              label={t('mss.app.dokumente')}
            />
          )}
            {darfTresor && (
              <Reiter
                aktiv={bereich === 'tresor'}
                onClick={() => navigate('/tresor')}
                icon={<KeyRound className="h-4 w-4 shrink-0" />}
                label={t('mss.app.tresor')}
              />
            )}
            {darfPaesse && (
              <Reiter
                aktiv={bereich === 'paesse'}
                onClick={() => navigate('/passes')}
                icon={<Award className="h-4 w-4 shrink-0" />}
                label={t('nav.passes')}
              />
            )}
            {darfTeams && (
              <Reiter
                aktiv={bereich === 'teams'}
                onClick={() => navigate('/teams')}
                icon={<Users className="h-4 w-4 shrink-0" />}
                label={t('teams.title', 'Team')}
                badge={teamInvitationCount}
                pulse={teamInvitationCount > 0}
              />
            )}
            {darfHilfe && (
              <Reiter
                aktiv={bereich === 'hilfe'}
                onClick={() => navigate('/docs')}
                icon={<BookOpen className="h-4 w-4 shrink-0" />}
                label={t('nav.docs')}
              />
            )}
          </nav>

          {/* Rechte Seite: UpdateBadge + 1-Tap Smartcard (Android) + Glocke + Profil-Avatar + Menü */}
          <div className="flex items-center gap-1.5 sm:gap-2">
            {updateInfo && (isAndroid || updatePhase === 'bereit') && (
              <UpdateBadge
                neueVersion={updateInfo.version}
                phase={updatePhase}
                prozent={updateProzent}
                fehlerText={updateFehler}
                onInstallieren={() => void handleUpdateClick()}
              />
            )}

            {isAndroid && darfTresor && (
              <Kurzinfo text={t('mss.vault.walletModus', 'Smartcard-Wallet')} seite="ende">
                <button
                  type="button"
                  onClick={() => window.dispatchEvent(new Event('msm:open-wallet'))}
                  className="grid h-9 w-9 place-items-center rounded-xl border border-primary/30 bg-primary/10 text-primary hover:bg-primary/20 transition-all active:scale-95"
                  aria-label={t('mss.vault.walletModus', 'Smartcard-Wallet')}
                >
                  <QrCode className="h-4 w-4" aria-hidden="true" />
                </button>
              </Kurzinfo>
            )}

            <BenachrichtigungsGlocke placement="bottom" align="right" />

            {/* Profil-Avatar Dropdown */}
            <ProfileDropdown
              user={user}
              items={profileItems}
              placement="bottom-right"
              status={!isOffline && darfMessenger ? presenceStatus : undefined}
              onStatusChange={!isOffline && darfMessenger ? handlePresenceChange : undefined}
              effectiveStatus={!isOffline && darfMessenger ? presenceEffektiv : undefined}
            />

            {/* Mobile Menü-Knopf */}
            <button
              type="button"
              onClick={() => setMobileMenuOffen(!mobileMenuOffen)}
              className="flex h-10 w-10 sm:h-9 sm:w-9 shrink-0 items-center justify-center rounded-full bg-surface-container-high/85 hover:bg-surface-container-high text-on-surface hover:text-primary border border-outline-variant/30 backdrop-blur-md shadow-sm transition-all active:scale-95 md:hidden"
              aria-label={t('mss.app.menueOeffnen')}
              aria-expanded={mobileMenuOffen}
            >
              {mobileMenuOffen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
            </button>
          </div>
        </header>
      )}

      {/* Mobile Drawer / Overlay */}
      {mobileMenuOffen && (
        <div className="fixed inset-0 z-50 flex flex-col justify-end bg-background/80 backdrop-blur-sm md:hidden animate-fade-in">
          <div className="fixed inset-0" onClick={() => setMobileMenuOffen(false)} />
          <div className="relative z-10 w-full max-h-[85vh] overflow-y-auto overscroll-contain rounded-t-3xl border-t border-outline-variant/40 bg-surface-container-low/95 backdrop-blur-2xl p-4 pb-8 shadow-2xl space-y-3.5">
            <div className="flex items-center justify-between pb-3 border-b border-outline-variant/30">
              <div className="flex items-center gap-3 min-w-0">
                <Avatar
                  src={user?.avatar_url}
                  frameSrc={user?.avatar_frame_url}
                  name={user?.username}
                  size="md"
                />
                <div className="min-w-0">
                  <span className="font-headline font-semibold text-sm text-on-surface block truncate">{user?.username || KI_NAME}</span>
                  <p className="text-xs text-on-surface-variant truncate">{user?.email}</p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setMobileMenuOffen(false)}
                className="grid h-9 w-9 place-items-center rounded-full bg-surface-container-high/80 text-on-surface-variant hover:text-on-surface transition-colors"
                aria-label={t('common.close', 'Schließen')}
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {/* Hauptmodule als übersichtliches 2×3-Kachel-Raster */}
            <nav aria-label={t('mss.app.bereiche')} className="space-y-3">
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                {!isOffline && (
                  <button
                    type="button"
                    onClick={() => { navigate('/'); setMobileMenuOffen(false); }}
                    className={`flex flex-col items-start gap-2 rounded-2xl p-3 text-left transition-all active:scale-95 border ${
                      bereich === 'dashboard'
                        ? 'bg-primary/15 text-primary border-primary/40 shadow-sm'
                        : 'bg-surface-container/70 text-on-surface border-outline-variant/25 hover:bg-surface-container-high'
                    }`}
                  >
                    <div className={`grid h-9 w-9 place-items-center rounded-xl ${bereich === 'dashboard' ? 'bg-primary/20 text-primary' : 'bg-surface-container-high text-on-surface-variant'}`}>
                      <LayoutDashboard className="h-4 w-4" />
                    </div>
                    <span className="text-xs font-semibold truncate w-full">{t('nav.dashboard')}</span>
                  </button>
                )}

                {!isOffline && (
                  <button
                    type="button"
                    onClick={() => { navigate('/ai'); setMobileMenuOffen(false); }}
                    className={`flex flex-col items-start gap-2 rounded-2xl p-3 text-left transition-all active:scale-95 border ${
                      bereich === 'ki'
                        ? 'bg-primary/15 text-primary border-primary/40 shadow-sm'
                        : 'bg-surface-container/70 text-on-surface border-outline-variant/25 hover:bg-surface-container-high'
                    }`}
                  >
                    <div className="flex w-full items-center justify-between">
                      <div className={`grid h-9 w-9 place-items-center rounded-xl ${bereich === 'ki' ? 'bg-primary/20 text-primary' : 'bg-surface-container-high text-on-surface-variant'}`}>
                        <Bot className="h-4 w-4" />
                      </div>
                      {AI_IS_BETA && (
                        <span className="px-1.5 py-0.5 rounded bg-status-warning/15 text-status-warning border border-status-warning/30 text-label-sm font-bold uppercase tracking-wider">
                          {t('ai.betaBadge', 'Beta')}
                        </span>
                      )}
                    </div>
                    <span className="text-xs font-semibold truncate w-full">{t('mss.app.ki', t('nav.ai'))}</span>
                  </button>
                )}

                {!isOffline && darfMessenger && (
                  <button
                    type="button"
                    onClick={() => { navigate('/chat'); setMobileMenuOffen(false); }}
                    className={`flex flex-col items-start gap-2 rounded-2xl p-3 text-left transition-all active:scale-95 border ${
                      bereich === 'chat'
                        ? 'bg-primary/15 text-primary border-primary/40 shadow-sm'
                        : 'bg-surface-container/70 text-on-surface border-outline-variant/25 hover:bg-surface-container-high'
                    }`}
                  >
                    <div className="flex w-full items-center justify-between">
                      <div className={`grid h-9 w-9 place-items-center rounded-xl ${bereich === 'chat' ? 'bg-primary/20 text-primary' : 'bg-surface-container-high text-on-surface-variant'}`}>
                        <MessageSquare className="h-4 w-4" />
                      </div>
                      {totalMessengerUnread > 0 ? (
                        <span className="inline-flex items-center justify-center px-1.5 py-0.5 text-label-sm font-bold rounded-full bg-primary text-on-primary">
                          {totalMessengerUnread > 99 ? '99+' : totalMessengerUnread}
                        </span>
                      ) : MESSENGER_IS_BETA ? (
                        <span className="px-1.5 py-0.5 rounded bg-status-warning/15 text-status-warning border border-status-warning/30 text-label-sm font-bold uppercase tracking-wider">
                          {t('messenger.betaBadge', 'Beta')}
                        </span>
                      ) : null}
                    </div>
                    <span className="text-xs font-semibold truncate w-full">{t('mss.app.messenger', t('nav.chat'))}</span>
                  </button>
                )}

                {darfKalender && (
                  <button
                    type="button"
                    onClick={() => { navigate('/kalender'); setMobileMenuOffen(false); }}
                    className={`flex flex-col items-start gap-2 rounded-2xl p-3 text-left transition-all active:scale-95 border ${
                      bereich === 'kalender'
                        ? 'bg-primary/15 text-primary border-primary/40 shadow-sm'
                        : 'bg-surface-container/70 text-on-surface border-outline-variant/25 hover:bg-surface-container-high'
                    }`}
                  >
                    <div className={`grid h-9 w-9 place-items-center rounded-xl ${bereich === 'kalender' ? 'bg-primary/20 text-primary' : 'bg-surface-container-high text-on-surface-variant'}`}>
                      <CalendarIcon className="h-4 w-4" />
                    </div>
                    <span className="text-xs font-semibold truncate w-full">{t('mss.app.kalender')}</span>
                  </button>
                )}

                {darfNotizen && (
                  <button
                    type="button"
                    onClick={() => { navigate('/notizen'); setMobileMenuOffen(false); }}
                    className={`flex flex-col items-start gap-2 rounded-2xl p-3 text-left transition-all active:scale-95 border ${
                      bereich === 'notizen'
                        ? 'bg-primary/15 text-primary border-primary/40 shadow-sm'
                        : 'bg-surface-container/70 text-on-surface border-outline-variant/25 hover:bg-surface-container-high'
                    }`}
                  >
                    <div className={`grid h-9 w-9 place-items-center rounded-xl ${bereich === 'notizen' ? 'bg-primary/20 text-primary' : 'bg-surface-container-high text-on-surface-variant'}`}>
                      <StickyNote className="h-4 w-4" />
                    </div>
                    <span className="text-xs font-semibold truncate w-full">{t('mss.app.notizen')}</span>
                  </button>
                )}

                {darfTresor && (
                  <button
                    type="button"
                    onClick={() => { navigate('/tresor'); setMobileMenuOffen(false); }}
                    className={`flex flex-col items-start gap-2 rounded-2xl p-3 text-left transition-all active:scale-95 border ${
                      bereich === 'tresor'
                        ? 'bg-primary/15 text-primary border-primary/40 shadow-sm'
                        : 'bg-surface-container/70 text-on-surface border-outline-variant/25 hover:bg-surface-container-high'
                    }`}
                  >
                    <div className={`grid h-9 w-9 place-items-center rounded-xl ${bereich === 'tresor' ? 'bg-primary/20 text-primary' : 'bg-surface-container-high text-on-surface-variant'}`}>
                      <KeyRound className="h-4 w-4" />
                    </div>
                    <span className="text-xs font-semibold truncate w-full">{t('mss.app.tresor')}</span>
                  </button>
                )}
              </div>

              {/* Sekundäre Bereiche kompakt in 2 Spalten */}
              <div className="grid grid-cols-2 gap-1.5 pt-2.5 border-t border-outline-variant/30">
                {darfDokumente && (
                  <button
                    type="button"
                    onClick={() => { navigate('/dokumente'); setMobileMenuOffen(false); }}
                    className={`flex items-center gap-2.5 rounded-xl px-3 py-2 text-xs font-medium transition-colors border ${
                      bereich === 'dokumente'
                        ? 'bg-primary/15 text-primary border-primary/30'
                        : 'bg-surface-container/40 text-on-surface border-outline-variant/20 hover:bg-surface-container-high'
                    }`}
                  >
                    <FileText className="h-4 w-4 shrink-0 text-on-surface-variant" />
                    <span className="truncate">{t('mss.app.dokumente')}</span>
                    {DOCS_IS_BETA && (
                      <span className="ml-auto shrink-0 px-1.5 py-0.5 rounded bg-status-warning/15 text-status-warning border border-status-warning/30 text-label-sm font-bold uppercase tracking-wider">
                        {t('docs.betaBadge', 'Beta')}
                      </span>
                    )}
                  </button>
                )}

                {!isOffline && darfPaesse && (
                  <button
                    type="button"
                    onClick={() => { navigate('/passes'); setMobileMenuOffen(false); }}
                    className={`flex items-center gap-2.5 rounded-xl px-3 py-2 text-xs font-medium transition-colors border ${
                      bereich === 'paesse'
                        ? 'bg-primary/15 text-primary border-primary/30'
                        : 'bg-surface-container/40 text-on-surface border-outline-variant/20 hover:bg-surface-container-high'
                    }`}
                  >
                    <Award className="h-4 w-4 shrink-0 text-on-surface-variant" />
                    <span className="truncate">{t('nav.passes')}</span>
                  </button>
                )}

                {!isOffline && darfTeams && (
                  <button
                    type="button"
                    onClick={() => { navigate('/teams'); setMobileMenuOffen(false); }}
                    className={`flex items-center gap-2.5 rounded-xl px-3 py-2 text-xs font-medium transition-colors border ${
                      bereich === 'teams'
                        ? 'bg-primary/15 text-primary border-primary/30'
                        : 'bg-surface-container/40 text-on-surface border-outline-variant/20 hover:bg-surface-container-high'
                    }`}
                  >
                    <Users className="h-4 w-4 shrink-0 text-on-surface-variant" />
                    <span className="truncate">{t('teams.title', 'Team')}</span>
                    {teamInvitationCount > 0 && (
                      <span className="ml-auto inline-flex items-center justify-center px-1.5 py-0.5 text-label-sm font-bold rounded-full bg-primary text-on-primary">
                        {teamInvitationCount > 99 ? '99+' : teamInvitationCount}
                      </span>
                    )}
                  </button>
                )}

                {darfHilfe && (
                  <button
                    type="button"
                    onClick={() => { navigate('/docs'); setMobileMenuOffen(false); }}
                    className={`flex items-center gap-2.5 rounded-xl px-3 py-2 text-xs font-medium transition-colors border ${
                      bereich === 'hilfe'
                        ? 'bg-primary/15 text-primary border-primary/30'
                        : 'bg-surface-container/40 text-on-surface border-outline-variant/20 hover:bg-surface-container-high'
                    }`}
                  >
                    <BookOpen className="h-4 w-4 shrink-0 text-on-surface-variant" />
                    <span className="truncate">{t('nav.docs')}</span>
                  </button>
                )}

                <button
                  type="button"
                  onClick={() => { navigate('/einstellungen'); setMobileMenuOffen(false); }}
                  className={`flex items-center gap-2.5 rounded-xl px-3 py-2 text-xs font-medium transition-colors border ${
                    bereich === 'einstellungen'
                      ? 'bg-primary/15 text-primary border-primary/30'
                      : 'bg-surface-container/40 text-on-surface border-outline-variant/20 hover:bg-surface-container-high'
                  }`}
                >
                  <SettingsIcon className="h-4 w-4 shrink-0 text-on-surface-variant" />
                  <span className="truncate">{t('common.settings')}</span>
                </button>
              </div>
            </nav>

            <div className="flex items-center justify-between gap-2 pt-2.5 border-t border-outline-variant/30">
              <button
                type="button"
                onClick={() => {
                  setMobileMenuOffen(false)
                  const downloadUrl = isAndroid
                    ? 'https://github.com/mauntingstudios/maunting-service-manager/releases/latest/download/MauntingSecureBrowser.apk'
                    : 'https://github.com/mauntingstudios/maunting-service-manager/releases/latest/download/MauntingPontis-Setup.exe'
                  void oeffneBrowser(downloadUrl)
                }}
                className="flex items-center gap-2 rounded-xl px-3 py-2 text-xs font-medium text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors truncate"
              >
                <Globe className="h-3.5 w-3.5 text-primary shrink-0" />
                <span className="truncate">{isAndroid ? t('mss.app.browserLadenAndroid') : t('mss.app.browserInstallieren')}</span>
              </button>
              <button
                type="button"
                onClick={() => { setMobileMenuOffen(false); void abmelden(); }}
                className="flex shrink-0 items-center gap-2 rounded-xl px-3 py-2 text-xs font-medium text-status-destructive hover:bg-status-destructive/10 transition-colors"
              >
                <LogOut className="h-3.5 w-3.5" />
                <span>{t('mss.app.abmelden')}</span>
              </button>
            </div>
          </div>
        </div>
      )}
      {/* Hauptinhalt — Dashboard, KI, Tresor, Chat, Dokumente, Kalender, Notizen und Teams füllen den Raum vollflächig (p-0).
          Jede Seite bindet ihren atmosphärischen Hintergrund nahtlos bis zum oberen Rand ein. */}
      <main className={`isolate relative flex flex-1 min-h-0 flex-col overflow-hidden ${bereich === 'ki' || bereich === 'chat' || bereich === 'dokumente' || bereich === 'tresor' || bereich === 'teams' || bereich === 'kalender' || bereich === 'notizen' || bereich === 'dashboard' ? 'p-0' : 'p-margin-mobile md:p-margin-desktop'}`}>
        {(bereich === 'profil' || bereich === 'einstellungen' || bereich === 'gedaechtnis' || bereich === 'paesse') && (
          <SeitenTageszeitHintergrund />
        )}
        <div className="relative z-10 flex h-full w-full flex-1 min-h-0 flex-col overflow-hidden">
          {bereich === 'dashboard' ? (
            <DashboardBereich />
          ) : bereich === 'ki' ? (
            isOffline ? (
              <div className="msm-card mx-auto mt-16 max-w-md p-6 text-center" role="status">
                <WifiOff className="mx-auto mb-3 h-8 w-8 text-on-surface-variant" aria-hidden="true" />
                <p className="text-sm text-on-surface-variant">{t('common.offline')}</p>
              </div>
            ) : darfChatten ? (
              <div className="flex h-full w-full flex-1 min-h-0 flex-col overflow-hidden">
                <div className="flex-1 min-h-0 overflow-hidden">
                  <Ai
                    appFaehigkeiten={{
                      computer_use: konfig ? konfig.computer_use_aktiv : null,
                      artifact_install: konfig ? konfig.artifact_install_aktiv : null,
                    }}
                  />
                </div>
              </div>
            ) : (
              <KeinChatrecht />
            )
          ) : bereich === 'chat' ? (
            <div className="flex h-full w-full flex-1 min-h-0 flex-col overflow-hidden">
              <Messenger />
            </div>
          ) : bereich === 'profil' ? (
            <div className="w-full flex-1 min-h-0 overflow-y-auto">
              <Benutzerprofil />
            </div>
          ) : bereich === 'kalender' ? (
            <div className="flex h-full w-full flex-1 min-h-0 flex-col overflow-hidden">
              <Calendar />
            </div>
          ) : bereich === 'notizen' ? (
            <div className="flex h-full w-full flex-1 min-h-0 flex-col overflow-hidden">
              <Notes />
            </div>
          ) : bereich === 'dokumente' ? (
            <div className="flex h-full w-full flex-1 min-h-0 flex-col overflow-hidden">
              <DocsEmbedded />
            </div>
          ) : bereich === 'gedaechtnis' ? (
            <div className="mx-auto w-full max-w-6xl flex-1 min-h-0 overflow-y-auto px-4 py-5 pb-8 sm:px-6 lg:px-8">
              <AiTab />
            </div>
          ) : bereich === 'tresor' ? (
            <div className="flex h-full w-full flex-1 min-h-0 flex-col overflow-hidden">
              <VaultView />
            </div>
          ) : bereich === 'paesse' ? (
            <div className="mx-auto w-full max-w-6xl flex-1 min-h-0 overflow-y-auto px-4 py-5 pb-8 sm:px-6 lg:px-8">
              <Passes />
            </div>
          ) : bereich === 'teams' ? (
            <div className="flex h-full w-full flex-1 min-h-0 flex-col overflow-hidden">
              <Teams />
            </div>
          ) : bereich === 'hilfe' ? (
            <HilfeBereich />
          ) : (
            <div className="mx-auto w-full max-w-[1440px] flex-1 min-h-0 overflow-y-auto px-4 py-5 pb-8 sm:px-6 lg:px-8">
              <Einstellungen onKonfigAenderung={onKonfigAenderung} offline={isOffline} />
            </div>
          )}
        </div>
      </main>
    </>
  )
}

const BEREICH_TITEL = {
  chat: 'mss.app.messenger',
  profil: 'mss.app.messenger',
  kalender: 'mss.app.kalender',
  notizen: 'mss.app.notizen',
  dokumente: 'mss.app.dokumente',
  gedaechtnis: 'mss.app.gedaechtnis',
  tresor: 'mss.app.tresor',
  paesse: 'nav.passes',
  teams: 'teams.title',
  hilfe: 'nav.docs',
  einstellungen: 'common.settings',
} as const

/** Segmented Reiter mit ruhiger Optik: Aktiver Tab hebt sich soft ab, Inaktive bleiben dezent */
function Reiter({
  aktiv,
  onClick,
  label,
  icon,
  badge,
  pulse,
}: {
  aktiv: boolean
  onClick: () => void
  label: string
  icon?: ReactNode
  badge?: number
  pulse?: boolean
}) {
  // Ohne xl steht bei inaktiven Reitern nur das Symbol; die Kurzinfo nennt dann den Namen.
  return (
    <Kurzinfo text={label} className={aktiv ? '!hidden' : 'xl:!hidden'}>
      <button
        type="button"
        onClick={onClick}
        aria-pressed={aktiv}
        aria-label={label}
        data-mss-reiter={aktiv ? 'aktiv' : 'inaktiv'}
        className={`group relative flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium transition-all ${
          aktiv
            ? 'bg-surface-container-high text-primary shadow-sm font-semibold'
            : 'text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high/40'
        }`}
      >
        <div className="relative flex items-center justify-center">
          {icon}
          {pulse && (
            <span className="absolute -top-1 -right-1 flex h-2 w-2">
              <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-primary opacity-75" />
              <span className="relative inline-flex rounded-full h-2 w-2 bg-primary" />
            </span>
          )}
        </div>
        <span className={aktiv ? 'inline' : 'hidden xl:inline'}>{label}</span>
        {badge !== undefined && badge > 0 && (
          <span className="inline-flex items-center justify-center px-1.5 py-0.5 text-label-sm font-bold rounded-full bg-primary text-on-primary ml-0.5">
            {badge > 99 ? '99+' : badge}
          </span>
        )}
      </button>
    </Kurzinfo>
  )
}

function ProfilUmleitung() {
  const { search } = useLocation()
  const wunsch = new URLSearchParams(search).get('tab')
  return <Navigate to={wunsch ? `/einstellungen?tab=${encodeURIComponent(wunsch)}` : '/einstellungen?tab=profil'} replace />
}

function KeinChatrecht() {
  const { t } = useTranslation()
  return (
    <div className="msm-card mx-auto mt-16 max-w-md p-6 text-center">
      <p className="text-sm text-on-surface-variant">{t('mss.app.keinChatrecht')}</p>
    </div>
  )
}

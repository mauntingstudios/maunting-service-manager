/**
 * Die Oberfläche von Maunting Pontis.
 *
 * Oben Tabs und Navigation, in der Mitte die Seite (eine Webview von Rust),
 * am Handy statt oben eine Leiste unten (`HandyLeiste`, wie Chrome mit
 * Adressleiste unten) und darüber nur der Rand der Statusleiste,
 * daneben die Seitenleiste, falls gewählt (sonst stehen ihre Einträge im
 * Menü oder oben), und ein Panel für Lesezeichen, Verlauf,
 * Downloads und, gekoppelt, die Seiten von MSS. Die Einstellungen sind eine
 * eigene Seite im Tab (`einstellungen/`). Welches Panel
 * offen ist, sagt die Route des MemoryRouters (`leiste/module.ts`).
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { MemoryRouter, useLocation, useNavigate } from 'react-router-dom'
import { listen } from '@tauri-apps/api/event'

import { ThirdPartyPrivacyDialog } from '@/features/privacy/ThirdPartyPrivacyDialog'
import { BrowserBestaetigungDialog } from '@/components/BrowserBestaetigungDialog'
import { PasskeyFernBestaetigung } from '@/components/PasskeyFernBestaetigung'
import { AnrufEbene } from '@/components/calling/AnrufEbene'
import { PanelPopupModal } from '@/components/popups/PanelPopupModal'
import { ServerIncidentNotifier } from '@/components/notifications/ServerIncidentNotifier'
import { FreundschaftsWache } from '@/components/social/FreundschaftsWache'
import { ConfirmDialog } from '@/components/app/ConfirmDialog'
import { PromptDialog } from '@/components/app/PromptDialog'
import { ABGEMELDET } from '@/desktop/auth'
import { SmartcardWalletModal } from '@/desktop/vault/SmartcardWalletModal'
import { eingangBeobachten } from '@/desktop/vault/tresorEingang'
import { tresorAutoSperrQuelle, useVaultStore } from '@/desktop/vault/vaultStore'
import { teamTresorAutoSperrQuelle, useTeamVaultStore } from '@/desktop/vault/teamVaultStore'
import { useAutoSperre } from '@/hooks/useAutoSperre'
import { useMessengerSperreBereitschaft } from '@/hooks/useMessengerSperre'
import { useFensterRahmen } from '@/hooks/useFensterRahmen'
import { useHasPermission } from '@/hooks/useHasPermission'
import { usePresenceAndActivity } from '@/hooks/usePresenceAndActivity'
import { useAuthStore } from '@/stores/authStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { useCallStore } from '@/stores/useCallStore'
import { useAndroidChatOpen } from '@/lib/androidChatRoute'

import { Adresszeile, type AdresszeileGriff } from './kopf/Adresszeile'
import { HandyLeiste } from './kopf/HandyLeiste'
import { Kopfleiste } from './kopf/Kopfleiste'
import { Navigationsleiste } from './kopf/Navigationsleiste'
import { Suchleiste } from './kopf/Suchleiste'
import { VertikaleTableiste } from './kopf/VertikaleTableiste'
import { Panel } from './leiste/Panel'
import { panelAusPfad } from './leiste/module'
import { Seitenleiste } from './leiste/Seitenleiste'
import { MessengerHintergrund } from './MessengerHintergrund'
import { useOhneEdgeMenue } from './seite/EigenesMenue'
import { FormularLeiste } from './seite/FormularLeiste'
import { Meldungsleiste } from './seite/Meldungsleiste'
import { Seitenflaeche } from './seite/Seitenflaeche'
import { WALLET_EREIGNIS } from './seite/start/walletEinstieg'
import { useAktualisierung } from './services/aktualisierung'
import { useDrittanbieterHinweisStore } from './services/drittanbieterHinweisStore'
import { useEinstellungenStore } from './services/einstellungenStore'
import { useDownloadHinweis } from './services/useDownloadHinweis'
import { useGeraetKonfig } from './services/geraetKonfig'
import { useAnsicht } from './entwickler/werkzeuge'
import { kuerzelAusfuehren, useKuerzel, type KuerzelZiele } from './services/kuerzel'
import { neuerTabEreignisse, tabEreignisse, untersuchenEreignisse } from './services/nativ'
import { erweiterungenStarten } from './erweiterungen/erweiterungen'
import { useLeistung } from './services/leistung'
import { useDarstellung } from './services/darstellung'
import { useWetterWidget } from './services/wetterWidget'
import { istAndroid } from './services/plattform'
import { istGekoppelt, useSitzung, useSitzungsLauf } from './services/sitzung'
import { useTabsStore } from './services/tabsStore'
import { useTabWechselSperre } from './services/useTabWechselSperre'
import { einrichten as gesperrtEinrichten } from './services/tresorGesperrt'
import { useWidget } from './services/widget'
import { useUeberdeckungBeobachten } from './services/ueberdeckung'
import { useVerlaufFrist } from './services/verlaufStore'
import { zurueckSchliessenOffen } from '@maunting/ui'
import { Uebersetzungsleiste } from './uebersetzung/Uebersetzungsleiste'
import { useUebersetzung } from './uebersetzung/ablauf'
import { nativ } from './services/nativ'
import { normalizePanelLanguage } from '@/config/panelLocales'
import i18n from '@/i18n'
import { vollbildHinweis } from './seite/vollbildHinweis'
import { useSuche } from './services/suche'
import { SaisonDeko } from '@/season/SaisonDeko'

declare global {
  interface Window {
    __msbZurueck?: () => boolean
  }
}

export function BrowserApp() {
  useFensterRahmen()
  return (
    <MemoryRouter initialEntries={['/']}>
      <Wurzel />
    </MemoryRouter>
  )
}

/** Ereignisse aus den Tabs: Tastenkürzel an die Kürzel, alles andere an den Store. */
function useTabEreignisse(ziele: KuerzelZiele, onVollbild?: (an: boolean) => void) {
  const aktuell = useRef(ziele)
  aktuell.current = ziele
  useEffect(() => {
    let abmelden: (() => void) | null = null
    let aktiv = true
    void tabEreignisse((e) => {
      if (e.art === 'taste') return kuerzelAusfuehren(e.taste, aktuell.current)
      if (e.art === 'vollbild') {
        onVollbild?.(e.an)
        vollbildHinweis(e.an, useTabsStore.getState().tabs.find((t) => t.id === e.id)?.url)
      }
      useTabsStore.getState().ereignis(e)
    }).then((weg) => {
      if (aktiv) abmelden = weg
      else weg()
    })
    return () => {
      aktiv = false
      abmelden?.()
    }
  }, [onVollbild])
}

const PROFIL_TAB_ZIEL: Record<string, string> = {
  devices: 'sicherheit',
  security: 'sicherheit',
  messenger: 'sicherheit',
  password: 'sicherheit',
  '2fa': 'sicherheit',
  tresor: 'sicherheit',
  social: 'soziales',
  activity: 'aktivitaet',
  milestones: 'aktivitaet',
  achievements: 'aktivitaet',
  stats: 'aktivitaet',
  account: 'konto',
  ai: 'ki',
}

function Wurzel() {
  const navigate = useNavigate()
  const { pathname, search } = useLocation()
  const adresszeile = useRef<AdresszeileGriff>(null)
  const pfad = useRef(pathname)
  pfad.current = pathname
  useOhneEdgeMenue()

  useEffect(() => {
    if (pathname !== '/profile') return
    const wunsch = new URLSearchParams(search).get('tab') ?? ''
    useTabsStore.getState().einstellungen(PROFIL_TAB_ZIEL[wunsch] ?? 'profil')
    navigate('/', { replace: true })
  }, [pathname, search, navigate])

  const stand = useSitzung((s) => s.stand)
  const gekoppelt = istGekoppelt(stand)
  const angemeldet = stand === 'an'
  const socialEnabled = usePublicSettingsStore((s) => s.social_enabled)
  const canUseMessenger = useHasPermission('messenger.use')
  const social = socialEnabled && canUseMessenger
  const tresorOffen = useVaultStore((s) => s.isUnlocked)
  const teamTresorOffen = useTeamVaultStore((s) => s.isUnlocked)
  const anruf = useCallStore((s) => s.state !== 'idle')
  const leiste = useEinstellungenStore((s) => s.leiste)
  const panelSeite = useEinstellungenStore((s) => s.panelSeite)
  const tabAusrichtung = useEinstellungenStore((s) => s.tabAusrichtung)
  const handy = istAndroid()
  // `/user/<id>` liegt zwar im Chat-Panel, zeigt aber das Profil statt der
  // Messenger-Seite; dort läuft der Kern nicht. Nur wenn die Messenger-Seite
  // wirklich montiert ist, pausiert die Hintergrundwache.
  const messengerOffen =
    panelAusPfad(pathname) === 'chat' && !pathname.startsWith('/user/')
  const [imVollbild, setImVollbild] = useState(false)
  const ausstehenderDrittanbieter = useDrittanbieterHinweisStore((s) => s.ausstehend)
  const schliesseDrittanbieter = useDrittanbieterHinweisStore((s) => s.schliessen)

  useSitzungsLauf()
  useDownloadHinweis()
  useUeberdeckungBeobachten()
  useVerlaufFrist()
  useLeistung()
  useDarstellung()
  useWetterWidget()
  // Dieselben Schlösser wie in MSS: Tresor und Messenger sperren sich selbst.
  useAutoSperre(tresorAutoSperrQuelle, tresorOffen)
  useAutoSperre(teamTresorAutoSperrQuelle, teamTresorOffen)
  useMessengerSperreBereitschaft()
  useTabWechselSperre()
  usePresenceAndActivity(angemeldet && social, angemeldet && social)
  useEffect(() => (gekoppelt ? eingangBeobachten() : undefined), [gekoppelt])
  useAndroidChatOpen(gekoppelt && angemeldet, social, navigate)

  // Gerätebenachrichtigungen sind am Konto an: den Android-Dienst nach dem
  // Start sicherstellen. Er überlebt danach Neustart und Update.
  useEffect(() => {
    if (!angemeldet || !istAndroid() || !navigator.onLine) return
    const user = useAuthStore.getState().user
    if (!user) return
    void import('@/services/hintergrunddienst')
      .then((m) => m.sicherstellen(user.device_notifications !== false))
      .catch(() => {})
  }, [angemeldet])

  // Die Android-Berechtigung gehört an den Anfang, nicht an eine Testmeldung:
  // ohne sie läuft der Dienst, aber keine Meldung erscheint.
  useEffect(() => {
    if (!angemeldet || !istAndroid()) return
    const user = useAuthStore.getState().user
    if (!user || user.device_notifications === false) return
    const timer = window.setTimeout(() => {
      void import('@/lib/benachrichtigung')
        .then((m) => m.pruefeUndFrageGeraeteBerechtigung())
        .catch(() => {})
    }, 1500)
    return () => window.clearTimeout(timer)
  }, [angemeldet])
  // Offen einmal eingerichtet, kann der Browser auch bei gesperrtem Tresor
  // speichern. Erst nach dem Abgleich: sonst fehlte das Schlüsselpaar des
  // Tresors noch, und es entstünde ein zweites.
  const tresorAbgeglichen = useVaultStore((s) => s.isUnlocked && s.syncStatus === 'synced')
  useEffect(() => {
    if (gekoppelt && tresorAbgeglichen) void gesperrtEinrichten().catch(() => false)
  }, [gekoppelt, tresorAbgeglichen])

  useEffect(() => {
    void useGeraetKonfig.getState().laden()
    void useTabsStore.getState().hochfahren()
  }, [])
  useEffect(() => {
    const zurKopplung = () => {
      navigate('/koppeln')
    }
    window.addEventListener(ABGEMELDET, zurKopplung)
    return () => window.removeEventListener(ABGEMELDET, zurKopplung)
  }, [navigate])
  // Der Wallet-Einstieg (Suchleiste, Smartcard-Widget) öffnet per Ereignis —
  // dasselbe wie in MSS, erst nach Geräte-Auth (`walletEinstieg.ts`).
  const [walletOffen, setWalletOffen] = useState(false)
  useEffect(() => {
    const oeffnen = () => setWalletOffen(true)
    window.addEventListener(WALLET_EREIGNIS, oeffnen)
    return () => window.removeEventListener(WALLET_EREIGNIS, oeffnen)
  }, [])
  useEffect(() => {
    let aus: (() => void) | null = null
    let weg = false
    void erweiterungenStarten().then((f) => (weg ? f() : (aus = f)))
    return () => {
      weg = true
      aus?.()
    }
  }, [])

  useEffect(() => {
    let unlistenUntersuchen: (() => void) | null = null
    let unlistenNeuerTab: (() => void) | null = null
    let unlistenKontextBefehl: (() => void) | null = null
    let aktiv = true

    void untersuchenEreignisse((daten) => {
      const { setUntersuchen, setAnsicht } = useAnsicht.getState()
      setUntersuchen({ tab: daten.tab, x: daten.x / window.devicePixelRatio, y: daten.y / window.devicePixelRatio })
      setAnsicht('elemente')
      navigate('/entwickler')
    }).then((weg) => {
      if (aktiv) unlistenUntersuchen = weg
      else weg()
    })

    void neuerTabEreignisse((daten) => {
      useTabsStore.getState().neuerTab(daten.url, { privat: daten.privat })
    }).then((weg) => {
      if (aktiv) unlistenNeuerTab = weg
      else weg()
    })

    void listen<{ aktion: string; tab: string; url?: string; privat?: boolean; hintergrund?: boolean; x?: number; y?: number }>(
      'msb:kontext-befehl',
      (e) => {
        const d = e.payload
        if (d.aktion === 'neu_laden') {
          useTabsStore.getState().aktion('neu_laden')
        } else if (d.aktion === 'zurueck') {
          useTabsStore.getState().aktion('zurueck')
        } else if (d.aktion === 'vor') {
          useTabsStore.getState().aktion('vor')
        } else if (d.aktion === 'neuer_tab' && d.url) {
          useTabsStore.getState().neuerTab(d.url, { nach: d.tab, privat: d.privat, hintergrund: d.hintergrund })
        } else if (d.aktion === 'untersuchen') {
          const { setUntersuchen, setAnsicht } = useAnsicht.getState()
          setUntersuchen({ tab: d.tab, x: (d.x ?? 0) / window.devicePixelRatio, y: (d.y ?? 0) / window.devicePixelRatio })
          setAnsicht('elemente')
          navigate('/entwickler')
        } else if (d.aktion === 'uebersetzen') {
          const tab = useTabsStore.getState().tabs.find((t) => t.id === d.tab)
          if (tab) {
            const sprache = normalizePanelLanguage(i18n.language)
            void useUebersetzung.getState().oeffnen(tab, sprache)
          }
        } else if (d.aktion === 'drucken') {
          void nativ.tabDrucken(d.tab)
        } else if (d.aktion === 'seite_speichern') {
          const tab = useTabsStore.getState().tabs.find((t) => t.id === d.tab)
          if (tab?.url) {
            void nativ.downloadOeffnen(tab.url).catch(() => null)
          }
        } else if (d.aktion === 'bild_speichern' && d.url) {
          void nativ.downloadOeffnen(d.url).catch(() => null)
        }
      },
    ).then((weg) => {
      if (aktiv) unlistenKontextBefehl = weg
      else weg()
    })

    const aufGeheZu = (e: Event) => {
      const ce = e as CustomEvent<string>
      if (typeof ce.detail === 'string') navigate(ce.detail)
    }
    window.addEventListener('msb:gehe-zu', aufGeheZu)

    return () => {
      aktiv = false
      window.removeEventListener('msb:gehe-zu', aufGeheZu)
      unlistenUntersuchen?.()
      unlistenNeuerTab?.()
      unlistenKontextBefehl?.()
    }
  }, [navigate])

  const ziele = useMemo<KuerzelZiele>(
    () => ({
      adresszeile: () => adresszeile.current?.fokussieren(),
      panel: (welches) => {
        const ziel = welches === 'singra' ? '/ai' : `/${welches}`
        navigate(pfad.current === ziel ? '/' : ziel)
      },
    }),
    [navigate],
  )
  useKuerzel(ziele)
  useTabEreignisse(ziele, setImVollbild)
  const startseite = useCallback(() => navigate('/'), [navigate])
  useWidget(ziele.adresszeile, startseite)
  useAktualisierung()

  const zurueckNavigieren = useCallback((): boolean => {
    // 1. Offenes Modal / Dialog über useZurueckSchliesst schließen
    if (zurueckSchliessenOffen()) return true
    // 2. Offene Suche schließen
    if (useSuche.getState().offen) {
      useSuche.getState().schliessen()
      return true
    }
    // 3. Offenes Panel schließen (zurück zur Hauptansicht)
    if (pfad.current !== '/') {
      navigate('/')
      return true
    }
    // 4. In der Tab-Chronik oder zum vorherigen Tab zurückgehen
    return useTabsStore.getState().zurueckGehen()
  }, [navigate])

  useEffect(() => {
    let letzterAufruf = 0
    const handler = (): boolean => {
      const jetzt = Date.now()
      if (jetzt - letzterAufruf < 180) return true
      letzterAufruf = jetzt
      return zurueckNavigieren()
    }
    window.__msbZurueck = handler
    return () => {
      delete window.__msbZurueck
    }
  }, [zurueckNavigieren])

  useEffect(() => {
    if (!handy) return
    let touchStart: { x: number; y: number; time: number } | null = null

    const onTouchStart = (e: TouchEvent) => {
      if (e.touches.length !== 1) return
      const t = e.touches[0]
      const amLinkenRand = t.clientX <= 48
      const amRechtenRand = t.clientX >= window.innerWidth - 48
      if (amLinkenRand || amRechtenRand) {
        touchStart = { x: t.clientX, y: t.clientY, time: Date.now() }
      } else {
        touchStart = null
      }
    }

    const onTouchEnd = (e: TouchEvent) => {
      if (!touchStart || e.changedTouches.length !== 1) return
      const t = e.changedTouches[0]
      const dx = t.clientX - touchStart.x
      const dy = t.clientY - touchStart.y
      const dt = Date.now() - touchStart.time
      const startX = touchStart.x
      touchStart = null

      const vomLinkenRand = startX <= 48 && dx >= 40
      const vomRechtenRand = startX >= window.innerWidth - 48 && dx <= -40

      if ((vomLinkenRand || vomRechtenRand) && Math.abs(dx) > Math.abs(dy) * 1.5 && dt < 500) {
        window.__msbZurueck?.()
      }
    }

    window.addEventListener('touchstart', onTouchStart, { passive: true })
    window.addEventListener('touchend', onTouchEnd, { passive: true })
    return () => {
      window.removeEventListener('touchstart', onTouchStart)
      window.removeEventListener('touchend', onTouchEnd)
    }
  }, [handy])

  return (
    <div
      className={`${handy ? '' : 'mui-window'} flex h-dvh flex-col overflow-hidden bg-background text-on-surface ${handy && !imVollbild ? 'pl-[var(--msm-links-sicher)] pr-[var(--msm-rechts-sicher)]' : ''}`}
    >
      {/* Dieselbe Meldestelle wie in Web und MSS: Zahl, Ton und Toast. */}
      {angemeldet && <ServerIncidentNotifier />}
      {angemeldet && social && <FreundschaftsWache />}
      {/* Bei geschlossenem Messenger hält Pontis das Gerätepostfach offen. */}
      {angemeldet && social && gekoppelt && !messengerOffen && <MessengerHintergrund />}
      {handy ? (
        !imVollbild && (
          <div className="shrink-0 bg-surface-container px-2 py-1.5 pt-[calc(var(--msm-oben-sicher)+0.375rem)]">
            <Adresszeile ref={adresszeile} />
          </div>
        )
      ) : (
        !imVollbild && (
          <>
            <Kopfleiste />
            <Navigationsleiste ref={adresszeile} />
          </>
        )
      )}
      {!imVollbild && <Suchleiste />}
      <div className="flex min-h-0 flex-1 bg-surface-container">
        {!imVollbild && !handy && tabAusrichtung === 'vertikal' && <VertikaleTableiste />}
        {!imVollbild && !handy && leiste === 'links' && <Seitenleiste seite="links" />}
        {!imVollbild && !handy && panelSeite === 'links' && <Panel seite="links" />}
        <div className="flex min-w-0 flex-1 flex-col relative">
          {!imVollbild && <Meldungsleiste />}
          {!imVollbild && <FormularLeiste />}
          {!imVollbild && <Uebersetzungsleiste />}
          <Seitenflaeche />
        </div>
        {!imVollbild && !handy && panelSeite === 'rechts' && <Panel seite="rechts" />}
        {!imVollbild && !handy && leiste === 'rechts' && <Seitenleiste seite="rechts" />}
      </div>
      {handy && !imVollbild && (
        <>
          <HandyLeiste ref={adresszeile} />
          <Panel seite="voll" />
        </>
      )}

      {angemeldet && <PanelPopupModal />}
      {/* Das Anruffenster deckt alles ab und hat kein aria-modal: die Seite
          muss dafür eigens weichen (`ueberdeckung.ts`). */}
      {angemeldet && social && (
        <div data-msb-verdeckt={anruf ? '' : undefined}>
          <AnrufEbene />
        </div>
      )}
      <SaisonDeko gekoppelt={gekoppelt} />
      {/* Vollbild Smartcard-Wallet-Modus, wie in MSS — nur per Geräte-Auth. */}
      <SmartcardWalletModal isOpen={walletOffen} onClose={() => setWalletOffen(false)} />
      <ConfirmDialog />
      <PromptDialog />
      <BrowserBestaetigungDialog />
      <PasskeyFernBestaetigung
        onOeffnen={(url) => {
          useTabsStore.getState().neuerTab(url)
        }}
      />
      <ThirdPartyPrivacyDialog
        open={!!ausstehenderDrittanbieter}
        onConfirm={() => {
          const ziel = ausstehenderDrittanbieter
          schliesseDrittanbieter()
          if (ziel) navigate(`/${ziel}`)
        }}
        onCancel={schliesseDrittanbieter}
      />
    </div>
  )
}

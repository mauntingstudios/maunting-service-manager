/**
 * Das Panel neben der Seite, rechts oder links (`panelSeite`). Welches offen
 * ist, sagt die Route (`module.ts`). Die Breite zieht man am Rand zur Seite
 * hin; sie bleibt gespeichert. Am Handy (`voll`) liegt es über dem ganzen
 * Bildschirm, ohne Statusleiste und Gestenleiste, und Zurück schließt es.
 *
 * Die MSM-Seiten sind dieselben wie in MSS und werden erst geladen, wenn ihr
 * Panel zum ersten Mal aufgeht: das Startbündel des Browsers trägt sie nicht.
 */
import { lazy, Suspense, useRef, useState, type ReactNode } from 'react'
import { X } from 'lucide-react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'

import { Kurzinfo, ModalContainerContext } from '@maunting/ui'
import { useZurueckSchliesst } from '@maunting/ui'
import { Spinner } from '@maunting/ui'
import { Zustandsflaeche } from '@maunting/ui'
import { ErrorBoundary } from '@/components/ErrorBoundary'
import { SeitenTageszeitHintergrund } from '@/components/layout/TageszeitHintergrund'
import { useHasPermission } from '@/hooks/useHasPermission'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'

import { useEinstellungenStore } from '../services/einstellungenStore'
import { istGekoppelt, useSitzung, verbindeErneut } from '../services/sitzung'
import { useTabsStore } from '../services/tabsStore'
import { BROWSER_EINTRAEGE, ENTWICKLER_EINTRAG, KOPPELN_EINTRAG, MSM_EINTRAEGE, panelAusPfad, type PanelId } from './module'
import { useSichtbareModule } from './eintraege'

const Ai = lazy(() => import('@/pages/Ai').then((m) => ({ default: m.Ai })))
const Messenger = lazy(() => import('@/pages/Messenger').then((m) => ({ default: m.Messenger })))
const Benutzerprofil = lazy(() => import('@/pages/Benutzerprofil').then((m) => ({ default: m.Benutzerprofil })))
const Notes = lazy(() => import('@/pages/Notes').then((m) => ({ default: m.Notes })))
const DocsEmbedded = lazy(() => import('@/docs/DocsEmbedded').then((m) => ({ default: m.DocsEmbedded })))
const Calendar = lazy(() => import('@/pages/Calendar').then((m) => ({ default: m.Calendar })))
const VaultView = lazy(() => import('@/desktop/vault/VaultView').then((m) => ({ default: m.VaultView })))
const Passes = lazy(() => import('@/pages/Passes').then((m) => ({ default: m.Passes })))
const Teams = lazy(() => import('@/pages/Teams').then((m) => ({ default: m.Teams })))
const LesezeichenPanel = lazy(() => import('../panels/Lesezeichen').then((m) => ({ default: m.LesezeichenPanel })))
const VerlaufPanel = lazy(() => import('../panels/Verlauf').then((m) => ({ default: m.VerlaufPanel })))
const DownloadsPanel = lazy(() => import('../panels/Downloads').then((m) => ({ default: m.DownloadsPanel })))
const KopplungPanel = lazy(() => import('../panels/Kopplung').then((m) => ({ default: m.KopplungPanel })))
const EntwicklerPanel = lazy(() => import('../entwickler/EntwicklerPanel').then((m) => ({ default: m.EntwicklerPanel })))
const ExternPanel = lazy(() => import('./ExternPanel').then((m) => ({ default: m.ExternPanel })))

export const PANEL_MIN = 320
/** So viel bleibt der Seite mindestens, samt Leiste links. */
const PLATZ_FUER_SEITE = 320

const panelMax = () => Math.max(PANEL_MIN, window.innerWidth - PLATZ_FUER_SEITE)

function Laedt() {
  return (
    <div className="flex h-full items-center justify-center">
      <Spinner />
    </div>
  )
}

/** MSM-Inhalt nur mit Kopplung; ohne Panel nur, was einen lokalen Spiegel hat. */
function MitKopplung({ id, children }: { id: PanelId; children: ReactNode }) {
  const { t } = useTranslation()
  const stand = useSitzung((s) => s.stand)
  const eintrag = MSM_EINTRAEGE.find((e) => e.id === id)
  if (stand === 'pruefen') return <Laedt />
  if (!istGekoppelt(stand)) return <KopplungPanel grund={id} />
  if (stand === 'offline' && !eintrag?.offline) {
    return (
      <Zustandsflaeche
        art="offline"
        titel={t('browser.panel.offlineTitel')}
        text={t('browser.panel.offlineText')}
        erneutLabel={t('browser.kopplung.erneutVerbinden')}
        onErneut={() => void verbindeErneut()}
      />
    )
  }
  return <>{children}</>
}

function Inhalt({
  id,
  pfad,
  voll,
  onProfilBearbeiten,
}: {
  id: PanelId
  pfad: string
  voll: boolean
  onProfilBearbeiten: () => void
}) {
  switch (id) {
    case 'ai':
      return <MitKopplung id={id}><div className="flex h-full min-h-0 flex-col overflow-hidden bg-surface"><Ai /></div></MitKopplung>
    case 'chat':
      return (
        <MitKopplung id={id}>
          {pfad.startsWith('/user/') ? (
            <div className="relative isolate h-full overflow-hidden bg-background">
              <SeitenTageszeitHintergrund />
              <div className="relative z-10 h-full overflow-y-auto p-4">
                <Benutzerprofil onProfilBearbeiten={onProfilBearbeiten} />
              </div>
            </div>
          ) : (
            <div className="flex h-full min-h-0 flex-col overflow-hidden bg-surface"><Messenger /></div>
          )}
        </MitKopplung>
      )
    case 'notizen':
      return <MitKopplung id={id}><div className="flex h-full min-h-0 flex-col overflow-hidden bg-surface"><Notes /></div></MitKopplung>
    case 'dokumente':
      return <MitKopplung id={id}><div className="flex h-full min-h-0 flex-col overflow-hidden bg-surface"><DocsEmbedded /></div></MitKopplung>
    case 'kalender':
      return <MitKopplung id={id}><div className="flex h-full min-h-0 flex-col overflow-hidden bg-surface"><Calendar /></div></MitKopplung>
    case 'tresor':
      return <MitKopplung id={id}><div className="flex h-full min-h-0 flex-col overflow-hidden bg-surface"><VaultView /></div></MitKopplung>
    case 'paesse':
      return (
        <MitKopplung id={id}>
          <div className="relative isolate h-full overflow-hidden bg-background">
            <SeitenTageszeitHintergrund />
            <div className="relative z-10 h-full overflow-y-auto p-4">
              <Passes />
            </div>
          </div>
        </MitKopplung>
      )
    case 'teams':
      return <MitKopplung id={id}><div className="flex h-full min-h-0 flex-col overflow-hidden bg-surface"><Teams /></div></MitKopplung>
    case 'lesezeichen':
      return <LesezeichenPanel />
    case 'verlauf':
      return <VerlaufPanel />
    case 'downloads':
      return <DownloadsPanel />
    case 'koppeln':
      return <KopplungPanel />
    case 'entwickler':
      return <EntwicklerPanel />
    case 'whatsapp':
    case 'discord':
    case 'telegram':
    case 'instagram':
      return <ExternPanel id={id} voll={voll} />
  }
}

/** `vorzeichen`: +1, wenn Ziehen nach links breiter macht (Panel rechts), sonst -1. */
function useBreiteZiehen(vorzeichen: 1 | -1) {
  const setzen = useEinstellungenStore((s) => s.setzen)
  const start = useRef<{ x: number; breite: number } | null>(null)
  return {
    onPointerDown: (e: React.PointerEvent) => {
      e.currentTarget.setPointerCapture(e.pointerId)
      start.current = { x: e.clientX, breite: useEinstellungenStore.getState().panelBreite }
    },
    onPointerMove: (e: React.PointerEvent) => {
      if (!start.current) return
      const breite = start.current.breite + vorzeichen * (start.current.x - e.clientX)
      setzen({ panelBreite: Math.max(PANEL_MIN, Math.min(panelMax(), breite)) })
    },
    onPointerUp: () => {
      start.current = null
    },
    onKeyDown: (e: React.KeyboardEvent) => {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return
      e.preventDefault()
      // Mit gezogener Breite über dem Höchstwert zählt die sichtbare Breite.
      const jetzt = Math.min(useEinstellungenStore.getState().panelBreite, panelMax())
      const breite = jetzt + vorzeichen * (e.key === 'ArrowLeft' ? 24 : -24)
      setzen({ panelBreite: Math.max(PANEL_MIN, Math.min(panelMax(), breite)) })
    },
  }
}

const istMsmModul = (id?: PanelId | null): boolean =>
  id === 'ai' ||
  id === 'chat' ||
  id === 'notizen' ||
  id === 'dokumente' ||
  id === 'kalender' ||
  id === 'tresor' ||
  id === 'paesse' ||
  id === 'teams'

/** Kopf mit Titel und Schließen; darunter der Inhalt. */
function Kopf({ titel, schliessen, msm }: { titel: string; schliessen: () => void; msm?: boolean }) {
  const { t } = useTranslation()
  return (
    <div
      className={`msb-panelkopf flex h-10 shrink-0 items-center justify-between px-3 [@media(pointer:coarse)]:h-14 ${
        msm ? 'border-b border-outline-variant/20 bg-surface/75 backdrop-blur-md' : ''
      }`}
    >
      <h2 className="text-title-sm text-on-surface">{titel}</h2>
      <Kurzinfo text={t('browser.panel.schliessen')} seite="ende">
        <button
          type="button"
          onClick={schliessen}
          aria-label={t('browser.panel.schliessen')}
          className="flex h-7 w-7 items-center justify-center rounded-md text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </Kurzinfo>
    </div>
  )
}

/** Das Panel am Handy: ein Dialog über allem, die Seite weicht (`ueberdeckung.ts`). */
function Vollbild({
  id,
  titel,
  pfad,
  onProfilBearbeiten,
}: {
  id: PanelId
  titel: string
  pfad: string
  onProfilBearbeiten: () => void
}) {
  const navigate = useNavigate()
  const [modalContainer, setModalContainer] = useState<HTMLElement | null>(null)
  useZurueckSchliesst(true, () => navigate('/'))
  const extern = id === 'whatsapp' || id === 'discord' || id === 'telegram' || id === 'instagram'
  const msm = istMsmModul(id)
  return (
    <aside
      role="dialog"
      aria-modal="true"
      aria-label={titel}
      data-msb-panel-rahmen={extern ? true : undefined}
      className={`fixed inset-0 z-40 flex flex-col ${msm ? 'bg-surface' : 'bg-surface-container-low'} pb-[var(--msm-unten-sicher)] pl-[var(--msm-links-sicher)] pr-[var(--msm-rechts-sicher)] pt-[var(--msm-oben-sicher)]`}
    >
      <Kopf titel={titel} schliessen={() => navigate('/')} msm={msm} />
      <div ref={setModalContainer} className="msb-bereich relative min-h-0 flex-1 overflow-hidden">
        <ModalContainerContext.Provider value={modalContainer}>
          <Suspense fallback={<Laedt />}>
            <ErrorBoundary compact>
              <Inhalt id={id} pfad={pfad} voll onProfilBearbeiten={onProfilBearbeiten} />
            </ErrorBoundary>
          </Suspense>
        </ModalContainerContext.Provider>
      </div>
    </aside>
  )
}

export function Panel({ seite }: { seite: 'links' | 'rechts' | 'voll' }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const [modalContainer, setModalContainer] = useState<HTMLElement | null>(null)
  const breite = useEinstellungenStore((s) => s.panelBreite)
  const sichtbar = useSichtbareModule()
  const socialEnabled = usePublicSettingsStore((s) => s.social_enabled)
  const canUseMessenger = useHasPermission('messenger.use')
  const ziehen = useBreiteZiehen(seite === 'rechts' ? 1 : -1)
  const id = panelAusPfad(pathname)
  if (!id) return null
  const eintrag = [...MSM_EINTRAEGE, ...BROWSER_EINTRAEGE, KOPPELN_EINTRAG, ENTWICKLER_EINTRAG].find((e) => e.id === id)
  const istBenutzerProfil = pathname.startsWith('/user/')
  // Ein ausgeblendetes oder abgeschaltetes Modul bleibt zu; ein direkt geoeffnetes
  // Benutzerprofil bleibt erreichbar, solange Social und Messenger-Recht aktiv sind.
  if (istBenutzerProfil ? !(socialEnabled && canUseMessenger) : (eintrag?.modul && !sichtbar.has(id))) return null
  const titel = istBenutzerProfil ? t('profile.title') : (eintrag ? t(eintrag.name) : '')
  const onProfilBearbeiten = () => {
    useTabsStore.getState().einstellungen('profil')
    navigate('/')
  }
  if (seite === 'voll') return <Vollbild id={id} titel={titel} pfad={pathname} onProfilBearbeiten={onProfilBearbeiten} />

  const msm = istMsmModul(id)

  return (
    <aside
      aria-label={titel}
      style={{ width: `max(${PANEL_MIN}px, min(${breite}px, 100vw - ${PLATZ_FUER_SEITE}px))` }}
      className={`msb-modulpanel msb-modulpanel-${seite} relative flex shrink-0 flex-col bg-surface-container`}
    >
      {/* Ganz im Panel: daneben liegt die Seite, ein Fenster über der Oberfläche. */}
      <div
        role="separator"
        tabIndex={0}
        aria-orientation="vertical"
        aria-valuenow={breite}
        aria-valuemin={PANEL_MIN}
        aria-label={t('browser.panel.breite')}
        className={`group/griff absolute inset-y-0 ${seite === 'rechts' ? 'left-0' : 'right-0'} z-10 flex w-2 cursor-col-resize touch-none items-center justify-center outline-none hover:bg-primary/10 focus-visible:bg-primary/10 active:bg-primary/15`}
        {...ziehen}
      >
        <span aria-hidden="true" className="h-10 w-1 rounded-full bg-outline transition-colors group-hover/griff:bg-primary group-focus-visible/griff:bg-primary group-active/griff:bg-primary" />
      </div>
      <Kopf titel={titel} schliessen={() => navigate('/')} msm={msm} />
      <div ref={setModalContainer} className="msb-bereich relative min-h-0 flex-1 overflow-hidden">
        <ModalContainerContext.Provider value={modalContainer}>
          <Suspense fallback={<Laedt />}>
            <ErrorBoundary compact>
              <Inhalt id={id} pfad={pathname} voll={false} onProfilBearbeiten={onProfilBearbeiten} />
            </ErrorBoundary>
          </Suspense>
        </ModalContainerContext.Provider>
      </div>
    </aside>
  )
}

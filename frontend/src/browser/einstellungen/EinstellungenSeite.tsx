/**
 * Die Einstellungen als eigene Seite im Tab (`msb://einstellungen/<kategorie>`).
 * Links die Kategorien, rechts ihr Inhalt; ist die Fläche schmal, stehen die
 * Kategorien als wischbare Reiterleiste oben. Die Kategorie steht in der
 * Adresse des Tabs, nicht in einem Zustand daneben.
 */
import { lazy, Suspense, type JSX } from 'react'
import { useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'

import { Button, SettingsLayout, Spinner, type SettingsSectionEintrag } from '@maunting/ui'
import { SeitenTageszeitHintergrund } from '@/components/layout/TageszeitHintergrund'
import { useHasPermission } from '@/hooks/useHasPermission'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import type { ProfilZielTab } from '@/pages/profile/ProfilTab'

import { istGekoppelt, useSitzung } from '../services/sitzung'
import { useTabsStore } from '../services/tabsStore'
import { Allgemein } from './Allgemein'
import { Abschnitt, Aktionszeile } from './bausteine'
import { Design } from './Design'
import { Dienste } from './Dienste'
import { Downloads } from './Downloads'
import { Erweiterungen } from './Erweiterungen'
import { Jugendschutz } from './Jugendschutz'
import { istAndroid } from '../services/plattform'
import { DATENSCHUTZ_TEIL, sichtbareKategorien, type Kategorie } from './kategorien'
import { Leistung } from './Leistung'
import { Passwoerter } from './Passwoerter'
import { Schutz } from './Schutz'
import { Suche } from './Suche'
import { Ueber } from './Ueber'
import { VerlaufDaten } from './VerlaufDaten'

const Privacy = lazy(() => import('@/pages/Privacy').then((m) => ({ default: m.Privacy })))
const SicherheitEinstellungen = lazy(() =>
  import('@/desktop/einstellungsreiter/SicherheitEinstellungen').then((m) => ({
    default: m.SicherheitEinstellungen,
  })),
)
const ProfilTab = lazy(() => import('@/pages/profile/ProfilTab').then((m) => ({ default: m.ProfilTab })))
const KontoTab = lazy(() => import('@/pages/profile/KontoTab').then((m) => ({ default: m.KontoTab })))
const AktivitaetTab = lazy(() => import('@/pages/profile/AktivitaetTab').then((m) => ({ default: m.AktivitaetTab })))
const SammlungTab = lazy(() => import('@/pages/profile/SammlungTab').then((m) => ({ default: m.SammlungTab })))
const DevicesTab = lazy(() => import('@/pages/profile/DevicesTab').then((m) => ({ default: m.DevicesTab })))
const PrivatsphaereTab = lazy(() =>
  import('@/pages/profile/PrivatsphaereTab').then((m) => ({ default: m.PrivatsphaereTab })),
)
const SocialTab = lazy(() => import('@/pages/profile/SocialTab').then((m) => ({ default: m.SocialTab })))
const VerbindungenTab = lazy(() =>
  import('@/pages/profile/VerbindungenTab').then((m) => ({ default: m.VerbindungenTab })),
)
const AiTab = lazy(() => import('@/pages/profile/AiTab').then((m) => ({ default: m.AiTab })))

type GekoppelteKategorie =
  | 'profil'
  | 'konto'
  | 'aktivitaet'
  | 'sammlung'
  | 'geraete'
  | 'privatsphaere'
  | 'soziales'
  | 'verbindungen'
  | 'ki'

const GEKOPPELT_SET: ReadonlySet<Kategorie> = new Set<Kategorie>([
  'profil',
  'konto',
  'aktivitaet',
  'sammlung',
  'geraete',
  'privatsphaere',
  'soziales',
  'verbindungen',
  'ki',
])

const INHALT: Record<
  Exclude<Kategorie, 'sicherheit' | GekoppelteKategorie>,
  () => JSX.Element | null
> = {
  allgemein: Allgemein,
  suche: Suche,
  schutz: Schutz,
  jugendschutz: Jugendschutz,
  verlauf: VerlaufDaten,
  passwoerter: Passwoerter,
  downloads: Downloads,
  erweiterungen: Erweiterungen,
  design: Design,
  leistung: Leistung,
  dienste: Dienste,
  ueber: Ueber,
}

/** Profil, Konto und Schutz liegen auf dem Server und brauchen die Kopplung. */
function GekoppelteSeite({
  teil,
  onOpenTab,
}: {
  teil: GekoppelteKategorie
  onOpenTab: (ziel: ProfilZielTab) => void
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const stand = useSitzung((s) => s.stand)
  const social = usePublicSettingsStore((s) => s.social_enabled)

  if (stand === 'pruefen') {
    return (
      <div className="flex h-40 items-center justify-center">
        <Spinner />
      </div>
    )
  }

  if (!istGekoppelt(stand)) {
    return (
      <Abschnitt titel={t(`browser.einstellungen.kategorie.${teil}`)}>
        <Aktionszeile name={t('browser.einstellungen.nichtGekoppelt')}>
          <Button variant="secondary" size="sm" onClick={() => navigate('/koppeln')}>
            {t('browser.leiste.koppeln')}
          </Button>
        </Aktionszeile>
      </Abschnitt>
    )
  }

  return (
    <Suspense
      fallback={
        <div className="flex h-40 items-center justify-center">
          <Spinner />
        </div>
      }
    >
      {teil === 'profil' && <ProfilTab social={social} onOpenTab={onOpenTab} />}
      {teil === 'konto' && <KontoTab />}
      {teil === 'aktivitaet' && <AktivitaetTab />}
      {teil === 'sammlung' && <SammlungTab />}
      {teil === 'geraete' && <DevicesTab social={social} />}
      {teil === 'privatsphaere' && <PrivatsphaereTab />}
      {teil === 'soziales' && <SocialTab />}
      {teil === 'verbindungen' && <VerbindungenTab />}
      {teil === 'ki' && <AiTab />}
    </Suspense>
  )
}

function SicherheitSeite({ offline }: { offline: boolean }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const stand = useSitzung((s) => s.stand)

  if (stand === 'pruefen') {
    return (
      <div className="flex h-40 items-center justify-center">
        <Spinner />
      </div>
    )
  }

  if (!istGekoppelt(stand)) {
    return (
      <Abschnitt titel={t('browser.einstellungen.kategorie.sicherheit')}>
        <Aktionszeile name={t('browser.einstellungen.nichtGekoppelt')}>
          <Button variant="secondary" size="sm" onClick={() => navigate('/koppeln')}>
            {t('browser.leiste.koppeln')}
          </Button>
        </Aktionszeile>
      </Abschnitt>
    )
  }

  return (
    <Suspense
      fallback={
        <div className="flex h-40 items-center justify-center">
          <Spinner />
        </div>
      }
    >
      <SicherheitEinstellungen offline={offline} />
    </Suspense>
  )
}

export function EinstellungenSeite({ teil }: { teil: string | null }) {
  const { t } = useTranslation()
  const oeffnen = useTabsStore((s) => s.einstellungen)
  const stand = useSitzung((s) => s.stand)
  const publicSettings = usePublicSettingsStore()
  const social = publicSettings.social_enabled
  const canUsePasses = useHasPermission('passes.use')
  const showCollection = publicSettings.passes_enabled && canUsePasses
  const gekoppelt = istGekoppelt(stand)

  if (teil === DATENSCHUTZ_TEIL) {
    return (
      <div className="h-full overflow-y-auto">
        <Suspense fallback={null}>
          <Privacy zurueck="/" zurueckAktion={() => oeffnen('ueber')} />
        </Suspense>
      </div>
    )
  }

  const kategorien = sichtbareKategorien(istAndroid(), gekoppelt, social, showCollection)
  // Gekoppelte Kontoseiten zeigen auch ungekoppelt den Kopplungshinweis,
  // statt still auf „Allgemein“ zu springen.
  const angefordert: Kategorie | null =
    teil === 'sicherheit'
      ? 'sicherheit'
      : teil === 'profil' ||
          teil === 'konto' ||
          teil === 'geraete' ||
          teil === 'verbindungen' ||
          teil === 'ki'
        ? teil
        : (teil === 'soziales' || teil === 'aktivitaet' || teil === 'privatsphaere') && social
          ? teil
          : teil === 'sammlung' && showCollection
            ? 'sammlung'
            : null
  const kategorie = angefordert ?? kategorien.find((k) => k.id === teil)?.id ?? 'allgemein'
  const titel = t('common.settings')
  const sections: SettingsSectionEintrag<Kategorie>[] = kategorien.map((k) => ({
    id: k.id,
    label: t(`browser.einstellungen.kategorie.${k.id}`),
    icon: k.symbol,
    group: k.id === 'ueber' ? 'ueber' : k.unterpunkt ? 'konto' : 'browser',
    indent: k.unterpunkt,
  }))

  const handleOpenProfileTab = (target: ProfilZielTab) => {
    const map: Record<ProfilZielTab, Kategorie> = {
      activity: 'aktivitaet',
      collection: 'sammlung',
      privacy: 'privatsphaere',
    }
    const mapped = map[target]
    if (kategorien.some((k) => k.id === mapped)) {
      oeffnen(mapped)
    }
  }

  return (
    <div className="msb-bereich relative isolate h-full overflow-hidden bg-background">
      <SeitenTageszeitHintergrund />
      <div className="relative z-10 h-full overflow-y-auto">
        <div className="msm-page">
          <SettingsLayout
            sections={sections}
            active={kategorie}
            onChange={oeffnen}
            title={titel}
            showGroupHeaders={false}
          >
            {kategorie === 'sicherheit' ? (
              <SicherheitSeite offline={stand === 'offline'} />
            ) : GEKOPPELT_SET.has(kategorie) ? (
              <GekoppelteSeite
                teil={kategorie as GekoppelteKategorie}
                onOpenTab={handleOpenProfileTab}
              />
            ) : (
              (() => {
                const Inhalt = INHALT[kategorie as Exclude<Kategorie, 'sicherheit' | GekoppelteKategorie>]
                return Inhalt ? <Inhalt /> : null
              })()
            )}
          </SettingsLayout>
        </div>
      </div>
    </div>
  )
}

/**
 * Die Einstellungen der Desktop-App — dieselbe Formensprache wie Web & Pontis:
 * Identitaet (Profil, Konto, Aktivitaet, Sammlung), Schutz (Sicherheit, Geraete,
 * Privatsphaere, Soziales, Verbindungen), Arbeit, App und Erweitert.
 */
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import {
  AlertTriangle,
  Bot,
  Clock,
  EyeOff,
  FileSignature,
  Layers,
  Link2,
  Mail,
  MonitorCog,
  Shield,
  Smartphone,
  User,
  Users,
  Volume2,
  WifiOff,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { SettingsLayout, Zustandsflaeche, type SettingsSectionEintrag } from '@maunting/ui'
import { KontoTab } from '@/pages/profile/KontoTab'
import { ProfilTab, type ProfilZielTab } from '@/pages/profile/ProfilTab'
import { AktivitaetTab } from '@/pages/profile/AktivitaetTab'
import { SammlungTab } from '@/pages/profile/SammlungTab'
import { DevicesTab } from '@/pages/profile/DevicesTab'
import { PrivatsphaereTab } from '@/pages/profile/PrivatsphaereTab'
import { SocialTab } from '@/pages/profile/SocialTab'
import { VerbindungenTab } from '@/pages/profile/VerbindungenTab'
import { AiTab } from '@/pages/profile/AiTab'
import { useHasPermission } from '@/hooks/useHasPermission'
import { SYSTEM_KATEGORIE } from './vault/vaultEintrag'
import { useVaultStore } from './vault/vaultStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { Gefahrenzone } from './Gefahrenzone'
import { WakewordEinrichtung } from './WakewordEinrichtung'
import {
  AudioEinstellungen,
  DesktopIntegration,
  RechtlichesEinstellungen,
  SicherheitEinstellungen,
} from './einstellungsreiter'

type EinstellungsTab =
  | 'profil'
  | 'konto'
  | 'aktivitaet'
  | 'sammlung'
  | 'sicherheit'
  | 'geraete'
  | 'privatsphaere'
  | 'social'
  | 'verbindungen'
  | 'ki'
  | 'desktop'
  | 'audio'
  | 'rechtliches'
  | 'gefahr'

const BRAUCHT_SERVER: ReadonlySet<EinstellungsTab> = new Set([
  'profil',
  'konto',
  'aktivitaet',
  'sammlung',
  'geraete',
  'privatsphaere',
  'social',
  'verbindungen',
  'ki',
])

const FRUEHERE_REITER: Record<string, EinstellungsTab> = {
  profile: 'profil',
  account: 'konto',
  activity: 'aktivitaet',
  milestones: 'aktivitaet',
  achievements: 'aktivitaet',
  stats: 'aktivitaet',
  collection: 'sammlung',
  sammlung: 'sammlung',
  security: 'sicherheit',
  password: 'sicherheit',
  '2fa': 'sicherheit',
  messenger: 'sicherheit',
  tresor: 'sicherheit',
  devices: 'geraete',
  geraete: 'geraete',
  privacy: 'privatsphaere',
  privatsphaere: 'privatsphaere',
  wakeword: 'audio',
  gedaechtnis: 'ki',
  ai: 'ki',
  connections: 'verbindungen',
  credentials: 'verbindungen',
  linked: 'verbindungen',
  danger: 'gefahr',
}

const isAndroidClient = typeof navigator !== 'undefined' && /android/i.test(navigator.userAgent)

export function Einstellungen({
  onKonfigAenderung,
  offline = false,
}: {
  onKonfigAenderung?: () => void
  offline?: boolean
}) {
  const { t } = useTranslation()
  const ort = useLocation()
  const navigate = useNavigate()
  const publicSettings = usePublicSettingsStore()
  const social = publicSettings.social_enabled
  const tresorAn = publicSettings.vault_enabled
  const tresorEntsperrt = useVaultStore((s) => s.isUnlocked)
  const canUseAi = useHasPermission('ai.chat.use') || useHasPermission('ai.memory.use')
  const canUsePasses = useHasPermission('passes.use')
  const canUseNotes = useHasPermission('notes.use')
  const canUseCalendar = useHasPermission('calendar.use')
  const showCollection = publicSettings.passes_enabled && canUsePasses
  const showDeviceE2ee = social || (publicSettings.social_enabled && (canUseNotes || canUseCalendar))

  const sections: SettingsSectionEintrag<EinstellungsTab>[] = useMemo(
    () => [
      {
        id: 'profil',
        label: t('profile.tabs.profile'),
        icon: offline ? WifiOff : User,
        group: t('mss.einstellungen.groups.identitaet'),
      },
      {
        id: 'konto',
        label: t('profile.tabs.account'),
        icon: offline ? WifiOff : Mail,
        group: t('mss.einstellungen.groups.identitaet'),
      },
      ...(social
        ? [
            {
              id: 'aktivitaet' as const,
              label: t('profile.tabs.activity'),
              icon: offline ? WifiOff : Clock,
              group: t('mss.einstellungen.groups.identitaet'),
            },
          ]
        : []),
      ...(showCollection
        ? [
            {
              id: 'sammlung' as const,
              label: t('profile.tabs.collection'),
              icon: offline ? WifiOff : Layers,
              group: t('mss.einstellungen.groups.identitaet'),
            },
          ]
        : []),
      {
        id: 'sicherheit' as const,
        label: t('profile.tabs.security'),
        icon: Shield,
        group: t('mss.einstellungen.groups.schutz'),
      },
      {
        id: 'geraete' as const,
        label: t('profile.tabs.devices'),
        icon: offline ? WifiOff : Smartphone,
        group: t('mss.einstellungen.groups.schutz'),
      },
      ...(social
        ? [
            {
              id: 'privatsphaere' as const,
              label: t('profile.tabs.privacy'),
              icon: offline ? WifiOff : EyeOff,
              group: t('mss.einstellungen.groups.schutz'),
            },
            {
              id: 'social' as const,
              label: t('profile.tabs.social'),
              icon: offline ? WifiOff : Users,
              group: t('mss.einstellungen.groups.schutz'),
            },
          ]
        : []),
      {
        id: 'verbindungen' as const,
        label: t('profile.tabs.connections'),
        icon: offline ? WifiOff : Link2,
        group: t('mss.einstellungen.groups.schutz'),
      },
      ...(canUseAi || offline
        ? [
            {
              id: 'ki' as const,
              label: t('profile.tabs.ai'),
              icon: offline ? WifiOff : Bot,
              group: t('mss.einstellungen.groups.arbeit'),
            },
          ]
        : []),
      {
        id: 'audio',
        label: t('mss.einstellungen.tab.audio'),
        icon: Volume2,
        group: t('mss.einstellungen.groups.arbeit'),
      },
      {
        id: 'desktop',
        label: t(isAndroidClient ? 'mss.einstellungen.tab.app' : 'mss.einstellungen.tab.desktop'),
        icon: MonitorCog,
        group: t('mss.einstellungen.groups.app'),
      },
      {
        id: 'rechtliches',
        label: t('mss.einstellungen.tab.rechtliches'),
        icon: FileSignature,
        group: t('mss.einstellungen.groups.erweitert'),
      },
      {
        id: 'gefahr',
        label: t('mss.einstellungen.tab.gefahr'),
        icon: AlertTriangle,
        tone: 'danger',
        group: t('mss.einstellungen.groups.erweitert'),
      },
    ],
    [social, showCollection, offline, canUseAi, t],
  )

  const tabAusSuche = useCallback(
    (suche: string): EinstellungsTab => {
      const wunsch = new URLSearchParams(suche).get('tab') ?? ''
      const aufgeloest = FRUEHERE_REITER[wunsch] ?? wunsch
      return sections.some((entry) => entry.id === aufgeloest)
        ? (aufgeloest as EinstellungsTab)
        : 'desktop'
    },
    [sections],
  )

  const [tab, setTab] = useState<EinstellungsTab>(() => tabAusSuche(ort.search))

  useEffect(() => {
    setTab(tabAusSuche(ort.search))
  }, [ort.search, tabAusSuche])

  useEffect(() => {
    if (!sections.some((entry) => entry.id === tab)) setTab('desktop')
  }, [tab, sections])

  const handleOpenProfileTab = (target: ProfilZielTab) => {
    const map: Record<ProfilZielTab, EinstellungsTab> = {
      activity: 'aktivitaet',
      collection: 'sammlung',
      privacy: 'privatsphaere',
    }
    const mapped = map[target]
    if (sections.some((entry) => entry.id === mapped)) {
      setTab(mapped)
    }
  }

  return (
    <div className="mx-auto w-full max-w-[1440px]">
      <SettingsLayout
        sections={sections}
        active={tab}
        onChange={setTab}
        title={t('common.settings')}
      >
        {offline && BRAUCHT_SERVER.has(tab) && (
          <section className="msm-card">
            <Zustandsflaeche
              art="offline"
              titel={t('mss.einstellungen.offline.titel')}
              text={t('mss.einstellungen.offline.text')}
            />
          </section>
        )}
        {tab === 'profil' && !offline && (
          <ProfilTab social={social} onOpenTab={handleOpenProfileTab} />
        )}
        {tab === 'konto' && !offline && (
          <KontoTab
            tresor={
              tresorAn
                ? {
                    entsperrt: tresorEntsperrt,
                    eintraege: () =>
                      useVaultStore.getState().items.filter((i) => i.category !== SYSTEM_KATEGORIE),
                    entsperren: () => navigate('/tresor'),
                  }
                : undefined
            }
          />
        )}
        {tab === 'aktivitaet' && !offline && <AktivitaetTab />}
        {tab === 'sammlung' && !offline && showCollection && <SammlungTab />}
        {tab === 'sicherheit' && (
          <SicherheitEinstellungen offline={offline} social={social} tresorAn={tresorAn} />
        )}
        {tab === 'geraete' && !offline && <DevicesTab social={showDeviceE2ee} />}
        {tab === 'privatsphaere' && !offline && social && <PrivatsphaereTab />}
        {tab === 'social' && !offline && social && <SocialTab />}
        {tab === 'verbindungen' && !offline && <VerbindungenTab />}
        {tab === 'ki' && !offline && <AiTab />}
        {tab === 'desktop' && (
          <DesktopIntegration onKonfigAenderung={onKonfigAenderung} offline={offline} />
        )}
        {tab === 'audio' && (
          <>
            <AudioEinstellungen />
            <WakewordEinrichtung />
          </>
        )}
        {tab === 'rechtliches' && <RechtlichesEinstellungen offline={offline} />}
        {tab === 'gefahr' && <Gefahrenzone />}
      </SettingsLayout>
    </div>
  )
}

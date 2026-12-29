import { lazy, Suspense, useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { KeyRound, Lock, MessageSquare, Shield } from 'lucide-react'

import { TabBar, type TabDef } from '@maunting/ui'
import { MessengerSicherheitTab } from './MessengerSicherheitTab'
import { PasswordTab } from './PasswordTab'
import { TwoFactorTab } from './TwoFactorTab'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'

const MauntingCard =
  import.meta.env.MODE !== 'test' && typeof __MSM_APP__ === 'string' && __MSM_APP__ === 'web'
    ? null
    : lazy(() =>
        import('@/desktop/vault/MauntingCardView').then((m) => ({
          default: m.MauntingCard,
        })),
      )

const TresorSicherheitTab =
  import.meta.env.MODE !== 'test' && typeof __MSM_APP__ === 'string' && __MSM_APP__ === 'web'
    ? null
    : lazy(() =>
        import('@/desktop/vault/TresorSicherheitTab').then((m) => ({
          default: m.TresorSicherheitTab,
        })),
      )

type SecurityViewTab = 'auth' | 'messenger' | 'vault'

export interface SicherheitTabProps {
  offline?: boolean
  social?: boolean
  /** Tresor-Sicherheit & Maunting Card sind in MSS und Pontis verfuegbar, nicht im Web-Panel. */
  showVault?: boolean
  /** Optionaler Start-Reiter für direkte Links (z. B. `/profile?tab=messenger`). */
  initialTab?: SecurityViewTab
}

/**
 * Gemeinsame Sicherheits-Ansicht fuer Web, MSS und Maunting Pontis.
 * Aufgeteilt in klare Reiter statt einer langen vertikalen Kartenliste;
 * auf Desktop stehen Passwort & 2FA sowie Karte & Tresor im 2-Spalten-Grid.
 */
export function SicherheitTab({
  offline = false,
  social: socialProp,
  showVault: showVaultProp,
  initialTab,
}: SicherheitTabProps = {}) {
  const { t } = useTranslation()
  const publicSettings = usePublicSettingsStore()
  const social = socialProp ?? publicSettings.social_enabled
  const showVault = showVaultProp ?? publicSettings.vault_enabled
  const hasVault = showVault && Boolean(MauntingCard || TresorSicherheitTab)

  const tabs = useMemo<TabDef<SecurityViewTab>[]>(() => {
    const list: TabDef<SecurityViewTab>[] = []
    if (!offline) {
      list.push({ id: 'auth', labelKey: 'profile.securityTabs.auth', icon: KeyRound })
    }
    if (social) {
      list.push({ id: 'messenger', labelKey: 'profile.securityTabs.messenger', icon: MessageSquare })
    }
    if (hasVault) {
      list.push({ id: 'vault', labelKey: 'profile.securityTabs.vault', icon: Lock })
    }
    return list
  }, [offline, social, hasVault])

  const [activeTab, setActiveTab] = useState<SecurityViewTab>(initialTab ?? tabs[0]?.id ?? 'auth')

  useEffect(() => {
    if (initialTab && tabs.some((tab) => tab.id === initialTab)) {
      setActiveTab(initialTab)
    }
  }, [initialTab, tabs])

  useEffect(() => {
    if (tabs.length > 0 && !tabs.some((tab) => tab.id === activeTab)) {
      setActiveTab(tabs[0].id)
    }
  }, [tabs, activeTab])

  const resolvedTab = tabs.some((tab) => tab.id === activeTab) ? activeTab : tabs[0]?.id

  return (
    <div className="space-y-5">
      {tabs.length > 1 && resolvedTab && (
        <div className="border-b border-outline-variant/25 pb-1">
          <TabBar
            tabs={tabs}
            active={resolvedTab}
            onChange={setActiveTab}
            variante="underline"
            einzeilig
            ariaLabel={t('profile.securityTabs.ariaLabel')}
          />
        </div>
      )}

      {resolvedTab === 'auth' && !offline && (
        <div className="grid grid-cols-1 items-start gap-5 xl:grid-cols-2">
          <PasswordTab />
          <TwoFactorTab />
        </div>
      )}

      {resolvedTab === 'messenger' && social && <MessengerSicherheitTab />}

      {resolvedTab === 'vault' && hasVault && (
        <div className="grid grid-cols-1 items-start gap-5 xl:grid-cols-2">
          {MauntingCard && (
            <section className="msm-card p-6" aria-labelledby="maunting-card-title">
              <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Shield className="h-5 w-5 text-secondary" aria-hidden="true" />
                  <h2 id="maunting-card-title" className="font-headline text-title-lg font-semibold text-on-surface">
                    {t('mss.card.sectionTitle', 'Maunting Card')}
                  </h2>
                </div>
                <span className="font-mono text-xs text-on-surface-variant">
                  Zero-Knowledge
                </span>
              </div>
              <div className="flex justify-center py-2">
                <Suspense fallback={null}>
                  <MauntingCard />
                </Suspense>
              </div>
            </section>
          )}
          {TresorSicherheitTab && (
            <Suspense fallback={null}>
              <TresorSicherheitTab offline={offline} />
            </Suspense>
          )}
        </div>
      )}
    </div>
  )
}

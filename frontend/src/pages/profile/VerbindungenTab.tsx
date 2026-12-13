import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Bot, KeyRound, Link2 } from 'lucide-react'
import { TabBar } from '@maunting/ui'

import { OAuthLinksSection } from './LinkedAccountsTab'
import { CredentialsTab } from './CredentialsTab'
import { ConnectedMailboxesSection } from './ConnectedMailboxesSection'
import { ConnectedCalendarsSection } from './ConnectedCalendarsSection'

type ConnectionsSubTab = 'oauth' | 'credentials' | 'ai'

/**
 * Aufgeraeumter Verbindungen-Tab mit ruhiger Unter-Navigation:
 * Login-Konten (OAuth/SSO), Zugangsdaten (Steam/GitHub) und KI-Dienste (Mail & Kalender).
 */
export function VerbindungenTab() {
  const { t } = useTranslation()
  const [subTab, setSubTab] = useState<ConnectionsSubTab>('oauth')

  return (
    <div className="space-y-6">
      <TabBar
        tabs={[
          {
            id: 'oauth',
            label: t('profile.connections.tabs.oauth'),
            icon: Link2,
          },
          {
            id: 'credentials',
            label: t('profile.connections.tabs.credentials'),
            icon: KeyRound,
          },
          {
            id: 'ai',
            label: t('profile.connections.tabs.ai'),
            icon: Bot,
          },
        ]}
        active={subTab}
        onChange={(id) => setSubTab(id as ConnectionsSubTab)}
        ariaLabel={t('profile.tabs.connections')}
      />

      {subTab === 'oauth' && (
        <div className="space-y-6">
          <OAuthLinksSection />
        </div>
      )}

      {subTab === 'credentials' && <CredentialsTab />}

      {subTab === 'ai' && (
        <div className="space-y-6">
          <ConnectedMailboxesSection />
          <ConnectedCalendarsSection />
        </div>
      )}
    </div>
  )
}

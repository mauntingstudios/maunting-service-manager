import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { KeyRound, Smartphone } from 'lucide-react'

import { api } from '@/api/client'
import { TabBar, type TabDef } from '@maunting/ui'
import { AiDevicePairingCard } from '@/components/ai/AiDevicePairingCard'
import { E2eeGeraeteCard } from '@/components/social/E2eeGeraeteCard'

type DeviceViewTab = 'apps' | 'e2ee'

const DEVICE_TABS: TabDef<DeviceViewTab>[] = [
  { id: 'apps', labelKey: 'profile.deviceTabs.apps', icon: Smartphone },
  { id: 'e2ee', labelKey: 'profile.deviceTabs.e2ee', icon: KeyRound },
]

/**
 * App-Kopplung und Kontoschlüssel-Freigabe für verschlüsselte Dienste.
 * Getrennt in zwei kompakte Reiter, damit jede Liste auf einen Blick lesbar bleibt.
 */
export function GeraeteKarten({ social }: { social?: boolean } = {}) {
  const { t } = useTranslation()
  const [socialEnabled, setSocialEnabled] = useState(social ?? true)
  const [activeTab, setActiveTab] = useState<DeviceViewTab>('apps')

  useEffect(() => {
    if (social !== undefined) return
    api<{ social_enabled?: boolean }>('/settings/public')
      .then((res) => {
        if (typeof res.social_enabled === 'boolean') setSocialEnabled(res.social_enabled)
      })
      .catch(() => {})
  }, [social])

  if (!socialEnabled) {
    return <AiDevicePairingCard />
  }

  return (
    <div className="space-y-5">
      <div className="border-b border-outline-variant/25 pb-1">
        <TabBar
          tabs={DEVICE_TABS}
          active={activeTab}
          onChange={setActiveTab}
          variante="underline"
          einzeilig
          ariaLabel={t('profile.deviceTabs.ariaLabel')}
        />
      </div>

      {activeTab === 'apps' ? <AiDevicePairingCard /> : <E2eeGeraeteCard />}
    </div>
  )
}

/** Eigener Tab für Geräteverwaltung im Profil. */
export function DevicesTab({ social }: { social?: boolean } = {}) {
  return (
    <section className="space-y-5" aria-labelledby="devices-profile-title">
      <GeraeteKarten social={social} />
    </section>
  )
}

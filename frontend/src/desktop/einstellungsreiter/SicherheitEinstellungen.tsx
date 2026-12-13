/**
 * Gemeinsame Sicherheits-Einstellungen fuer MSS und Maunting Pontis.
 * Delegiert an das zentrale `SicherheitTab` (Passwort, 2FA, Messenger, Tresor);
 * die Geraeteliste liegt plattformuebergreifend im eigenen Tab „Geraete“.
 */
import { SicherheitTab } from '@/pages/profile/SicherheitTab'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'

export interface SicherheitEinstellungenProps {
  offline?: boolean
  social?: boolean
  tresorAn?: boolean
}

export function SicherheitEinstellungen({
  offline = false,
  social: socialProp,
  tresorAn: tresorAnProp,
}: SicherheitEinstellungenProps = {}) {
  const publicSettings = usePublicSettingsStore()
  const social = socialProp ?? publicSettings.social_enabled
  const tresorAn = tresorAnProp ?? publicSettings.vault_enabled

  return <SicherheitTab offline={offline} social={social} showVault={tresorAn} />
}

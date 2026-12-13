import { lazy, Suspense } from 'react'
import { useTranslation } from 'react-i18next'
import { Shield } from 'lucide-react'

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

export interface SicherheitTabProps {
  offline?: boolean
  social?: boolean
  /** Tresor-Sicherheit & Maunting Card sind in MSS und Pontis verfuegbar, nicht im Web-Panel. */
  showVault?: boolean
}

/**
 * Gemeinsame Sicherheits-Ansicht fuer Web, MSS und Maunting Pontis:
 * Passwort, 2FA/Passkeys/Backup-Codes, Messenger-Sperre sowie (in MSS/Pontis)
 * Maunting Card und Tresor-Sicherheit.
 * Geraetekopplung & E2EE-Geraeteliste liegen plattformuebergreifend im eigenen Tab „Geraete“.
 */
export function SicherheitTab({
  offline = false,
  social: socialProp,
  showVault: showVaultProp,
}: SicherheitTabProps = {}) {
  const { t } = useTranslation()
  const publicSettings = usePublicSettingsStore()
  const social = socialProp ?? publicSettings.social_enabled
  const showVault = showVaultProp ?? publicSettings.vault_enabled

  return (
    <div className="space-y-6">
      {!offline && <PasswordTab />}
      {!offline && <TwoFactorTab />}
      {social && <MessengerSicherheitTab />}
      {showVault && MauntingCard && (
        <section className="msm-card p-6" aria-labelledby="maunting-card-title">
          <div className="mb-4 flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Shield className="h-5 w-5 text-secondary" aria-hidden="true" />
              <h2 id="maunting-card-title" className="font-headline text-title-lg font-semibold text-on-surface">
                {t('mss.card.sectionTitle', 'Maunting Card')}
              </h2>
            </div>
            <span className="font-mono text-xs text-on-surface-variant">
              Zero-Knowledge Identity
            </span>
          </div>
          <p className="mb-6 max-w-2xl font-body-md text-sm leading-6 text-on-surface-variant">
            {t(
              'mss.card.sectionDescription',
              'Deine persönliche kryptographische Chipkarte schützt deinen privaten Tresor und berechtigt dich für Team-Bereiche. Sie läuft lokal und Zero-Knowledge auf deinem Endgerät.',
            )}
          </p>
          <div className="flex justify-center py-2">
            <Suspense fallback={null}>
              <MauntingCard />
            </Suspense>
          </div>
        </section>
      )}
      {showVault && TresorSicherheitTab && (
        <Suspense fallback={null}>
          <TresorSicherheitTab offline={offline} />
        </Suspense>
      )}
    </div>
  )
}

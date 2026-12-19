/**
 * Tresorspeicher je Rolle wird zentral in der Rollenverwaltung (/roles)
 * gepflegt. Dieser Reiter zeigt den Pass-Hinweis (bei aktivem Pass) oder
 * verlinkt direkt dorthin.
 */
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { ArrowRight, HardDrive } from 'lucide-react'

import { PassActiveQuotaBanner } from '@/components/passes/PassActiveQuotaBanner'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { buttonClasses } from '@maunting/ui'

export interface RollenSpeicher {
  role_id: number
  role_name: string
  quota_bytes: number | null
}

export function VaultStorageTab() {
  const { t } = useTranslation()
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)

  return (
    <div className="space-y-6">
      <div className="msm-card p-6">
        <div className="mb-3 flex items-center gap-2">
          <HardDrive className="h-5 w-5 text-primary" aria-hidden="true" />
          <h3 className="font-headline text-title-lg font-semibold text-on-surface">{t('vaultStorage.title')}</h3>
        </div>
        <p className="max-w-3xl text-sm text-on-surface-variant">{t('vaultStorage.description')}</p>
      </div>

      {passesEnabled ? (
        <PassActiveQuotaBanner scope="vault" />
      ) : (
        <section className="msm-card space-y-4 p-6">
          <p className="max-w-2xl text-sm text-on-surface-variant">
            {t('vaultStorage.movedToRolesHint')}
          </p>
          <Link to="/roles" className={buttonClasses('primary', 'sm')}>
            {t('vaultStorage.openRolesLink')}
            <ArrowRight className="h-4 w-4" aria-hidden="true" />
          </Link>
        </section>
      )}
    </div>
  )
}

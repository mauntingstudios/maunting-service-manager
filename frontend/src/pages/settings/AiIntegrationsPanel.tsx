import { MapPin, Plug } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { AiGuardianSettings } from './AiGuardianSettings'
import { AiMapTilerSettings } from './AiMapTilerSettings'
import { AiSatelliteSettings } from './AiSatelliteSettings'
import { AiTomTomSettings } from './AiTomTomSettings'
import { AiWebSearchSettings } from './AiWebSearchSettings'

/**
 * Gruppiert alle KI-Integrationen in zwei ruhige Karten:
 * 1. Kern-Funktionen (Guardian, Websuche)
 * 2. Optionale Karten- & Geodaten-APIs (aufklappbare Zeilen)
 */
export function AiIntegrationsPanel({
  canWrite,
  onOpenSearchEngineTab,
}: {
  canWrite: boolean
  onOpenSearchEngineTab?: () => void
}) {
  const { t } = useTranslation()

  return (
    <div className="space-y-4">
      <section className="msm-card p-5 sm:p-6" aria-labelledby="ai-core-integrations-title">
        <div className="mb-1 flex items-center gap-2">
          <Plug className="h-5 w-5 text-primary" aria-hidden="true" />
          <h3 id="ai-core-integrations-title" className="font-headline text-title-lg font-semibold text-on-surface">
            {t('aiSettings.integrations.coreTitle')}
          </h3>
        </div>
        <div className="divide-y divide-outline-variant/25">
          <AiGuardianSettings canWrite={canWrite} embedded />
          <AiWebSearchSettings
            canWrite={canWrite}
            onOpenSearchEngineTab={onOpenSearchEngineTab}
            embedded
          />
        </div>
      </section>

      <section className="msm-card p-5 sm:p-6" aria-labelledby="ai-geo-integrations-title">
        <div className="mb-1 flex items-center gap-2">
          <MapPin className="h-5 w-5 text-secondary" aria-hidden="true" />
          <h3 id="ai-geo-integrations-title" className="font-headline text-title-lg font-semibold text-on-surface">
            {t('aiSettings.integrations.geoTitle')}
          </h3>
        </div>
        <p className="mb-2 text-xs text-on-surface-variant">
          {t('aiSettings.integrations.geoDescription')}
        </p>
        <div className="divide-y divide-outline-variant/25">
          <AiSatelliteSettings canWrite={canWrite} embedded />
          <AiMapTilerSettings canWrite={canWrite} embedded />
          <AiTomTomSettings canWrite={canWrite} embedded />
        </div>
      </section>
    </div>
  )
}

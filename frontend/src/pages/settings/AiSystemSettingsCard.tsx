import { SlidersHorizontal } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { AiContextSettings } from './AiContextSettings'
import { AiMemorySearchSettings } from './AiMemorySearchSettings'
import { AiWorkerSettings } from './AiWorkerSettings'

/**
 * Bündelt Werkzeugmodus/Agenten-Grenzen, Kontext-Kompaktierung und
 * Bedeutungssuche-Fallback in einer einzigen ruhigen Karte.
 */
export function AiSystemSettingsCard({ canWrite }: { canWrite: boolean }) {
  const { t } = useTranslation()

  return (
    <section className="msm-card p-5 sm:p-6" aria-labelledby="ai-system-settings-title">
      <div className="mb-2 flex items-center gap-2">
        <SlidersHorizontal className="h-5 w-5 text-tertiary" aria-hidden="true" />
        <h3 id="ai-system-settings-title" className="font-headline text-title-lg font-semibold text-on-surface">
          {t('aiSettings.system.title')}
        </h3>
      </div>
      <p className="mb-2 max-w-2xl text-sm text-on-surface-variant">
        {t('aiSettings.system.description')}
      </p>
      <div className="divide-y divide-outline-variant/25">
        <AiWorkerSettings canWrite={canWrite} embedded />
        <AiContextSettings canWrite={canWrite} embedded />
        <AiMemorySearchSettings canWrite={canWrite} embedded />
      </div>
    </section>
  )
}

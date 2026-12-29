import { ArrowUpRight, Bookmark, BookOpen, Bot } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { AiPersonalizationCard } from '@/components/ai/AiPersonalizationCard'
import { AiUsageCard } from '@/components/ai/AiUsageCard'
import { useHasPermission } from '@/hooks/useHasPermission'

/**
 * Der persönliche KI-Bereich im Profil.
 *
 * Zeigt Stilvorgaben und eigenes KI-Kontingent direkt hier. Erinnerungen und
 * Wissen/Skills liegen gebündelt im Singra-Arbeitsbereich (`/ai`), damit sie
 * nicht an zwei Stellen doppelt gepflegt werden müssen.
 */
export function AiTab() {
  const { t } = useTranslation()
  const canChat = useHasPermission('ai.chat.use')
  const canMemory = useHasPermission('ai.memory.use')
  const canUseSkills = useHasPermission('ai.skills.use')
  const showShortcuts = canMemory || canUseSkills

  return (
    <section className="space-y-5" aria-labelledby="ai-profile-title">
      <div className="rounded-2xl border border-outline-variant/30 bg-surface-container-low/60 p-5 sm:p-6 backdrop-blur-md shadow-sm">
        <div className="flex items-center gap-2.5">
          <div className="grid h-9 w-9 place-items-center rounded-xl border border-secondary/25 bg-secondary/15 text-secondary">
            <Bot className="h-5 w-5" aria-hidden="true" />
          </div>
          <h2
            id="ai-profile-title"
            className="font-headline text-lg sm:text-xl font-bold tracking-tight text-on-surface"
          >
            {t('ai.profile.title')}
          </h2>
        </div>
        <p className="mt-2 max-w-2xl text-xs sm:text-sm leading-relaxed text-on-surface-variant">
          {t('ai.profile.description')}
        </p>
      </div>

      {canChat ? (
        <div className="grid grid-cols-1 items-start gap-5 xl:grid-cols-2">
          <AiPersonalizationCard />
          <AiUsageCard />
        </div>
      ) : (
        <AiUsageCard />
      )}

      {showShortcuts && (
        <div className="msm-card p-4 sm:p-5">
          <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="min-w-0">
              <h3 className="font-headline text-base font-semibold text-on-surface">
                {t('ai.profile.singraShortcutsTitle')}
              </h3>
              <p className="mt-1 text-xs sm:text-sm text-on-surface-variant">
                {t('ai.profile.singraShortcutsHint')}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2.5 shrink-0">
              {canMemory && (
                <Link
                  to="/ai?bereich=erinnerungen"
                  className="inline-flex items-center gap-2 rounded-xl border border-outline-variant/35 bg-surface-container/60 px-3.5 py-2 text-xs sm:text-sm font-medium text-on-surface transition-colors hover:border-primary/45 hover:bg-surface-container-high/80 hover:text-primary"
                >
                  <Bookmark className="h-4 w-4 text-primary" aria-hidden="true" />
                  <span>{t('ai.profile.openMemoryInSingra')}</span>
                  <ArrowUpRight className="h-3.5 w-3.5 text-on-surface-variant" aria-hidden="true" />
                </Link>
              )}
              {canUseSkills && (
                <Link
                  to="/ai?bereich=wissen"
                  className="inline-flex items-center gap-2 rounded-xl border border-outline-variant/35 bg-surface-container/60 px-3.5 py-2 text-xs sm:text-sm font-medium text-on-surface transition-colors hover:border-primary/45 hover:bg-surface-container-high/80 hover:text-primary"
                >
                  <BookOpen className="h-4 w-4 text-primary" aria-hidden="true" />
                  <span>{t('ai.profile.openSkillsInSingra')}</span>
                  <ArrowUpRight className="h-3.5 w-3.5 text-on-surface-variant" aria-hidden="true" />
                </Link>
              )}
            </div>
          </div>
        </div>
      )}
    </section>
  )
}

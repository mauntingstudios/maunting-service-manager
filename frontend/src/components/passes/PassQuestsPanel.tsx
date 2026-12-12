import { useTranslation } from 'react-i18next'
import { CheckCircle2, Target } from 'lucide-react'
import { Badge, ProgressBar, Zustandsflaeche } from '@maunting/ui'
import type { PassQuestResponse } from '@/api/passes'

export function PassQuestsPanel({ quests }: { quests: PassQuestResponse[] }) {
  const { t } = useTranslation()

  if (quests.length === 0) {
    return (
      <Zustandsflaeche
        art="leer"
        titel={t('passes.quests.heading')}
        text={t('passes.quests.empty')}
      />
    )
  }

  return (
    <section className="space-y-3" aria-labelledby="pass-quests-heading">
      <h3 id="pass-quests-heading" className="font-headline text-base font-semibold text-on-surface">
        {t('passes.quests.heading')}
      </h3>

      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        {quests.map((quest) => {
          const pct = Math.min(
            100,
            Math.round((quest.completion_count / Math.max(1, quest.max_completions_per_period)) * 100),
          )
          return (
            <div
              key={quest.id}
              className={`msm-card space-y-3 rounded-2xl border p-4 ${
                quest.completed
                  ? 'border-status-success/35 bg-surface-container-low/80'
                  : 'border-outline-variant/35 bg-surface-container-low/80'
              }`}
            >
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Badge variant="default">
                      {t(`passes.quests.period.${quest.period}`, { defaultValue: quest.period })}
                    </Badge>
                    <Badge variant="info">
                      {t('passes.quests.xpBadge', { xp: quest.xp_reward })}
                    </Badge>
                    {quest.completed && (
                      <Badge variant="success">
                        <CheckCircle2 className="mr-1 h-3 w-3" aria-hidden="true" />
                        {t('passes.quests.completed')}
                      </Badge>
                    )}
                  </div>
                  <h4 className="font-headline text-sm font-semibold text-on-surface">
                    {quest.title}
                  </h4>
                </div>
                <Target className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
              </div>

              <div className="space-y-1.5">
                <div className="flex items-center justify-between text-xs text-on-surface-variant">
                  <span>
                    {t(`passes.quests.types.${quest.quest_type}`, { defaultValue: quest.quest_type })}
                  </span>
                  <span className="font-mono tabular-nums">
                    {t('passes.quests.progress', {
                      count: quest.completion_count,
                      max: quest.max_completions_per_period,
                    })}
                  </span>
                </div>
                <ProgressBar value={pct} ariaLabel={quest.title} />
              </div>
            </div>
          )
        })}
      </div>
    </section>
  )
}

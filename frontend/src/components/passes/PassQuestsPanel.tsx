import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { ArrowRight, CheckCircle2, ExternalLink, KeyRound, ShieldCheck, Target } from 'lucide-react'
import { Badge, Button, Input, ProgressBar, Zustandsflaeche } from '@maunting/ui'
import { completePassQuest, type PassQuestPeriod, type PassQuestResponse } from '@/api/passes'
import { SanitizedApiError } from '@/api/client'
import { toast } from '@/stores/toastStore'

export interface PassQuestsPanelProps {
  passId?: number
  isOpen?: boolean
  checkedInToday?: boolean
  checkingIn?: boolean
  quests: PassQuestResponse[]
  onCheckin?: () => void
  onQuestCompleted?: () => void
}

const PERIOD_ORDER: readonly PassQuestPeriod[] = ['daily', 'weekly', 'season']

export function PassQuestsPanel({
  passId,
  isOpen = true,
  checkedInToday = false,
  checkingIn = false,
  quests,
  onCheckin,
  onQuestCompleted,
}: PassQuestsPanelProps) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [busyQuestId, setBusyQuestId] = useState<number | null>(null)
  const [codeInputs, setCodeInputs] = useState<Record<number, string>>({})

  if (quests.length === 0) {
    return (
      <Zustandsflaeche
        art="leer"
        titel={t('passes.quests.heading')}
        text={t('passes.quests.empty')}
      />
    )
  }

  const handleCompleteQuest = async (quest: PassQuestResponse, code?: string) => {
    if (!passId || busyQuestId !== null) return
    setBusyQuestId(quest.id)
    try {
      const res = await completePassQuest(passId, quest.id, code ? { code } : undefined)
      toast.success(
        res.xp_gained > 0
          ? t('passes.quests.completedWithXp', { xp: res.xp_gained })
          : t('passes.quests.completedToast'),
      )
      setCodeInputs((prev) => {
        const next = { ...prev }
        delete next[quest.id]
        return next
      })
      onQuestCompleted?.()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setBusyQuestId(null)
    }
  }

  const grouped = PERIOD_ORDER.map((period) => ({
    period,
    items: quests.filter((q) => q.period === period),
  })).filter((g) => g.items.length > 0)

  const showGroupHeadings = grouped.length > 1

  const renderQuestCard = (quest: PassQuestResponse) => {
    const target = Math.max(1, quest.target_count ?? 1)
    const currStep = Math.max(0, quest.current_progress ?? 0)
    const showStepProgress = !quest.completed && target > 1
    const pct = quest.completed
      ? 100
      : showStepProgress
        ? Math.min(100, Math.round((currStep / target) * 100))
        : Math.min(
            100,
            Math.round((quest.completion_count / Math.max(1, quest.max_completions_per_period)) * 100),
          )
    const busy = busyQuestId === quest.id
    const routeHint = quest.route_hint && quest.route_hint !== '/paesse' ? quest.route_hint : null

    return (
      <div
        key={quest.id}
        className={`msm-card flex flex-col justify-between gap-3 rounded-2xl border p-4 ${
          quest.completed
            ? 'border-status-success/35 bg-surface-container-low/80'
            : 'border-outline-variant/35 bg-surface-container-low/80'
        }`}
      >
        <div className="space-y-2.5">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0 space-y-1">
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge variant="default">
                  {t(`passes.quests.period.${quest.period}`, { defaultValue: quest.period })}
                </Badge>
                <Badge variant="info">
                  {t('passes.quests.xpBadge', { xp: quest.xp_reward })}
                </Badge>
                {quest.required_module && (
                  <Badge variant="default">
                    {t(`passes.quests.modules.${quest.required_module}`, {
                      defaultValue: quest.required_module,
                    })}
                  </Badge>
                )}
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
              {quest.description && (
                <p className="text-xs leading-relaxed text-on-surface-variant">
                  {quest.description}
                </p>
              )}
            </div>
            <Target className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
          </div>

          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2 text-xs text-on-surface-variant">
              <span>
                {t(`passes.quests.types.${quest.quest_type}`, { defaultValue: quest.quest_type })}
              </span>
              <span className="font-mono tabular-nums">
                {showStepProgress
                  ? t('passes.quests.stepProgress', {
                      current: currStep,
                      target,
                    })
                  : t('passes.quests.progress', {
                      count: quest.completion_count,
                      max: quest.max_completions_per_period,
                    })}
              </span>
            </div>
            <ProgressBar value={pct} ariaLabel={quest.title} />
            {showStepProgress && quest.max_completions_per_period > 1 && (
              <p className="text-right font-mono text-label-sm text-on-surface-variant tabular-nums">
                {t('passes.quests.periodRepeats', {
                  count: quest.completion_count,
                  max: quest.max_completions_per_period,
                })}
              </p>
            )}
          </div>
        </div>

        {!quest.completed && isOpen && (
          <div className="border-t border-outline-variant/20 pt-2.5">
            {quest.quest_type === 'daily_checkin' && !checkedInToday && onCheckin && (
              <Button
                type="button"
                size="sm"
                variant="primary"
                disabled={checkingIn}
                onClick={onCheckin}
              >
                {t('passes.hero.checkinNow')}
              </Button>
            )}

            {quest.quest_type === 'link_visit' && quest.action_url && (
              <Button
                type="button"
                size="sm"
                variant="primary"
                className="gap-1.5"
                disabled={busy || !passId}
                onClick={() => {
                  window.open(quest.action_url!, '_blank', 'noopener,noreferrer')
                  void handleCompleteQuest(quest)
                }}
              >
                <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{quest.action_label || t('passes.quests.openLink')}</span>
              </Button>
            )}

            {quest.quest_type === 'secret_code' && (
              <form
                onSubmit={(e) => {
                  e.preventDefault()
                  const code = (codeInputs[quest.id] ?? '').trim()
                  if (code) void handleCompleteQuest(quest, code)
                }}
                className="flex items-end gap-2"
              >
                <div className="min-w-0 flex-1">
                  <Input
                    placeholder={t('passes.quests.secretCodePlaceholder')}
                    aria-label={`${quest.title}: ${t('passes.quests.secretCodePlaceholder')}`}
                    value={codeInputs[quest.id] ?? ''}
                    onChange={(e) =>
                      setCodeInputs((prev) => ({ ...prev, [quest.id]: e.target.value }))
                    }
                    maxLength={64}
                  />
                </div>
                <Button
                  type="submit"
                  size="sm"
                  variant="primary"
                  className="shrink-0 gap-1"
                  disabled={busy || !passId || !(codeInputs[quest.id] ?? '').trim()}
                >
                  <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{t('passes.quests.redeemCode')}</span>
                </Button>
              </form>
            )}

            {quest.quest_type === 'manual' && (
              <div className="flex items-center gap-1.5 text-xs text-on-surface-variant">
                <ShieldCheck className="h-3.5 w-3.5 text-primary shrink-0" aria-hidden="true" />
                <span>{t('passes.quests.manualPendingHint')}</span>
              </div>
            )}

            {routeHint && (
              <Button
                type="button"
                size="sm"
                variant="secondary"
                className="gap-1.5"
                onClick={() => navigate(routeHint)}
              >
                <span>{t('passes.quests.goToModule')}</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Button>
            )}
          </div>
        )}
      </div>
    )
  }

  return (
    <section className="space-y-5" aria-labelledby="pass-quests-heading">
      <h3 id="pass-quests-heading" className="font-headline text-base font-semibold text-on-surface">
        {t('passes.quests.heading')}
      </h3>

      {grouped.map((group) => (
        <div key={group.period} className="space-y-2.5">
          {showGroupHeadings && (
            <h4 className="font-headline text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
              {t(`passes.quests.periodGroups.${group.period}`, {
                defaultValue: t(`passes.quests.period.${group.period}`),
              })}
            </h4>
          )}
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            {group.items.map(renderQuestCard)}
          </div>
        </div>
      ))}
    </section>
  )
}

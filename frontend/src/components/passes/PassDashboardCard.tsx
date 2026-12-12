import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { ArrowRight, Award, CheckCircle2 } from 'lucide-react'
import { Badge, ProgressBar } from '@maunting/ui'
import { getPassesOverview } from '@/api/passes'
import { useHasPermission } from '@/hooks/useHasPermission'
import { useIsOnline } from '@/hooks/useIsOnline'
import { useAuthStore } from '@/stores/authStore'
import { usePassSummaryStore } from '@/stores/passSummaryStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'

/**
 * Kompakte Pass-Kachel fuer das Web- und MSS-Dashboard.
 * Laedt nur bei aktiviertem Modul, Online-Status und passender Berechtigung.
 */
export function PassDashboardCard() {
  const { t } = useTranslation()
  const isOnline = useIsOnline()
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const defaultPassName = usePublicSettingsStore((s) => s.default_pass_name)
  const isOwner = useAuthStore((s) => Boolean(s.user?.is_owner))
  const canUsePasses = useHasPermission('passes.use')
  const canManagePasses = useHasPermission('passes.manage')
  const allowed = isOnline && passesEnabled && (isOwner || canUsePasses || canManagePasses)

  const summary = usePassSummaryStore()
  const [loaded, setLoaded] = useState(false)

  useEffect(() => {
    if (!allowed) return
    let active = true
    getPassesOverview()
      .then((ov) => {
        if (!active || !ov || typeof ov !== 'object') return
        usePassSummaryStore.getState().setFromOverview(ov)
      })
      .catch(() => {})
      .finally(() => {
        if (active) setLoaded(true)
      })
    return () => {
      active = false
    }
  }, [allowed])

  if (!allowed) return null
  if (!loaded && !summary.activePassTitle && !summary.accountLevel) return null

  const title = summary.activePassTitle || defaultPassName
  const hasPass = summary.activePassLevel !== null && summary.activePassMaxLevel !== null
  const percent = hasPass
    ? Math.min(100, Math.round(((summary.activePassLevel ?? 0) / Math.max(1, summary.activePassMaxLevel ?? 1)) * 100))
    : null

  return (
    <section
      data-testid="dashboard-pass-card"
      aria-label={title}
      className="msm-card rounded-2xl border border-outline bg-surface-container-low/80 backdrop-blur-xl px-4 py-3.5 sm:px-5 sm:py-4"
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 items-center gap-3">
          <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl border border-primary/30 bg-primary/15 text-primary">
            <Award className="h-5 w-5" aria-hidden="true" />
          </span>
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="truncate font-headline text-sm font-semibold text-on-surface">
                {title}
              </h2>
              {summary.accountLevel && (
                <Badge variant="default">
                  {t('dashboard.passesAccountLevel', { level: summary.accountLevel.account_level })}
                </Badge>
              )}
              {summary.checkedInToday !== null && (
                <Badge variant={summary.checkedInToday ? 'success' : 'info'}>
                  {summary.checkedInToday && (
                    <CheckCircle2 className="mr-1 h-3 w-3" aria-hidden="true" />
                  )}
                  {summary.checkedInToday
                    ? t('dashboard.passesCheckedIn')
                    : t('dashboard.passesCheckinReady')}
                </Badge>
              )}
            </div>
            {hasPass && (
              <div className="flex items-center gap-3 max-w-xs">
                <span className="shrink-0 text-xs text-on-surface-variant tabular-nums">
                  {t('dashboard.passesLevelShort', {
                    level: summary.activePassLevel,
                    max: summary.activePassMaxLevel,
                  })}
                </span>
                <ProgressBar value={percent} ariaLabel={title} className="w-28" />
              </div>
            )}
          </div>
        </div>

        <Link
          to="/passes"
          className="inline-flex min-h-[44px] md:min-h-[32px] shrink-0 items-center gap-1 rounded-lg px-2.5 text-xs font-medium text-primary hover:bg-surface-container-high/60 transition-colors"
        >
          <span>{t('dashboard.passesOpen')}</span>
          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
        </Link>
      </div>
    </section>
  )
}

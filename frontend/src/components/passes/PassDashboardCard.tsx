import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { ArrowRight } from 'lucide-react'
import { Badge } from '@maunting/ui'
import { getPassesOverview } from '@/api/passes'
import { useHasPermission } from '@/hooks/useHasPermission'
import { useIsOnline } from '@/hooks/useIsOnline'
import { useAuthStore } from '@/stores/authStore'
import { getPassBrandName, usePassSummaryStore } from '@/stores/passSummaryStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { formatPassStorageMb, formatPassTokens } from './passHelpers'
import { PassPlanIcon } from './PassPlanIcon'

/**
 * Kompakte Pass-Kachel für das Web- und MSS-Dashboard.
 * Zeigt aktive Stufe, Markenname (<Marke> Pass) und direkte Öffnen-Aktion.
 */
export function PassDashboardCard() {
  const { t, i18n } = useTranslation()
  const isOnline = useIsOnline()
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const customName = usePublicSettingsStore((s) => s.branding?.custom_name)
  const defaultPassName = usePublicSettingsStore((s) => s.default_pass_name)
  const isOwner = useAuthStore((s) => Boolean(s.user?.is_owner))
  const canUsePasses = useHasPermission('passes.use')
  const allowed = isOnline && passesEnabled && (isOwner || canUsePasses)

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
  if (!loaded && !summary.currentPlan) return null

  const brandName = summary.brandName || defaultPassName || getPassBrandName(customName)
  const plan = summary.currentPlan
  const unlimitedLabel = t('passes.unlimited')

  return (
    <section
      data-testid="dashboard-pass-card"
      aria-label={brandName}
      className="msm-card rounded-2xl border border-outline bg-surface-container-low/80 backdrop-blur-xl px-4 py-3.5 sm:px-5 sm:py-4"
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 items-center gap-3">
          <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl border border-primary/30 bg-primary/15 text-primary overflow-hidden p-1">
            <PassPlanIcon
              iconUrl={plan?.icon_url}
              planSlug={plan?.slug}
              planName={plan?.name}
              size="md"
              className="h-full w-full"
              iconClassName="h-5 w-5"
              decorative
            />
          </span>
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="truncate font-headline text-sm font-semibold text-on-surface">
                {brandName}
              </h2>
              {plan && (
                <Badge variant={plan.is_default_free ? 'default' : 'success'}>
                  {plan.name}
                </Badge>
              )}
              {isOwner && <Badge variant="info">Owner</Badge>}
            </div>
            {plan && (
              <p className="text-xs text-on-surface-variant">
                {t('dashboard.passesSummaryLine', {
                  tokens: formatPassTokens(plan.ai_monthly_token_limit, unlimitedLabel, i18n.language),
                  vault: formatPassStorageMb(plan.vault_quota_mb, unlimitedLabel),
                  lifetime:
                    plan.max_active_lifetime_servers === null ||
                    plan.max_active_lifetime_servers === undefined
                      ? unlimitedLabel
                      : String(plan.max_active_lifetime_servers),
                })}
              </p>
            )}
          </div>
        </div>

        <Link
          to="/pass"
          className="inline-flex min-h-[44px] md:min-h-[32px] shrink-0 items-center gap-1 rounded-lg px-2.5 text-xs font-medium text-primary hover:bg-surface-container-high/60 transition-colors"
        >
          <span>{t('dashboard.passesOpen')}</span>
          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
        </Link>
      </div>
    </section>
  )
}

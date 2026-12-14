import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import {
  Award,
  Check,
  Crown,
  HardDrive,
  Server,
  ShieldCheck,
  Sparkles,
  Users,
} from 'lucide-react'
import {
  Badge,
  Button,
  ProgressBar,
  Spinner,
  TabBar,
  Zustandsflaeche,
} from '@maunting/ui'
import {
  cancelMyPassSubscription,
  getPassesOverview,
  reactivateMyPassSubscription,
  type PassBillingInterval,
  type PassesOverviewResponse,
  type PassPlanDto,
} from '@/api/passes'
import { SanitizedApiError } from '@/api/client'
import { PassCheckoutDialog } from '@/components/passes/PassCheckoutDialog'
import {
  formatPassBytes,
  formatPassCurrency,
  formatPassStorageMb,
  formatPassTokens,
} from '@/components/passes/passHelpers'
import { useHasPermission } from '@/hooks/useHasPermission'
import { useAuthStore } from '@/stores/authStore'
import { confirm } from '@/stores/confirmStore'
import { getPassBrandName, usePassSummaryStore } from '@/stores/passSummaryStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { toast } from '@/stores/toastStore'

function percentOf(used: number, limit: number | null | undefined): number {
  if (!limit || limit <= 0) return 0
  return Math.min(100, Math.round((used / limit) * 100))
}

export function Passes() {
  const { t, i18n } = useTranslation()
  const navigate = useNavigate()
  const locale = i18n.language || 'de-DE'
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const customName = usePublicSettingsStore((s) => s.branding?.custom_name)
  const currentUser = useAuthStore((s) => s.user)
  const canManagePasses = useHasPermission('passes.manage')

  const [overview, setOverview] = useState<PassesOverviewResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [interval, setInterval] = useState<PassBillingInterval>('month')
  const [checkoutPlan, setCheckoutPlan] = useState<PassPlanDto | null>(null)
  const [subBusy, setSubBusy] = useState(false)

  const loadOverview = useCallback(async () => {
    setLoading(true)
    setLoadError(null)
    try {
      const ov = await getPassesOverview()
      setOverview(ov)
      usePassSummaryStore.getState().setFromOverview(ov)
    } catch (err: unknown) {
      setLoadError(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setLoading(false)
    }
  }, [t])

  useEffect(() => {
    if (!passesEnabled) {
      setLoading(false)
      return
    }
    void loadOverview()
  }, [passesEnabled, loadOverview])

  if (!passesEnabled) {
    return (
      <div className="mx-auto max-w-4xl p-6">
        <Zustandsflaeche
          art="leer"
          titel={getPassBrandName(customName)}
          text={t('passes.disabledMessage')}
        />
      </div>
    )
  }

  if (loading && !overview) {
    return (
      <div className="flex min-h-[50vh] items-center justify-center">
        <Spinner size="lg" className="text-primary" />
      </div>
    )
  }

  if (loadError && !overview) {
    return (
      <div className="mx-auto max-w-4xl p-6">
        <Zustandsflaeche
          art="fehler"
          titel={t('passes.loadFailed')}
          text={loadError}
          erneutLabel={t('common.retry')}
          onErneut={() => void loadOverview()}
        />
      </div>
    )
  }

  if (!overview) return null

  const brandName = overview.brand_name || getPassBrandName(customName)
  const currentPlan = overview.current_plan ?? null
  const subscription = overview.subscription ?? null
  const usage = overview.usage
  const mods = overview.active_modules ?? {}
  const unlimitedLabel = t('passes.unlimited')

  const hasYearlyPrices = overview.plans.some((p) => (p.yearly_price_cents ?? 0) > 0)

  const handleCancelSubscription = async () => {
    const ok = await confirm({
      title: t('passes.subscription.cancelConfirmTitle'),
      message: t('passes.subscription.cancelConfirmMessage'),
      confirmText: t('passes.subscription.cancelButton'),
      danger: true,
    })
    if (!ok) return
    setSubBusy(true)
    try {
      await cancelMyPassSubscription()
      toast.success(t('passes.subscription.cancelSuccess'))
      await loadOverview()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setSubBusy(false)
    }
  }

  const handleReactivateSubscription = async () => {
    setSubBusy(true)
    try {
      await reactivateMyPassSubscription()
      toast.success(t('passes.subscription.reactivateSuccess'))
      await loadOverview()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setSubBusy(false)
    }
  }

  const buildPlanFeatures = (plan: PassPlanDto): string[] => {
    const items: string[] = []
    if (mods.ai !== false) {
      items.push(
        t('passes.features.aiTokensMonthly', {
          value: formatPassTokens(plan.ai_monthly_token_limit, unlimitedLabel),
        }),
      )
      if (plan.ai_daily_token_limit !== null && plan.ai_daily_token_limit !== undefined) {
        items.push(
          t('passes.features.aiTokensDaily', {
            value: formatPassTokens(plan.ai_daily_token_limit, unlimitedLabel),
          }),
        )
      }
      if (!plan.ai_router_only) {
        items.push(t('passes.features.allModelsUnlocked'))
      }
      items.push(
        t('passes.features.aiProjects', {
          count:
            plan.ai_max_projects === null || plan.ai_max_projects === undefined || plan.ai_max_projects === 0
              ? unlimitedLabel
              : String(plan.ai_max_projects),
          storage: formatPassStorageMb(
            plan.ai_project_storage_mb === 0 ? null : plan.ai_project_storage_mb,
            unlimitedLabel,
          ),
        }),
      )
    }
    if (mods.vault !== false) {
      items.push(
        t('passes.features.vaultStorage', {
          value: formatPassStorageMb(plan.vault_quota_mb, unlimitedLabel, t('passes.locked')),
        }),
      )
    }
    if (mods.server !== false) {
      items.push(
        t('passes.features.backupSlots', {
          count:
            plan.max_backups_per_server === null || plan.max_backups_per_server === undefined
              ? unlimitedLabel
              : String(plan.max_backups_per_server),
        }),
      )
      if (plan.auto_backups_enabled) {
        items.push(t('passes.features.autoBackups'))
      }
      items.push(
        t('passes.features.lifetimeSlots', {
          count:
            plan.max_active_lifetime_servers === null || plan.max_active_lifetime_servers === undefined
              ? unlimitedLabel
              : String(plan.max_active_lifetime_servers),
        }),
      )
    }
    if (mods.teams !== false) {
      items.push(
        t('passes.features.teamsLimit', {
          teams:
            plan.max_teams_owned === null || plan.max_teams_owned === undefined
              ? unlimitedLabel
              : String(plan.max_teams_owned),
          members:
            plan.max_team_members === null || plan.max_team_members === undefined
              ? unlimitedLabel
              : String(plan.max_team_members),
        }),
      )
    }
    if (plan.can_use_animated_cosmetics) {
      items.push(t('passes.features.animatedCosmetics'))
    }
    if (plan.can_upload_custom_cosmetics) {
      items.push(
        t('passes.features.customUploads', {
          count: plan.max_custom_cosmetics,
        }),
      )
    }
    if (plan.includes_catalog_cosmetics) {
      items.push(t('passes.features.catalogCosmetics'))
    }
    return items
  }

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-4 sm:p-6">
      {/* Kopfzeile mit aktivem Status */}
      <section className="msm-panel p-5 sm:p-6">
        <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2.5">
              <Award className="h-6 w-6 text-primary" aria-hidden="true" />
              <h1 className="font-headline text-2xl font-bold text-on-surface">
                {brandName}
              </h1>
              {currentPlan && (
                <Badge variant={currentPlan.is_default_free ? 'default' : 'success'}>
                  {currentPlan.name}
                </Badge>
              )}
              {overview.is_owner && <Badge variant="info">Owner</Badge>}
            </div>
            <p className="text-sm text-on-surface-variant">
              {t('passes.subtitle', { brand: brandName })}
            </p>
            {subscription && (
              <p className="text-xs text-on-surface-variant">
                {subscription.cancel_at_period_end && subscription.current_period_end
                  ? t('passes.subscription.endsAt', {
                      date: new Date(subscription.current_period_end).toLocaleDateString(locale),
                    })
                  : subscription.current_period_end
                    ? t('passes.subscription.renewsAt', {
                        date: new Date(subscription.current_period_end).toLocaleDateString(locale),
                      })
                    : t('passes.subscription.assignedUnlimited')}
              </p>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {subscription?.can_cancel && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={subBusy}
                onClick={() => void handleCancelSubscription()}
              >
                {t('passes.subscription.cancelButton')}
              </Button>
            )}
            {subscription?.can_reactivate && (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={subBusy}
                onClick={() => void handleReactivateSubscription()}
              >
                {t('passes.subscription.reactivateButton')}
              </Button>
            )}
            <Button
              type="button"
              variant="secondary"
              size="sm"
              className="gap-1.5"
              onClick={() => navigate('/profile?tab=collection')}
            >
              <Sparkles className="h-4 w-4 text-primary" aria-hidden="true" />
              <span>{t('passes.openCosmetics')}</span>
            </Button>
            {canManagePasses && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => navigate('/settings?tab=passes')}
              >
                {t('passes.openAdminSettings')}
              </Button>
            )}
          </div>
        </div>

        {/* Live-Kontingent-Übersicht (nur aktive Module) */}
        <div className="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4 border-t border-outline-variant/25 pt-5">
          {mods.ai !== false && (
            <div className="rounded-xl border border-outline-variant/30 bg-surface-container-low/70 p-3.5 space-y-2">
              <div className="flex items-center justify-between text-xs text-on-surface-variant">
                <span className="inline-flex items-center gap-1.5 font-medium text-on-surface">
                  <Crown className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                  {t('passes.usage.aiMonthly')}
                </span>
                <span className="tabular-nums">
                  {formatPassTokens(usage.ai_monthly_tokens_used, unlimitedLabel)} /{' '}
                  {formatPassTokens(usage.ai_monthly_tokens_limit, unlimitedLabel)}
                </span>
              </div>
              {usage.ai_monthly_tokens_limit ? (
                <ProgressBar
                  value={percentOf(usage.ai_monthly_tokens_used, usage.ai_monthly_tokens_limit)}
                  ariaLabel={t('passes.usage.aiMonthly')}
                />
              ) : null}
            </div>
          )}

          {mods.vault !== false && (
            <div className="rounded-xl border border-outline-variant/30 bg-surface-container-low/70 p-3.5 space-y-2">
              <div className="flex items-center justify-between text-xs text-on-surface-variant">
                <span className="inline-flex items-center gap-1.5 font-medium text-on-surface">
                  <HardDrive className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                  {t('passes.usage.vault')}
                </span>
                <span className="tabular-nums">
                  {formatPassBytes(usage.vault_used_bytes)} /{' '}
                  {usage.vault_quota_bytes !== null && usage.vault_quota_bytes !== undefined
                    ? formatPassBytes(usage.vault_quota_bytes)
                    : unlimitedLabel}
                </span>
              </div>
              {usage.vault_quota_bytes ? (
                <ProgressBar
                  value={percentOf(usage.vault_used_bytes, usage.vault_quota_bytes)}
                  ariaLabel={t('passes.usage.vault')}
                />
              ) : null}
            </div>
          )}

          {mods.server !== false && (
            <div className="rounded-xl border border-outline-variant/30 bg-surface-container-low/70 p-3.5 space-y-2">
              <div className="flex items-center justify-between text-xs text-on-surface-variant">
                <span className="inline-flex items-center gap-1.5 font-medium text-on-surface">
                  <Server className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                  {t('passes.usage.lifetimeServers')}
                </span>
                <span className="tabular-nums">
                  {usage.lifetime_servers_active} /{' '}
                  {usage.lifetime_servers_limit !== null &&
                  usage.lifetime_servers_limit !== undefined
                    ? usage.lifetime_servers_limit
                    : unlimitedLabel}
                </span>
              </div>
              {usage.lifetime_servers_limit ? (
                <ProgressBar
                  value={percentOf(usage.lifetime_servers_active, usage.lifetime_servers_limit)}
                  ariaLabel={t('passes.usage.lifetimeServers')}
                />
              ) : null}
            </div>
          )}

          <div className="rounded-xl border border-outline-variant/30 bg-surface-container-low/70 p-3.5 space-y-2">
            <div className="flex items-center justify-between text-xs text-on-surface-variant">
              <span className="inline-flex items-center gap-1.5 font-medium text-on-surface">
                <Users className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                {t('passes.usage.customCosmetics')}
              </span>
              <span className="tabular-nums">
                {usage.custom_cosmetics_count} / {usage.custom_cosmetics_limit}
              </span>
            </div>
            {usage.custom_cosmetics_limit > 0 ? (
              <ProgressBar
                value={percentOf(usage.custom_cosmetics_count, usage.custom_cosmetics_limit)}
                ariaLabel={t('passes.usage.customCosmetics')}
              />
            ) : null}
          </div>
        </div>
      </section>

      {/* Stufen-Vergleich */}
      <section className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="font-headline text-lg font-semibold text-on-surface">
              {t('passes.plansHeading', { brand: brandName })}
            </h2>
            <p className="text-xs text-on-surface-variant">{t('passes.plansSubheading')}</p>
          </div>
          {hasYearlyPrices && (
            <TabBar
              tabs={[
                { id: 'month', label: t('passes.interval.monthly') },
                { id: 'year', label: t('passes.interval.yearly') },
              ]}
              active={interval}
              onChange={(id) => setInterval(id as PassBillingInterval)}
              ariaLabel={t('passes.interval.label')}
            />
          )}
        </div>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
          {overview.plans.map((plan) => {
            const isCurrent = currentPlan?.id === plan.id
            const showYearly = interval === 'year' && plan.yearly_price_cents !== null && plan.yearly_price_cents !== undefined
            const displayPrice = showYearly
              ? Number(plan.yearly_price_cents ?? 0)
              : Number(plan.monthly_price_cents ?? 0)
            const features = buildPlanFeatures(plan)

            return (
              <article
                key={plan.id}
                className={`msm-card flex flex-col justify-between rounded-2xl border p-5 transition-colors ${
                  plan.is_featured
                    ? 'border-primary/60 bg-surface-container-low/90 shadow-lg'
                    : isCurrent
                      ? 'border-outline bg-surface-container-low/85'
                      : 'border-outline-variant/40 bg-surface-container-low/75'
                }`}
              >
                <div className="space-y-4">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <h3 className="font-headline text-lg font-bold text-on-surface">
                        {plan.name}
                      </h3>
                      {plan.tagline && (
                        <p className="mt-0.5 text-xs text-on-surface-variant">{plan.tagline}</p>
                      )}
                    </div>
                    <div className="flex flex-col items-end gap-1">
                      {plan.badge_label && (
                        <Badge variant={plan.is_featured ? 'success' : 'info'}>
                          {plan.badge_label}
                        </Badge>
                      )}
                      {isCurrent && (
                        <Badge variant="default">{t('passes.currentBadge')}</Badge>
                      )}
                    </div>
                  </div>

                  <div className="flex items-baseline gap-1.5">
                    <span className="font-headline text-2xl font-bold text-on-surface tabular-nums">
                      {displayPrice === 0
                        ? t('passes.freePrice')
                        : formatPassCurrency(displayPrice, plan.currency, locale)}
                    </span>
                    {displayPrice > 0 && (
                      <span className="text-xs text-on-surface-variant">
                        {showYearly ? t('passes.perYear') : t('passes.perMonth')}
                      </span>
                    )}
                  </div>

                  <ul className="space-y-2 border-t border-outline-variant/25 pt-3 text-xs text-on-surface">
                    {features.map((feat) => (
                      <li key={feat} className="flex items-start gap-2">
                        <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
                        <span>{feat}</span>
                      </li>
                    ))}
                  </ul>
                </div>

                <div className="mt-5 pt-3 border-t border-outline-variant/20">
                  {plan.is_default_free ? (
                    <div className="flex items-center gap-1.5 text-xs text-on-surface-variant">
                      <ShieldCheck className="h-4 w-4 text-primary" aria-hidden="true" />
                      <span>
                        {isCurrent ? t('passes.activeNow') : t('passes.includedByDefault')}
                      </span>
                    </div>
                  ) : (
                    <Button
                      type="button"
                      variant={plan.is_featured ? 'primary' : 'secondary'}
                      className="w-full"
                      disabled={isCurrent}
                      onClick={() => setCheckoutPlan(plan)}
                    >
                      {isCurrent
                        ? t('passes.activeNow')
                        : currentPlan && !currentPlan.is_default_free
                          ? t('passes.switchPlan')
                          : t('passes.choosePlan')}
                    </Button>
                  )}
                </div>
              </article>
            )
          })}
        </div>
      </section>

      {checkoutPlan && (
        <PassCheckoutDialog
          open={Boolean(checkoutPlan)}
          onOpenChange={(open) => {
            if (!open) setCheckoutPlan(null)
          }}
          brandName={brandName}
          plan={checkoutPlan}
          billingInterval={
            interval === 'year' && checkoutPlan.yearly_price_cents != null ? 'year' : 'month'
          }
          paymentMode={overview.payment_mode}
          billingDefaults={overview.billing_defaults}
          currentUsername={currentUser?.username}
          onCompleted={() => void loadOverview()}
        />
      )}
    </div>
  )
}

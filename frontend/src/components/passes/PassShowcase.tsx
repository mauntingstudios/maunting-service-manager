import { useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Bot,
  Check,
  ChevronDown,
  HardDrive,
  Server,
  ShieldCheck,
  Sparkles,
  Users,
} from 'lucide-react'
import { Badge, Button, Spinner, TabBar, Zustandsflaeche } from '@maunting/ui'
import {
  getPassPlanCapabilities,
  type PassBillingInterval,
  type PassPlanCapabilityItem,
  type PassPlanDto,
} from '@/api/passes'
import { SanitizedApiError } from '@/api/client'
import { still } from '@/lib/still'
import {
  formatPassCurrency,
  formatPassStorageMb,
  formatPassTokens,
} from '@/components/passes/passHelpers'

export function maxYearlySavingsPercent(plans: PassPlanDto[]): number {
  let best = 0
  for (const plan of plans) {
    const monthly = Number(plan.monthly_price_cents ?? 0)
    const yearly = Number(plan.yearly_price_cents ?? 0)
    if (monthly <= 0 || yearly <= 0) continue
    const fullYear = monthly * 12
    if (yearly >= fullYear) continue
    const pct = Math.round(((fullYear - yearly) / fullYear) * 100)
    if (pct > best) best = pct
  }
  return best
}

interface FeatureTopic {
  id: 'ai' | 'vault' | 'server' | 'teams' | 'cosmetics'
  label: string
  title: string
  description: string
  icon: typeof Bot
  metrics: (plan: PassPlanDto) => { primary: string; secondary?: string }
}

interface PassFeatureExplorerProps {
  brandName: string
  plans: PassPlanDto[]
  activeModules: Record<string, boolean>
}

export function PassFeatureExplorer({
  brandName,
  plans,
  activeModules,
}: PassFeatureExplorerProps) {
  const { t } = useTranslation()
  const baseId = useId()
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([])
  const unlimitedLabel = t('passes.unlimited')
  const includedLabel = t('passes.details.included')
  const notIncludedLabel = t('passes.details.notIncluded')

  const topics: FeatureTopic[] = [
    ...(activeModules.ai !== false
      ? [
          {
            id: 'ai' as const,
            label: t('passes.storefront.explorer.ai.tab'),
            title: t('passes.storefront.explorer.ai.title'),
            description: t('passes.storefront.explorer.ai.description'),
            icon: Bot,
            metrics: (plan: PassPlanDto) => ({
              primary: formatPassTokens(plan.ai_monthly_token_limit, unlimitedLabel),
              secondary: `${formatPassStorageMb(plan.ai_max_attachment_storage_mb, unlimitedLabel)} ${t('passes.storefront.explorer.ai.mediaSuffix')}`,
            }),
          },
        ]
      : []),
    ...(activeModules.vault !== false
      ? [
          {
            id: 'vault' as const,
            label: t('passes.storefront.explorer.vault.tab'),
            title: t('passes.storefront.explorer.vault.title'),
            description: t('passes.storefront.explorer.vault.description'),
            icon: HardDrive,
            metrics: (plan: PassPlanDto) => ({
              primary: formatPassStorageMb(plan.vault_quota_mb, unlimitedLabel, t('passes.locked')),
              secondary: t('passes.storefront.explorer.vault.encrypted'),
            }),
          },
        ]
      : []),
    ...(activeModules.server !== false
      ? [
          {
            id: 'server' as const,
            label: t('passes.storefront.explorer.server.tab'),
            title: t('passes.storefront.explorer.server.title'),
            description: t('passes.storefront.explorer.server.description'),
            icon: Server,
            metrics: (plan: PassPlanDto) => {
              const backups =
                plan.max_backups_per_server === null ||
                plan.max_backups_per_server === undefined
                  ? unlimitedLabel
                  : `${plan.max_backups_per_server} ${t('passes.storefront.explorer.server.backupsWord')}`
              const lifetime =
                plan.max_active_lifetime_servers === null ||
                plan.max_active_lifetime_servers === undefined
                  ? unlimitedLabel
                  : `${plan.max_active_lifetime_servers} Lifetime`
              return { primary: backups, secondary: lifetime }
            },
          },
        ]
      : []),
    ...(activeModules.teams !== false
      ? [
          {
            id: 'teams' as const,
            label: t('passes.storefront.explorer.teams.tab'),
            title: t('passes.storefront.explorer.teams.title'),
            description: t('passes.storefront.explorer.teams.description'),
            icon: Users,
            metrics: (plan: PassPlanDto) => ({
              primary:
                plan.max_teams_owned === null || plan.max_teams_owned === undefined
                  ? unlimitedLabel
                  : `${plan.max_teams_owned} Teams`,
              secondary:
                plan.max_team_members === null || plan.max_team_members === undefined
                  ? unlimitedLabel
                  : `${t('passes.storefront.explorer.teams.upTo')} ${plan.max_team_members}`,
            }),
          },
        ]
      : []),
    {
      id: 'cosmetics' as const,
      label: t('passes.storefront.explorer.cosmetics.tab'),
      title: t('passes.storefront.explorer.cosmetics.title'),
      description: t('passes.storefront.explorer.cosmetics.description'),
      icon: Sparkles,
      metrics: (plan: PassPlanDto) => ({
        primary: plan.can_upload_custom_cosmetics
          ? plan.max_custom_cosmetics === 0
            ? unlimitedLabel
            : `${plan.max_custom_cosmetics} Uploads`
          : plan.can_use_animated_cosmetics
            ? includedLabel
            : notIncludedLabel,
        secondary: plan.includes_catalog_cosmetics
          ? t('passes.storefront.explorer.cosmetics.catalog')
          : undefined,
      }),
    },
  ]

  const [selectedTopicId, setSelectedTopicId] = useState<string>(topics[0]?.id ?? 'cosmetics')
  const activeIndex = Math.max(
    0,
    topics.findIndex((item) => item.id === selectedTopicId),
  )

  const handleKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (topics.length <= 1) return
    let nextIndex = -1
    if (event.key === 'ArrowRight' || event.key === 'ArrowDown') {
      nextIndex = (index + 1) % topics.length
    } else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') {
      nextIndex = (index - 1 + topics.length) % topics.length
    } else if (event.key === 'Home') {
      nextIndex = 0
    } else if (event.key === 'End') {
      nextIndex = topics.length - 1
    }
    if (nextIndex >= 0) {
      event.preventDefault()
      setSelectedTopicId(topics[nextIndex].id)
      tabRefs.current[nextIndex]?.focus()
    }
  }

  return (
    <section
      aria-label={t('passes.storefront.explorer.tablistLabel', { brand: brandName })}
      className="space-y-6"
    >
      <div className="flex justify-center">
        <div
          role="tablist"
          aria-label={t('passes.storefront.explorer.tablistLabel', { brand: brandName })}
          className="flex max-w-full flex-nowrap gap-1 overflow-x-auto border-b border-outline-variant/25"
        >
          {topics.map((topic, index) => {
            const Icon = topic.icon
            const selected = index === activeIndex
            const tabId = `${baseId}-tab-${topic.id}`
            return (
              <button
                key={topic.id}
                ref={(el) => {
                  tabRefs.current[index] = el
                }}
                id={tabId}
                type="button"
                role="tab"
                aria-selected={selected}
                tabIndex={selected ? 0 : -1}
                onKeyDown={(e) => handleKeyDown(e, index)}
                onClick={() => setSelectedTopicId(topic.id)}
                className={`msm-pass-explorer-tab flex shrink-0 items-center gap-2 px-4 py-3 text-sm transition-colors ${
                  selected ? 'text-on-surface' : 'text-on-surface-variant hover:text-on-surface'
                }`}
              >
                <Icon className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
                <span className="whitespace-nowrap">{topic.label}</span>
              </button>
            )
          })}
        </div>
      </div>

      {topics.map((topic, index) => {
        const Icon = topic.icon
        const selected = index === activeIndex
        const tabId = `${baseId}-tab-${topic.id}`
        return (
          <div
            key={topic.id}
            role="tabpanel"
            aria-labelledby={tabId}
            hidden={!selected}
            tabIndex={selected ? 0 : undefined}
          >
            <div className="space-y-5 rounded-2xl border border-outline-variant/30 bg-surface-container-low/70 p-6">
              <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <div className="flex items-start gap-3">
                  <div className="rounded-xl border border-primary/25 bg-primary/10 p-2.5">
                    <Icon className="h-5 w-5 text-primary" aria-hidden="true" />
                  </div>
                  <div className="space-y-1">
                    <h3 className="font-headline text-lg font-bold text-on-surface">
                      {topic.title}
                    </h3>
                    <p className="max-w-2xl text-sm text-on-surface-variant">{topic.description}</p>
                  </div>
                </div>
              </div>

              {plans.length > 0 && (
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                  {plans.map((plan) => {
                    const metric = topic.metrics(plan)
                    return (
                      <div
                        key={plan.id}
                        className={`rounded-xl border p-4 ${
                          plan.is_featured
                            ? 'border-primary/45 border-t-2 border-t-primary bg-primary/5'
                            : 'border-outline-variant/25 bg-surface-container/40'
                        }`}
                      >
                        <p className="text-xs font-medium text-on-surface-variant">{plan.name}</p>
                        <p className="mt-1.5 font-headline text-lg font-bold text-on-surface tabular-nums">
                          {metric.primary}
                        </p>
                        {metric.secondary && (
                          <p className="mt-0.5 text-label-sm text-on-surface-variant tabular-nums">
                            {metric.secondary}
                          </p>
                        )}
                      </div>
                    )
                  })}
                </div>
              )}
            </div>
          </div>
        )
      })}
    </section>
  )
}

/** Laedt die Rechte einer Stufe erst beim Aufklappen nach. */
function PlanCapabilities({ plan }: { plan: PassPlanDto }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [loading, setLoading] = useState(false)
  const [loaded, setLoaded] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [permissions, setPermissions] = useState<PassPlanCapabilityItem[]>([])

  if (!plan.has_linked_roles) return null

  const load = () => {
    if (loading) return
    setLoading(true)
    setError(null)
    getPassPlanCapabilities(plan.id)
      .then((res) => {
        setPermissions(res.permissions)
        setLoaded(true)
      })
      .catch((err: unknown) => {
        still(err, 'PassPlanCapabilities.load')
        setError(
          err instanceof SanitizedApiError
            ? err.message
            : t('passes.capabilities.loadFailed'),
        )
      })
      .finally(() => setLoading(false))
  }

  const handleToggle = () => {
    const next = !open
    setOpen(next)
    if (next && !loaded) load()
  }

  return (
    <div className="space-y-2 pb-4">
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className="w-full justify-center gap-1.5"
        aria-expanded={open}
        onClick={handleToggle}
      >
        <span>{open ? t('passes.capabilities.hide') : t('passes.capabilities.toggle')}</span>
        <ChevronDown
          className={`h-3.5 w-3.5 transition-transform ${open ? 'rotate-180' : ''}`}
          aria-hidden="true"
        />
      </Button>
      {open && (
        <div
          role="region"
          aria-label={t('passes.capabilities.toggle')}
          className="rounded-xl border border-outline-variant/25 bg-surface-container/40 p-3"
        >
          {loading ? (
            <div className="flex items-center justify-center py-2">
              <Spinner size="sm" />
            </div>
          ) : error ? (
            <div className="space-y-2 text-center">
              <p className="text-xs text-status-destructive">{error}</p>
              <Button type="button" variant="ghost" size="sm" onClick={load}>
                {t('passes.capabilities.retry')}
              </Button>
            </div>
          ) : permissions.length === 0 ? (
            <p className="text-center text-xs text-on-surface-variant">
              {t('passes.capabilities.empty')}
            </p>
          ) : (
            <ul className="space-y-1.5 text-xs text-on-surface">
              {permissions.map((item) => (
                <li key={item.key} className="flex items-start gap-2">
                  <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
                  <span>{item.label}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}

interface PlanHighlight {
  value: string
  label: string
}

interface ComparisonRow {
  key: string
  label: string
  render: (plan: PassPlanDto) => { text: string; isCheck?: boolean }
}

interface PassPricingSectionProps {
  id?: string
  brandName: string
  plans: PassPlanDto[]
  currentPlan: PassPlanDto | null
  activeModules: Record<string, boolean>
  interval: PassBillingInterval
  onIntervalChange: (interval: PassBillingInterval) => void
  onSelectPlan: (plan: PassPlanDto) => void
  showHeading?: boolean
}

export function PassPricingSection({
  id,
  brandName,
  plans,
  currentPlan,
  activeModules,
  interval,
  onIntervalChange,
  onSelectPlan,
  showHeading = true,
}: PassPricingSectionProps) {
  const { t, i18n } = useTranslation()
  const locale = i18n.language || 'de-DE'
  const unlimitedLabel = t('passes.unlimited')
  const notIncludedLabel = t('passes.details.notIncluded')
  const includedLabel = t('passes.details.included')

  const hasYearlyPrices = plans.some((p) => (p.yearly_price_cents ?? 0) > 0)
  const savingsPercent = hasYearlyPrices ? maxYearlySavingsPercent(plans) : 0

  const buildCardHighlights = (plan: PassPlanDto): PlanHighlight[] => {
    const items: PlanHighlight[] = []
    if (activeModules.ai !== false) {
      items.push({
        value: formatPassTokens(plan.ai_monthly_token_limit, unlimitedLabel),
        label: t('passes.highlights.aiTokensLabel'),
      })
      if (!plan.ai_router_only) {
        items.push({
          value: t('passes.highlights.aiAllModelsValue'),
          label: t('passes.highlights.aiAllModelsLabel'),
        })
      }
      if (plan.ai_max_attachment_storage_mb !== 0) {
        items.push({
          value: formatPassStorageMb(plan.ai_max_attachment_storage_mb, unlimitedLabel),
          label: t('passes.highlights.aiAttachmentsLabel'),
        })
      }
    }
    if (activeModules.vault !== false && plan.vault_quota_mb !== 0) {
      items.push({
        value: formatPassStorageMb(plan.vault_quota_mb, unlimitedLabel, t('passes.locked')),
        label: t('passes.highlights.vaultLabel'),
      })
    }
    if (activeModules.server !== false) {
      const backupCount =
        plan.max_backups_per_server === null || plan.max_backups_per_server === undefined
          ? unlimitedLabel
          : String(plan.max_backups_per_server)
      items.push({
        value: backupCount,
        label: plan.auto_backups_enabled
          ? t('passes.highlights.backupsAutoLabel')
          : t('passes.highlights.backupsLabel'),
      })
      if (plan.max_active_lifetime_servers === 1) {
        items.push({
          value: '1',
          label: t('passes.highlights.lifetimeOneLabel'),
        })
      } else {
        const lifetimeCount =
          plan.max_active_lifetime_servers === null ||
          plan.max_active_lifetime_servers === undefined
            ? unlimitedLabel
            : String(plan.max_active_lifetime_servers)
        items.push({
          value: lifetimeCount,
          label: t('passes.highlights.lifetimeManyLabel'),
        })
      }
    }
    if (plan.can_upload_custom_cosmetics) {
      items.push({
        value:
          plan.max_custom_cosmetics === 0 ? unlimitedLabel : String(plan.max_custom_cosmetics),
        label: t('passes.highlights.customUploadsLabel'),
      })
    } else if (plan.can_use_animated_cosmetics && plan.includes_catalog_cosmetics) {
      items.push({
        value: t('passes.highlights.cosmeticsAnimatedValue'),
        label: t('passes.highlights.cosmeticsCatalogLabel'),
      })
    } else if (plan.can_use_animated_cosmetics) {
      items.push({
        value: t('passes.highlights.cosmeticsAnimatedValue'),
        label: t('passes.highlights.cosmeticsFramesLabel'),
      })
    } else if (plan.includes_catalog_cosmetics) {
      items.push({
        value: t('passes.highlights.cosmeticsCatalogValue'),
        label: t('passes.highlights.cosmeticsCatalogOnlyLabel'),
      })
    }
    return items
  }

  const comparisonRows: ComparisonRow[] = [
    ...(activeModules.ai !== false
      ? [
          {
            key: 'aiMonthly',
            label: t('passes.details.rows.aiMonthly'),
            render: (p: PassPlanDto) => ({
              text: formatPassTokens(p.ai_monthly_token_limit, unlimitedLabel),
            }),
          },
          {
            key: 'aiDaily',
            label: t('passes.details.rows.aiDaily'),
            render: (p: PassPlanDto) => ({
              text: formatPassTokens(p.ai_daily_token_limit, unlimitedLabel),
            }),
          },
          {
            key: 'aiModels',
            label: t('passes.details.rows.aiModels'),
            render: (p: PassPlanDto) => ({
              text: p.ai_router_only
                ? t('passes.details.routerOnly')
                : t('passes.highlights.aiAllModels'),
            }),
          },
          {
            key: 'aiAttachments',
            label: t('passes.details.rows.aiAttachments'),
            render: (p: PassPlanDto) => ({
              text: formatPassStorageMb(
                p.ai_max_attachment_storage_mb,
                unlimitedLabel,
                notIncludedLabel,
              ),
            }),
          },
          {
            key: 'aiProjects',
            label: t('passes.details.rows.aiProjects'),
            render: (p: PassPlanDto) => {
              const count =
                p.ai_max_projects === null || p.ai_max_projects === undefined || p.ai_max_projects === 0
                  ? unlimitedLabel
                  : String(p.ai_max_projects)
              const storage = formatPassStorageMb(
                p.ai_project_storage_mb === 0 ? null : p.ai_project_storage_mb,
                unlimitedLabel,
              )
              return { text: `${count} · ${storage}` }
            },
          },
          {
            key: 'aiMemory',
            label: t('passes.details.rows.aiMemory'),
            render: (p: PassPlanDto) => ({
              text:
                p.ai_max_memory_entries === null || p.ai_max_memory_entries === undefined
                  ? unlimitedLabel
                  : String(p.ai_max_memory_entries),
            }),
          },
        ]
      : []),
    ...(activeModules.vault !== false
      ? [
          {
            key: 'vault',
            label: t('passes.details.rows.vault'),
            render: (p: PassPlanDto) => ({
              text: formatPassStorageMb(p.vault_quota_mb, unlimitedLabel, notIncludedLabel),
            }),
          },
        ]
      : []),
    ...(activeModules.server !== false
      ? [
          {
            key: 'backupsPerServer',
            label: t('passes.details.rows.backupsPerServer'),
            render: (p: PassPlanDto) => ({
              text:
                p.max_backups_per_server === null || p.max_backups_per_server === undefined
                  ? unlimitedLabel
                  : String(p.max_backups_per_server),
            }),
          },
          {
            key: 'autoBackups',
            label: t('passes.details.rows.autoBackups'),
            render: (p: PassPlanDto) => ({
              text: p.auto_backups_enabled ? includedLabel : notIncludedLabel,
              isCheck: p.auto_backups_enabled,
            }),
          },
          {
            key: 'lifetimeServers',
            label: t('passes.details.rows.lifetimeServers'),
            render: (p: PassPlanDto) => ({
              text:
                p.max_active_lifetime_servers === null ||
                p.max_active_lifetime_servers === undefined
                  ? unlimitedLabel
                  : String(p.max_active_lifetime_servers),
            }),
          },
        ]
      : []),
    ...(activeModules.teams !== false
      ? [
          {
            key: 'teams',
            label: t('passes.details.rows.teams'),
            render: (p: PassPlanDto) => {
              const teams =
                p.max_teams_owned === null || p.max_teams_owned === undefined
                  ? unlimitedLabel
                  : String(p.max_teams_owned)
              const members =
                p.max_team_members === null || p.max_team_members === undefined
                  ? unlimitedLabel
                  : String(p.max_team_members)
              return { text: `${teams} / ${members}` }
            },
          },
        ]
      : []),
    {
      key: 'cosmeticsAnimated',
      label: t('passes.details.rows.cosmeticsAnimated'),
      render: (p: PassPlanDto) => ({
        text: p.can_use_animated_cosmetics ? includedLabel : notIncludedLabel,
        isCheck: p.can_use_animated_cosmetics,
      }),
    },
    {
      key: 'cosmeticsCustom',
      label: t('passes.details.rows.cosmeticsCustom'),
      render: (p: PassPlanDto) => {
        if (!p.can_upload_custom_cosmetics) return { text: notIncludedLabel }
        return {
          text: p.max_custom_cosmetics === 0 ? unlimitedLabel : String(p.max_custom_cosmetics),
        }
      },
    },
    {
      key: 'cosmeticsCatalog',
      label: t('passes.details.rows.cosmeticsCatalog'),
      render: (p: PassPlanDto) => ({
        text: p.includes_catalog_cosmetics ? includedLabel : notIncludedLabel,
        isCheck: p.includes_catalog_cosmetics,
      }),
    },
    {
      key: 'profileBadge',
      label: t('passes.details.rows.profileBadge'),
      render: (p: PassPlanDto) => ({ text: p.profile_badge_text || notIncludedLabel }),
    },
  ]

  if (plans.length === 0) {
    return (
      <Zustandsflaeche
        art="leer"
        titel={t('passes.emptyTitle')}
        text={t('passes.emptyHint')}
      />
    )
  }

  return (
    <section
      id={id}
      aria-label={t('passes.plansHeading', { brand: brandName })}
      className="space-y-6"
    >
      {(showHeading || hasYearlyPrices) && (
        <div className="flex flex-col items-center gap-3 text-center">
          {showHeading && (
            <div className="space-y-1">
              <h2 className="font-headline text-2xl font-bold text-on-surface sm:text-3xl">
                {t('passes.storefront.plansTitle')}
              </h2>
              <p className="text-sm text-on-surface-variant">{t('passes.plansSubheading')}</p>
            </div>
          )}
          {hasYearlyPrices && (
            <div className="flex flex-wrap items-center justify-center gap-2.5">
              <TabBar
                tabs={[
                  { id: 'month', label: t('passes.interval.monthly') },
                  { id: 'year', label: t('passes.interval.yearly') },
                ]}
                active={interval}
                onChange={(val) => onIntervalChange(val as PassBillingInterval)}
                ariaLabel={t('passes.interval.label')}
              />
              {savingsPercent >= 1 && (
                <Badge variant="success">
                  {t('passes.interval.saveUpTo', { percent: savingsPercent })}
                </Badge>
              )}
            </div>
          )}
        </div>
      )}

      <div className="msm-pass-grid pt-2">
        {plans.map((plan) => {
          const isCurrent = currentPlan?.id === plan.id
          const showYearly =
            interval === 'year' &&
            plan.yearly_price_cents !== null &&
            plan.yearly_price_cents !== undefined
          const displayPrice = showYearly
            ? Number(plan.yearly_price_cents ?? 0)
            : Number(plan.monthly_price_cents ?? 0)
          const highlights = buildCardHighlights(plan)
          const floatingBadge = plan.is_featured ? plan.badge_label : null
          const inlineBadge =
            !plan.is_featured && plan.badge_label
              ? plan.badge_label
              : isCurrent
                ? t('passes.currentBadge')
                : null

          return (
            <article
              key={plan.id}
              className={`msm-pass-card relative rounded-2xl border p-6 transition-colors ${
                plan.is_featured
                  ? 'msm-pass-card-featured'
                  : isCurrent
                    ? 'border-outline bg-surface-container-low/85'
                    : 'border-outline-variant/35 bg-surface-container-low/65'
              }`}
            >
              <header className="space-y-1 pb-4">
                {floatingBadge && (
                  <span className="absolute -top-3 left-1/2 -translate-x-1/2 rounded-full border border-primary/40 bg-primary px-3 py-0.5 text-label-sm font-semibold text-on-primary shadow-sm">
                    {floatingBadge}
                  </span>
                )}
                <div className="flex items-center justify-between gap-2">
                  <h3 className="font-headline text-lg font-bold text-on-surface">{plan.name}</h3>
                  {inlineBadge && (
                    <Badge variant={isCurrent ? 'default' : 'info'}>{inlineBadge}</Badge>
                  )}
                </div>
                {plan.tagline && (
                  <p className="text-xs text-on-surface-variant">{plan.tagline}</p>
                )}
              </header>

              <div className="space-y-4 border-b border-outline-variant/20 pb-5">
                <div>
                  <div className="flex items-baseline gap-1.5">
                    <span className="font-headline text-4xl font-bold tracking-tight text-on-surface tabular-nums">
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
                  {showYearly && displayPrice > 0 && (
                    <p className="mt-1 text-xs text-on-surface-variant tabular-nums">
                      {t('passes.perMonthEquivalent', {
                        price: formatPassCurrency(
                          Math.round(displayPrice / 12),
                          plan.currency,
                          locale,
                        ),
                      })}
                    </p>
                  )}
                </div>

                {plan.is_default_free ? (
                  <div className="flex min-h-10 items-center justify-center gap-1.5 rounded-xl border border-outline-variant/30 bg-surface-container/40 px-3 text-xs font-medium text-on-surface-variant">
                    <ShieldCheck className="h-4 w-4 text-primary" aria-hidden="true" />
                    <span>
                      {isCurrent ? t('passes.activeNow') : t('passes.includedByDefault')}
                    </span>
                  </div>
                ) : (
                  <Button
                    type="button"
                    variant={plan.is_featured && !isCurrent ? 'primary' : 'secondary'}
                    className="w-full"
                    disabled={isCurrent}
                    onClick={() => onSelectPlan(plan)}
                  >
                    {isCurrent
                      ? t('passes.activeNow')
                      : currentPlan && !currentPlan.is_default_free
                        ? t('passes.switchPlan')
                        : t('passes.choosePlan')}
                  </Button>
                )}
              </div>

              <ul className="space-y-2.5 py-5 text-sm">
                {highlights.map((item) => (
                  <li key={`${item.value}-${item.label}`} className="flex items-start gap-2.5">
                    <Check className="mt-1 h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
                    <span>
                      <strong className="font-semibold text-on-surface tabular-nums">
                        {item.value}
                      </strong>{' '}
                      <span className="text-on-surface-variant">{item.label}</span>
                    </span>
                  </li>
                ))}
              </ul>

              <PlanCapabilities plan={plan} />

              <footer className="flex min-h-[1.25rem] items-center justify-between gap-2 pt-1 text-xs text-on-surface-variant">
                {plan.profile_badge_text ? (
                  <Badge variant="default">{plan.profile_badge_text}</Badge>
                ) : (
                  <span />
                )}
              </footer>
            </article>
          )
        })}
      </div>

      <p className="text-center text-xs text-on-surface-variant">{t('passes.reassurance')}</p>

      <details className="msm-pass-details border-t border-outline-variant/25 pt-4">
        <summary className="justify-center text-sm font-medium text-on-surface-variant hover:text-on-surface">
          <ChevronDown
            className="msm-pass-details-chevron h-4 w-4 text-primary"
            aria-hidden="true"
          />
          <span>{t('passes.details.compareSummary')}</span>
        </summary>

        <div className="mt-5 overflow-x-auto rounded-2xl border border-outline-variant/30 bg-surface-container-low/60 p-4">
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-outline-variant/30 text-on-surface-variant">
                <th scope="col" className="py-2.5 pr-4 font-medium">
                  {t('passes.details.metricColumn')}
                </th>
                {plans.map((plan) => (
                  <th
                    key={plan.id}
                    scope="col"
                    className="px-3 py-2.5 font-semibold text-on-surface"
                  >
                    {plan.name}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-outline-variant/20">
              {comparisonRows.map((row) => (
                <tr key={row.key}>
                  <th scope="row" className="py-2.5 pr-4 font-normal text-on-surface-variant">
                    {row.label}
                  </th>
                  {plans.map((plan) => {
                    const cell = row.render(plan)
                    return (
                      <td key={plan.id} className="px-3 py-2.5 text-on-surface tabular-nums">
                        {cell.isCheck ? (
                          <span className="inline-flex items-center">
                            <Check className="h-4 w-4 text-primary" aria-hidden="true" />
                            <span className="sr-only">{cell.text}</span>
                          </span>
                        ) : (
                          cell.text
                        )}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  )
}

interface PassFaqSectionProps {
  brandName: string
}

export function PassFaqSection({ brandName }: PassFaqSectionProps) {
  const { t } = useTranslation()
  const faqKeys = ['scope', 'downgrade', 'lifetime', 'gift', 'roles', 'customCosmetics'] as const

  return (
    <section
      aria-label={t('passes.storefront.faq.heading', { brand: brandName })}
      className="space-y-6"
    >
      <div className="space-y-1 text-center">
        <h2 className="font-headline text-2xl font-bold text-on-surface">
          {t('passes.storefront.faq.heading', { brand: brandName })}
        </h2>
        <p className="text-sm text-on-surface-variant">
          {t('passes.storefront.faq.subheading')}
        </p>
      </div>

      <div className="grid grid-cols-1 gap-x-8 md:grid-cols-2">
        {faqKeys.map((key) => (
          <details key={key} className="msm-pass-faq-item">
            <summary className="text-sm font-semibold text-on-surface">
              <ChevronDown
                className="msm-pass-details-chevron h-4 w-4 text-primary"
                aria-hidden="true"
              />
              <span>{t(`passes.storefront.faq.items.${key}.q`, { brand: brandName })}</span>
            </summary>
            <p className="mt-2.5 pl-6 text-sm leading-relaxed text-on-surface-variant">
              {t(`passes.storefront.faq.items.${key}.a`, { brand: brandName })}
            </p>
          </details>
        ))}
      </div>
    </section>
  )
}

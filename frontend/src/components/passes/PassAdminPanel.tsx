import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Award,
  Pencil,
  Plus,
  RotateCcw,
  Sparkles,
  Trash2,
  UserMinus,
  UserPlus,
  Users,
} from 'lucide-react'
import { Badge, Button, Spinner, TabBar, Zustandsflaeche } from '@maunting/ui'
import {
  deletePassPlanAdmin,
  listPassSubscribersAdmin,
  MAX_PASS_PLANS,
  resetDefaultPassPlansAdmin,
  type PassAdminSubscriberEntry,
  type PassPlanDto,
} from '@/api/passes'
import { SanitizedApiError } from '@/api/client'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'
import {
  AssignPlanDialog,
  PlanFormDialog,
  RevokePlanDialog,
} from './PassAdminDialogs'
import { PassCosmeticsTab } from './PassCosmeticsTab'
import { PassPlanIcon } from './PassPlanIcon'
import {
  formatPassCurrency,
  formatPassStorageMb,
  formatPassTokens,
} from './passHelpers'

export interface PassAdminPanelProps {
  plans: PassPlanDto[]
  onOpenShopCosmetics?: () => void
  onRefresh: () => Promise<void> | void
}

type AdminSubTab = 'plans' | 'subscribers' | 'cosmetics'

export function PassAdminPanel({
  plans,
  onOpenShopCosmetics,
  onRefresh,
}: PassAdminPanelProps) {
  const { t, i18n } = useTranslation()
  const locale = i18n.language || 'de-DE'
  const unlimitedLabel = t('passes.unlimited')

  const [tab, setTab] = useState<AdminSubTab>('plans')
  const [editingPlan, setEditingPlan] = useState<PassPlanDto | null | undefined>(undefined)
  const [assignOpen, setAssignOpen] = useState(false)
  const [revokeTarget, setRevokeTarget] = useState<PassAdminSubscriberEntry | null>(null)
  const [subscribers, setSubscribers] = useState<PassAdminSubscriberEntry[]>([])
  const [subsLoading, setSubsLoading] = useState(false)
  const [resetting, setResetting] = useState(false)
  const atPlanLimit = plans.length >= MAX_PASS_PLANS

  const loadSubscribers = useCallback(async () => {
    setSubsLoading(true)
    try {
      const rows = await listPassSubscribersAdmin()
      setSubscribers(rows)
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setSubsLoading(false)
    }
  }, [t])

  useEffect(() => {
    if (tab === 'subscribers') {
      void loadSubscribers()
    }
  }, [tab, loadSubscribers])

  const handleDeletePlan = async (plan: PassPlanDto) => {
    const ok = await confirm({
      title: t('passes.admin.deletePlanTitle'),
      message: t('passes.admin.deletePlanMessage', { name: plan.name }),
      confirmText: t('common.delete'),
      danger: true,
    })
    if (!ok) return
    try {
      await deletePassPlanAdmin(plan.id)
      toast.success(t('passes.admin.planDeleted'))
      await onRefresh()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('common.deleteFailed'))
    }
  }

  const handleResetDefaults = async () => {
    setResetting(true)
    try {
      await resetDefaultPassPlansAdmin()
      toast.success(t('passes.admin.defaultsRestored'))
      await onRefresh()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('common.saveFailed'))
    } finally {
      setResetting(false)
    }
  }

  return (
    <div className="space-y-5">
      <TabBar
        tabs={[
          { id: 'plans', label: t('passes.admin.tabs.plans'), icon: Award },
          { id: 'subscribers', label: t('passes.admin.tabs.subscribers'), icon: Users },
          { id: 'cosmetics', label: t('passes.admin.tabs.cosmetics'), icon: Sparkles },
        ]}
        active={tab}
        onChange={(id) => setTab(id as AdminSubTab)}
        ariaLabel={t('passes.admin.heading')}
      />

      {tab === 'plans' && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="space-y-1">
              <p className="text-xs text-on-surface-variant">{t('passes.admin.plansHint')}</p>
              {atPlanLimit && (
                <p role="status" className="text-xs font-medium text-status-warning">
                  {t('passes.admin.planLimitReached', { max: MAX_PASS_PLANS })}
                </p>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                size="sm"
                variant="ghost"
                disabled={resetting}
                className="gap-1.5"
                onClick={() => void handleResetDefaults()}
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{t('passes.admin.restoreDefaults')}</span>
              </Button>
              <Button
                type="button"
                size="sm"
                variant="primary"
                className="gap-1.5"
                disabled={atPlanLimit}
                onClick={() => setEditingPlan(null)}
              >
                <Plus className="h-4 w-4" aria-hidden="true" />
                <span>{t('passes.admin.newPlan')}</span>
              </Button>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            {plans.map((plan) => (
              <div
                key={plan.id}
                className="msm-card flex flex-col justify-between rounded-2xl border border-outline-variant/40 bg-surface-container-low/80 p-4 space-y-3"
              >
                <div className="space-y-2">
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex items-start gap-2.5 min-w-0">
                      <PassPlanIcon
                        iconUrl={plan.icon_url}
                        planSlug={plan.slug}
                        planName={plan.name}
                        size="md"
                        className="mt-0.5"
                        iconClassName="text-primary"
                        decorative
                      />
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="font-headline text-base font-bold text-on-surface">
                            {plan.name}
                          </h3>
                          {plan.is_default_free && (
                            <Badge variant="info">{t('passes.admin.defaultFreeBadge')}</Badge>
                          )}
                          {plan.is_featured && (
                            <Badge variant="success">{t('passes.admin.featuredBadge')}</Badge>
                          )}
                          {!plan.active && (
                            <Badge variant="warning">{t('settings.shop.inaktiv')}</Badge>
                          )}
                        </div>
                        {plan.tagline && (
                          <p className="mt-0.5 text-xs text-on-surface-variant">{plan.tagline}</p>
                        )}
                      </div>
                    </div>
                    <div className="text-right text-xs tabular-nums">
                      <div className="font-semibold text-on-surface">
                        {plan.monthly_price_cents === 0
                          ? t('passes.freePrice')
                          : `${formatPassCurrency(plan.monthly_price_cents, plan.currency, locale)} ${t('passes.perMonth')}`}
                      </div>
                      {plan.yearly_price_cents != null && (
                        <div className="text-on-surface-variant">
                          {formatPassCurrency(plan.yearly_price_cents, plan.currency, locale)}{' '}
                          {t('passes.perYear')}
                        </div>
                      )}
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-2 rounded-xl border border-outline-variant/25 bg-surface-container/60 p-2.5 text-xs text-on-surface-variant">
                    <span>
                      {t('passes.admin.summaryAi', {
                        value: formatPassTokens(plan.ai_monthly_token_limit, unlimitedLabel, locale),
                      })}
                    </span>
                    <span>
                      {t('passes.admin.summaryVault', {
                        value: formatPassStorageMb(plan.vault_quota_mb, unlimitedLabel),
                      })}
                    </span>
                    <span>
                      {t('passes.admin.summaryBackups', {
                        value:
                          plan.max_backups_per_server === null ||
                          plan.max_backups_per_server === undefined
                            ? unlimitedLabel
                            : String(plan.max_backups_per_server),
                      })}
                    </span>
                    <span>
                      {t('passes.admin.summaryLifetime', {
                        value:
                          plan.max_active_lifetime_servers === null ||
                          plan.max_active_lifetime_servers === undefined
                            ? unlimitedLabel
                            : String(plan.max_active_lifetime_servers),
                      })}
                    </span>
                  </div>
                </div>

                <div className="flex items-center justify-between border-t border-outline-variant/20 pt-2.5">
                  <span className="text-xs text-on-surface-variant">
                    {t('passes.admin.subscriberCount', { count: plan.subscriber_count })}
                  </span>
                  <div className="flex items-center gap-1.5">
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      className="gap-1"
                      onClick={() => setEditingPlan(plan)}
                    >
                      <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>{t('common.edit')}</span>
                    </Button>
                    {!plan.is_default_free && (
                      <Button
                        type="button"
                        size="icon"
                        variant="ghost"
                        aria-label={t('common.delete')}
                        className="text-status-destructive hover:bg-status-destructive/10"
                        onClick={() => void handleDeletePlan(plan)}
                      >
                        <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                      </Button>
                    )}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {tab === 'subscribers' && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-xs text-on-surface-variant">{t('passes.admin.subscribersHint')}</p>
            <Button
              type="button"
              size="sm"
              variant="primary"
              className="gap-1.5"
              onClick={() => setAssignOpen(true)}
            >
              <UserPlus className="h-4 w-4" aria-hidden="true" />
              <span>{t('passes.admin.assignButton')}</span>
            </Button>
          </div>

          {subsLoading ? (
            <div className="flex min-h-[8rem] items-center justify-center">
              <Spinner size="md" className="text-primary" />
            </div>
          ) : subscribers.length === 0 ? (
            <Zustandsflaeche
              art="leer"
              titel={t('passes.admin.subscribersEmptyTitle')}
              text={t('passes.admin.subscribersEmptyText')}
            />
          ) : (
            <div className="space-y-2">
              {subscribers.map((sub) => (
                <div
                  key={sub.subscription_id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-outline-variant/35 bg-surface-container-low/80 px-4 py-3 text-sm"
                >
                  <div className="space-y-0.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-semibold text-on-surface">{sub.username}</span>
                      <Badge variant="success">{sub.plan_name}</Badge>
                      <Badge variant="default">{sub.source}</Badge>
                    </div>
                    <p className="text-xs text-on-surface-variant">
                      {sub.current_period_end
                        ? t('passes.subscription.endsAt', {
                            date: new Date(sub.current_period_end).toLocaleDateString(locale),
                          })
                        : t('passes.subscription.assignedUnlimited')}
                      {sub.admin_note ? ` · ${sub.admin_note}` : ''}
                    </p>
                  </div>
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    className="gap-1.5 text-status-destructive hover:bg-status-destructive/10"
                    onClick={() => setRevokeTarget(sub)}
                  >
                    <UserMinus className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{t('passes.admin.revokeButton')}</span>
                  </Button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {tab === 'cosmetics' && <PassCosmeticsTab onOpenShopCosmetics={onOpenShopCosmetics} />}

      <PlanFormDialog
        open={editingPlan !== undefined}
        onOpenChange={(open) => {
          if (!open) setEditingPlan(undefined)
        }}
        initial={editingPlan ?? null}
        onSaved={() => void onRefresh()}
      />

      <AssignPlanDialog
        open={assignOpen}
        onOpenChange={setAssignOpen}
        plans={plans}
        onAssigned={() => {
          void loadSubscribers()
          void onRefresh()
        }}
      />

      <RevokePlanDialog
        open={Boolean(revokeTarget)}
        onOpenChange={(open) => {
          if (!open) setRevokeTarget(null)
        }}
        subscriber={revokeTarget}
        onRevoked={() => {
          void loadSubscribers()
          void onRefresh()
        }}
      />
    </div>
  )
}

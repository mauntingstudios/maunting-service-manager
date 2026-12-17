import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { Badge, Button, Spinner, Zustandsflaeche } from '@maunting/ui'
import { SanitizedApiError } from '@/api/client'
import { listPassPlansAdmin, type PassPlanDto } from '@/api/passes'
import { rbacApi, type RoleMonitoringQuota } from '@/api/rbac'
import type { MonitoringQuota, MonitoringQuotaResponse } from '@/api/monitoring'
import { useHasPermission } from '@/hooks/useHasPermission'
import { still } from '@/lib/still'
import { toast } from '@/stores/toastStore'
import type { Role } from '@/types/permissions'
import { formatDays, formatInterval, formatLimit } from './format'

function yesNo(value: boolean | null | undefined, t: (key: string) => string): string {
  return value ? t('monitoring.quotas.yes') : t('monitoring.quotas.no')
}

interface QuotaTableRow {
  key: string | number
  label: ReactNode
  quota: {
    monitoring_min_interval_seconds?: number
    monitoring_max_servers?: number | null
    monitoring_max_endpoints?: number | null
    monitoring_custom_domain_enabled?: boolean
    monitoring_uptime_history_days?: number
    monitoring_discord_alerts_enabled?: boolean
  }
}

/** Gemeinsame Tabelle für Pass-Stufen- und Rollen-Kontingente (nur lesen). */
function QuotaTable({
  rows,
  labelColumn,
}: {
  rows: QuotaTableRow[]
  labelColumn: 'planColumn' | 'roleColumn'
}) {
  const { t } = useTranslation()
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b border-outline-variant/30 text-xs uppercase tracking-wider text-on-surface-variant">
            <th className="py-2 pr-3 font-medium">{t(`monitoring.quotas.${labelColumn}`)}</th>
            <th className="py-2 pr-3 font-medium">{t('monitoring.quotas.interval')}</th>
            <th className="py-2 pr-3 font-medium">{t('monitoring.quotas.maxServers')}</th>
            <th className="py-2 pr-3 font-medium">{t('monitoring.quotas.maxEndpoints')}</th>
            <th className="py-2 pr-3 font-medium">{t('monitoring.quotas.customDomain')}</th>
            <th className="py-2 pr-3 font-medium">{t('monitoring.quotas.uptimeHistory')}</th>
            <th className="py-2 font-medium">{t('monitoring.quotas.discordAlerts')}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.key} className="border-b border-outline-variant/20">
              <td className="py-2 pr-3 font-medium text-on-surface">{row.label}</td>
              <td className="py-2 pr-3 text-xs text-on-surface-variant">
                {formatInterval(row.quota.monitoring_min_interval_seconds ?? 300, t)}
              </td>
              <td className="py-2 pr-3 text-xs text-on-surface-variant">
                {formatLimit(row.quota.monitoring_max_servers, t)}
              </td>
              <td className="py-2 pr-3 text-xs text-on-surface-variant">
                {formatLimit(row.quota.monitoring_max_endpoints, t)}
              </td>
              <td className="py-2 pr-3 text-xs text-on-surface-variant">
                {yesNo(row.quota.monitoring_custom_domain_enabled, t)}
              </td>
              <td className="py-2 pr-3 text-xs text-on-surface-variant">
                {formatDays(row.quota.monitoring_uptime_history_days ?? 7, t)}
              </td>
              <td className="py-2 text-xs text-on-surface-variant">
                {yesNo(row.quota.monitoring_discord_alerts_enabled, t)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

interface QuotaSectionProps {
  quotaResponse: MonitoringQuotaResponse | null
  quota: MonitoringQuota | null
}

/** Betreiberbereich: eigene Kontingente und Übersicht je Pass-Stufe oder Rolle (nur lesen). */
export function QuotaSection({ quotaResponse, quota }: QuotaSectionProps) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const canManagePasses = useHasPermission('passes.manage')
  const canManageRoles = useHasPermission('roles.manage')
  const passesEnabled = quotaResponse?.passes_enabled ?? false

  const [plans, setPlans] = useState<PassPlanDto[]>([])
  const [plansLoading, setPlansLoading] = useState(false)
  const [roles, setRoles] = useState<Array<{ role: Role; quota: RoleMonitoringQuota }>>([])
  const [rolesLoading, setRolesLoading] = useState(false)

  const loadPlans = useCallback(async () => {
    if (!passesEnabled || !canManagePasses) return
    setPlansLoading(true)
    try {
      const res = await listPassPlansAdmin()
      setPlans(Array.isArray(res) ? res : [])
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.quotas.loadFailed'))
    } finally {
      setPlansLoading(false)
    }
  }, [passesEnabled, canManagePasses, t])

  const loadRoles = useCallback(async () => {
    if (passesEnabled || !canManageRoles) return
    setRolesLoading(true)
    try {
      const roleList = await rbacApi.listRoles()
      const safeRoles = Array.isArray(roleList) ? roleList : []
      const results = await Promise.allSettled(
        safeRoles.map(async (role) => ({
          role,
          quota: await rbacApi.getRoleMonitoringQuota(role.id),
        })),
      )
      const rows: Array<{ role: Role; quota: RoleMonitoringQuota }> = []
      for (const result of results) {
        if (result.status === 'fulfilled') rows.push(result.value)
        else still(result.reason, 'QuotaSection.roleQuota')
      }
      setRoles(rows)
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.quotas.loadFailed'))
    } finally {
      setRolesLoading(false)
    }
  }, [passesEnabled, canManageRoles, t])

  useEffect(() => {
    if (quotaResponse) void loadPlans()
  }, [quotaResponse, loadPlans])

  useEffect(() => {
    if (quotaResponse) void loadRoles()
  }, [quotaResponse, loadRoles])

  const ownItems = quota
    ? [
        {
          label: t('monitoring.quotas.interval'),
          value: formatInterval(quota.monitoring_min_interval_seconds, t),
        },
        {
          label: t('monitoring.quotas.maxServers'),
          value: formatLimit(quota.monitoring_max_servers, t),
        },
        {
          label: t('monitoring.quotas.maxEndpoints'),
          value: formatLimit(quota.monitoring_max_endpoints, t),
        },
        {
          label: t('monitoring.quotas.customDomain'),
          value: yesNo(quota.monitoring_custom_domain_enabled, t),
        },
        {
          label: t('monitoring.quotas.uptimeHistory'),
          value: formatDays(quota.monitoring_uptime_history_days, t),
        },
        {
          label: t('monitoring.quotas.discordAlerts'),
          value: yesNo(quota.monitoring_discord_alerts_enabled, t),
        },
      ]
    : []

  const planRows: QuotaTableRow[] = plans.map((plan) => ({
    key: plan.id,
    label: (
      <>
        {plan.name}
        {!plan.active && (
          <Badge variant="default" className="ml-2">
            {t('monitoring.quotas.inactive')}
          </Badge>
        )}
      </>
    ),
    quota: plan,
  }))

  const roleRows: QuotaTableRow[] = roles.map(({ role, quota: roleQuota }) => ({
    key: role.id,
    label: role.name,
    quota: roleQuota,
  }))

  return (
    <div className="space-y-6">
      <div className="msm-card space-y-4 p-6">
        <div>
          <h2 className="font-headline text-headline-sm text-primary">
            {t('monitoring.quotas.title')}
          </h2>
          <p className="mt-1 text-xs text-on-surface-variant">{t('monitoring.quotas.hint')}</p>
        </div>
        {!quota || !quotaResponse ? (
          <Zustandsflaeche art="leer" titel={t('monitoring.quotas.ownUnavailable')} />
        ) : (
          <dl className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {ownItems.map((item) => (
              <div
                key={item.label}
                className="rounded-xl border border-outline-variant/35 bg-surface-container-low/60 p-3"
              >
                <dt className="text-xs uppercase tracking-wider text-on-surface-variant">
                  {item.label}
                </dt>
                <dd className="mt-1 text-sm font-semibold text-on-surface">{item.value}</dd>
              </div>
            ))}
          </dl>
        )}
      </div>

      {passesEnabled ? (
        <div className="msm-card space-y-4 p-6">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h3 className="font-headline text-headline-sm text-primary">
                {t('monitoring.quotas.passTitle')}
              </h3>
              <p className="mt-1 text-xs text-on-surface-variant">
                {t('monitoring.quotas.passHint')}
              </p>
            </div>
            {canManagePasses && (
              <Button
                type="button"
                size="sm"
                variant="secondary"
                onClick={() => navigate('/settings?tab=passes')}
              >
                {t('monitoring.quotas.openPasses')}
              </Button>
            )}
          </div>
          {!canManagePasses ? (
            <p className="text-sm text-on-surface-variant">{t('monitoring.quotas.passNoPermission')}</p>
          ) : plansLoading ? (
            <div className="flex min-h-[6rem] items-center justify-center">
              <Spinner size="md" className="text-primary" />
            </div>
          ) : plans.length === 0 ? (
            <Zustandsflaeche art="leer" titel={t('monitoring.quotas.passEmpty')} />
          ) : (
            <QuotaTable rows={planRows} labelColumn="planColumn" />
          )}
        </div>
      ) : (
        <div className="msm-card space-y-4 p-6">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h3 className="font-headline text-headline-sm text-primary">
                {t('monitoring.quotas.roleTitle')}
              </h3>
              <p className="mt-1 text-xs text-on-surface-variant">
                {t('monitoring.quotas.roleHint')}
              </p>
            </div>
            {canManageRoles && (
              <Button
                type="button"
                size="sm"
                variant="secondary"
                onClick={() => navigate('/roles')}
              >
                {t('monitoring.quotas.openRoles')}
              </Button>
            )}
          </div>
          {!canManageRoles ? (
            <p className="text-sm text-on-surface-variant">{t('monitoring.quotas.roleNoPermission')}</p>
          ) : rolesLoading ? (
            <div className="flex min-h-[6rem] items-center justify-center">
              <Spinner size="md" className="text-primary" />
            </div>
          ) : roles.length === 0 ? (
            <Zustandsflaeche art="leer" titel={t('monitoring.quotas.roleEmpty')} />
          ) : (
            <QuotaTable rows={roleRows} labelColumn="roleColumn" />
          )}
        </div>
      )}
    </div>
  )
}

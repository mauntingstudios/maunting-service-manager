import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Navigate } from 'react-router-dom'
import {
  Activity,
  Bell,
  FileClock,
  LayoutDashboard,
  ListChecks,
  Server as ServerIcon,
  ShieldCheck,
  Users,
  Wrench,
} from 'lucide-react'
import { PageHeader, Spinner, TabBar, Zustandsflaeche, type TabDef } from '@maunting/ui'
import { getMonitoringQuota, type MonitoringQuotaResponse } from '@/api/monitoring'
import { useMonitoringAccess } from '@/features/monitoring/access'
import { StatusPageSection } from '@/features/monitoring/StatusPageSection'
import { AlertChannelsSection } from '@/features/monitoring/AlertChannelsSection'
import { AlertDeliveriesSection } from '@/features/monitoring/AlertDeliveriesSection'
import { CustomerServersSection } from '@/features/monitoring/CustomerServersSection'
import { IncidentsSection } from '@/features/monitoring/IncidentsSection'
import { OperatorMaintenanceSection } from '@/features/monitoring/OperatorMaintenanceSection'
import { OperatorTargetsSection } from '@/features/monitoring/TargetsSection'
import { QuotaSection } from '@/features/monitoring/QuotaSection'
import { PANEL_HOME } from '@/lib/panelWege'
import { still } from '@/lib/still'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'

type Area = 'customer' | 'operator'
type CustomerTab = 'status' | 'servers' | 'incidents' | 'alerts' | 'deliveries'
type OperatorTab = 'status' | 'maintenance' | 'targets' | 'incidents' | 'alerts' | 'deliveries' | 'quotas'

/**
 * Monitoring-Oberfläche (Roadmap 4.6): Kunden- und Betreiberbereich.
 * Sichtbarkeit hängt an den Modulschaltern und den jeweiligen Rechten.
 */
export function Monitoring() {
  const { t } = useTranslation()
  const access = useMonitoringAccess()
  const permLoading = usePermissionsStore((s) => s.isLoading)
  const permError = usePermissionsStore((s) => s.error)
  const refreshPermissions = usePermissionsStore((s) => s.refresh)
  const customerSwitch = usePublicSettingsStore((s) => s.monitoring_customer_enabled)
  const operatorSwitch = usePublicSettingsStore((s) => s.monitoring_operator_enabled)

  const [quotaResponse, setQuotaResponse] = useState<MonitoringQuotaResponse | null>(null)
  const [quotaLoading, setQuotaLoading] = useState(true)
  const [area, setArea] = useState<Area | null>(null)
  const [customerTab, setCustomerTab] = useState<CustomerTab>('status')
  const [operatorTab, setOperatorTab] = useState<OperatorTab>('status')

  const loadQuota = useCallback(async () => {
    setQuotaLoading(true)
    try {
      setQuotaResponse(await getMonitoringQuota())
    } catch (err: unknown) {
      // Fehlende Quote blendet den Bereich nicht aus, solange Schalter und Recht da sind.
      still(err, 'Monitoring.loadQuota')
      setQuotaResponse(null)
    } finally {
      setQuotaLoading(false)
    }
  }, [])

  useEffect(() => {
    if (access.effective === null && !permLoading && !permError) {
      void refreshPermissions()
    }
  }, [access.effective, permLoading, permError, refreshPermissions])

  useEffect(() => {
    void loadQuota()
  }, [loadQuota])

  // Beide Quellen müssen zustimmen: öffentlicher Schalter im Store und Backend-Antwort.
  const customerEnabled =
    customerSwitch && (quotaResponse ? quotaResponse.monitoring_customer_enabled : true)
  const operatorEnabled =
    operatorSwitch && (quotaResponse ? quotaResponse.monitoring_operator_enabled : true)
  const showCustomer = customerEnabled && access.customerAccess
  const showOperator = operatorEnabled && access.canOperator
  const permissionsPending = access.effective === null && !permError

  if (access.effective === null && permError) {
    return (
      <div className="msm-page py-12">
        <Zustandsflaeche
          art="fehler"
          titel={t('routes.errorTitle')}
          text={t('routes.errorBody')}
          erneutLabel={t('common.retry')}
          onErneut={() => {
            void refreshPermissions()
            void loadQuota()
          }}
        />
      </div>
    )
  }

  if (
    permissionsPending ||
    (quotaLoading && !showCustomer && !showOperator && (access.showCustomer || access.showOperator))
  ) {
    return (
      <div className="msm-page flex items-center justify-center py-16">
        <Spinner size="lg" className="text-primary" />
      </div>
    )
  }

  if (!showCustomer && !showOperator) {
    return <Navigate to={PANEL_HOME} replace />
  }

  const activeArea: Area =
    area === 'customer' && showCustomer
      ? 'customer'
      : area === 'operator' && showOperator
        ? 'operator'
        : showCustomer
          ? 'customer'
          : 'operator'
  const quota = quotaResponse?.quota ?? null

  const customerTabs: TabDef<CustomerTab>[] = [
    ...(access.canCustomerStatusPage
      ? [{ id: 'status' as const, label: t('monitoring.customer.tabs.status'), icon: LayoutDashboard }]
      : []),
    ...(access.canAnyServerPermission
      ? [{ id: 'servers' as const, label: t('monitoring.customer.tabs.servers'), icon: ServerIcon }]
      : []),
    ...(access.canCustomerStatusPage
      ? [{ id: 'incidents' as const, label: t('monitoring.customer.tabs.incidents'), icon: Activity }]
      : []),
    ...(access.canCustomerStatusPage
      ? [
          { id: 'alerts' as const, label: t('monitoring.customer.tabs.alerts'), icon: Bell },
          {
            id: 'deliveries' as const,
            label: t('monitoring.customer.tabs.deliveries'),
            icon: FileClock,
          },
        ]
      : []),
  ]
  const activeCustomerTab: CustomerTab = customerTabs.some((tab) => tab.id === customerTab)
    ? customerTab
    : (customerTabs[0]?.id ?? 'status')

  const operatorTabs: TabDef<OperatorTab>[] = [
    { id: 'status', label: t('monitoring.operator.tabs.status'), icon: LayoutDashboard },
    { id: 'maintenance', label: t('monitoring.operator.tabs.maintenance'), icon: Wrench },
    { id: 'targets', label: t('monitoring.operator.tabs.targets'), icon: ServerIcon },
    { id: 'incidents', label: t('monitoring.operator.tabs.incidents'), icon: Activity },
    { id: 'alerts', label: t('monitoring.operator.tabs.alerts'), icon: Bell },
    { id: 'deliveries', label: t('monitoring.operator.tabs.deliveries'), icon: FileClock },
    { id: 'quotas', label: t('monitoring.operator.tabs.quotas'), icon: ListChecks },
  ]
  const activeOperatorTab: OperatorTab = operatorTabs.some((tab) => tab.id === operatorTab)
    ? operatorTab
    : 'status'

  return (
    <div className="msm-page space-y-6">
      <PageHeader
        eyebrow={t('pageContext.infrastructure')}
        title={t('monitoring.title')}
        description={t('monitoring.subtitle')}
        status={
          <span className="inline-flex items-center gap-1.5 text-xs text-on-surface-variant">
            <Activity className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
            {activeArea === 'customer'
              ? t('monitoring.tabs.customer')
              : t('monitoring.tabs.operator')}
          </span>
        }
      />

      {showCustomer && showOperator && (
        <TabBar<Area>
          tabs={[
            { id: 'customer', label: t('monitoring.tabs.customer'), icon: Users },
            { id: 'operator', label: t('monitoring.tabs.operator'), icon: ShieldCheck },
          ]}
          active={activeArea}
          onChange={setArea}
          ariaLabel={t('monitoring.title')}
        />
      )}

      {activeArea === 'customer' && showCustomer && (
        <div className="space-y-5">
          {customerTabs.length > 1 && (
            <TabBar<CustomerTab>
              tabs={customerTabs}
              active={activeCustomerTab}
              onChange={setCustomerTab}
              ariaLabel={t('monitoring.tabs.customer')}
            />
          )}
          {activeCustomerTab === 'status' && access.canCustomerStatusPage && (
            <StatusPageSection scope="customer" quota={quota} />
          )}
          {activeCustomerTab === 'servers' && access.canAnyServerPermission && (
            <CustomerServersSection quota={quota} />
          )}
          {activeCustomerTab === 'incidents' && access.canCustomerStatusPage && (
            <IncidentsSection scope="customer" />
          )}
          {activeCustomerTab === 'alerts' && access.canCustomerStatusPage && (
            <AlertChannelsSection
              scope="customer"
              discordAllowed={quota?.monitoring_discord_alerts_enabled ?? false}
            />
          )}
          {activeCustomerTab === 'deliveries' && access.canCustomerStatusPage && (
            <AlertDeliveriesSection scope="customer" />
          )}
        </div>
      )}

      {activeArea === 'operator' && showOperator && (
        <div className="space-y-5">
          <TabBar<OperatorTab>
            tabs={operatorTabs}
            active={activeOperatorTab}
            onChange={setOperatorTab}
            ariaLabel={t('monitoring.tabs.operator')}
          />
          {activeOperatorTab === 'status' && (
            <StatusPageSection scope="operator" quota={quota} />
          )}
          {activeOperatorTab === 'maintenance' && (
            <OperatorMaintenanceSection />
          )}
          {activeOperatorTab === 'targets' && <OperatorTargetsSection />}
          {activeOperatorTab === 'incidents' && <IncidentsSection scope="operator" />}
          {activeOperatorTab === 'alerts' && (
            <AlertChannelsSection
              scope="operator"
              discordAllowed={quota?.monitoring_discord_alerts_enabled ?? false}
            />
          )}
          {activeOperatorTab === 'deliveries' && (
            <AlertDeliveriesSection scope="operator" />
          )}
          {activeOperatorTab === 'quotas' && (
            <QuotaSection quotaResponse={quotaResponse} quota={quota} />
          )}
        </div>
      )}
    </div>
  )
}

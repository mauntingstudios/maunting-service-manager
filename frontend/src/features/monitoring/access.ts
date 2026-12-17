import { useMemo } from 'react'
import { useEffectivePermissions } from '@/hooks/useHasPermission'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import type { MePermissions } from '@/types/permissions'

const SERVER_MONITORING_KEYS = ['server.monitoring.manage', 'server.maintenance.manage'] as const

/** Prüft eine Server-Berechtigung (global, serverseitig oder als Inhaber). */
export function hasServerPermission(
  effective: MePermissions | null,
  key: string,
  serverId?: number,
): boolean {
  if (!effective) return false
  if (effective.is_owner) return true
  if (effective.global_keys.includes(key)) return true
  const serverKeys = effective.server_keys ?? {}
  if (serverId !== undefined) {
    return (serverKeys[String(serverId)] ?? []).includes(key)
  }
  return Object.values(serverKeys).some((keys) => keys.includes(key))
}

export function hasAnyServerMonitoringPermission(effective: MePermissions | null): boolean {
  return SERVER_MONITORING_KEYS.some((key) => hasServerPermission(effective, key))
}

/**
 * Effektive Monitoring-Berechtigungen und Sichtbarkeit der beiden Bereiche.
 * Schalter aus oder Recht fehlt → Bereich wird nicht gerendert und nicht in der Navigation gezeigt.
 */
export function useMonitoringAccess() {
  const effective = useEffectivePermissions()
  const customerSwitch = usePublicSettingsStore((s) => s.monitoring_customer_enabled)
  const operatorSwitch = usePublicSettingsStore((s) => s.monitoring_operator_enabled)

  return useMemo(() => {
    const isOwner = !!effective?.is_owner
    const canCustomerStatusPage =
      !!effective && (isOwner || effective.global_keys.includes('monitoring.status_page.manage'))
    const canOperator =
      !!effective && (isOwner || effective.global_keys.includes('monitoring.operator.manage'))
    const canServerMonitoring = hasServerPermission(effective, 'server.monitoring.manage')
    const canServerMaintenance = hasServerPermission(effective, 'server.maintenance.manage')
    const canAnyServerPermission = canServerMonitoring || canServerMaintenance
    const customerAccess = canCustomerStatusPage || canAnyServerPermission
    const showCustomer = customerSwitch && customerAccess
    const showOperator = operatorSwitch && canOperator
    return {
      effective,
      isOwner,
      canCustomerStatusPage,
      canOperator,
      canServerMonitoring,
      canServerMaintenance,
      canAnyServerPermission,
      customerAccess,
      showCustomer,
      showOperator,
    }
  }, [effective, customerSwitch, operatorSwitch])
}

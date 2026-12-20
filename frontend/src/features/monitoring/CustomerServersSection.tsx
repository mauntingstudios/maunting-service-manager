import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { Globe, Play, Power, Server as ServerIcon, Wrench } from 'lucide-react'
import { Badge, Button, Spinner, Zustandsflaeche } from '@maunting/ui'
import { api, SanitizedApiError } from '@/api/client'
import {
  endServerMaintenance,
  getServerMaintenance,
  scheduleServerMaintenance,
  startServerMaintenance,
  type MaintenanceEndPayload,
  type MaintenanceSchedulePayload,
  type MaintenanceStartPayload,
  type MonitoringMaintenanceWindow,
  type MonitoringQuota,
  type ServerMaintenanceResponse,
} from '@/api/monitoring'
import { useEffectivePermissions } from '@/hooks/useHasPermission'
import { hasServerPermission } from './access'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'
import { useMaintenanceStore } from '@/stores/maintenanceStore'
import { formatZeitpunkt } from '@/lib/format'
import type { Server } from '@/types'
import { formatInterval, formatLimit } from './format'
import { MaintenanceDialog } from './MaintenanceDialog'
import { EndMaintenanceDialog } from './EndMaintenanceDialog'
import { TargetsPanel } from './TargetsSection'

export function serverEndpoints(server: Server): Array<{ role: string; address: string }> {
  const host = server.public_hostname?.trim()
  if (!host) return []
  const entries: Array<{ role: string; address: string }> = []
  const seen = new Set<string>()
  const listedRoles = new Set<string>()
  const listedPorts = new Set<number>()
  const add = (role: string, port: number | null | undefined, protocol?: string) => {
    if (port == null) return
    const key = `${port}:${protocol ?? ''}`
    if (seen.has(key)) return
    seen.add(key)
    entries.push({
      role,
      address: `${protocol ? `${protocol.toUpperCase()} ` : ''}${host}:${port}`,
    })
  }
  for (const port of server.ports ?? []) {
    add(port.role, port.port, port.protocol)
    listedRoles.add(port.role)
    if (port.port != null) listedPorts.add(port.port)
  }
  // Die Port-Liste enthaelt Rollen und Protokoll. game_port/query_port sind
  // daraus abgeleitet und duerfen nur als Fallback ergaenzt werden, wenn der
  // Server keine passende Rolle bzw. keinen Eintrag fuer diesen Port liefert.
  if (!listedRoles.has('game') && server.game_port != null && !listedPorts.has(server.game_port)) {
    add('game', server.game_port)
  }
  if (!listedRoles.has('query') && server.query_port != null && !listedPorts.has(server.query_port)) {
    add('query', server.query_port)
  }
  return entries
}

interface ServerMaintenanceCardProps {
  server: Server
  canManageMaintenance: boolean
  canManageMonitoring: boolean
}

function ServerMaintenanceCard({
  server,
  canManageMaintenance,
  canManageMonitoring,
}: ServerMaintenanceCardProps) {
  const { t, i18n } = useTranslation()
  const [data, setData] = useState<ServerMaintenanceResponse | null>(null)
  const [loading, setLoading] = useState(canManageMaintenance)
  const [formMode, setFormMode] = useState<'start' | 'schedule' | null>(null)
  const [endWindow, setEndWindow] = useState<MonitoringMaintenanceWindow | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    if (!canManageMaintenance) return
    setLoading(true)
    try {
      setData(await getServerMaintenance(server.id))
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.servers.loadFailed'))
    } finally {
      setLoading(false)
    }
  }, [canManageMaintenance, server.id, t])

  useEffect(() => {
    void load()
  }, [load])

  const endpoints = serverEndpoints(server)
  const openWindows = (data?.windows ?? []).filter(
    (window) => window.status === 'active' || window.status === 'scheduled',
  )
  const hasOpenWindow = openWindows.length > 0

  const handleSubmit = async (payload: MaintenanceStartPayload | MaintenanceSchedulePayload) => {
    const mode = formMode
    if (!mode) return
    const ok = await confirm({
      title:
        mode === 'start'
          ? t('monitoring.maintenance.confirmStartTitle')
          : t('monitoring.maintenance.confirmScheduleTitle'),
      message:
        mode === 'start'
          ? t('monitoring.servers.startConfirm', { name: server.name })
          : t('monitoring.servers.scheduleConfirm', { name: server.name }),
      confirmText:
        mode === 'start'
          ? t('monitoring.maintenance.startNow')
          : t('monitoring.maintenance.scheduleAction'),
      danger: true,
    })
    if (!ok) return
    setBusy(true)
    try {
      if (mode === 'start') {
        await startServerMaintenance(server.id, payload)
        toast.success(t('monitoring.servers.started'))
      } else {
        await scheduleServerMaintenance(server.id, payload as MaintenanceSchedulePayload)
        toast.success(t('monitoring.servers.scheduled'))
      }
      setFormMode(null)
      await load()
      void useMaintenanceStore.getState().load(true)
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.saveFailed'))
    } finally {
      setBusy(false)
    }
  }

  const handleEnd = async (payload: MaintenanceEndPayload) => {
    if (!endWindow) return
    setBusy(true)
    try {
      await endServerMaintenance(server.id, Boolean(payload.restart))
      toast.success(t('monitoring.servers.ended'))
      setEndWindow(null)
      await load()
      void useMaintenanceStore.getState().load(true)
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.saveFailed'))
    } finally {
      setBusy(false)
    }
  }

  const inMaintenance = Boolean(data?.in_maintenance)

  return (
    <div className="space-y-3 rounded-xl border border-outline-variant/35 bg-surface-container-low/80 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <ServerIcon className="h-4 w-4 text-primary" aria-hidden="true" />
            <Link
              to={`/servers/${server.id}`}
              className="font-semibold text-on-surface hover:text-primary hover:underline"
            >
              {server.name}
            </Link>
            <Badge variant="default">
              {t(`servers.status.${server.status}`, { defaultValue: server.status })}
            </Badge>
            {inMaintenance && (
              <Badge variant="warning">
                <Wrench className="mr-1 inline h-3 w-3" aria-hidden="true" />
                {t('monitoring.badge.maintenance')}
              </Badge>
            )}
          </div>
          <div className="space-y-1 text-xs text-on-surface-variant">
            <p className="flex items-center gap-1.5">
              <Globe className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              {server.public_hostname?.trim()
                ? server.public_hostname.trim()
                : t('monitoring.servers.noHostname')}
            </p>
            {endpoints.length > 0 ? (
              <ul className="flex flex-wrap gap-1.5">
                {endpoints.map((endpoint) => (
                  <li
                    key={`${endpoint.role}-${endpoint.address}`}
                    className="rounded-full border border-outline-variant/35 px-2 py-0.5 font-mono text-xs"
                  >
                    {endpoint.role}: {endpoint.address}
                  </li>
                ))}
              </ul>
            ) : (
              <p>{t('monitoring.servers.noEndpoints')}</p>
            )}
          </div>
        </div>
        {canManageMaintenance && !hasOpenWindow && (
          <div className="flex flex-wrap gap-2">
            <Button type="button" size="sm" onClick={() => setFormMode('start')} className="gap-1.5">
              <Play className="h-3.5 w-3.5" aria-hidden="true" />
              {t('monitoring.servers.startAction')}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => setFormMode('schedule')}
              className="gap-1.5"
            >
              {t('monitoring.servers.scheduleAction')}
            </Button>
          </div>
        )}
      </div>

      {loading ? (
        <div className="flex justify-center py-2">
          <Spinner size="sm" className="text-primary" />
        </div>
      ) : openWindows.length > 0 && canManageMaintenance ? (
        <div className="space-y-2">
          {openWindows.map((window) => (
            <div
              key={window.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-outline-variant/30 bg-surface-container-lowest/70 px-3 py-2 text-xs"
            >
              <div className="min-w-0 space-y-0.5">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant={window.status === 'active' ? 'warning' : 'info'}>
                    {window.status === 'active'
                      ? t('monitoring.status.active')
                      : t('monitoring.status.scheduled')}
                  </Badge>
                  <span className="font-medium text-on-surface">
                    {window.title || t('monitoring.badge.maintenance')}
                  </span>
                </div>
                <p className="text-on-surface-variant">
                  {window.starts_at
                    ? formatZeitpunkt(new Date(window.starts_at), i18n.language)
                    : '—'}
                  {window.ends_at
                    ? ` – ${formatZeitpunkt(new Date(window.ends_at), i18n.language)}`
                    : ''}
                </p>
                {window.public_reason && (
                  <p className="text-on-surface-variant">{window.public_reason}</p>
                )}
              </div>
              {canManageMaintenance && window.can_end !== false && (
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  onClick={() => setEndWindow(window)}
                >
                  <Power className="h-3.5 w-3.5" aria-hidden="true" />
                  {window.status === 'scheduled'
                    ? t('monitoring.servers.cancelAction')
                    : t('monitoring.servers.endAction')}
                </Button>
              )}
            </div>
          ))}
        </div>
      ) : null}

      {canManageMonitoring && (
        <div className="space-y-2 border-t border-outline-variant/30 pt-3">
          <div>
            <p className="text-sm font-medium text-on-surface">
              {t('monitoring.targets.title')}
            </p>
            <p className="text-xs text-on-surface-variant">
              {t('monitoring.targets.hint')}
            </p>
          </div>
          <TargetsPanel scope="customer" serverId={server.id} canManage />
        </div>
      )}

      {canManageMaintenance && (
        <>
          <MaintenanceDialog
            open={formMode !== null}
            mode={formMode ?? 'start'}
            targetLabel={server.name}
            warning={
              formMode === 'schedule'
                ? t('monitoring.servers.scheduleWarning', { name: server.name })
                : t('monitoring.servers.startWarning', { name: server.name })
            }
            showRestartOnEnd
            busy={busy}
            onClose={() => setFormMode(null)}
            onSubmit={(payload) => void handleSubmit(payload)}
          />
          <EndMaintenanceDialog
            open={endWindow !== null}
            mode={endWindow?.status === 'scheduled' ? 'cancel' : 'end'}
            targetLabel={server.name}
            description={
              endWindow?.status === 'scheduled'
                ? t('monitoring.servers.cancelDescription', { name: server.name })
                : t('monitoring.servers.endDescription', { name: server.name })
            }
            showRestart={endWindow?.status !== 'scheduled'}
            restartLabel={t('monitoring.servers.restartAfterEnd')}
            busy={busy}
            onClose={() => setEndWindow(null)}
            onSubmit={(payload) => void handleEnd(payload)}
          />
        </>
      )}
    </div>
  )
}

/** Kundenbereich: eigene Server als Prüfziele mit Endpunkten und Wartungsmodus. */
export function CustomerServersSection({ quota }: { quota: MonitoringQuota | null }) {
  const { t } = useTranslation()
  const effective = useEffectivePermissions()
  const [servers, setServers] = useState<Server[]>([])
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    setLoadError(false)
    try {
      const res = await api<Server[]>('/servers')
      setServers(Array.isArray(res) ? res : [])
    } catch (err: unknown) {
      setLoadError(true)
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.servers.loadFailed'))
    } finally {
      setLoading(false)
    }
  }, [t])

  useEffect(() => {
    void load()
  }, [load])

  const visibleServers = servers.filter(
    (server) =>
      hasServerPermission(effective, 'server.monitoring.manage', server.id) ||
      hasServerPermission(effective, 'server.maintenance.manage', server.id),
  )

  return (
    <div className="msm-card space-y-4 p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="font-headline text-headline-sm text-primary">
            {t('monitoring.servers.title')}
          </h2>
          <p className="mt-1 text-xs text-on-surface-variant">{t('monitoring.servers.hint')}</p>
        </div>
        {quota && (
          <div className="flex flex-wrap gap-1.5 text-xs text-on-surface-variant">
            <Badge variant="default">
              {t('monitoring.quotas.maxServers')}: {formatLimit(quota.monitoring_max_servers, t)}
            </Badge>
            <Badge variant="default">
              {t('monitoring.quotas.maxEndpoints')}: {formatLimit(quota.monitoring_max_endpoints, t)}
            </Badge>
            <Badge variant="default">
              {t('monitoring.quotas.interval')}:{' '}
              {formatInterval(quota.monitoring_min_interval_seconds, t)}
            </Badge>
          </div>
        )}
      </div>

      {loading ? (
        <div className="flex min-h-[8rem] items-center justify-center">
          <Spinner size="md" className="text-primary" />
        </div>
      ) : loadError ? (
        <Zustandsflaeche
          art="fehler"
          titel={t('monitoring.servers.loadFailed')}
          erneutLabel={t('monitoring.retry')}
          onErneut={() => void load()}
        />
      ) : visibleServers.length === 0 ? (
        <Zustandsflaeche
          art="leer"
          titel={t('monitoring.servers.emptyTitle')}
          text={t('monitoring.servers.emptyText')}
        />
      ) : (
        <div className="space-y-3">
          {visibleServers.map((server) => (
            <ServerMaintenanceCard
              key={server.id}
              server={server}
              canManageMaintenance={hasServerPermission(
                effective,
                'server.maintenance.manage',
                server.id,
              )}
              canManageMonitoring={hasServerPermission(
                effective,
                'server.monitoring.manage',
                server.id,
              )}
            />
          ))}
        </div>
      )}
    </div>
  )
}

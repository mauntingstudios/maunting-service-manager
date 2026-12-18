import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Power, Wrench } from 'lucide-react'
import { Badge, Button, Dropdown, Spinner, Zustandsflaeche } from '@maunting/ui'
import { SanitizedApiError } from '@/api/client'
import {
  endOperatorMaintenance,
  endOperatorMaintenanceWindow,
  getOperatorMaintenance,
  scheduleOperatorMaintenance,
  startOperatorMaintenance,
  type MaintenanceEndPayload,
  type MaintenanceSchedulePayload,
  type MaintenanceStartPayload,
  type MonitoringMaintenanceWindow,
  type OperatorMaintenanceNodeTarget,
  type OperatorMaintenanceOverview,
  type OperatorMaintenanceServerTarget,
  type OperatorMaintenanceTarget,
} from '@/api/monitoring'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'
import { useMaintenanceStore } from '@/stores/maintenanceStore'
import { formatZeitpunkt } from '@/lib/format'
import { MaintenanceDialog } from './MaintenanceDialog'
import { EndMaintenanceDialog } from './EndMaintenanceDialog'

interface FormState {
  target: OperatorMaintenanceTarget
  label: string
  mode: 'start' | 'schedule'
  warningStart: string
  warningSchedule: string
  showShutdownServers?: boolean
}

interface EndState {
  kind: 'target' | 'window'
  target?: OperatorMaintenanceTarget
  window?: MonitoringMaintenanceWindow
  label: string
  description: string
  mode: 'end' | 'cancel'
  showRestart: boolean
  showRestartServers: boolean
}

/** Betreiber-Wartung in vier Stufen: Server, Node, Komponente und Panel. */
export function OperatorMaintenanceSection() {
  const { t, i18n } = useTranslation()
  const [overview, setOverview] = useState<OperatorMaintenanceOverview | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState(false)
  const [serverId, setServerId] = useState('')
  const [nodeId, setNodeId] = useState('')
  const [form, setForm] = useState<FormState | null>(null)
  const [endState, setEndState] = useState<EndState | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    setLoadError(false)
    try {
      setOverview(await getOperatorMaintenance())
    } catch (err: unknown) {
      setLoadError(true)
      toast.error(
        err instanceof SanitizedApiError
          ? err.message
          : t('monitoring.operatorMaintenance.loadFailed'),
      )
    } finally {
      setLoading(false)
    }
  }, [t])

  useEffect(() => {
    void load()
  }, [load])

  const servers = overview?.servers ?? []
  const nodes = overview?.nodes ?? []
  const windows = (overview?.windows ?? []).filter(
    (window) => window.status === 'active' || window.status === 'scheduled',
  )
  const openWindowFor = (scope: OperatorMaintenanceTarget['scope'], id?: number | string) =>
    windows.find((window) => {
      if (window.scope !== scope) return false
      if (scope === 'server') return window.server_id === id
      if (scope === 'node') return window.node_id === id
      if (scope === 'component') return window.component_key === id
      return true
    }) ?? null

  const serverName = (id: number | null) =>
    servers.find((server) => server.id === id)?.name ??
    t('monitoring.operatorMaintenance.serverTarget', { id: id ?? '?' })
  const nodeName = (id: number | null) =>
    nodes.find((node) => node.id === id)?.name ??
    t('monitoring.operatorMaintenance.nodeTarget', { id: id ?? '?' })
  const componentLabel = (key: string | null) =>
    overview?.components.find((component) => component.key === key)?.label ?? key ?? '—'

  const windowTargetLabel = (window: MonitoringMaintenanceWindow): string => {
    if (window.scope === 'server') return serverName(window.server_id)
    if (window.scope === 'node') return nodeName(window.node_id)
    if (window.scope === 'component') return componentLabel(window.component_key)
    return t('monitoring.operatorMaintenance.panelLabel')
  }

  const windowPeriod = (window: MonitoringMaintenanceWindow): string => {
    const start = window.starts_at
      ? formatZeitpunkt(new Date(window.starts_at), i18n.language)
      : '—'
    return window.ends_at
      ? `${start} – ${formatZeitpunkt(new Date(window.ends_at), i18n.language)}`
      : `${start} – ${t('monitoring.maintenance.endsAtOpen')}`
  }

  const windowStatusLabel = (window: MonitoringMaintenanceWindow): string =>
    window.status === 'scheduled'
      ? t('monitoring.status.scheduled')
      : t('monitoring.status.active')

  const windowActionLabel = (window: MonitoringMaintenanceWindow): string =>
    window.status === 'scheduled'
      ? t('monitoring.maintenance.cancelAction')
      : t('monitoring.maintenance.endAction')

  const handleSubmit = async (payload: MaintenanceStartPayload | MaintenanceSchedulePayload) => {
    if (!form) return
    const shutdown = Boolean(
      form.showShutdownServers && 'shutdown_servers' in payload && payload.shutdown_servers,
    )
    const ok = await confirm({
      title:
        form.mode === 'start'
          ? t('monitoring.maintenance.confirmStartTitle')
          : t('monitoring.maintenance.confirmScheduleTitle'),
      message: shutdown
        ? t('monitoring.operatorMaintenance.nodeShutdownConfirm', { target: form.label })
        : form.mode === 'start'
          ? form.warningStart
          : form.warningSchedule,
      confirmText:
        form.mode === 'start'
          ? t('monitoring.maintenance.startNow')
          : t('monitoring.maintenance.scheduleAction'),
      danger: true,
    })
    if (!ok) return
    setBusy(true)
    try {
      if (form.mode === 'start') {
        await startOperatorMaintenance(form.target, payload)
      } else {
        await scheduleOperatorMaintenance(form.target, payload as MaintenanceSchedulePayload)
      }
      toast.success(t('monitoring.operatorMaintenance.saved'))
      setForm(null)
      await load()
      void useMaintenanceStore.getState().load(true)
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.saveFailed'))
    } finally {
      setBusy(false)
    }
  }

  const handleEnd = async (payload: MaintenanceEndPayload) => {
    if (!endState) return
    setBusy(true)
    try {
      if (endState.kind === 'window' && endState.window) {
        await endOperatorMaintenanceWindow(endState.window.id, payload)
      } else if (endState.target) {
        const target = endState.target
        await endOperatorMaintenance(
          target,
          target.scope === 'node'
            ? { restart: Boolean(payload.restart), restart_servers: Boolean(payload.restart_servers) }
            : { restart: Boolean(payload.restart) },
        )
      }
      toast.success(
        endState.mode === 'cancel'
          ? t('monitoring.operatorMaintenance.cancelled')
          : t('monitoring.operatorMaintenance.ended'),
      )
      setEndState(null)
      await load()
      void useMaintenanceStore.getState().load(true)
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.saveFailed'))
    } finally {
      setBusy(false)
    }
  }

  const openWindowEnd = (window: MonitoringMaintenanceWindow) => {
    const scheduled = window.status === 'scheduled'
    setEndState({
      kind: 'window',
      window,
      label: windowTargetLabel(window),
      description: scheduled
        ? t('monitoring.operatorMaintenance.windowCancelDescription')
        : t('monitoring.operatorMaintenance.windowEndDescription'),
      mode: scheduled ? 'cancel' : 'end',
      showRestart: !scheduled && window.scope === 'server',
      showRestartServers: !scheduled && window.scope === 'node',
    })
  }

  if (loading && !overview) {
    return (
      <div className="flex items-center justify-center py-12">
        <Spinner size="lg" className="text-primary" />
      </div>
    )
  }

  if ((loadError && !overview) || !overview) {
    return (
      <Zustandsflaeche
        art="fehler"
        titel={t('monitoring.operatorMaintenance.loadFailed')}
        erneutLabel={t('monitoring.retry')}
        onErneut={() => void load()}
      />
    )
  }

  const panelWindow = openWindowFor('panel')
  const panelActive = Boolean(overview.maintenance_status?.panel) || panelWindow?.status === 'active'
  const panelScheduled = !panelActive && panelWindow?.status === 'scheduled'
  const selectedServer = servers.find((server) => String(server.id) === serverId) ?? null
  const selectedNode = nodes.find((node) => String(node.id) === nodeId) ?? null
  const selectedServerWindow = selectedServer ? openWindowFor('server', selectedServer.id) : null
  const selectedNodeWindow = selectedNode ? openWindowFor('node', selectedNode.id) : null

  const openServerForm = (target: OperatorMaintenanceServerTarget, mode: 'start' | 'schedule') =>
    setForm({
      target: { scope: 'server', id: target.id },
      label: target.name,
      mode,
      warningStart: t('monitoring.operatorMaintenance.serverWarning', { target: target.name }),
      warningSchedule: t('monitoring.operatorMaintenance.serverScheduleWarning', {
        target: target.name,
      }),
    })

  const openNodeForm = (target: OperatorMaintenanceNodeTarget, mode: 'start' | 'schedule') =>
    setForm({
      target: { scope: 'node', id: target.id },
      label: target.name,
      mode,
      warningStart: t('monitoring.operatorMaintenance.nodeWarning', { target: target.name }),
      warningSchedule: t('monitoring.operatorMaintenance.nodeScheduleWarning', {
        target: target.name,
      }),
      showShutdownServers: true,
    })

  return (
    <div className="space-y-6">
      <div className="msm-card space-y-3 p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="font-headline text-headline-sm text-primary">
              {t('monitoring.operatorMaintenance.title')}
            </h2>
            <p className="mt-1 text-xs text-on-surface-variant">
              {t('monitoring.operatorMaintenance.hint')}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant={panelActive ? 'warning' : panelScheduled ? 'info' : 'success'}>
              {t('monitoring.operatorMaintenance.panelLabel')}:{' '}
              {panelActive
                ? t('monitoring.status.maintenance')
                : panelScheduled
                  ? t('monitoring.status.scheduled')
                  : t('monitoring.status.operational')}
            </Badge>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => void load()}
              disabled={loading}
            >
              {t('monitoring.deliveries.refresh')}
            </Button>
          </div>
        </div>
      </div>

      <div className="msm-card space-y-4 p-6">
        <div>
          <h3 className="font-headline text-headline-sm text-primary">
            {t('monitoring.operatorMaintenance.serversTitle')}
          </h3>
          <p className="mt-1 text-xs text-on-surface-variant">
            {t('monitoring.operatorMaintenance.serversHint')}
          </p>
        </div>
        <div className="w-full sm:max-w-sm">
          <Dropdown
            value={serverId}
            onChange={setServerId}
            options={servers.map((server) => ({
              value: String(server.id),
              label: server.name,
              hint: t(`servers.status.${server.status ?? 'unknown'}`, {
                defaultValue: server.status ?? 'unknown',
              }),
            }))}
            placeholder={t('monitoring.operatorMaintenance.serverPlaceholder')}
            searchable={servers.length > 6}
            disabled={servers.length === 0}
            aria-label={t('monitoring.operatorMaintenance.serverPlaceholder')}
          />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            size="sm"
            className="gap-1.5"
            disabled={!selectedServer || Boolean(selectedServerWindow)}
            onClick={() => selectedServer && openServerForm(selectedServer, 'start')}
          >
            <Wrench className="h-3.5 w-3.5" aria-hidden="true" />
            {t('monitoring.servers.startAction')}
          </Button>
          <Button
            type="button"
            size="sm"
            variant="secondary"
            disabled={!selectedServer || Boolean(selectedServerWindow)}
            onClick={() => selectedServer && openServerForm(selectedServer, 'schedule')}
          >
            {t('monitoring.servers.scheduleAction')}
          </Button>
          {selectedServerWindow && (
            <>
              <Badge variant={selectedServerWindow.status === 'scheduled' ? 'info' : 'warning'}>
                {windowStatusLabel(selectedServerWindow)}
              </Badge>
              <span className="text-xs text-on-surface-variant">
                {selectedServerWindow.title || t('monitoring.badge.maintenance')}
                {' · '}
                {windowPeriod(selectedServerWindow)}
              </span>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => openWindowEnd(selectedServerWindow)}
              >
                <Power className="h-3.5 w-3.5" aria-hidden="true" />
                {windowActionLabel(selectedServerWindow)}
              </Button>
            </>
          )}
          {servers.length === 0 && (
            <span className="text-xs text-on-surface-variant">
              {t('monitoring.operatorMaintenance.noServers')}
            </span>
          )}
        </div>
      </div>

      <div className="msm-card space-y-4 p-6">
        <div>
          <h3 className="font-headline text-headline-sm text-primary">
            {t('monitoring.operatorMaintenance.nodesTitle')}
          </h3>
          <p className="mt-1 text-xs text-on-surface-variant">
            {t('monitoring.operatorMaintenance.nodesHint')}
          </p>
        </div>
        <div className="w-full sm:max-w-sm">
          <Dropdown
            value={nodeId}
            onChange={setNodeId}
            options={nodes.map((node) => ({
              value: String(node.id),
              label: node.name,
              hint: node.status,
            }))}
            placeholder={t('monitoring.operatorMaintenance.nodePlaceholder')}
            searchable={nodes.length > 6}
            disabled={nodes.length === 0}
            aria-label={t('monitoring.operatorMaintenance.nodePlaceholder')}
          />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            size="sm"
            className="gap-1.5"
            disabled={!selectedNode || Boolean(selectedNodeWindow)}
            onClick={() => selectedNode && openNodeForm(selectedNode, 'start')}
          >
            <Wrench className="h-3.5 w-3.5" aria-hidden="true" />
            {t('monitoring.servers.startAction')}
          </Button>
          <Button
            type="button"
            size="sm"
            variant="secondary"
            disabled={!selectedNode || Boolean(selectedNodeWindow)}
            onClick={() => selectedNode && openNodeForm(selectedNode, 'schedule')}
          >
            {t('monitoring.servers.scheduleAction')}
          </Button>
          {selectedNodeWindow && (
            <>
              <Badge variant={selectedNodeWindow.status === 'scheduled' ? 'info' : 'warning'}>
                {windowStatusLabel(selectedNodeWindow)}
              </Badge>
              <span className="text-xs text-on-surface-variant">
                {selectedNodeWindow.title || t('monitoring.badge.maintenance')}
                {' · '}
                {windowPeriod(selectedNodeWindow)}
              </span>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => openWindowEnd(selectedNodeWindow)}
              >
                <Power className="h-3.5 w-3.5" aria-hidden="true" />
                {windowActionLabel(selectedNodeWindow)}
              </Button>
            </>
          )}
          {nodes.length === 0 && (
            <span className="text-xs text-on-surface-variant">
              {t('monitoring.operatorMaintenance.noNodes')}
            </span>
          )}
        </div>
      </div>

      <div className="msm-card space-y-4 p-6">
        <div>
          <h3 className="font-headline text-headline-sm text-primary">
            {t('monitoring.operatorMaintenance.componentsTitle')}
          </h3>
          <p className="mt-1 text-xs text-on-surface-variant">
            {t('monitoring.operatorMaintenance.componentsHint')}
          </p>
        </div>
        <div className="space-y-2">
          {overview.components.map((component) => {
            const activeWindow = component.window ?? openWindowFor('component', component.key)
            const componentActive =
              component.maintenance || activeWindow?.status === 'active'
            const componentScheduled = !componentActive && activeWindow?.status === 'scheduled'
            const label = component.label
            const openForm = (mode: 'start' | 'schedule') =>
              setForm({
                target: { scope: 'component', id: component.key },
                label,
                mode,
                warningStart: t('monitoring.operatorMaintenance.componentWarning', { target: label }),
                warningSchedule: t('monitoring.operatorMaintenance.componentScheduleWarning', {
                  target: label,
                }),
              })
            return (
              <div
                key={component.key}
                className="flex flex-col gap-3 rounded-xl border border-outline-variant/35 bg-surface-container-low/80 px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold text-on-surface">{label}</span>
                    <Badge
                      variant={componentActive ? 'warning' : componentScheduled ? 'info' : 'success'}
                    >
                      {componentActive
                        ? t('monitoring.status.maintenance')
                        : componentScheduled
                          ? t('monitoring.status.scheduled')
                          : t('monitoring.status.operational')}
                    </Badge>
                  </div>
                  {activeWindow && (
                    <p className="text-xs text-on-surface-variant">
                      {activeWindow.title || t('monitoring.badge.maintenance')}
                      {' · '}
                      {windowPeriod(activeWindow)}
                    </p>
                  )}
                </div>
                <div className="flex flex-wrap gap-2">
                  {componentActive && activeWindow ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      onClick={() =>
                        setEndState({
                          kind: 'target',
                          target: { scope: 'component', id: component.key },
                          label,
                          description: t('monitoring.operatorMaintenance.componentEndDescription', {
                            target: label,
                          }),
                          mode: 'end',
                          showRestart: false,
                          showRestartServers: false,
                        })
                      }
                    >
                      <Power className="h-3.5 w-3.5" aria-hidden="true" />
                      {t('monitoring.maintenance.endAction')}
                    </Button>
                  ) : componentScheduled && activeWindow ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      onClick={() =>
                        setEndState({
                          kind: 'target',
                          target: { scope: 'component', id: component.key },
                          label,
                          description: t('monitoring.operatorMaintenance.windowCancelDescription'),
                          mode: 'cancel',
                          showRestart: false,
                          showRestartServers: false,
                        })
                      }
                    >
                      <Power className="h-3.5 w-3.5" aria-hidden="true" />
                      {t('monitoring.maintenance.cancelAction')}
                    </Button>
                  ) : (
                    <>
                      <Button
                        type="button"
                        size="sm"
                        className="gap-1.5"
                        onClick={() => openForm('start')}
                      >
                        <Wrench className="h-3.5 w-3.5" aria-hidden="true" />
                        {t('monitoring.servers.startAction')}
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="secondary"
                        onClick={() => openForm('schedule')}
                      >
                        {t('monitoring.servers.scheduleAction')}
                      </Button>
                    </>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      </div>

      <div className="msm-card space-y-4 p-6">
        <div>
          <h3 className="font-headline text-headline-sm text-primary">
            {t('monitoring.operatorMaintenance.panelTitle')}
          </h3>
          <p className="mt-1 text-xs text-on-surface-variant">
            {t('monitoring.operatorMaintenance.panelHint')}
          </p>
        </div>
        <div className="flex flex-col gap-3 rounded-xl border border-outline-variant/35 bg-surface-container-low/80 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-on-surface">
                {t('monitoring.operatorMaintenance.panelLabel')}
              </span>
              <Badge variant={panelActive ? 'warning' : panelScheduled ? 'info' : 'success'}>
                {panelActive
                  ? t('monitoring.status.maintenance')
                  : panelScheduled
                    ? t('monitoring.status.scheduled')
                    : t('monitoring.status.operational')}
              </Badge>
            </div>
            {panelWindow && (
              <p className="text-xs text-on-surface-variant">
                {panelWindow.title || t('monitoring.badge.maintenance')}
                {' · '}
                {windowPeriod(panelWindow)}
              </p>
            )}
          </div>
          <div className="flex flex-wrap gap-2">
            {panelWindow && (panelActive || panelScheduled) ? (
              <Button
                type="button"
                size="sm"
                variant="secondary"
                onClick={() => openWindowEnd(panelWindow)}
              >
                <Power className="h-3.5 w-3.5" aria-hidden="true" />
                {windowActionLabel(panelWindow)}
              </Button>
            ) : (
              <>
                <Button
                  type="button"
                  size="sm"
                  className="gap-1.5"
                  onClick={() =>
                    setForm({
                      target: { scope: 'panel' },
                      label: t('monitoring.operatorMaintenance.panelLabel'),
                      mode: 'start',
                      warningStart: t('monitoring.operatorMaintenance.panelWarning'),
                      warningSchedule: t('monitoring.operatorMaintenance.panelScheduleWarning'),
                    })
                  }
                >
                  <Wrench className="h-3.5 w-3.5" aria-hidden="true" />
                  {t('monitoring.servers.startAction')}
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() =>
                    setForm({
                      target: { scope: 'panel' },
                      label: t('monitoring.operatorMaintenance.panelLabel'),
                      mode: 'schedule',
                      warningStart: t('monitoring.operatorMaintenance.panelWarning'),
                      warningSchedule: t('monitoring.operatorMaintenance.panelScheduleWarning'),
                    })
                  }
                >
                  {t('monitoring.servers.scheduleAction')}
                </Button>
              </>
            )}
          </div>
        </div>
      </div>

      <div className="msm-card space-y-4 p-6">
        <div>
          <h3 className="font-headline text-headline-sm text-primary">
            {t('monitoring.operatorMaintenance.windowsTitle')}
          </h3>
          <p className="mt-1 text-xs text-on-surface-variant">
            {t('monitoring.operatorMaintenance.windowsHint')}
          </p>
        </div>
        {windows.length === 0 ? (
          <p className="text-sm text-on-surface-variant">
            {t('monitoring.operatorMaintenance.windowsEmpty')}
          </p>
        ) : (
          <div className="space-y-2">
            {windows.map((window) => (
              <div
                key={window.id}
                className="flex flex-col gap-3 rounded-xl border border-outline-variant/35 bg-surface-container-low/80 px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="min-w-0 space-y-1 text-xs">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant={window.status === 'scheduled' ? 'info' : 'warning'}>
                      {windowStatusLabel(window)}
                    </Badge>
                    <span className="text-sm font-semibold text-on-surface">
                      {windowTargetLabel(window)}
                    </span>
                    <span className="text-on-surface-variant">
                      {window.title || t('monitoring.badge.maintenance')}
                    </span>
                  </div>
                  <p className="text-on-surface-variant">{windowPeriod(window)}</p>
                  {window.public_reason && (
                    <p className="text-on-surface-variant">{window.public_reason}</p>
                  )}
                  {window.operator_note && (
                    <p className="text-on-surface-variant">
                      {t('monitoring.maintenance.operatorNote')}: {window.operator_note}
                    </p>
                  )}
                </div>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => openWindowEnd(window)}
                >
                  <Power className="h-3.5 w-3.5" aria-hidden="true" />
                  {windowActionLabel(window)}
                </Button>
              </div>
            ))}
          </div>
        )}
      </div>

      {form && (
        <MaintenanceDialog
          open
          mode={form.mode}
          targetLabel={form.label}
          warning={form.mode === 'start' ? form.warningStart : form.warningSchedule}
          showOperatorNote
          showShutdownServers={form.showShutdownServers}
          showRestartOnEnd={form.target.scope === 'server' || form.target.scope === 'node'}
          busy={busy}
          onClose={() => setForm(null)}
          onSubmit={(payload) => void handleSubmit(payload)}
        />
      )}

      {endState && (
        <EndMaintenanceDialog
          open
          mode={endState.mode}
          targetLabel={endState.label}
          description={endState.description}
          showRestart={endState.showRestart}
          showRestartServers={endState.showRestartServers}
          busy={busy}
          onClose={() => setEndState(null)}
          onSubmit={(payload) => void handleEnd(payload)}
        />
      )}
    </div>
  )
}

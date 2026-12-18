import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Pencil, Plus, Trash2 } from 'lucide-react'
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  Dropdown,
  Input,
  Spinner,
  Switch,
  Zustandsflaeche,
} from '@maunting/ui'
import { SanitizedApiError } from '@/api/client'
import {
  createOperatorTarget,
  createServerTarget,
  deleteOperatorTarget,
  deleteServerTarget,
  listOperatorTargets,
  listServerTargets,
  updateOperatorTarget,
  updateServerTarget,
  type MonitoringProbeType,
  type MonitoringScope,
  type MonitoringTarget,
  type MonitoringTargetPayload,
} from '@/api/monitoring'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'
import { parseOptionalInt } from './format'

const CUSTOMER_PROBES: MonitoringProbeType[] = [
  'http',
  'tcp',
  'udp_mapping',
  'process',
  'minecraft_status',
  'minecraft_query',
  'source_query',
]
const OPERATOR_PROBES: MonitoringProbeType[] = ['http', 'tcp']

interface TargetDialogProps {
  open: boolean
  scope: MonitoringScope
  target: MonitoringTarget | null
  busy: boolean
  onClose: () => void
  onSubmit: (payload: MonitoringTargetPayload) => void | Promise<void>
}

/** Dialog zum Anlegen und Bearbeiten eines Monitoring-Ziels. */
export function TargetDialog({
  open,
  scope,
  target,
  busy,
  onClose,
  onSubmit,
}: TargetDialogProps) {
  const { t } = useTranslation()
  const probes = scope === 'operator' ? OPERATOR_PROBES : CUSTOMER_PROBES
  const [name, setName] = useState('')
  const [probeType, setProbeType] = useState<MonitoringProbeType>('http')
  const [targetUrl, setTargetUrl] = useState('')
  const [targetHost, setTargetHost] = useState('')
  const [targetPort, setTargetPort] = useState('')
  const [interval, setIntervalValue] = useState('')
  const [timeout, setTimeoutValue] = useState('10')
  const [enabled, setEnabled] = useState(true)
  const [publicVisible, setPublicVisible] = useState(false)

  useEffect(() => {
    if (!open) return
    setName(target?.name ?? '')
    setProbeType((target?.probe_type as MonitoringProbeType | undefined) ?? 'http')
    setTargetUrl(target?.target_url ?? '')
    setTargetHost(target?.target_host ?? '')
    setTargetPort(target?.target_port != null ? String(target.target_port) : '')
    setIntervalValue(
      target?.check_interval_seconds != null ? String(target.check_interval_seconds) : '',
    )
    setTimeoutValue(String(target?.timeout_seconds ?? 10))
    setEnabled(target?.enabled ?? true)
    setPublicVisible(target?.public_visible ?? false)
  }, [open, target])

  const isHttp = probeType === 'http'
  const isProcess = probeType === 'process'
  const portRequired = probeType !== 'http' && probeType !== 'process'

  const submit = (event: React.FormEvent) => {
    event.preventDefault()
    const payload: MonitoringTargetPayload = {
      name: name.trim(),
      probe_type: probeType,
      target_url: isHttp ? targetUrl.trim() || null : null,
      target_host: !isHttp && !isProcess ? targetHost.trim() || null : null,
      target_port: portRequired ? parseOptionalInt(targetPort) : null,
      check_interval_seconds: parseOptionalInt(interval),
      timeout_seconds: parseOptionalInt(timeout) ?? 10,
      enabled,
      public_visible: publicVisible,
    }
    void onSubmit(payload)
  }

  return (
    <Dialog open={open} onOpenChange={(next) => { if (!next) onClose() }}>
      <DialogContent aria-label={t('monitoring.targets.dialogTitle')} className="max-h-[calc(100dvh-2rem)] overflow-y-auto">
        <form onSubmit={submit} className="space-y-4 p-6">
          <h2 className="pr-10 font-headline text-headline-sm text-primary">
            {target ? t('monitoring.targets.editTitle') : t('monitoring.targets.addTitle')}
          </h2>
          <Input
            label={t('monitoring.targets.nameLabel')}
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={120}
            disabled={busy}
            required
          />
          <div>
            <p className="mb-1 text-sm font-medium text-on-surface">
              {t('monitoring.targets.probeTypeLabel')}
            </p>
            <Dropdown
              value={probeType}
              onChange={(value) => setProbeType(value as MonitoringProbeType)}
              options={probes.map((probe) => ({
                value: probe,
                label: t(`monitoring.targets.probeTypes.${probe}`),
              }))}
              disabled={busy}
              aria-label={t('monitoring.targets.probeTypeLabel')}
            />
          </div>
          {isHttp && (
            <Input
              label={t('monitoring.targets.urlLabel')}
              type="url"
              placeholder="https://example.com/health"
              value={targetUrl}
              onChange={(event) => setTargetUrl(event.target.value)}
              maxLength={1024}
              disabled={busy}
              required
            />
          )}
          {!isHttp && !isProcess && (
            <Input
              label={t('monitoring.targets.hostLabel')}
              placeholder="example.com"
              value={targetHost}
              onChange={(event) => setTargetHost(event.target.value)}
              maxLength={255}
              disabled={busy}
              required={probeType !== 'udp_mapping'}
            />
          )}
          {portRequired && (
            <Input
              label={t('monitoring.targets.portLabel')}
              type="number"
              min={1}
              max={65535}
              value={targetPort}
              onChange={(event) => setTargetPort(event.target.value)}
              disabled={busy}
              required
            />
          )}
          <div className="grid grid-cols-2 gap-3">
            <Input
              label={t('monitoring.targets.intervalLabel')}
              type="number"
              min={1}
              max={86400}
              placeholder={t('monitoring.targets.inheritPlaceholder')}
              value={interval}
              onChange={(event) => setIntervalValue(event.target.value)}
              disabled={busy}
            />
            <Input
              label={t('monitoring.targets.timeoutLabel')}
              type="number"
              min={1}
              max={300}
              value={timeout}
              onChange={(event) => setTimeoutValue(event.target.value)}
              disabled={busy}
            />
          </div>
          <label className="flex items-center justify-between gap-3">
            <span className="text-sm font-medium text-on-surface">
              {t('monitoring.targets.enabledLabel')}
            </span>
            <Switch
              checked={enabled}
              onCheckedChange={setEnabled}
              disabled={busy}
              aria-label={t('monitoring.targets.enabledLabel')}
            />
          </label>
          <label className="flex items-center justify-between gap-3">
            <span>
              <span className="block text-sm font-medium text-on-surface">
                {t('monitoring.targets.publicVisibleLabel')}
              </span>
              <span className="block text-xs text-on-surface-variant">
                {t('monitoring.targets.publicVisibleHint')}
              </span>
            </span>
            <Switch
              checked={publicVisible}
              onCheckedChange={setPublicVisible}
              disabled={busy}
              aria-label={t('monitoring.targets.publicVisibleLabel')}
            />
          </label>
          <div className="flex justify-end gap-2 pt-1">
            <Button type="button" variant="ghost" onClick={onClose} disabled={busy}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" disabled={busy || !name.trim()}>
              {busy ? <Spinner /> : null}
              {t('common.save')}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}

interface TargetsPanelProps {
  scope: MonitoringScope
  serverId?: number
  canManage: boolean
}

/** Liste und Verwaltung der Ziele eines Servers oder der freien Betreiberziele. */
export function TargetsPanel({ scope, serverId, canManage }: TargetsPanelProps) {
  const { t } = useTranslation()
  const [targets, setTargets] = useState<MonitoringTarget[]>([])
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState(false)
  const [dialogOpen, setDialogOpen] = useState(false)
  const [editing, setEditing] = useState<MonitoringTarget | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    if (!canManage) return
    setLoading(true)
    setLoadError(false)
    try {
      const res =
        scope === 'operator'
          ? await listOperatorTargets()
          : await listServerTargets(serverId ?? 0)
      setTargets(Array.isArray(res) ? res : [])
    } catch (err: unknown) {
      setLoadError(true)
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.targets.loadFailed'))
    } finally {
      setLoading(false)
    }
  }, [canManage, scope, serverId, t])

  useEffect(() => {
    void load()
  }, [load])

  if (!canManage) return null

  const openCreate = () => {
    setEditing(null)
    setDialogOpen(true)
  }

  const openEdit = (target: MonitoringTarget) => {
    setEditing(target)
    setDialogOpen(true)
  }

  const handleSubmit = async (payload: MonitoringTargetPayload) => {
    setBusy(true)
    try {
      if (scope === 'operator') {
        if (editing) await updateOperatorTarget(editing.id, payload)
        else await createOperatorTarget(payload)
      } else if (serverId != null) {
        if (editing) await updateServerTarget(serverId, editing.id, payload)
        else await createServerTarget(serverId, payload)
      }
      toast.success(editing ? t('monitoring.targets.updated') : t('monitoring.targets.created'))
      setDialogOpen(false)
      setEditing(null)
      await load()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.targets.saveFailed'))
    } finally {
      setBusy(false)
    }
  }

  const handleDelete = async (target: MonitoringTarget) => {
    const ok = await confirm({
      title: t('monitoring.targets.deleteTitle'),
      message: t('monitoring.targets.deleteMessage', { name: target.name }),
      confirmText: t('common.delete'),
      danger: true,
    })
    if (!ok) return
    try {
      if (scope === 'operator') await deleteOperatorTarget(target.id)
      else if (serverId != null) await deleteServerTarget(serverId, target.id)
      toast.success(t('monitoring.targets.deleted'))
      await load()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.targets.deleteFailed'))
    }
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-on-surface-variant">{t('monitoring.targets.count', { count: targets.length })}</p>
        <Button type="button" size="sm" variant="secondary" onClick={openCreate} className="gap-1.5">
          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
          {t('monitoring.targets.addButton')}
        </Button>
      </div>

      {loading ? (
        <div className="flex justify-center py-2">
          <Spinner size="sm" className="text-primary" />
        </div>
      ) : loadError ? (
        <Zustandsflaeche
          art="fehler"
          titel={t('monitoring.targets.loadFailed')}
          erneutLabel={t('monitoring.retry')}
          onErneut={() => void load()}
        />
      ) : targets.length === 0 ? (
        <p className="text-xs text-on-surface-variant">{t('monitoring.targets.empty')}</p>
      ) : (
        <div className="space-y-2">
          {targets.map((target) => {
            const readOnly = scope === 'operator' && target.managed
            return (
              <div
                key={target.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-outline-variant/30 bg-surface-container-lowest/70 px-3 py-2 text-xs"
              >
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="font-medium text-on-surface">{target.name}</span>
                    <Badge variant="default">
                      {t(`monitoring.targets.probeTypes.${target.probe_type}`)}
                    </Badge>
                    {target.public_visible && (
                      <Badge variant="info">{t('monitoring.targets.visibleBadge')}</Badge>
                    )}
                    {!target.enabled && (
                      <Badge variant="default">{t('monitoring.targets.disabledBadge')}</Badge>
                    )}
                    {readOnly && (
                      <Badge variant="warning">{t('monitoring.targets.managedBadge')}</Badge>
                    )}
                    <Badge variant={target.last_status === 'ok' ? 'success' : 'default'}>
                      {t(`monitoring.targets.lastStatus.${target.last_status ?? 'unknown'}`, {
                        defaultValue: target.last_status ?? t('monitoring.status.unknown'),
                      })}
                    </Badge>
                  </div>
                  <p className="break-all font-mono text-on-surface-variant">
                    {target.probe_type === 'http'
                      ? target.target_url
                      : [target.target_host, target.target_port].filter(Boolean).join(':') || '—'}
                  </p>
                </div>
                {!readOnly && (
                  <div className="flex items-center gap-1">
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      onClick={() => openEdit(target)}
                      aria-label={t('monitoring.targets.editAction', { name: target.name })}
                    >
                      <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      className="text-status-destructive"
                      onClick={() => void handleDelete(target)}
                      aria-label={t('monitoring.targets.deleteAction', { name: target.name })}
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    </Button>
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}

      <TargetDialog
        open={dialogOpen}
        scope={scope}
        target={editing}
        busy={busy}
        onClose={() => {
          setDialogOpen(false)
          setEditing(null)
        }}
        onSubmit={handleSubmit}
      />
    </div>
  )
}

/** Betreiberbereich: freie Pruefziele anlegen und verwalten. */
export function OperatorTargetsSection() {
  const { t } = useTranslation()
  return (
    <div className="msm-card space-y-4 p-6">
      <div>
        <h2 className="font-headline text-headline-sm text-primary">
          {t('monitoring.targets.title')}
        </h2>
        <p className="mt-1 text-xs text-on-surface-variant">{t('monitoring.targets.operatorHint')}</p>
      </div>
      <TargetsPanel scope="operator" canManage />
    </div>
  )
}

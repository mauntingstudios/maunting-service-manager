import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Plus, Trash2 } from 'lucide-react'
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  Dropdown,
  Input,
  Spinner,
  Textarea,
  Zustandsflaeche,
} from '@maunting/ui'
import { SanitizedApiError } from '@/api/client'
import {
  addIncidentUpdate,
  createIncident,
  deleteIncident,
  listIncidents,
  type MonitoringIncident,
  type MonitoringIncidentImpact,
  type MonitoringIncidentStatus,
  type MonitoringScope,
} from '@/api/monitoring'
import { useHasPermission } from '@/hooks/useHasPermission'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'
import { formatZeitpunkt } from '@/lib/format'

const STATUSES: MonitoringIncidentStatus[] = ['investigating', 'identified', 'monitoring', 'resolved']
const IMPACTS: MonitoringIncidentImpact[] = ['none', 'minor', 'major', 'critical']

function statusBadgeVariant(status: MonitoringIncidentStatus) {
  if (status === 'resolved') return 'success' as const
  if (status === 'investigating') return 'warning' as const
  return 'info' as const
}

interface IncidentDialogProps {
  open: boolean
  scope: MonitoringScope
  busy: boolean
  onClose: () => void
  onSubmit: (payload: {
    title: string
    summary: string | null
    impact: MonitoringIncidentImpact
    status: MonitoringIncidentStatus
  }) => void | Promise<void>
}

function IncidentDialog({ open, scope, busy, onClose, onSubmit }: IncidentDialogProps) {
  const { t } = useTranslation()
  const [title, setTitle] = useState('')
  const [summary, setSummary] = useState('')
  const [impact, setImpact] = useState<MonitoringIncidentImpact>('minor')
  const [status, setStatus] = useState<MonitoringIncidentStatus>('investigating')

  useEffect(() => {
    if (!open) return
    setTitle('')
    setSummary('')
    setImpact('minor')
    setStatus('investigating')
  }, [open, scope])

  const submit = (event: React.FormEvent) => {
    event.preventDefault()
    void onSubmit({
      title: title.trim(),
      summary: summary.trim() || null,
      impact,
      status,
    })
  }

  return (
    <Dialog open={open} onOpenChange={(next) => { if (!next) onClose() }}>
      <DialogContent aria-label={t('monitoring.incidents.addTitle')} className="max-h-[calc(100dvh-2rem)] overflow-y-auto">
        <form onSubmit={submit} className="space-y-4 p-6">
          <h2 className="pr-10 font-headline text-headline-sm text-primary">
            {t('monitoring.incidents.addTitle')}
          </h2>
          <Input
            label={t('monitoring.incidents.titleLabel')}
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            maxLength={200}
            disabled={busy}
            required
          />
          <Textarea
            label={t('monitoring.incidents.summaryLabel')}
            value={summary}
            onChange={(event) => setSummary(event.target.value)}
            maxLength={2000}
            rows={3}
            disabled={busy}
          />
          <div className="grid grid-cols-2 gap-3">
            <div>
              <p className="mb-1 text-sm font-medium text-on-surface">
                {t('monitoring.incidents.impactLabel')}
              </p>
              <Dropdown
                value={impact}
                onChange={(value) => setImpact(value as MonitoringIncidentImpact)}
                options={IMPACTS.map((item) => ({
                  value: item,
                  label: t(`monitoring.incidents.impacts.${item}`),
                }))}
                disabled={busy}
                aria-label={t('monitoring.incidents.impactLabel')}
              />
            </div>
            <div>
              <p className="mb-1 text-sm font-medium text-on-surface">
                {t('monitoring.incidents.statusLabel')}
              </p>
              <Dropdown
                value={status}
                onChange={(value) => setStatus(value as MonitoringIncidentStatus)}
                options={STATUSES.map((item) => ({
                  value: item,
                  label: t(`monitoring.incidents.statuses.${item}`),
                }))}
                disabled={busy}
                aria-label={t('monitoring.incidents.statusLabel')}
              />
            </div>
          </div>
          <div className="flex justify-end gap-2 pt-1">
            <Button type="button" variant="ghost" onClick={onClose} disabled={busy}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" disabled={busy || !title.trim()}>
              {busy ? <Spinner /> : null}
              {t('common.save')}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}

interface IncidentUpdateDialogProps {
  open: boolean
  incident: MonitoringIncident | null
  busy: boolean
  onClose: () => void
  onSubmit: (payload: { status: MonitoringIncidentStatus; message: string | null }) => void | Promise<void>
}

function IncidentUpdateDialog({
  open,
  incident,
  busy,
  onClose,
  onSubmit,
}: IncidentUpdateDialogProps) {
  const { t } = useTranslation()
  const [status, setStatus] = useState<MonitoringIncidentStatus>('investigating')
  const [message, setMessage] = useState('')

  useEffect(() => {
    if (!open) return
    setStatus(incident?.status ?? 'investigating')
    setMessage('')
  }, [open, incident])

  const submit = (event: React.FormEvent) => {
    event.preventDefault()
    void onSubmit({ status, message: message.trim() || null })
  }

  return (
    <Dialog open={open} onOpenChange={(next) => { if (!next) onClose() }}>
      <DialogContent aria-label={t('monitoring.incidents.updateTitle')} className="max-h-[calc(100dvh-2rem)] overflow-y-auto">
        <form onSubmit={submit} className="space-y-4 p-6">
          <h2 className="pr-10 font-headline text-headline-sm text-primary">
            {t('monitoring.incidents.updateTitle')}
          </h2>
          <div>
            <p className="mb-1 text-sm font-medium text-on-surface">
              {t('monitoring.incidents.statusLabel')}
            </p>
            <Dropdown
              value={status}
              onChange={(value) => setStatus(value as MonitoringIncidentStatus)}
              options={STATUSES.map((item) => ({
                value: item,
                label: t(`monitoring.incidents.statuses.${item}`),
              }))}
              disabled={busy}
              aria-label={t('monitoring.incidents.statusLabel')}
            />
          </div>
          <Textarea
            label={t('monitoring.incidents.messageLabel')}
            placeholder={t('monitoring.incidents.messagePlaceholder')}
            value={message}
            onChange={(event) => setMessage(event.target.value)}
            maxLength={2000}
            rows={3}
            disabled={busy}
          />
          <div className="flex justify-end gap-2 pt-1">
            <Button type="button" variant="ghost" onClick={onClose} disabled={busy}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" disabled={busy}>
              {busy ? <Spinner /> : null}
              {t('common.save')}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** Vorfaeelle: Liste, manuelles Anlegen und Status-Updates fuer Kunden/Betreiber. */
export function IncidentsSection({ scope }: { scope: MonitoringScope }) {
  const { t, i18n } = useTranslation()
  const [incidents, setIncidents] = useState<MonitoringIncident[]>([])
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState(false)
  const [createOpen, setCreateOpen] = useState(false)
  const [updateTarget, setUpdateTarget] = useState<MonitoringIncident | null>(null)
  const [deletingId, setDeletingId] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const canManage = useHasPermission(
    scope === 'operator' ? 'monitoring.operator.manage' : 'monitoring.status_page.manage',
  )

  const load = useCallback(async () => {
    setLoading(true)
    setLoadError(false)
    try {
      const res = await listIncidents(scope)
      setIncidents(Array.isArray(res) ? res : [])
    } catch (err: unknown) {
      setLoadError(true)
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.incidents.loadFailed'))
    } finally {
      setLoading(false)
    }
  }, [scope, t])

  useEffect(() => {
    void load()
  }, [load])

  const handleCreate = async (payload: {
    title: string
    summary: string | null
    impact: MonitoringIncidentImpact
    status: MonitoringIncidentStatus
  }) => {
    setBusy(true)
    try {
      await createIncident({ scope, ...payload })
      toast.success(t('monitoring.incidents.created'))
      setCreateOpen(false)
      await load()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.incidents.saveFailed'))
    } finally {
      setBusy(false)
    }
  }

  const handleUpdate = async (payload: {
    status: MonitoringIncidentStatus
    message: string | null
  }) => {
    if (!updateTarget) return
    setBusy(true)
    try {
      await addIncidentUpdate(updateTarget.id, payload)
      toast.success(t('monitoring.incidents.updated'))
      setUpdateTarget(null)
      await load()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.incidents.saveFailed'))
    } finally {
      setBusy(false)
    }
  }

  const handleDelete = async (incident: MonitoringIncident) => {
    const ok = await confirm({
      title: t('monitoring.incidents.deleteTitle'),
      message: t('monitoring.incidents.deleteMessage', { title: incident.title }),
      confirmText: t('common.delete'),
      danger: true,
    })
    if (!ok) return
    setDeletingId(incident.id)
    try {
      await deleteIncident(incident.id)
      toast.success(t('monitoring.incidents.deleted'))
      await load()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.incidents.deleteFailed'))
    } finally {
      setDeletingId(null)
    }
  }

  return (
    <div className="msm-card space-y-4 p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="font-headline text-headline-sm text-primary">
            {t('monitoring.incidents.title')}
          </h2>
          <p className="mt-1 text-xs text-on-surface-variant">
            {t(scope === 'operator' ? 'monitoring.incidents.operatorHint' : 'monitoring.incidents.customerHint')}
          </p>
        </div>
        <Button type="button" size="sm" onClick={() => setCreateOpen(true)} className="gap-1.5">
          <Plus className="h-4 w-4" aria-hidden="true" />
          {t('monitoring.incidents.addButton')}
        </Button>
      </div>

      {loading ? (
        <div className="flex justify-center py-6">
          <Spinner className="text-primary" />
        </div>
      ) : loadError ? (
        <Zustandsflaeche
          art="fehler"
          titel={t('monitoring.incidents.loadFailed')}
          erneutLabel={t('monitoring.retry')}
          onErneut={() => void load()}
        />
      ) : incidents.length === 0 ? (
        <p className="py-2 text-sm text-on-surface-variant">{t('monitoring.incidents.empty')}</p>
      ) : (
        <div className="space-y-3">
          {incidents.map((incident) => (
            <div
              key={incident.id}
              className="rounded-xl border border-outline-variant/30 bg-surface-container-lowest/70 p-4"
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <h3 className="font-medium text-on-surface">{incident.title}</h3>
                    <Badge variant={statusBadgeVariant(incident.status)}>
                      {t(`monitoring.incidents.statuses.${incident.status}`)}
                    </Badge>
                    <Badge variant="default">
                      {t(`monitoring.incidents.impacts.${incident.impact}`)}
                    </Badge>
                    {incident.is_automatic && (
                      <Badge variant="info">{t('monitoring.incidents.automaticBadge')}</Badge>
                    )}
                  </div>
                  {incident.summary && (
                    <p className="text-sm text-on-surface-variant">{incident.summary}</p>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    onClick={() => setUpdateTarget(incident)}
                    disabled={deletingId === incident.id}
                  >
                    {t('monitoring.incidents.updateAction')}
                  </Button>
                  {canManage && (
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      className="text-status-destructive"
                      onClick={() => void handleDelete(incident)}
                      disabled={deletingId === incident.id}
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                      {t('common.delete')}
                    </Button>
                  )}
                </div>
              </div>
              {incident.updates.length > 0 && (
                <ol className="mt-3 space-y-1.5 border-l-2 border-outline-variant/40 pl-3 text-xs">
                  {incident.updates.map((update) => (
                    <li key={update.id}>
                      <span className="font-medium text-on-surface">
                        {t(`monitoring.incidents.statuses.${update.status}`)}
                      </span>
                      {update.message ? (
                        <span className="text-on-surface-variant"> — {update.message}</span>
                      ) : null}
                      {update.created_at && (
                        <span className="ml-2 text-on-surface-variant/70">
                          {formatZeitpunkt(new Date(update.created_at), i18n.language)}
                        </span>
                      )}
                    </li>
                  ))}
                </ol>
              )}
            </div>
          ))}
        </div>
      )}

      <IncidentDialog
        open={createOpen}
        scope={scope}
        busy={busy}
        onClose={() => setCreateOpen(false)}
        onSubmit={handleCreate}
      />
      <IncidentUpdateDialog
        open={updateTarget !== null}
        incident={updateTarget}
        busy={busy}
        onClose={() => setUpdateTarget(null)}
        onSubmit={handleUpdate}
      />
    </div>
  )
}

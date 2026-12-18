import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Checkbox, DateTimePicker, Dialog, DialogContent, Input, Spinner, Switch, Textarea } from '@maunting/ui'
import type { MaintenanceSchedulePayload, MaintenanceStartPayload } from '@/api/monitoring'

export interface MaintenanceDialogProps {
  open: boolean
  mode: 'start' | 'schedule'
  targetLabel: string
  warning: string
  showOperatorNote?: boolean
  showShutdownServers?: boolean
  showRestartOnEnd?: boolean
  busy?: boolean
  onClose: () => void
  onSubmit: (payload: MaintenanceStartPayload | MaintenanceSchedulePayload) => void | Promise<void>
}

function toIso(value: string): string | null {
  if (!value) return null
  const datum = new Date(value)
  if (Number.isNaN(datum.getTime())) return null
  return datum.toISOString()
}

/** Gemeinsamer Dialog für Wartung starten und planen (Kunde und Betreiber). */
export function MaintenanceDialog({
  open,
  mode,
  targetLabel,
  warning,
  showOperatorNote = false,
  showShutdownServers = false,
  showRestartOnEnd = false,
  busy = false,
  onClose,
  onSubmit,
}: MaintenanceDialogProps) {
  const { t, i18n } = useTranslation()
  const pickerLocale = i18n.language?.startsWith('de') ? 'de' : 'en'
  const [title, setTitle] = useState('')
  const [publicReason, setPublicReason] = useState('')
  const [operatorNote, setOperatorNote] = useState('')
  const [startsAt, setStartsAt] = useState('')
  const [endsAt, setEndsAt] = useState('')
  const [restartOnEnd, setRestartOnEnd] = useState(false)
  const [shutdownServers, setShutdownServers] = useState(false)
  const [noEndConfirmed, setNoEndConfirmed] = useState(false)

  useEffect(() => {
    if (!open) return
    setTitle('')
    setPublicReason('')
    setOperatorNote('')
    setStartsAt('')
    setEndsAt('')
    setRestartOnEnd(false)
    setShutdownServers(false)
    setNoEndConfirmed(false)
  }, [open])

  const startsIso = toIso(startsAt)
  const endsIso = toIso(endsAt)
  const scheduleInvalid = mode === 'schedule' && !startsIso
  const needsNoEndConfirm = !endsIso
  const submitDisabled = busy || scheduleInvalid || (needsNoEndConfirm && !noEndConfirmed)

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault()
    if (scheduleInvalid || (needsNoEndConfirm && !noEndConfirmed)) return
    const payload: MaintenanceStartPayload & { starts_at?: string } = {
      title: title.trim() || null,
      public_reason: publicReason.trim() || null,
      ends_at: toIso(endsAt),
      restart_on_end: restartOnEnd,
    }
    if (showOperatorNote) payload.operator_note = operatorNote.trim() || null
    if (showShutdownServers) payload.shutdown_servers = shutdownServers
    if (mode === 'schedule' && startsIso) payload.starts_at = startsIso
    void onSubmit(payload)
  }

  const heading = mode === 'start' ? t('monitoring.maintenance.startTitle') : t('monitoring.maintenance.scheduleTitle')

  return (
    <Dialog open={open} onOpenChange={(next) => { if (!next) onClose() }}>
      <DialogContent aria-label={heading} className="max-h-[calc(100dvh-2rem)] overflow-y-auto">
        <form onSubmit={handleSubmit} className="space-y-4 p-6">
          <div className="pr-10">
            <h2 className="font-headline text-headline-sm text-primary">{heading}</h2>
            <p className="mt-1 text-sm text-on-surface-variant">{warning}</p>
            <p className="mt-1 text-xs text-on-surface-variant">
              {t('monitoring.maintenance.targetLabel', { target: targetLabel })}
            </p>
          </div>
          {mode === 'schedule' && (
            <div>
              <span className="mb-1.5 block text-sm font-medium text-foreground">
                {t('monitoring.maintenance.startsAt')}
              </span>
              <DateTimePicker
                aria-label={t('monitoring.maintenance.startsAt')}
                value={startsAt}
                onChange={setStartsAt}
                locale={pickerLocale}
                disabled={busy}
              />
            </div>
          )}
          <div>
            <span className="mb-1.5 block text-sm font-medium text-foreground">
              {t('monitoring.maintenance.endsAt')}
            </span>
            <DateTimePicker
              aria-label={t('monitoring.maintenance.endsAt')}
              value={endsAt}
              onChange={(value) => {
                setEndsAt(value)
                if (toIso(value)) setNoEndConfirmed(false)
              }}
              locale={pickerLocale}
              disabled={busy}
            />
          </div>
          {needsNoEndConfirm && (
            <div className="space-y-2 rounded-xl border border-status-warning/35 bg-status-warning/10 p-3">
              <p className="text-xs leading-relaxed text-on-surface-variant">
                {t('monitoring.maintenance.noEndWarning')}
              </p>
              <label className="flex items-start gap-2.5 text-sm text-on-surface">
                <Checkbox
                  className="mt-0.5"
                  checked={noEndConfirmed}
                  onCheckedChange={setNoEndConfirmed}
                  disabled={busy}
                  aria-label={t('monitoring.maintenance.noEndConfirm')}
                />
                <span>{t('monitoring.maintenance.noEndConfirm')}</span>
              </label>
            </div>
          )}
          <Input
            label={t('monitoring.maintenance.titleField')}
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            maxLength={160}
            disabled={busy}
            placeholder={t('monitoring.maintenance.titlePlaceholder')}
          />
          <Textarea
            label={t('monitoring.maintenance.publicReason')}
            value={publicReason}
            onChange={(event) => setPublicReason(event.target.value)}
            maxLength={500}
            rows={2}
            disabled={busy}
          />
          {showOperatorNote && (
            <Textarea
              label={t('monitoring.maintenance.operatorNote')}
              value={operatorNote}
              onChange={(event) => setOperatorNote(event.target.value)}
              maxLength={500}
              rows={2}
              disabled={busy}
            />
          )}
          {showRestartOnEnd && (
            <label className="flex items-center justify-between gap-3">
              <span className="text-sm font-medium text-on-surface">
                {t('monitoring.maintenance.restartOnEnd')}
              </span>
              <Switch
                checked={restartOnEnd}
                onCheckedChange={setRestartOnEnd}
                disabled={busy}
                aria-label={t('monitoring.maintenance.restartOnEnd')}
              />
            </label>
          )}
          {showShutdownServers && (
            <label className="flex items-center justify-between gap-3">
              <span>
                <span className="block text-sm font-medium text-on-surface">
                  {t('monitoring.maintenance.shutdownServers')}
                </span>
                <span className="block text-xs text-on-surface-variant">
                  {t('monitoring.maintenance.shutdownServersHint')}
                </span>
              </span>
              <Switch
                checked={shutdownServers}
                onCheckedChange={setShutdownServers}
                disabled={busy}
                aria-label={t('monitoring.maintenance.shutdownServers')}
              />
            </label>
          )}
          <div className="flex justify-end gap-2 pt-1">
            <Button type="button" variant="ghost" onClick={onClose} disabled={busy}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" disabled={submitDisabled}>
              {busy ? <Spinner /> : null}
              {mode === 'start'
                ? t('monitoring.maintenance.startNow')
                : t('monitoring.maintenance.scheduleAction')}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}

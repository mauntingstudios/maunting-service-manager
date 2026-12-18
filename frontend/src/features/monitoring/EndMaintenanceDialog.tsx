import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Dialog, DialogContent, Spinner, Switch } from '@maunting/ui'
import type { MaintenanceEndPayload } from '@/api/monitoring'

export interface EndMaintenanceDialogProps {
  open: boolean
  mode?: 'end' | 'cancel'
  targetLabel: string
  description: string
  showRestart?: boolean
  showRestartServers?: boolean
  restartLabel?: string
  restartServersLabel?: string
  busy?: boolean
  onClose: () => void
  onSubmit: (payload: MaintenanceEndPayload) => void | Promise<void>
}

/** Wartung beenden oder eine geplante Wartung absagen. */
export function EndMaintenanceDialog({
  open,
  mode = 'end',
  targetLabel,
  description,
  showRestart = true,
  showRestartServers = false,
  restartLabel,
  restartServersLabel,
  busy = false,
  onClose,
  onSubmit,
}: EndMaintenanceDialogProps) {
  const { t } = useTranslation()
  const [restart, setRestart] = useState(false)
  const [restartServers, setRestartServers] = useState(false)

  useEffect(() => {
    if (!open) return
    setRestart(false)
    setRestartServers(false)
  }, [open])

  const heading = mode === 'cancel' ? t('monitoring.maintenance.cancelTitle') : t('monitoring.maintenance.endTitle')
  const restartText = restartLabel ?? t('monitoring.maintenance.restartAfterEnd')
  const restartServersText = restartServersLabel ?? t('monitoring.maintenance.restartServers')

  return (
    <Dialog open={open} onOpenChange={(next) => { if (!next) onClose() }}>
      <DialogContent aria-label={heading} className="max-h-[calc(100dvh-2rem)] overflow-y-auto">
        <form
          onSubmit={(event) => {
            event.preventDefault()
            const payload: MaintenanceEndPayload = { restart }
            if (showRestartServers) payload.restart_servers = restartServers
            void onSubmit(payload)
          }}
          className="space-y-4 p-6"
        >
          <div className="pr-10">
            <h2 className="font-headline text-headline-sm text-primary">{heading}</h2>
            <p className="mt-1 text-sm text-on-surface-variant">{description}</p>
            <p className="mt-1 text-xs text-on-surface-variant">
              {t('monitoring.maintenance.targetLabel', { target: targetLabel })}
            </p>
          </div>
          {mode === 'end' && showRestart && (
            <label className="flex items-center justify-between gap-3">
              <span className="text-sm font-medium text-on-surface">{restartText}</span>
              <Switch
                checked={restart}
                onCheckedChange={setRestart}
                disabled={busy}
                aria-label={restartText}
              />
            </label>
          )}
          {mode === 'end' && showRestartServers && (
            <label className="flex items-center justify-between gap-3">
              <span className="text-sm font-medium text-on-surface">{restartServersText}</span>
              <Switch
                checked={restartServers}
                onCheckedChange={setRestartServers}
                disabled={busy}
                aria-label={restartServersText}
              />
            </label>
          )}
          <div className="flex justify-end gap-2 pt-1">
            <Button type="button" variant="ghost" onClick={onClose} disabled={busy}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" disabled={busy}>
              {busy ? <Spinner /> : null}
              {mode === 'cancel' ? t('monitoring.maintenance.cancelAction') : t('monitoring.maintenance.endAction')}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}

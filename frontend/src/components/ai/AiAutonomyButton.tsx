import { useCallback, useEffect, useRef, useState } from 'react'
import { ShieldAlert, Zap } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { aiApi, type AiAutonomyGrant } from '@/api/ai'
import { SanitizedApiError } from '@/api/client'
import { Ankerfenster, Switch } from '@maunting/ui'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'

/**
 * Panelweiter Schalter für den autonomen Modus.
 *
 * Gilt immer für das gesamte Konto/Panel (`server_id: null`). Das Stundenlimit
 * wird zentral in den Panel-Einstellungen unter „KI-Agenten- & Sicherheitsgrenzen“
 * verwaltet.
 */
export interface ServerOption {
  id: number
  name: string
}

export function AiAutonomyButton({
  disabled = false,
  bereich = 'panel',
}: {
  servers?: ServerOption[]
  disabled?: boolean
  /** `docs` blendet nur den Hinweistext auf Dokumente um. */
  bereich?: 'panel' | 'docs'
}) {
  const { t } = useTranslation()
  const nurPanel = bereich === 'docs'
  const [open, setOpen] = useState(false)
  const [grants, setGrants] = useState<AiAutonomyGrant[]>([])
  const [busy, setBusy] = useState(false)
  const triggerRef = useRef<HTMLButtonElement | null>(null)

  const grant = grants.find((row) => row.server_id === null) ?? null
  const enabled = Boolean(grant?.enabled)

  const load = useCallback(async () => {
    try {
      setGrants(await aiApi.listAutonomyGrants())
    } catch {
      setGrants([])
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const save = async (nextEnabled: boolean) => {
    if (nextEnabled && !enabled) {
      const accepted = await confirm({
        title: t(nurPanel ? 'ai.autonomy.docsConfirmTitle' : 'ai.autonomy.confirmTitle'),
        message: t(nurPanel ? 'ai.autonomy.docsConfirmPanel' : 'ai.autonomy.confirmPanel'),
        confirmText: t('ai.autonomy.enable'),
        danger: true,
      })
      if (!accepted) return
    }
    if (!nextEnabled && enabled) {
      const accepted = await confirm({
        title: t(nurPanel ? 'ai.autonomy.docsDisableTitle' : 'ai.autonomy.disableTitle'),
        message: t(nurPanel ? 'ai.autonomy.docsDisablePanel' : 'ai.autonomy.disablePanel'),
        confirmText: t('ai.autonomy.disable'),
      })
      if (!accepted) return
    }
    setBusy(true)
    try {
      const saved = await aiApi.saveAutonomyGrant({
        server_id: null,
        enabled: nextEnabled,
      })
      setGrants((current) => [
        ...current.filter((row) => row.server_id !== null),
        saved,
      ])
      toast.success(t('ai.autonomy.saved'))
    } catch (error: unknown) {
      toast.error(error instanceof SanitizedApiError ? error.message : t('ai.autonomy.error'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <button
        type="button"
        ref={triggerRef}
        disabled={disabled}
        onClick={() => setOpen((current) => !current)}
        aria-expanded={open}
        aria-label={t('ai.autonomy.title')}
        className={`flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
          enabled
            ? 'border-status-warning/50 bg-status-warning/10 text-status-warning'
            : 'border-outline-variant/40 text-on-surface-variant hover:text-on-surface'
        }`}
      >
        <Zap className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <span className="hidden sm:inline">{t('ai.autonomy.short')}</span>
      </button>

      <Ankerfenster
        offen={open}
        onSchliessen={() => setOpen(false)}
        anker={triggerRef}
        label={t('ai.autonomy.title')}
        ausrichtung="ende"
        className="w-[min(20rem,calc(100vw-2rem))]"
      >
        <h3 className="text-sm font-semibold text-on-surface">{t('ai.autonomy.title')}</h3>
        <p className="mt-1 text-xs leading-5 text-on-surface-variant">
          {t(nurPanel ? 'ai.autonomy.docsDescription' : 'ai.autonomy.descriptionPanel')}
        </p>

        <div className="mt-3 flex items-center justify-between gap-3">
          <span className="text-sm text-on-surface">{t('ai.autonomy.toggle')}</span>
          <Switch
            checked={enabled}
            disabled={busy}
            onCheckedChange={(next) => void save(next)}
            aria-label={t('ai.autonomy.toggle')}
          />
        </div>

        {enabled && (
          <p className="mt-2 text-xs text-on-surface-variant">
            {t(nurPanel ? 'ai.autonomy.docsBudgetHint' : 'ai.autonomy.budgetHint', {
              used: grant?.used_last_hour ?? 0,
            })}
          </p>
        )}

        <p className="mt-3 flex gap-2 rounded-lg border border-status-warning/30 bg-status-warning/10 p-2.5 text-xs leading-5 text-status-warning">
          <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          {t(nurPanel ? 'ai.autonomy.docsBoundary' : 'ai.autonomy.boundary')}
        </p>
      </Ankerfenster>
    </>
  )
}

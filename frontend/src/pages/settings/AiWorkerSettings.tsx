import { useEffect, useState } from 'react'
import { Bot, ChevronDown } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { aiApi, type AiToolMode, type AiWorkerPolicy } from '@/api/ai'
import { SanitizedApiError } from '@/api/client'
import { Button, Dropdown, NumberStepper } from '@maunting/ui'
import { toast } from '@/stores/toastStore'

type Entwurf = {
  workers: number
  rounds: number
  readRounds: number
  writeRounds: number
  sameToolCalls: number
  pollingCalls: number
  autonomyActions: number
  toolMode: AiToolMode
}

function ausPolicy(policy: AiWorkerPolicy): Entwurf {
  return {
    workers: policy.max_parallel_workers,
    rounds: policy.rounds_per_worker,
    readRounds: policy.read_rounds_per_run,
    writeRounds: policy.write_rounds_per_run,
    sameToolCalls: policy.max_same_tool_calls,
    pollingCalls: policy.max_polling_calls,
    autonomyActions: policy.autonomy_default_max_actions_per_hour,
    toolMode: policy.tool_mode === 'code_mode' ? 'code_mode' : 'legacy',
  }
}

/**
 * Zentrale Betreiber-Deckel für Worker, Agenten-Loops, Schleifenschutz und
 * den Standardwert des autonomen Modus. Alle Grenzen gelten panelweit und
 * werden aus `services/ai_worker_limits.py` geliefert.
 */
export function AiWorkerSettings({ canWrite, embedded = false }: { canWrite: boolean; embedded?: boolean }) {
  const { t } = useTranslation()
  const [state, setState] = useState<AiWorkerPolicy | null>(null)
  const [entwurf, setEntwurf] = useState<Entwurf | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let active = true
    aiApi.getWorkerPolicy()
      .then((policy) => {
        if (!active) return
        setState(policy)
        setEntwurf(ausPolicy(policy))
      })
      .catch(() => { if (active) toast.error(t('aiSettings.worker.errors.load')) })
    return () => { active = false }
  }, [t])

  const speichern = async () => {
    if (!canWrite || busy || !entwurf) return
    setBusy(true)
    try {
      const policy = await aiApi.setWorkerPolicy({
        max_parallel_workers: entwurf.workers,
        rounds_per_worker: entwurf.rounds,
        read_rounds_per_run: entwurf.readRounds,
        write_rounds_per_run: entwurf.writeRounds,
        max_same_tool_calls: entwurf.sameToolCalls,
        max_polling_calls: entwurf.pollingCalls,
        autonomy_default_max_actions_per_hour: entwurf.autonomyActions,
        tool_mode: entwurf.toolMode,
      })
      setState(policy)
      setEntwurf(ausPolicy(policy))
      toast.success(t('aiSettings.worker.saved'))
    } catch (error: unknown) {
      toast.error(
        error instanceof SanitizedApiError ? error.message : t('aiSettings.worker.errors.save'),
      )
    } finally {
      setBusy(false)
    }
  }

  if (!state || !entwurf) return null

  const orig = ausPolicy(state)
  const veraendert = (Object.keys(orig) as (keyof Entwurf)[]).some(
    (key) => entwurf[key] !== orig[key],
  )

  const felder: {
    key: keyof Entwurf
    label: string
    hint: string
    min: number
    max: number
  }[] = [
    {
      key: 'workers',
      label: t('aiSettings.worker.maxParallel'),
      hint: t('aiSettings.worker.maxParallelHint'),
      min: state.min_workers,
      max: state.max_workers,
    },
    {
      key: 'rounds',
      label: t('aiSettings.worker.roundsPerWorker'),
      hint: t('aiSettings.worker.roundsHint'),
      min: state.min_rounds,
      max: state.max_rounds,
    },
    {
      key: 'readRounds',
      label: t('aiSettings.worker.readRounds'),
      hint: t('aiSettings.worker.readRoundsHint'),
      min: state.min_read_rounds,
      max: state.max_read_rounds,
    },
    {
      key: 'writeRounds',
      label: t('aiSettings.worker.writeRounds'),
      hint: t('aiSettings.worker.writeRoundsHint'),
      min: state.min_write_rounds,
      max: state.max_write_rounds,
    },
    {
      key: 'sameToolCalls',
      label: t('aiSettings.worker.sameToolCalls'),
      hint: t('aiSettings.worker.sameToolCallsHint'),
      min: state.min_same_tool_calls,
      max: state.max_same_tool_calls_limit,
    },
    {
      key: 'pollingCalls',
      label: t('aiSettings.worker.pollingCalls'),
      hint: t('aiSettings.worker.pollingCallsHint'),
      min: state.min_polling_calls,
      max: state.max_polling_calls_limit,
    },
    {
      key: 'autonomyActions',
      label: t('aiSettings.worker.autonomyActions'),
      hint: t('aiSettings.worker.autonomyActionsHint'),
      min: state.min_autonomy_actions,
      max: state.max_autonomy_actions,
    },
  ]

  const limitGrid = (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
      {felder.map((feld) => (
        <label key={feld.key} className="space-y-1.5">
          <span className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
            {feld.label}
          </span>
          <NumberStepper
            value={String(entwurf[feld.key])}
            min={feld.min}
            max={feld.max}
            onValueChange={(wert) => {
              const zahl = Number(wert)
              if (Number.isFinite(zahl)) {
                setEntwurf((jetzt) => (jetzt ? { ...jetzt, [feld.key]: zahl } : jetzt))
              }
            }}
            disabled={!canWrite || busy}
            aria-label={feld.label}
          />
          <span className="msm-field-help block">{feld.hint}</span>
        </label>
      ))}
    </div>
  )

  const content = (
    <>
      <div className="space-y-3 rounded-xl border border-outline-variant/25 bg-surface-container-low/40 p-4">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div className="space-y-1">
            <span className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
              {t('aiSettings.worker.toolMode')}
            </span>
            <p className="max-w-2xl text-xs text-on-surface-variant">
              {t('aiSettings.worker.toolModeHint')}
            </p>
          </div>
          <div className="w-full shrink-0 sm:w-72">
            <Dropdown
              value={entwurf.toolMode}
              onChange={(wert) => {
                if (wert === 'legacy' || wert === 'code_mode') {
                  setEntwurf((jetzt) => (jetzt ? { ...jetzt, toolMode: wert } : jetzt))
                }
              }}
              disabled={!canWrite || busy}
              aria-label={t('aiSettings.worker.toolMode')}
              options={[
                { value: 'legacy', label: t('aiSettings.worker.toolModeLegacyLabel') },
                { value: 'code_mode', label: t('aiSettings.worker.toolModeCodeLabel') },
              ]}
            />
          </div>
        </div>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <div className="rounded-lg border border-outline-variant/20 bg-surface-container/40 p-3">
            <p className="text-xs font-semibold text-on-surface">
              {t('aiSettings.worker.toolModeLegacyLabel')}
            </p>
            <p className="mt-1 text-xs leading-relaxed text-on-surface-variant">
              {t('aiSettings.worker.toolModeLegacyDesc')}
            </p>
          </div>
          <div className="rounded-lg border border-outline-variant/20 bg-surface-container/40 p-3">
            <p className="text-xs font-semibold text-on-surface">
              {t('aiSettings.worker.toolModeCodeLabel')}
            </p>
            <p className="mt-1 text-xs leading-relaxed text-on-surface-variant">
              {t('aiSettings.worker.toolModeCodeDesc')}
            </p>
          </div>
        </div>
        <p className="text-xs text-on-surface-variant">
          {t('aiSettings.worker.toolModeSecurityNote')}
        </p>
      </div>

      {embedded ? (
        <details className="group rounded-xl border border-outline-variant/25 bg-surface-container-low/30 px-4 py-2.5">
          <summary className="flex cursor-pointer list-none items-center justify-between gap-2 text-xs font-semibold uppercase tracking-wider text-on-surface-variant hover:text-on-surface [&::-webkit-details-marker]:hidden">
            <span>{t('aiSettings.worker.advancedLimitsToggle')}</span>
            <ChevronDown className="h-4 w-4 transition-transform group-open:rotate-180" aria-hidden="true" />
          </summary>
          <div className="mt-4 pb-1">{limitGrid}</div>
        </details>
      ) : (
        limitGrid
      )}

      {canWrite && (
        <div className="flex justify-end sm:justify-start">
          <Button type="button" size="sm" disabled={busy || !veraendert} onClick={() => void speichern()}>
            {busy ? t('common.loading') : t('common.save')}
          </Button>
        </div>
      )}
    </>
  )

  if (embedded) {
    return (
      <div className="space-y-4 py-4" aria-labelledby="ai-worker-title">
        <div className="flex items-center gap-2">
          <Bot className="h-4 w-4 text-tertiary" aria-hidden="true" />
          <h4 id="ai-worker-title" className="text-sm font-semibold text-on-surface">
            {t('aiSettings.worker.title')}
          </h4>
        </div>
        <p className="max-w-2xl text-xs text-on-surface-variant">
          {t('aiSettings.worker.description')}
        </p>
        {content}
      </div>
    )
  }

  return (
    <section className="msm-card space-y-4 p-6" aria-labelledby="ai-worker-title">
      <div className="flex items-center gap-2">
        <Bot className="h-5 w-5 text-tertiary" aria-hidden="true" />
        <h3 id="ai-worker-title" className="font-headline text-title-lg font-semibold text-on-surface">
          {t('aiSettings.worker.title')}
        </h3>
      </div>
      <p className="max-w-3xl text-sm text-on-surface-variant">
        {t('aiSettings.worker.description')}
      </p>
      {content}
    </section>
  )
}

import { useEffect, useState } from 'react'
import { Bot } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { aiApi, type AiWorkerPolicy } from '@/api/ai'
import { SanitizedApiError } from '@/api/client'
import { Button, NumberStepper } from '@maunting/ui'
import { toast } from '@/stores/toastStore'

type Entwurf = {
  workers: number
  rounds: number
  readRounds: number
  writeRounds: number
  sameToolCalls: number
  pollingCalls: number
  autonomyActions: number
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
  }
}

/**
 * Zentrale Betreiber-Deckel für Worker, Agenten-Loops, Schleifenschutz und
 * den Standardwert des autonomen Modus. Alle Grenzen gelten panelweit und
 * werden aus `services/ai_worker_limits.py` geliefert.
 */
export function AiWorkerSettings({ canWrite }: { canWrite: boolean }) {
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

      {canWrite && (
        <Button type="button" disabled={busy || !veraendert} onClick={() => void speichern()}>
          {busy ? t('common.loading') : t('common.save')}
        </Button>
      )}
    </section>
  )
}

import { useEffect, useState } from 'react'
import { Coins, SlidersHorizontal } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { aiApi, type AiCostPolicy } from '@/api/ai'
import { SanitizedApiError } from '@/api/client'
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  Dropdown,
  Kurzinfo,
} from '@maunting/ui'
import { toast } from '@/stores/toastStore'
import { betragFormatieren } from '@/utils/geld'

const CURRENCY_SYMBOL: Record<string, string> = {
  EUR: '€',
  USD: '$',
}

/**
 * In welcher Währung der Betreiber seine KI-Kosten liest.
 *
 * Im `compact`-Modus erscheint ein direkter 1-Klick-Umschalter (`€ EUR` / `$ USD`)
 * ohne Untermenü. Ein kleiner Icon-Knopf öffnet bei Fremdwährung optional den
 * Umrechnungskurs.
 */
export function AiCostSettings({
  canWrite,
  compact = false,
  onChanged,
}: {
  canWrite: boolean
  compact?: boolean
  onChanged?: (policy: AiCostPolicy) => void
}) {
  const { t, i18n } = useTranslation()
  const [state, setState] = useState<AiCostPolicy | null>(null)
  const [entwurf, setEntwurf] = useState('')
  const [busy, setBusy] = useState(false)
  const [rateOpen, setRateOpen] = useState(false)

  useEffect(() => {
    let active = true
    aiApi.getCostPolicy()
      .then((policy) => {
        if (!active) return
        if (!policy || !Array.isArray(policy.available_currencies)) return
        setState(policy)
        setEntwurf(policy.usd_rate)
      })
      .catch(() => { if (active) toast.error(t('ai.cost.errors.load')) })
    return () => { active = false }
  }, [t])

  const speichern = async (waehrung: string, kurs: string) => {
    if (!canWrite || busy) return
    setBusy(true)
    try {
      const frisch = await aiApi.setCostPolicy(waehrung, waehrung === 'USD' ? null : kurs)
      setState(frisch)
      setEntwurf(frisch.usd_rate)
      onChanged?.(frisch)
      toast.success(t('ai.cost.saved'))
    } catch (error: unknown) {
      toast.error(error instanceof SanitizedApiError ? error.message : t('ai.cost.errors.save'))
    } finally {
      setBusy(false)
    }
  }

  if (!state) return null

  const beispiel = betragFormatieren(
    10_000_000, { currency: state.currency, usd_rate: entwurf }, i18n.language,
  )

  const rateField = (
    <label className="block w-full max-w-xs space-y-1.5">
      <span className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
        {t('ai.cost.rate', { currency: state.currency })}
      </span>
      <input
        type="text"
        inputMode="decimal"
        className="msm-input w-full"
        value={entwurf}
        onChange={(event) => setEntwurf(event.target.value)}
        onBlur={() => {
          if (entwurf !== state.usd_rate) void speichern(state.currency, entwurf)
        }}
        disabled={!canWrite || busy}
        aria-label={t('ai.cost.rate', { currency: state.currency })}
      />
      <span className="block text-xs text-on-surface-variant">
        {t('ai.cost.rateRange', { min: state.min_rate, max: state.max_rate })}
      </span>
    </label>
  )

  if (compact) {
    return (
      <div className="flex items-center gap-1.5">
        <div
          role="group"
          aria-label={t('ai.cost.currency')}
          className="inline-flex items-center rounded-lg border border-outline-variant/40 bg-surface-container-low/60 p-0.5"
        >
          {state.available_currencies.map((code) => {
            const active = state.currency === code
            const symbol = CURRENCY_SYMBOL[code]
            return (
              <button
                key={code}
                type="button"
                aria-pressed={active}
                disabled={!canWrite || busy}
                onClick={() => {
                  if (!active) void speichern(code, entwurf)
                }}
                className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary disabled:opacity-50 ${
                  active
                    ? 'bg-primary text-on-primary shadow-sm'
                    : 'text-on-surface-variant hover:text-on-surface'
                }`}
              >
                {symbol && <span aria-hidden="true">{symbol}</span>}
                <span>{code}</span>
              </button>
            )
          })}
        </div>

        {state.currency !== 'USD' && (
          <>
            <Kurzinfo text={t('ai.cost.rate', { currency: state.currency })} seite="ende">
              <Button
                type="button"
                variant="ghost"
                size="icon"
                disabled={!canWrite || busy}
                onClick={() => setRateOpen(true)}
                aria-label={t('ai.cost.rate', { currency: state.currency })}
              >
                <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
              </Button>
            </Kurzinfo>
            <Dialog open={rateOpen} onOpenChange={setRateOpen}>
              <DialogContent className="max-w-sm">
                <DialogHeader>
                  <DialogTitle>{t('ai.cost.title')}</DialogTitle>
                  <DialogDescription>{t('ai.cost.bookingHint')}</DialogDescription>
                </DialogHeader>
                <div className="space-y-3 pt-2">
                  {rateField}
                  <p className="text-xs text-on-surface-variant">
                    {t('ai.cost.example', { amount: beispiel.primaer })}
                  </p>
                </div>
              </DialogContent>
            </Dialog>
          </>
        )}
      </div>
    )
  }

  return (
    <section className="msm-card space-y-4 p-6" aria-labelledby="ai-cost-title">
      <div className="flex items-center gap-2">
        <Coins className="h-5 w-5 text-tertiary" aria-hidden="true" />
        <h3 id="ai-cost-title" className="font-headline text-title-lg font-semibold text-on-surface">
          {t('ai.cost.title')}
        </h3>
      </div>
      <p className="max-w-3xl text-sm text-on-surface-variant">{t('ai.cost.description')}</p>
      <div className="flex flex-wrap items-start gap-4">
        <label className="block w-full max-w-xs space-y-1.5">
          <span className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
            {t('ai.cost.currency')}
          </span>
          <Dropdown
            value={state.currency}
            onChange={(value) => void speichern(value, entwurf)}
            options={state.available_currencies.map((code) => ({
              value: code,
              label: t(`ai.cost.currencies.${code}`, { defaultValue: code }),
            }))}
            disabled={!canWrite || busy}
            aria-label={t('ai.cost.currency')}
          />
        </label>
        {state.currency !== 'USD' && rateField}
      </div>
      <p className="text-xs leading-5 text-on-surface-variant">
        {t('ai.cost.example', { amount: beispiel.primaer })} {t('ai.cost.bookingHint')}
      </p>
    </section>
  )
}

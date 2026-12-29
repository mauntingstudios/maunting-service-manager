import { useEffect, useState, type ReactNode } from 'react'
import { ChevronDown, ChevronRight, Coins } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import type { AiCatalogModel, AiCostPolicy } from '@/api/ai'
import { Badge, Switch } from '@maunting/ui'
import { eingabeInMicroUsd, microUsdInEingabe } from '@/utils/geld'

import { kalendertag, tokenzahl } from './providerHelpers'

export function ModelCapabilities({ model }: { model: AiCatalogModel }) {
  const { t } = useTranslation()
  const umfang = [
    model.context_tokens != null
      ? t('ai.providers.caps.context', { tokens: tokenzahl(model.context_tokens) })
      : null,
    model.max_output_tokens != null
      ? t('ai.providers.caps.maxOutput', { tokens: tokenzahl(model.max_output_tokens) })
      : null,
  ].filter(Boolean)
  const abschaltung = kalendertag(model.shutdown_date)
  return (
    <div className="mt-2 space-y-1 text-xs text-on-surface-variant">
      {model.reasoning === null ? (
        <p>{t('ai.providers.caps.unknown')}</p>
      ) : !model.reasoning ? (
        <p>{t('ai.providers.caps.none')}</p>
      ) : model.efforts.length > 0 ? (
        <p>
          {t('ai.providers.caps.levels')}{' '}
          {model.efforts.map((effort) => (
            <span key={effort} className="mr-1 inline-block rounded-md border border-outline-variant/50 px-1.5 py-0.5 font-mono text-label-sm">
              {t(`ai.reasoning.levels.${effort}`, { defaultValue: effort })}
            </span>
          ))}
        </p>
      ) : (
        <p>{t('ai.providers.caps.toggleOnly')}</p>
      )}
      {model.reasoning && model.mandatory && (
        <p className="text-status-warning">{t('ai.providers.caps.mandatory')}</p>
      )}
      {umfang.length > 0 && <p>{umfang.join(' · ')}</p>}
      {abschaltung && (
        <p className="text-status-warning">{t('ai.providers.caps.shutdown', { date: abschaltung })}</p>
      )}
    </div>
  )
}

export function ProviderInput({ label, value, onChange, className = '', ...props }: {
  label: ReactNode
  value: string
  onChange: (value: string) => void
  className?: string
} & Omit<React.InputHTMLAttributes<HTMLInputElement>, 'value' | 'onChange'>) {
  return (
    <label className={`space-y-1.5 ${className}`}>
      <span className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">{label}</span>
      <input className="msm-input" value={value} onChange={(event) => onChange(event.target.value)} {...props} />
    </label>
  )
}

export function RealtimePreisInput({ label, value, policy, onChange }: {
  label: string
  value: number | null
  policy: Pick<AiCostPolicy, 'currency' | 'usd_rate'>
  onChange: (value: number | null) => void
}) {
  const [text, setText] = useState(() => microUsdInEingabe(value, policy))
  useEffect(() => setText(microUsdInEingabe(value, policy)), [value, policy.currency, policy.usd_rate])
  return (
    <ProviderInput
      label={label}
      value={text}
      inputMode="decimal"
      onChange={setText}
      onBlur={() => onChange(eingabeInMicroUsd(text, policy))}
    />
  )
}

/** Preisfelder bleiben bei der Rolle, sind aber standardmäßig eingeklappt. */
export function ModellPreisPaar({ policy, inputValue, outputValue, cacheValue, onInputChange, onOutputChange, onCacheChange }: {
  policy: Pick<AiCostPolicy, 'currency' | 'usd_rate'>
  inputValue: number | null
  outputValue: number | null
  cacheValue?: number | null
  onInputChange: (value: number | null) => void
  onOutputChange: (value: number | null) => void
  onCacheChange?: (value: number | null) => void
}) {
  const { t } = useTranslation()
  const hatPreis = inputValue != null || outputValue != null || (cacheValue ?? null) != null
  return (
    <details className="group mt-3 rounded-lg border border-outline-variant/25 bg-surface-container/30 px-3 py-2">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-2 text-xs font-medium text-on-surface-variant hover:text-on-surface [&::-webkit-details-marker]:hidden">
        <span className="inline-flex items-center gap-1.5">
          <Coins className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
          <span>{t('ai.providers.pricingToggle', { currency: policy.currency })}</span>
        </span>
        <span className="inline-flex items-center gap-2">
          {hatPreis && <Badge variant="success">{t('ai.providers.pricingSet')}</Badge>}
          <ChevronDown className="h-3.5 w-3.5 transition-transform group-open:rotate-180" aria-hidden="true" />
        </span>
      </summary>
      <div className="mt-3 grid grid-cols-1 gap-3 pb-1 sm:grid-cols-3">
        <RealtimePreisInput
          label={t('ai.providers.modelPrices.input', { currency: policy.currency })}
          value={inputValue}
          policy={policy}
          onChange={onInputChange}
        />
        <RealtimePreisInput
          label={t('ai.providers.modelPrices.output', { currency: policy.currency })}
          value={outputValue}
          policy={policy}
          onChange={onOutputChange}
        />
        {onCacheChange && (
          <RealtimePreisInput
            label={t('ai.providers.modelPrices.cache', { currency: policy.currency })}
            value={cacheValue ?? null}
            policy={policy}
            onChange={onCacheChange}
          />
        )}
      </div>
    </details>
  )
}

export function Toggle({ label, checked, onChange }: { label: string; checked: boolean; onChange: (value: boolean) => void }) {
  return (
    <div className="flex min-h-10 items-center justify-between gap-4 text-sm text-on-surface">
      <span>{label}</span>
      <Switch checked={checked} onCheckedChange={onChange} aria-label={label} />
    </div>
  )
}

/**
 * Kompakte, aufklappbare Karte für optionale Modellrollen (Worker, Ethik,
 * Gedächtnis, Suchzusammenfassung). Zeigt im Kopf Titel, gewähltes Modell und
 * Aktiv-Schalter.
 */
export function CollapsibleRoleCard({
  icon,
  titel,
  hint,
  modelLabel,
  enabled,
  switchDisabled,
  switchAriaLabel,
  onToggle,
  defaultOpen,
  children,
}: {
  icon: ReactNode
  titel: string
  hint: string
  modelLabel: string | null | undefined
  enabled: boolean
  switchDisabled: boolean
  switchAriaLabel: string
  onToggle: (checked: boolean) => void
  defaultOpen?: boolean
  children: ReactNode
}) {
  const [open, setOpen] = useState(Boolean(defaultOpen))
  return (
    <div className="rounded-xl border border-outline-variant/40 bg-surface-container-low/35">
      <div className="flex items-center justify-between gap-3 px-4 py-3">
        <button
          type="button"
          onClick={() => setOpen((prev) => !prev)}
          aria-expanded={open}
          className="flex min-w-0 flex-1 items-center gap-2.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary rounded-md"
        >
          {open ? (
            <ChevronDown className="h-4 w-4 shrink-0 text-on-surface-variant" aria-hidden="true" />
          ) : (
            <ChevronRight className="h-4 w-4 shrink-0 text-on-surface-variant" aria-hidden="true" />
          )}
          <span className="flex min-w-0 flex-1 flex-col gap-0.5 sm:flex-row sm:items-center sm:gap-2.5">
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-on-surface">
              {icon}
              <span className="truncate">{titel}</span>
            </span>
            {modelLabel && (
              <span className="truncate font-mono text-label-sm text-on-surface-variant">
                {modelLabel}
              </span>
            )}
          </span>
        </button>
        <Switch
          checked={enabled}
          onCheckedChange={onToggle}
          disabled={switchDisabled}
          aria-label={switchAriaLabel}
        />
      </div>
      {open && (
        <div className="space-y-3 border-t border-outline-variant/25 px-4 py-4">
          <p className="msm-field-help">{hint}</p>
          {children}
        </div>
      )}
    </div>
  )
}

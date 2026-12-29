import { useCallback, useEffect, useMemo, useState, type DragEvent } from 'react'
import {
  ArrowDown,
  ArrowUp,
  ChevronDown,
  ChevronRight,
  GripVertical,
  Route,
  Save,
  SlidersHorizontal,
  Trash2,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { aiApi, type AiRouterConfig, type AiRouterPoolEntry, type AiRouterRoutingMode } from '@/api/ai'
import { SanitizedApiError } from '@/api/client'
import { toast } from '@/stores/toastStore'
import { Badge, Button, Dropdown, NumberStepper, Spinner, Switch } from '@maunting/ui'

type TierKey = 'eco' | 'standard' | 'flagship' | 'fallback'

const TIER_ORDER: readonly TierKey[] = ['eco', 'standard', 'flagship', 'fallback']
const ROUTING_MODES: readonly AiRouterRoutingMode[] = ['quality', 'free_first_tier', 'free_first_global']
const OPEN_TIERS_STORAGE_KEY = 'msm.ai.router.openTiers'

const DEFAULT_OPEN_TIERS: Record<TierKey, boolean> = {
  eco: false,
  standard: false,
  flagship: false,
  fallback: false,
}

const TIER_POOL_FIELD: Record<TierKey, 'eco_models' | 'standard_models' | 'flagship_models' | 'fallback_models'> = {
  eco: 'eco_models',
  standard: 'standard_models',
  flagship: 'flagship_models',
  fallback: 'fallback_models',
}

const TIER_WEIGHT_FIELD: Record<TierKey, 'eco_weight' | 'standard_weight' | 'flagship_weight' | 'fallback_weight'> = {
  eco: 'eco_weight',
  standard: 'standard_weight',
  flagship: 'flagship_weight',
  fallback: 'fallback_weight',
}

function loadOpenTiers(): Record<TierKey, boolean> {
  try {
    const raw = window.localStorage.getItem(OPEN_TIERS_STORAGE_KEY)
    if (!raw) return { ...DEFAULT_OPEN_TIERS }
    const parsed = JSON.parse(raw) as Partial<Record<TierKey, unknown>>
    return {
      eco: Boolean(parsed.eco),
      standard: Boolean(parsed.standard),
      flagship: Boolean(parsed.flagship),
      fallback: Boolean(parsed.fallback),
    }
  } catch {
    return { ...DEFAULT_OPEN_TIERS }
  }
}

export function AiRouterSettingsCard({ canWrite }: { canWrite: boolean }) {
  const { t } = useTranslation()
  const [config, setConfig] = useState<AiRouterConfig | null>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [weightsOpen, setWeightsOpen] = useState(false)
  const [poolsExpanded, setPoolsExpanded] = useState(false)
  const [openTiers, setOpenTiers] = useState<Record<TierKey, boolean>>(loadOpenTiers)
  const [dragTarget, setDragTarget] = useState<{ tier: TierKey; idx: number } | null>(null)
  const [weightDrafts, setWeightDrafts] = useState<Partial<Record<TierKey, string>>>({})

  const toggleTier = (tier: TierKey) => {
    setOpenTiers((prev) => {
      const next = { ...prev, [tier]: !prev[tier] }
      try {
        window.localStorage.setItem(OPEN_TIERS_STORAGE_KEY, JSON.stringify(next))
      } catch {
        // Storage kann im privaten Modus gesperrt sein.
      }
      return next
    })
  }

  const load = useCallback(async () => {
    try {
      const data = await aiApi.getRouterConfig()
      setConfig(data)
    } catch (error: unknown) {
      toast.error(error instanceof SanitizedApiError ? error.message : t('ai.router.errors.load'))
    } finally {
      setLoading(false)
    }
  }, [t])

  useEffect(() => {
    void load()
  }, [load])

  useEffect(() => {
    const handleProvidersChanged = () => {
      void load()
    }
    window.addEventListener('msm:ai-providers-changed', handleProvidersChanged)
    return () => {
      window.removeEventListener('msm:ai-providers-changed', handleProvidersChanged)
    }
  }, [load])

  const allModelChoices = useMemo(() => {
    if (!config) return []
    const items: Array<{ value: string; label: string; hint: string; provider_id: number; model: string }> = []
    for (const prov of config.available_providers) {
      for (const model of prov.models) {
        items.push({
          value: `${prov.provider_id}::${model}`,
          label: model,
          hint: prov.provider_name,
          provider_id: prov.provider_id,
          model,
        })
      }
    }
    return items
  }, [config])

  const save = async () => {
    const target = config
    if (!target || !canWrite || saving) return
    setSaving(true)
    try {
      const mapPool = (entries: AiRouterPoolEntry[]) =>
        entries.map((e) => ({
          provider_id: e.provider_id,
          model: e.model,
          is_free: Boolean(e.is_free),
        }))
      const saved = await aiApi.updateRouterConfig({
        enabled: target.enabled,
        routing_mode: target.routing_mode ?? 'quality',
        eco_models: mapPool(target.eco_models),
        standard_models: mapPool(target.standard_models),
        flagship_models: mapPool(target.flagship_models),
        fallback_models: mapPool(target.fallback_models),
        eco_weight: target.eco_weight,
        standard_weight: target.standard_weight,
        flagship_weight: target.flagship_weight,
        fallback_weight: target.fallback_weight,
      })
      setConfig(saved)
      window.dispatchEvent(new CustomEvent('msm:ai-providers-changed'))
      toast.success(t('ai.router.saved'))
    } catch (error: unknown) {
      toast.error(error instanceof SanitizedApiError ? error.message : t('ai.router.errors.save'))
    } finally {
      setSaving(false)
    }
  }

  const addModelToTier = (tier: TierKey, encoded: string) => {
    if (!config || !encoded) return
    const choice = allModelChoices.find((c) => c.value === encoded)
    if (!choice) return
    const field = TIER_POOL_FIELD[tier]
    const current = config[field]
    if (current.some((e) => e.provider_id === choice.provider_id && e.model === choice.model)) {
      return
    }
    const prov = config.available_providers.find((p) => p.provider_id === choice.provider_id)
    const entry: AiRouterPoolEntry = {
      provider_id: choice.provider_id,
      model: choice.model,
      is_free: choice.model.toLowerCase().endsWith(':free'),
      provider_name: prov?.provider_name,
      available: true,
    }
    setConfig({ ...config, [field]: [...current, entry] })
  }

  const toggleModelFreeInTier = (tier: TierKey, idx: number) => {
    if (!config) return
    const field = TIER_POOL_FIELD[tier]
    setConfig({
      ...config,
      [field]: config[field].map((entry, i) =>
        i === idx ? { ...entry, is_free: !entry.is_free } : entry,
      ),
    })
  }

  const removeModelFromTier = (tier: TierKey, idx: number) => {
    if (!config) return
    const field = TIER_POOL_FIELD[tier]
    setConfig({
      ...config,
      [field]: config[field].filter((_, i) => i !== idx),
    })
  }

  const reorderModelInTier = (tier: TierKey, fromIdx: number, toIdx: number) => {
    if (!config) return
    const field = TIER_POOL_FIELD[tier]
    const list = [...config[field]]
    if (fromIdx < 0 || fromIdx >= list.length || toIdx < 0 || toIdx >= list.length || fromIdx === toIdx) return
    const [moved] = list.splice(fromIdx, 1)
    list.splice(toIdx, 0, moved)
    setConfig({ ...config, [field]: list })
  }

  const handleDrop = (tier: TierKey, ev: DragEvent, toIdx: number) => {
    setDragTarget(null)
    const mime = `text/msm-router-tier-${tier}`
    if (!ev.dataTransfer.types.includes(mime)) return
    const fromIdx = Number(ev.dataTransfer.getData(mime))
    if (Number.isInteger(fromIdx) && fromIdx !== toIdx) {
      reorderModelInTier(tier, fromIdx, toIdx)
    }
  }

  if (loading) {
    return (
      <div className="msm-card flex h-24 items-center justify-center p-6">
        <Spinner size="md" className="text-primary" />
      </div>
    )
  }

  if (!config) return null

  const totalConfigured = TIER_ORDER.reduce(
    (sum, tier) => sum + config[TIER_POOL_FIELD[tier]].filter((e) => e.available !== false).length,
    0,
  )
  const showPools = config.enabled || totalConfigured > 0 || poolsExpanded

  return (
    <section className="msm-card space-y-5 p-5 sm:p-6" aria-labelledby="ai-router-title">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="max-w-2xl space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Route className="h-5 w-5 text-primary" aria-hidden="true" />
            <h3 id="ai-router-title" className="font-headline text-title-lg font-semibold text-on-surface">
              {t('ai.router.title')}
            </h3>
            <Badge variant={config.enabled && totalConfigured > 0 ? 'success' : 'default'}>
              {config.enabled && totalConfigured > 0
                ? t('ai.router.statusActive')
                : config.enabled
                  ? t('ai.router.statusNoModels')
                  : t('ai.router.statusOff')}
            </Badge>
          </div>
          <p className="text-sm text-on-surface-variant">{t('ai.router.description')}</p>
        </div>

        <div className="flex items-center gap-3 self-start">
          <Switch
            checked={config.enabled}
            disabled={!canWrite || saving}
            onCheckedChange={(checked) => setConfig({ ...config, enabled: checked })}
            aria-label={t('ai.router.enableToggle')}
          />
          {canWrite && (
            <Button type="button" onClick={() => void save()} disabled={saving}>
              <Save className="h-4 w-4" aria-hidden="true" />
              {saving ? t('common.saving') : t('common.save')}
            </Button>
          )}
        </div>
      </div>

      {allModelChoices.length === 0 ? (
        <div className="rounded-xl border border-outline-variant/40 bg-surface-container-low/30 p-4 text-sm text-on-surface-variant">
          {t('ai.router.noConfiguredProviders')}
        </div>
      ) : !showPools ? (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-dashed border-outline-variant/40 bg-surface-container-low/25 px-4 py-3 text-sm text-on-surface-variant">
          <span>{t('ai.router.collapsedHint')}</span>
          <Button type="button" variant="secondary" size="sm" onClick={() => setPoolsExpanded(true)}>
            {t('ai.router.configurePools')}
          </Button>
        </div>
      ) : (
        <>
          <div className="flex flex-col gap-2 rounded-xl border border-outline-variant/40 bg-surface-container-low/30 p-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="space-y-0.5">
              <label htmlFor="ai-router-mode" className="block text-sm font-medium text-on-surface">
                {t('ai.router.routingMode.label')}
              </label>
              <p className="text-xs text-on-surface-variant">
                {t(`ai.router.routingMode.hints.${config.routing_mode ?? 'quality'}`)}
              </p>
            </div>
            <div className="w-full shrink-0 sm:w-72">
              <Dropdown
                id="ai-router-mode"
                value={config.routing_mode ?? 'quality'}
                disabled={!canWrite || saving}
                options={ROUTING_MODES.map((mode) => ({
                  value: mode,
                  label: t(`ai.router.routingMode.options.${mode}`),
                }))}
                onChange={(val) =>
                  setConfig({ ...config, routing_mode: val as AiRouterRoutingMode })
                }
                aria-label={t('ai.router.routingMode.label')}
              />
            </div>
          </div>

          <div className="space-y-2.5">
            {TIER_ORDER.map((tier) => {
              const pool = config[TIER_POOL_FIELD[tier]]
              const isOpen = openTiers[tier]
              const mime = `text/msm-router-tier-${tier}`
              const remainingChoices = allModelChoices.filter(
                (c) => !pool.some((e) => e.provider_id === c.provider_id && e.model === c.model),
              )
              const preview = pool.slice(0, 2).map((e) => e.model).join(', ')
              const extraCount = pool.length > 2 ? ` +${pool.length - 2}` : ''

              return (
                <div
                  key={tier}
                  className="rounded-xl border border-outline-variant/40 bg-surface-container-low/35"
                >
                  <button
                    type="button"
                    aria-expanded={isOpen}
                    onClick={() => toggleTier(tier)}
                    className="flex w-full items-center justify-between gap-3 rounded-xl px-4 py-3 text-left transition-colors hover:bg-surface-container-low/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
                  >
                    <div className="flex min-w-0 items-center gap-2.5">
                      {isOpen ? (
                        <ChevronDown className="h-4 w-4 shrink-0 text-on-surface-variant" aria-hidden="true" />
                      ) : (
                        <ChevronRight className="h-4 w-4 shrink-0 text-on-surface-variant" aria-hidden="true" />
                      )}
                      <span className="truncate text-sm font-semibold text-on-surface">
                        {t(`ai.router.tiers.${tier}.title`)}
                      </span>
                      <Badge variant={pool.length > 0 ? 'info' : 'default'}>
                        {pool.length}
                      </Badge>
                    </div>
                    {!isOpen && pool.length > 0 && (
                      <span className="hidden truncate font-mono text-label-sm text-on-surface-variant sm:block">
                        {preview}{extraCount}
                      </span>
                    )}
                  </button>

                  {isOpen && (
                    <div className="space-y-3 border-t border-outline-variant/25 px-4 py-3.5">
                      <p className="text-xs text-on-surface-variant">
                        {t(`ai.router.tiers.${tier}.description`)}
                      </p>

                      {pool.length === 0 ? (
                        <p className="rounded-lg border border-dashed border-outline-variant/40 px-3 py-2 text-xs text-on-surface-variant">
                          {t('ai.router.emptyPool')}
                        </p>
                      ) : (
                        <ul className="divide-y divide-outline-variant/25 rounded-lg bg-surface-container/40">
                          {pool.map((entry, idx) => {
                            const isDropTarget = dragTarget?.tier === tier && dragTarget.idx === idx
                            return (
                              <li
                                key={`${entry.provider_id}:${entry.model}`}
                                draggable={canWrite && !saving}
                                onDragStart={(ev) => ev.dataTransfer.setData(mime, String(idx))}
                                onDragOver={(ev) => {
                                  if (!canWrite || saving || !ev.dataTransfer.types.includes(mime)) return
                                  ev.preventDefault()
                                  setDragTarget({ tier, idx })
                                }}
                                onDragLeave={() => setDragTarget((curr) => (curr?.tier === tier && curr.idx === idx ? null : curr))}
                                onDrop={(ev) => handleDrop(tier, ev, idx)}
                                className={`flex items-center justify-between gap-2 px-3 py-2 text-xs transition-shadow ${
                                  isDropTarget ? 'rounded-md ring-2 ring-primary/50' : ''
                                }`}
                              >
                                <div className="flex min-w-0 flex-1 items-center gap-2">
                                  {canWrite && (
                                    <GripVertical
                                      className="h-3.5 w-3.5 shrink-0 cursor-grab text-on-surface-variant/70 active:cursor-grabbing"
                                      aria-hidden="true"
                                    />
                                  )}
                                  <div className="min-w-0 flex-1">
                                    <span className="break-all font-mono font-medium text-on-surface">
                                      {entry.model}
                                    </span>
                                    <span className="ml-2 text-on-surface-variant">
                                      ({entry.provider_name ?? `#${entry.provider_id}`})
                                    </span>
                                    {entry.available === false && (
                                      <span className="ml-2 text-status-warning">
                                        {t('ai.router.unavailable')}
                                      </span>
                                    )}
                                  </div>
                                </div>
                                <div className="flex shrink-0 items-center gap-1">
                                  {canWrite ? (
                                    <button
                                      type="button"
                                      disabled={saving}
                                      aria-pressed={Boolean(entry.is_free)}
                                      aria-label={t('ai.router.toggleFreeAria', { model: entry.model })}
                                      onClick={() => toggleModelFreeInTier(tier, idx)}
                                      className={`rounded-full px-2 py-0.5 text-label-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary disabled:opacity-40 ${
                                        entry.is_free
                                          ? 'bg-status-success/15 text-status-success hover:bg-status-success/25'
                                          : 'bg-surface-container-high text-on-surface-variant hover:text-on-surface'
                                      }`}
                                    >
                                      {entry.is_free ? t('ai.router.freeBadge') : t('ai.router.paidBadge')}
                                    </button>
                                  ) : (
                                    entry.is_free && (
                                      <Badge variant="success">
                                        {t('ai.router.freeBadge')}
                                      </Badge>
                                    )
                                  )}
                                  {canWrite && (
                                    <>
                                      <button
                                        type="button"
                                        disabled={idx === 0 || saving}
                                        onClick={() => reorderModelInTier(tier, idx, idx - 1)}
                                        className="rounded p-1 text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary disabled:opacity-30"
                                        aria-label={t('ai.router.moveUp')}
                                      >
                                        <ArrowUp className="h-3.5 w-3.5" aria-hidden="true" />
                                      </button>
                                      <button
                                        type="button"
                                        disabled={idx === pool.length - 1 || saving}
                                        onClick={() => reorderModelInTier(tier, idx, idx + 1)}
                                        className="rounded p-1 text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary disabled:opacity-30"
                                        aria-label={t('ai.router.moveDown')}
                                      >
                                        <ArrowDown className="h-3.5 w-3.5" aria-hidden="true" />
                                      </button>
                                      <button
                                        type="button"
                                        disabled={saving}
                                        onClick={() => removeModelFromTier(tier, idx)}
                                        className="rounded p-1 text-on-surface-variant hover:bg-status-destructive/15 hover:text-status-destructive focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary disabled:opacity-30"
                                        aria-label={t('ai.router.removeModel')}
                                      >
                                        <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                                      </button>
                                    </>
                                  )}
                                </div>
                              </li>
                            )
                          })}
                        </ul>
                      )}

                      {canWrite && (
                        <Dropdown
                          value=""
                          searchable
                          disabled={saving || remainingChoices.length === 0}
                          placeholder={
                            remainingChoices.length > 0
                              ? t('ai.router.addModelPlaceholder')
                              : t('ai.router.allModelsAdded')
                          }
                          options={remainingChoices.map((c) => ({
                            value: c.value,
                            label: c.label,
                            hint: c.hint,
                            keywords: `${c.model} ${c.hint}`,
                          }))}
                          onChange={(val) => addModelToTier(tier, val)}
                          aria-label={`${t('ai.router.addModelPlaceholder')}: ${t(`ai.router.tiers.${tier}.title`)}`}
                        />
                      )}
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        </>
      )}

      <div className="border-t border-outline-variant/25 pt-3">
        <button
          type="button"
          onClick={() => setWeightsOpen((prev) => !prev)}
          aria-expanded={weightsOpen}
          className="inline-flex items-center gap-2 rounded text-xs font-medium text-on-surface-variant hover:text-on-surface focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
        >
          {weightsOpen ? (
            <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
          )}
          <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
          {t('ai.router.weightsToggle')}
        </button>

        {weightsOpen && (
          <div className="mt-3 space-y-3 rounded-xl border border-outline-variant/30 bg-surface-container-low/25 p-4">
            <p className="text-xs text-on-surface-variant">{t('ai.router.weightsHint')}</p>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              {TIER_ORDER.map((tier) => {
                const weightField = TIER_WEIGHT_FIELD[tier]
                const val = config[weightField]
                return (
                  <div key={tier} className="space-y-1.5">
                    <label
                      htmlFor={`router-weight-${tier}`}
                      className="block text-xs font-medium text-on-surface"
                    >
                      {t(`ai.router.tiers.${tier}.short`)}
                    </label>
                    <NumberStepper
                      id={`router-weight-${tier}`}
                      min={1}
                      max={100}
                      step={1}
                      value={weightDrafts[tier] ?? Math.round(val * 10)}
                      disabled={!canWrite || saving}
                      onValueChange={(raw) => {
                        setWeightDrafts((prev) => ({ ...prev, [tier]: raw }))
                        if (/^\d+$/.test(raw)) {
                          const n = Number(raw)
                          if (n >= 1 && n <= 100) {
                            setConfig({ ...config, [weightField]: Number((n / 10).toFixed(1)) })
                          }
                        }
                      }}
                      onBlur={() => {
                        const raw = weightDrafts[tier]
                        if (raw !== undefined) {
                          const n = /^\d+$/.test(raw) ? Number(raw) : Math.round(val * 10)
                          const clamped = Math.max(1, Math.min(100, Number.isFinite(n) ? n : 10))
                          setConfig({ ...config, [weightField]: Number((clamped / 10).toFixed(1)) })
                          setWeightDrafts((prev) => {
                            const next = { ...prev }
                            delete next[tier]
                            return next
                          })
                        }
                      }}
                      aria-label={`${t('ai.router.weightsToggle')}: ${t(`ai.router.tiers.${tier}.short`)}`}
                    />
                    <span className="block text-label-sm text-on-surface-variant">
                      {val.toFixed(1)}x
                    </span>
                  </div>
                )
              })}
            </div>
          </div>
        )}
      </div>
    </section>
  )
}

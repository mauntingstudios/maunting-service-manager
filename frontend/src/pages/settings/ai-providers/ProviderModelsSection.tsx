import { useId, useMemo, useState } from 'react'
import { Brain, Ear, Eye, MessageSquare, RefreshCw, Scale, Sparkles, Star, Wrench } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import type { AiCatalogModel, AiCostPolicy, AiProviderKind } from '@/api/ai'
import { Button, Dropdown, Switch } from '@maunting/ui'

import {
  KEIN_GEDAECHTNIS,
  KEIN_WORKER,
  KEINE_ETHICS,
  KEINE_SUCHSTUFE,
  KEINE_SUCHZUSAMMENFASSUNG,
  KEINE_TRANSKRIPTION,
  SUCH_DENKSTUFEN,
  modellHinweis,
  sortiereModelleAlphabetisch,
  type ProviderDraft,
} from './providerHelpers'
import { CollapsibleRoleCard, ModelCapabilities, ModellPreisPaar, ProviderInput, Toggle } from './ProviderFormPrimitives'

export function ProviderModelsSection({
  draft,
  spec,
  models,
  loadingModels,
  catalogPreviewError,
  fuehrtKatalog,
  isCustom,
  customUrlValid,
  customMatchesSavedReadOnly,
  canWrite,
  waehrung,
  gewaehltesModell,
  workerModell,
  ethicsModell,
  gedaechtnisModell,
  suchzusammenfassungsModell,
  empfohlenesModell,
  onChange,
  onReloadModels,
}: {
  draft: ProviderDraft
  spec: AiProviderKind
  models: AiCatalogModel[] | null
  loadingModels: boolean
  catalogPreviewError: string | null
  fuehrtKatalog: boolean | null
  isCustom: boolean
  customUrlValid: boolean
  customMatchesSavedReadOnly: boolean
  canWrite: boolean
  waehrung: Pick<AiCostPolicy, 'currency' | 'usd_rate'>
  gewaehltesModell: AiCatalogModel | null
  workerModell: AiCatalogModel | null
  ethicsModell: AiCatalogModel | null
  gedaechtnisModell: AiCatalogModel | null
  suchzusammenfassungsModell: AiCatalogModel | null
  empfohlenesModell: AiCatalogModel | null
  onChange: (patch: Partial<ProviderDraft>) => void
  onReloadModels: () => void
}) {
  const { t } = useTranslation()
  const [modelFilterQuery, setModelFilterQuery] = useState('')
  const [modelFilterCategory, setModelFilterCategory] = useState<'all' | 'chat' | 'reasoning' | 'vision'>('chat')

  const modelId = useId()
  const hoerenId = useId()
  const workerModellId = useId()
  const workerStufeId = useId()
  const ethicsModellId = useId()
  const ethicsStufeId = useId()
  const ethicsModusId = useId()
  const gedaechtnisModellId = useId()
  const suchzusammenfassungsModellId = useId()
  const suchStufeId = useId()

  const gefilterteModelle = useMemo(() => {
    if (!models) return []
    return models
      .filter((m) => {
        const id = m.model_id.toLowerCase()
        const isNonChat = id.includes('embedding') || id.includes('dall-e') || id.startsWith('tts-') || id.includes('text-moderation')
        if (modelFilterCategory === 'chat' && isNonChat) return false
        if (modelFilterCategory === 'reasoning' && !m.reasoning) return false
        if (modelFilterCategory === 'vision' && !m.vision) return false
        if (modelFilterQuery.trim()) {
          const q = modelFilterQuery.trim().toLowerCase()
          return id.includes(q) || (m.name && m.name.toLowerCase().includes(q))
        }
        return true
      })
      .sort(sortiereModelleAlphabetisch)
  }, [models, modelFilterQuery, modelFilterCategory])

  return (
    <div className="space-y-4">
      {/* Standard-Modell & Transkription */}
      <div className="space-y-4 rounded-xl border border-outline-variant/40 bg-surface-container-low/35 p-4">
        <div className="flex items-center justify-between gap-4">
          <h4 className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
            {spec.kann_hoeren
              ? `${t('ai.providers.model')} & ${t('ai.providers.transcriptionModel')}`
              : t('ai.providers.model')}
          </h4>
          <Switch
            checked={Boolean(draft.standard_enabled)}
            onCheckedChange={(standard_enabled) => onChange({ standard_enabled })}
            disabled={!draft.default_model?.trim()}
            aria-label={t('ai.providers.standardEnabled')}
          />
        </div>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div className="space-y-1.5">
            <div className="flex items-end gap-2">
              <div className="min-w-0 flex-1">
                {models && models.length > 0 ? (
                  <div className="space-y-1.5">
                    <label htmlFor={modelId} className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                      <Brain className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                      <span>{t('ai.providers.model')}</span>
                    </label>
                    <Dropdown
                      id={modelId}
                      value={draft.default_model || null}
                      onChange={(default_model) => onChange({ default_model: default_model || '' })}
                      placeholder={t('ai.providers.modelChoose')}
                      searchable
                      options={[
                        ...(draft.default_model && !models.some((item) => item.model_id === draft.default_model)
                          ? [{ value: draft.default_model, label: draft.default_model }]
                          : []),
                        ...[...models]
                          .sort(sortiereModelleAlphabetisch)
                          .map((item) => ({
                            value: item.model_id,
                            label: item.model_id,
                            hint: modellHinweis(item, t),
                            icon: item.recommended
                              ? <Star className="h-3.5 w-3.5 fill-current text-primary" aria-hidden="true" />
                              : undefined,
                          })),
                      ]}
                      aria-label={t('ai.providers.model')}
                    />
                  </div>
                ) : (
                  <ProviderInput
                    label={<span className="inline-flex items-center gap-1.5"><Brain className="h-3.5 w-3.5 text-primary" aria-hidden="true" /><span>{t('ai.providers.model')}</span></span>}
                    value={draft.default_model ?? ''}
                    onChange={(default_model) => onChange({ default_model })}
                  />
                )}
              </div>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                disabled={
                  !draft.provider_kind ||
                  loadingModels ||
                  fuehrtKatalog === false ||
                  (isCustom && (!customUrlValid || (!customMatchesSavedReadOnly && !canWrite)))
                }
                onClick={onReloadModels}
                aria-label={t('ai.providers.reloadModels')}
              >
                <RefreshCw className={`h-4 w-4 ${loadingModels ? 'animate-spin' : ''}`} aria-hidden="true" />
              </Button>
            </div>

            {!spec.fuehrt_katalog ? (
              <p className="msm-field-help">{t('ai.providers.catalogNone')}</p>
            ) : (
              <>
                {catalogPreviewError && !loadingModels && (
                  <p className="text-xs text-status-destructive" role="status">{catalogPreviewError}</p>
                )}
                {!catalogPreviewError && models === null && !loadingModels && draft.provider_kind && (
                  <p className="msm-field-help">{t('ai.providers.catalogUnavailable')}</p>
                )}
                {!catalogPreviewError && models !== null && models.length === 0 && !loadingModels
                  && spec.katalog_braucht_schluessel && (
                  <p className="msm-field-help">{t('ai.providers.catalogNeedsKey')}</p>
                )}
              </>
            )}

            {empfohlenesModell && draft.default_model !== empfohlenesModell.model_id && (
              <p className="msm-field-help flex items-start gap-1.5">
                <Star className="mt-0.5 h-3.5 w-3.5 shrink-0 fill-current text-primary" aria-hidden="true" />
                <span>
                  {t('ai.providers.recommendationHint', { model: empfohlenesModell.model_id })}{' '}
                  <button
                    type="button"
                    onClick={() => onChange({ default_model: empfohlenesModell.model_id })}
                    className="underline underline-offset-2 hover:text-on-surface focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    {t('common.apply')}
                  </button>
                </span>
              </p>
            )}
            {gewaehltesModell && <ModelCapabilities model={gewaehltesModell} />}

            <ModellPreisPaar
              policy={waehrung}
              inputValue={draft.standard_input_price_micro_usd_per_million ?? null}
              outputValue={draft.standard_output_price_micro_usd_per_million ?? null}
              cacheValue={draft.standard_cache_price_micro_usd_per_million ?? null}
              onInputChange={(value) => onChange({ standard_input_price_micro_usd_per_million: value })}
              onOutputChange={(value) => onChange({ standard_output_price_micro_usd_per_million: value })}
              onCacheChange={(value) => onChange({ standard_cache_price_micro_usd_per_million: value })}
            />
          </div>

          {spec.kann_hoeren && (
            <div className="space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <label htmlFor={hoerenId} className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                  <Ear className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                  <span>{t('ai.providers.transcriptionModel')}</span>
                </label>
                <Switch
                  checked={Boolean(draft.transcription_enabled)}
                  onCheckedChange={(transcription_enabled) => onChange({ transcription_enabled })}
                  disabled={!draft.transcription_model?.trim()}
                  aria-label={t('ai.providers.transcriptionEnabled')}
                />
              </div>
              {models && models.length > 0 ? (
                <Dropdown
                  id={hoerenId}
                  value={draft.transcription_model || KEINE_TRANSKRIPTION}
                  onChange={(transcription_model) => onChange({
                    transcription_model: transcription_model === KEINE_TRANSKRIPTION ? null : transcription_model,
                  })}
                  searchable
                  options={[
                    { value: KEINE_TRANSKRIPTION, label: t('ai.providers.transcriptionOff') },
                    ...(draft.transcription_model && !models.some((m) => m.model_id === draft.transcription_model)
                      ? [{ value: draft.transcription_model, label: draft.transcription_model }]
                      : []),
                    ...[...models]
                      .filter((item) => {
                        const lower = item.model_id.toLowerCase()
                        if (lower.includes('embedding') || lower.includes('dall-e') || lower.startsWith('tts-')) return false
                        if (draft.provider_kind === 'google') return lower.includes('gemini') || lower.includes('flash') || lower.includes('audio')
                        if (draft.provider_kind === 'openai') return lower.includes('whisper') || lower.includes('audio') || lower.includes('gpt-4o') || lower.includes('transcribe')
                        return true
                      })
                      .sort(sortiereModelleAlphabetisch)
                      .map((item) => ({
                        value: item.model_id,
                        label: item.model_id,
                        hint: modellHinweis(item, t),
                      })),
                  ]}
                  aria-label={t('ai.providers.transcriptionModel')}
                />
              ) : (
                <input
                  id={hoerenId}
                  type="text"
                  className="msm-input w-full"
                  autoComplete="off"
                  spellCheck={false}
                  value={draft.transcription_model ?? ''}
                  onChange={(ereignis) => onChange({ transcription_model: ereignis.target.value })}
                  placeholder={
                    draft.provider_kind === 'google'
                      ? 'gemini-2.5-flash'
                      : draft.provider_kind === 'openai'
                        ? 'whisper-1'
                        : 'openai/gpt-transcribe'
                  }
                  aria-label={t('ai.providers.transcriptionModel')}
                />
              )}
              <p className="msm-field-help">{t('ai.providers.transcriptionModelHint')}</p>
            </div>
          )}
        </div>

        {/* Modell-Freigaben im Chat */}
        <div className="space-y-2.5 rounded-xl border border-outline-variant/30 bg-surface-container/40 p-3">
          <Toggle
            label="Alle verfügbaren Modelle dieses Anbieters im Chat erlauben"
            checked={Boolean(draft.allow_all_models)}
            onChange={(allow_all_models) => onChange({ allow_all_models })}
          />
          {!draft.allow_all_models && models && models.length > 0 && (
            <div className="space-y-2 pt-2 border-t border-outline-variant/20">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                  Zusätzliche Modelle freigeben
                </span>
                <div className="flex items-center gap-2">
                  <span className="text-xs font-medium text-primary">
                    {(draft.enabled_models ?? []).length} freigegeben
                  </span>
                  <button
                    type="button"
                    onClick={() => {
                      const alleChat = models
                        .filter((m) => {
                          const id = m.model_id.toLowerCase()
                          return !id.includes('embedding') && !id.includes('dall-e') && !id.startsWith('tts-')
                        })
                        .map((m) => m.model_id)
                      onChange({ enabled_models: alleChat })
                    }}
                    className="text-label-sm font-medium text-primary hover:underline"
                  >
                    Alle Chat-Modelle
                  </button>
                  {(draft.enabled_models ?? []).length > 0 && (
                    <button
                      type="button"
                      onClick={() => onChange({ enabled_models: [] })}
                      className="text-label-sm text-on-surface-variant hover:text-on-surface hover:underline"
                    >
                      Zurücksetzen
                    </button>
                  )}
                </div>
              </div>

              <div className="flex flex-col gap-2 sm:flex-row">
                <input
                  type="text"
                  value={modelFilterQuery}
                  onChange={(e) => setModelFilterQuery(e.target.value)}
                  placeholder="Modelle filtern (z. B. gpt, gemini, claude) …"
                  className="h-8 flex-1 rounded-lg border border-outline-variant/30 bg-surface-container-low px-2.5 text-xs text-on-surface placeholder:text-on-surface-variant/60 focus:outline-none focus:ring-1 focus:ring-primary"
                />
                <div className="flex shrink-0 flex-wrap items-center gap-1">
                  {(['chat', 'reasoning', 'vision', 'all'] as const).map((kat) => (
                    <button
                      key={kat}
                      type="button"
                      onClick={() => setModelFilterCategory(kat)}
                      className={`rounded-md px-2 py-1 text-label-sm font-medium transition-colors ${
                        modelFilterCategory === kat
                          ? 'border border-primary/30 bg-primary/15 font-semibold text-primary'
                          : 'border border-outline-variant/20 bg-surface-container-low text-on-surface-variant hover:text-on-surface'
                      }`}
                    >
                      {kat === 'chat' ? (
                        <span className="inline-flex items-center gap-1"><MessageSquare className="h-3 w-3" aria-hidden="true" />Chat</span>
                      ) : kat === 'reasoning' ? (
                        <span className="inline-flex items-center gap-1"><Brain className="h-3 w-3" aria-hidden="true" />Denken</span>
                      ) : kat === 'vision' ? (
                        <span className="inline-flex items-center gap-1"><Eye className="h-3 w-3" aria-hidden="true" />Sehen</span>
                      ) : 'Alle'}
                    </button>
                  ))}
                </div>
              </div>

              <div className="flex max-h-44 flex-wrap gap-1.5 overflow-y-auto rounded-xl border border-outline-variant/20 bg-surface-container-low/40 p-2">
                {gefilterteModelle.length === 0 ? (
                  <span className="px-1 py-2 text-xs text-on-surface-variant">
                    Keine Modelle für diesen Filter gefunden.
                  </span>
                ) : (
                  gefilterteModelle.map((m) => {
                    const selected = (draft.enabled_models ?? []).includes(m.model_id) || m.model_id === draft.default_model
                    const isDefault = m.model_id === draft.default_model
                    return (
                      <button
                        key={m.model_id}
                        type="button"
                        disabled={isDefault}
                        onClick={() => {
                          const current = draft.enabled_models ?? []
                          const next = current.includes(m.model_id)
                            ? current.filter((id) => id !== m.model_id)
                            : [...current, m.model_id]
                          onChange({ enabled_models: next })
                        }}
                        className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs transition-colors ${
                          selected
                            ? 'border-primary/50 bg-primary/15 font-medium text-primary'
                            : 'border-outline-variant/40 bg-surface-container-low text-on-surface-variant hover:text-on-surface'
                        }`}
                      >
                        <span>{m.model_id}</span>
                        {isDefault && <span className="text-label-sm opacity-75">(Standard)</span>}
                        {m.reasoning && <Brain className="h-3 w-3 opacity-80" aria-hidden="true" />}
                        {m.vision && <Eye className="h-3 w-3 opacity-80" aria-hidden="true" />}
                      </button>
                    )
                  })
                )}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Spezialrollen als kompakte, aufklappbare Karten */}
      <CollapsibleRoleCard
        icon={<Wrench className="h-3.5 w-3.5 text-primary" aria-hidden="true" />}
        titel={t('ai.providers.workerSection')}
        hint={t('ai.providers.workerHint')}
        modelLabel={draft.worker_model}
        enabled={Boolean(draft.worker_enabled)}
        switchDisabled={!draft.worker_model?.trim()}
        switchAriaLabel={t('ai.providers.workerEnabled')}
        onToggle={(worker_enabled) => onChange({ worker_enabled })}
        defaultOpen={Boolean(draft.worker_model)}
      >
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div className="space-y-1.5">
            {models && models.length > 0 ? (
              <div className="space-y-1.5">
                <label htmlFor={workerModellId} className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                  {t('ai.providers.workerModel')}
                </label>
                <Dropdown
                  id={workerModellId}
                  value={draft.worker_model || KEIN_WORKER}
                  onChange={(worker_model) => onChange({
                    worker_model: worker_model === KEIN_WORKER ? null : worker_model,
                    worker_reasoning_effort: null,
                  })}
                  searchable
                  options={[
                    { value: KEIN_WORKER, label: t('ai.providers.workerOff') },
                    ...(draft.worker_model && !models.some((m) => m.model_id === draft.worker_model)
                      ? [{ value: draft.worker_model, label: draft.worker_model }]
                      : []),
                    ...[...models].sort(sortiereModelleAlphabetisch).map((item) => ({
                      value: item.model_id,
                      label: item.model_id,
                      hint: modellHinweis(item, t),
                    })),
                  ]}
                  aria-label={t('ai.providers.workerModel')}
                />
              </div>
            ) : (
              <ProviderInput
                label={t('ai.providers.workerModel')}
                value={draft.worker_model ?? ''}
                onChange={(worker_model) => onChange({
                  worker_model: worker_model || null,
                  worker_reasoning_effort: null,
                })}
              />
            )}
            {workerModell && <ModelCapabilities model={workerModell} />}
            {draft.worker_model && (
              <ModellPreisPaar
                policy={waehrung}
                inputValue={draft.worker_input_price_micro_usd_per_million ?? null}
                outputValue={draft.worker_output_price_micro_usd_per_million ?? null}
                cacheValue={draft.worker_cache_price_micro_usd_per_million ?? null}
                onInputChange={(value) => onChange({ worker_input_price_micro_usd_per_million: value })}
                onOutputChange={(value) => onChange({ worker_output_price_micro_usd_per_million: value })}
                onCacheChange={(value) => onChange({ worker_cache_price_micro_usd_per_million: value })}
              />
            )}
          </div>
          {workerModell?.reasoning && workerModell.efforts.length > 0 && (
            <div className="space-y-1.5">
              <label htmlFor={workerStufeId} className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                {t('ai.providers.workerEffort')}
              </label>
              <Dropdown
                id={workerStufeId}
                value={draft.worker_reasoning_effort || KEIN_WORKER}
                onChange={(stufe) => onChange({
                  worker_reasoning_effort: stufe === KEIN_WORKER ? null : stufe,
                })}
                options={[
                  ...(workerModell.mandatory ? [] : [{ value: KEIN_WORKER, label: t('ai.providers.workerEffortOff') }]),
                  ...workerModell.efforts.map((effort) => ({
                    value: effort,
                    label: t(`ai.reasoning.levels.${effort}`, { defaultValue: effort }),
                  })),
                ]}
                aria-label={t('ai.providers.workerEffort')}
              />
              <p className="msm-field-help">{t('ai.providers.workerEffortHint')}</p>
            </div>
          )}
        </div>
      </CollapsibleRoleCard>

      <CollapsibleRoleCard
        icon={<Scale className="h-3.5 w-3.5 text-primary" aria-hidden="true" />}
        titel={t('ai.providers.ethicsSection')}
        hint={t('ai.providers.ethicsHint')}
        modelLabel={draft.ethics_model}
        enabled={Boolean(draft.ethics_enabled)}
        switchDisabled={!draft.ethics_model?.trim()}
        switchAriaLabel={t('ai.providers.ethicsEnabled')}
        onToggle={(ethics_enabled) => onChange({ ethics_enabled })}
        defaultOpen={Boolean(draft.ethics_model)}
      >
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          <div className="space-y-1.5">
            {models && models.length > 0 ? (
              <div className="space-y-1.5">
                <label htmlFor={ethicsModellId} className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                  {t('ai.providers.ethicsModel')}
                </label>
                <Dropdown
                  id={ethicsModellId}
                  value={draft.ethics_model || KEINE_ETHICS}
                  onChange={(ethics_model) => onChange({
                    ethics_model: ethics_model === KEINE_ETHICS ? null : ethics_model,
                    ethics_reasoning_effort: null,
                  })}
                  searchable
                  options={[
                    { value: KEINE_ETHICS, label: t('ai.providers.ethicsOff') },
                    ...(draft.ethics_model && !models.some((m) => m.model_id === draft.ethics_model)
                      ? [{ value: draft.ethics_model, label: draft.ethics_model }]
                      : []),
                    ...[...models].sort(sortiereModelleAlphabetisch).map((item) => ({
                      value: item.model_id,
                      label: item.model_id,
                      hint: modellHinweis(item, t),
                    })),
                  ]}
                  aria-label={t('ai.providers.ethicsModel')}
                />
              </div>
            ) : (
              <ProviderInput
                label={t('ai.providers.ethicsModel')}
                value={draft.ethics_model ?? ''}
                onChange={(ethics_model) => onChange({
                  ethics_model: ethics_model || null,
                  ethics_reasoning_effort: null,
                })}
              />
            )}
            {ethicsModell && <ModelCapabilities model={ethicsModell} />}
            {draft.ethics_model && (
              <ModellPreisPaar
                policy={waehrung}
                inputValue={draft.ethics_input_price_micro_usd_per_million ?? null}
                outputValue={draft.ethics_output_price_micro_usd_per_million ?? null}
                cacheValue={draft.ethics_cache_price_micro_usd_per_million ?? null}
                onInputChange={(value) => onChange({ ethics_input_price_micro_usd_per_million: value })}
                onOutputChange={(value) => onChange({ ethics_output_price_micro_usd_per_million: value })}
                onCacheChange={(value) => onChange({ ethics_cache_price_micro_usd_per_million: value })}
              />
            )}
          </div>
          <div className="space-y-1.5">
            <label htmlFor={ethicsModusId} className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
              {t('ai.providers.ethicsMode')}
            </label>
            <Dropdown
              id={ethicsModusId}
              value={draft.ethics_mode || 'auto'}
              onChange={(mode) => onChange({ ethics_mode: mode as ProviderDraft['ethics_mode'] })}
              options={[
                { value: 'auto', label: t('ai.providers.ethicsModes.auto') },
                { value: 'critical', label: t('ai.providers.ethicsModes.critical') },
                { value: 'always', label: t('ai.providers.ethicsModes.always') },
                { value: 'off', label: t('ai.providers.ethicsModes.off') },
              ]}
              aria-label={t('ai.providers.ethicsMode')}
            />
            <p className="msm-field-help">{t('ai.providers.ethicsModeHint')}</p>
          </div>
          {ethicsModell?.reasoning && ethicsModell.efforts.length > 0 && (
            <div className="space-y-1.5">
              <label htmlFor={ethicsStufeId} className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                {t('ai.providers.ethicsEffort')}
              </label>
              <Dropdown
                id={ethicsStufeId}
                value={draft.ethics_reasoning_effort || KEINE_ETHICS}
                onChange={(stufe) => onChange({
                  ethics_reasoning_effort: stufe === KEINE_ETHICS ? null : stufe,
                })}
                options={[
                  ...(ethicsModell.mandatory ? [] : [{ value: KEINE_ETHICS, label: t('ai.providers.ethicsEffortOff') }]),
                  ...ethicsModell.efforts.map((effort) => ({
                    value: effort,
                    label: t(`ai.reasoning.levels.${effort}`, { defaultValue: effort }),
                  })),
                ]}
                aria-label={t('ai.providers.ethicsEffort')}
              />
              <p className="msm-field-help">{t('ai.providers.ethicsEffortHint')}</p>
            </div>
          )}
        </div>
      </CollapsibleRoleCard>

      <CollapsibleRoleCard
        icon={<Brain className="h-3.5 w-3.5 text-primary" aria-hidden="true" />}
        titel={t('ai.providers.memorySection')}
        hint={t('ai.providers.memoryHint')}
        modelLabel={draft.memory_model}
        enabled={Boolean(draft.memory_enabled)}
        switchDisabled={!draft.memory_model?.trim()}
        switchAriaLabel={t('ai.providers.memoryEnabled')}
        onToggle={(memory_enabled) => onChange({ memory_enabled })}
        defaultOpen={Boolean(draft.memory_model)}
      >
        <div className="max-w-xl space-y-1.5">
          {models && models.length > 0 ? (
            <div className="space-y-1.5">
              <label htmlFor={gedaechtnisModellId} className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                {t('ai.providers.memoryModel')}
              </label>
              <Dropdown
                id={gedaechtnisModellId}
                value={draft.memory_model || KEIN_GEDAECHTNIS}
                onChange={(memory_model) => onChange({
                  memory_model: memory_model === KEIN_GEDAECHTNIS ? null : memory_model,
                  memory_enabled: memory_model !== KEIN_GEDAECHTNIS,
                })}
                searchable
                options={[
                  { value: KEIN_GEDAECHTNIS, label: t('ai.providers.memoryOff') },
                  ...(draft.memory_model && !models.some((m) => m.model_id === draft.memory_model)
                    ? [{ value: draft.memory_model, label: draft.memory_model }]
                    : []),
                  ...[...models].sort(sortiereModelleAlphabetisch).map((item) => ({
                    value: item.model_id,
                    label: item.model_id,
                    hint: modellHinweis(item, t),
                  })),
                ]}
                aria-label={t('ai.providers.memoryModel')}
              />
            </div>
          ) : (
            <ProviderInput
              label={t('ai.providers.memoryModel')}
              value={draft.memory_model ?? ''}
              onChange={(memory_model) => onChange({
                memory_model: memory_model || null,
                memory_enabled: Boolean(memory_model.trim()),
              })}
            />
          )}
          {gedaechtnisModell && <ModelCapabilities model={gedaechtnisModell} />}
          {draft.memory_model && (
            <ModellPreisPaar
              policy={waehrung}
              inputValue={draft.memory_input_price_micro_usd_per_million ?? null}
              outputValue={draft.memory_output_price_micro_usd_per_million ?? null}
              cacheValue={draft.memory_cache_price_micro_usd_per_million ?? null}
              onInputChange={(value) => onChange({ memory_input_price_micro_usd_per_million: value })}
              onOutputChange={(value) => onChange({ memory_output_price_micro_usd_per_million: value })}
              onCacheChange={(value) => onChange({ memory_cache_price_micro_usd_per_million: value })}
            />
          )}
        </div>
      </CollapsibleRoleCard>

      <CollapsibleRoleCard
        icon={<Sparkles className="h-3.5 w-3.5 text-primary" aria-hidden="true" />}
        titel={t('ai.providers.searchSummarySection')}
        hint={t('ai.providers.searchSummaryHint')}
        modelLabel={draft.search_summary_model}
        enabled={Boolean(draft.search_summary_enabled)}
        switchDisabled={!draft.search_summary_model?.trim()}
        switchAriaLabel={t('ai.providers.searchSummaryEnabled')}
        onToggle={(search_summary_enabled) => onChange({ search_summary_enabled })}
        defaultOpen={Boolean(draft.search_summary_model)}
      >
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div className="space-y-1.5">
            {models && models.length > 0 ? (
              <div className="space-y-1.5">
                <label htmlFor={suchzusammenfassungsModellId} className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                  {t('ai.providers.searchSummaryModel')}
                </label>
                <Dropdown
                  id={suchzusammenfassungsModellId}
                  value={draft.search_summary_model || KEINE_SUCHZUSAMMENFASSUNG}
                  onChange={(search_summary_model) => onChange({
                    search_summary_model: search_summary_model === KEINE_SUCHZUSAMMENFASSUNG ? null : search_summary_model,
                    search_summary_enabled: search_summary_model !== KEINE_SUCHZUSAMMENFASSUNG,
                  })}
                  searchable
                  options={[
                    { value: KEINE_SUCHZUSAMMENFASSUNG, label: t('ai.providers.searchSummaryOff') },
                    ...(draft.search_summary_model && !models.some((m) => m.model_id === draft.search_summary_model)
                      ? [{ value: draft.search_summary_model, label: draft.search_summary_model }]
                      : []),
                    ...[...models].sort(sortiereModelleAlphabetisch).map((item) => ({
                      value: item.model_id,
                      label: item.model_id,
                      hint: modellHinweis(item, t),
                    })),
                  ]}
                  aria-label={t('ai.providers.searchSummaryModel')}
                />
              </div>
            ) : (
              <ProviderInput
                label={t('ai.providers.searchSummaryModel')}
                value={draft.search_summary_model ?? ''}
                onChange={(search_summary_model) => onChange({
                  search_summary_model: search_summary_model || null,
                  search_summary_enabled: Boolean(search_summary_model.trim()),
                })}
              />
            )}
            {suchzusammenfassungsModell && <ModelCapabilities model={suchzusammenfassungsModell} />}
            {draft.search_summary_model && (
              <ModellPreisPaar
                policy={waehrung}
                inputValue={draft.search_summary_input_price_micro_usd_per_million ?? null}
                outputValue={draft.search_summary_output_price_micro_usd_per_million ?? null}
                cacheValue={draft.search_summary_cache_price_micro_usd_per_million ?? null}
                onInputChange={(value) => onChange({ search_summary_input_price_micro_usd_per_million: value })}
                onOutputChange={(value) => onChange({ search_summary_output_price_micro_usd_per_million: value })}
                onCacheChange={(value) => onChange({ search_summary_cache_price_micro_usd_per_million: value })}
              />
            )}
          </div>
          <div className="space-y-1.5">
            <label htmlFor={suchStufeId} className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
              {t('ai.providers.searchSummaryEffort')}
            </label>
            <Dropdown
              id={suchStufeId}
              value={draft.search_summary_reasoning_effort || KEINE_SUCHSTUFE}
              onChange={(stufe) => onChange({
                search_summary_reasoning_effort: stufe === KEINE_SUCHSTUFE ? null : stufe,
              })}
              disabled={!draft.search_summary_model?.trim()}
              options={[
                { value: KEINE_SUCHSTUFE, label: t('ai.providers.searchSummaryEffortOff') },
                ...SUCH_DENKSTUFEN.map((effort) => ({
                  value: effort,
                  label: t(`ai.reasoning.levels.${effort}`, { defaultValue: effort }),
                })),
              ]}
              aria-label={t('ai.providers.searchSummaryEffort')}
            />
            <p className="msm-field-help">{t('ai.providers.searchSummaryEffortHint')}</p>
          </div>
        </div>
      </CollapsibleRoleCard>
    </div>
  )
}

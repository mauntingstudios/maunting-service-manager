import { useId } from 'react'
import { ChevronDown, Coins, Mic, RefreshCw, Star, Volume2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import type { AiCatalogModel, AiCostPolicy, AiProviderAdmin, AiProviderKind, AiSprachweg } from '@/api/ai'
import { Badge, Button, Dropdown, Switch } from '@maunting/ui'

import {
  KEINE_SPRACHSTUFE,
  WIE_STANDARDMODELL,
  modellHinweis,
  realtimeModellOptionen,
  sortiereModelleAlphabetisch,
  sprachwegFuer,
  sprachwegStimmen,
  sprachwegStufen,
  stufenName,
  type ProviderDraft,
} from './providerHelpers'
import { ModelCapabilities, ProviderInput, RealtimePreisInput } from './ProviderFormPrimitives'

export function ProviderVoiceSection({
  draft,
  spec,
  models,
  loadingModels,
  fuehrtKatalog,
  sprachwege,
  sprachweg,
  anzeigeWeg,
  backendModell,
  eigenesBackendModell,
  sprachStufen,
  empfohlenesModell,
  waehrung,
  nachgeschlagen,
  onChange,
  onReloadModels,
}: {
  draft: ProviderDraft
  spec: AiProviderKind | null
  models: AiCatalogModel[] | null
  loadingModels: boolean
  fuehrtKatalog: boolean | null
  sprachwege: AiSprachweg[]
  sprachweg: AiSprachweg | null
  anzeigeWeg: AiSprachweg | null
  backendModell: AiCatalogModel | null
  eigenesBackendModell: AiCatalogModel | null
  sprachStufen: string[]
  empfohlenesModell: AiCatalogModel | null
  waehrung: Pick<AiCostPolicy, 'currency' | 'usd_rate'>
  nachgeschlagen: (kennung: string | null | undefined) => AiCatalogModel | null
  onChange: (patch: Partial<ProviderDraft>) => void
  onReloadModels: () => void
}) {
  const { t } = useTranslation()
  const realtimeModelId = useId()
  const realtimeVoiceId = useId()
  const realtimeReasoningId = useId()
  const realtimeLanguageId = useId()
  const realtimeVadId = useId()
  const realtimeBackendId = useId()
  const ttsModellId = useId()
  const stimmeId = useId()

  const wegText = (weg: AiSprachweg, feld: 'title' | 'hint' | 'voice' | 'reasoningHint') =>
    t(`ai.providers.realtime.wege.${weg.weg}.${feld}`)

  const hasRealtimePrice =
    draft.realtime_text_input_price_micro_usd_per_million != null ||
    draft.realtime_text_output_price_micro_usd_per_million != null ||
    draft.realtime_audio_input_price_micro_usd_per_million != null ||
    draft.realtime_audio_output_price_micro_usd_per_million != null ||
    draft.realtime_minute_price_micro_usd != null

  return (
    <div className="space-y-4">
      {sprachwege.length > 0 && (
        <div className="space-y-4 rounded-xl border border-outline-variant/40 bg-surface-container-low/35 p-4">
          <div className="flex items-start justify-between gap-4">
            <div>
              <h4 className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                {anzeigeWeg
                  ? wegText(anzeigeWeg, 'title')
                  : sprachwege.map((weg) => wegText(weg, 'title')).join(' · ')}
              </h4>
              <p className="msm-field-help mt-1">
                {anzeigeWeg ? wegText(anzeigeWeg, 'hint') : t('ai.providers.realtime.modelDecides')}
              </p>
            </div>
            <Switch
              checked={Boolean(draft.realtime_enabled || draft.realtime_default)}
              onCheckedChange={(checked) => onChange({ realtime_enabled: checked, realtime_default: checked })}
              disabled={!draft.realtime_model?.trim()}
              aria-label={t('ai.providers.realtime.enabled')}
            />
          </div>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div className="space-y-1.5">
              <label htmlFor={realtimeModelId} className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                {t('ai.providers.realtime.model')}
              </label>
              <Dropdown
                id={realtimeModelId}
                value={draft.realtime_model || null}
                onChange={(realtime_model) => {
                  const neu = sprachwegFuer(sprachwege, realtime_model)
                  const stimme = draft.realtime_voice?.toLowerCase()
                  const stufe = draft.realtime_reasoning_effort
                  onChange({
                    realtime_model,
                    realtime_voice: stimme && neu && !neu.stimmen.some((kandidat) => kandidat.toLowerCase() === stimme)
                      ? null
                      : draft.realtime_voice,
                    realtime_reasoning_effort: stufe && sprachwegStufen(neu, realtime_model, backendModell).includes(stufe)
                      ? stufe
                      : null,
                  })
                }}
                placeholder={t('ai.providers.modelChoose')}
                options={realtimeModellOptionen(models, t, sprachwege, draft.provider_kind === 'google', draft.realtime_model)}
                searchable
              />
            </div>

            <div className="space-y-1.5">
              <label htmlFor={realtimeVoiceId} className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                {anzeigeWeg ? wegText(anzeigeWeg, 'voice') : t('ai.providers.realtime.voiceAny')}
              </label>
              <Dropdown
                id={realtimeVoiceId}
                value={draft.realtime_voice || null}
                onChange={(realtime_voice) => onChange({ realtime_voice: realtime_voice as AiProviderAdmin['realtime_voice'] })}
                placeholder={t('ai.providers.realtime.voiceChoose')}
                options={sprachwegStimmen(sprachwege, sprachweg, t)}
              />
            </div>

            {sprachweg?.backend_modell && (
              <div className="space-y-1.5">
                {models && models.length > 0 ? (
                  <>
                    <label htmlFor={realtimeBackendId} className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                      {t('ai.providers.realtime.backendModel')}
                    </label>
                    <Dropdown
                      id={realtimeBackendId}
                      value={draft.realtime_backend_model || WIE_STANDARDMODELL}
                      onChange={(wahl) => {
                        const realtime_backend_model = wahl === WIE_STANDARDMODELL ? null : wahl
                        const kennung = realtime_backend_model || draft.default_model?.trim() || null
                        const neu = kennung
                          ? models.find((item) => item.model_id === kennung) ?? nachgeschlagen(kennung)
                          : null
                        const stufe = draft.realtime_reasoning_effort
                        onChange({
                          realtime_backend_model,
                          realtime_reasoning_effort: stufe && sprachwegStufen(sprachweg, draft.realtime_model, neu).includes(stufe)
                            ? stufe
                            : null,
                        })
                      }}
                      options={[
                        {
                          value: WIE_STANDARDMODELL,
                          label: draft.default_model?.trim()
                            ? t('ai.providers.realtime.backendModelDefault', { model: draft.default_model.trim() })
                            : t('ai.providers.realtime.backendModelMissing'),
                        },
                        ...(draft.realtime_backend_model && !models.some((item) => item.model_id === draft.realtime_backend_model)
                          ? [{ value: draft.realtime_backend_model, label: draft.realtime_backend_model }]
                          : []),
                        ...[...models]
                          .filter((item) => sprachwegFuer(sprachwege, item.model_id) === null)
                          .sort(sortiereModelleAlphabetisch)
                          .map((item) => ({ value: item.model_id, label: item.model_id, hint: modellHinweis(item, t) })),
                      ]}
                      searchable
                    />
                  </>
                ) : (
                  <ProviderInput
                    label={t('ai.providers.realtime.backendModel')}
                    value={draft.realtime_backend_model ?? ''}
                    placeholder={draft.default_model ?? ''}
                    onChange={(wert) => onChange({ realtime_backend_model: wert || null })}
                  />
                )}
                <p className="msm-field-help">{t('ai.providers.realtime.backendModelHint')}</p>
                {eigenesBackendModell && <ModelCapabilities model={eigenesBackendModell} />}
              </div>
            )}

            <div className="space-y-1.5">
              <label htmlFor={realtimeReasoningId} className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                {t('ai.providers.realtime.reasoning')}
              </label>
              <Dropdown
                id={realtimeReasoningId}
                value={draft.realtime_reasoning_effort || KEINE_SPRACHSTUFE}
                disabled={sprachStufen.length === 0 && !draft.realtime_reasoning_effort}
                onChange={(stufe) => onChange({ realtime_reasoning_effort: stufe === KEINE_SPRACHSTUFE ? null : stufe })}
                options={[
                  {
                    value: KEINE_SPRACHSTUFE,
                    label: sprachweg?.denkt_im_backend
                      ? t('ai.providers.realtime.reasoningDefault')
                      : t('ai.providers.realtime.reasoningOff'),
                  },
                  ...sprachStufen.map((stufe) => ({ value: stufe, label: stufenName(stufe, t) })),
                  ...(draft.realtime_reasoning_effort && !sprachStufen.includes(draft.realtime_reasoning_effort)
                    ? [{
                        value: draft.realtime_reasoning_effort,
                        label: stufenName(draft.realtime_reasoning_effort, t),
                        hint: t('ai.providers.realtime.reasoningStale'),
                      }]
                    : []),
                ]}
              />
              <p className="msm-field-help">
                {anzeigeWeg ? wegText(anzeigeWeg, 'reasoningHint') : t('ai.providers.realtime.modelDecides')}
              </p>
            </div>

            <div className="space-y-1.5">
              <label htmlFor={realtimeLanguageId} className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                {t('ai.providers.realtime.language')}
              </label>
              <Dropdown
                id={realtimeLanguageId}
                value={draft.realtime_language || 'auto'}
                onChange={(value) => onChange({ realtime_language: value as AiProviderAdmin['realtime_language'] })}
                options={[
                  { value: 'auto', label: t('common.auto') },
                  { value: 'de', label: 'Deutsch' },
                  { value: 'en', label: 'English' },
                ]}
              />
            </div>

            {(anzeigeWeg?.vad ?? true) && (
              <div className="space-y-1.5">
                <label htmlFor={realtimeVadId} className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                  {t('ai.providers.realtime.vad')}
                </label>
                <Dropdown
                  id={realtimeVadId}
                  value={draft.realtime_vad_eagerness || 'auto'}
                  onChange={(value) => onChange({ realtime_vad_eagerness: value as AiProviderAdmin['realtime_vad_eagerness'] })}
                  options={['auto', 'low', 'medium', 'high'].map((value) => ({
                    value,
                    label: t(`ai.providers.realtime.vadValues.${value}`),
                  }))}
                />
              </div>
            )}
          </div>

          <details className="group rounded-lg border border-outline-variant/25 bg-surface-container/30 px-3 py-2">
            <summary className="flex cursor-pointer list-none items-center justify-between gap-2 text-xs font-medium text-on-surface-variant hover:text-on-surface [&::-webkit-details-marker]:hidden">
              <span className="inline-flex items-center gap-1.5">
                <Coins className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                <span>{t('ai.providers.pricingToggle', { currency: waehrung.currency })}</span>
              </span>
              <span className="inline-flex items-center gap-2">
                {hasRealtimePrice && <Badge variant="success">{t('ai.providers.pricingSet')}</Badge>}
                <ChevronDown className="h-3.5 w-3.5 transition-transform group-open:rotate-180" aria-hidden="true" />
              </span>
            </summary>
            <div className="mt-3 grid grid-cols-1 gap-4 pb-1 md:grid-cols-2">
              <RealtimePreisInput
                label={anzeigeWeg?.backend_modell ? t('ai.providers.realtime.backendInputPrice') : t('ai.providers.realtime.textInputPrice')}
                value={draft.realtime_text_input_price_micro_usd_per_million ?? null}
                policy={waehrung}
                onChange={(value) => onChange({ realtime_text_input_price_micro_usd_per_million: value })}
              />
              <RealtimePreisInput
                label={anzeigeWeg?.backend_modell ? t('ai.providers.realtime.backendOutputPrice') : t('ai.providers.realtime.textOutputPrice')}
                value={draft.realtime_text_output_price_micro_usd_per_million ?? null}
                policy={waehrung}
                onChange={(value) => onChange({ realtime_text_output_price_micro_usd_per_million: value })}
              />
              {(anzeigeWeg?.audiopreise ?? true) && (
                <>
                  <RealtimePreisInput
                    label={t('ai.providers.realtime.audioInputPrice')}
                    value={draft.realtime_audio_input_price_micro_usd_per_million ?? null}
                    policy={waehrung}
                    onChange={(value) => onChange({ realtime_audio_input_price_micro_usd_per_million: value })}
                  />
                  <RealtimePreisInput
                    label={t('ai.providers.realtime.audioOutputPrice')}
                    value={draft.realtime_audio_output_price_micro_usd_per_million ?? null}
                    policy={waehrung}
                    onChange={(value) => onChange({ realtime_audio_output_price_micro_usd_per_million: value })}
                  />
                </>
              )}
              {anzeigeWeg?.minutenpreis && (
                <RealtimePreisInput
                  label={t('ai.providers.realtime.minutePrice')}
                  value={draft.realtime_minute_price_micro_usd ?? null}
                  policy={waehrung}
                  onChange={(value) => onChange({ realtime_minute_price_micro_usd: value })}
                />
              )}
            </div>
            {anzeigeWeg?.minutenpreis && (
              <p className="msm-field-help mt-2">{t('ai.providers.realtime.minutePriceHint')}</p>
            )}
          </details>

          {draft.realtime_default && (
            <p className="text-xs text-on-surface-variant">{t('ai.providers.realtime.legacyPaused')}</p>
          )}
        </div>
      )}

      {spec?.protokoll === 'tts' && (
        <div className="space-y-4 rounded-xl border border-outline-variant/40 bg-surface-container-low/35 p-4">
          <div className="space-y-1.5">
            <div className="flex items-end gap-2">
              <div className="min-w-0 flex-1">
                {models && models.length > 0 ? (
                  <div className="space-y-1.5">
                    <label htmlFor={ttsModellId} className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                      <Mic className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                      <span>{t('ai.providers.ttsModel')}</span>
                    </label>
                    <Dropdown
                      id={ttsModellId}
                      value={draft.default_model || null}
                      onChange={(default_model) => onChange({ default_model: default_model || '' })}
                      placeholder={t('ai.providers.modelChoose')}
                      searchable
                      options={[
                        ...(draft.default_model && !models.some((item) => item.model_id === draft.default_model)
                          ? [{ value: draft.default_model, label: draft.default_model }]
                          : []),
                        ...[...models].sort(sortiereModelleAlphabetisch).map((item) => ({
                          value: item.model_id,
                          label: item.model_id,
                          hint: modellHinweis(item, t),
                          icon: item.recommended
                            ? <Star className="h-3.5 w-3.5 fill-current text-primary" aria-hidden="true" />
                            : undefined,
                        })),
                      ]}
                      aria-label={t('ai.providers.ttsModel')}
                    />
                  </div>
                ) : (
                  <ProviderInput
                    label={<span className="inline-flex items-center gap-1.5"><Mic className="h-3.5 w-3.5 text-primary" aria-hidden="true" /><span>{t('ai.providers.ttsModel')}</span></span>}
                    value={draft.default_model ?? ''}
                    onChange={(default_model) => onChange({ default_model })}
                  />
                )}
              </div>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                disabled={!draft.provider_kind || loadingModels || fuehrtKatalog === false}
                onClick={onReloadModels}
                aria-label={t('ai.providers.reloadModels')}
              >
                <RefreshCw className={`h-4 w-4 ${loadingModels ? 'animate-spin' : ''}`} aria-hidden="true" />
              </Button>
            </div>
            {models === null && !loadingModels && draft.provider_kind && (
              <p className="msm-field-help">{t('ai.providers.catalogUnavailable')}</p>
            )}
            {models !== null && models.length === 0 && !loadingModels && spec.katalog_braucht_schluessel && (
              <p className="msm-field-help">{t('ai.providers.catalogNeedsKey')}</p>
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
          </div>
          <div className="space-y-1.5">
            <label htmlFor={stimmeId} className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
              <Volume2 className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
              <span>{t('ai.providers.defaultVoice')}</span>
            </label>
            <input
              id={stimmeId}
              type="text"
              className="msm-input w-full"
              autoComplete="off"
              spellCheck={false}
              value={draft.default_voice ?? ''}
              onChange={(ereignis) => onChange({ default_voice: ereignis.target.value })}
              placeholder="21m00Tcm4TlvDq8ikWAM"
              aria-label={t('ai.providers.defaultVoice')}
            />
            <p className="msm-field-help">{t('ai.providers.defaultVoiceHint')}</p>
          </div>
        </div>
      )}
    </div>
  )
}

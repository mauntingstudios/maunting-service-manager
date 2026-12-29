import type { TFunction } from 'i18next'

import type {
  AiCatalogModel,
  AiProviderAdmin,
  AiProviderKind,
  AiProviderWrite,
  AiSprachweg,
  CustomChatProtocol,
  CustomReasoningDialect,
} from '@/api/ai'
import i18n from '@/i18n'

export interface ProviderDraft extends AiProviderWrite {
  id?: number
  operator_key_configured?: boolean
  operator_key_hint?: string | null
  saved_custom_base_url?: string | null
  saved_custom_chat_protocol?: CustomChatProtocol
}

export const CUSTOM_MAX_TOKENS = 10_000_000

export const CUSTOM_PRESETS: readonly {
  id: 'ollama' | 'lmstudio' | 'llamacpp' | 'vllm' | 'anthropic' | 'whisper'
  url: string
  protocol: CustomChatProtocol
  reasoningDialect: CustomReasoningDialect
  requiresApiKey: boolean
  skipAutoDefaultModel?: boolean
}[] = [
  {
    id: 'ollama',
    url: 'http://127.0.0.1:11434/v1',
    protocol: 'chat_completions',
    reasoningDialect: 'think_tags',
    requiresApiKey: false,
  },
  {
    id: 'lmstudio',
    url: 'http://127.0.0.1:1234/v1',
    protocol: 'chat_completions',
    reasoningDialect: 'think_tags',
    requiresApiKey: false,
  },
  {
    id: 'llamacpp',
    url: 'http://127.0.0.1:8080/v1',
    protocol: 'chat_completions',
    reasoningDialect: 'think_tags',
    requiresApiKey: false,
  },
  {
    id: 'vllm',
    url: 'https://gpu.example.com/v1',
    protocol: 'chat_completions',
    reasoningDialect: 'reasoning',
    requiresApiKey: true,
  },
  {
    id: 'anthropic',
    url: 'https://api.example.com/v1',
    protocol: 'anthropic_messages',
    reasoningDialect: 'anthropic_thinking',
    requiresApiKey: true,
  },
  {
    id: 'whisper',
    url: 'http://127.0.0.1:8000/v1',
    protocol: 'chat_completions',
    reasoningDialect: 'none',
    requiresApiKey: false,
    skipAutoDefaultModel: true,
  },
]

export function canonicalComparableUrl(raw: string | null | undefined): string {
  return (raw ?? '').trim().replace(/\/+$/, '')
}

export function customUrlFormatOk(raw: string | null | undefined): boolean {
  const trimmed = (raw ?? '').trim()
  if (!trimmed || trimmed.length > 512) return false
  if (/[?#\s]/.test(trimmed)) return false
  try {
    const parsed = new URL(trimmed)
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return false
    if (parsed.username || parsed.password || trimmed.includes('@') || trimmed.includes('%')) {
      return false
    }
    return Boolean(parsed.hostname)
  } catch {
    return false
  }
}

export function parseTokenOverride(raw: string): { valid: boolean; value: number | null } {
  const trimmed = raw.trim()
  if (!trimmed) return { valid: true, value: null }
  if (!/^\d+$/.test(trimmed)) return { valid: false, value: null }
  const parsed = Number(trimmed)
  if (!Number.isSafeInteger(parsed) || parsed < 1 || parsed > CUSTOM_MAX_TOKENS) {
    return { valid: false, value: null }
  }
  return { valid: true, value: parsed }
}

/** Auswahlwerte für „aus" / „Standard" im `@maunting/ui`-Dropdown. */
export const KEIN_WORKER = '__aus__'
export const KEINE_ETHICS = '__aus__'
export const KEIN_GEDAECHTNIS = '__aus__'
export const KEINE_SUCHZUSAMMENFASSUNG = '__aus__'
export const SUCH_DENKSTUFEN = ['minimal', 'low', 'medium', 'high', 'xhigh', 'max'] as const
export const KEINE_SUCHSTUFE = '__aus__'
export const KEINE_TRANSKRIPTION = '__aus__'
export const KEINE_SPRACHSTUFE = '__aus__'
export const WIE_STANDARDMODELL = '__standard__'

/** Ob ein Sprachweg dieses Modell spricht (`Sprachweg.passt` im Backend). */
export function wegPasst(weg: AiSprachweg, modell: string | null | undefined): boolean {
  const kennung = (modell ?? '').trim().toLowerCase()
  return Boolean(kennung)
    && kennung.includes(weg.merkmal)
    && !weg.ausschluesse.some((teil) => kennung.includes(teil))
}

/** Der erste Weg des Anbieters, der das Modell spricht (`sprachweg_fuer`). */
export function sprachwegFuer(wege: AiSprachweg[], modell: string | null | undefined): AiSprachweg | null {
  return wege.find((weg) => wegPasst(weg, modell)) ?? null
}

/** `Sprachweg.nimmt_denkstufe`: ob der Weg bei diesem Modell eine Stufe annimmt. */
export function nimmtDenkstufe(weg: AiSprachweg | null, modell: string | null | undefined): boolean {
  if (!weg || weg.denkstufen.length === 0) return false
  if (weg.denkstufen_merkmal === null) return true
  return (modell ?? '').trim().toLowerCase().includes(weg.denkstufen_merkmal)
}

/** Die Denkstufen, die ein Sprachweg bei diesem Modell zur Wahl stellt. */
export function sprachwegStufen(
  weg: AiSprachweg | null,
  modell: string | null | undefined,
  backend: AiCatalogModel | null,
): string[] {
  if (!weg || !nimmtDenkstufe(weg, modell)) return []
  if (!weg.denkt_im_backend || backend === null) return weg.denkstufen
  if (backend.reasoning !== true) return []
  return weg.denkstufen.filter((stufe) =>
    stufe === 'none' ? !backend.mandatory : backend.efforts.includes(stufe))
}

/** Die Stimmen des gewählten Weges — oder aller Wege des Anbieters. */
export function sprachwegStimmen(
  wege: AiSprachweg[],
  weg: AiSprachweg | null,
  t: TFunction,
) {
  const gesehen = new Set<string>()
  const optionen: { value: string; label: string; hint?: string }[] = []
  for (const quelle of weg ? [weg] : wege) {
    for (const stimme of quelle.stimmen) {
      if (gesehen.has(stimme.toLowerCase())) continue
      gesehen.add(stimme.toLowerCase())
      optionen.push({
        value: stimme,
        label: stimme,
        hint: quelle.empfohlene_stimmen.includes(stimme) ? t('ai.providers.recommended') : undefined,
      })
    }
  }
  return optionen
}

/** Der Name einer Denkstufe; `none` ist dasselbe „aus" wie überall im Panel. */
export function stufenName(stufe: string, t: TFunction): string {
  return stufe === 'none' ? t('ai.reasoning.off') : t(`ai.reasoning.levels.${stufe}`, { defaultValue: stufe })
}

export function isGoogleLiveModel(modelId: string): boolean {
  const m = modelId.toLowerCase()
  return (
    m.includes('live') ||
    m.includes('realtime') ||
    m.includes('2.5-flash') ||
    m.includes('2.0-flash') ||
    m.includes('flash-exp')
  )
}

export function realtimeModellOptionen(
  models: AiCatalogModel[] | null | undefined,
  t: TFunction,
  wege: AiSprachweg[],
  isGoogle = false,
  currentModel?: string | null,
) {
  const wegHinweis = (modell: string) => {
    const weg = wege.length > 1 ? sprachwegFuer(wege, modell) : null
    return weg ? t(`ai.providers.realtime.wege.${weg.weg}.title`) : null
  }
  const hinweis = (...teile: (string | null | undefined)[]) =>
    teile.filter(Boolean).join(' · ') || undefined
  let ausKatalog: { value: string; label: string; hint?: string }[]
  if (isGoogle) {
    ausKatalog = (models ?? [])
      .filter((item) => sprachwegFuer(wege, item.model_id) !== null && isGoogleLiveModel(item.model_id))
      .map((item) => ({
        value: item.model_id,
        label: item.name && item.name !== item.model_id ? `${item.name} (${item.model_id})` : item.model_id,
        hint: modellHinweis(item, t),
      }))
  } else {
    ausKatalog = (models ?? [])
      .filter((item) => sprachwegFuer(wege, item.model_id) !== null)
      .map((item) => ({
        value: item.model_id,
        label: item.model_id,
        hint: hinweis(wegHinweis(item.model_id), modellHinweis(item, t)),
      }))
  }
  const vorhanden = new Set(ausKatalog.map((item) => item.value))
  for (const model of wege.flatMap((weg) => weg.empfohlene_modelle)) {
    if (!vorhanden.has(model)) {
      ausKatalog.push({ value: model, label: model, hint: hinweis(wegHinweis(model), t('ai.providers.recommended')) })
      vorhanden.add(model)
    }
  }
  ausKatalog.sort((a, b) => a.value.localeCompare(b.value, undefined, { sensitivity: 'base', numeric: true }))
  if (currentModel && !vorhanden.has(currentModel)) {
    ausKatalog.unshift({ value: currentModel, label: currentModel })
  }
  return ausKatalog
}

/** Sortiert Modelle alphabetisch (mit `numeric: true`). */
export function sortiereModelleAlphabetisch<T extends { model_id: string }>(a: T, b: T): number {
  return a.model_id.localeCompare(b.model_id, undefined, { sensitivity: 'base', numeric: true })
}

/** Hinweiszeile unter einer Modellzeile: Anzeigename, Empfehlung, Bildsicht, Kontext. */
export function modellHinweis(item: AiCatalogModel, t: TFunction): string | undefined {
  const teile = [
    item.name !== item.model_id ? item.name : null,
    item.recommended ? t('ai.providers.recommended') : null,
    item.vision ? t('ai.providers.vision') : null,
    item.context_tokens != null
      ? t('ai.providers.contextShort', { tokens: tokenzahl(item.context_tokens, true) })
      : null,
  ].filter(Boolean)
  return teile.length > 0 ? teile.join(' · ') : undefined
}

export function tokenzahl(anzahl: number, kompakt = false): string {
  return new Intl.NumberFormat(
    i18n.language,
    kompakt ? { notation: 'compact', maximumFractionDigits: 2 } : undefined,
  ).format(anzahl)
}

export function kalendertag(iso: string | null | undefined): string | null {
  if (!iso || !/^\d{4}-\d{2}-\d{2}$/.test(iso)) return null
  const datum = new Date(`${iso}T00:00:00Z`)
  if (Number.isNaN(datum.getTime())) return null
  return new Intl.DateTimeFormat(i18n.language, { dateStyle: 'long', timeZone: 'UTC' }).format(datum)
}

export const EMPTY_PROVIDER: ProviderDraft = {
  name: '',
  provider_kind: '',
  default_model: '',
  enabled_models: [],
  allow_all_models: false,
  enabled: true,
  requires_api_key: true,
  token_price_micro_usd_per_million: null,
  standard_input_price_micro_usd_per_million: null,
  standard_output_price_micro_usd_per_million: null,
  standard_cache_price_micro_usd_per_million: null,
  worker_input_price_micro_usd_per_million: null,
  worker_output_price_micro_usd_per_million: null,
  worker_cache_price_micro_usd_per_million: null,
  ethics_input_price_micro_usd_per_million: null,
  ethics_output_price_micro_usd_per_million: null,
  ethics_cache_price_micro_usd_per_million: null,
  memory_input_price_micro_usd_per_million: null,
  memory_output_price_micro_usd_per_million: null,
  memory_cache_price_micro_usd_per_million: null,
  standard_enabled: false,
  worker_enabled: false,
  ethics_enabled: false,
  memory_enabled: false,
  transcription_enabled: false,
  realtime_enabled: false,
  default_voice: null,
  transcription_model: null,
  realtime_default: false,
  realtime_model: null,
  realtime_voice: null,
  realtime_reasoning_effort: null,
  realtime_language: 'auto',
  realtime_vad_eagerness: 'auto',
  realtime_text_input_price_micro_usd_per_million: null,
  realtime_text_output_price_micro_usd_per_million: null,
  realtime_audio_input_price_micro_usd_per_million: null,
  realtime_audio_output_price_micro_usd_per_million: null,
  realtime_backend_model: null,
  realtime_minute_price_micro_usd: null,
  worker_model: null,
  worker_reasoning_effort: null,
  ethics_model: null,
  ethics_reasoning_effort: null,
  ethics_mode: 'auto',
  memory_model: null,
  search_summary_model: null,
  search_summary_reasoning_effort: null,
  search_summary_enabled: false,
  search_summary_input_price_micro_usd_per_million: null,
  search_summary_output_price_micro_usd_per_million: null,
  search_summary_cache_price_micro_usd_per_million: null,
  azure_resource_name: null,
  custom_base_url: null,
  custom_chat_protocol: 'chat_completions',
  custom_reasoning_dialect: 'none',
  custom_context_tokens: null,
  custom_max_output_tokens: null,
  custom_supports_vision: null,
  operator_api_key: '',
}

export function toDraft(provider: AiProviderAdmin): ProviderDraft {
  const customProtocol = provider.custom_chat_protocol ?? 'chat_completions'
  return {
    id: provider.id,
    name: provider.name,
    provider_kind: provider.provider_kind,
    default_model: provider.default_model,
    enabled_models: provider.enabled_models ?? [],
    allow_all_models: provider.allow_all_models ?? false,
    enabled: provider.enabled,
    requires_api_key: provider.requires_api_key,
    token_price_micro_usd_per_million: provider.token_price_micro_usd_per_million,
    standard_input_price_micro_usd_per_million: provider.standard_input_price_micro_usd_per_million,
    standard_output_price_micro_usd_per_million: provider.standard_output_price_micro_usd_per_million,
    standard_cache_price_micro_usd_per_million: provider.standard_cache_price_micro_usd_per_million ?? null,
    worker_input_price_micro_usd_per_million: provider.worker_input_price_micro_usd_per_million,
    worker_output_price_micro_usd_per_million: provider.worker_output_price_micro_usd_per_million,
    worker_cache_price_micro_usd_per_million: provider.worker_cache_price_micro_usd_per_million ?? null,
    ethics_input_price_micro_usd_per_million: provider.ethics_input_price_micro_usd_per_million,
    ethics_output_price_micro_usd_per_million: provider.ethics_output_price_micro_usd_per_million,
    ethics_cache_price_micro_usd_per_million: provider.ethics_cache_price_micro_usd_per_million ?? null,
    memory_input_price_micro_usd_per_million: provider.memory_input_price_micro_usd_per_million ?? null,
    memory_output_price_micro_usd_per_million: provider.memory_output_price_micro_usd_per_million ?? null,
    memory_cache_price_micro_usd_per_million: provider.memory_cache_price_micro_usd_per_million ?? null,
    search_summary_input_price_micro_usd_per_million: provider.search_summary_input_price_micro_usd_per_million ?? null,
    search_summary_output_price_micro_usd_per_million: provider.search_summary_output_price_micro_usd_per_million ?? null,
    search_summary_cache_price_micro_usd_per_million: provider.search_summary_cache_price_micro_usd_per_million ?? null,
    standard_enabled: provider.standard_enabled ?? Boolean(provider.default_model),
    worker_enabled: provider.worker_enabled ?? Boolean(provider.worker_model),
    ethics_enabled: provider.ethics_enabled ?? Boolean(provider.ethics_model),
    memory_enabled: provider.memory_enabled ?? false,
    search_summary_enabled: provider.search_summary_enabled ?? false,
    transcription_enabled: provider.transcription_enabled ?? Boolean(provider.transcription_model),
    realtime_enabled: provider.realtime_enabled ?? provider.realtime_default ?? false,
    default_voice: provider.default_voice,
    transcription_model: provider.transcription_model,
    realtime_default: provider.realtime_default ?? false,
    realtime_model: provider.realtime_model ?? null,
    realtime_voice: provider.realtime_voice ?? null,
    realtime_reasoning_effort: provider.realtime_reasoning_effort ?? null,
    realtime_language: provider.realtime_language ?? 'auto',
    realtime_vad_eagerness: provider.realtime_vad_eagerness ?? 'auto',
    realtime_text_input_price_micro_usd_per_million: provider.realtime_text_input_price_micro_usd_per_million ?? null,
    realtime_text_output_price_micro_usd_per_million: provider.realtime_text_output_price_micro_usd_per_million ?? null,
    realtime_audio_input_price_micro_usd_per_million: provider.realtime_audio_input_price_micro_usd_per_million ?? null,
    realtime_audio_output_price_micro_usd_per_million: provider.realtime_audio_output_price_micro_usd_per_million ?? null,
    realtime_backend_model: provider.realtime_backend_model ?? null,
    realtime_minute_price_micro_usd: provider.realtime_minute_price_micro_usd ?? null,
    worker_model: provider.worker_model,
    worker_reasoning_effort: provider.worker_reasoning_effort,
    ethics_model: provider.ethics_model,
    ethics_reasoning_effort: provider.ethics_reasoning_effort,
    ethics_mode: provider.ethics_mode || 'auto',
    memory_model: provider.memory_model ?? null,
    search_summary_model: provider.search_summary_model ?? null,
    search_summary_reasoning_effort: provider.search_summary_reasoning_effort ?? null,
    azure_resource_name: provider.azure_resource_name,
    custom_base_url: provider.custom_base_url ?? null,
    custom_chat_protocol: customProtocol,
    custom_reasoning_dialect: provider.custom_reasoning_dialect ?? 'none',
    custom_context_tokens: provider.custom_context_tokens ?? null,
    custom_max_output_tokens: provider.custom_max_output_tokens ?? null,
    custom_supports_vision: provider.custom_supports_vision ?? null,
    saved_custom_base_url: provider.custom_base_url ?? null,
    saved_custom_chat_protocol: customProtocol,
    disable_safety: provider.disable_safety ?? false,
    operator_api_key: '',
    operator_key_configured: provider.operator_key_configured,
    operator_key_hint: provider.operator_key_hint,
    // Absicht „Key entfernen" gilt nur für genau einen Speichervorgang.
    clear_operator_api_key: false,
  }
}

export function buildProviderPayload(draft: ProviderDraft, kinds: AiProviderKind[]): AiProviderWrite {
  const gewaehlt = kinds.find((item) => item.kind === draft.provider_kind)
  const protokoll = gewaehlt?.protokoll
  const sprachwege = gewaehlt?.sprachwege ?? []
  const sprachweg = sprachwegFuer(sprachwege, draft.realtime_model)
  return {
    name: draft.name.trim(),
    provider_kind: draft.provider_kind,
    default_model: draft.default_model?.trim() || null,
    enabled_models: draft.enabled_models ?? [],
    allow_all_models: Boolean(draft.allow_all_models),
    enabled: draft.enabled,
    disable_safety: Boolean(draft.disable_safety),
    requires_api_key: draft.requires_api_key,
    standard_input_price_micro_usd_per_million: draft.standard_input_price_micro_usd_per_million ?? null,
    standard_output_price_micro_usd_per_million: draft.standard_output_price_micro_usd_per_million ?? null,
    standard_cache_price_micro_usd_per_million: draft.standard_cache_price_micro_usd_per_million ?? null,
    worker_input_price_micro_usd_per_million: draft.worker_input_price_micro_usd_per_million ?? null,
    worker_output_price_micro_usd_per_million: draft.worker_output_price_micro_usd_per_million ?? null,
    worker_cache_price_micro_usd_per_million: draft.worker_cache_price_micro_usd_per_million ?? null,
    ethics_input_price_micro_usd_per_million: draft.ethics_input_price_micro_usd_per_million ?? null,
    ethics_output_price_micro_usd_per_million: draft.ethics_output_price_micro_usd_per_million ?? null,
    ethics_cache_price_micro_usd_per_million: draft.ethics_cache_price_micro_usd_per_million ?? null,
    memory_input_price_micro_usd_per_million: draft.memory_input_price_micro_usd_per_million ?? null,
    memory_output_price_micro_usd_per_million: draft.memory_output_price_micro_usd_per_million ?? null,
    memory_cache_price_micro_usd_per_million: draft.memory_cache_price_micro_usd_per_million ?? null,
    search_summary_input_price_micro_usd_per_million: draft.search_summary_input_price_micro_usd_per_million ?? null,
    search_summary_output_price_micro_usd_per_million: draft.search_summary_output_price_micro_usd_per_million ?? null,
    search_summary_cache_price_micro_usd_per_million: draft.search_summary_cache_price_micro_usd_per_million ?? null,
    standard_enabled: draft.id ? Boolean(draft.standard_enabled && draft.default_model?.trim()) : Boolean(draft.default_model?.trim()),
    worker_enabled: draft.id ? Boolean(draft.worker_enabled && draft.worker_model?.trim()) : Boolean(draft.worker_model?.trim()),
    ethics_enabled: draft.id ? Boolean(draft.ethics_enabled && draft.ethics_model?.trim()) : Boolean(draft.ethics_model?.trim()),
    memory_enabled: draft.id ? Boolean(draft.memory_enabled && draft.memory_model?.trim()) : Boolean(draft.memory_model?.trim()),
    search_summary_enabled: draft.id ? Boolean(draft.search_summary_enabled && draft.search_summary_model?.trim()) : Boolean(draft.search_summary_model?.trim()),
    transcription_enabled: draft.id ? Boolean(draft.transcription_enabled && draft.transcription_model?.trim()) : Boolean(draft.transcription_model?.trim()),
    realtime_enabled: draft.id ? Boolean((draft.realtime_enabled || draft.realtime_default) && draft.realtime_model?.trim()) : Boolean(draft.realtime_model?.trim()),
    ...(protokoll === 'tts' ? { default_voice: draft.default_voice?.trim() || null } : {}),
    ...(protokoll === 'chat_completions'
      ? {
          transcription_model: gewaehlt?.kann_hoeren
            ? draft.transcription_model?.trim() || null
            : null,
          worker_model: draft.worker_model?.trim() || null,
          worker_reasoning_effort: draft.worker_model?.trim()
            ? draft.worker_reasoning_effort || null
            : null,
          ethics_model: draft.ethics_model?.trim() || null,
          ethics_reasoning_effort: draft.ethics_model?.trim()
            ? draft.ethics_reasoning_effort || null
            : null,
          ethics_mode: draft.ethics_mode || 'auto',
          memory_model: draft.memory_model?.trim() || null,
          search_summary_model: draft.search_summary_model?.trim() || null,
          search_summary_reasoning_effort: draft.search_summary_reasoning_effort || null,
          ...(sprachwege.length > 0 ? {
            realtime_default: Boolean(draft.realtime_default || draft.realtime_enabled),
            realtime_enabled: Boolean(draft.realtime_enabled || draft.realtime_default),
            realtime_model: draft.realtime_model?.trim() || null,
            realtime_voice: draft.realtime_voice || null,
            realtime_reasoning_effort: nimmtDenkstufe(sprachweg, draft.realtime_model)
              ? draft.realtime_reasoning_effort || null
              : null,
            realtime_language: draft.realtime_language || 'auto',
            realtime_vad_eagerness: draft.realtime_vad_eagerness || 'auto',
            realtime_backend_model: draft.realtime_backend_model?.trim() || null,
            realtime_text_input_price_micro_usd_per_million: draft.realtime_text_input_price_micro_usd_per_million ?? null,
            realtime_text_output_price_micro_usd_per_million: draft.realtime_text_output_price_micro_usd_per_million ?? null,
            realtime_audio_input_price_micro_usd_per_million: draft.realtime_audio_input_price_micro_usd_per_million ?? null,
            realtime_audio_output_price_micro_usd_per_million: draft.realtime_audio_output_price_micro_usd_per_million ?? null,
            realtime_minute_price_micro_usd: draft.realtime_minute_price_micro_usd ?? null,
          } : {}),
        }
      : {}),
    ...(gewaehlt?.ressource_noetig
      ? { azure_resource_name: draft.azure_resource_name?.trim() || null }
      : {}),
    ...(gewaehlt?.adresse_eintragbar
      ? {
          custom_base_url: draft.custom_base_url?.trim() || null,
          custom_chat_protocol: draft.custom_chat_protocol || 'chat_completions',
          custom_reasoning_dialect: draft.custom_reasoning_dialect || 'none',
          custom_context_tokens: draft.custom_context_tokens ?? null,
          custom_max_output_tokens: draft.custom_max_output_tokens ?? null,
          custom_supports_vision: draft.custom_supports_vision ?? null,
        }
      : {}),
    ...(draft.operator_api_key ? { operator_api_key: draft.operator_api_key } : {}),
    ...(draft.clear_operator_api_key ? { clear_operator_api_key: true } : {}),
  }
}

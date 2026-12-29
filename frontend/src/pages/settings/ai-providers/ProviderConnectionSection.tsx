import { useId } from 'react'
import { AlertCircle, ChevronDown, HelpCircle, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import type { AiProviderKind, CustomChatProtocol, CustomReasoningDialect } from '@/api/ai'
import { Dropdown, Input, Kurzinfo, PasswordInput } from '@maunting/ui'

import {
  CUSTOM_PRESETS,
  parseTokenOverride,
  type ProviderDraft,
} from './providerHelpers'
import { ProviderInput, Toggle } from './ProviderFormPrimitives'

function LabelHint({ text }: { text: string }) {
  return (
    <Kurzinfo text={text} portal seite="anfang">
      <span
        tabIndex={0}
        aria-label={text}
        className="inline-flex cursor-help items-center text-on-surface-variant/75 hover:text-on-surface focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary rounded-full"
      >
        <HelpCircle className="h-3.5 w-3.5" aria-hidden="true" />
      </span>
    </Kurzinfo>
  )
}

export function ProviderConnectionSection({
  draft,
  kinds,
  spec,
  isCustom,
  adresse,
  disabled,
  customUrlError,
  customUrlChangedSinceSave,
  contextTokensText,
  maxOutputTokensText,
  contextTokensError,
  maxOutputTokensError,
  onChange,
  onContextTokensChange,
  onContextTokensBlur,
  onMaxOutputTokensChange,
  onMaxOutputTokensBlur,
  onUrlBlur,
  onSelectPreset,
  onKindSelected,
}: {
  draft: ProviderDraft
  kinds: AiProviderKind[]
  spec: AiProviderKind | null
  isCustom: boolean
  adresse: string
  disabled: boolean
  customUrlError?: string
  customUrlChangedSinceSave: boolean
  contextTokensText: string
  maxOutputTokensText: string
  contextTokensError?: string
  maxOutputTokensError?: string
  onChange: (patch: Partial<ProviderDraft>) => void
  onContextTokensChange: (text: string) => void
  onContextTokensBlur: () => void
  onMaxOutputTokensChange: (text: string) => void
  onMaxOutputTokensBlur: () => void
  onUrlBlur: () => void
  onSelectPreset: (skipAutoDefaultModel: boolean) => void
  onKindSelected: () => void
}) {
  const { t } = useTranslation()
  const keyId = useId()
  const kindId = useId()
  const ressourceId = useId()
  const customProtocolId = useId()
  const customDialectId = useId()
  const customVisionId = useId()

  const customVisionValue: 'auto' | 'true' | 'false' =
    draft.custom_supports_vision === true
      ? 'true'
      : draft.custom_supports_vision === false
        ? 'false'
        : 'auto'

  const hasCustomErrors = Boolean(contextTokensError || maxOutputTokensError)

  const kindHintText = spec
    ? spec.adresse_eintragbar
      ? t('ai.providers.custom.kindHint')
      : t('ai.providers.kindHint', { url: adresse })
    : null

  return (
    <div className="space-y-4">
      {/* Zeile 1: Name & Anbieter (immer sofort im Fokus) */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <ProviderInput label={t('common.name')} value={draft.name} onChange={(name) => onChange({ name })} />
        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <label htmlFor={kindId} className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
              <span>{t('ai.providers.kind')}</span>
              {kindHintText && <LabelHint text={kindHintText} />}
            </label>
            {spec && !spec.adresse_eintragbar && spec.key_url && (
              <a href={spec.key_url} target="_blank" rel="noreferrer" className="text-xs font-medium text-primary hover:underline">
                {t('ai.providers.keyLink')}
              </a>
            )}
          </div>
          <Dropdown
            id={kindId}
            value={draft.provider_kind || null}
            onChange={(kind) => {
              const nextSpec = kinds.find((item) => item.kind === kind) ?? null
              const nextCustom = Boolean(nextSpec?.adresse_eintragbar)
              const patch: Partial<ProviderDraft> = {
                provider_kind: kind,
                default_model: '',
              }
              if (nextCustom && !isCustom) {
                patch.requires_api_key = false
                patch.custom_chat_protocol = draft.custom_chat_protocol || 'chat_completions'
                patch.custom_reasoning_dialect = draft.custom_reasoning_dialect || 'none'
              } else if (!nextCustom && isCustom) {
                patch.requires_api_key = true
              }
              onKindSelected()
              onChange(patch)
            }}
            placeholder={t('ai.providers.kindMissing')}
            options={kinds.map((item) => ({
              value: item.kind,
              label: item.label,
              hint: t(
                item.protokoll === 'chat_completions' && !item.kann_hoeren
                  ? 'ai.providers.protokoll.chat_only'
                  : `ai.providers.protokoll.${item.protokoll}`,
              ),
            }))}
          />
          {!draft.provider_kind && (
            <p className="text-xs text-status-destructive">{t('ai.providers.kindMissingHint')}</p>
          )}
          {spec?.protokoll === 'tts' && (
            <p className="text-xs text-on-surface-variant">{t('ai.providers.ttsHint')}</p>
          )}
        </div>
      </div>

      {/* Azure-Ressourcenname */}
      {spec?.ressource_noetig && (
        <div className="space-y-1.5">
          <label htmlFor={ressourceId} className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
            <span>{t('ai.providers.azureResource')}</span>
            <LabelHint text={t('ai.providers.azureResourceHint', { url: adresse })} />
          </label>
          <input
            id={ressourceId}
            type="text"
            className="msm-input w-full"
            autoComplete="off"
            spellCheck={false}
            value={draft.azure_resource_name ?? ''}
            onChange={(ereignis) => onChange({ azure_resource_name: ereignis.target.value })}
            placeholder={t('ai.providers.azureResourcePlaceholder')}
            aria-label={t('ai.providers.azureResource')}
          />
          {!draft.azure_resource_name?.trim() && (
            <p className="text-xs text-status-destructive">{t('ai.providers.azureResourceMissing')}</p>
          )}
        </div>
      )}

      {/* Custom-Endpunkt: nur Presets + Basis-URL direkt sichtbar */}
      {isCustom && (
        <div className="space-y-3 rounded-xl border border-outline-variant/35 bg-surface-container-low/30 p-4">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="mr-1 text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
              {t('ai.providers.custom.presetsLabel')}
            </span>
            {CUSTOM_PRESETS.map((preset) => (
              <button
                key={preset.id}
                type="button"
                onClick={() => {
                  onSelectPreset(Boolean(preset.skipAutoDefaultModel))
                  onChange({
                    custom_base_url: preset.url,
                    custom_chat_protocol: preset.protocol,
                    custom_reasoning_dialect: preset.reasoningDialect,
                    requires_api_key: preset.requiresApiKey,
                  })
                }}
                className="rounded-full border border-outline-variant/40 bg-surface-container px-2.5 py-1 text-xs font-medium text-on-surface transition-colors hover:border-primary/50 hover:bg-primary/10"
              >
                {t(`ai.providers.custom.presets.${preset.id}`)}
              </button>
            ))}
          </div>

          <Input
            label={t('ai.providers.custom.baseUrl')}
            type="text"
            autoComplete="off"
            spellCheck={false}
            value={draft.custom_base_url ?? ''}
            onChange={(event) => onChange({ custom_base_url: event.target.value })}
            onBlur={onUrlBlur}
            placeholder="http://127.0.0.1:11434/v1"
            error={customUrlError}
          />

          {customUrlChangedSinceSave && (
            <p
              role="status"
              className="flex items-start gap-2 rounded-lg border border-status-warning/40 bg-status-warning/10 p-3 text-xs leading-5 text-status-warning"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{t('ai.providers.custom.keyWipeWarning')}</span>
            </p>
          )}

          {/* Alle erweiterten Custom-Einstellungen standardmäßig eingeklappt */}
          <details open={hasCustomErrors} className="group rounded-lg border border-outline-variant/25 bg-surface-container/25 px-3 py-2">
            <summary className="flex cursor-pointer list-none items-center justify-between gap-2 text-xs font-medium text-on-surface-variant hover:text-on-surface [&::-webkit-details-marker]:hidden">
              <span>{t('ai.providers.custom.advancedSection')}</span>
              <ChevronDown className="h-3.5 w-3.5 transition-transform group-open:rotate-180" aria-hidden="true" />
            </summary>

            <div className="mt-3 space-y-4 pb-1">
              <Toggle
                label={t('ai.providers.custom.requiresApiKey')}
                checked={draft.requires_api_key}
                onChange={(requires_api_key) => onChange({ requires_api_key })}
              />

              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <div className="space-y-1.5">
                  <label htmlFor={customProtocolId} className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                    {t('ai.providers.custom.chatProtocol')}
                  </label>
                  <Dropdown
                    id={customProtocolId}
                    value={draft.custom_chat_protocol || 'chat_completions'}
                    onChange={(custom_chat_protocol) => onChange({
                      custom_chat_protocol: custom_chat_protocol as CustomChatProtocol,
                    })}
                    options={(['chat_completions', 'responses', 'anthropic_messages'] as const).map((proto) => ({
                      value: proto,
                      label: t(`ai.providers.custom.chatProtocols.${proto}`),
                    }))}
                  />
                </div>

                <div className="space-y-1.5">
                  <label htmlFor={customDialectId} className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                    {t('ai.providers.custom.reasoningDialect')}
                  </label>
                  <Dropdown
                    id={customDialectId}
                    value={draft.custom_reasoning_dialect || 'none'}
                    onChange={(custom_reasoning_dialect) => onChange({
                      custom_reasoning_dialect: custom_reasoning_dialect as CustomReasoningDialect,
                    })}
                    options={(['none', 'think_tags', 'reasoning_effort', 'reasoning', 'anthropic_thinking'] as const).map((dialect) => ({
                      value: dialect,
                      label: t(`ai.providers.custom.reasoningDialects.${dialect}`),
                    }))}
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                <Input
                  label={t('ai.providers.custom.contextTokens')}
                  type="text"
                  inputMode="numeric"
                  autoComplete="off"
                  value={contextTokensText}
                  onChange={(event) => {
                    const text = event.target.value
                    onContextTokensChange(text)
                    const parsed = parseTokenOverride(text)
                    if (parsed.valid) onChange({ custom_context_tokens: parsed.value })
                  }}
                  onBlur={onContextTokensBlur}
                  placeholder="32768"
                  error={contextTokensError}
                />

                <Input
                  label={t('ai.providers.custom.maxOutputTokens')}
                  type="text"
                  inputMode="numeric"
                  autoComplete="off"
                  value={maxOutputTokensText}
                  onChange={(event) => {
                    const text = event.target.value
                    onMaxOutputTokensChange(text)
                    const parsed = parseTokenOverride(text)
                    if (parsed.valid) onChange({ custom_max_output_tokens: parsed.value })
                  }}
                  onBlur={onMaxOutputTokensBlur}
                  placeholder="8192"
                  error={maxOutputTokensError}
                />

                <div className="space-y-1.5">
                  <label htmlFor={customVisionId} className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                    {t('ai.providers.custom.supportsVision')}
                  </label>
                  <Dropdown
                    id={customVisionId}
                    value={customVisionValue}
                    onChange={(val) => onChange({
                      custom_supports_vision: val === 'true' ? true : val === 'false' ? false : null,
                    })}
                    options={(['auto', 'true', 'false'] as const).map((option) => ({
                      value: option,
                      label: t(`ai.providers.custom.visionOptions.${option}`),
                    }))}
                  />
                </div>
              </div>

              <p className="text-xs text-on-surface-variant">
                {t('ai.providers.custom.noRealtimeNote')}
              </p>
            </div>
          </details>
        </div>
      )}

      {/* API-Key */}
      <div className="space-y-1.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <label htmlFor={keyId} className="block text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
            {t('ai.providers.operatorKey')}
          </label>
          {draft.clear_operator_api_key ? (
            <span className="flex items-center gap-1.5 text-xs text-status-warning">
              {t('ai.providers.keyWillBeCleared')}
              <button
                type="button"
                onClick={() => onChange({ clear_operator_api_key: false })}
                className="font-medium text-primary hover:underline"
              >
                {t('ai.providers.undoClearKey')}
              </button>
            </span>
          ) : draft.operator_key_configured ? (
            <button
              type="button"
              onClick={() => onChange({ clear_operator_api_key: true, operator_api_key: '' })}
              className="inline-flex items-center gap-1 text-xs text-on-surface-variant transition-colors hover:text-status-destructive"
              aria-label={t('ai.providers.clearKey')}
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{t('ai.providers.clearKey')}</span>
            </button>
          ) : null}
        </div>
        <PasswordInput
          id={keyId}
          autoComplete="new-password"
          disabled={disabled || draft.clear_operator_api_key}
          value={draft.operator_api_key ?? ''}
          placeholder={
            draft.clear_operator_api_key
              ? t('ai.providers.keyWillBeCleared')
              : draft.operator_key_configured
                ? t('ai.providers.keyConfigured', { hint: draft.operator_key_hint ?? '••••' })
                : t('ai.providers.keyOptional')
          }
          aria-label={t('ai.providers.operatorKey')}
          onChange={(event) => onChange({ operator_api_key: event.target.value, clear_operator_api_key: false })}
        />
      </div>

      {/* Aktiv-Schalter kompakt */}
      <div className="space-y-1 border-t border-outline-variant/20 pt-2">
        <Toggle label={t('ai.providers.enabled')} checked={draft.enabled} onChange={(enabled) => onChange({ enabled })} />
        {draft.provider_kind === 'google' && (
          <div className="flex items-center justify-between gap-4">
            <div className="inline-flex items-center gap-1.5 text-sm text-on-surface">
              <span>Sicherheitsfilter deaktivieren (BLOCK_NONE)</span>
              <LabelHint text={t('ai.providers.geminiSafetyOffHint')} />
            </div>
            <Toggle
              label=""
              checked={Boolean(draft.disable_safety)}
              onChange={(disable_safety) => onChange({ disable_safety })}
            />
          </div>
        )}
      </div>
    </div>
  )
}

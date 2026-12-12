import { useCallback, useEffect, useRef, useState } from 'react'
import { Check, RotateCcw, Save, SlidersHorizontal } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import {
  AI_CUSTOM_INSTRUCTIONS_MAX_CHARS,
  AI_STYLE_PRESETS,
  aiApi,
  type AiPersonalizationSettings,
  type AiStylePreset,
} from '@/api/ai'
import { SanitizedApiError } from '@/api/client'
import { toast } from '@/stores/toastStore'
import { Badge, Button, Textarea } from '@maunting/ui'

function normalizePersonalization(
  raw: Partial<AiPersonalizationSettings> | null | undefined,
): AiPersonalizationSettings {
  const preset = raw?.style_preset
  return {
    style_preset: preset && AI_STYLE_PRESETS.includes(preset) ? preset : 'singra',
    custom_instructions: typeof raw?.custom_instructions === 'string' ? raw.custom_instructions : '',
  }
}

/**
 * Persönliche Stilvorgaben und eigene Hinweise für Singra unter Profil -> Arbeit & KI.
 */
export function AiPersonalizationCard() {
  const { t } = useTranslation()
  const tRef = useRef(t)
  tRef.current = t
  const [stylePreset, setStylePreset] = useState<AiStylePreset>('singra')
  const [customInstructions, setCustomInstructions] = useState('')
  const [saved, setSaved] = useState<AiPersonalizationSettings>({
    style_preset: 'singra',
    custom_instructions: '',
  })
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const mountedRef = useRef(true)
  const requestSeqRef = useRef(0)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  const loadSettings = useCallback(async () => {
    const seq = ++requestSeqRef.current
    setLoading(true)
    setLoadError(null)
    try {
      const res = await aiApi.getPersonalization()
      if (!mountedRef.current || seq !== requestSeqRef.current) return
      const normalized = normalizePersonalization(res)
      setStylePreset(normalized.style_preset)
      setCustomInstructions(normalized.custom_instructions)
      setSaved(normalized)
    } catch (err) {
      if (!mountedRef.current || seq !== requestSeqRef.current) return
      const message =
        err instanceof SanitizedApiError ? err.message : tRef.current('ai.personalization.loadError')
      setLoadError(message)
    } finally {
      if (mountedRef.current && seq === requestSeqRef.current) {
        setLoading(false)
      }
    }
  }, [])

  useEffect(() => {
    void loadSettings()
  }, [loadSettings])

  const trimmedInstructions = customInstructions.trim()
  const charCount = customInstructions.length
  const tooLong = charCount > AI_CUSTOM_INSTRUCTIONS_MAX_CHARS
  const hasChanges =
    stylePreset !== saved.style_preset || trimmedInstructions !== saved.custom_instructions.trim()
  const isDefault =
    saved.style_preset === 'singra' && saved.custom_instructions.trim() === '' && !hasChanges
  const controlsDisabled = loading || saving || loadError !== null

  const persistPersonalization = async (
    payload: AiPersonalizationSettings,
    successKey: string,
  ) => {
    const seq = ++requestSeqRef.current
    setSaving(true)
    try {
      const updated = await aiApi.updatePersonalization(payload)
      if (!mountedRef.current || seq !== requestSeqRef.current) return
      const normalized = normalizePersonalization(updated)
      setStylePreset(normalized.style_preset)
      setCustomInstructions(normalized.custom_instructions)
      setSaved(normalized)
      toast.success(tRef.current(successKey))
    } catch (err) {
      if (!mountedRef.current || seq !== requestSeqRef.current) return
      toast.error(
        err instanceof SanitizedApiError ? err.message : tRef.current('ai.personalization.saveError'),
      )
    } finally {
      if (mountedRef.current && seq === requestSeqRef.current) {
        setSaving(false)
      }
    }
  }

  const handleSave = async () => {
    if (controlsDisabled || tooLong || !hasChanges) return
    await persistPersonalization(
      { style_preset: stylePreset, custom_instructions: trimmedInstructions },
      'ai.personalization.saved',
    )
  }

  const handleReset = async () => {
    if (controlsDisabled || isDefault) return
    await persistPersonalization(
      { style_preset: 'singra', custom_instructions: '' },
      'ai.personalization.resetSaved',
    )
  }

  return (
    <section
      className="msm-card space-y-5 p-6"
      aria-labelledby="ai-personalization-title"
    >
      <div>
        <div className="flex items-center gap-2">
          <SlidersHorizontal className="h-5 w-5 text-secondary" aria-hidden="true" />
          <h2
            id="ai-personalization-title"
            className="font-headline text-title-lg font-semibold text-on-surface"
          >
            {t('ai.personalization.title')}
          </h2>
        </div>
        <p className="mt-2 max-w-3xl text-sm text-on-surface-variant">
          {t('ai.personalization.description')}
        </p>
      </div>

      {loadError && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-status-destructive/40 bg-status-destructive/10 px-4 py-3 text-sm text-status-destructive"
        >
          <span>{loadError}</span>
          <Button type="button" size="sm" variant="secondary" onClick={() => void loadSettings()}>
            {t('ai.personalization.retry')}
          </Button>
        </div>
      )}

      <div className="space-y-2.5">
        <p id="ai-personalization-style-label" className="text-sm font-medium text-on-surface">
          {t('ai.personalization.styleLabel')}
        </p>
        <div
          role="group"
          aria-labelledby="ai-personalization-style-label"
          className="grid grid-cols-1 gap-3 sm:grid-cols-2"
        >
          {AI_STYLE_PRESETS.map((preset) => {
            const active = stylePreset === preset
            return (
              <button
                key={preset}
                type="button"
                aria-pressed={active}
                disabled={controlsDisabled}
                onClick={() => setStylePreset(preset)}
                className={`flex flex-col items-start rounded-xl border p-3.5 text-left transition-colors disabled:opacity-50 ${
                  active
                    ? 'border-primary bg-primary/10 text-on-surface'
                    : 'border-outline-variant/45 bg-surface-container-low/55 text-on-surface hover:border-primary/45 hover:bg-surface-container-low/80'
                }`}
              >
                <div className="flex w-full items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-semibold">
                      {t(`ai.personalization.presets.${preset}.title`)}
                    </span>
                    {preset === 'singra' && (
                      <Badge variant={active ? 'info' : 'default'}>
                        {t('ai.personalization.defaultBadge')}
                      </Badge>
                    )}
                  </div>
                  {active && (
                    <span className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-primary text-on-primary">
                      <Check className="h-3.5 w-3.5" aria-hidden="true" />
                    </span>
                  )}
                </div>
                <span className="mt-1.5 text-xs leading-5 text-on-surface-variant">
                  {t(`ai.personalization.presets.${preset}.description`)}
                </span>
              </button>
            )
          })}
        </div>
      </div>

      <div className="space-y-2">
        <div className="flex items-center justify-between gap-2">
          <label htmlFor="ai-custom-instructions" className="text-sm font-medium text-on-surface">
            {t('ai.personalization.instructionsLabel')}
          </label>
          <span
            className={`text-xs tabular-nums ${
              tooLong ? 'font-medium text-status-destructive' : 'text-on-surface-variant'
            }`}
          >
            {t('ai.personalization.charCount', {
              count: charCount,
              max: AI_CUSTOM_INSTRUCTIONS_MAX_CHARS,
            })}
          </span>
        </div>

        <Textarea
          id="ai-custom-instructions"
          rows={4}
          value={customInstructions}
          disabled={controlsDisabled}
          onChange={(e) => setCustomInstructions(e.target.value)}
          placeholder={t('ai.personalization.instructionsPlaceholder')}
          error={
            tooLong
              ? t('ai.personalization.tooLongError', { max: AI_CUSTOM_INSTRUCTIONS_MAX_CHARS })
              : undefined
          }
        />

        <p className="text-xs leading-5 text-on-surface-variant">
          {t('ai.personalization.memoryHint')}
        </p>
      </div>

      <div className="flex flex-wrap items-center justify-end gap-2.5 border-t border-outline-variant/30 pt-4">
        <Button
          type="button"
          variant="secondary"
          disabled={controlsDisabled || isDefault}
          onClick={() => void handleReset()}
        >
          <RotateCcw className="mr-1.5 h-4 w-4" aria-hidden="true" />
          {t('ai.personalization.reset')}
        </Button>
        <Button
          type="button"
          disabled={controlsDisabled || tooLong || !hasChanges}
          onClick={() => void handleSave()}
        >
          <Save className="mr-1.5 h-4 w-4" aria-hidden="true" />
          {saving ? t('ai.personalization.saving') : t('ai.personalization.save')}
        </Button>
      </div>
    </section>
  )
}

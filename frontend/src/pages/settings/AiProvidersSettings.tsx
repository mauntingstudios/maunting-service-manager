import { useEffect, useMemo, useState } from 'react'
import { AlertCircle, CheckCircle2, Cpu, KeyRound, Mic, PlugZap, Plus, Save, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import {
  aiApi,
  type AiCatalogModel,
  type AiCostPolicy,
  type AiProviderKind,
  type AiProviderTestResult,
} from '@/api/ai'
import { SanitizedApiError } from '@/api/client'
import { Button, Spinner, TabBar, type TabDef } from '@maunting/ui'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'

import {
  CUSTOM_MAX_TOKENS,
  EMPTY_PROVIDER,
  buildProviderPayload,
  canonicalComparableUrl,
  customUrlFormatOk,
  parseTokenOverride,
  sprachwegFuer,
  sprachwegStufen,
  toDraft,
  tokenzahl,
  type ProviderDraft,
} from './ai-providers/providerHelpers'
import { ProviderConnectionSection } from './ai-providers/ProviderConnectionSection'
import { ProviderModelsSection } from './ai-providers/ProviderModelsSection'
import { ProviderVoiceSection } from './ai-providers/ProviderVoiceSection'

type ProviderFormTab = 'connection' | 'models' | 'voice'

export function AiProvidersSettings({ canWrite }: { canWrite: boolean }) {
  const { t } = useTranslation()
  const [providers, setProviders] = useState<ProviderDraft[]>([])
  const [creating, setCreating] = useState(false)
  const [loading, setLoading] = useState(true)
  const [busyId, setBusyId] = useState<number | 'new' | null>(null)
  const [kinds, setKinds] = useState<AiProviderKind[]>([])
  const [selectedIndex, setSelectedIndex] = useState(0)
  const [costPolicy, setCostPolicy] = useState<AiCostPolicy | null>(null)

  useEffect(() => {
    let active = true
    aiApi.listProviderKinds()
      .then((rows) => { if (active) setKinds(rows.filter((k) => k.kind !== 'singra_router')) })
      .catch(() => undefined)
    aiApi.getCostPolicy()
      .then((policy) => { if (active) setCostPolicy(policy) })
      .catch(() => undefined)
    return () => { active = false }
  }, [])

  useEffect(() => {
    let active = true
    aiApi.listProviderSettings()
      .then((rows) => {
        if (active) setProviders(rows.filter((r) => r.provider_kind !== 'singra_router').map(toDraft))
      })
      .catch((error: unknown) => {
        if (active) toast.error(error instanceof SanitizedApiError ? error.message : t('ai.providers.errors.load'))
      })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [t])

  const update = (index: number, patch: Partial<ProviderDraft>) => {
    setProviders((current) => current.map((item, itemIndex) => (
      itemIndex === index ? { ...item, ...patch } : item
    )))
  }

  const save = async (draft: ProviderDraft, index?: number) => {
    const target = draft.id ?? 'new'
    if (!canWrite || busyId !== null) return
    setBusyId(target)
    const payload = buildProviderPayload(draft, kinds)
    try {
      const saved = draft.id
        ? await aiApi.updateProvider(draft.id, payload)
        : await aiApi.createProvider(payload)
      if (index === undefined) {
        setProviders((current) => {
          const next = [...current, toDraft(saved)]
          setSelectedIndex(next.length - 1)
          return next
        })
        setCreating(false)
      } else {
        update(index, toDraft(saved))
      }
      window.dispatchEvent(new CustomEvent('msm:ai-providers-changed'))
      toast.success(t('ai.providers.saved'))
    } catch (error: unknown) {
      toast.error(error instanceof SanitizedApiError ? error.message : t('ai.providers.errors.save'))
    } finally {
      setBusyId(null)
    }
  }

  const remove = async (provider: ProviderDraft) => {
    if (!provider.id || !canWrite || busyId !== null) return
    const accepted = await confirm({
      title: t('ai.providers.deleteTitle'),
      message: t('ai.providers.deleteConfirm', { name: provider.name }),
      confirmText: t('common.delete'),
      danger: true,
    })
    if (!accepted) return
    setBusyId(provider.id)
    try {
      await aiApi.deleteProvider(provider.id)
      setProviders((current) => current.filter((item) => item.id !== provider.id))
      window.dispatchEvent(new CustomEvent('msm:ai-providers-changed'))
      toast.success(t('ai.providers.deleted'))
    } catch (error: unknown) {
      toast.error(error instanceof SanitizedApiError ? error.message : t('ai.providers.errors.delete'))
    } finally {
      setBusyId(null)
    }
  }

  if (loading) {
    return <div className="flex h-32 items-center justify-center"><Spinner size="lg" className="text-primary" /></div>
  }

  return (
    <section className="space-y-4" aria-labelledby="ai-provider-title">
      <div className="msm-card flex flex-wrap items-center justify-between gap-4 p-5">
        <div className="max-w-2xl">
          <div className="flex items-center gap-2">
            <KeyRound className="h-5 w-5 text-secondary" aria-hidden="true" />
            <h3 id="ai-provider-title" className="font-headline text-title-lg font-semibold text-on-surface">
              {t('ai.providers.title')}
            </h3>
          </div>
          <p className="mt-1 text-sm text-on-surface-variant">{t('ai.providers.description')}</p>
        </div>
        {canWrite && !creating && (
          <Button type="button" variant="secondary" onClick={() => setCreating(true)}>
            <Plus className="h-4 w-4" aria-hidden="true" />
            {t('ai.providers.add')}
          </Button>
        )}
      </div>

      {providers.length > 1 && !creating && (
        <div
          className="flex gap-2 overflow-x-auto pb-0.5 sm:flex-wrap"
          role="tablist"
          aria-label="Eingerichtete KI-Zugänge"
        >
          {providers.map((item, idx) => {
            const active = Math.min(selectedIndex, providers.length - 1) === idx
            return (
              <button
                key={item.id ?? idx}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setSelectedIndex(idx)}
                className={`inline-flex shrink-0 items-center gap-2 rounded-full border px-3.5 py-1.5 text-xs transition-colors ${
                  active
                    ? 'border-primary/50 bg-primary/15 font-semibold text-on-surface'
                    : 'border-outline-variant/35 bg-surface-container-low/50 text-on-surface-variant hover:border-outline-variant/60 hover:text-on-surface'
                }`}
              >
                <span className={`h-2 w-2 shrink-0 rounded-full ${item.enabled ? 'bg-status-success' : 'bg-outline-variant'}`} />
                <span className="truncate font-medium">{item.name || 'Unbenannter Zugang'}</span>
                <span className="truncate text-label-sm opacity-70">{item.provider_kind || 'Anbieter'}</span>
              </button>
            )
          })}
        </div>
      )}

      {!creating && providers.map((provider, index) => {
        if (providers.length > 1 && index !== Math.min(selectedIndex, providers.length - 1)) {
          return null
        }
        return (
          <ProviderForm
            key={provider.id}
            draft={provider}
            kinds={kinds}
            costPolicy={costPolicy}
            canWrite={canWrite}
            disabled={!canWrite || busyId !== null}
            saving={busyId === provider.id}
            onChange={(patch) => update(index, patch)}
            onSave={() => void save(provider, index)}
            onDelete={() => void remove(provider)}
            onTest={provider.id === undefined ? undefined : () => aiApi.testProvider(provider.id as number)}
          />
        )
      })}

      {providers.length === 0 && !creating && (
        <div className="msm-card p-6 text-sm text-on-surface-variant">{t('ai.providers.empty')}</div>
      )}

      {creating && (
        <ProviderForm
          draft={{
            ...EMPTY_PROVIDER,
            provider_kind: kinds[0]?.kind ?? '',
            requires_api_key: !kinds[0]?.adresse_eintragbar,
          }}
          kinds={kinds}
          costPolicy={costPolicy}
          canWrite={canWrite}
          disabled={busyId !== null}
          saving={busyId === 'new'}
          onChange={() => undefined}
          localDraft
          onSaveDraft={(draft) => void save(draft)}
          onCancel={() => setCreating(false)}
        />
      )}
    </section>
  )
}

function ProviderForm({
  draft: initialDraft,
  kinds,
  costPolicy,
  canWrite,
  disabled,
  saving,
  localDraft = false,
  onChange,
  onSave,
  onSaveDraft,
  onDelete,
  onCancel,
  onTest,
}: {
  draft: ProviderDraft
  kinds: AiProviderKind[]
  costPolicy: AiCostPolicy | null
  canWrite: boolean
  disabled: boolean
  saving: boolean
  localDraft?: boolean
  onChange: (patch: Partial<ProviderDraft>) => void
  onSave?: () => void
  onSaveDraft?: (draft: ProviderDraft) => void
  onDelete?: () => void
  onCancel?: () => void
  onTest?: () => Promise<AiProviderTestResult>
}) {
  const { t } = useTranslation()
  const [local, setLocal] = useState<ProviderDraft>({ ...initialDraft })
  const [activeTab, setActiveTab] = useState<ProviderFormTab>('connection')
  const [testResult, setTestResult] = useState<AiProviderTestResult | null>(null)
  const [testing, setTesting] = useState(false)
  const [models, setModels] = useState<AiCatalogModel[] | null>(null)
  const [loadingModels, setLoadingModels] = useState(false)
  const [urlTouched, setUrlTouched] = useState(false)
  const [catalogPreviewError, setCatalogPreviewError] = useState<string | null>(null)
  const [skipAutoDefaultModel, setSkipAutoDefaultModel] = useState(false)
  const [contextTokensText, setContextTokensText] = useState(() => (
    initialDraft.custom_context_tokens != null ? String(initialDraft.custom_context_tokens) : ''
  ))
  const [contextTokensTouched, setContextTokensTouched] = useState(false)
  const [maxOutputTokensText, setMaxOutputTokensText] = useState(() => (
    initialDraft.custom_max_output_tokens != null ? String(initialDraft.custom_max_output_tokens) : ''
  ))
  const [maxOutputTokensTouched, setMaxOutputTokensTouched] = useState(false)
  const [einzelmodelle, setEinzelmodelle] = useState<Record<string, AiCatalogModel | null>>({})

  const draft = localDraft ? local : initialDraft
  const spec = kinds.find((item) => item.kind === draft.provider_kind) ?? null
  const fuehrtKatalog = spec?.fuehrt_katalog ?? null
  const isCustom = Boolean(spec?.adresse_eintragbar)
  const hatEingetipptenSchluessel = Boolean(draft.operator_api_key?.trim())
  const customUrlValid = customUrlFormatOk(draft.custom_base_url)
  const urlNorm = canonicalComparableUrl(draft.custom_base_url)
  const savedUrlNorm = canonicalComparableUrl(draft.saved_custom_base_url)
  const savedKeyStillValidForUrl = Boolean(
    draft.id && !draft.clear_operator_api_key && urlNorm !== '' && urlNorm === savedUrlNorm,
  )
  const customUrlChangedSinceSave = Boolean(
    isCustom &&
    draft.id &&
    draft.operator_key_configured &&
    !draft.clear_operator_api_key &&
    !hatEingetipptenSchluessel &&
    urlNorm !== savedUrlNorm,
  )
  const customMatchesSavedReadOnly = Boolean(
    isCustom &&
    savedKeyStillValidForUrl &&
    !hatEingetipptenSchluessel &&
    (draft.custom_chat_protocol || 'chat_completions') === (draft.saved_custom_chat_protocol || 'chat_completions'),
  )
  const parsedContextTokens = parseTokenOverride(contextTokensText)
  const parsedMaxOutputTokens = parseTokenOverride(maxOutputTokensText)

  const change = (patch: Partial<ProviderDraft>) => {
    if (localDraft) setLocal((current) => ({ ...current, ...patch }))
    else onChange(patch)
  }

  useEffect(() => {
    setUrlTouched(false)
    setCatalogPreviewError(null)
    setContextTokensTouched(false)
    setMaxOutputTokensTouched(false)
    setContextTokensText(draft.custom_context_tokens != null ? String(draft.custom_context_tokens) : '')
    setMaxOutputTokensText(draft.custom_max_output_tokens != null ? String(draft.custom_max_output_tokens) : '')
  }, [draft.id])

  useEffect(() => {
    const parsed = parseTokenOverride(contextTokensText)
    const nextVal = draft.custom_context_tokens ?? null
    if (parsed.valid && parsed.value !== nextVal) {
      setContextTokensText(nextVal != null ? String(nextVal) : '')
    }
  }, [draft.custom_context_tokens])

  useEffect(() => {
    const parsed = parseTokenOverride(maxOutputTokensText)
    const nextVal = draft.custom_max_output_tokens ?? null
    if (parsed.valid && parsed.value !== nextVal) {
      setMaxOutputTokensText(nextVal != null ? String(nextVal) : '')
    }
  }, [draft.custom_max_output_tokens])

  const adresse = spec
    ? spec.base_url.replace(
        '{ressource}',
        draft.azure_resource_name?.trim() || t('ai.providers.azureResourcePlaceholder'),
      )
    : ''

  const ladeModelle = async (refresh = false) => {
    if (!draft.provider_kind || loadingModels) return
    if (spec && !spec.fuehrt_katalog) return
    if (isCustom) {
      if (!customUrlValid) {
        setUrlTouched(true)
        return
      }
      if (!customMatchesSavedReadOnly && !canWrite) return
    }
    setLoadingModels(true)
    try {
      const apiKey = draft.operator_api_key?.trim() || undefined
      let rows: AiCatalogModel[]
      if (isCustom && !customMatchesSavedReadOnly) {
        rows = await aiApi.previewCustomCatalogModels(
          {
            custom_base_url: draft.custom_base_url!.trim(),
            custom_chat_protocol: draft.custom_chat_protocol || 'chat_completions',
            ...(savedKeyStillValidForUrl && draft.id ? { provider_id: draft.id } : {}),
          },
          apiKey,
        )
      } else {
        rows = apiKey
          ? await aiApi.listCatalogModels(draft.provider_kind, refresh, draft.id, apiKey)
          : await aiApi.listCatalogModels(draft.provider_kind, refresh, draft.id)
      }
      setCatalogPreviewError(null)
      setModels(rows)
    } catch (error: unknown) {
      setModels(null)
      setCatalogPreviewError(isCustom && error instanceof SanitizedApiError ? error.message : null)
    } finally {
      setLoadingModels(false)
    }
  }

  useEffect(() => {
    let active = true
    if (!draft.provider_kind) {
      setModels(null)
      setCatalogPreviewError(null)
      return
    }
    if (fuehrtKatalog === false) {
      setModels([])
      setCatalogPreviewError(null)
      return
    }
    if (isCustom) {
      if (!customUrlValid || (!customMatchesSavedReadOnly && !canWrite)) {
        setModels([])
        setCatalogPreviewError(null)
        setLoadingModels(false)
        return
      }
      setLoadingModels(true)
      const apiKey = draft.operator_api_key?.trim() || undefined
      const delay = customMatchesSavedReadOnly ? 0 : 400
      const timer = window.setTimeout(() => {
        const req = customMatchesSavedReadOnly
          ? aiApi.listCatalogModels(draft.provider_kind, false, draft.id)
          : aiApi.previewCustomCatalogModels(
              {
                custom_base_url: draft.custom_base_url!.trim(),
                custom_chat_protocol: draft.custom_chat_protocol || 'chat_completions',
                ...(savedKeyStillValidForUrl && draft.id ? { provider_id: draft.id } : {}),
              },
              apiKey,
            )
        req
          .then((rows) => {
            if (!active) return
            setCatalogPreviewError(null)
            setModels(rows)
            if (rows && rows.length > 0 && !draft.default_model && !skipAutoDefaultModel) {
              const empf = rows.find((r) => r.recommended)?.model_id || rows[0]?.model_id
              if (empf) change({ default_model: empf })
            }
          })
          .catch((error: unknown) => {
            if (!active) return
            setModels(null)
            setCatalogPreviewError(error instanceof SanitizedApiError ? error.message : null)
          })
          .finally(() => { if (active) setLoadingModels(false) })
      }, delay)
      return () => { active = false; window.clearTimeout(timer) }
    }

    setCatalogPreviewError(null)
    const hatGespeichertenSchluessel = Boolean(
      draft.id && draft.operator_key_configured && !draft.clear_operator_api_key,
    )
    if (spec?.katalog_braucht_schluessel && !hatEingetipptenSchluessel && !hatGespeichertenSchluessel) {
      setModels([])
      return
    }
    setLoadingModels(true)
    const apiKey = draft.operator_api_key?.trim() || undefined
    const delay = hatEingetipptenSchluessel ? 400 : 0
    const timer = window.setTimeout(() => {
      const req = apiKey
        ? aiApi.listCatalogModels(draft.provider_kind, false, draft.id, apiKey)
        : aiApi.listCatalogModels(draft.provider_kind, false, draft.id)
      req
        .then((rows) => {
          if (!active) return
          setModels(rows)
          if (rows && rows.length > 0 && !draft.default_model) {
            const empf = rows.find((r) => r.recommended)?.model_id || rows[0]?.model_id
            if (empf) change({ default_model: empf })
          }
        })
        .catch(() => { if (active) setModels(null) })
        .finally(() => { if (active) setLoadingModels(false) })
    }, delay)
    return () => { active = false; window.clearTimeout(timer) }
  }, [
    draft.provider_kind,
    draft.id,
    draft.operator_api_key,
    draft.operator_key_configured,
    draft.clear_operator_api_key,
    draft.custom_base_url,
    draft.custom_chat_protocol,
    draft.saved_custom_base_url,
    draft.saved_custom_chat_protocol,
    fuehrtKatalog,
    isCustom,
    customUrlValid,
    customMatchesSavedReadOnly,
    savedKeyStillValidForUrl,
    canWrite,
    skipAutoDefaultModel,
    spec?.katalog_braucht_schluessel,
  ])

  const kennungen = [
    draft.default_model?.trim(),
    draft.worker_model?.trim(),
    draft.ethics_model?.trim(),
    draft.memory_model?.trim(),
  ]
    .filter((wert): wert is string => Boolean(wert))
    .join(' ')

  useEffect(() => {
    if (fuehrtKatalog !== false || !draft.provider_kind || !kennungen) return
    let active = true
    const timer = window.setTimeout(() => {
      void Promise.all(
        kennungen.split(' ').map((kennung) =>
          aiApi.findCatalogModel(draft.provider_kind, kennung)
            .then((modell) => [kennung, modell] as const)
            .catch(() => [kennung, null] as const),
        ),
      ).then((paare) => {
        if (active) setEinzelmodelle((alt) => ({ ...alt, ...Object.fromEntries(paare) }))
      })
    }, 400)
    return () => { active = false; window.clearTimeout(timer) }
  }, [draft.provider_kind, fuehrtKatalog, kennungen])

  const nachgeschlagen = (kennung: string | null | undefined): AiCatalogModel | null =>
    (kennung?.trim() ? einzelmodelle[kennung.trim()] : null) ?? null

  const gewaehltesModell = models?.find((item) => item.model_id === draft.default_model)
    ?? nachgeschlagen(draft.default_model)
  const workerModell = models?.find((item) => item.model_id === draft.worker_model)
    ?? nachgeschlagen(draft.worker_model)
  const ethicsModell = models?.find((item) => item.model_id === draft.ethics_model)
    ?? nachgeschlagen(draft.ethics_model)
  const gedaechtnisModell = models?.find((item) => item.model_id === draft.memory_model)
    ?? nachgeschlagen(draft.memory_model)
  const suchzusammenfassungsModell = models?.find((item) => item.model_id === draft.search_summary_model)
    ?? nachgeschlagen(draft.search_summary_model)
  const empfohlenesModell = models?.find((item) => item.recommended) ?? null

  const sprachwege = spec?.sprachwege ?? []
  const sprachweg = sprachwegFuer(sprachwege, draft.realtime_model)
  const anzeigeWeg = sprachweg ?? (sprachwege.length === 1 ? sprachwege[0] : null)
  const backendKennung = draft.realtime_backend_model?.trim() || draft.default_model?.trim() || null
  const backendModell = backendKennung
    ? models?.find((item) => item.model_id === backendKennung) ?? nachgeschlagen(backendKennung)
    : null
  const eigenesBackendModell = draft.realtime_backend_model?.trim()
    ? models?.find((item) => item.model_id === draft.realtime_backend_model?.trim())
      ?? nachgeschlagen(draft.realtime_backend_model)
    : null
  const sprachStufen = sprachwegStufen(sprachweg, draft.realtime_model, backendModell)

  const waehrung = costPolicy ?? { currency: 'USD', usd_rate: '1' }

  const formTabs = useMemo<TabDef<ProviderFormTab>[]>(() => {
    const tabs: TabDef<ProviderFormTab>[] = [
      { id: 'connection', labelKey: 'ai.providers.formTabs.connection', icon: KeyRound },
    ]
    if (spec?.protokoll === 'chat_completions') {
      tabs.push({ id: 'models', labelKey: 'ai.providers.formTabs.models', icon: Cpu })
    }
    if (sprachwege.length > 0 || spec?.protokoll === 'tts') {
      tabs.push({ id: 'voice', labelKey: 'ai.providers.formTabs.voice', icon: Mic })
    }
    return tabs
  }, [spec?.protokoll, sprachwege.length])

  useEffect(() => {
    if (!formTabs.some((tab) => tab.id === activeTab)) {
      setActiveTab('connection')
    }
  }, [formTabs, activeTab])

  const runTest = async () => {
    if (!onTest || testing) return
    setTesting(true)
    setTestResult(null)
    try {
      setTestResult(await onTest())
    } catch (error: unknown) {
      setTestResult({
        ok: false,
        code: null,
        detail: error instanceof Error ? error.message : null,
      })
    } finally {
      setTesting(false)
    }
  }

  const valid = Boolean(
    draft.name.trim() &&
    draft.provider_kind &&
    (draft.default_model?.trim() || draft.transcription_model?.trim() || draft.default_voice?.trim() || draft.realtime_model?.trim()) &&
    (!spec?.ressource_noetig || Boolean(draft.azure_resource_name?.trim())) &&
    (!isCustom || (customUrlValid && parsedContextTokens.valid && parsedMaxOutputTokens.valid))
  )

  const customUrlError = urlTouched
    ? !draft.custom_base_url?.trim()
      ? t('ai.providers.custom.baseUrlMissing')
      : !customUrlValid
        ? t('ai.providers.custom.baseUrlInvalid')
        : undefined
    : undefined

  const contextTokensError =
    contextTokensTouched && !parsedContextTokens.valid
      ? t('ai.providers.custom.tokenOverrideInvalid', { max: tokenzahl(CUSTOM_MAX_TOKENS) })
      : undefined

  const maxOutputTokensError =
    maxOutputTokensTouched && !parsedMaxOutputTokens.valid
      ? t('ai.providers.custom.tokenOverrideInvalid', { max: tokenzahl(CUSTOM_MAX_TOKENS) })
      : undefined

  return (
    <form
      className="msm-card space-y-5 p-5 sm:p-6"
      onSubmit={(event) => {
        event.preventDefault()
        if (localDraft) onSaveDraft?.(draft)
        else onSave?.()
      }}
    >
      {formTabs.length > 1 && (
        <div className="border-b border-outline-variant/25 pb-1">
          <TabBar
            tabs={formTabs}
            active={activeTab}
            onChange={setActiveTab}
            variante="underline"
            einzeilig
            ariaLabel={t('ai.providers.formTabsAriaLabel')}
          />
        </div>
      )}

      <fieldset disabled={disabled} className="space-y-4 border-0 p-0">
        {activeTab === 'connection' && (
          <ProviderConnectionSection
            draft={draft}
            kinds={kinds}
            spec={spec}
            isCustom={isCustom}
            adresse={adresse}
            disabled={disabled}
            customUrlError={customUrlError}
            customUrlChangedSinceSave={customUrlChangedSinceSave}
            contextTokensText={contextTokensText}
            maxOutputTokensText={maxOutputTokensText}
            contextTokensError={contextTokensError}
            maxOutputTokensError={maxOutputTokensError}
            onChange={change}
            onContextTokensChange={setContextTokensText}
            onContextTokensBlur={() => setContextTokensTouched(true)}
            onMaxOutputTokensChange={setMaxOutputTokensText}
            onMaxOutputTokensBlur={() => setMaxOutputTokensTouched(true)}
            onUrlBlur={() => setUrlTouched(true)}
            onSelectPreset={(skip) => {
              setUrlTouched(false)
              setCatalogPreviewError(null)
              setSkipAutoDefaultModel(skip)
            }}
            onKindSelected={() => {
              setUrlTouched(false)
              setCatalogPreviewError(null)
              setSkipAutoDefaultModel(false)
            }}
          />
        )}

        {activeTab === 'models' && spec?.protokoll === 'chat_completions' && (
          <ProviderModelsSection
            draft={draft}
            spec={spec}
            models={models}
            loadingModels={loadingModels}
            catalogPreviewError={catalogPreviewError}
            fuehrtKatalog={fuehrtKatalog}
            isCustom={isCustom}
            customUrlValid={customUrlValid}
            customMatchesSavedReadOnly={customMatchesSavedReadOnly}
            canWrite={canWrite}
            waehrung={waehrung}
            gewaehltesModell={gewaehltesModell}
            workerModell={workerModell}
            ethicsModell={ethicsModell}
            gedaechtnisModell={gedaechtnisModell}
            suchzusammenfassungsModell={suchzusammenfassungsModell}
            empfohlenesModell={empfohlenesModell}
            onChange={change}
            onReloadModels={() => void ladeModelle(true)}
          />
        )}

        {activeTab === 'voice' && (sprachwege.length > 0 || spec?.protokoll === 'tts') && (
          <ProviderVoiceSection
            draft={draft}
            spec={spec}
            models={models}
            loadingModels={loadingModels}
            fuehrtKatalog={fuehrtKatalog}
            sprachwege={sprachwege}
            sprachweg={sprachweg}
            anzeigeWeg={anzeigeWeg}
            backendModell={backendModell}
            eigenesBackendModell={eigenesBackendModell}
            sprachStufen={sprachStufen}
            empfohlenesModell={empfohlenesModell}
            waehrung={waehrung}
            nachgeschlagen={nachgeschlagen}
            onChange={change}
            onReloadModels={() => void ladeModelle(true)}
          />
        )}
      </fieldset>

      {testResult && (
        <p
          className={`flex items-start gap-2 rounded-lg border p-3 text-xs leading-5 ${
            testResult.ok
              ? 'border-status-success/30 bg-status-success/10 text-status-success'
              : 'border-status-destructive/30 bg-status-destructive/10 text-status-destructive'
          }`}
          role="status"
        >
          {testResult.ok
            ? <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            : <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />}
          <span>
            {testResult.ok
              ? t('ai.providers.testOk')
              : t(`ai.errors.codes.${testResult.code}`, { defaultValue: t('ai.providers.testFailed') })}
            {testResult.detail && <span className="mt-1 block font-mono text-label-sm opacity-80">{testResult.detail}</span>}
          </span>
        </p>
      )}

      <div className="flex flex-wrap items-center justify-end gap-2 border-t border-outline-variant/25 pt-4">
        {onDelete && (
          <Button type="button" variant="destructive" disabled={disabled} onClick={onDelete}>
            <Trash2 className="h-4 w-4" aria-hidden="true" />
            {t('common.delete')}
          </Button>
        )}
        {onTest && (
          <Button type="button" variant="secondary" disabled={disabled || testing} onClick={() => void runTest()}>
            <PlugZap className="h-4 w-4" aria-hidden="true" />
            {testing ? t('common.loading') : t('ai.providers.test')}
          </Button>
        )}
        {onCancel && (
          <Button type="button" variant="ghost" disabled={disabled} onClick={onCancel}>
            {t('common.cancel')}
          </Button>
        )}
        <Button type="submit" disabled={disabled || !valid}>
          <Save className="h-4 w-4" aria-hidden="true" />
          {saving ? t('common.loading') : t('common.save')}
        </Button>
      </div>
    </form>
  )
}

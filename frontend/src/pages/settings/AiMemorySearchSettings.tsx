import { useEffect, useMemo, useState } from 'react'
import { Languages } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import {
  aiApi,
  type AiCatalogModel,
  type AiMemorySearchMode,
  type AiMemorySearchPolicy,
} from '@/api/ai'
import { SanitizedApiError } from '@/api/client'
import { Button, Dropdown, Input } from '@maunting/ui'
import { toast } from '@/stores/toastStore'

const MODI: AiMemorySearchMode[] = ['local_first', 'local_only', 'provider_only']
const EMBEDDING_MODEL_RE = /embed|bge|e5-|nomic|minilm|gte-|jina-embed/i

/**
 * Konfiguration der Bedeutungssuche:
 * - local_first: lokales Modell hat Vorrang, gewählter Anbieter springt nur bei Ausfall ein
 * - local_only: ausschließlich lokal, nichts verlässt das Panel
 * - provider_only: lokales Modell abgeschaltet, nutzt direkt Anbieter + gewähltes Modell
 */
export function AiMemorySearchSettings({ canWrite, embedded = false }: { canWrite: boolean; embedded?: boolean }) {
  const { t } = useTranslation()
  const [state, setState] = useState<AiMemorySearchPolicy | null>(null)
  const [draftMode, setDraftMode] = useState<AiMemorySearchMode>('local_only')
  const [draftProviderId, setDraftProviderId] = useState<string>('')
  const [draftModel, setDraftModel] = useState<string>('')
  const [catalog, setCatalog] = useState<AiCatalogModel[] | null>(null)
  const [loadingModels, setLoadingModels] = useState(false)
  const [showAllModels, setShowAllModels] = useState(false)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let active = true
    aiApi.getMemorySearchPolicy()
      .then((policy) => {
        if (!active) return
        setState(policy)
        setDraftMode(policy.mode ?? 'local_only')
        setDraftProviderId(policy.provider_id ? String(policy.provider_id) : '')
        setDraftModel(policy.model ?? '')
      })
      .catch(() => { if (active) toast.error(t('ai.memorySearch.errors.load')) })
    return () => { active = false }
  }, [t])

  const providers = useMemo(
    () => (Array.isArray(state?.providers) ? state.providers : []),
    [state?.providers],
  )
  const selectedProvider = useMemo(
    () => providers.find((p) => String(p.id) === draftProviderId) ?? null,
    [providers, draftProviderId],
  )

  useEffect(() => {
    if (!selectedProvider || draftMode === 'local_only') {
      setCatalog(null)
      return
    }
    let active = true
    setLoadingModels(true)
    aiApi.listCatalogModels(selectedProvider.provider_kind, false, selectedProvider.id)
      .then((rows) => {
        if (active) setCatalog(Array.isArray(rows) ? rows : [])
      })
      .catch(() => {
        if (active) setCatalog([])
      })
      .finally(() => {
        if (active) setLoadingModels(false)
      })
    return () => { active = false }
  }, [selectedProvider, draftMode])

  const modelOptions = useMemo(() => {
    const rows = catalog ?? []
    const filtered = showAllModels
      ? rows
      : rows.filter((m) => EMBEDDING_MODEL_RE.test(m.model_id) || EMBEDDING_MODEL_RE.test(m.name ?? ''))
    const basis = filtered.length > 0 ? filtered : rows
    return basis
      .map((m) => ({ value: m.model_id, label: m.name || m.model_id }))
      .sort((a, b) => a.label.localeCompare(b.label))
  }, [catalog, showAllModels])

  const dirty = Boolean(
    state && (
      draftMode !== (state.mode ?? 'local_only')
      || (draftMode !== 'local_only' && (draftProviderId !== (state.provider_id ? String(state.provider_id) : '') || draftModel.trim() !== (state.model ?? '')))
    ),
  )

  const canSave =
    canWrite
    && !busy
    && (draftMode !== 'provider_only' || (Boolean(draftProviderId) && Boolean(draftModel.trim())))

  const save = async () => {
    if (!canSave) return
    setBusy(true)
    try {
      const updated = await aiApi.setMemorySearchPolicy({
        mode: draftMode,
        provider_id: draftMode === 'local_only' || !draftProviderId ? null : Number(draftProviderId),
        model: draftMode === 'local_only' ? null : (draftModel.trim() || null),
      })
      setState(updated)
      setDraftMode(updated.mode ?? 'local_only')
      setDraftProviderId(updated.provider_id ? String(updated.provider_id) : '')
      setDraftModel(updated.model ?? '')
      toast.success(t('ai.memorySearch.saved'))
    } catch (error: unknown) {
      toast.error(error instanceof SanitizedApiError ? error.message : t('ai.memorySearch.errors.save'))
    } finally {
      setBusy(false)
    }
  }

  if (!state) return null

  const activeProviderLabel = providers.find((p) => p.id === state.provider_id)?.name ?? state.model ?? ''
  const status = state.mode === 'provider_only'
    ? (state.ready
      ? t('ai.memorySearch.providerOnlyActive', { model: state.active_model ?? state.model ?? '' })
      : t('ai.memorySearch.searchOff'))
    : state.local_ready
      ? t('ai.memorySearch.localReady')
      : [
          t('ai.memorySearch.localMissing'),
          state.ready
            ? t('ai.memorySearch.fallbackActive', { provider: state.active_model ?? activeProviderLabel })
            : t('ai.memorySearch.searchOff'),
        ].join(' ')

  const controls = (
    <div className="space-y-3">
      <div className="grid gap-3 sm:grid-cols-3">
        <div className="space-y-1">
          <span className="block text-xs font-medium text-on-surface-variant">
            {t('ai.memorySearch.modeLabel')}
          </span>
          <Dropdown
            value={draftMode}
            onChange={(value) => {
              const nextMode = value as AiMemorySearchMode
              setDraftMode(nextMode)
              if (nextMode === 'local_only') {
                setDraftProviderId('')
                setDraftModel('')
              }
            }}
            options={MODI.map((modus) => ({
              value: modus,
              label: t(`ai.memorySearch.modes.${modus}`),
            }))}
            disabled={!canWrite || busy}
            aria-label={t('ai.memorySearch.modeLabel')}
          />
        </div>

        {draftMode !== 'local_only' && (
          <>
            <div className="space-y-1">
              <span className="block text-xs font-medium text-on-surface-variant">
                {t('ai.memorySearch.providerLabel')}
              </span>
              <Dropdown
                value={draftProviderId}
                onChange={(value) => {
                  setDraftProviderId(value)
                  setDraftModel('')
                  setShowAllModels(false)
                }}
                options={[
                  { value: '', label: t('ai.memorySearch.selectProvider') },
                  ...providers.map((p) => ({
                    value: String(p.id),
                    label: p.name,
                    hint: p.provider_kind,
                  })),
                ]}
                disabled={!canWrite || busy || providers.length === 0}
                aria-label={t('ai.memorySearch.providerLabel')}
              />
            </div>

            <div className="space-y-1">
              <span className="block text-xs font-medium text-on-surface-variant">
                {t('ai.memorySearch.modelLabel')}
              </span>
              {selectedProvider && modelOptions.length > 0 ? (
                <Dropdown
                  searchable
                  value={draftModel}
                  onChange={setDraftModel}
                  options={modelOptions}
                  placeholder={loadingModels ? t('common.loading') : t('ai.memorySearch.selectModel')}
                  disabled={!canWrite || busy || loadingModels}
                  aria-label={t('ai.memorySearch.modelLabel')}
                />
              ) : (
                <Input
                  value={draftModel}
                  onChange={(e) => setDraftModel(e.target.value)}
                  placeholder={loadingModels ? t('common.loading') : t('ai.memorySearch.modelPlaceholder')}
                  disabled={!canWrite || busy || !selectedProvider}
                  aria-label={t('ai.memorySearch.modelLabel')}
                />
              )}
              {selectedProvider && (catalog?.length ?? 0) > modelOptions.length && (
                <button
                  type="button"
                  onClick={() => setShowAllModels((v) => !v)}
                  className="text-xs text-on-surface-variant underline hover:text-on-surface"
                >
                  {t(showAllModels ? 'ai.memorySearch.onlyEmbeddingModels' : 'ai.memorySearch.showAllModels')}
                </button>
              )}
            </div>
          </>
        )}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-on-surface-variant">{status}</p>
        {canWrite && dirty && (
          <Button
            type="button"
            variant="primary"
            size="sm"
            onClick={() => void save()}
            disabled={!canSave}
          >
            {t('common.save')}
          </Button>
        )}
      </div>
    </div>
  )

  if (embedded) {
    return (
      <div className="space-y-3 py-4" aria-labelledby="ai-memory-search-title">
        <div className="min-w-0 space-y-0.5">
          <div className="flex items-center gap-2">
            <Languages className="h-4 w-4 shrink-0 text-tertiary" aria-hidden="true" />
            <h4 id="ai-memory-search-title" className="text-sm font-semibold text-on-surface">
              {t('ai.memorySearch.title')}
            </h4>
          </div>
          <p className="max-w-2xl text-xs text-on-surface-variant">{t('ai.memorySearch.description')}</p>
        </div>
        {controls}
      </div>
    )
  }

  return (
    <section className="msm-card space-y-4 p-6" aria-labelledby="ai-memory-search-title">
      <div className="flex items-center gap-2">
        <Languages className="h-5 w-5 text-tertiary" aria-hidden="true" />
        <h3 id="ai-memory-search-title" className="font-headline text-title-lg font-semibold text-on-surface">
          {t('ai.memorySearch.title')}
        </h3>
      </div>
      <p className="max-w-3xl text-sm leading-relaxed text-on-surface-variant">
        {t('ai.memorySearch.description')}
      </p>
      {controls}
    </section>
  )
}

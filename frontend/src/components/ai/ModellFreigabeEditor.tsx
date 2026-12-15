import { useTranslation } from 'react-i18next'
import { Dropdown, Switch } from '@maunting/ui'
import type { RoleAiModelAccessItem } from '@/api/ai'

export interface ModellFreigabeProvider {
  id: number
  name: string
  provider_kind: string
  default_model?: string | null
  enabled_models?: string[]
  allow_all_models?: boolean
}

export interface ModellFreigabeEditorProps {
  providers: ModellFreigabeProvider[]
  allowAllModels: boolean
  onAllowAllModelsChange: (allowAll: boolean) => void
  modelAccess: RoleAiModelAccessItem[]
  onModelAccessChange: (next: RoleAiModelAccessItem[]) => void
  disabled?: boolean
  ariaSuffix: string
}

export function setzeModellFreigabeModus(
  currentList: RoleAiModelAccessItem[],
  providerId: number,
  mode: 'blocked' | 'all' | 'custom',
): RoleAiModelAccessItem[] {
  if (mode === 'blocked') {
    return currentList.filter((a) => a.provider_id !== providerId)
  }
  const existing = currentList.find((a) => a.provider_id === providerId)
  const updatedItem: RoleAiModelAccessItem = {
    provider_id: providerId,
    allow_all: mode === 'all',
    allowed_models: existing?.allowed_models ?? [],
  }
  return [...currentList.filter((a) => a.provider_id !== providerId), updatedItem]
}

export function schalteModellFreigabeModell(
  currentList: RoleAiModelAccessItem[],
  providerId: number,
  modelId: string,
): RoleAiModelAccessItem[] {
  const existing = currentList.find((a) => a.provider_id === providerId)
  const currentModels = existing?.allowed_models ?? []
  const nextModels = currentModels.includes(modelId)
    ? currentModels.filter((m) => m !== modelId)
    : [...currentModels, modelId]
  const updatedItem: RoleAiModelAccessItem = {
    provider_id: providerId,
    allow_all: false,
    allowed_models: nextModels,
  }
  return [...currentList.filter((a) => a.provider_id !== providerId), updatedItem]
}

/**
 * Gemeinsame Provider-/Modell-Auswahl fuer Rollenfreigaben und Pass-Stufen.
 * Speichert und prueft dieselbe Struktur (`RoleAiModelAccessItem`).
 */
export function ModellFreigabeEditor({
  providers,
  allowAllModels,
  onAllowAllModelsChange,
  modelAccess,
  onModelAccessChange,
  disabled = false,
  ariaSuffix,
}: ModellFreigabeEditorProps) {
  const { t } = useTranslation()

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-outline-variant/40 bg-surface-container-low/35 p-5">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="space-y-1">
            <h4 className="text-sm font-semibold text-on-surface">
              {t('aiSettings.allowAllModels')}
            </h4>
            <p className="max-w-2xl text-xs text-on-surface-variant">
              {t('aiSettings.allowAllModelsHint')}
            </p>
          </div>
          <Switch
            checked={allowAllModels}
            disabled={disabled}
            onCheckedChange={onAllowAllModelsChange}
            aria-label={`${t('aiSettings.allowAllModels')}: ${ariaSuffix}`}
          />
        </div>
      </div>

      {!allowAllModels && (
        <div className="space-y-4">
          <div className="space-y-1">
            <h4 className="text-sm font-semibold text-on-surface">
              {t('aiSettings.providerModelAccess')}
            </h4>
            <p className="text-xs text-on-surface-variant">
              {t('aiSettings.providerModelAccessDesc')}
            </p>
          </div>

          {providers.length === 0 ? (
            <div className="rounded-xl border border-outline-variant/40 bg-surface-container-low/20 p-4 text-xs text-on-surface-variant">
              {t('aiSettings.noActiveProviders')}
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              {providers.map((p) => {
                const access = modelAccess.find((a) => a.provider_id === p.id)
                const mode: 'blocked' | 'all' | 'custom' = !access
                  ? 'blocked'
                  : access.allow_all
                    ? 'all'
                    : 'custom'

                const providerModels = Array.from(new Set([
                  ...(p.default_model ? [p.default_model] : []),
                  ...(p.enabled_models ?? []),
                ])).filter(Boolean)

                const allowedModels = access?.allowed_models ?? []

                return (
                  <div
                    key={p.id}
                    className="space-y-3 rounded-xl border border-outline-variant/40 bg-surface-container-low/35 p-4"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <span className="text-sm font-semibold text-on-surface">{p.name}</span>
                        <span className="ml-2 text-xs text-on-surface-variant">({p.provider_kind})</span>
                      </div>
                      <div className="w-56">
                        <Dropdown
                          value={mode}
                          disabled={disabled}
                          onChange={(val) =>
                            onModelAccessChange(
                              setzeModellFreigabeModus(
                                modelAccess,
                                p.id,
                                val as 'blocked' | 'all' | 'custom',
                              ),
                            )
                          }
                          options={[
                            { value: 'blocked', label: t('aiSettings.providerAccessBlocked') },
                            { value: 'all', label: t('aiSettings.providerAccessAll') },
                            { value: 'custom', label: t('aiSettings.providerAccessCustom') },
                          ]}
                          aria-label={t('aiSettings.providerModeAria', {
                            name: p.name,
                            scope: ariaSuffix,
                          })}
                        />
                      </div>
                    </div>

                    {mode === 'custom' && (
                      <div className="space-y-2 border-t border-outline-variant/20 pt-2">
                        <span className="block text-xs font-medium text-on-surface-variant">
                          {t('aiSettings.providerAccessCustom')}
                        </span>
                        {providerModels.length === 0 ? (
                          <p className="text-xs text-on-surface-variant">
                            {p.allow_all_models
                              ? t('aiSettings.globallyAllModelsAllowed')
                              : t('aiSettings.noModelsSelected')}
                          </p>
                        ) : (
                          <div className="flex max-h-48 flex-wrap gap-1.5 overflow-y-auto rounded-xl border border-outline-variant/20 bg-surface-container-low/40 p-2">
                            {providerModels.map((m) => {
                              const isSelected = allowedModels.includes(m)
                              return (
                                <button
                                  key={m}
                                  type="button"
                                  disabled={disabled}
                                  onClick={() =>
                                    onModelAccessChange(
                                      schalteModellFreigabeModell(modelAccess, p.id, m),
                                    )
                                  }
                                  className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs transition-colors ${
                                    isSelected
                                      ? 'border-primary/50 bg-primary/15 font-medium text-primary'
                                      : 'border-outline-variant/40 bg-surface-container-low text-on-surface-variant hover:text-on-surface'
                                  }`}
                                >
                                  <span>{m}</span>
                                  {m === p.default_model && (
                                    <span className="text-label-sm opacity-75">
                                      {t('aiSettings.defaultModelSuffix')}
                                    </span>
                                  )}
                                </button>
                              )
                            })}
                          </div>
                        )}
                        {allowedModels.length === 0 && (
                          <p className="text-xs italic text-on-surface-variant">
                            {t('aiSettings.noModelsSelected')}
                          </p>
                        )}
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

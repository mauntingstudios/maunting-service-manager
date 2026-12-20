import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ChevronDown } from 'lucide-react'
import {
  Button,
  Dropdown,
  Input,
  NumberStepper,
  Switch,
} from '@maunting/ui'
import { ModellFreigabeEditor, type ModellFreigabeProvider } from '@/components/ai/ModellFreigabeEditor'
import type {
  AiRoleLimitsUpdate,
} from '@/api/ai/providerTypes'
import type {
  RoleAiProjectQuota,
  RoleDocsQuota,
  RoleDomainQuota,
  RoleFrontendQuota,
  RoleMonitoringQuota,
  RoleResourceQuota,
} from '@/api/rbac'

const GIB = 1024 ** 3
const MAX_GIB = 1024 ** 2
const REASONING_RANKS = ['off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'] as const
const KONTEXT_DECKEL_MIN = 44_000
const KONTEXT_DECKEL_MAX = 1_000_000

const AI_NUMBER_FIELDS: Array<{
  key: keyof Pick<
    AiRoleLimitsUpdate,
    | 'five_hour_token_limit'
    | 'daily_token_limit'
    | 'weekly_token_limit'
    | 'monthly_token_limit'
    | 'monthly_realtime_minutes_limit'
    | 'monthly_dictation_minutes_limit'
    | 'max_memory_entries'
    | 'max_attachment_storage_mb'
  >
  labelKey: string
  max: number
  step: number
  hintKey?: string
}> = [
  { key: 'five_hour_token_limit', labelKey: 'aiSettings.fiveHourTokens', max: 2_147_483_647, step: 1_000 },
  { key: 'daily_token_limit', labelKey: 'aiSettings.dailyTokens', max: 2_147_483_647, step: 1_000 },
  { key: 'weekly_token_limit', labelKey: 'aiSettings.weeklyTokens', max: 2_147_483_647, step: 10_000 },
  { key: 'monthly_token_limit', labelKey: 'aiSettings.monthlyTokens', max: 2_147_483_647, step: 10_000 },
  { key: 'monthly_realtime_minutes_limit', labelKey: 'aiSettings.monthlyRealtimeMinutes', max: 100_000, step: 5 },
  { key: 'monthly_dictation_minutes_limit', labelKey: 'aiSettings.monthlyDictationMinutes', max: 100_000, step: 10 },
  { key: 'max_memory_entries', labelKey: 'aiSettings.maxMemoryEntries', max: 5_000, step: 10, hintKey: 'aiSettings.maxMemoryEntriesHint' },
  { key: 'max_attachment_storage_mb', labelKey: 'aiSettings.maxAttachmentStorageMb', max: 100_000, step: 10 },
]

export function KlappKategorie({
  titel,
  hinweis,
  defaultOpen = false,
  children,
}: {
  titel: string
  hinweis?: string
  defaultOpen?: boolean
  children: React.ReactNode
}) {
  return (
    <details
      open={defaultOpen}
      className="group min-w-0 rounded-xl border border-outline-variant/30 bg-surface-container-low/40"
    >
      <summary className="flex cursor-pointer list-none items-center justify-between gap-3 px-4 py-3 text-sm font-semibold text-primary [&::-webkit-details-marker]:hidden">
        <div className="min-w-0">
          <div className="truncate">{titel}</div>
          {hinweis && (
            <p className="mt-0.5 text-xs font-normal text-on-surface-variant">{hinweis}</p>
          )}
        </div>
        <ChevronDown className="h-4 w-4 shrink-0 text-on-surface-variant transition-transform group-open:rotate-180" />
      </summary>
      <div className="min-w-0 space-y-4 border-t border-outline-variant/20 p-4">
        {children}
      </div>
    </details>
  )
}

export interface RoleAiLimitsDraft extends AiRoleLimitsUpdate {
  loaded: boolean
  canEdit: boolean
}

export interface RoleVaultQuotaDraft {
  loaded: boolean
  canEdit: boolean
  quotaBytes: number | null
  /** Nicht ganzzahlige GiB-Werte bleiben unverändert, bis der Admin tippt. */
  exakt: boolean
}

export function RoleLimitsTabContent({
  disabled,
  aiProjectQuota,
  onChangeAiProjectQuota,
  aiLimits,
  onChangeAiLimits,
  aiProviders,
  roleName,
  vaultQuota,
  onChangeVaultQuota,
  resourceQuota,
  onChangeResourceQuota,
  docsQuota,
  onChangeDocsQuota,
  domainQuota,
  onChangeDomainQuota,
  frontendQuota,
  onChangeFrontendQuota,
}: {
  disabled: boolean
  aiProjectQuota: RoleAiProjectQuota
  onChangeAiProjectQuota: (next: RoleAiProjectQuota) => void
  aiLimits: RoleAiLimitsDraft
  onChangeAiLimits: (next: RoleAiLimitsDraft) => void
  aiProviders: ModellFreigabeProvider[]
  roleName: string
  vaultQuota: RoleVaultQuotaDraft
  onChangeVaultQuota: (next: RoleVaultQuotaDraft) => void
  resourceQuota: RoleResourceQuota
  onChangeResourceQuota: (next: RoleResourceQuota) => void
  docsQuota: RoleDocsQuota
  onChangeDocsQuota: (next: RoleDocsQuota) => void
  domainQuota: RoleDomainQuota
  onChangeDomainQuota: (next: RoleDomainQuota) => void
  frontendQuota: RoleFrontendQuota
  onChangeFrontendQuota: (next: RoleFrontendQuota) => void
}) {
  const { t } = useTranslation()
  const [vaultGibInput, setVaultGibInput] = useState<string>(
    vaultQuota.quotaBytes == null ? '' : String(Math.round(vaultQuota.quotaBytes / GIB)),
  )

  const vaultDisabled = disabled || !vaultQuota.canEdit
  const aiDisabled = disabled || !aiLimits.canEdit

  const parseOptInt = (raw: string): number | null => {
    const trimmed = raw.trim()
    if (!trimmed) return null
    const parsed = Number(trimmed)
    return Number.isFinite(parsed) ? Math.max(0, Math.floor(parsed)) : null
  }

  return (
    <div className="min-w-0 space-y-4">
      <KlappKategorie
        titel={t('roles.categories.ai')}
        hinweis={t('roles.categories.aiHint')}
        defaultOpen
      >
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <Input
            label={t('roles.aiProjectQuota.maxProjects')}
            type="number"
            min={0}
            max={1000}
            value={String(aiProjectQuota.max_projects)}
            onChange={(e) =>
              onChangeAiProjectQuota({
                ...aiProjectQuota,
                max_projects: Math.max(0, Number(e.target.value) || 0),
              })
            }
            disabled={disabled}
          />
          <Input
            label={t('roles.aiProjectQuota.maxStorageMb')}
            type="number"
            min={0}
            max={102400}
            value={String(aiProjectQuota.max_storage_mb)}
            onChange={(e) =>
              onChangeAiProjectQuota({
                ...aiProjectQuota,
                max_storage_mb: Math.max(0, Number(e.target.value) || 0),
              })
            }
            disabled={disabled}
          />
        </div>
        <p className="text-xs text-on-surface-variant">{t('roles.aiProjectQuota.hint')}</p>

        {!aiLimits.loaded ? (
          <p className="text-xs text-on-surface-variant">{t('roles.categories.settingsPermHint')}</p>
        ) : (
          <div className="space-y-4 border-t border-outline-variant/20 pt-4">
            {!aiLimits.canEdit && (
              <p className="text-xs text-on-surface-variant">{t('roles.categories.settingsReadOnly')}</p>
            )}
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              {AI_NUMBER_FIELDS.map((field) => {
                const rawVal = aiLimits[field.key]
                const unlimited = rawVal == null
                return (
                  <div
                    key={field.key}
                    className="min-w-0 space-y-2 rounded-xl border border-outline-variant/25 bg-surface-container-lowest/40 p-3"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-xs font-medium text-on-surface">
                        {t(field.labelKey)}
                      </span>
                      <div className="flex shrink-0 items-center gap-2">
                        <span className="text-label-sm text-on-surface-variant">
                          {t('passes.unlimited')}
                        </span>
                        <Switch
                          checked={unlimited}
                          disabled={aiDisabled}
                          aria-label={`${t(field.labelKey)} ${t('passes.unlimited')}`}
                          onCheckedChange={(checked) =>
                            onChangeAiLimits({
                              ...aiLimits,
                              [field.key]: checked ? null : 0,
                            })
                          }
                        />
                      </div>
                    </div>
                    {!unlimited && (
                      <Input
                        type="number"
                        min={0}
                        max={field.max}
                        step={field.step}
                        value={String(rawVal)}
                        disabled={aiDisabled}
                        onChange={(e) =>
                          onChangeAiLimits({
                            ...aiLimits,
                            [field.key]: Math.min(field.max, Math.max(0, Math.floor(Number(e.target.value) || 0))),
                          })
                        }
                      />
                    )}
                    {field.hintKey && (
                      <p className="text-xs leading-5 text-on-surface-variant">{t(field.hintKey)}</p>
                    )}
                  </div>
                )
              })}

              <div className="min-w-0 space-y-2 rounded-xl border border-outline-variant/25 bg-surface-container-lowest/40 p-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-xs font-medium text-on-surface">
                    {t('aiSettings.maxReasoningEffort')}
                  </span>
                  <div className="flex shrink-0 items-center gap-2">
                    <span className="text-label-sm text-on-surface-variant">
                      {t('passes.unlimited')}
                    </span>
                    <Switch
                      checked={aiLimits.max_reasoning_effort == null}
                      disabled={aiDisabled}
                      aria-label={`${t('aiSettings.maxReasoningEffort')} ${t('passes.unlimited')}`}
                      onCheckedChange={(checked) =>
                        onChangeAiLimits({
                          ...aiLimits,
                          max_reasoning_effort: checked ? null : 3,
                        })
                      }
                    />
                  </div>
                </div>
                {aiLimits.max_reasoning_effort != null && (
                  <Dropdown
                    value={String(aiLimits.max_reasoning_effort)}
                    onChange={(val) =>
                      onChangeAiLimits({
                        ...aiLimits,
                        max_reasoning_effort: Math.max(0, Math.min(6, Number(val) || 0)),
                      })
                    }
                    options={REASONING_RANKS.map((rank, index) => ({
                      value: String(index),
                      label: t(`aiSettings.reasoningRank.${rank}`, { defaultValue: rank }),
                    }))}
                    disabled={aiDisabled}
                  />
                )}
              </div>

              <div className="min-w-0 space-y-2 rounded-xl border border-outline-variant/25 bg-surface-container-lowest/40 p-3">
                <span className="block text-xs font-medium text-on-surface">
                  {t('aiSettings.maxContextTokens')}
                </span>
                <NumberStepper
                  value={aiLimits.max_context_tokens ?? KONTEXT_DECKEL_MIN}
                  min={KONTEXT_DECKEL_MIN}
                  max={KONTEXT_DECKEL_MAX}
                  step={10_000}
                  disabled={aiDisabled}
                  onValueChange={(raw) => {
                    const v = Number(raw)
                    if (!Number.isFinite(v)) return
                    onChangeAiLimits({
                      ...aiLimits,
                      max_context_tokens: Math.max(KONTEXT_DECKEL_MIN, Math.min(KONTEXT_DECKEL_MAX, Math.floor(v))),
                    })
                  }}
                />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <div className="flex items-center justify-between gap-3 rounded-xl border border-outline-variant/25 bg-surface-container-lowest/40 p-3">
                <span className="text-sm font-medium text-on-surface">
                  {t('aiSettings.routerOnly')}
                </span>
                <Switch
                  checked={Boolean(aiLimits.router_only)}
                  disabled={aiDisabled}
                  aria-label={t('aiSettings.routerOnly')}
                  onCheckedChange={(checked) =>
                    onChangeAiLimits({ ...aiLimits, router_only: checked })
                  }
                />
              </div>
              <div className="flex items-center justify-between gap-3 rounded-xl border border-outline-variant/25 bg-surface-container-lowest/40 p-3">
                <span className="text-sm font-medium text-on-surface">
                  {t('aiSettings.softCapDowngrade')}
                </span>
                <Switch
                  checked={Boolean(aiLimits.soft_cap_downgrade)}
                  disabled={aiDisabled}
                  aria-label={t('aiSettings.softCapDowngrade')}
                  onCheckedChange={(checked) =>
                    onChangeAiLimits({ ...aiLimits, soft_cap_downgrade: checked })
                  }
                />
              </div>
            </div>

            {aiProviders.length > 0 && !aiLimits.router_only && (
              <ModellFreigabeEditor
                providers={aiProviders}
                allowAllModels={Boolean(aiLimits.allow_all_models ?? true)}
                onAllowAllModelsChange={(allow_all_models) =>
                  onChangeAiLimits({ ...aiLimits, allow_all_models })
                }
                modelAccess={aiLimits.model_access ?? []}
                onModelAccessChange={(model_access) =>
                  onChangeAiLimits({ ...aiLimits, model_access })
                }
                disabled={aiDisabled}
                ariaSuffix={roleName}
              />
            )}
          </div>
        )}
      </KlappKategorie>

      <KlappKategorie
        titel={t('roles.categories.vault')}
        hinweis={t('roles.categories.vaultHint')}
      >
        {!vaultQuota.loaded ? (
          <p className="text-xs text-on-surface-variant">{t('roles.categories.settingsPermHint')}</p>
        ) : (
          <div className="flex flex-wrap items-end gap-3">
            <div className="min-w-0 flex-1 space-y-1.5">
              <span className="block text-xs font-medium text-on-surface-variant">
                {t('roles.categories.vaultGib')}
              </span>
              <NumberStepper
                value={
                  vaultGibInput === ''
                    ? (vaultQuota.quotaBytes != null ? Math.round(vaultQuota.quotaBytes / GIB) : 0)
                    : Number(vaultGibInput) || 0
                }
                min={0}
                max={MAX_GIB}
                step={1}
                disabled={vaultDisabled}
                onValueChange={(raw) => {
                  const gib = Number(raw)
                  if (!Number.isInteger(gib) || gib < 0 || gib > MAX_GIB) return
                  setVaultGibInput(String(gib))
                  onChangeVaultQuota({
                    ...vaultQuota,
                    quotaBytes: gib * GIB,
                    exakt: false,
                  })
                }}
              />
            </div>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={vaultDisabled || vaultQuota.quotaBytes == null}
              onClick={() => {
                setVaultGibInput('')
                onChangeVaultQuota({
                  ...vaultQuota,
                  quotaBytes: null,
                  exakt: false,
                })
              }}
            >
              {t('common.remove')}
            </Button>
          </div>
        )}
      </KlappKategorie>

      <KlappKategorie
        titel={t('roles.categories.backups')}
        hinweis={t('roles.resourceQuota.hint')}
      >
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <Input
            label={t('roles.resourceQuota.maxBackupsPerServer')}
            type="number"
            min={1}
            max={500}
            value={resourceQuota.max_backups_per_server != null ? String(resourceQuota.max_backups_per_server) : ''}
            placeholder={t('passes.unlimited')}
            onChange={(e) =>
              onChangeResourceQuota({
                ...resourceQuota,
                max_backups_per_server: parseOptInt(e.target.value),
              })
            }
            disabled={disabled}
          />
          <Input
            label={t('roles.resourceQuota.maxBackupStorageMb')}
            type="number"
            min={0}
            max={100000000}
            value={resourceQuota.max_backup_storage_mb != null ? String(resourceQuota.max_backup_storage_mb) : ''}
            placeholder={t('passes.unlimited')}
            onChange={(e) =>
              onChangeResourceQuota({
                ...resourceQuota,
                max_backup_storage_mb: parseOptInt(e.target.value),
              })
            }
            disabled={disabled}
          />
        </div>
      </KlappKategorie>

      <KlappKategorie
        titel={t('roles.categories.other')}
        hinweis={t('roles.categories.otherHint')}
      >
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <Input
            label={t('roles.docsQuota.maxStorageMb')}
            type="number"
            min={0}
            max={1048576}
            value={docsQuota.docs_storage_mb != null ? String(docsQuota.docs_storage_mb) : ''}
            placeholder={t('passes.unlimited')}
            onChange={(e) =>
              onChangeDocsQuota({
                docs_storage_mb: parseOptInt(e.target.value),
              })
            }
            disabled={disabled}
          />
          <Input
            label={t('roles.resourceQuota.maxCustomCosmetics')}
            type="number"
            min={0}
            max={500}
            value={resourceQuota.max_custom_cosmetics != null ? String(resourceQuota.max_custom_cosmetics) : ''}
            placeholder={t('passes.unlimited')}
            onChange={(e) =>
              onChangeResourceQuota({
                ...resourceQuota,
                max_custom_cosmetics: parseOptInt(e.target.value),
              })
            }
            disabled={disabled}
          />
          <Input
            label={t('roles.domainQuota.maxDomains')}
            type="number"
            min={0}
            max={10000}
            value={domainQuota.max_domains != null ? String(domainQuota.max_domains) : ''}
            placeholder={t('passes.unlimited')}
            onChange={(e) =>
              onChangeDomainQuota({
                ...domainQuota,
                max_domains: parseOptInt(e.target.value),
              })
            }
            disabled={disabled}
          />
          <div className="flex items-center justify-between gap-3 rounded-xl border border-outline-variant/30 bg-surface-container-lowest/50 p-3">
            <span className="text-sm font-medium text-on-surface">
              {t('roles.domainQuota.enabled')}
            </span>
            <Switch
              checked={domainQuota.domains_enabled}
              onCheckedChange={(checked) =>
                onChangeDomainQuota({ ...domainQuota, domains_enabled: checked })
              }
              disabled={disabled}
              aria-label={t('roles.domainQuota.enabled')}
            />
          </div>
        </div>
        <div className="space-y-3 border-t border-outline-variant/20 pt-4">
          <p className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
            {t('roles.frontendQuota.section')}
          </p>
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <Input
              label={t('roles.frontendQuota.maxCpuCores')}
              type="number"
              min={1}
              max={16}
              value={String(frontendQuota.max_cpu_cores)}
              onChange={(e) =>
                onChangeFrontendQuota({
                  ...frontendQuota,
                  max_cpu_cores: Math.max(1, Math.min(16, Number(e.target.value) || 1)),
                })
              }
              disabled={disabled}
            />
            <Input
              label={t('roles.frontendQuota.maxMemoryMb')}
              type="number"
              min={256}
              max={32768}
              value={String(frontendQuota.max_memory_mb)}
              onChange={(e) =>
                onChangeFrontendQuota({
                  ...frontendQuota,
                  max_memory_mb: Math.max(256, Math.min(32768, Number(e.target.value) || 256)),
                })
              }
              disabled={disabled}
            />
            <Input
              label={t('roles.frontendQuota.buildTimeoutSeconds')}
              type="number"
              min={60}
              max={3600}
              value={String(frontendQuota.build_timeout_seconds)}
              onChange={(e) =>
                onChangeFrontendQuota({
                  ...frontendQuota,
                  build_timeout_seconds: Math.max(60, Math.min(3600, Number(e.target.value) || 60)),
                })
              }
              disabled={disabled}
            />
            <Input
              label={t('roles.frontendQuota.maxConcurrentBuilds')}
              type="number"
              min={1}
              max={8}
              value={String(frontendQuota.max_concurrent_builds)}
              onChange={(e) =>
                onChangeFrontendQuota({
                  ...frontendQuota,
                  max_concurrent_builds: Math.max(1, Math.min(8, Number(e.target.value) || 1)),
                })
              }
              disabled={disabled}
            />
            <Input
              label={t('roles.frontendQuota.maxPreviewsPerServer')}
              type="number"
              min={0}
              max={50}
              value={String(frontendQuota.max_previews_per_server)}
              onChange={(e) =>
                onChangeFrontendQuota({
                  ...frontendQuota,
                  max_previews_per_server: Math.max(0, Math.min(50, Number(e.target.value) || 0)),
                })
              }
              disabled={disabled}
            />
          </div>
        </div>
      </KlappKategorie>
    </div>
  )
}

export function RoleMonitoringTabContent({
  disabled,
  monitoringQuota,
  onChangeMonitoringQuota,
}: {
  disabled: boolean
  monitoringQuota: RoleMonitoringQuota
  onChangeMonitoringQuota: (next: RoleMonitoringQuota) => void
}) {
  const { t } = useTranslation()
  const parseOptInt = (raw: string, max = 10000): number | null => {
    const trimmed = raw.trim()
    if (!trimmed) return null
    const parsed = Number(trimmed)
    return Number.isFinite(parsed) ? Math.max(0, Math.min(max, Math.floor(parsed))) : null
  }
  const parseReq = (raw: string, fallback: number, max: number): number => {
    const parsed = parseOptInt(raw, max)
    return parsed == null ? fallback : Math.min(max, Math.max(1, parsed))
  }

  return (
    <KlappKategorie
      titel={t('roles.monitoringQuota.section')}
      hinweis={t('roles.monitoringQuota.hint')}
      defaultOpen
    >
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <Input
          label={t('roles.monitoringQuota.minInterval')}
          type="number"
          min={1}
          max={86400}
          value={String(monitoringQuota.monitoring_min_interval_seconds)}
          onChange={(e) =>
            onChangeMonitoringQuota({
              ...monitoringQuota,
              monitoring_min_interval_seconds: parseReq(e.target.value, 300, 86400),
            })
          }
          disabled={disabled}
        />
        <Input
          label={t('roles.monitoringQuota.uptimeHistoryDays')}
          type="number"
          min={1}
          max={3650}
          value={String(monitoringQuota.monitoring_uptime_history_days)}
          onChange={(e) =>
            onChangeMonitoringQuota({
              ...monitoringQuota,
              monitoring_uptime_history_days: parseReq(e.target.value, 7, 3650),
            })
          }
          disabled={disabled}
        />
        <Input
          label={t('roles.monitoringQuota.maxServers')}
          type="number"
          min={0}
          max={10000}
          value={monitoringQuota.monitoring_max_servers != null ? String(monitoringQuota.monitoring_max_servers) : ''}
          placeholder={t('passes.unlimited')}
          onChange={(e) =>
            onChangeMonitoringQuota({
              ...monitoringQuota,
              monitoring_max_servers: parseOptInt(e.target.value),
            })
          }
          disabled={disabled}
        />
        <Input
          label={t('roles.monitoringQuota.maxEndpoints')}
          type="number"
          min={0}
          max={10000}
          value={monitoringQuota.monitoring_max_endpoints != null ? String(monitoringQuota.monitoring_max_endpoints) : ''}
          placeholder={t('passes.unlimited')}
          onChange={(e) =>
            onChangeMonitoringQuota({
              ...monitoringQuota,
              monitoring_max_endpoints: parseOptInt(e.target.value),
            })
          }
          disabled={disabled}
        />
        <div className="flex items-center justify-between gap-3 rounded-xl border border-outline-variant/30 bg-surface-container-lowest/50 p-3">
          <span className="text-sm font-medium text-on-surface">
            {t('roles.monitoringQuota.customDomain')}
          </span>
          <Switch
            checked={monitoringQuota.monitoring_custom_domain_enabled}
            onCheckedChange={(checked) =>
              onChangeMonitoringQuota({
                ...monitoringQuota,
                monitoring_custom_domain_enabled: checked,
              })
            }
            disabled={disabled}
            aria-label={t('roles.monitoringQuota.customDomain')}
          />
        </div>
        <div className="flex items-center justify-between gap-3 rounded-xl border border-outline-variant/30 bg-surface-container-lowest/50 p-3">
          <span className="text-sm font-medium text-on-surface">
            {t('roles.monitoringQuota.discordAlerts')}
          </span>
          <Switch
            checked={monitoringQuota.monitoring_discord_alerts_enabled}
            onCheckedChange={(checked) =>
              onChangeMonitoringQuota({
                ...monitoringQuota,
                monitoring_discord_alerts_enabled: checked,
              })
            }
            disabled={disabled}
            aria-label={t('roles.monitoringQuota.discordAlerts')}
          />
        </div>
      </div>
    </KlappKategorie>
  )
}

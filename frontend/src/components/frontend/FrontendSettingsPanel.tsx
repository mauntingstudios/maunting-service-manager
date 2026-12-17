import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Trash2 } from 'lucide-react'
import { Badge, Button, Input, Spinner, Switch } from '@maunting/ui'
import { frontendApi, type FrontendOverview } from '@/api/frontend'
import { DomainAssignmentPicker } from '@/components/domains/DomainAssignmentPicker'
import { toast } from '@/stores/toastStore'

interface FrontendSettingsPanelProps {
  serverId: number
  onUpdated?: () => void
}

export function FrontendSettingsPanel({ serverId, onUpdated }: FrontendSettingsPanelProps) {
  const { t } = useTranslation()
  const [overview, setOverview] = useState<FrontendOverview | null>(null)
  const [branch, setBranch] = useState('main')
  const [autoDeploy, setAutoDeploy] = useState(true)
  const [previewsEnabled, setPreviewsEnabled] = useState(true)
  const [envProd, setEnvProd] = useState<Array<{ key: string; value: string }>>([])
  const [envPreview, setEnvPreview] = useState<Array<{ key: string; value: string }>>([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [clearingCache, setClearingCache] = useState(false)

  const load = useCallback(async () => {
    try {
      const ov = await frontendApi.getOverview(serverId)
      setOverview(ov)
      setBranch(ov.production_branch)
      setAutoDeploy(ov.auto_deploy)
      setPreviewsEnabled(ov.previews_enabled)
      setEnvProd(Object.entries(ov.env_production ?? {}).map(([key, value]) => ({ key, value: String(value) })))
      setEnvPreview(Object.entries(ov.env_preview ?? {}).map(([key, value]) => ({ key, value: String(value) })))
    } catch {
      toast.error(t('frontendDeployments.loadError'))
    } finally {
      setLoading(false)
    }
  }, [serverId, t])

  useEffect(() => {
    load()
  }, [load])

  const rowsToDict = (rows: Array<{ key: string; value: string }>) => {
    const out: Record<string, string> = {}
    for (const r of rows) {
      const k = r.key.trim()
      if (k) out[k] = r.value
    }
    return out
  }

  const handleSave = async () => {
    setSaving(true)
    try {
      const updated = await frontendApi.updateSettings(serverId, {
        production_branch: branch.trim() || 'main',
        auto_deploy: autoDeploy,
        previews_enabled: previewsEnabled,
        env_production: rowsToDict(envProd),
        env_preview: rowsToDict(envPreview),
      })
      setOverview(updated)
      toast.success(t('frontendDeployments.settingsSaved'))
      onUpdated?.()
    } catch {
      toast.error(t('frontendDeployments.actionError'))
    } finally {
      setSaving(false)
    }
  }

  const handleClearCache = async () => {
    setClearingCache(true)
    try {
      await frontendApi.clearCache(serverId)
      toast.success(t('frontendDeployments.cacheCleared', { defaultValue: 'Build-Cache geleert' }))
    } catch {
      toast.error(t('frontendDeployments.actionError'))
    } finally {
      setClearingCache(false)
    }
  }

  if (loading) {
    return (
      <div className="flex justify-center py-12">
        <Spinner />
      </div>
    )
  }

  return (
    <div className="space-y-6">
      <section className="rounded-xl border border-outline-variant/40 bg-surface-container p-4 sm:p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-on-surface">
            {t('frontendDeployments.gitSettingsTitle')}
          </h3>
          <Badge variant={overview?.webhook_registered ? 'success' : 'default'}>
            {overview?.webhook_registered
              ? t('frontendDeployments.webhookActive')
              : t('frontendDeployments.pollerActive')}
          </Badge>
        </div>

        <div className="space-y-1.5">
          <label className="text-xs font-medium text-on-surface-variant">
            {t('frontendDeployments.productionBranch')}
          </label>
          <Input value={branch} onChange={(e) => setBranch(e.target.value)} placeholder="main" />
        </div>

        <div className="flex items-center justify-between gap-4">
          <span className="text-sm text-on-surface">{t('frontendDeployments.autoDeployLabel')}</span>
          <Switch
            checked={autoDeploy}
            onCheckedChange={setAutoDeploy}
            aria-label={t('frontendDeployments.autoDeployLabel')}
          />
        </div>

        <div className="flex items-center justify-between gap-4">
          <span className="text-sm text-on-surface">{t('frontendDeployments.previewsLabel')}</span>
          <Switch
            checked={previewsEnabled}
            onCheckedChange={setPreviewsEnabled}
            aria-label={t('frontendDeployments.previewsLabel')}
          />
        </div>
      </section>

      <section className="rounded-xl border border-outline-variant/40 bg-surface-container p-4 sm:p-5 space-y-3">
        <div>
          <h3 className="text-sm font-semibold text-on-surface">{t('frontendDeployments.domainTitle')}</h3>
          <p className="text-xs text-on-surface-variant">
            {t('frontendDeployments.domainCentralHint')}
          </p>
        </div>
        <DomainAssignmentPicker
          targetType="server"
          targetId={String(serverId)}
          purpose="server_web"
          onChanged={() => {
            void load()
            onUpdated?.()
          }}
        />
        {overview?.production_url && (
          <p className="break-all text-xs text-on-surface-variant">
            {t('frontendDeployments.productionUrlLabel')}:{' '}
            <a
              href={overview.production_url}
              target="_blank"
              rel="noopener noreferrer"
              className="font-mono text-primary hover:underline"
            >
              {overview.production_url}
            </a>
          </p>
        )}
      </section>

      <section className="rounded-xl border border-outline-variant/40 bg-surface-container p-4 sm:p-5 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold text-on-surface">
            {t('frontendDeployments.buildCacheTitle', { defaultValue: 'Build-Cache' })}
          </h3>
          <p className="text-xs text-on-surface-variant">
            {t('frontendDeployments.buildCacheHint', {
              defaultValue: 'Abhängigkeiten werden pro Server zwischengespeichert, damit wiederholte Builds schneller laufen.',
            })}
          </p>
        </div>
        <Button variant="secondary" size="sm" onClick={handleClearCache} disabled={clearingCache}>
          <Trash2 className="mr-1.5 h-3.5 w-3.5" />
          {clearingCache
            ? t('common.loading')
            : t('frontendDeployments.clearCache', { defaultValue: 'Build-Cache leeren' })}
        </Button>
      </section>

      <section className="rounded-xl border border-outline-variant/40 bg-surface-container p-4 sm:p-5 space-y-4">
        <div>
          <h3 className="text-sm font-semibold text-on-surface">{t('frontendDeployments.envTitle')}</h3>
          <p className="text-xs text-on-surface-variant">{t('frontendDeployments.envHint')}</p>
        </div>

        {([
          { label: t('frontendDeployments.envProduction'), rows: envProd, setRows: setEnvProd },
          { label: t('frontendDeployments.envPreview'), rows: envPreview, setRows: setEnvPreview },
        ] as const).map((group) => (
          <div key={group.label} className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-on-surface-variant">{group.label}</span>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => group.setRows([...group.rows, { key: '', value: '' }])}
              >
                {t('frontendDeployments.addEnv')}
              </Button>
            </div>
            {group.rows.map((row, idx) => (
              <div key={idx} className="grid grid-cols-1 gap-2 sm:grid-cols-[1fr_1fr_auto]">
                <Input
                  value={row.key}
                  onChange={(e) => {
                    const next = [...group.rows]
                    next[idx] = { ...row, key: e.target.value }
                    group.setRows(next)
                  }}
                  placeholder="VITE_API_URL"
                />
                <Input
                  value={row.value}
                  onChange={(e) => {
                    const next = [...group.rows]
                    next[idx] = { ...row, value: e.target.value }
                    group.setRows(next)
                  }}
                  placeholder="https://api.example.com"
                />
                <Button
                  variant="destructive"
                  size="sm"
                  onClick={() => group.setRows(group.rows.filter((_, i) => i !== idx))}
                >
                  {t('common.delete')}
                </Button>
              </div>
            ))}
          </div>
        ))}
      </section>

      <div className="flex justify-end">
        <Button onClick={handleSave} disabled={saving}>
          {saving ? t('common.loading') : t('common.save')}
        </Button>
      </div>
    </div>
  )
}

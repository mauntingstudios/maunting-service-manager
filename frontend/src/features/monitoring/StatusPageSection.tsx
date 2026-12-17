import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { Copy, ExternalLink, Save } from 'lucide-react'
import { Badge, Button, Input, Spinner, Switch, Textarea, Zustandsflaeche } from '@maunting/ui'
import { API_ORIGIN } from '@/config/api'
import { SanitizedApiError } from '@/api/client'
import {
  getStatusPage,
  updateStatusPage,
  type MonitoringQuota,
  type MonitoringScope,
  type MonitoringStatusPage,
} from '@/api/monitoring'
import { DomainAssignmentPicker } from '@/components/domains/DomainAssignmentPicker'
import { toast } from '@/stores/toastStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { useHasPermission } from '@/hooks/useHasPermission'
import { parseOptionalInt, statusUrl } from './format'

interface StatusPageSectionProps {
  scope: MonitoringScope
  quota: MonitoringQuota | null
}

function thresholdText(value: number | null | undefined): string {
  return value != null ? String(value) : ''
}

/** Statusseiten-Verwaltung für Kunden und Betreiber (4.5). */
export function StatusPageSection({ scope, quota }: StatusPageSectionProps) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const brandName = usePublicSettingsStore(
    (s) => s.branding?.name || s.branding?.custom_name || 'Maunting Service Manager',
  )
  const canReadSettings = useHasPermission('panel.settings.read')

  const [page, setPage] = useState<MonitoringStatusPage | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState(false)
  const [saving, setSaving] = useState(false)
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [published, setPublished] = useState(false)
  const [failureThreshold, setFailureThreshold] = useState('')
  const [recoveryThreshold, setRecoveryThreshold] = useState('')
  const [cooldownSeconds, setCooldownSeconds] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setLoadError(false)
    try {
      const res = await getStatusPage(scope)
      setPage(res)
      setTitle(res.title)
      setDescription(res.description)
      setPublished(res.published)
      setFailureThreshold(thresholdText(res.alert_failure_threshold))
      setRecoveryThreshold(thresholdText(res.alert_recovery_threshold))
      setCooldownSeconds(thresholdText(res.alert_cooldown_seconds))
    } catch (err: unknown) {
      setLoadError(true)
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.statusPage.loadFailed'))
    } finally {
      setLoading(false)
    }
  }, [scope, t])

  useEffect(() => {
    void load()
  }, [load])

  const copyValue = (value: string) => {
    void navigator.clipboard?.writeText(value)
    toast.success(t('monitoring.copied'))
  }

  const handleSave = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!page) return
    setSaving(true)
    try {
      const res = await updateStatusPage(scope, {
        title: title.trim(),
        description: description.trim(),
        published,
        alert_failure_threshold: parseOptionalInt(failureThreshold),
        alert_recovery_threshold: parseOptionalInt(recoveryThreshold),
        alert_cooldown_seconds: parseOptionalInt(cooldownSeconds),
      })
      setPage(res)
      setTitle(res.title)
      setDescription(res.description)
      setPublished(res.published)
      setFailureThreshold(thresholdText(res.alert_failure_threshold))
      setRecoveryThreshold(thresholdText(res.alert_recovery_threshold))
      setCooldownSeconds(thresholdText(res.alert_cooldown_seconds))
      toast.success(t('monitoring.saved'))
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.saveFailed'))
    } finally {
      setSaving(false)
    }
  }

  if (loading) {
    return (
      <div className="flex items-center justify-center py-12">
        <Spinner size="lg" className="text-primary" />
      </div>
    )
  }

  if (loadError || !page) {
    return (
      <Zustandsflaeche
        art="fehler"
        titel={t('monitoring.statusPage.loadFailed')}
        erneutLabel={t('monitoring.retry')}
        onErneut={() => void load()}
      />
    )
  }

  const publicUrl = statusUrl(page.canonical_url || page.path_url || '/status', API_ORIGIN)
  const badgeUrl = statusUrl('/status/badge.svg', API_ORIGIN)
  const embedUrl = statusUrl('/status/embed', API_ORIGIN)
  const sitemapUrl = statusUrl('/status/sitemap.xml', API_ORIGIN)
  const uptimeDays = scope === 'operator' ? 90 : (quota?.monitoring_uptime_history_days ?? 7)
  const operatorLinks = [
    { key: 'embed', label: t('monitoring.uptime.embedLink'), url: embedUrl },
    { key: 'badge', label: t('monitoring.uptime.badgeLink'), url: badgeUrl },
    { key: 'sitemap', label: t('monitoring.uptime.sitemapLink'), url: sitemapUrl },
  ]

  return (
    <div className="space-y-6">
      <form onSubmit={handleSave} className="msm-card space-y-5 p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="font-headline text-headline-sm text-primary">
              {t('monitoring.statusPage.title')}
            </h2>
            <p className="mt-1 text-xs text-on-surface-variant">
              {scope === 'operator'
                ? t('monitoring.statusPage.operatorHint')
                : t('monitoring.statusPage.customerHint')}
            </p>
          </div>
          <Badge variant={page.published ? 'success' : 'default'}>
            {page.published ? t('monitoring.status.published') : t('monitoring.status.draft')}
          </Badge>
        </div>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div className="md:col-span-2">
            <Input
              label={t('monitoring.statusPage.seoTitle')}
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              maxLength={160}
              disabled={saving}
            />
          </div>
          <div className="md:col-span-2">
            <Textarea
              label={t('monitoring.statusPage.seoDescription')}
              value={description}
              onChange={(event) => setDescription(event.target.value)}
              maxLength={500}
              rows={3}
              disabled={saving}
            />
          </div>
        </div>

        <div className="space-y-2 border-t border-outline-variant/30 pt-4">
          <div>
            <p className="font-headline text-body-md font-semibold text-primary">
              {t('monitoring.statusPage.alertOverridesTitle')}
            </p>
            <p className="text-xs text-on-surface-variant">
              {t('monitoring.statusPage.alertOverridesHint')}
            </p>
          </div>
          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            <Input
              label={t('monitoring.statusPage.alertFailureThreshold')}
              type="number"
              min={1}
              max={100}
              placeholder={t('monitoring.statusPage.alertOverridePlaceholder')}
              value={failureThreshold}
              onChange={(event) => setFailureThreshold(event.target.value)}
              disabled={saving}
            />
            <Input
              label={t('monitoring.statusPage.alertRecoveryThreshold')}
              type="number"
              min={1}
              max={100}
              placeholder={t('monitoring.statusPage.alertOverridePlaceholder')}
              value={recoveryThreshold}
              onChange={(event) => setRecoveryThreshold(event.target.value)}
              disabled={saving}
            />
            <Input
              label={t('monitoring.statusPage.alertCooldownSeconds')}
              type="number"
              min={0}
              max={86400}
              placeholder={t('monitoring.statusPage.alertOverridePlaceholder')}
              value={cooldownSeconds}
              onChange={(event) => setCooldownSeconds(event.target.value)}
              disabled={saving}
            />
          </div>
        </div>

        <label className="flex items-center justify-between gap-4 border-t border-outline-variant/30 pt-4">
          <span>
            <span className="block font-headline text-body-md font-semibold text-primary">
              {t('monitoring.statusPage.publishedLabel')}
            </span>
            <span className="block text-xs text-on-surface-variant">
              {t('monitoring.statusPage.publishedHint')}
            </span>
          </span>
          <Switch
            checked={published}
            onCheckedChange={setPublished}
            disabled={saving}
            aria-label={t('monitoring.statusPage.publishedLabel')}
          />
        </label>

        <div className="flex flex-wrap items-end justify-between gap-3 border-t border-outline-variant/30 pt-4">
          <div className="min-w-0 space-y-1.5 text-sm">
            {scope === 'customer' && (
              <p className="text-xs text-on-surface-variant">
                {t('monitoring.statusPage.slugLabel')}:{' '}
                <code className="font-mono text-on-surface">{page.slug ?? '—'}</code>
              </p>
            )}
            <div className="flex flex-wrap items-center gap-2">
              {page.published ? (
                <a
                  href={publicUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1.5 break-all text-sm font-medium text-primary hover:underline"
                >
                  <ExternalLink className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  {publicUrl}
                </a>
              ) : (
                <span className="break-all text-sm font-medium text-on-surface-variant">
                  {publicUrl}
                </span>
              )}
              <Button type="button" size="sm" variant="ghost" onClick={() => copyValue(publicUrl)}>
                <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                {t('monitoring.copy')}
              </Button>
            </div>
            {page.auto_subdomain && (
              <p className="text-xs text-on-surface-variant">
                {t('monitoring.statusPage.autoSubdomain')}:{' '}
                <code className="font-mono">{page.auto_subdomain}</code>
              </p>
            )}
          </div>
          <Button type="submit" disabled={saving}>
            {saving ? <Spinner /> : <Save className="h-4 w-4" aria-hidden="true" />}
            {t('common.save')}
          </Button>
        </div>
      </form>

      <div className="msm-card space-y-3 p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h3 className="font-headline text-headline-sm text-primary">
              {t('monitoring.uptime.title')}
            </h3>
            <p className="mt-1 text-xs text-on-surface-variant">
              {t('monitoring.uptime.description', { days: uptimeDays })}
            </p>
          </div>
          <Badge variant={page.published ? 'success' : 'warning'}>
            {page.published ? t('monitoring.status.published') : t('monitoring.status.draft')}
          </Badge>
        </div>

        {scope === 'operator' ? (
          page.published ? (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center gap-3">
                <img src={badgeUrl} alt={t('monitoring.uptime.badgeAlt')} className="h-6 w-auto" />
                <span className="text-xs text-on-surface-variant">{t('monitoring.uptime.badgeHint')}</span>
              </div>
              <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
                {operatorLinks.map((item) => (
                  <div
                    key={item.key}
                    className="space-y-1.5 rounded-xl border border-outline-variant/35 bg-surface-container-low/60 p-3"
                  >
                    <p className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                      {item.label}
                    </p>
                    <a
                      href={item.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="block truncate font-mono text-xs text-primary hover:underline"
                    >
                      {item.url}
                    </a>
                    <Button type="button" size="sm" variant="secondary" onClick={() => copyValue(item.url)}>
                      <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                      {t('monitoring.copy')}
                    </Button>
                  </div>
                ))}
              </div>
              <p className="text-xs text-on-surface-variant">{t('monitoring.uptime.embedHint')}</p>
            </div>
          ) : (
            <p className="text-sm text-on-surface-variant">
              {t('monitoring.uptime.operatorDraftHint')}
            </p>
          )
        ) : (
          <div className="flex flex-wrap items-center gap-3">
            <p className="text-sm text-on-surface-variant">
              {page.published
                ? t('monitoring.uptime.customerHint', { days: uptimeDays })
                : t('monitoring.uptime.customerDraftHint')}
            </p>
            {page.published && (
              <a
                href={publicUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 text-sm font-medium text-primary hover:underline"
              >
                <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                {t('monitoring.uptime.openPage')}
              </a>
            )}
          </div>
        )}
      </div>

      {scope === 'operator' && (
        <div className="msm-card space-y-4 p-6">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h3 className="font-headline text-headline-sm text-primary">
                {t('monitoring.statusPage.operatorBrandingTitle')}
              </h3>
              <p className="mt-1 text-xs text-on-surface-variant">
                {t('monitoring.statusPage.operatorBrandingHint', { name: brandName })}
              </p>
            </div>
            {canReadSettings && (
              <Button
                type="button"
                size="sm"
                variant="secondary"
                onClick={() => navigate('/settings?tab=general')}
              >
                {t('monitoring.statusPage.openBrandingSettings')}
              </Button>
            )}
          </div>
          <div className="space-y-1 border-t border-outline-variant/30 pt-4 text-sm">
            <p className="font-medium text-on-surface">
              {t('monitoring.statusPage.domainZoneTitle')}
            </p>
            <p className="text-xs text-on-surface-variant">
              {t('monitoring.statusPage.domainZoneHint')}
            </p>
            {canReadSettings && (
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => navigate('/settings?tab=general')}
              >
                {t('monitoring.statusPage.openGeneralSettings')}
              </Button>
            )}
          </div>
        </div>
      )}

      <div className="msm-card space-y-4 p-6">
        <div>
          <h3 className="font-headline text-headline-sm text-primary">
            {t('monitoring.domain.title')}
          </h3>
          <p className="mt-1 text-xs text-on-surface-variant">{t('monitoring.domain.centralHint')}</p>
        </div>
        {!page.custom_domain_enabled && scope === 'customer' && (
          <p className="text-sm text-on-surface-variant">{t('monitoring.domain.locked')}</p>
        )}
        <DomainAssignmentPicker
          targetType="status_page"
          targetId={String(page.id)}
          purpose="monitoring_status"
          allowAssign={scope === 'operator' || page.custom_domain_enabled}
          onChanged={() => {
            void load()
          }}
        />
      </div>
    </div>
  )
}

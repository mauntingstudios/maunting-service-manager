import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { Copy, ExternalLink, RefreshCw, Save, Trash2 } from 'lucide-react'
import { Badge, Button, Input, Spinner, Switch, Textarea, Zustandsflaeche } from '@maunting/ui'
import { API_ORIGIN } from '@/config/api'
import { SanitizedApiError } from '@/api/client'
import {
  getStatusPage,
  removeStatusDomain,
  setStatusDomain,
  updateStatusPage,
  verifyStatusDomain,
  type MonitoringDomainVerifyResult,
  type MonitoringQuota,
  type MonitoringScope,
  type MonitoringStatusPage,
} from '@/api/monitoring'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { useHasPermission } from '@/hooks/useHasPermission'
import { still } from '@/lib/still'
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
  const [domainInput, setDomainInput] = useState('')
  const [domainBusy, setDomainBusy] = useState<'save' | 'verify' | 'remove' | null>(null)
  const [verifyResult, setVerifyResult] = useState<MonitoringDomainVerifyResult | null>(null)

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
      setDomainInput(res.custom_domain ?? '')
    } catch (err: unknown) {
      setLoadError(true)
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.statusPage.loadFailed'))
    } finally {
      setLoading(false)
    }
  }, [scope, t])

  useEffect(() => {
    setVerifyResult(null)
    void load()
  }, [load])

  const refreshPage = async () => {
    try {
      const fresh = await getStatusPage(scope)
      setPage(fresh)
      setDomainInput(fresh.custom_domain ?? '')
    } catch (err: unknown) {
      still(err, 'StatusPageSection.refreshPage')
    }
  }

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

  const handleDomainSave = async () => {
    const domain = domainInput.trim()
    if (!domain || !page) return
    setDomainBusy('save')
    try {
      const res = await setStatusDomain(scope, domain)
      setPage((prev) => (prev ? { ...prev, ...res } : res))
      setDomainInput(res.custom_domain ?? '')
      setVerifyResult(null)
      toast.success(t('monitoring.domain.saved'))
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.domain.saveFailed'))
    } finally {
      setDomainBusy(null)
    }
  }

  const handleVerify = async () => {
    if (!page?.custom_domain) return
    setDomainBusy('verify')
    try {
      const res = await verifyStatusDomain(scope)
      setVerifyResult(res)
      if (res.verified) toast.success(t('monitoring.domain.verifiedToast'))
      else toast.error(t('monitoring.domain.notVerifiedToast'))
      await refreshPage()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.domain.verifyFailed'))
    } finally {
      setDomainBusy(null)
    }
  }

  const handleDomainRemove = async () => {
    const ok = await confirm({
      title: t('monitoring.domain.removeTitle'),
      message: t('monitoring.domain.removeMessage'),
      confirmText: t('common.delete'),
      danger: true,
    })
    if (!ok) return
    setDomainBusy('remove')
    try {
      const res = await removeStatusDomain(scope)
      setPage((prev) => (prev ? { ...prev, ...res } : res))
      setDomainInput('')
      setVerifyResult(null)
      toast.success(t('monitoring.domain.removed'))
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('monitoring.domain.removeFailed'))
    } finally {
      setDomainBusy(null)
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
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h3 className="font-headline text-headline-sm text-primary">
              {t('monitoring.domain.title')}
            </h3>
            <p className="mt-1 text-xs text-on-surface-variant">{t('monitoring.domain.hint')}</p>
          </div>
          {page.custom_domain && (
            <Badge variant={page.custom_domain_verified ? 'success' : 'warning'}>
              {page.custom_domain_verified
                ? t('monitoring.domain.verified')
                : t('monitoring.domain.notVerifiedBadge')}
            </Badge>
          )}
        </div>

        {!page.custom_domain_enabled && scope === 'customer' ? (
          <div className="space-y-3">
            <p className="text-sm text-on-surface-variant">{t('monitoring.domain.locked')}</p>
            {page.custom_domain && (
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-outline-variant/35 bg-surface-container-low/60 p-4">
                <span className="break-all font-mono text-sm text-on-surface">
                  {page.custom_domain}
                </span>
                <Button
                  type="button"
                  variant="ghost"
                  className="text-status-destructive"
                  onClick={() => void handleDomainRemove()}
                  disabled={domainBusy !== null}
                >
                  {domainBusy === 'remove' ? (
                    <Spinner />
                  ) : (
                    <Trash2 className="h-4 w-4" aria-hidden="true" />
                  )}
                  {t('monitoring.domain.remove')}
                </Button>
              </div>
            )}
          </div>
        ) : (
          <>
            <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
              <div className="flex-1">
                <Input
                  label={t('monitoring.domain.inputLabel')}
                  placeholder="status.example.com"
                  value={domainInput}
                  onChange={(event) => setDomainInput(event.target.value)}
                  disabled={domainBusy !== null}
                  maxLength={253}
                />
              </div>
              <div className="flex flex-wrap gap-2">
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => void handleDomainSave()}
                  disabled={
                    domainBusy !== null ||
                    !domainInput.trim() ||
                    domainInput.trim() === (page.custom_domain ?? '')
                  }
                >
                  {domainBusy === 'save' ? <Spinner /> : <Save className="h-4 w-4" aria-hidden="true" />}
                  {t('monitoring.domain.save')}
                </Button>
                {page.custom_domain && (
                  <>
                    <Button
                      type="button"
                      onClick={() => void handleVerify()}
                      disabled={domainBusy !== null}
                    >
                      {domainBusy === 'verify' ? (
                        <Spinner />
                      ) : (
                        <RefreshCw className="h-4 w-4" aria-hidden="true" />
                      )}
                      {t('monitoring.domain.verify')}
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      className="text-status-destructive"
                      onClick={() => void handleDomainRemove()}
                      disabled={domainBusy !== null}
                    >
                      <Trash2 className="h-4 w-4" aria-hidden="true" />
                      {t('monitoring.domain.remove')}
                    </Button>
                  </>
                )}
              </div>
            </div>

            {page.custom_domain && (
              <div className="space-y-2 rounded-xl border border-outline-variant/35 bg-surface-container-low/60 p-4 text-sm">
                <p className="font-medium text-on-surface">{t('monitoring.domain.dnsTitle')}</p>
                <p className="text-xs text-on-surface-variant">{t('monitoring.domain.dnsHint')}</p>
                {page.expected_txt_host && page.expected_txt_value && (
                  <div className="space-y-1.5">
                    <p className="text-xs uppercase tracking-wider text-on-surface-variant">
                      {t('monitoring.domain.txtRecord')}
                    </p>
                    <div className="flex flex-wrap items-center gap-2">
                      <code className="break-all font-mono text-xs">{page.expected_txt_host}</code>
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        onClick={() => copyValue(page.expected_txt_host ?? '')}
                      >
                        <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                        {t('monitoring.copy')}
                      </Button>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <code className="break-all font-mono text-xs">{page.expected_txt_value}</code>
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        onClick={() => copyValue(page.expected_txt_value ?? '')}
                      >
                        <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                        {t('monitoring.copy')}
                      </Button>
                    </div>
                  </div>
                )}
                <p className="text-xs text-on-surface-variant">{t('monitoring.domain.aRecordHint')}</p>
              </div>
            )}

            {verifyResult && (
              <div
                className="space-y-1.5 rounded-xl border border-outline-variant/35 bg-surface-container-low/60 p-4 text-xs"
                role="status"
              >
                <p className="text-sm font-medium text-on-surface">
                  {verifyResult.verified
                    ? t('monitoring.domain.verifyOk')
                    : t('monitoring.domain.verifyFailed')}
                </p>
                <p>
                  {t('monitoring.domain.txtStatus', {
                    status: verifyResult.txt_ok
                      ? t('monitoring.domain.ok')
                      : t('monitoring.domain.missing'),
                  })}
                </p>
                <p>
                  {t('monitoring.domain.aStatus', {
                    status: verifyResult.a_ok
                      ? t('monitoring.domain.ok')
                      : t('monitoring.domain.missing'),
                  })}
                </p>
                {verifyResult.actual_ips.length > 0 && (
                  <p>{t('monitoring.domain.actualIps', { ips: verifyResult.actual_ips.join(', ') })}</p>
                )}
                {verifyResult.expected_ips.length > 0 && (
                  <p>{t('monitoring.domain.expectedIps', { ips: verifyResult.expected_ips.join(', ') })}</p>
                )}
                {verifyResult.caddy_error && (
                  <p className="text-status-destructive">
                    {t('monitoring.domain.caddyError', { error: verifyResult.caddy_error })}
                  </p>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  )
}

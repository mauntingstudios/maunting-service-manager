import { useState, useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { Clock, Copy, Save } from 'lucide-react'
import { api } from '@/api/client'
import { API_ORIGIN } from '@/config/api'
import { toast } from '@/stores/toastStore'
import { useHasPermission } from '@/hooks/useHasPermission'
import { LanguageSwitcher } from '@/components/app/LanguageSwitcher'
import { Button } from '@maunting/ui'
import { Dropdown } from '@maunting/ui'
import { Input, Switch } from '@maunting/ui'
import { normalizePanelLanguage } from '@/config/panelLocales'
import { PanelSettings, EMPTY_PANEL_SETTINGS } from './types'
import { BrandingSettings } from './BrandingSettings'
import { SeasonalSettings } from './SeasonalSettings'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'

import { Spinner } from '@maunting/ui'

function saisonalAlsStore(settings: PanelSettings) {
  return {
    enabled: settings.seasonal_enabled,
    birthday: {
      mode: settings.season_birthday_mode,
      start: settings.season_birthday_start,
      end: settings.season_birthday_end,
    },
    halloween: {
      mode: settings.season_halloween_mode,
      start: settings.season_halloween_start,
      end: settings.season_halloween_end,
    },
    christmas: {
      mode: settings.season_christmas_mode,
      start: settings.season_christmas_start,
      end: settings.season_christmas_end,
    },
  }
}

function saisonalAlsPayload(settings: PanelSettings) {
  return {
    seasonal_enabled: settings.seasonal_enabled,
    season_birthday_mode: settings.season_birthday_mode,
    season_birthday_start: settings.season_birthday_start,
    season_birthday_end: settings.season_birthday_end,
    season_halloween_mode: settings.season_halloween_mode,
    season_halloween_start: settings.season_halloween_start,
    season_halloween_end: settings.season_halloween_end,
    season_christmas_mode: settings.season_christmas_mode,
    season_christmas_start: settings.season_christmas_start,
    season_christmas_end: settings.season_christmas_end,
  }
}

export function GeneralTab() {
  const { t, i18n } = useTranslation()
  const canWrite = useHasPermission('panel.settings.write')
  const [settings, setSettings] = useState<PanelSettings>(EMPTY_PANEL_SETTINGS)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const saisonStand = useRef<string | null>(null)

  useEffect(() => {
    let active = true
    api<PanelSettings>('/settings')
      .then((data) => {
        if (!active) return
        const normalizedSettings = {
          ...EMPTY_PANEL_SETTINGS,
          ...(data && typeof data === 'object' ? data : {}),
        }
        setSettings(normalizedSettings)
        void i18n.changeLanguage(normalizePanelLanguage(normalizedSettings.default_language))
      })
      .catch((err) => toast.error(err.message))
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [])

  // Saison-Schalter wirken sofort: Store aktualisieren, Server im Hintergrund
  // nachziehen. Der grosse Speichern-Knopf bleibt fuer alle anderen Felder.
  useEffect(() => {
    const aktuell = JSON.stringify(saisonalAlsStore(settings))
    if (saisonStand.current === null) {
      saisonStand.current = aktuell
      return
    }
    if (saisonStand.current === aktuell) return
    saisonStand.current = aktuell

    usePublicSettingsStore.getState().setSettings({ seasonal: saisonalAlsStore(settings) })
    const timer = window.setTimeout(() => {
      void api('/settings', {
        method: 'POST',
        body: JSON.stringify(saisonalAlsPayload(settings)),
      })
        .then(() => {
          void usePublicSettingsStore.getState().refresh()
        })
        .catch((err: unknown) => {
          toast.error(err instanceof Error ? err.message : t('settings.loadFailed'))
          // Der Store wurde optimistisch gesetzt; nach einem Fehler wieder
          // den tatsaechlichen Server-Stand zeigen.
          void usePublicSettingsStore.getState().refresh()
        })
    }, 600)
    return () => window.clearTimeout(timer)
  }, [
    settings.seasonal_enabled,
    settings.season_birthday_mode,
    settings.season_birthday_start,
    settings.season_birthday_end,
    settings.season_halloween_mode,
    settings.season_halloween_start,
    settings.season_halloween_end,
    settings.season_christmas_mode,
    settings.season_christmas_start,
    settings.season_christmas_end,
  ])

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault()
    setSaving(true)
    try {
      await api('/settings', {
        method: 'POST',
        body: JSON.stringify({
          panel_url: settings.panel_url,
          default_language: normalizePanelLanguage(i18n.language),
          time_format: settings.time_format,
          updates_automatic: settings.updates_automatic,
          desktop_app_download_enabled: settings.desktop_app_download_enabled,
          browser_download_enabled: settings.browser_download_enabled,
          story_fable_download_enabled: settings.story_fable_download_enabled,
          calendar_enabled: settings.calendar_enabled,
          notes_enabled: settings.notes_enabled,
          docs_enabled: settings.docs_enabled,
          // Fehlte hier, obwohl der Schalter darunter existiert und schaltet: Der Nutzer legte
          // den Social-Hub um, bekam "Gespeichert" zu sehen und fand beim naechsten Laden alles
          // beim Alten. Ein stummer Schalter ist schlimmer als gar keiner.
          social_enabled: settings.social_enabled,
          passes_enabled: settings.passes_enabled,
          monitoring_operator_enabled: settings.monitoring_operator_enabled,
          monitoring_customer_enabled: settings.monitoring_customer_enabled,
          monitoring_status_base_domain: settings.monitoring_status_base_domain,
          monitoring_status_auto_subdomain_enabled:
            settings.monitoring_status_auto_subdomain_enabled,
          monitoring_probe_retention_days: settings.monitoring_probe_retention_days,
          monitoring_hourly_retention_days: settings.monitoring_hourly_retention_days,
          monitoring_daily_retention_days: settings.monitoring_daily_retention_days,
          monitoring_alert_failure_threshold: settings.monitoring_alert_failure_threshold,
          monitoring_alert_recovery_threshold: settings.monitoring_alert_recovery_threshold,
          monitoring_alert_cooldown_seconds: settings.monitoring_alert_cooldown_seconds,
          monitoring_maintenance_notifications_enabled:
            settings.monitoring_maintenance_notifications_enabled,
          shop_enabled: settings.shop_enabled,
          external_shop_url: settings.external_shop_url,
          vault_enabled: settings.vault_enabled,
          cloudflare_enabled: settings.cloudflare_enabled,
          brand_name: settings.brand_name,
          brand_tagline: settings.brand_tagline,
          brand_ai_name: settings.brand_ai_name,
          brand_ai_email: settings.brand_ai_email,
          brand_logo_mode: settings.brand_logo_mode,
          brand_season_logo_mode: settings.brand_season_logo_mode,
          ...saisonalAlsPayload(settings),
        }),
      })
      toast.success(t('settings.saved'))
      usePublicSettingsStore.getState().setSettings({
        calendar_enabled: settings.calendar_enabled,
        notes_enabled: settings.notes_enabled,
        docs_enabled: settings.docs_enabled,
        social_enabled: settings.social_enabled,
        passes_enabled: settings.passes_enabled,
        monitoring_operator_enabled: settings.monitoring_operator_enabled,
        monitoring_customer_enabled: settings.monitoring_customer_enabled,
        default_pass_name: settings.brand_name.trim()
          ? `${settings.brand_name.trim()} Pass`
          : 'Maunting Pass',
        shop_enabled: settings.shop_enabled,
        external_shop_url: settings.external_shop_url,
        vault_enabled: settings.vault_enabled,
        desktop_app_download_enabled: settings.desktop_app_download_enabled,
        browser_download_enabled: settings.browser_download_enabled,
        story_fable_download_enabled: settings.story_fable_download_enabled,
        seasonal: saisonalAlsStore(settings),
        branding: {
          name: settings.brand_name.trim() || 'Maunting Service Manager',
          custom_name: settings.brand_name.trim(),
          tagline: settings.brand_tagline.trim(),
          ai_name: settings.brand_ai_name.trim() || 'Singra',
          logo_mode: settings.brand_logo_mode,
          season_logo_mode: settings.brand_season_logo_mode,
          logo_url:
            settings.brand_logo_mode === 'custom'
              ? (settings.brand_logos?.default?.url ?? null)
              : null,
          season_logos: {
            birthday:
              settings.brand_season_logo_mode === 'custom'
                ? (settings.brand_logos?.birthday?.url ?? null)
                : null,
            halloween:
              settings.brand_season_logo_mode === 'custom'
                ? (settings.brand_logos?.halloween?.url ?? null)
                : null,
            christmas:
              settings.brand_season_logo_mode === 'custom'
                ? (settings.brand_logos?.christmas?.url ?? null)
                : null,
          },
        },
      })
      void usePublicSettingsStore.getState().refresh()
    } catch (err: any) {
      toast.error(err.message)
    } finally {
      setSaving(false)
    }
  }

  if (loading) {
    return (
      <div className="flex items-center justify-center h-64">
        <Spinner size="lg" className="text-primary" />
      </div>
    )
  }

  return (
    <form onSubmit={handleSave} className="space-y-6">
      <fieldset disabled={!canWrite} className="space-y-6 border-0 p-0 m-0">
        <div className="msm-card p-6">
          <h2 className="font-headline text-headline-sm text-primary mb-6">
            {t('settings.panelConfig')}
          </h2>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <label className="block font-label-md text-label-md text-on-surface-variant mb-1.5 uppercase tracking-wider">
                {t('settings.panelUrl')}
              </label>
              <input
                type="url"
                value={settings.panel_url || window.location.origin}
                readOnly
                className="msm-input opacity-60 cursor-not-allowed"
              />
              <p className="msm-field-help">
                {t('settings.panelUrlHint')}
              </p>
            </div>
            {/* Abgelesen, nicht gepflegt: das laufende Frontend spricht ohnehin
                mit dieser Adresse (VITE_API_URL, sonst der eigene Origin). Ein
                eigenes Einstellungsfeld daneben könnte falsch gepflegt werden
                und wäre dann eine zweite, unwahre Wahrheit. */}
            <div>
              <label className="block font-label-md text-label-md text-on-surface-variant mb-1.5 uppercase tracking-wider">
                {t('settings.apiUrl')}
              </label>
              <div className="flex items-center gap-2">
                <input
                  type="url"
                  value={API_ORIGIN}
                  readOnly
                  className="msm-input opacity-60 cursor-not-allowed"
                />
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => {
                    void navigator.clipboard?.writeText(API_ORIGIN)
                    toast.success(t('hoster.copied'))
                  }}
                >
                  <Copy className="w-4 h-4" />
                </Button>
              </div>
              <p className="msm-field-help">
                {t('settings.apiUrlHint')}
              </p>
            </div>
            <div>
              <label className="block font-label-md text-label-md text-on-surface-variant mb-1.5 uppercase tracking-wider">
                {t('settings.defaultLanguage')}
              </label>
              <LanguageSwitcher
                className={!canWrite ? 'pointer-events-none opacity-60' : ''}
                onLanguageChange={(code) => setSettings({ ...settings, default_language: code })}
              />
              <p className="msm-field-help">
                {t('settings.defaultLanguageHint')}
              </p>
            </div>
            <div>
              <label className="block font-label-md text-label-md text-on-surface-variant mb-1.5 uppercase tracking-wider">
                {t('settings.timeFormat')}
              </label>
              <Dropdown
                value={settings.time_format}
                onChange={(value) => setSettings({ ...settings, time_format: value as '24h' | '12h' })}
                options={[
                  { value: '24h', label: t('settings.timeFormat24') },
                  { value: '12h', label: t('settings.timeFormat12') },
                ]}
                disabled={!canWrite}
              />
              <p className="msm-field-help inline-flex items-center gap-1.5">
                <Clock className="w-3.5 h-3.5" />
                {t('settings.timeFormatHint')}
              </p>
            </div>
            <div className="md:col-span-2 border-t border-outline-variant/30 mt-6 pt-6">
              <label className="flex items-center justify-between gap-4">
                <span className="block">
                  <span className="block font-headline text-body-md text-primary font-semibold">
                    {t('settings.updatesAutomatic')}
                  </span>
                  <span className="block font-body text-xs text-on-surface-variant">
                    {t('settings.updatesAutomaticHint')}
                  </span>
                </span>
                <Switch
                  checked={settings.updates_automatic}
                  onCheckedChange={(checked) => setSettings({ ...settings, updates_automatic: checked })}
                  disabled={!canWrite}
                  aria-label={t('settings.updatesAutomatic')}
                />
              </label>
            </div>
            <div className="md:col-span-2 border-t border-outline-variant/30 pt-6">
              <label className="flex items-center justify-between gap-4">
                <span className="block">
                  <span className="block font-headline text-body-md text-primary font-semibold">
                    {t('settings.desktopDownloadPromo')}
                  </span>
                  <span className="block font-body text-xs text-on-surface-variant">
                    {t('settings.desktopDownloadPromoHint')}
                  </span>
                </span>
                <Switch
                  checked={settings.desktop_app_download_enabled}
                  onCheckedChange={(checked) => setSettings({ ...settings, desktop_app_download_enabled: checked })}
                  disabled={!canWrite}
                  aria-label={t('settings.desktopDownloadPromo')}
                />
              </label>
            </div>
            <div className="md:col-span-2 border-t border-outline-variant/30 pt-6">
              <label className="flex items-center justify-between gap-4">
                <span className="block">
                  <span className="block font-headline text-body-md text-primary font-semibold">
                    {t('settings.browserPromo')}
                  </span>
                  <span className="block font-body text-xs text-on-surface-variant">
                    {t('settings.browserPromoHint')}
                  </span>
                </span>
                <Switch
                  checked={settings.browser_download_enabled}
                  onCheckedChange={(checked) => setSettings({ ...settings, browser_download_enabled: checked })}
                  disabled={!canWrite}
                  aria-label={t('settings.browserPromo')}
                />
              </label>
            </div>
            <div className="md:col-span-2 border-t border-outline-variant/30 pt-6">
              <label className="flex items-center justify-between gap-4">
                <span className="block">
                  <span className="block font-headline text-body-md text-primary font-semibold">
                    {t('settings.calendarEnabled')}
                  </span>
                  <span className="block font-body text-xs text-on-surface-variant">
                    {t('settings.calendarEnabledHint')}
                  </span>
                </span>
                <Switch
                  checked={settings.calendar_enabled}
                  onCheckedChange={(checked) => setSettings({ ...settings, calendar_enabled: checked })}
                  disabled={!canWrite}
                  aria-label={t('settings.calendarEnabled')}
                />
              </label>
            </div>
            <div className="md:col-span-2 border-t border-outline-variant/30 pt-6">
              <label className="flex items-center justify-between gap-4">
                <span className="block">
                  <span className="block font-headline text-body-md text-primary font-semibold">
                    {t('settings.notesEnabled')}
                  </span>
                  <span className="block font-body text-xs text-on-surface-variant">
                    {t('settings.notesEnabledHint')}
                  </span>
                </span>
                <Switch
                  checked={settings.notes_enabled}
                  onCheckedChange={(checked) => setSettings({ ...settings, notes_enabled: checked })}
                  disabled={!canWrite}
                  aria-label={t('settings.notesEnabled')}
                />
              </label>
            </div>
            <div className="md:col-span-2 border-t border-outline-variant/30 pt-6">
              <label className="flex items-center justify-between gap-4">
                <span className="block">
                  <span className="block font-headline text-body-md text-primary font-semibold">
                    {t('settings.docsEnabled')}
                  </span>
                  <span className="block font-body text-xs text-on-surface-variant">
                    {t('settings.docsEnabledHint')}
                  </span>
                </span>
                <Switch
                  checked={settings.docs_enabled}
                  onCheckedChange={(checked) => setSettings({ ...settings, docs_enabled: checked })}
                  disabled={!canWrite}
                  aria-label={t('settings.docsEnabled')}
                />
              </label>
            </div>
            <div className="md:col-span-2 border-t border-outline-variant/30 pt-6">
              <label className="flex items-center justify-between gap-4">
                <span className="block">
                  <span className="block font-headline text-body-md text-primary font-semibold">
                    {t('settings.vaultEnabled')}
                  </span>
                  <span className="block font-body text-xs text-on-surface-variant">
                    {t('settings.vaultEnabledHint')}
                  </span>
                </span>
                <Switch
                  checked={settings.vault_enabled}
                  onCheckedChange={(checked) => setSettings({ ...settings, vault_enabled: checked })}
                  disabled={!canWrite}
                  aria-label={t('settings.vaultEnabled')}
                />
              </label>
            </div>
            <div className="md:col-span-2 border-t border-outline-variant/30 pt-6">
              <label className="flex items-center justify-between gap-4">
                <span className="block">
                  <span className="block font-headline text-body-md text-primary font-semibold">
                    {t('settings.socialEnabled')}
                  </span>
                  <span className="block font-body text-xs text-on-surface-variant">
                    {t('settings.socialEnabledHint')}
                  </span>
                </span>
                <Switch
                  checked={settings.social_enabled}
                  onCheckedChange={(checked) => setSettings({ ...settings, social_enabled: checked })}
                  disabled={!canWrite}
                  aria-label={t('settings.socialEnabled')}
                />
              </label>
            </div>
            <div className="md:col-span-2 border-t border-outline-variant/30 pt-6">
              <label className="flex items-center justify-between gap-4">
                <span className="block">
                  <span className="block font-headline text-body-md text-primary font-semibold">
                    {t('settings.passesEnabled')}
                  </span>
                  <span className="block font-body text-xs text-on-surface-variant">
                    {t('settings.passesEnabledHint')}
                  </span>
                </span>
                <Switch
                  checked={settings.passes_enabled}
                  onCheckedChange={(checked) => setSettings({ ...settings, passes_enabled: checked })}
                  disabled={!canWrite}
                  aria-label={t('settings.passesEnabled')}
                />
              </label>
            </div>
            <div className="md:col-span-2 border-t border-outline-variant/30 pt-6">
              <label className="flex items-center justify-between gap-4">
                <span className="block">
                  <span className="block font-headline text-body-md text-primary font-semibold">
                    {t('settings.shopEnabled')}
                  </span>
                  <span className="block font-body text-xs text-on-surface-variant">
                    {t('settings.shopEnabledHint')}
                  </span>
                </span>
                <Switch
                  checked={settings.shop_enabled}
                  onCheckedChange={(checked) => setSettings({ ...settings, shop_enabled: checked })}
                  disabled={!canWrite}
                  aria-label={t('settings.shopEnabled')}
                />
              </label>
              <div className="mt-4">
                <label className="block font-label-md text-label-md text-on-surface-variant mb-1.5 uppercase tracking-wider">
                  {t('settings.externalShopUrl')}
                </label>
                <input
                  type="url"
                  value={settings.external_shop_url}
                  onChange={(e) => setSettings({ ...settings, external_shop_url: e.target.value })}
                  disabled={!canWrite}
                  placeholder="https://shop.example.com"
                  className="msm-input w-full max-w-xl"
                />
                <p className="msm-field-help">{t('settings.externalShopUrlHint')}</p>
              </div>
            </div>
            <div className="md:col-span-2 border-t border-outline-variant/30 pt-6">
              <label className="flex items-center justify-between gap-4">
                <span className="block">
                  <span className="block font-headline text-body-md text-primary font-semibold">
                    {t('settings.cloudflareEnabled')}
                  </span>
                  <span className="block font-body text-xs text-on-surface-variant">
                    {t('settings.cloudflareEnabledHint')}
                  </span>
                </span>
                <Switch
                  checked={settings.cloudflare_enabled}
                  onCheckedChange={(checked) => setSettings({ ...settings, cloudflare_enabled: checked })}
                  disabled={!canWrite}
                  aria-label={t('settings.cloudflareEnabled')}
                />
              </label>
            </div>
          </div>
        </div>

        <div className="msm-card p-6 space-y-5">
          <div>
            <h2 className="font-headline text-headline-sm text-primary">
              {t('settings.monitoring.title')}
            </h2>
            <p className="mt-1 text-xs text-on-surface-variant">
              {t('settings.monitoring.subtitle')}
            </p>
          </div>
          <div className="space-y-4">
            <label className="flex items-center justify-between gap-4">
              <span className="block">
                <span className="block font-headline text-body-md text-primary font-semibold">
                  {t('settings.monitoring.operatorEnabled')}
                </span>
                <span className="block font-body text-xs text-on-surface-variant">
                  {t('settings.monitoring.operatorEnabledHint')}
                </span>
              </span>
              <Switch
                checked={settings.monitoring_operator_enabled}
                onCheckedChange={(checked) => setSettings({ ...settings, monitoring_operator_enabled: checked })}
                disabled={!canWrite}
                aria-label={t('settings.monitoring.operatorEnabled')}
              />
            </label>
            <label className="flex items-center justify-between gap-4 border-t border-outline-variant/30 pt-4">
              <span className="block">
                <span className="block font-headline text-body-md text-primary font-semibold">
                  {t('settings.monitoring.customerEnabled')}
                </span>
                <span className="block font-body text-xs text-on-surface-variant">
                  {t('settings.monitoring.customerEnabledHint')}
                </span>
              </span>
              <Switch
                checked={settings.monitoring_customer_enabled}
                onCheckedChange={(checked) => setSettings({ ...settings, monitoring_customer_enabled: checked })}
                disabled={!canWrite}
                aria-label={t('settings.monitoring.customerEnabled')}
              />
            </label>
            <label className="flex items-center justify-between gap-4 border-t border-outline-variant/30 pt-4">
              <span className="block">
                <span className="block font-headline text-body-md text-primary font-semibold">
                  {t('settings.monitoring.maintenanceNotifications')}
                </span>
                <span className="block font-body text-xs text-on-surface-variant">
                  {t('settings.monitoring.maintenanceNotificationsHint')}
                </span>
              </span>
              <Switch
                checked={settings.monitoring_maintenance_notifications_enabled}
                onCheckedChange={(checked) => setSettings({ ...settings, monitoring_maintenance_notifications_enabled: checked })}
                disabled={!canWrite}
                aria-label={t('settings.monitoring.maintenanceNotifications')}
              />
            </label>
          </div>
          <div className="grid grid-cols-1 gap-4 border-t border-outline-variant/30 pt-5 md:grid-cols-2">
            <div className="md:col-span-2">
              <Input
                label={t('settings.monitoring.statusBaseDomain')}
                value={settings.monitoring_status_base_domain}
                onChange={(e) => setSettings({ ...settings, monitoring_status_base_domain: e.target.value })}
                disabled={!canWrite}
                maxLength={253}
                placeholder="msm.mauntingstudios.de"
              />
              <p className="msm-field-help">{t('settings.monitoring.statusBaseDomainHint')}</p>
            </div>
            <label className="flex items-center justify-between gap-4 md:col-span-2">
              <span>
                <span className="block text-sm font-medium text-on-surface">
                  {t('settings.monitoring.autoSubdomainEnabled')}
                </span>
                <span className="block text-xs text-on-surface-variant">
                  {t('settings.monitoring.autoSubdomainEnabledHint')}
                </span>
              </span>
              <Switch
                checked={settings.monitoring_status_auto_subdomain_enabled}
                onCheckedChange={(checked) =>
                  setSettings({ ...settings, monitoring_status_auto_subdomain_enabled: checked })
                }
                disabled={!canWrite}
                aria-label={t('settings.monitoring.autoSubdomainEnabled')}
              />
            </label>
            <div className="md:col-span-2">
              <p className="font-headline text-body-md font-semibold text-primary">
                {t('settings.monitoring.retentionTitle')}
              </p>
            </div>
            <Input
              label={t('settings.monitoring.probeRetention')}
              type="number"
              min={1}
              max={3650}
              value={String(settings.monitoring_probe_retention_days)}
              onChange={(e) => setSettings({ ...settings, monitoring_probe_retention_days: Number.parseInt(e.target.value || '0', 10) || 0 })}
              disabled={!canWrite}
            />
            <Input
              label={t('settings.monitoring.hourlyRetention')}
              type="number"
              min={1}
              max={3650}
              value={String(settings.monitoring_hourly_retention_days)}
              onChange={(e) => setSettings({ ...settings, monitoring_hourly_retention_days: Number.parseInt(e.target.value || '0', 10) || 0 })}
              disabled={!canWrite}
            />
            <Input
              label={t('settings.monitoring.dailyRetention')}
              type="number"
              min={1}
              max={3650}
              value={String(settings.monitoring_daily_retention_days)}
              onChange={(e) => setSettings({ ...settings, monitoring_daily_retention_days: Number.parseInt(e.target.value || '0', 10) || 0 })}
              disabled={!canWrite}
            />
            <div className="md:col-span-2 border-t border-outline-variant/30 pt-5">
              <p className="font-headline text-body-md font-semibold text-primary">
                {t('settings.monitoring.alertTitle')}
              </p>
            </div>
            <Input
              label={t('settings.monitoring.failureThreshold')}
              type="number"
              min={1}
              max={100}
              value={String(settings.monitoring_alert_failure_threshold)}
              onChange={(e) => setSettings({ ...settings, monitoring_alert_failure_threshold: Number.parseInt(e.target.value || '0', 10) || 0 })}
              disabled={!canWrite}
            />
            <Input
              label={t('settings.monitoring.recoveryThreshold')}
              type="number"
              min={1}
              max={100}
              value={String(settings.monitoring_alert_recovery_threshold)}
              onChange={(e) => setSettings({ ...settings, monitoring_alert_recovery_threshold: Number.parseInt(e.target.value || '0', 10) || 0 })}
              disabled={!canWrite}
            />
            <Input
              label={t('settings.monitoring.cooldownSeconds')}
              type="number"
              min={0}
              max={86400}
              value={String(settings.monitoring_alert_cooldown_seconds)}
              onChange={(e) => setSettings({ ...settings, monitoring_alert_cooldown_seconds: Number.parseInt(e.target.value || '0', 10) || 0 })}
              disabled={!canWrite}
            />
          </div>
        </div>
        <BrandingSettings
          settings={settings}
          canWrite={canWrite}
          onChange={(patch) => setSettings((prev) => ({ ...prev, ...patch }))}
        />

        <SeasonalSettings
          settings={settings}
          onChange={(patch) => setSettings((vorher) => ({ ...vorher, ...patch }))}
        />

        {canWrite && (
          <div className="flex justify-end">
            <Button type="submit" disabled={saving}>
              {saving ? (
                <Spinner />
              ) : (
                <Save className="w-4 h-4" />
              )}
              {t('common.save')}
            </Button>
          </div>
        )}
      </fieldset>
    </form>
  )
}

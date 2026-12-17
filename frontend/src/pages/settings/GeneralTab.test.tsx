import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi, beforeEach } from 'vitest'
import { GeneralTab } from './GeneralTab'
import { api } from '@/api/client'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { EMPTY_PANEL_SETTINGS } from './types'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { DEFAULT_SEASONAL_SETTINGS } from '@/season/typen'
import i18n from '@/i18n'

vi.mock('@/api/client', () => ({
  api: vi.fn(),
}))

describe('GeneralTab', () => {
  beforeEach(() => {
    i18n.changeLanguage('de')
    usePermissionsStore.setState({
      isLoading: false,
      me: {
        is_owner: true,
        global_keys: ['panel.settings.write'],
        server_keys: {},
      } as any,
    })
    vi.mocked(api).mockReset()
    vi.mocked(api).mockResolvedValue({
      ...EMPTY_PANEL_SETTINGS,
      panel_url: 'https://panel.example',
      updates_automatic: false,
    })
    usePublicSettingsStore.setState({
      ...DEFAULT_PUBLIC_SETTINGS,
      seasonal: DEFAULT_SEASONAL_SETTINGS,
      isLoading: false,
      error: null,
    })
  })

  it('speichert die automatischen Updates, nachdem der Schalter umgelegt wurde', async () => {
    render(<GeneralTab />)

    const schalter = await screen.findByRole('switch', { name: 'Automatische Updates' })
    expect(schalter).toHaveAttribute('aria-checked', 'false')

    fireEvent.click(schalter)
    expect(schalter).toHaveAttribute('aria-checked', 'true')

    fireEvent.click(screen.getByRole('button', { name: /Speichern/i }))

    await waitFor(() => {
      const aufrufe = vi.mocked(api).mock.calls
      const letzterAufruf = aufrufe[aufrufe.length - 1]
      expect(letzterAufruf[0]).toBe('/settings')
      expect(letzterAufruf[1]?.method).toBe('POST')
      expect(JSON.parse(String(letzterAufruf[1]?.body)).updates_automatic).toBe(true)
    })
  })

  /**
   * Der Schalter fuer den Social-Hub war da, schaltete, meldete "Gespeichert" -- und sein Wert
   * stand nie im POST-Body. Auffallen konnte das nicht: Der einzige Test prueffte genau einen
   * Schluessel. Diese Liste waechst mit jedem neuen Schalter mit, und ein vergessener Eintrag
   * faellt sofort auf, statt erst dem Nutzer.
   */
  it('schickt jeden Schalter dieses Tabs auch wirklich mit', async () => {
    const erwarteteSchluessel = [
      'updates_automatic',
      'desktop_app_download_enabled',
      'browser_download_enabled',
      'story_fable_download_enabled',
      'calendar_enabled',
      'notes_enabled',
      'vault_enabled',
      'social_enabled',
      'passes_enabled',
      'monitoring_operator_enabled',
      'monitoring_customer_enabled',
      'monitoring_status_base_domain',
      'monitoring_status_auto_subdomain_enabled',
      'monitoring_probe_retention_days',
      'monitoring_hourly_retention_days',
      'monitoring_daily_retention_days',
      'monitoring_alert_failure_threshold',
      'monitoring_alert_recovery_threshold',
      'monitoring_alert_cooldown_seconds',
      'monitoring_maintenance_notifications_enabled',
      'cloudflare_enabled',
      'seasonal_enabled',
      'season_birthday_mode',
      'season_birthday_start',
      'season_birthday_end',
      'season_halloween_mode',
      'season_halloween_start',
      'season_halloween_end',
      'season_christmas_mode',
      'season_christmas_start',
      'season_christmas_end',
    ]

    render(<GeneralTab />)
    await screen.findByRole('switch', { name: 'Automatische Updates' })

    fireEvent.click(screen.getByRole('button', { name: /Speichern/i }))

    await waitFor(() => {
      const aufrufe = vi.mocked(api).mock.calls
      const letzterAufruf = aufrufe[aufrufe.length - 1]
      expect(letzterAufruf[0]).toBe('/settings')
      const body = JSON.parse(String(letzterAufruf[1]?.body))
      for (const schluessel of erwarteteSchluessel) {
        expect(body, `${schluessel} fehlt im POST-Body`).toHaveProperty(schluessel)
      }
    })
  })

  it('speichert den Saison-Hauptschalter und die Zeitfenster', async () => {
    render(<GeneralTab />)

    const schalter = await screen.findByRole('switch', { name: 'Saisonale Effekte' })
    expect(schalter).toHaveAttribute('aria-checked', 'true')

    fireEvent.click(schalter)
    fireEvent.click(screen.getByRole('button', { name: /Speichern/i }))

    await waitFor(() => {
      const aufrufe = vi.mocked(api).mock.calls
      const body = JSON.parse(String(aufrufe[aufrufe.length - 1][1]?.body))
      expect(body.seasonal_enabled).toBe(false)
      expect(body.season_birthday_start).toBe('05-18T00:00')
      expect(body.season_birthday_end).toBe('05-22T23:59')
      expect(body.season_halloween_mode).toBe('auto')
      expect(body.season_halloween_start).toBe('10-24T00:00')
      expect(body.season_halloween_end).toBe('11-01T06:00')
      expect(body.season_christmas_start).toBe('12-01T00:00')
      expect(body.season_christmas_end).toBe('01-06T23:59')
    })
  })

  it('übernimmt den Saison-Schalter sofort in den öffentlichen Store', async () => {
    render(<GeneralTab />)

    const schalter = await screen.findByRole('switch', { name: 'Saisonale Effekte' })
    fireEvent.click(schalter)

    await waitFor(() => {
      expect(usePublicSettingsStore.getState().seasonal.enabled).toBe(false)
    })
  })

  it('speichert den umgelegten Social-Schalter', async () => {
    render(<GeneralTab />)

    const schalter = await screen.findByRole('switch', { name: 'Social-, Freundes- & E2EE-Chat-Hub' })
    const vorher = schalter.getAttribute('aria-checked')

    fireEvent.click(schalter)
    fireEvent.click(screen.getByRole('button', { name: /Speichern/i }))

    await waitFor(() => {
      const aufrufe = vi.mocked(api).mock.calls
      const body = JSON.parse(String(aufrufe[aufrufe.length - 1][1]?.body))
      expect(body.social_enabled).toBe(vorher !== 'true')
    })
  })

  it('speichert den umgelegten Pass-Modul-Schalter', async () => {
    render(<GeneralTab />)

    const schalter = await screen.findByRole('switch', { name: i18n.t('settings.passesEnabled') })
    expect(schalter).toHaveAttribute('aria-checked', 'true')

    fireEvent.click(schalter)
    fireEvent.click(screen.getByRole('button', { name: /Speichern/i }))

    await waitFor(() => {
      const aufrufe = vi.mocked(api).mock.calls
      const body = JSON.parse(String(aufrufe[aufrufe.length - 1][1]?.body))
      expect(body.passes_enabled).toBe(false)
    })
  })

  it('speichert den Kunden-Monitoring-Schalter und aktualisiert den öffentlichen Store', async () => {
    vi.mocked(api).mockImplementation(async (path) => {
      if (path === '/settings/public') {
        return {
          monitoring_customer_enabled: false,
          monitoring_operator_enabled: true,
        } as never
      }
      return {
        ...EMPTY_PANEL_SETTINGS,
        panel_url: 'https://panel.example',
        updates_automatic: false,
      } as never
    })
    render(<GeneralTab />)

    const schalter = await screen.findByRole('switch', { name: 'Kunden-Monitoring' })
    expect(schalter).toHaveAttribute('aria-checked', 'true')

    fireEvent.click(schalter)
    expect(schalter).toHaveAttribute('aria-checked', 'false')

    fireEvent.click(screen.getByRole('button', { name: /Speichern/i }))

    await waitFor(() => {
      const post = vi
        .mocked(api)
        .mock.calls.find(
          ([path, options]) => path === '/settings' && options?.method === 'POST',
        )
      expect(post).toBeDefined()
      const body = JSON.parse(String(post?.[1]?.body))
      expect(body.monitoring_customer_enabled).toBe(false)
      expect(body.monitoring_operator_enabled).toBe(true)
      expect(usePublicSettingsStore.getState().monitoring_customer_enabled).toBe(false)
    })
  })

  it('erlaubt einen Alarm-Cooldown von 0 Sekunden', async () => {
    vi.mocked(api).mockResolvedValue({
      ...EMPTY_PANEL_SETTINGS,
      panel_url: 'https://panel.example',
      updates_automatic: false,
      monitoring_alert_cooldown_seconds: 300,
    })
    render(<GeneralTab />)

    const cooldown = await screen.findByLabelText(i18n.t('settings.monitoring.cooldownSeconds'))
    expect(cooldown).toHaveAttribute('min', '0')
    fireEvent.change(cooldown, { target: { value: '0' } })
    fireEvent.click(screen.getByRole('button', { name: /Speichern/i }))

    await waitFor(() => {
      const post = vi
        .mocked(api)
        .mock.calls.find(
          ([path, options]) => path === '/settings' && options?.method === 'POST',
        )
      expect(JSON.parse(String(post?.[1]?.body)).monitoring_alert_cooldown_seconds).toBe(0)
    })
  })

  it('sperrt den Schalter ohne das Recht panel.settings.write', async () => {
    usePermissionsStore.setState({
      isLoading: false,
      me: { is_owner: false, global_keys: [], server_keys: {} } as any,
    })

    render(<GeneralTab />)

    const schalter = await screen.findByRole('switch', { name: 'Automatische Updates' })
    expect(schalter).toBeDisabled()
    expect(screen.queryByRole('button', { name: /Speichern/i })).toBeNull()
  })
})

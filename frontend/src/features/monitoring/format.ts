import type { TFunction } from 'i18next'
import type { MonitoringAlertChannel } from '@/api/monitoring'

/** Anzeigename eines Alarmkanals (Bezeichnung, Adresse oder Kanaltyp). */
export function alertChannelName(channel: MonitoringAlertChannel, t: TFunction): string {
  if (channel.label) return channel.label
  if (channel.channel_type === 'email' && channel.email_address) return channel.email_address
  return channel.channel_type === 'email'
    ? t('monitoring.alerts.typeEmail')
    : t('monitoring.alerts.typeDiscord')
}

/** Intervall in Sekunden als lesbare Dauer (z. B. „300 s“ oder „5 Min.“). */
export function formatInterval(seconds: number, t: TFunction): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return '—'
  if (seconds < 60) return t('monitoring.period.seconds', { count: seconds })
  const minutes = Math.floor(seconds / 60)
  if (seconds % 60 === 0) return t('monitoring.period.minutes', { count: minutes })
  return `${minutes}:${String(seconds % 60).padStart(2, '0')} min`
}

/** Anzahl Tage als lesbare Dauer. */
export function formatDays(days: number, t: TFunction): string {
  return t('monitoring.period.days', { count: days })
}

/** Anzahl oder „Unbegrenzt“ bei `null`. */
export function formatLimit(value: number | null | undefined, t: TFunction): string {
  if (value == null) return t('common.unlimited')
  return String(value)
}

/** Optionale Ganzzahl aus einem Formularfeld; leer oder ungültig ergibt `null`. */
export function parseOptionalInt(value: string): number | null {
  const trimmed = value.trim()
  if (!trimmed) return null
  const parsed = Number.parseInt(trimmed, 10)
  return Number.isFinite(parsed) ? parsed : null
}

/** Fehlercode einer Alarmzustellung als lesbaren Text; Unbekanntes bleibt stehen. */
export function deliveryErrorLabel(error: string, t: TFunction): string {
  return t(`monitoring.deliveries.errorCodes.${error}`, { defaultValue: error })
}

/** Absolute Adresse für Statusseiten-Links aus relativen API-Pfaden. */
export function statusUrl(pathOrUrl: string, apiOrigin: string): string {
  if (/^https?:\/\//i.test(pathOrUrl)) return pathOrUrl
  const origin = (apiOrigin || (typeof window !== 'undefined' ? window.location.origin : '')).replace(/\/+$/, '')
  return `${origin}${pathOrUrl.startsWith('/') ? pathOrUrl : `/${pathOrUrl}`}`
}

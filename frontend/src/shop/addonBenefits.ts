import type { TFunction } from 'i18next'
import type { AiPeriod, ShopAddonCategory, ShopRoleBenefits } from '@/api/shop'

export interface AddonBenefitSource {
  category?: ShopAddonCategory
  extra_ai_tokens?: number | null
  extra_slots?: number | null
  extra_backups?: number | null
  extra_storage_mb?: number | null
  extra_vault_mb?: number | null
  extra_monitored_servers?: number | null
  extra_monitoring_endpoints?: number | null
  ai_period?: AiPeriod
  grants_role?: boolean
  role_benefits?: ShopRoleBenefits | null
}

export function formatVaultBytes(bytes: number, sprache: 'de' | 'en' = 'de'): string {
  const gib = bytes / (1024 * 1024 * 1024)
  if (gib >= 1) {
    return `${gib.toLocaleString(sprache === 'de' ? 'de-DE' : 'en-US', {
      maximumFractionDigits: 1,
    })} GB`
  }
  const mib = Math.max(1, Math.round(bytes / (1024 * 1024)))
  return `${mib.toLocaleString(sprache === 'de' ? 'de-DE' : 'en-US')} MB`
}

/**
 * Die eine GB-Regel des Shops: ganze GB, abgerundet.
 *
 * Der Server speichert ganze GB (`disk_limit_gb`) und rechnet MB // 1024.
 * Karte, Kaufmaske, Abo-Zeile und Server zeigen darum dieselbe Zahl; aus
 * 1536 MB werden 1 GB, nicht 2 und nicht 1,5.
 */
export function ganzeGB(mb: number | null | undefined): number {
  const wert = Number(mb ?? 0)
  if (!Number.isFinite(wert) || wert <= 0) return 0
  return Math.floor(wert / 1024)
}

/** MB in eine kurze GB-Angabe umrechnen, z. B. 2048 -> "2 GB". */
export function mbInGb(mb: number, sprache: 'de' | 'en' = 'de'): string {
  return `${ganzeGB(mb).toLocaleString(sprache === 'de' ? 'de-DE' : 'en-US')} GB`
}

export interface AddonPreviewSource {
  scope?: 'account' | 'server'
  unit?: 'tokens' | 'mb' | 'count'
  period?: string | null
  current?: number
  after?: number
  unlimited?: boolean
}

export function formatAddonBenefits(
  addon: AddonBenefitSource,
  t: TFunction,
  sprache: 'de' | 'en' = 'de',
  preview?: AddonPreviewSource | null,
): string[] {
  const locale = sprache === 'de' ? 'de-DE' : 'en-US'
  const zeilen: string[] = []
  const rb = addon.role_benefits

  if (rb) {
    if (rb.vault_quota_bytes && rb.vault_quota_bytes > 0) {
      zeilen.push(
        t('shop.addons.tresorSpeicher', {
          speicher: formatVaultBytes(rb.vault_quota_bytes, sprache),
        }),
      )
    }
    if (rb.ai_monthly_tokens && rb.ai_monthly_tokens > 0) {
      zeilen.push(
        t('shop.addons.kiMonat', {
          wert: rb.ai_monthly_tokens.toLocaleString(locale),
        }),
      )
    } else if (rb.ai_weekly_tokens && rb.ai_weekly_tokens > 0) {
      zeilen.push(
        t('shop.addons.kiWoche', {
          wert: rb.ai_weekly_tokens.toLocaleString(locale),
        }),
      )
    } else if (rb.ai_daily_tokens && rb.ai_daily_tokens > 0) {
      zeilen.push(
        t('shop.addons.kiTag', {
          wert: rb.ai_daily_tokens.toLocaleString(locale),
        }),
      )
    }
    if (rb.ai_realtime_minutes && rb.ai_realtime_minutes > 0) {
      zeilen.push(
        t('shop.addons.kiSprache', {
          count: rb.ai_realtime_minutes,
        }),
      )
    }
    if (rb.ai_model_count > 0) {
      zeilen.push(
        t('shop.addons.kiModelle', {
          count: rb.ai_model_count,
        }),
      )
    }
  }

  if (addon.extra_ai_tokens) {
    zeilen.push(
      t(addon.ai_period === 'day' ? 'shop.addons.kiTag' : 'shop.addons.aiTokens', {
        wert: addon.extra_ai_tokens.toLocaleString(locale),
      }),
    )
  }
  if (addon.extra_slots) {
    zeilen.push(t('shop.addons.extraSlots', { count: addon.extra_slots }))
  }
  if (addon.extra_backups) {
    zeilen.push(t('shop.addons.extraBackups', { count: addon.extra_backups }))
  }
  const platteGb = ganzeGB(addon.extra_storage_mb)
  if (platteGb > 0) {
    zeilen.push(t('shop.addons.extraStorage', { gb: platteGb }))
  }
  const tresorGb = ganzeGB(addon.extra_vault_mb)
  if (tresorGb > 0) {
    zeilen.push(t('shop.addons.extraVault', { gb: tresorGb }))
  }
  if (addon.extra_monitored_servers) {
    zeilen.push(
      t('shop.addons.extraMonitoredServers', { count: addon.extra_monitored_servers }),
    )
  }
  if (addon.extra_monitoring_endpoints) {
    zeilen.push(
      t('shop.addons.extraMonitoringEndpoints', {
        count: addon.extra_monitoring_endpoints,
      }),
    )
  }
  if (addon.grants_role || rb) {
    zeilen.push(t('shop.addons.grantsRole'))
  }
  const gesamt = gesamtZeile(preview, t, sprache)
  if (gesamt) {
    zeilen.push(gesamt)
  }

  return zeilen
}

/** \u201eDein Kontingent steigt von X auf Y\u201c bzw. \u201eDieser Server hat danach Y\u201c. */
function gesamtZeile(
  preview: AddonPreviewSource | null | undefined,
  t: TFunction,
  sprache: 'de' | 'en',
): string | null {
  if (!preview) return null
  if (preview.unlimited) return t('shop.addons.gesamtUnbegrenzt')

  const zahl = (wert: number) =>
    preview.unit === 'mb'
      ? mbInGb(wert, sprache)
      : wert.toLocaleString(sprache === 'de' ? 'de-DE' : 'en-US')
  const zeitraum =
    preview.period === 'day'
      ? ` ${t('shop.addons.gesamtProTag')}`
      : preview.period === 'month'
        ? ` ${t('shop.addons.gesamtProMonat')}`
        : ''

  if (preview.scope === 'server') {
    return t('shop.addons.gesamtServer', { danach: `${zahl(preview.after ?? 0)}${zeitraum}` })
  }
  return t('shop.addons.gesamtSteigt', {
    jetzt: `${zahl(preview.current ?? 0)}${zeitraum}`,
    danach: `${zahl(preview.after ?? 0)}${zeitraum}`,
  })
}

export function formatPassCurrency(cents: number, currency: string, locale: string): string {
  const amount = (Number.isFinite(cents) ? cents : 0) / 100
  const code = (currency || 'EUR').toUpperCase()
  try {
    return new Intl.NumberFormat(locale, {
      style: 'currency',
      currency: code,
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(amount)
  } catch {
    return `${amount.toFixed(2)} ${code}`
  }
}

export function formatPassTokens(
  value: number | null | undefined,
  unlimitedLabel: string,
  locale = 'de-DE',
): string {
  if (value === null || value === undefined) return unlimitedLabel
  if (value >= 1_000_000) {
    return new Intl.NumberFormat(locale, {
      notation: 'compact',
      maximumFractionDigits: 1,
    }).format(value)
  }
  if (value >= 1_000) {
    return `${Math.round(value / 1_000)}k`
  }
  return String(value)
}

export function formatPassStorageMb(
  mb: number | null | undefined,
  unlimitedLabel: string,
  disabledLabel?: string,
): string {
  if (mb === null || mb === undefined) return unlimitedLabel
  if (mb <= 0) return disabledLabel ?? '0 MB'
  if (mb >= 1024) {
    const gb = mb / 1024
    return `${Number.isInteger(gb) ? gb : gb.toFixed(1)} GB`
  }
  return `${mb} MB`
}

export function formatPassBytes(bytes: number): string {
  if (bytes >= 1024 * 1024 * 1024) {
    return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`
  }
  return `${Math.round(bytes / (1024 * 1024))} MB`
}

export function isSelfGiftTarget(targetUsername: string, currentUsername?: string | null): boolean {
  const target = targetUsername.trim().toLowerCase()
  const self = (currentUsername || '').trim().toLowerCase()
  return Boolean(target && self && target === self)
}

export function isSafeCheckoutRedirectUrl(url: string | null | undefined): url is string {
  if (!url) return false
  try {
    const parsed = new URL(url)
    return parsed.protocol === 'https:' || parsed.protocol === 'http:'
  } catch {
    return false
  }
}

import { describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import { formatAddonBenefits, mbInGb } from './addonBenefits'

const t = i18n.t.bind(i18n)

describe('formatAddonBenefits', () => {
  it('nennt Platte und Tresor getrennt in GB', () => {
    const zeilen = formatAddonBenefits(
      { category: 'disk', extra_storage_mb: 2048, extra_vault_mb: 512 },
      t,
      'de',
    )

    expect(zeilen).toContain('+2 GB Speicher inklusive')
    expect(zeilen).toContain('+1 GB Tresor inklusive')
  })

  it('zeigt KI-Tokens pro Tag, wenn der Zeitraum Tag ist', () => {
    const zeilen = formatAddonBenefits(
      { category: 'ai_quota', extra_ai_tokens: 5000, ai_period: 'day' },
      t,
      'de',
    )

    expect(zeilen).toContain('5.000 KI-Tokens am Tag')
  })

  it('zeigt KI-Tokens pro Monat als Standard', () => {
    const zeilen = formatAddonBenefits(
      { category: 'ai_quota', extra_ai_tokens: 5000 },
      t,
      'de',
    )

    expect(zeilen).toContain('5.000 KI-Tokens im Monat')
  })

  it('rechnet MB in GB um', () => {
    expect(mbInGb(2048, 'de')).toBe('2 GB')
    expect(mbInGb(1536, 'de')).toBe('1,5 GB')
  })
})

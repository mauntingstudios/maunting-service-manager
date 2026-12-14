import { describe, expect, it } from 'vitest'
import type { TFunction } from 'i18next'
import { formatAddonBenefits } from './addonBenefits'

const TEXTE: Record<string, string> = {
  'shop.addons.gesamtSteigt': 'Dein Kontingent steigt von {{jetzt}} auf {{danach}}.',
  'shop.addons.gesamtServer': 'Dieser Server hat danach {{danach}}.',
  'shop.addons.gesamtUnbegrenzt': 'Dein Kontingent ist danach unbegrenzt.',
  'shop.addons.gesamtProTag': 'pro Tag',
  'shop.addons.gesamtProMonat': 'pro Monat',
  'shop.addons.extraStorage': '{{gb}} GB Platte extra',
  'shop.addons.aiTokens': '{{wert}} Token',
}

const t = ((key: string, opts?: Record<string, unknown>) => {
  const vorlage = TEXTE[key] ?? key
  if (!opts) return vorlage
  return Object.entries(opts).reduce(
    (text, [name, wert]) => text.replace(`{{${name}}}`, String(wert)),
    vorlage,
  )
}) as unknown as TFunction

describe('formatAddonBenefits mit Gesamtmenge', () => {
  it('zeigt kontoweit den Vergleich vorher und nachher', () => {
    const zeilen = formatAddonBenefits(
      { category: 'ai_quota', extra_ai_tokens: 1000, ai_period: 'month' },
      t,
      'de',
      { scope: 'account', unit: 'tokens', period: 'month', current: 4000, after: 5000 },
    )

    expect(zeilen).toContain('Dein Kontingent steigt von 4.000 pro Monat auf 5.000 pro Monat.')
  })

  it('zeigt servergebunden nur den Stand danach', () => {
    const zeilen = formatAddonBenefits(
      { category: 'disk', extra_storage_mb: 1024 },
      t,
      'de',
      { scope: 'server', unit: 'mb', current: 20480, after: 21504 },
    )

    expect(zeilen).toContain('Dieser Server hat danach 21 GB.')
    expect(zeilen.some((zeile) => zeile.includes('steigt'))).toBe(false)
  })

  it('nutzt bei unbegrenzt den vorhandenen Satz ohne Zahlen', () => {
    const zeilen = formatAddonBenefits(
      { category: 'ai_quota', extra_ai_tokens: 1000, ai_period: 'day' },
      t,
      'de',
      { scope: 'account', unit: 'tokens', period: 'day', unlimited: true },
    )

    expect(zeilen).toContain('Dein Kontingent ist danach unbegrenzt.')
    expect(zeilen.join(' ')).not.toContain('0')
  })

  it('lässt die Zeile ohne Vorschau weg', () => {
    const ohne = formatAddonBenefits({ category: 'disk', extra_storage_mb: 1024 }, t, 'de')
    const mit = formatAddonBenefits({ category: 'disk', extra_storage_mb: 1024 }, t, 'de', null)

    expect(ohne).toEqual(mit)
    expect(ohne).toEqual(['1 GB Platte extra'])
  })
})

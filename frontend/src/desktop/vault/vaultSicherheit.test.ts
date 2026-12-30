import { describe, expect, it } from 'vitest'
import { analysierePasswortSicherheit, zaehleSicherheitsRisiken } from './vaultSicherheit'
import { ordnerAnzahlFuerBereich, ordnerFuerBereich } from './vaultKennzahlen'
import type { VaultItem } from './vaultEintrag'

function eintrag(partial: Partial<VaultItem> & { id: string; service: string }): VaultItem {
  return {
    username: 'user@example.com',
    password: '',
    createdAt: 1,
    updatedAt: 1,
    revision: 1,
    ...partial,
  }
}

describe('vaultSicherheit', () => {
  it('erkennt schwache und mehrfach verwendete Passwörter ohne Klartext-Leak', () => {
    const items = [
      eintrag({ id: '1', service: 'Alpha', password: '123456' }),
      eintrag({ id: '2', service: 'Beta', password: '123456' }),
      eintrag({ id: '3', service: 'Gamma', password: 'S3cure!VeryLongPassword#2026' }),
      eintrag({ id: '4', service: 'Delta', category: 'secure_note', password: '123' }),
    ]

    const analyse = analysierePasswortSicherheit(items)
    expect(analyse.schwach.map((x) => x.item.id)).toEqual(['1', '2'])
    expect(analyse.mehrfach).toHaveLength(1)
    expect(analyse.mehrfach[0].anzahl).toBe(2)
    expect(analyse.mehrfach[0].id).not.toContain('123456')

    // Eindeutige Risiko-Zählung über Leck + schwach + mehrfach
    expect(zaehleSicherheitsRisiken(analyse, { '3': 5 })).toBe(3)
  })
})

describe('ordnerFuerBereich', () => {
  it('trennt Passwort-Ordner strikt von Datei- und Bilder-Ordnern', () => {
    const items = [
      eintrag({ id: 'ord-bilder', service: 'Bilder', category: 'ordner' }),
      eintrag({ id: 'ord-ki', service: 'KI-Anhänge', category: 'ordner' }),
      eintrag({ id: 'ord-arbeit', service: 'Arbeit', category: 'ordner' }),
      eintrag({ id: 'ord-neu', service: 'Spiele', category: 'ordner', extra: { bereich: 'passwoerter' } }),
      eintrag({
        id: 'datei-1',
        service: 'urlaub.jpg',
        category: 'datei',
        ordner: 'ord-bilder',
        datei: {
          typ: 'image/jpeg',
          original: { id: 'b1', echt: 100, verpackt: 120, teile: 1 },
        },
      }),
      eintrag({ id: 'login-1', service: 'GitHub', category: 'login', ordner: 'ord-arbeit', password: 'abc' }),
    ]

    const pwOrdner = ordnerFuerBereich(items, 'passwoerter')
    expect(pwOrdner.map((o) => o.service)).toEqual(['Arbeit', 'Spiele'])
    expect(ordnerAnzahlFuerBereich(items, 'ord-arbeit', 'passwoerter')).toBe(1)
    expect(ordnerAnzahlFuerBereich(items, 'ord-neu', 'passwoerter')).toBe(0)

    const dateiOrdner = ordnerFuerBereich(items, 'dateien')
    expect(dateiOrdner.map((o) => o.service)).toEqual(['Arbeit', 'Bilder', 'KI-Anhänge'])
  })
})

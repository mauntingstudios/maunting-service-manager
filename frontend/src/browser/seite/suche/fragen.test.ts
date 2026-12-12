import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'

import { bereinigeVorschlaege, kombiniereDynamischeVorschlaege } from './fragen'

describe('Dynamische Vorschläge ohne Wortlisten', () => {
  it('dedupliziert case-insensitiv, entfernt reine Leerzeilen und schließt den Ausgangsbegriff aus', () => {
    expect(
      bereinigeVorschlaege('GTA 6', [
        'gta 6',
        '  GTA 6 Trailer 2  ',
        'gta 6 trailer 2',
        '',
        'GTA 6 Plattformen',
      ]),
    ).toEqual(['GTA 6 Trailer 2', 'GTA 6 Plattformen'])
  })

  it('bevorzugt kontextbezogene KI-Vorschläge und fällt ohne sie auf echte Suchvorschläge zurück', () => {
    expect(
      kombiniereDynamischeVorschlaege(
        'Kopfhörer',
        ['Welches Budget ist sinnvoll?', 'Over-Ear vs. In-Ear'],
        ['kopfhörer test', 'kopfhörer bluetooth'],
      ),
    ).toEqual(['Welches Budget ist sinnvoll?', 'Over-Ear vs. In-Ear'])

    expect(
      kombiniereDynamischeVorschlaege('Kopfhörer', [], ['kopfhörer test', 'kopfhörer bluetooth']),
    ).toEqual(['kopfhörer test', 'kopfhörer bluetooth'])
  })

  it('Architektur-Guard: enthält keine hartkodierte STOPPWOERTER-Liste mehr', () => {
    const quelle = fs.readFileSync(path.resolve(__dirname, 'fragen.ts'), 'utf-8')
    expect(quelle).not.toContain('STOPPWOERTER')
  })
})
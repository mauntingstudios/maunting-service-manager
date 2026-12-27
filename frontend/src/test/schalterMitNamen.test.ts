// @vitest-environment node
import { describe, expect, it } from 'vitest'

import { jsxTags, ohneStrings, zeile } from './jsxTags'

/**
 * `Switch` ist ein `<button role="switch">` ohne eigenen Text. Steht sein Name
 * nur daneben in einem `<span>`, liest ein Screenreader „Schalter, aus“ und
 * sonst nichts. Jeder Schalter nennt seinen Namen per `aria-labelledby` auf
 * den sichtbaren Text oder per `aria-label`, oder er steckt in einem `<label>`
 * bzw. trägt eine `id`, auf die ein `<label htmlFor>` zeigt.
 */
const quellen = import.meta.glob(
  ['/src/**/*.tsx', '!/src/**/*.test.tsx', '/packages/maunting-ui/src/**/*.tsx', '!/packages/maunting-ui/src/**/*.test.tsx'],
  {
    query: '?raw',
    import: 'default',
    eager: true,
  },
) as Record<string, string>

const NAMEN = /(^|\s)(aria-label|aria-labelledby)\s*=/
const SPREAD = /(^|\s)\{\s*\.\.\./

/** Bereiche `<label> ... </label>`; ein Schalter darin ist ueber den Text benannt. */
function labelBereiche(text: string): Array<[number, number]> {
  const bereiche: Array<[number, number]> = []
  let i = text.indexOf('<label')
  while (i >= 0) {
    const ende = text.indexOf('</label>', i)
    if (ende < 0) break
    bereiche.push([i, ende])
    i = text.indexOf('<label', ende)
  }
  return bereiche
}

function schalterOhneNamen(pfad: string, text: string): string[] {
  const rein = ohneStrings(text)
  const bereiche = labelBereiche(rein)
  return jsxTags(rein)
    .filter((tag) => tag.name === 'Switch')
    .filter((tag) => !NAMEN.test(tag.attrs) && !SPREAD.test(tag.attrs))
    .filter((tag) => !bereiche.some(([von, bis]) => tag.start > von && tag.start < bis))
    .map((tag) => `${pfad}:${zeile(rein, tag.start)}`)
}

describe('Schalter mit Namen', () => {
  it('jeder Switch nennt seinen Namen', () => {
    // Bis 03.10.2026 lasen Screenreader an vielen Schaltern nur „Schalter, aus“.
    const stellen = Object.entries(quellen).flatMap(([pfad, text]) => schalterOhneNamen(pfad, text))
    expect(stellen).toEqual([])
  }, 30_000)

  it('erkennt Schalter ohne Namen und lässt benannte stehen', () => {
    const probe = `<>
      <span>Fensterwechsel</span><Switch checked={a} />
      <Switch checked={a} aria-labelledby="x" />
      <Switch checked={a} aria-label={t('y')} />
      <label><Switch checked={a} /> Text</label>
      <Switch checked={a} {...rest} />
    </>`
    expect(schalterOhneNamen('probe.tsx', probe)).toEqual(['probe.tsx:2'])
  })
})

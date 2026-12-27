// @vitest-environment node
import { describe, expect, it } from 'vitest'

import { jsxTags, ohneStrings, zeile } from './jsxTags'

/**
 * Ein `title` an einem HTML-Element zeichnet das Betriebssystem: in seinem
 * eigenen Stil, erst nach einer Sekunde, am Finger nie (AGENTS.md Punkt 4).
 * Namen und Hinweise gehen über `aria-label` und `Kurzinfo`.
 *
 * Erlaubt ist `title` nur an Komponenten, die daraus eine sichtbare
 * Überschrift machen, und an `iframe`, wo es der zugängliche Name ist. Eine
 * Komponente, die `title` an ihr HTML weiterreicht (`Button`, `Badge`), steht
 * nicht in der Liste und fällt hier auf.
 */
const UEBERSCHRIFT = new Set([
  'AiKnowledgeShell',
  'AiKnowledgeWorkspace',
  'Alert',
  'ChatComposerBanner',
  'DocCard',
  'FormDialog',
  'ListBlock',
  'MapStatus',
  'MediaGalleryDialog',
  'PageHeader',
  'RegionalEmptyState',
  'Section',
  'SectionHeading',
  'SettingRow',
  'SettingsLayout',
  'SettingsSection',
  'SocialPostList',
  'iframe',
])

const quellen = import.meta.glob(
  ['/src/**/*.tsx', '!/src/**/*.test.tsx', '/packages/maunting-ui/src/**/*.tsx', '!/packages/maunting-ui/src/**/*.test.tsx'],
  {
    query: '?raw',
    import: 'default',
    eager: true,
  },
) as Record<string, string>

function titelStellen(pfad: string, text: string): string[] {
  const rein = ohneStrings(text)
  return jsxTags(rein)
    .filter((tag) => !UEBERSCHRIFT.has(tag.name) && /(^|\s)title\s*=/.test(tag.attrs))
    .map((tag) => `${pfad}:${zeile(rein, tag.start)} <${tag.name}>`)
}

describe('kein natives title', () => {
  it('setzt an keinem Element ein title, das der Browser als Tooltip zeichnet', () => {
    // Bis 02.10.2026 standen 166 solche title im Frontend.
    const stellen = Object.entries(quellen).flatMap(([pfad, text]) => titelStellen(pfad, text))
    expect(stellen).toEqual([])
  }, 30_000)

  it('erkennt title an HTML und an weiterreichenden Komponenten', () => {
    const probe = `<>
      <button title="a" />
      <Button title={t('x')} />
      <Section title="Überschrift" />
      <iframe title="Vorschau" />
    </>`
    expect(titelStellen('probe.tsx', probe)).toEqual(['probe.tsx:2 <button>', 'probe.tsx:3 <Button>'])
  })
})

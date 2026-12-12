/**
 * Dynamische Folgefragen und verwandte Suchanfragen ohne hartkodierte Wortlisten.
 *
 * Vorrang haben kontextbezogene Vorschläge aus dem autonomen KI-Überblick;
 * falls keine vorliegen, nutzt die Suche direkt die Vorschläge der Metasuche.
 */

/** Bereinigt und dedupliziert dynamische Vorschläge ohne Wortlisten oder starre Limits. */
export function bereinigeVorschlaege(begriff: string, liste: string[]): string[] {
  const ausgang = (begriff || '').trim().toLowerCase()
  const gesehen = new Set<string>(ausgang ? [ausgang] : [])
  const ergebnis: string[] = []

  for (const eintrag of liste) {
    const text = (eintrag || '').replace(/\s+/g, ' ').trim()
    if (!text) continue
    const norm = text.toLowerCase()
    if (gesehen.has(norm)) continue
    gesehen.add(norm)
    ergebnis.push(text)
  }
  return ergebnis
}

/** Bevorzugt dynamische KI-Vorschläge und fällt sonst auf Suchmaschinen-Vorschläge zurück. */
export function kombiniereDynamischeVorschlaege(
  begriff: string,
  kiListe: string[],
  fallbackListe: string[],
): string[] {
  const ausKi = bereinigeVorschlaege(begriff, kiListe)
  if (ausKi.length > 0) return ausKi
  return bereinigeVorschlaege(begriff, fallbackListe)
}
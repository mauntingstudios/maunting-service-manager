import { SanitizedApiError, translateErrorCode } from '@/api/client'

/** Ein Fehlertext, den der Katalog als Code kennt, wird zum Satz. */
const CODE_MUSTER = /^[A-Z][A-Z0-9_]+$/

function satzAusCode(wert: string | null | undefined): string | null {
  const code = (wert ?? '').trim()
  if (!CODE_MUSTER.test(code)) return null
  return translateErrorCode(code)
}

/**
 * Macht aus einem API-Fehler einen Satz, den der Kunde lesen kann.
 *
 * Reihenfolge: stabiler Code am Fehler, dann ein Code im Text (manche Routen
 * legen ihn in `detail`), zuletzt die bereinigte Meldung des Backends. Kennt
 * der Katalog den Code nicht, bleibt der Text stehen — nie ein roher
 * Unterstrich-Code, wenn es einen Satz dazu gibt.
 */
export function shopFehlerText(fehler: unknown, fallback: string): string {
  if (fehler instanceof SanitizedApiError) {
    const ausCode = satzAusCode(fehler.code)
    if (ausCode) return ausCode
    const ausText = satzAusCode(fehler.message)
    if (ausText) return ausText
    return fehler.message || fallback
  }
  if (typeof fehler === 'string') {
    return satzAusCode(fehler) ?? (fehler || fallback)
  }
  return fallback
}

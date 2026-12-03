import { PANEL_HOME } from './panelWege'

/**
 * Wohin es nach Anmeldung oder Registrierung geht: nur auf einen Pfad dieses
 * Panels, sonst auf die Panel-Startseite.
 *
 * Geprüft wird die aufgelöste Adresse, nicht der Text. `/\fremd.example`
 * beginnt mit einem Schrägstrich und nicht mit zweien, der Browser liest den
 * Backslash aber als Schrägstrich und landet auf `//fremd.example`. React
 * Router fällt bei einer fremden Herkunft auf `location.assign` zurück, und
 * ein präparierter Link schickte neue Nutzer auf eine fremde Seite.
 */
export function sicheresZiel(roh: string | null | undefined): string {
  if (!roh || !roh.startsWith('/')) return PANEL_HOME
  let ziel: URL
  try {
    ziel = new URL(roh, window.location.origin)
  } catch {
    return PANEL_HOME
  }
  if (ziel.origin !== window.location.origin) return PANEL_HOME
  if (ziel.pathname === '/') return PANEL_HOME
  return ziel.pathname + ziel.search + ziel.hash
}

export function istPreviewSsoZiel(ziel: string): boolean {
  try {
    const parsed = new URL(ziel, window.location.origin)
    return parsed.origin === window.location.origin && parsed.pathname === '/api/frontend-previews/sso'
  } catch {
    return false
  }
}

export async function abschliessenUndWeiterleiten(
  ziel: string,
  finishLogin: () => Promise<void>,
  navigate: (to: string, opts?: { replace?: boolean }) => void,
  replace = true,
): Promise<void> {
  // Server-Endpunkt der Preview-SSO-Weiche braucht eine echte Browser-Anfrage,
  // keinen SPA-Router-Sprung — und darf vorher nicht an PublicOnlyRoute racen.
  if (istPreviewSsoZiel(ziel)) {
    window.location.assign(ziel)
    return
  }
  await finishLogin()
  navigate(ziel, replace ? { replace: true } : undefined)
}

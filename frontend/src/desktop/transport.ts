/**
 * Die native Sitzung der Desktop-App.
 *
 * Das Access-Token lebt ausschließlich in diesem Modul im Speicher; das
 * Refresh-Token liegt im OS-Tresor (Rust: `refresh_token_*`). Kein Token
 * erreicht je localStorage, Logs oder Fehlermeldungen. Der Panel-API-Client
 * (`@/api/client`) bekommt beides über `registriereNativeSitzung` — danach
 * laufen alle Panel-Komponenten unverändert über Bearer statt Cookies.
 */
import { invoke } from '@tauri-apps/api/core'

import { registriereNativeSitzung, AuthExpiredError } from '@/api/client'
import { apiUrl } from '@/config/api'
import { still } from '@/lib/still'

export const SESSION_RESTORED_EVENT = 'msm:session-restored'
const NACHZIEH_WARTEZEIT_MS = 300

let accessToken: string | null = null
let sitzungsReconnectHandler: (() => Promise<boolean>) | null = null

export function setzeAccessToken(token: string | null): void {
  accessToken = token
}

export function istAngemeldet(): boolean {
  return accessToken !== null
}

/** Benachrichtigt laufende Module (Tresor, Bild-Hooks, Sockets), dass die Sitzung wieder steht. */
export function benachrichtigeSitzungWiederhergestellt(): void {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(SESSION_RESTORED_EVENT))
  }
}

/** Registriert die zentrale Wiederanmelde-Routine der aktiven App-Hülle (MSS oder Pontis). */
export function registriereSitzungsReconnect(handler: (() => Promise<boolean>) | null): void {
  sitzungsReconnectHandler = handler
}

/** Versucht, die Sitzung über die aktive App-Hülle (oder direkt per Refresh) neu aufzubauen. */
export async function sitzungNeuVerbinden(): Promise<boolean> {
  if (sitzungsReconnectHandler) {
    return sitzungsReconnectHandler()
  }
  const res = await stillAnmeldenDetail(REFRESH_TIMEOUT_MS)
  if (res.status !== 'erfolg') {
    return false
  }
  try {
    const { useAuthStore } = await import('@/stores/authStore')
    await useAuthStore.getState().checkAuth()
    const state = useAuthStore.getState()
    if (state.isAuthenticated && state.user) {
      benachrichtigeSitzungWiederhergestellt()
      return true
    }
    return false
  } catch {
    return false
  }
}

/** Beim Abmelden: alles vergessen — Speicher und Tresor. */
export async function sitzungVerwerfen(): Promise<void> {
  accessToken = null
  await invoke('refresh_token_loeschen')
}

export type AnmeldeErgebnis = {
  status: 'erfolg' | 'abgelehnt' | 'offline'
  /**
   * Nur bei 'abgelehnt': `kein_token` heisst, der Tresor ist leer — nach dem
   * Abmelden oder vor der ersten Kopplung. Das ist endgueltig, anders als eine
   * verweigerte Rotation, die auch ein Wettlauf zweier Fenster sein kann.
   */
  grund?: 'kein_token' | 'verweigert'
}

/**
 * Holt über das Tresor-Refresh-Token neue Tokens mit kurzem Timeout (z. B. 2.5s).
 *
 * Unterscheidet sauber zwischen:
 * - 'erfolg': Neue Tokens erhalten und im Tresor hinterlegt.
 * - 'abgelehnt': Backend lehnte das Token explizit ab (HTTP 401/403) -> Token verbrannt,
 *   wird gelöscht, Benutzer muss zur Kopplung.
 * - 'offline': Server nicht erreichbar, Timeout, Flugmodus oder Verbindungsabbruch.
 *   Das Token im Tresor bleibt erhalten, damit die App offline starten und bei
 *   Wiederverbindung nahtlos synchronisieren kann.
 */
export const REFRESH_TIMEOUT_MS = 15_000

let refreshPromise: Promise<AnmeldeErgebnis> | null = null

export function stillAnmeldenDetail(timeoutMs = REFRESH_TIMEOUT_MS): Promise<AnmeldeErgebnis> {
  if (refreshPromise) {
    return refreshPromise
  }
  const locks = typeof navigator !== 'undefined' ? navigator.locks : undefined
  if (locks && typeof locks.request === 'function') {
    let lockEntered = false
    refreshPromise = (async () => {
      try {
        return await locks.request('msm:auth:refresh', () => {
          lockEntered = true
          return _stillAnmeldenDetailIntern(timeoutMs)
        })
      } catch (err) {
        if (lockEntered) throw err
        return await _stillAnmeldenDetailIntern(timeoutMs)
      } finally {
        refreshPromise = null
      }
    })()
    return refreshPromise
  }
  refreshPromise = (async () => {
    try {
      return await _stillAnmeldenDetailIntern(timeoutMs)
    } finally {
      refreshPromise = null
    }
  })()
  return refreshPromise
}

type RefreshAntwort =
  | { stand: 'ok'; tokens: { access_token: string; refresh_token: string } }
  | { stand: 'verweigert' }
  | { stand: 'offline' }

async function _sendeRefresh(token: string, timeoutMs: number): Promise<RefreshAntwort> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeoutMs)
  try {
    const antwort = await fetch(apiUrl('/auth/refresh'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: token }),
      signal: controller.signal,
    })
    clearTimeout(timer)

    if (antwort.status === 401 || antwort.status === 403) {
      return { stand: 'verweigert' }
    }
    if (!antwort.ok) {
      return { stand: 'offline' }
    }
    try {
      const tokens = (await antwort.json()) as { access_token: string; refresh_token: string }
      return { stand: 'ok', tokens }
    } catch {
      return { stand: 'offline' }
    }
  } catch {
    clearTimeout(timer)
    return { stand: 'offline' }
  }
}

async function _stillAnmeldenDetailIntern(timeoutMs: number): Promise<AnmeldeErgebnis> {
  let refresh: string | null = null
  try {
    refresh = await invoke<string | null>('refresh_token_laden')
  } catch {
    // Vorübergehender Schlüsselfach-Aussetzer (z. B. Credential Manager nach Standby)
    // darf niemals zur Neukopplung führen — als offline behandeln.
    return { status: 'offline' }
  }

  if (!refresh) {
    return { status: 'abgelehnt', grund: 'kein_token' }
  }

  let res = await _sendeRefresh(refresh, timeoutMs)

  // Hat inzwischen ein Geschwisterfenster (Hauptfenster / Overlay / zweites Pontis-Fenster)
  // das gemeinsame Schluesselfach-Token weiterrotiert, einmal mit dem neueren Token
  // nachziehen — bei Cross-Process-Races ggf. nach kurzer Wartezeit erneut lesen.
  if (res.stand === 'verweigert') {
    try {
      let aktueller = await invoke<string | null>('refresh_token_laden')
      if (!aktueller || aktueller === refresh) {
        await new Promise((resolve) => setTimeout(resolve, NACHZIEH_WARTEZEIT_MS))
        aktueller = await invoke<string | null>('refresh_token_laden')
      }
      if (aktueller && aktueller !== refresh) {
        res = await _sendeRefresh(aktueller, timeoutMs)
      }
    } catch {
      // Schluesselfach nicht lesbar: unten als verweigert behandeln.
    }
  }

  if (res.stand === 'verweigert') {
    // Abgelehnte Rotation im Hintergrund: refresh_token_loeschen darf hier NIEMALS
    // automatisch aufgerufen werden, damit gekoppelte Geräte dauerhaft gekoppelt
    // bleiben. refresh_token_loeschen wird ausschließlich beim expliziten
    // Abmelden (abmelden()) aufgerufen.
    return { status: 'abgelehnt', grund: 'verweigert' }
  }

  if (res.stand === 'offline') {
    return { status: 'offline' }
  }

  accessToken = res.tokens.access_token
  // Die Rotation ist gelungen — die Sitzung steht, auch wenn der OS-Tresor den
  // neuen Refresh-Token nicht ablegt (Windows Hello/KCM gesperrt, Credential
  // Manager verweigert das Ueberschreiben). Bis 12.12.2026 warf dieser
  // Schreibfehler die ganze Wiederherstellung weg: Pontis blieb danach im
  // Pruefzustand haengen, der wie "gekoppelt" aussah, waehrend keine Anfrage
  // mehr durchging. Der alte Token im Tresor bleibt gueltig — fuer gekoppelte
  // Geraete gibt das Panel denselben, noch unbenutzten Nachfolger erneut aus
  // (`find_used_refresh_token`).
  try {
    await invoke('refresh_token_speichern', { token: res.tokens.refresh_token })
  } catch (fehler) {
    still(fehler, 'transport:refreshTokenSpeichern')
  }
  return { status: 'erfolg' }
}

/**
 * Standard-Signatur für den Panel-API-Client: Gibt true bei erfolgreicher
 * Rotation zurück.
 */
export async function stillAnmelden(): Promise<boolean> {
  const res = await stillAnmeldenDetail(REFRESH_TIMEOUT_MS)
  return res.status === 'erfolg'
}

/** Einmal beim Start: den Panel-API-Client auf Bearer umstellen. */
export function transportEinrichten(): void {
  registriereNativeSitzung({
    token: () => accessToken,
    erneuern: async () => {
      const res = await stillAnmeldenDetail(REFRESH_TIMEOUT_MS)
      if (res.status === 'abgelehnt') {
        throw new AuthExpiredError('Session abgelaufen')
      }
      return res.status === 'erfolg'
    },
  })
}

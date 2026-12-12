/**
 * Die native Sitzung: Bearer statt Cookies, Tresor statt Browser.
 *
 * Geprüft wird die Naht zwischen `transport.ts` und dem Panel-API-Client —
 * genau die Stelle, an der die Desktop-App alle Panel-Komponenten erbt:
 *
 * 1. Ein registriertes Token fährt als `Authorization: Bearer` mit.
 * 2. Ein 401 rotiert **einmal** über den OS-Tresor und wiederholt die
 *    Anfrage mit dem neuen Token.
 * 3. Eine abgelehnte Rotation endet wie im Browser: SESSION_EXPIRED und
 *    eine geräumte Sitzung — kein Sonderweg, derselbe `clearSession`-Pfad.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const invokeMock = vi.fn()

vi.mock('@tauri-apps/api/core', () => ({
  invoke: (...args: unknown[]) => invokeMock(...args),
}))

import { api } from '@/api/client'
import { useAuthStore } from '@/stores/authStore'
import { setzeAccessToken, transportEinrichten } from './transport'

function antwort(status: number, koerper: unknown): Response {
  return new Response(JSON.stringify(koerper), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('native Sitzung', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    invokeMock.mockReset()
    transportEinrichten()
    setzeAccessToken('altes-token')
  })

  afterEach(() => {
    setzeAccessToken(null)
  })

  it('traegt das Token als Bearer und rotiert bei 401 genau einmal', async () => {
    invokeMock.mockImplementation((befehl: string) => {
      if (befehl === 'refresh_token_laden') return Promise.resolve('tresor-refresh')
      return Promise.resolve(null)
    })
    const aufrufe: Array<{ url: string; auth: string | null }> = []
    vi.stubGlobal(
      'fetch',
      vi.fn((eingabe: RequestInfo | URL, init?: RequestInit) => {
        const url = String(eingabe)
        const headers = new Headers(init?.headers)
        aufrufe.push({ url, auth: headers.get('Authorization') })
        if (url.endsWith('/auth/refresh')) {
          return Promise.resolve(
            antwort(200, { access_token: 'neues-token', refresh_token: 'neuer-refresh' }),
          )
        }
        // Erster Versuch scheitert, der Wiederholte traegt das neue Token.
        const alt = headers.get('Authorization') === 'Bearer altes-token'
        return Promise.resolve(alt ? antwort(401, {}) : antwort(200, { ok: true }))
      }),
    )

    const ergebnis = await api<{ ok: boolean }>('/auth/me')
    expect(ergebnis).toEqual({ ok: true })

    expect(aufrufe.map((a) => a.auth)).toEqual([
      'Bearer altes-token',
      null, // der Refresh selbst laeuft ohne Bearer, mit dem Tresor-Token im Koerper
      'Bearer neues-token',
    ])
    // Das rotierte Refresh-Token landet im Tresor, nirgendwo sonst.
    expect(invokeMock).toHaveBeenCalledWith('refresh_token_speichern', {
      token: 'neuer-refresh',
    })
  })

  it('eine abgelehnte Rotation endet im selben clearSession wie im Browser', async () => {
    invokeMock.mockImplementation((befehl: string) => {
      if (befehl === 'refresh_token_laden') return Promise.resolve('verbrannt')
      return Promise.resolve(null)
    })
    vi.stubGlobal(
      'fetch',
      vi.fn((eingabe: RequestInfo | URL) => {
        const url = String(eingabe)
        if (url.endsWith('/auth/refresh')) return Promise.resolve(antwort(401, {}))
        return Promise.resolve(antwort(401, {}))
      }),
    )
    useAuthStore.setState({ isAuthenticated: true })

    await expect(api('/auth/me')).rejects.toThrow()
    expect(useAuthStore.getState().isAuthenticated).toBe(false)
    // Das Token darf im Hintergrund bei 401/403 NICHT gelöscht werden (nur bei explizitem Logout)
    expect(invokeMock).not.toHaveBeenCalledWith('refresh_token_loeschen')
  })

  it('abmelden() ruft refresh_token_loeschen auf', async () => {
    const { abmelden } = await import('./auth')
    invokeMock.mockImplementation((befehl: string) => {
      if (befehl === 'refresh_token_laden') return Promise.resolve('mein-token')
      return Promise.resolve(null)
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(antwort(200, { message: 'Abgemeldet' }))),
    )
    await abmelden()
    expect(invokeMock).toHaveBeenCalledWith('refresh_token_loeschen')
  })

  it('ein Netzwerkfehler/Timeout beim Refresh loescht das Tresor-Token NICHT (Offline-Resilienz)', async () => {
    invokeMock.mockImplementation((befehl: string) => {
      if (befehl === 'refresh_token_laden') return Promise.resolve('gueltiges-tresor-token')
      return Promise.resolve(null)
    })
    vi.stubGlobal(
      'fetch',
      vi.fn((eingabe: RequestInfo | URL) => {
        const url = String(eingabe)
        if (url.endsWith('/auth/refresh')) {
          return Promise.reject(new TypeError('Failed to fetch (Offline / Flugmodus)'))
        }
        return Promise.resolve(antwort(401, {}))
      }),
    )

    const { stillAnmeldenDetail } = await import('./transport')
    const ergebnis = await stillAnmeldenDetail(500)
    expect(ergebnis.status).toBe('offline')
    // WICHTIG: Das Tresor-Token darf bei Offline-Fehlern NICHT gelöscht werden!
    expect(invokeMock).not.toHaveBeenCalledWith('refresh_token_loeschen')
  })

  it('parallele stillAnmeldenDetail Aufrufe teilen sich denselben Refresh-Request (Single Flight)', async () => {
    invokeMock.mockImplementation((befehl: string) => {
      if (befehl === 'refresh_token_laden') return Promise.resolve('mein-token')
      return Promise.resolve(null)
    })
    let fetchCount = 0
    vi.stubGlobal(
      'fetch',
      vi.fn((eingabe: RequestInfo | URL) => {
        const url = String(eingabe)
        if (url.endsWith('/auth/refresh')) {
          fetchCount++
          return new Promise((resolve) =>
            setTimeout(
              () =>
                resolve(
                  antwort(200, { access_token: 'neu', refresh_token: 'neu-ref' }),
                ),
              50,
            ),
          )
        }
        return Promise.resolve(antwort(200, {}))
      }),
    )

    const { stillAnmeldenDetail } = await import('./transport')
    const [res1, res2, res3] = await Promise.all([
      stillAnmeldenDetail(1000),
      stillAnmeldenDetail(1000),
      stillAnmeldenDetail(1000),
    ])

    expect(res1.status).toBe('erfolg')
    expect(res2.status).toBe('erfolg')
    expect(res3.status).toBe('erfolg')
    // Nur ein einziger HTTP-Refresh-Request darf ausgelöst werden!
    expect(fetchCount).toBe(1)
  })

  it('nutzt einen belastbaren 15s-Standardtimeout fuer stille Anmeldung', async () => {
    const { REFRESH_TIMEOUT_MS } = await import('./transport')
    expect(REFRESH_TIMEOUT_MS).toBe(15_000)
  })

  it('zieht bei 401 ein zwischenzeitlich vom Geschwisterfenster rotiertes Token aus dem Schluesselfach nach', async () => {
    invokeMock.mockReset()
    invokeMock
      .mockResolvedValueOnce('rt-alt')
      .mockResolvedValueOnce('rt-geschwister-neu')
      .mockResolvedValueOnce(undefined)

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(antwort(401, { detail: 'Refresh-Token bereits weiterrotiert' }))
      .mockResolvedValueOnce(antwort(200, { access_token: 'acc-neu', refresh_token: 'rt-ganz-neu' }))
    vi.stubGlobal('fetch', fetchMock)

    const { stillAnmeldenDetail } = await import('./transport')
    const ergebnis = await stillAnmeldenDetail()

    expect(ergebnis).toEqual({ status: 'erfolg' })
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(fetchMock.mock.calls[0][1]?.body).toBe(JSON.stringify({ refresh_token: 'rt-alt' }))
    expect(fetchMock.mock.calls[1][1]?.body).toBe(
      JSON.stringify({ refresh_token: 'rt-geschwister-neu' }),
    )
    expect(invokeMock).toHaveBeenLastCalledWith('refresh_token_speichern', {
      token: 'rt-ganz-neu',
    })
  })

  it('liefert abgelehnt wenn das Schluesselfach nach 401 kein neueres Token enthaelt', async () => {
    invokeMock.mockReset()
    invokeMock.mockResolvedValue('rt-alt')

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(antwort(401, { detail: 'Ungültiges Refresh-Token' }))
    vi.stubGlobal('fetch', fetchMock)

    const { stillAnmeldenDetail } = await import('./transport')
    const ergebnis = await stillAnmeldenDetail()

    expect(ergebnis).toEqual({ status: 'abgelehnt', grund: 'verweigert' })
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('wertet einen voruebergehenden Schluesselfach-Lesefehler als offline statt abgelehnt', async () => {
    invokeMock.mockReset()
    invokeMock.mockRejectedValueOnce(new Error('Credential Manager busy'))

    const { stillAnmeldenDetail } = await import('./transport')
    const ergebnis = await stillAnmeldenDetail()

    expect(ergebnis).toEqual({ status: 'offline' })
    expect(invokeMock).not.toHaveBeenCalledWith('refresh_token_loeschen')
  })

  it('zieht ein verzoegert vom Geschwisterfenster gespeichertes Token nach kurzer Wartezeit nach', async () => {
    vi.useFakeTimers()
    try {
      invokeMock.mockReset()
      invokeMock
        .mockResolvedValueOnce('rt-alt')
        .mockResolvedValueOnce('rt-alt') // erster sofortiger Read noch alt
        .mockResolvedValueOnce('rt-geschwister-spaet') // nach kurzer Wartezeit aktualisiert
        .mockResolvedValueOnce(undefined)

      const fetchMock = vi
        .fn()
        .mockResolvedValueOnce(antwort(401, { detail: 'Refresh-Token bereits weiterrotiert' }))
        .mockResolvedValueOnce(antwort(200, { access_token: 'acc-spaet', refresh_token: 'rt-ganz-spaet' }))
      vi.stubGlobal('fetch', fetchMock)

      const { stillAnmeldenDetail } = await import('./transport')
      const promise = stillAnmeldenDetail()
      await vi.advanceTimersByTimeAsync(500)
      const ergebnis = await promise

      expect(ergebnis).toEqual({ status: 'erfolg' })
      expect(fetchMock).toHaveBeenCalledTimes(2)
      expect(fetchMock.mock.calls[1][1]?.body).toBe(
        JSON.stringify({ refresh_token: 'rt-geschwister-spaet' }),
      )
    } finally {
      vi.useRealTimers()
    }
  })

  it('nutzt navigator.locks.request bei stillAnmeldenDetail fuer fensteruebergreifende Serialisierung', async () => {
    invokeMock.mockImplementation((befehl: string) => {
      if (befehl === 'refresh_token_laden') return Promise.resolve('rt-lock')
      return Promise.resolve(null)
    })
    const requestSpy = vi.fn((_name: string, cb: () => Promise<unknown>) => cb())
    const origLocks = navigator.locks
    Object.defineProperty(navigator, 'locks', {
      configurable: true,
      value: { request: requestSpy },
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(antwort(200, { access_token: 'acc', refresh_token: 'rt-neu' }))),
    )

    try {
      const { stillAnmeldenDetail } = await import('./transport')
      const ergebnis = await stillAnmeldenDetail()
      expect(ergebnis).toEqual({ status: 'erfolg' })
      expect(requestSpy).toHaveBeenCalledWith('msm:auth:refresh', expect.any(Function))
    } finally {
      Object.defineProperty(navigator, 'locks', {
        configurable: true,
        value: origLocks,
      })
    }
  })
})


/**
 * Ein Schreibfehler im OS-Tresor darf die Anmeldung nicht wegwerfen: Die
 * Rotation ist gelungen, das Access-Token liegt im Speicher. Bis 12.12.2026
 * warf der Fehler die ganze Wiederherstellung weg — in Pontis blieb nach einem
 * Neustart nur der Pruefzustand uebrig, der wie "gekoppelt" aussah
 * (am alten Stand rot).
 */
describe('native Sitzung: Tresor-Schreibfehler bei der Rotation', () => {
  beforeEach(() => {
    invokeMock.mockReset()
    transportEinrichten()
    setzeAccessToken(null)
  })

  afterEach(() => {
    setzeAccessToken(null)
    vi.unstubAllGlobals()
  })

  it('gibt die Sitzung trotz Schreibfehler frei und behaelt das alte Tresor-Token', async () => {
    const { istAngemeldet, stillAnmeldenDetail } = await import('./transport')
    invokeMock.mockImplementation((befehl: string) => {
      if (befehl === 'refresh_token_laden') return Promise.resolve('tresor-refresh')
      if (befehl === 'refresh_token_speichern') return Promise.reject(new Error('Credential Manager verweigert'))
      return Promise.resolve(null)
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(antwort(200, { access_token: 'neues-token', refresh_token: 'neuer-refresh' }))),
    )

    await expect(stillAnmeldenDetail()).resolves.toEqual({ status: 'erfolg' })
    expect(istAngemeldet()).toBe(true)
    expect(invokeMock).toHaveBeenCalledWith('refresh_token_speichern', { token: 'neuer-refresh' })
    // Der alte Token bleibt im Tresor: er ist kein Grund, das Geraet zu entkoppeln.
    expect(invokeMock).not.toHaveBeenCalledWith('refresh_token_loeschen')
  })
})

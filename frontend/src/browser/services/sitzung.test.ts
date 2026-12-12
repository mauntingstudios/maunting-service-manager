/**
 * Ein Herzschlag, der beim Abmelden noch unterwegs ist, schrieb danach
 * „offline“ (= gekoppelt) zurück (AGENTS.md 45, 101; Bugjagd 08.10.2026,
 * am Stand 229b690d rot).
 */
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => {
  const listeners = new Set<(state: { user: { id: string } | null; isAuthenticated: boolean }) => void>()
  const authState = {
    user: { id: 'u1' } as { id: string } | null,
    isAuthenticated: true,
    checkAuthImpl: async () => {
      authState.user = { id: 'u1' }
      authState.isAuthenticated = true
    },
    setAuth(next: { user: { id: string } | null; isAuthenticated: boolean }) {
      authState.user = next.user
      authState.isAuthenticated = next.isAuthenticated
      for (const listener of listeners) listener({ user: authState.user, isAuthenticated: authState.isAuthenticated })
    },
  }
  return {
    herzschlag: { ablehnen: null as null | ((e: unknown) => void) },
    stillAnmeldenFehler: null as Error | null,
    stillAnmeldenHaengt: false,
    stillAnmeldenErgebnis: { status: 'erfolg' } as { status: 'erfolg' } | { status: 'offline' } | { status: 'abgelehnt'; grund: 'kein_token' | 'verweigert' },
    konfigObj: { backend_url: 'https://panel.example', eingerichtet: true } as { backend_url: string; eingerichtet: boolean } | null,
    konfigFehler: null as Error | null,
    listeners,
    authState,
    benachrichtigeSitzungWiederhergestellt: vi.fn(),
    registriereSitzungsReconnect: vi.fn(),
  }
})

vi.mock('@tauri-apps/api/core', () => ({
  invoke: (befehl: string) => {
    if (befehl === 'konfig_laden') {
      if (mocks.konfigFehler) return Promise.reject(mocks.konfigFehler)
      return Promise.resolve(mocks.konfigObj)
    }
    return Promise.resolve(null)
  },
}))
vi.mock('@/api/client', () => ({
  api: () => new Promise((_, ablehnen) => (mocks.herzschlag.ablehnen = ablehnen)),
  isNetworkOrOfflineError: () => true,
  SanitizedApiError: class SanitizedApiError extends Error {
    status: number
    constructor(msg: string, status: number) {
      super(msg)
      this.status = status
    }
  },
}))
vi.mock('@/desktop/auth', () => ({ ABGEMELDET: 'mss:abgemeldet' }))
vi.mock('@/desktop/transport', () => ({
  SESSION_RESTORED_EVENT: 'msm:session-restored',
  benachrichtigeSitzungWiederhergestellt: mocks.benachrichtigeSitzungWiederhergestellt,
  registriereSitzungsReconnect: mocks.registriereSitzungsReconnect,
  stillAnmeldenDetail: () =>
    mocks.stillAnmeldenHaengt
      ? new Promise(() => {})
      : mocks.stillAnmeldenFehler
        ? Promise.reject(mocks.stillAnmeldenFehler)
        : Promise.resolve(mocks.stillAnmeldenErgebnis),
}))
vi.mock('@/stores/authStore', () => ({
  useAuthStore: {
    getState: () => ({
      user: mocks.authState.user,
      isAuthenticated: mocks.authState.isAuthenticated,
      checkAuth: () => mocks.authState.checkAuthImpl(),
    }),
    subscribe: (fn: (state: { user: { id: string } | null; isAuthenticated: boolean }) => void) => {
      mocks.listeners.add(fn)
      return () => mocks.listeners.delete(fn)
    },
  },
}))
vi.mock('@/stores/publicSettingsStore', () => ({ usePublicSettingsStore: { getState: () => ({ refresh: () => Promise.resolve() }) } }))

const sitzungMod = await import('./sitzung')
const { useSitzung, useSitzungsLauf, istGekoppelt } = sitzungMod
const verbindeErneut = (sitzungMod as Record<string, unknown>).verbindeErneut as undefined | (() => Promise<boolean>)

beforeEach(() => {
  ;(window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {}
  mocks.herzschlag.ablehnen = null
  mocks.stillAnmeldenErgebnis = { status: 'erfolg' }
  mocks.stillAnmeldenFehler = null
  mocks.stillAnmeldenHaengt = false
  mocks.konfigObj = { backend_url: 'https://panel.example', eingerichtet: true }
  mocks.konfigFehler = null
  mocks.authState.user = { id: 'u1' }
  mocks.authState.isAuthenticated = true
  mocks.authState.checkAuthImpl = async () => {
    mocks.authState.user = { id: 'u1' }
    mocks.authState.isAuthenticated = true
  }
  mocks.benachrichtigeSitzungWiederhergestellt.mockClear()
  mocks.registriereSitzungsReconnect.mockClear()
  useSitzung.setState({ stand: 'pruefen', adresse: null })
})

afterEach(() => vi.useRealTimers())

describe('Sitzung', () => {
  it('nach dem Abmelden bleibt der Browser abgemeldet, auch wenn ein Herzschlag danach scheitert', async () => {
    vi.useFakeTimers()
    renderHook(() => useSitzungsLauf())
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(useSitzung.getState().stand).toBe('an')
    // Herzschlag geht los und hängt im Netz.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(45_000)
    })
    expect(mocks.herzschlag.ablehnen).not.toBeNull()
    // Der Nutzer meldet sich ab.
    act(() => {
      window.dispatchEvent(new Event('mss:abgemeldet'))
    })
    expect(useSitzung.getState().stand).toBe('aus')
    // Die alte Anfrage scheitert erst jetzt.
    await act(async () => {
      mocks.herzschlag.ablehnen!(new TypeError('Failed to fetch'))
      await vi.advanceTimersByTimeAsync(0)
    })
    const stand = useSitzung.getState().stand
    expect({ stand, gekoppelt: istGekoppelt(stand) }).toEqual({ stand: 'aus', gekoppelt: false })
  })

  it('setzt den Stand auf offline statt auf an, wenn checkAuth keinen Benutzer lädt (kein Zombie-Zustand)', async () => {
    mocks.authState.user = null
    mocks.authState.isAuthenticated = false
    mocks.authState.checkAuthImpl = async () => {
      mocks.authState.user = null
      mocks.authState.isAuthenticated = false
    }
    vi.useFakeTimers()
    renderHook(() => useSitzungsLauf())
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(useSitzung.getState().stand).toBe('offline')
  })

  it('beendet den Zombie-Zustand bei clearSession (isAuthenticated=false) und stellt Sitzung per Reconnect wieder her', async () => {
    vi.useFakeTimers()
    renderHook(() => useSitzungsLauf())
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(useSitzung.getState().stand).toBe('an')

    act(() => {
      mocks.authState.setAuth({ user: null, isAuthenticated: false })
    })
    expect(useSitzung.getState().stand).toBe('offline')

    await act(async () => {
      await vi.advanceTimersByTimeAsync(20_000)
    })
    expect(useSitzung.getState().stand).toBe('an')
    expect(mocks.benachrichtigeSitzungWiederhergestellt).toHaveBeenCalled()
  })

  it('reagiert auf msm:network-offline mit Stand offline und erholt sich nach Wiederverbindung', async () => {
    vi.useFakeTimers()
    renderHook(() => useSitzungsLauf())
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(useSitzung.getState().stand).toBe('an')

    act(() => {
      window.dispatchEvent(new CustomEvent('msm:network-offline'))
    })
    expect(useSitzung.getState().stand).toBe('offline')

    await act(async () => {
      await vi.advanceTimersByTimeAsync(20_000)
    })
    expect(useSitzung.getState().stand).toBe('an')
    expect(mocks.benachrichtigeSitzungWiederhergestellt).toHaveBeenCalled()
  })

  it('stellt über verbindeErneut die Sitzung aus offline und abgelehnt wieder her', async () => {
    expect(typeof verbindeErneut).toBe('function')
    useSitzung.setState({ stand: 'offline', adresse: 'https://panel.example' })
    const okOffline = await verbindeErneut!()
    expect(okOffline).toBe(true)
    expect(useSitzung.getState().stand).toBe('an')

    useSitzung.setState({ stand: 'abgelehnt', adresse: 'https://panel.example' })
    const okAbgelehnt = await verbindeErneut!()
    expect(okAbgelehnt).toBe(true)
    expect(useSitzung.getState().stand).toBe('an')
  })

  it('entkoppelt bei vorübergehendem konfig_laden-Fehler nicht und feuert bei Erfolg auch aus stand=an msm:session-restored', async () => {
    useSitzung.setState({ stand: 'offline', adresse: 'https://panel.example' })
    mocks.konfigFehler = new Error('ipc timeout')
    const okFehler = await verbindeErneut!()
    expect(okFehler).toBe(false)
    expect(useSitzung.getState().stand).toBe('offline')

    mocks.konfigFehler = null
    useSitzung.setState({ stand: 'an', adresse: 'https://panel.example' })
    mocks.benachrichtigeSitzungWiederhergestellt.mockClear()
    const okAn = await verbindeErneut!()
    expect(okAn).toBe(true)
    expect(mocks.benachrichtigeSitzungWiederhergestellt).toHaveBeenCalledTimes(1)
  })

  /**
   * Ein Fehler beim Wiederherstellen ist kein Beweis fuer eine fehlende
   * Kopplung: Frueher blieb der Pruefzustand stehen, und der sieht in Pontis
   * wie "gekoppelt" aus, waehrend keine Anfrage durchgeht (12.12.2026).
   */
  it('wertet einen Fehler beim Wiederherstellen als offline statt im Pruefzustand zu bleiben', async () => {
    vi.useFakeTimers()
    mocks.stillAnmeldenFehler = new Error('Schluesselfach nicht lesbar')
    renderHook(() => useSitzungsLauf())
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })
    const stand = useSitzung.getState().stand
    expect({ stand, gekoppelt: istGekoppelt(stand) }).toEqual({ stand: 'offline', gekoppelt: true })
  })

  it('laesst den Pruefzustand nach der Frist ablaufen, wenn die stille Anmeldung haengt', async () => {
    vi.useFakeTimers()
    mocks.stillAnmeldenHaengt = true
    renderHook(() => useSitzungsLauf())
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(useSitzung.getState().stand).toBe('pruefen')
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000)
    })
    expect(useSitzung.getState().stand).toBe('offline')
  })
})

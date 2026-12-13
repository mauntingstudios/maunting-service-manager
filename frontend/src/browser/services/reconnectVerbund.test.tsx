/**
 * Modulübergreifender Echt-Verbund-Beweis (ohne gegenseitige Modul-Mocks):
 *
 * `client.ts` ↔ `transport.ts` ↔ `authStore.ts` ↔ `sitzung.ts` ↔
 * `useBildquelle.ts` ↔ `vaultStore.ts` ↔ `VaultView.tsx` ↔ `useWebSocket.ts`
 *
 * Nur die reine System-/Netzwerk-Grenze (`fetch`, Tauri-Keyring `invoke`, `WebSocket`,
 * `URL.createObjectURL`) wird durch ein zustandsbehaftetes Fake-Backend bedient.
 */
import { act, fireEvent, render, renderHook, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

type BackendMode = 'online' | '502' | 'down'

function makeJwt(seq: number): string {
  const payload = btoa(JSON.stringify({ exp: Math.floor(Date.now() / 1000) + 900, seq }))
  return `hdr.${payload}.sig`
}

const infra = vi.hoisted(() => ({
  mode: 'online' as BackendMode,
  keyringRefreshToken: 'rt-1' as string | null,
  activeRefreshToken: 'rt-1',
  activeAccessToken: 'hdr.initial.sig',
  rotation: 1,
  refreshAttempts: 0,
  syncCalls: 0,
  avatarCalls: 0,
  heartbeatCalls: 0,
  lastVaultAuth: null as string | null,
}))

vi.mock('@tauri-apps/api/core', () => ({
  invoke: vi.fn(async (cmd: string, args?: { token?: string }) => {
    if (cmd === 'konfig_laden') {
      return { backend_url: 'https://panel.example', eingerichtet: true }
    }
    if (cmd === 'refresh_token_laden') {
      return infra.keyringRefreshToken
    }
    if (cmd === 'refresh_token_speichern') {
      infra.keyringRefreshToken = args?.token ?? null
      return null
    }
    if (cmd === 'refresh_token_loeschen') {
      infra.keyringRefreshToken = null
      return null
    }
    return null
  }),
}))

import { api } from '@/api/client'
import { setRuntimeApiUrl } from '@/config/api'
import { istAngemeldet, setzeAccessToken, transportEinrichten } from '@/desktop/transport'
import { VaultView } from '@/desktop/vault/VaultView'
import { useVaultStore } from '@/desktop/vault/vaultStore'
import { useBildquelle } from '@/hooks/useBildquelle'
import { useWebSocket } from '@/hooks/useWebSocket'
import i18n from '@/i18n'
import { useAuthStore } from '@/stores/authStore'
import { istGekoppelt, useSitzung, useSitzungsLauf } from './sitzung'

class VerbundFakeWebSocket {
  static OPEN = 1
  static CONNECTING = 0
  static CLOSING = 2
  static CLOSED = 3
  static instances: VerbundFakeWebSocket[] = []

  url: string
  protocols?: string | string[]
  readyState = VerbundFakeWebSocket.CONNECTING
  onopen: (() => void) | null = null
  onmessage: ((ev: { data: string }) => void) | null = null
  onclose: ((ev: { code: number; reason?: string }) => void) | null = null
  onerror: (() => void) | null = null

  constructor(url: string, protocols?: string | string[]) {
    this.url = url
    this.protocols = protocols
    VerbundFakeWebSocket.instances.push(this)
    if (infra.mode === 'online') {
      queueMicrotask(() => {
        if (this.readyState === VerbundFakeWebSocket.CONNECTING) {
          this.readyState = VerbundFakeWebSocket.OPEN
          this.onopen?.()
        }
      })
    } else {
      setTimeout(() => {
        if (this.readyState === VerbundFakeWebSocket.CONNECTING) {
          this.readyState = VerbundFakeWebSocket.CLOSED
          this.onclose?.({ code: 1006 })
        }
      }, 20)
    }
  }

  send(): void {}

  close(code = 1000): void {
    this.readyState = VerbundFakeWebSocket.CLOSED
    this.onclose?.({ code })
  }

  simulateDrop(code = 1006): void {
    this.readyState = VerbundFakeWebSocket.CLOSED
    this.onclose?.({ code })
  }
}

function jsonResp(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText: status === 502 ? 'Bad Gateway' : 'OK',
    headers: new Headers({ 'Content-Type': 'application/json' }),
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as unknown as Response
}

async function handleFakeFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
  const headers = new Headers(init?.headers)
  const authHeader = headers.get('Authorization')

  if (infra.mode === 'down') {
    if (url.includes('/api/auth/refresh')) infra.refreshAttempts += 1
    throw new TypeError('Failed to fetch')
  }
  if (infra.mode === '502') {
    if (url.includes('/api/auth/refresh')) infra.refreshAttempts += 1
    return {
      ok: false,
      status: 502,
      statusText: 'Bad Gateway',
      headers: new Headers({ 'Content-Type': 'text/plain' }),
      text: async () => 'Bad Gateway',
      json: async () => ({ detail: 'Bad Gateway' }),
    } as unknown as Response
  }

  if (url.endsWith('/api/auth/refresh')) {
    infra.refreshAttempts += 1
    const rawBody = typeof init?.body === 'string' ? init.body : '{}'
    const parsed = JSON.parse(rawBody) as { refresh_token?: string }
    if (!parsed.refresh_token || parsed.refresh_token !== infra.activeRefreshToken) {
      return jsonResp(401, { detail: 'invalid refresh' })
    }
    infra.rotation += 1
    infra.activeRefreshToken = `rt-${infra.rotation}`
    infra.activeAccessToken = makeJwt(infra.rotation)
    return jsonResp(200, {
      access_token: infra.activeAccessToken,
      refresh_token: infra.activeRefreshToken,
      token_type: 'bearer',
    })
  }

  if (url.endsWith('/api/auth/me')) {
    if (authHeader !== `Bearer ${infra.activeAccessToken}`) {
      return jsonResp(401, { detail: 'unauthorized' })
    }
    return jsonResp(200, {
      id: 7,
      username: 'maik',
      email: 'maik@example.com',
      avatar_url: '/api/auth/avatar/smartcard-live.png',
      permissions: [],
      roles: [],
    })
  }

  if (url.includes('/api/auth/avatar/')) {
    infra.avatarCalls += 1
    if (authHeader !== `Bearer ${infra.activeAccessToken}`) {
      return jsonResp(401, { detail: 'unauthorized' })
    }
    return {
      ok: true,
      status: 200,
      statusText: 'OK',
      headers: new Headers({ 'Content-Type': 'image/png' }),
      blob: async () => new Blob(['png-data'], { type: 'image/png' }),
    } as unknown as Response
  }

  if (url.endsWith('/api/auth/devices/heartbeat')) {
    infra.heartbeatCalls += 1
    return jsonResp(200, { ok: true })
  }

  if (url.endsWith('/api/vault/sync')) {
    infra.syncCalls += 1
    infra.lastVaultAuth = authHeader
    if (authHeader !== `Bearer ${infra.activeAccessToken}`) {
      return jsonResp(401, { detail: 'unauthorized' })
    }
    return jsonResp(200, {
      server_revision: 5,
      entries: [],
      has_more: false,
    })
  }

  if (url.endsWith('/api/vault/salt')) {
    if (authHeader !== `Bearer ${infra.activeAccessToken}`) {
      return jsonResp(401, { detail: 'unauthorized' })
    }
    return jsonResp(200, {
      has_vault: true,
      bucket_id: 'b'.repeat(64),
      kdf_version: 2,
      kdf_salt: 'AAAA',
    })
  }

  if (url.includes('/api/vault/hint')) {
    return jsonResp(200, { has_hint: false })
  }

  if (url.endsWith('/api/settings/public') || url.endsWith('/api/ping')) {
    return jsonResp(200, { ok: true })
  }

  return jsonResp(200, {})
}

describe('Echt-Verbund: Pontis + Avatar + Tresor + WebSocket über Ausfall und Neustart', () => {
  const origWebSocket = globalThis.WebSocket
  const origCreateObjectUrl = URL.createObjectURL
  const origRevokeObjectUrl = URL.revokeObjectURL
  let blobSeq = 0

  beforeEach(async () => {
    vi.useFakeTimers()
    ;(window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {}
    infra.mode = 'online'
    infra.keyringRefreshToken = 'rt-1'
    infra.activeRefreshToken = 'rt-1'
    infra.activeAccessToken = makeJwt(1)
    infra.rotation = 1
    infra.refreshAttempts = 0
    infra.syncCalls = 0
    infra.avatarCalls = 0
    infra.heartbeatCalls = 0
    infra.lastVaultAuth = null

    blobSeq = 0
    VerbundFakeWebSocket.instances = []
    globalThis.WebSocket = VerbundFakeWebSocket as unknown as typeof WebSocket
    URL.createObjectURL = vi.fn(() => `blob:smartcard-${++blobSeq}`)
    URL.revokeObjectURL = vi.fn()

    setRuntimeApiUrl('https://panel.example')
    transportEinrichten()
    setzeAccessToken(null)
    useSitzung.setState({ stand: 'pruefen', adresse: null })
    useAuthStore.setState({ user: null, isAuthenticated: false })
    useVaultStore.setState({
      isInitialized: true,
      isUnlocked: true,
      isDeviceAuthorized: true,
      hasHint: false,
      userKey: {} as CryptoKey,
      bucketId: 'b'.repeat(64),
      syncStatus: 'synced',
      zurueckgesetzt: false,
      items: [],
      searchQuery: '',
    })
    vi.stubGlobal('fetch', vi.fn(handleFakeFetch))
    // Setzt den internen Offline-Merker von client.ts sauber ueber einen Online-Request zurueck.
    await api('/ping').catch(() => {})
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
    globalThis.WebSocket = origWebSocket
    URL.createObjectURL = origCreateObjectUrl
    URL.revokeObjectURL = origRevokeObjectUrl
    delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__
    setRuntimeApiUrl(null)
    setzeAccessToken(null)
  })

  it('erholt sich nach 502 + 15 Fehlzyklen vollautomatisch: Kopplung bleibt fest, Smartcard-Avatar, Tresor und WebSocket laufen wieder', async () => {
    const avatarPath = `/api/auth/avatar/smartcard-live.png?t=${Date.now()}`
    const { result } = renderHook(() => {
      useSitzungsLauf()
      const stand = useSitzung((s) => s.stand)
      const user = useAuthStore((s) => s.user)
      const avatar = useBildquelle(user ? avatarPath : null)
      const ws = useWebSocket({
        buildUrl: () => '/api/social/ws',
        onMessage: () => {},
        reconnect: { delaysMs: [5000], jitter: false },
      })
      return { stand, user, avatar, ws }
    })

    // 1. Online-Start: alles verbunden, Avatar geladen, WS live.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(20)
    })
    expect(result.current.stand).toBe('an')
    expect(result.current.user?.avatar_url).toContain('/api/auth/avatar/smartcard-live.png')
    expect(result.current.avatar.quelle).toBe('blob:smartcard-1')
    expect(result.current.avatar.fehlgeschlagen).toBe(false)
    expect(result.current.ws.status).toBe('live')

    // 2. Backend geht in 502 (Caddy während Backend-Neustart): msm:network-offline -> Pontis offline (bleibt gekoppelt!).
    infra.mode = '502'
    await expect(api('/ping')).rejects.toBeTruthy()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(useSitzung.getState().stand).toBe('offline')
    expect(istGekoppelt(useSitzung.getState().stand)).toBe(true)

    // 3. Während des Ausfalls: Tresor fiel auf syncStatus='error', zweiter Avatar scheitert, WS verliert 14x Verbindung (> altes Limit 10!).
    infra.mode = 'down'
    act(() => {
      useVaultStore.setState({ syncStatus: 'error', zurueckgesetzt: false })
    })
    const ausfallAvatarPath = `/api/auth/avatar/smartcard-outage.png?t=${Date.now()}`
    const { result: ausfallAvatar } = renderHook(() => useBildquelle(ausfallAvatarPath))

    for (let i = 0; i < 15; i++) {
      const wsNow = VerbundFakeWebSocket.instances[VerbundFakeWebSocket.instances.length - 1]
      if (wsNow && wsNow.readyState !== VerbundFakeWebSocket.CLOSED) {
        act(() => wsNow.simulateDrop(1006))
      }
      await act(async () => {
        await vi.advanceTimersByTimeAsync(20_000)
      })
    }

    expect(infra.refreshAttempts).toBeGreaterThanOrEqual(15)
    expect(VerbundFakeWebSocket.instances.length).toBeGreaterThan(12)
    expect(useSitzung.getState().stand).toBe('offline')
    expect(istGekoppelt(useSitzung.getState().stand)).toBe(true)
    expect(ausfallAvatar.current.fehlgeschlagen).toBe(true)
    expect(ausfallAvatar.current.quelle).toBeNull()
    expect(result.current.ws.status).not.toBe('failed')

    // 4. Backend ist wieder erreichbar -> nächster Reconnect-Takt heilt Kette komplett ohne Neukopplung!
    const syncVorher = infra.syncCalls
    let restoredCount = 0
    const countRestored = () => {
      restoredCount += 1
    }
    window.addEventListener('msm:session-restored', countRestored)
    infra.mode = 'online'
    await act(async () => {
      await vi.advanceTimersByTimeAsync(20_100)
      await Promise.resolve()
      await Promise.resolve()
    })
    window.removeEventListener('msm:session-restored', countRestored)

    expect(restoredCount).toBeGreaterThanOrEqual(1)
    expect(useSitzung.getState().stand).toBe('an')
    expect(infra.keyringRefreshToken).toBe(infra.activeRefreshToken)
    expect(istAngemeldet()).toBe(true)
    expect(infra.syncCalls).toBeGreaterThan(syncVorher)
    expect(useVaultStore.getState().syncStatus).toBe('synced')
    expect(infra.lastVaultAuth).toBe(`Bearer ${infra.activeAccessToken}`)
    expect(ausfallAvatar.current.fehlgeschlagen).toBe(false)
    expect(ausfallAvatar.current.quelle).toMatch(/^blob:smartcard-/)
    expect(result.current.ws.status).toBe('live')
  })

  it('stellt bei Klick auf Erneut-versuchen im Tresor die Sitzung wieder her und gleicht anschließend ab', async () => {
    renderHook(() => useSitzungsLauf())
    await act(async () => {
      await vi.advanceTimersByTimeAsync(20)
    })
    expect(useSitzung.getState().stand).toBe('an')

    // Sitzung und Tresor geraten in den Offline-/Fehlerzustand.
    infra.mode = 'down'
    act(() => {
      window.dispatchEvent(new CustomEvent('msm:network-offline'))
      setzeAccessToken(null)
      useVaultStore.setState({ syncStatus: 'offline' })
    })
    expect(useSitzung.getState().stand).toBe('offline')

    render(<VaultView />)
    const retryBtn = screen.getByRole('button', { name: i18n.t('common.retry') })

    // Backend ist wieder da; Nutzer klickt im Tresor sofort auf "Erneut versuchen".
    infra.mode = 'online'
    const syncVorher = infra.syncCalls
    await act(async () => {
      fireEvent.click(retryBtn)
      await vi.advanceTimersByTimeAsync(20)
    })

    expect(useSitzung.getState().stand).toBe('an')
    expect(istAngemeldet()).toBe(true)
    expect(infra.lastVaultAuth).toBe(`Bearer ${infra.activeAccessToken}`)
    expect(infra.syncCalls).toBeGreaterThan(syncVorher)
    expect(useVaultStore.getState().syncStatus).toBe('synced')
  })
})

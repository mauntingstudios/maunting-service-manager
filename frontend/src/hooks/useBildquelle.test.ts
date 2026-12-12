import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const apiMocks = vi.hoisted(() => ({
  apiStream: vi.fn(),
}))

vi.mock('@/api/client', async (orig) => ({
  ...(await orig<typeof import('@/api/client')>()),
  apiStream: apiMocks.apiStream,
}))

import { useBildquelle } from './useBildquelle'

describe('useBildquelle', () => {
  beforeEach(() => {
    ;(window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {}
    apiMocks.apiStream.mockReset()
    if (!URL.createObjectURL) {
      URL.createObjectURL = vi.fn(() => 'blob:mock-url')
    }
    if (!URL.revokeObjectURL) {
      URL.revokeObjectURL = vi.fn()
    }
  })

  afterEach(() => {
    delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__
    vi.restoreAllMocks()
  })

  it('lädt fehlgeschlagene interne Bilder bei msm:session-restored automatisch neu (Smartcard-Avatar)', async () => {
    let versuch = 0
    apiMocks.apiStream.mockImplementation(async () => {
      versuch += 1
      if (versuch === 1) {
        return { ok: false, status: 401 } as Response
      }
      return {
        ok: true,
        status: 200,
        blob: async () => new Blob(['png'], { type: 'image/png' }),
      } as unknown as Response
    })
    vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:avatar-recovered')

    const pfad = `/api/auth/avatar/test-${Date.now()}`
    const { result } = renderHook(() => useBildquelle(pfad))

    await vi.waitFor(() => {
      expect(result.current.fehlgeschlagen).toBe(true)
    })
    expect(result.current.quelle).toBeNull()

    await act(async () => {
      window.dispatchEvent(new CustomEvent('msm:session-restored'))
    })

    await vi.waitFor(() => {
      expect(result.current.quelle).toBe('blob:avatar-recovered')
    })
    expect(result.current.fehlgeschlagen).toBe(false)
    expect(apiMocks.apiStream).toHaveBeenCalledTimes(2)
  })

  it('lädt fehlgeschlagene direkte Bilder nach msm:network-online neu', async () => {
    delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__
    const resolveUrl = vi.fn((p: string) => `https://cdn.example${p}`)
    const pfad = `/api/auth/avatar/direct-${Date.now()}`

    const { result } = renderHook(() => useBildquelle(pfad, resolveUrl))
    expect(result.current.quelle).toBe(`https://cdn.example${pfad}`)
    expect(result.current.fehlgeschlagen).toBe(false)

    act(() => {
      result.current.bildFehler()
    })
    expect(result.current.fehlgeschlagen).toBe(true)

    act(() => {
      window.dispatchEvent(new CustomEvent('msm:network-online'))
    })

    await vi.waitFor(() => {
      expect(result.current.fehlgeschlagen).toBe(false)
    })
  })

  it('bindet den Recovery-Zähler an den jeweiligen Pfad und verändert data:-/blob:-URLs niemals', async () => {
    delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__
    const resolveUrl = vi.fn((p: string) => p)
    const pfadA = `/api/servers/1/wallpaper?v=1`
    const pfadB = `/api/servers/2/wallpaper?v=9`

    const { result, rerender } = renderHook(
      ({ p }: { p: string }) => useBildquelle(p, resolveUrl),
      { initialProps: { p: pfadA } },
    )

    act(() => {
      result.current.bildFehler()
    })
    await vi.waitFor(() => {
      expect(result.current.fehlgeschlagen).toBe(true)
    })

    act(() => {
      window.dispatchEvent(new CustomEvent('msm:network-online'))
    })
    expect(result.current.quelle).toBe(`${pfadA}&versuch=2`)

    // Pfadwechsel auf B darf kein ?versuch=2 von A erben
    rerender({ p: pfadB })
    expect(result.current.quelle).toBe(pfadB)

    // data:- und blob:-URLs dürfen auch nach vorheriger Recovery oder nach Fehler + online kein ?versuch= erhalten
    const dataUrl = 'data:image/png;base64,iVBORw0KGgo='
    rerender({ p: dataUrl })
    expect(result.current.quelle).toBe(dataUrl)

    const blobUrl = 'blob:https://example.test/1234'
    rerender({ p: blobUrl })
    expect(result.current.quelle).toBe(blobUrl)

    act(() => {
      result.current.bildFehler()
    })
    expect(result.current.fehlgeschlagen).toBe(true)
    act(() => {
      window.dispatchEvent(new Event('online'))
    })
    expect(result.current.quelle).toBeNull()
  })
})

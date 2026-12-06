import { render, screen, fireEvent, act } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { useAuthStore } from '@/stores/authStore'
import { OfflineBanner } from './OfflineBanner'

describe('OfflineBanner', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('de')
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('ist unsichtbar wenn online', () => {
    const { container } = render(<OfflineBanner />)
    expect(container).toBeEmptyDOMElement()
  })

  it('wird sichtbar bei msm:network-offline und verschwindet bei msm:network-online', () => {
    render(<OfflineBanner />)

    act(() => {
      window.dispatchEvent(new CustomEvent('msm:network-offline'))
    })

    expect(screen.getByRole('status')).toBeInTheDocument()
    expect(screen.getByText('Offline')).toBeInTheDocument()
    expect(screen.getByText('Erneut versuchen')).toBeInTheDocument()

    act(() => {
      window.dispatchEvent(new CustomEvent('msm:network-online'))
    })

    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('löst bei Klick auf Erneut versuchen einen Health-Ping aus und feuert Online-Event nur bei Erfolg', async () => {
    render(<OfflineBanner />)

    act(() => {
      window.dispatchEvent(new CustomEvent('msm:network-offline'))
    })

    const onlineListener = vi.fn()
    window.addEventListener('msm:network-online', onlineListener)

    try {
      // 1. Health-Ping schlägt fehl -> kein Online-Event
      const fetchSpy = vi.spyOn(globalThis, 'fetch').mockRejectedValueOnce(new Error('Connection refused'))
      const retryBtn = screen.getByRole('button', { name: /erneut versuchen/i })

      await act(async () => {
        fireEvent.click(retryBtn)
      })
      expect(fetchSpy).toHaveBeenCalledWith(expect.stringContaining('/api/health'), expect.any(Object))
      expect(onlineListener).not.toHaveBeenCalled()
      expect(screen.getByRole('status')).toBeInTheDocument()

      // 2. Health-Ping erfolgreich (200 OK) -> Online-Event wird gefeuert
      fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify({ status: 'ok' }), { status: 200 }))
      await act(async () => {
        fireEvent.click(retryBtn)
      })
      expect(onlineListener).toHaveBeenCalledTimes(1)
    } finally {
      window.removeEventListener('msm:network-online', onlineListener)
    }
  })

  it('probiert im Offline-Zustand ohne Versuchslimit automatisch weiter und ruft bei Erfolg checkAuth auf', async () => {
    vi.useFakeTimers()
    const checkAuthSpy = vi.spyOn(useAuthStore.getState(), 'checkAuth').mockResolvedValue(undefined)
    let versuch = 0
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => {
      versuch += 1
      if (versuch <= 13) {
        throw new Error('offline')
      }
      return new Response(JSON.stringify({ status: 'ok' }), { status: 200 })
    })

    render(<OfflineBanner />)
    act(() => {
      window.dispatchEvent(new CustomEvent('msm:network-offline'))
    })
    expect(screen.getByRole('status')).toBeInTheDocument()

    // 13 fehlgeschlagene Takte -> Banner bleibt sichtbar und gibt nie auf
    for (let i = 0; i < 13; i++) {
      await act(async () => {
        await vi.advanceTimersByTimeAsync(15_000)
      })
    }
    expect(fetchSpy.mock.calls.length).toBeGreaterThanOrEqual(13)
    expect(screen.getByRole('status')).toBeInTheDocument()

    // 14. Takt gelingt -> Online-Event, checkAuth und Banner verschwindet
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15_000)
    })
    expect(checkAuthSpy).toHaveBeenCalled()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('bricht ein hängendes /health-Probe nach 8s per Abort ab, damit der 15s-Takt nicht dauerhaft blockiert', async () => {
    vi.useFakeTimers()
    const checkAuthSpy = vi.spyOn(useAuthStore.getState(), 'checkAuth').mockResolvedValue(undefined)
    let aufruf = 0
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation((_url, init) => {
      aufruf += 1
      if (aufruf === 1) {
        return new Promise((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => {
            reject(new DOMException('Aborted', 'AbortError'))
          })
        })
      }
      return Promise.resolve(new Response(JSON.stringify({ status: 'ok' }), { status: 200 }))
    })

    render(<OfflineBanner />)
    act(() => {
      window.dispatchEvent(new CustomEvent('msm:network-offline'))
    })

    // Erster Takt (15s) startet hängendes fetch
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15_000)
    })
    expect(fetchSpy).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('button', { name: /erneut versuchen/i })).toBeDisabled()

    // Nach 8s (t=23s) greift AbortController und entsperrt den Retry-Zustand wieder
    await act(async () => {
      await vi.advanceTimersByTimeAsync(8_000)
    })
    expect(screen.getByRole('button', { name: /erneut versuchen/i })).not.toBeDisabled()

    // Nächster 15s-Takt (t=30s) kommt wieder durch, schließt das Banner und ruft checkAuth auf
    await act(async () => {
      await vi.advanceTimersByTimeAsync(7_000)
    })
    expect(fetchSpy).toHaveBeenCalledTimes(2)
    expect(checkAuthSpy).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })
})

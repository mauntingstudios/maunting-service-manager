import { useCallback, useEffect, useRef, useState } from 'react'
import { WifiOff, RotateCcw } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useIsOnline } from '@/hooks/useIsOnline'
import { apiUrl } from '@/config/api'
import { useAuthStore } from '@/stores/authStore'
import { sitzungNeuVerbinden } from '@/desktop/transport'

const OFFLINE_PROBE_INTERVAL_MS = 15_000
const OFFLINE_PROBE_TIMEOUT_MS = 8_000

export function OfflineBanner() {
  const isOnline = useIsOnline()
  const { t } = useTranslation()
  const [retrying, setRetrying] = useState(false)
  const retryingRef = useRef(false)
  const activeProbeRef = useRef<AbortController | null>(null)
  const mountedRef = useRef(true)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      activeProbeRef.current?.abort()
      activeProbeRef.current = null
    }
  }, [])

  const handleRetry = useCallback(async () => {
    if (typeof window === 'undefined' || retryingRef.current) return
    retryingRef.current = true
    setRetrying(true)
    const ctrl = new AbortController()
    activeProbeRef.current = ctrl
    const timeoutId = window.setTimeout(() => ctrl.abort(), OFFLINE_PROBE_TIMEOUT_MS)
    try {
      const res = await fetch(apiUrl('/health'), { cache: 'no-store', signal: ctrl.signal })
      if (res.ok) {
        window.dispatchEvent(new CustomEvent('msm:network-online'))
        const istTauri = '__TAURI_INTERNALS__' in window || '__TAURI__' in window
        if (istTauri) {
          void sitzungNeuVerbinden().catch(() => false)
        } else {
          void useAuthStore.getState().checkAuth().catch(() => {})
        }
      }
    } catch {
      // Weiter offline; Banner bleibt sichtbar.
    } finally {
      window.clearTimeout(timeoutId)
      if (activeProbeRef.current === ctrl) {
        activeProbeRef.current = null
      }
      retryingRef.current = false
      if (mountedRef.current) {
        setRetrying(false)
      }
    }
  }, [])

  useEffect(() => {
    if (isOnline || typeof window === 'undefined') return
    const beiSichtbarkeit = () => {
      if (document.visibilityState === 'visible') {
        void handleRetry()
      }
    }
    const beiOnline = () => {
      void handleRetry()
    }
    const timer = window.setInterval(() => {
      void handleRetry()
    }, OFFLINE_PROBE_INTERVAL_MS)
    window.addEventListener('online', beiOnline)
    document.addEventListener('visibilitychange', beiSichtbarkeit)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('online', beiOnline)
      document.removeEventListener('visibilitychange', beiSichtbarkeit)
    }
  }, [isOnline, handleRetry])

  if (isOnline) {
    return null
  }

  return (
    <div
      role="status"
      aria-live="polite"
      className="bg-status-destructive text-on-destructive px-4 py-2 flex items-center justify-between text-xs font-medium z-30 shadow-md animate-fade-in"
    >
      <div className="flex items-center gap-2">
        <WifiOff className="w-4 h-4 shrink-0" />
        <span>{t('common.offline')}</span>
      </div>
      <button
        type="button"
        disabled={retrying}
        onClick={() => void handleRetry()}
        className="flex items-center gap-1.5 px-2 py-1 rounded bg-black/20 hover:bg-black/30 disabled:opacity-60 active:scale-95 transition-all text-xs cursor-pointer"
      >
        <RotateCcw className={`w-3.5 h-3.5 ${retrying ? 'animate-spin' : ''}`} />
        <span>{t('common.retry')}</span>
      </button>
    </div>
  )
}

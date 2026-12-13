import { useEffect, useState } from 'react'

export function isReducedMotionActive(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return false
  }
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

export function applyReducedMotionStaticParam(
  url: string | null | undefined,
  reducedMotion: boolean,
): string | null {
  if (!url) return null
  if (!reducedMotion) return url
  if (url.startsWith('blob:') || url.startsWith('data:')) return url
  if (/[?&]static=1(?:&|$)/.test(url)) return url
  return `${url}${url.includes('?') ? '&' : '?'}static=1`
}

export function useReducedMotionUrl(url: string | null | undefined): string | null {
  const [reduced, setReduced] = useState<boolean>(isReducedMotionActive)

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
      return
    }
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)')
    setReduced(mq.matches)
    const onChange = (event: MediaQueryListEvent) => setReduced(event.matches)
    if (typeof mq.addEventListener === 'function') {
      mq.addEventListener('change', onChange)
      return () => mq.removeEventListener('change', onChange)
    }
    mq.addListener(onChange)
    return () => mq.removeListener(onChange)
  }, [])

  return applyReducedMotionStaticParam(url, reduced)
}

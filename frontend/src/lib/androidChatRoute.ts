import { useEffect } from 'react'
import { still } from './still'

export interface OpenChatDetail {
  route?: unknown
  chatType?: unknown
  chatId?: unknown
}

export interface MsmRandMitChat {
  chatRouteAngefordertVerbrauchen?: () => string | null
}

/**
 * Normalisiert und begrenzt Android-Push-/Intent-Ziele strikt auf erlaubte
 * `/chat`-Routen, damit fremde oder injizierte Ziele nie navigiert werden.
 */
export function parseErlaubteChatRoute(detail?: OpenChatDetail | string | null): string | null {
  if (typeof detail === 'string') {
    const trimmed = detail.trim()
    if (!trimmed || trimmed.includes('://') || trimmed.includes('\\') || /[\s\u0000-\u001f]/.test(trimmed)) {
      return null
    }
    return trimmed === '/chat' || trimmed.startsWith('/chat?') ? trimmed : null
  }
  if (!detail || typeof detail !== 'object') return null
  if (typeof detail.route === 'string') {
    return parseErlaubteChatRoute(detail.route)
  }
  const chatType = typeof detail.chatType === 'string' ? detail.chatType.trim() : ''
  if (chatType === 'direct' || chatType === 'group') {
    const chatId = typeof detail.chatId === 'number' && Number.isInteger(detail.chatId) ? detail.chatId : 0
    return chatId > 0 ? `/chat?type=${chatType}&id=${chatId}` : '/chat'
  }
  return null
}

/**
 * Verdrahtet `msm:open-chat` und das Cold-Start-Abrufen via `MsmRand` fuer
 * Android-Benachrichtigungen, solange Messenger-Navigation erlaubt ist.
 */
export function useAndroidChatOpen(
  aktiv: boolean,
  darfChatOeffnen: boolean,
  navigate: (route: string) => void,
): void {
  useEffect(() => {
    if (!aktiv || !darfChatOeffnen) return
    const msmRand = () => (window as unknown as { MsmRand?: MsmRandMitChat }).MsmRand

    const oeffneChat = (event: Event) => {
      const custom = event as CustomEvent<OpenChatDetail>
      let gespeichert: string | null = null
      try {
        gespeichert = msmRand()?.chatRouteAngefordertVerbrauchen?.() ?? null
      } catch (err) {
        still(err, 'useAndroidChatOpen.verbrauchen')
      }
      const ziel =
        parseErlaubteChatRoute(custom.detail) ??
        parseErlaubteChatRoute(gespeichert)
      if (ziel) navigate(ziel)
    }

    window.addEventListener('msm:open-chat', oeffneChat)
    try {
      const kaltstartRoute = parseErlaubteChatRoute(
        msmRand()?.chatRouteAngefordertVerbrauchen?.() ?? null,
      )
      if (kaltstartRoute) navigate(kaltstartRoute)
    } catch (err) {
      still(err, 'useAndroidChatOpen.kaltstart')
    }
    return () => window.removeEventListener('msm:open-chat', oeffneChat)
  }, [aktiv, darfChatOeffnen, navigate])
}

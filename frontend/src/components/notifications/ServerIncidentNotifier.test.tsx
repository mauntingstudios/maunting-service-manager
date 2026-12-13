/**
 * Bis 09/2026 verschickte das Backend `achievement_unlocked`, und niemand
 * hörte zu: neue Abzeichen sah nur, wer die Liste selbst öffnete.
 */

import { act, render, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/api/client', () => ({ api: vi.fn().mockResolvedValue([]) }))
vi.mock('@/lib/benachrichtigung', () => ({
  sendeGeraeteBenachrichtigung: vi.fn(),
  pruefeUndFrageGeraeteBerechtigung: vi.fn().mockResolvedValue(false),
}))
vi.mock('@/services/pushAbo', () => ({ abonniere: vi.fn(), kuendige: vi.fn() }))
vi.mock('@/services/mailboxPush', () => ({ kuendigeMailboxPush: vi.fn().mockResolvedValue(undefined) }))
// Ein Wecksignal darf keinen Umschlag erzeugen. Der Stellvertreter zählt nur;
// eine Quittung entsteht erst nach dem Öffnen und Prüfen des Chiffretexts.
const relais = vi.hoisted(() => ({ relayE2eeEnvelope: vi.fn() }))
const krypto = vi.hoisted(() => ({ entpackeChatNutzlast: vi.fn(async () => ({})) }))
const quittung = vi.hoisted(() => ({ ackChatMessages: vi.fn(async () => ({ ok: true })) }))
vi.mock('@/api/social', async (importOriginal) => {
  const echt = await importOriginal<typeof import('@/api/social')>()
  return { ...echt, relayE2eeEnvelope: relais.relayE2eeEnvelope, ...quittung }
})
vi.mock('@/services/chatKrypto', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/chatKrypto')>()),
  ...krypto,
}))
vi.mock('@/lib/offlineSync', () => ({
  loadCalendarEventsOfflineFirst: vi.fn().mockResolvedValue({ events: [], isOffline: false }),
  loadNotesOfflineFirst: vi.fn().mockResolvedValue({ notes: [], isOffline: false }),
}))
const nachrichtenStore = vi.hoisted(() => ({
  chime: vi.fn(),
  zustand: {
    syncBlockedFromBackend: vi.fn().mockResolvedValue(undefined),
    syncMailboxDirectoryFromBackend: vi.fn().mockResolvedValue(undefined),
    mailboxDirectory: {} as Record<string, { name: string; isGroup?: boolean; userId?: number }>,
    activeMailboxId: null as string | null,
    isMuted: (_mid: string) => false,
    isBlocked: (_userId: number) => false,
    incrementUnread: vi.fn(),
  },
}))

vi.mock('@/stores/messengerNotificationStore', () => ({
  useMessengerNotificationStore: { getState: () => nachrichtenStore.zustand },
  playNotificationChime: nachrichtenStore.chime,
  chimeEntsperren: vi.fn(),
}))

import { api } from '@/api/client'
import { ServerIncidentNotifier } from './ServerIncidentNotifier'
import { sendeGeraeteBenachrichtigung } from '@/lib/benachrichtigung'
import { useMessengerSperre } from '@/services/messengerSperre'
import { useAuthStore } from '@/stores/authStore'
import { useToastStore } from '@/stores/toastStore'

describe('ServerIncidentNotifier — Errungenschaften', () => {
  beforeEach(() => {
    useToastStore.getState().clearAll()
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 5, username: 'anna', device_notifications: true } as never,
    })
  })

  afterEach(() => {
    useAuthStore.setState({ isAuthenticated: false, user: null })
  })

  it('zeigt eine Freischaltung als Toast', async () => {
    render(<ServerIncidentNotifier />)
    await act(async () => {
      window.dispatchEvent(
        new CustomEvent('msm:sync-event', {
          detail: {
            type: 'achievement_unlocked',
            achievement: { id: 'terminal_commander', title: 'Terminal Commander', points: 30 },
          },
        }),
      )
    })
    const meldungen = useToastStore.getState().toasts.map((t) => t.message)
    expect(meldungen.some((m) => m.includes('Terminal Commander') && m.includes('+30'))).toBe(true)
  })

  it('schweigt bei einem Ereignis ohne Titel', async () => {
    render(<ServerIncidentNotifier />)
    await act(async () => {
      window.dispatchEvent(new CustomEvent('msm:sync-event', { detail: { type: 'achievement_unlocked' } }))
    })
    expect(useToastStore.getState().toasts).toHaveLength(0)
  })
})

describe('ServerIncidentNotifier — Vorfälle & Persistenz', () => {
  beforeEach(() => {
    localStorage.clear()
    sessionStorage.clear()
    useToastStore.getState().clearAll()
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 5, username: 'anna', device_notifications: true } as never,
    })
  })

  afterEach(() => {
    useAuthStore.setState({ isAuthenticated: false, user: null })
    localStorage.clear()
    sessionStorage.clear()
    vi.mocked(api).mockReset().mockResolvedValue([])
  })

  it('zeigt einen Vorfall als Toast und speichert ihn konto-gebunden im localStorage', async () => {
    vi.mocked(api).mockImplementation(async (path: string) => {
      if (path === '/system/incident-alerts') {
        return [
          {
            id: 101,
            uuid: 'inc-uuid-1',
            server_id: 1,
            server_name: 'Hightail Server',
            title: 'Autopilot: process_not_running',
            description: 'Der Prozess läuft nicht',
            type: 'process_not_running',
            severity: 'critical',
            timestamp: new Date().toISOString(),
          },
        ]
      }
      return []
    })

    const { unmount } = render(<ServerIncidentNotifier />)
    await waitFor(() => {
      const toasts = useToastStore.getState().toasts
      expect(toasts.some((t) => t.message.includes('Hightail Server'))).toBe(true)
    })

    // Im localStorage unter dem kontobezogenen Schlüssel hinterlegt
    const stored = JSON.parse(localStorage.getItem('msm_alerted_incidents_user_5') || '[]')
    expect(stored).toContain('inc-uuid-1')

    // Toast-Store leeren
    useToastStore.getState().clearAll()
    unmount()

    // Erneuter Mount (z.B. Tab-Neuladen oder neuer App-Start): kein erneuter Toast!
    render(<ServerIncidentNotifier />)
    await new Promise((r) => setTimeout(r, 50))
    expect(useToastStore.getState().toasts).toHaveLength(0)
  })

  it('isoliert gemeldete Vorfälle pro Benutzerkonto (AGENTS.md Regel 50)', async () => {
    // Vorfall bereits für User 5 als gesehen hinterlegt
    localStorage.setItem('msm_alerted_incidents_user_5', JSON.stringify(['inc-uuid-common']))

    // Nun meldet sich User 9 an
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 9, username: 'bob', device_notifications: true } as never,
    })

    vi.mocked(api).mockImplementation(async (path: string) => {
      if (path === '/system/incident-alerts') {
        return [
          {
            id: 102,
            uuid: 'inc-uuid-common',
            server_id: 2,
            server_name: 'DayZ Server',
            title: 'CrashLoop',
            description: 'Abgestürzt',
            type: 'CrashLoop',
            severity: 'critical',
            timestamp: new Date().toISOString(),
          },
        ]
      }
      return []
    })

    render(<ServerIncidentNotifier />)
    await waitFor(() => {
      const toasts = useToastStore.getState().toasts
      expect(toasts.some((t) => t.message.includes('DayZ Server'))).toBe(true)
    })

    // User 9 speichert es in seinem eigenen Schlüssel
    const stored9 = JSON.parse(localStorage.getItem('msm_alerted_incidents_user_9') || '[]')
    expect(stored9).toContain('inc-uuid-common')
  })
})


/**
 * Der Weg einer Chat-Nachricht — über den Hub, nicht mehr über einen eigenen
 * `if`-Zweig in dieser Datei. Was hier geprüft wird, ist genau das, was am
 * 22.10.2026 kaputt war: ein Ton je Nachricht, kein Ton im stummen Chat, keine
 * zweite Meldung für die Kopie desselben Umschlags.
 */
describe('ServerIncidentNotifier — Chat über den Hub', () => {
  const zustand = nachrichtenStore.zustand

  const nachricht = (teile: Record<string, unknown> = {}) => ({
    type: 'message_created',
    chat_type: 'direct',
    chat_id: 1,
    sender_user_id: 6,
    client_uuid: 'uuid-4711',
    ...teile,
  })

  const schicke = async (teile: Record<string, unknown> = {}) => {
    await act(async () => {
      window.dispatchEvent(new CustomEvent('msm:sync-event', { detail: nachricht(teile) }))
    })
  }

  const geprueft = (teile: Record<string, unknown> = {}) => ({
    type: 'message_created',
    message: {
      id: 4711,
      chat_type: 'direct',
      chat_id: 55,
      sender_user_id: 6,
      client_uuid: 'uuid-geprueft',
      key_version: 1,
      encrypted_payload: 'chiffrat',
      ...teile,
    },
  })

  const schickeGeprueft = async (teile: Record<string, unknown> = {}) => {
    await act(async () => {
      window.dispatchEvent(new CustomEvent('msm:sync-event', { detail: geprueft(teile) }))
    })
  }

  beforeEach(() => {
    localStorage.clear()
    sessionStorage.clear()
    useToastStore.getState().clearAll()
    nachrichtenStore.chime.mockClear()
    vi.mocked(sendeGeraeteBenachrichtigung).mockReset()
    vi.mocked(sendeGeraeteBenachrichtigung).mockResolvedValue({ weg: 'tauri', ok: true })
    zustand.mailboxDirectory = { 'direct:peer:6': { name: 'owner', isGroup: false, userId: 6 } }
    zustand.activeMailboxId = null
    zustand.isMuted = () => false
    zustand.isBlocked = () => false
    zustand.incrementUnread.mockClear()
    relais.relayE2eeEnvelope.mockClear()
    krypto.entpackeChatNutzlast.mockReset()
    krypto.entpackeChatNutzlast.mockResolvedValue({})
    quittung.ackChatMessages.mockReset()
    quittung.ackChatMessages.mockResolvedValue({ ok: true })
    useMessengerSperre.setState({ eingerichtet: false, entsperrt: false })
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 5, username: 'anna', device_notifications: true } as never,
    })
  })

  afterEach(() => {
    useAuthStore.setState({ isAuthenticated: false, user: null })
    localStorage.clear()
  })

  it('klingelt und zählt die Nachricht des Gegenübers', async () => {
    // jsdom 31 meldet den Fokus eines Fensters als „ja". Ein Fenster im
    // Hintergrund ist der Fall, den diese Zusage prüft: Ton, Zähler und eine
    // Meldung des Betriebssystems.
    vi.spyOn(document, 'hasFocus').mockReturnValue(false)
    render(<ServerIncidentNotifier />)
    await schicke()
    await waitFor(() => expect(nachrichtenStore.chime).toHaveBeenCalledTimes(1))
    expect(zustand.incrementUnread).toHaveBeenCalledWith('direct:peer:6')
    expect(sendeGeraeteBenachrichtigung).toHaveBeenCalledTimes(1)
  })

  it('quittiert eine geprüfte Direktnachricht', async () => {
    render(<ServerIncidentNotifier />)
    await schickeGeprueft({ client_uuid: 'uuid-zustellung' })

    await waitFor(() =>
      expect(quittung.ackChatMessages).toHaveBeenCalledWith('direct', 55, 4711),
    )
    expect(krypto.entpackeChatNutzlast).toHaveBeenCalledWith(
      'direct',
      55,
      'uuid-zustellung',
      6,
      1,
      'chiffrat',
    )
  })

  it('quittiert ein Wecksignal nicht', async () => {
    // Ein Wecksignal sagt nur, dass Arbeit da ist: nicht, ob der Umschlag für
    // dieses Gerät war, ob er sich öffnen ließ oder ob er überhaupt eine
    // Nachricht ist. Bis 10/2026 schickte diese Stelle trotzdem eine
    // Zustellquittung und markierte damit Ungeprüftes als zugestellt.
    render(<ServerIncidentNotifier />)
    await schicke()
    await waitFor(() => expect(nachrichtenStore.chime).toHaveBeenCalled())
    expect(relais.relayE2eeEnvelope).not.toHaveBeenCalled()
    expect(krypto.entpackeChatNutzlast).not.toHaveBeenCalled()
    expect(quittung.ackChatMessages).not.toHaveBeenCalled()
  })

  it('quittiert nicht, was sich nicht öffnen lässt', async () => {
    krypto.entpackeChatNutzlast.mockRejectedValueOnce(new Error('kein Schluessel'))
    render(<ServerIncidentNotifier />)
    await schickeGeprueft({ client_uuid: 'uuid-unlesbar' })

    await waitFor(() => expect(krypto.entpackeChatNutzlast).toHaveBeenCalled())
    await act(async () => {})
    expect(quittung.ackChatMessages).not.toHaveBeenCalled()
  })

  it('quittiert weder Gruppe noch gelöschte Nachricht', async () => {
    render(<ServerIncidentNotifier />)
    await schickeGeprueft({ chat_type: 'group', chat_id: 3, client_uuid: 'uuid-gruppe' })
    await schickeGeprueft({
      is_deleted: true,
      encrypted_payload: '',
      client_uuid: 'uuid-geloescht',
    })
    await act(async () => {})

    expect(krypto.entpackeChatNutzlast).not.toHaveBeenCalled()
    expect(quittung.ackChatMessages).not.toHaveBeenCalled()
  })

  it('quittiert nicht bei einem blockierten Absender', async () => {
    zustand.isBlocked = (id) => id === 6
    render(<ServerIncidentNotifier />)
    await schickeGeprueft({ client_uuid: 'uuid-blockiert' })
    await act(async () => {})

    expect(krypto.entpackeChatNutzlast).not.toHaveBeenCalled()
    expect(quittung.ackChatMessages).not.toHaveBeenCalled()
  })

  it('quittiert nicht bei gesperrtem Messenger', async () => {
    useMessengerSperre.setState({ eingerichtet: true, entsperrt: false })
    render(<ServerIncidentNotifier />)
    await schickeGeprueft({ client_uuid: 'uuid-gesperrt' })
    await act(async () => {})

    expect(krypto.entpackeChatNutzlast).not.toHaveBeenCalled()
    expect(quittung.ackChatMessages).not.toHaveBeenCalled()
  })

  it('quittiert nicht im offenen Chat, dort tut es der Lesepfad', async () => {
    zustand.activeMailboxId = 'direct:peer:6'
    render(<ServerIncidentNotifier />)
    await schickeGeprueft({ client_uuid: 'uuid-offen' })
    await act(async () => {})

    expect(krypto.entpackeChatNutzlast).not.toHaveBeenCalled()
    expect(quittung.ackChatMessages).not.toHaveBeenCalled()
  })

  it('klingelt für dieselbe Nachricht nicht zweimal', async () => {
    // Der Umschlag geht je Gerät einmal raus; beide Kopien tragen dieselbe
    // `client_uuid`. Bis 22.10.2026 waren das zwei Töne.
    render(<ServerIncidentNotifier />)
    await schicke({ id: 4711 })
    await schicke({ id: 4712 })
    await waitFor(() => expect(nachrichtenStore.chime).toHaveBeenCalledTimes(1))
  })

  it('schweigt in einem stummen Chat, meldet die Mailbox aber weiter', async () => {
    // Kein Ton, aber die Erwähnungswache muss von der neuen Post erfahren —
    // sonst erschiene in einer stummen Gruppe nicht einmal das @-Abzeichen.
    zustand.isMuted = () => true
    const gehoert: string[] = []
    const horcher = (e: Event) => gehoert.push(String((e as CustomEvent).detail?.mid))
    window.addEventListener('msm:mailbox-neu', horcher)
    try {
      render(<ServerIncidentNotifier />)
      await schicke()
      expect(nachrichtenStore.chime).not.toHaveBeenCalled()
      expect(sendeGeraeteBenachrichtigung).not.toHaveBeenCalled()
      expect(gehoert).toContain('direct:peer:6')
    } finally {
      window.removeEventListener('msm:mailbox-neu', horcher)
    }
  })

  it('schweigt im offenen Chat und zählt nicht', async () => {
    zustand.activeMailboxId = 'direct:peer:6'
    // jsdom hat keinen echten Fokus; ohne diese Vorgabe wäre „offen" hier nie
    // erreicht und der Test prüfte den falschen Zweig.
    const fokus = vi.spyOn(document, 'hasFocus').mockReturnValue(true)
    try {
      render(<ServerIncidentNotifier />)
      await schicke()
      expect(nachrichtenStore.chime).not.toHaveBeenCalled()
      expect(sendeGeraeteBenachrichtigung).not.toHaveBeenCalled()
      expect(zustand.incrementUnread).not.toHaveBeenCalled()
    } finally {
      fokus.mockRestore()
    }
  })

  it('meldet die eigene Nachricht nicht', async () => {
    render(<ServerIncidentNotifier />)
    await schicke({ sender_user_id: 5 })
    expect(nachrichtenStore.chime).not.toHaveBeenCalled()
    expect(sendeGeraeteBenachrichtigung).not.toHaveBeenCalled()
  })

  it('zeigt E2EE-Terminerinnerungen niemals als rohes sv-cal-v1-Chiffrat an', async () => {
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 5, username: 'alice', device_notifications: true } as any,
    })
    vi.mocked(api).mockImplementation(async (pfad: string) => {
      if (pfad === '/calendar/due-reminders') {
        return [
          {
            event_id: 'ev-enc-1',
            title: 'sv-cal-v1:ungueltiges-chiffrat',
            start: '02.12.2026 18:00',
            location: '',
            time_hint: 'in 1 Stunde',
            key: '5_ev-enc-1_24h',
          },
        ] as any
      }
      return [] as any
    })
    render(<ServerIncidentNotifier />)
    await waitFor(() => expect(sendeGeraeteBenachrichtigung).toHaveBeenCalled())
    const callArg = vi.mocked(sendeGeraeteBenachrichtigung).mock.calls.at(-1)?.[0]
    expect(callArg?.text).not.toContain('sv-cal-v1:')
  })

  it('meldet msm:sync-error bei Notiz- und Terminkonflikt als Toast und laedt Serverstand nach', async () => {
    const offlineSyncMod = await import('@/lib/offlineSync')
    const notesUpdated = vi.fn()
    const calUpdated = vi.fn()
    window.addEventListener('msm:notes-updated', notesUpdated)
    window.addEventListener('msm:calendar-updated', calUpdated)
    try {
      render(<ServerIncidentNotifier />)
      await act(async () => {
        window.dispatchEvent(
          new CustomEvent('msm:sync-error', {
            detail: { entity: 'note', action: 'update', entityId: 'n-1', grund: 'conflict' },
          }),
        )
        window.dispatchEvent(
          new CustomEvent('msm:sync-error', {
            detail: { entity: 'calendar', action: 'update', entityId: 'c-1', grund: 'conflict' },
          }),
        )
      })
      const toasts = useToastStore.getState().toasts
      expect(toasts.some((t) => t.type === 'error' && t.message.includes('Notiz'))).toBe(true)
      expect(toasts.some((t) => t.type === 'error' && t.message.includes('Termin'))).toBe(true)
      expect(offlineSyncMod.loadNotesOfflineFirst).toHaveBeenCalled()
      expect(offlineSyncMod.loadCalendarEventsOfflineFirst).toHaveBeenCalled()
      await waitFor(() => {
        expect(notesUpdated).toHaveBeenCalled()
        expect(calUpdated).toHaveBeenCalled()
      })
    } finally {
      window.removeEventListener('msm:notes-updated', notesUpdated)
      window.removeEventListener('msm:calendar-updated', calUpdated)
    }
  })
})

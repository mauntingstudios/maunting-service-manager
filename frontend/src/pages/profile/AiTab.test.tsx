import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { api } from '@/api/client'
import { teamsApi } from '@/api/teams'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { AiTab } from './AiTab'

vi.mock('@/api/teams', () => ({
  teamsApi: {
    list: vi.fn().mockResolvedValue([
      {
        id: 1,
        name: 'tester',
        is_personal: true,
        is_owner: true,
        can_manage_skills: true,
        can_manage_memory: true,
        member_count: 1,
        created_at: '2026-08-01T10:00:00Z',
      },
    ]),
  },
}))

/**
 * Der Mock antwortet **pfadabhängig**, nicht pauschal mit `[]`.
 *
 * Vorher tat er Letzteres, und jede neue Abfrage auf dieser Seite brach ihn:
 * eine Antwort, die für eine Liste gedacht war, landete in einer Komponente,
 * die ein Objekt erwartete. Der Fehler sah dann nach einem Bug in der neuen
 * Komponente aus, war aber einer im Mock.
 */
vi.mock('@/api/client', async () => {
  const actual = await vi.importActual<typeof import('@/api/client')>('@/api/client')
  return {
    ...actual,
    api: vi.fn((path: string) => {
      // Die persönlichen Erinnerungen kommen seitenweise: eine Liste plus die
      // Zahlen, aus denen die Ansicht „5.000 Einträge, Seite 1 von 25" bildet.
      // Ein `[]` an dieser Stelle wäre genau der Fall, den der Kommentar oben
      // meint — die Komponente läse `entries` aus einem Array und bekäme
      // `undefined`.
      // Die Themen daneben sind eine Liste (Gedaechtnis v2).
      if (path === '/ai/memory/personal/themen') return Promise.resolve([])
      if (path.startsWith('/ai/memory/personal')) {
        return Promise.resolve({ entries: [], total: 0, clearable: 0, limit: 200 })
      }
      if (path === '/auth/devices/pairing') {
        return Promise.resolve({ code: 'ABCD-EFGH-JKLM', expires_at: '', label: '' })
      }
      if (path === '/auth/devices') {
        return Promise.resolve([
          { family: 'fam-1', label: 'Arbeitsrechner', paired_at: '2026-08-21T10:00:00Z' },
        ])
      }
      if (path === '/ai/settings/personalization') {
        return Promise.resolve({ style_preset: 'singra', custom_instructions: '' })
      }
      if (path === '/ai/usage/me') {
        return Promise.resolve({
          user_id: 1, username: 'tester',
          tokens_today: 120, tokens_week: 800, tokens_month: 2_400,
          cost_month_micro_usd: 2_500_000, requests_month: 12, last_request_at: null,
          cost_policy: {
            currency: 'EUR', usd_rate: '0.92',
            available_currencies: ['EUR', 'USD'], min_rate: '0.01', max_rate: '100',
          },
          limits: {
            daily_token_limit: 1_000, weekly_token_limit: null,
            monthly_token_limit: null, monthly_realtime_minutes_limit: null,
            role_ids: [],
          },
        })
      }
      return Promise.resolve([])
    }),
  }
})

vi.mock('@/stores/confirmStore', () => ({ confirm: vi.fn().mockResolvedValue(true) }))
vi.mock('@/stores/toastStore', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

/**
 * Der KI-Tab im Profil ist der Ort des **persönlichen** Wissens — und nur der.
 *
 * Vorher stand die Skill-Verwaltung darunter, obwohl ein Skill nie „für dieses
 * Profil" gilt: er gehört einem Team oder dem ganzen Panel. Wer hier etwas
 * eintrug, schrieb je nach Auswahl unbemerkt für alle.
 */
describe('Profil → KI', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('de')
    usePermissionsStore.setState({
      me: {
        is_owner: false, role_id: null, role_name: null,
        // Chat-, Memory- und Skill-Rechte gesetzt: der Reiter- und Bereichsvergleich soll
        // am UI-Zustand liegen und nicht an fehlenden Rechten.
        global_keys: ['ai.chat.use', 'ai.memory.use', 'ai.skills.use', 'ai.skills.manage'],
        server_keys: {},
      },
      isLoading: false, error: null,
    })
  })

  it('zeigt das persönliche Gedächtnis', async () => {
    render(<MemoryRouter><AiTab /></MemoryRouter>)
    expect(await screen.findByLabelText('Persönliches KI-Memory')).toBeInTheDocument()
  })

  it('zeigt das eigene Kontingent samt Grenze', async () => {
    // Ohne diese Karte war „Kontingent ausgeschöpft" für den Betroffenen von
    // einem Fehler nicht zu unterscheiden: die Zahlen lagen im Backend, aber
    // an keiner Stelle, die er aufrufen konnte.
    render(<MemoryRouter><AiTab /></MemoryRouter>)

    const karte = await screen.findByLabelText('Dein KI-Kontingent')
    expect(karte).toBeInTheDocument()
    // Verbrauch und Grenze stehen nebeneinander — einzeln sagt keins von
    // beiden etwas aus.
    expect(karte).toHaveTextContent('120')
    expect(karte).toHaveTextContent('1.000')
    // Wo nichts hinterlegt ist, steht das ausdrücklich statt einer leeren
    // Fortschrittsleiste, die nach „0 %" aussähe.
    expect(karte).toHaveTextContent('Keine Grenze hinterlegt')
  })

  it('bietet kein Namensfeld mehr an: die KI heißt fest Singra', async () => {
    // Bis 05.10.2026 stand hier eine Karte, mit der jeder Benutzer der KI
    // einen eigenen Rufnamen gab. Der Name ist seitdem Identität, keine
    // Einstellung — und der Endpunkt dazu ist entfernt.
    render(<MemoryRouter><AiTab /></MemoryRouter>)
    await screen.findByLabelText('Persönliches KI-Memory')

    expect(screen.getByRole('heading', { name: 'Singra' })).toBeInTheDocument()
    expect(screen.queryByLabelText('Rufname')).not.toBeInTheDocument()
    expect(api).not.toHaveBeenCalledWith('/auth/me/agent-name', expect.anything())
  })

  it('zeigt die persönlichen Skills direkt im Profil, wenn die Berechtigung vorhanden ist', async () => {
    render(<MemoryRouter><AiTab /></MemoryRouter>)
    await screen.findByLabelText('Persönliches KI-Memory')

    const skillsTab = await screen.findByRole('tab', { name: /Skills/i })
    expect(skillsTab).toBeInTheDocument()
    fireEvent.click(skillsTab)

    expect(await screen.findByLabelText('Skills')).toBeInTheDocument()
    expect(screen.getByText(/Deine eigenen Vorgehensweisen/)).toBeInTheDocument()
  })

  it('blendet die persönlichen Skills aus, wenn ai.skills.use fehlt', async () => {
    usePermissionsStore.setState({
      me: {
        is_owner: false, role_id: null, role_name: null,
        global_keys: ['ai.memory.use'],
        server_keys: {},
      },
      isLoading: false, error: null,
    })

    render(<MemoryRouter><AiTab /></MemoryRouter>)
    await screen.findByLabelText('Persönliches KI-Memory')

    expect(screen.queryByLabelText('Skills')).not.toBeInTheDocument()
  })

  it('zeigt den Reiter Stil & Hinweise im Profil und oeffnet die Personalisierungskarte', async () => {
    render(<MemoryRouter><AiTab /></MemoryRouter>)
    const memoryCard = await screen.findByLabelText('Persönliches KI-Memory')
    const memoryPanel = memoryCard.closest('div[class]')!
    const personalizationHeading = screen.getByRole('heading', { name: 'Stil und eigene Hinweise' })
    const personalizationPanel = personalizationHeading.closest('section')?.parentElement

    expect(memoryPanel).toHaveClass('block')
    expect(personalizationPanel).toHaveClass('hidden')

    const tab = await screen.findByRole('tab', { name: /Stil & Hinweise/i })
    fireEvent.click(tab)

    await waitFor(() => {
      expect(personalizationPanel).not.toHaveClass('hidden')
      expect(personalizationPanel).toHaveClass('block')
      expect(memoryPanel).toHaveClass('hidden')
    })
  })

  it('blendet den Reiter Stil & Hinweise aus, wenn ai.chat.use fehlt', async () => {
    vi.mocked(api).mockClear()
    usePermissionsStore.setState({
      me: {
        is_owner: false, role_id: null, role_name: null,
        global_keys: ['ai.memory.use'],
        server_keys: {},
      },
      isLoading: false, error: null,
    })

    render(<MemoryRouter><AiTab /></MemoryRouter>)
    await screen.findByLabelText('Persönliches KI-Memory')

    expect(screen.queryByRole('tab', { name: /Stil & Hinweise/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Stil und eigene Hinweise' })).not.toBeInTheDocument()
    expect(api).not.toHaveBeenCalledWith('/ai/settings/personalization')
  })

  it('zeigt im KI-Kontingent den Pass-Hinweis und Link zu /passes bei aktivem Pass-System', async () => {
    usePublicSettingsStore.setState({
      ...DEFAULT_PUBLIC_SETTINGS,
      passes_enabled: true,
      branding: { ...DEFAULT_PUBLIC_SETTINGS.branding, custom_name: 'CloudForge' },
    })

    try {
      render(<MemoryRouter><AiTab /></MemoryRouter>)
      expect(
        await screen.findByText(
          i18n.t('ai.usage.mineDescriptionPass', { brand: 'CloudForge Pass' }),
        ),
      ).toBeInTheDocument()
      const passLink = screen.getByRole('link', {
        name: i18n.t('ai.usage.viewPassAction', { brand: 'CloudForge Pass' }),
      })
      expect(passLink).toHaveAttribute('href', '/passes')
    } finally {
      usePublicSettingsStore.setState(DEFAULT_PUBLIC_SETTINGS)
    }
  })
})

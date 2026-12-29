import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { api } from '@/api/client'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { AiTab } from './AiTab'

/**
 * Der Mock antwortet pfadabhängig, nicht pauschal mit `[]`.
 */
vi.mock('@/api/client', async () => {
  const actual = await vi.importActual<typeof import('@/api/client')>('@/api/client')
  return {
    ...actual,
    api: vi.fn((path: string) => {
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

describe('Profil → KI', () => {
  beforeEach(async () => {
    vi.clearAllMocks()
    await i18n.changeLanguage('de')
    usePermissionsStore.setState({
      me: {
        is_owner: false, role_id: null, role_name: null,
        global_keys: ['ai.chat.use', 'ai.memory.use', 'ai.skills.use', 'ai.skills.manage'],
        server_keys: {},
      },
      isLoading: false, error: null,
    })
  })

  it('zeigt das eigene Kontingent samt Grenze', async () => {
    render(<MemoryRouter><AiTab /></MemoryRouter>)

    const karte = await screen.findByLabelText('Dein KI-Kontingent')
    expect(karte).toBeInTheDocument()
    expect(karte).toHaveTextContent('120')
    expect(karte).toHaveTextContent('1.000')
    expect(karte).toHaveTextContent('Keine Grenze hinterlegt')
  })

  it('bietet kein Namensfeld mehr an: die KI heißt fest Singra', async () => {
    render(<MemoryRouter><AiTab /></MemoryRouter>)
    await screen.findByLabelText('Dein KI-Kontingent')

    expect(screen.getByRole('heading', { name: 'Singra' })).toBeInTheDocument()
    expect(screen.queryByLabelText('Rufname')).not.toBeInTheDocument()
    expect(api).not.toHaveBeenCalledWith('/auth/me/agent-name', expect.anything())
  })

  it('zeigt Stil & Hinweise direkt sichtbar bei ai.chat.use und blendet sie ohne Recht aus', async () => {
    const { rerender } = render(<MemoryRouter><AiTab /></MemoryRouter>)
    expect(await screen.findByRole('heading', { name: 'Stil und eigene Hinweise' })).toBeVisible()

    vi.mocked(api).mockClear()
    usePermissionsStore.setState({
      me: {
        is_owner: false, role_id: null, role_name: null,
        global_keys: ['ai.memory.use'],
        server_keys: {},
      },
      isLoading: false, error: null,
    })

    rerender(<MemoryRouter><AiTab /></MemoryRouter>)
    await screen.findByLabelText('Dein KI-Kontingent')
    expect(screen.queryByRole('heading', { name: 'Stil und eigene Hinweise' })).not.toBeInTheDocument()
    expect(api).not.toHaveBeenCalledWith('/ai/settings/personalization')
  })

  it('zeigt keine doppelte Memory-/Skill-Verwaltung, sondern direkte Links nach Singra', async () => {
    render(<MemoryRouter><AiTab /></MemoryRouter>)
    await screen.findByLabelText('Dein KI-Kontingent')

    expect(screen.queryByLabelText('Persönliches KI-Memory')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Skills')).not.toBeInTheDocument()

    expect(screen.getByRole('link', { name: 'Erinnerungen öffnen' })).toHaveAttribute(
      'href',
      '/ai?bereich=erinnerungen',
    )
    expect(screen.getByRole('link', { name: 'Wissen & Skills öffnen' })).toHaveAttribute(
      'href',
      '/ai?bereich=wissen',
    )
  })

  it('blendet die Singra-Links je nach Berechtigung einzeln aus', async () => {
    usePermissionsStore.setState({
      me: {
        is_owner: false, role_id: null, role_name: null,
        global_keys: ['ai.memory.use'],
        server_keys: {},
      },
      isLoading: false, error: null,
    })

    const { rerender } = render(<MemoryRouter><AiTab /></MemoryRouter>)
    await screen.findByLabelText('Dein KI-Kontingent')

    expect(screen.getByRole('link', { name: 'Erinnerungen öffnen' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Wissen & Skills öffnen' })).not.toBeInTheDocument()

    usePermissionsStore.setState({
      me: {
        is_owner: false, role_id: null, role_name: null,
        global_keys: ['ai.chat.use'],
        server_keys: {},
      },
      isLoading: false, error: null,
    })

    rerender(<MemoryRouter><AiTab /></MemoryRouter>)
    expect(screen.queryByRole('link', { name: 'Erinnerungen öffnen' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Wissen & Skills öffnen' })).not.toBeInTheDocument()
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
      expect(passLink).toHaveAttribute('href', '/pass')
    } finally {
      usePublicSettingsStore.setState(DEFAULT_PUBLIC_SETTINGS)
    }
  })
})

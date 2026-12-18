import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import i18n from '@/i18n'
import { useAuthStore } from '@/stores/authStore'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { usePanelWartungStore } from '@/stores/panelWartungStore'

vi.mock('@/pages/Login', () => ({
  Login: () => <div data-testid="login-page">Login</div>,
}))
vi.mock('@/pages/SetupWizard', () => ({
  SetupWizard: () => <div data-testid="setup-wizard">SetupWizard</div>,
}))
vi.mock('@/shop/pages/ShopStart', () => ({
  ShopStart: () => <div data-testid="shop-start">ShopStart</div>,
}))
vi.mock('@/shop/pages/ShopSpiel', () => ({
  ShopSpiel: () => <div data-testid="shop-spiel">ShopSpiel</div>,
}))
vi.mock('./season/SaisonDeko', () => ({
  SaisonDeko: () => null,
}))
vi.mock('./lib/offlineSync', () => ({
  initOfflineSync: () => () => {},
}))
vi.mock('./lib/preloadSelbstheilung', () => ({
  cleanupPreloadUrlParam: vi.fn(),
}))
vi.mock('./hooks/useKontoBundNachholen', () => ({
  useKontoBundNachholen: vi.fn(),
}))

import App from './App'

const WARTUNG_ANTWORT = {
  detail: {
    code: 'panel_maintenance',
    message: 'Panel befindet sich in Wartung',
    title: 'Systemupdate',
    public_reason: 'Datenbank wird aktualisiert',
    retry_after_seconds: 60,
    ends_at: null,
    branding: {
      name: 'CloudCraft Hosting',
      tagline: 'Server mit Ruhe',
      logo_mode: 'default',
      logo_url: null,
    },
  },
}

describe('Panel-Wartung: normale Nutzer sehen eine echte Wartungsseite', () => {
  let fetchMock: ReturnType<typeof vi.fn>

  beforeEach(async () => {
    localStorage.clear()
    await i18n.changeLanguage('de')
    useAuthStore.setState({ user: null, isAuthenticated: false, isLoading: false })
    vi.spyOn(useAuthStore.getState(), 'checkAuth').mockResolvedValue(undefined)
    usePublicSettingsStore.setState({ ...DEFAULT_PUBLIC_SETTINGS })
    usePanelWartungStore.getState().beende()

    fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/auth/setup-status')) {
        return new Response(JSON.stringify({ setup_required: false, email_configured: false }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      if (url.includes('/settings/public')) {
        return new Response(JSON.stringify(WARTUNG_ANTWORT), {
          status: 503,
          headers: { 'Content-Type': 'application/json', 'Retry-After': '60' },
        })
      }
      if (url.includes('/monitoring/maintenance/public')) {
        return new Response(JSON.stringify({ active: [], scheduled: [], panel: { active: false } }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      return new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } })
    })
    vi.stubGlobal('fetch', fetchMock)
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    usePanelWartungStore.getState().beende()
    document.body.innerHTML = ''
  })

  it('zeigt Titel, Grund, Betreiber-Branding und Wiederholen-Knopf statt der Anwendung', async () => {
    render(
      <MemoryRouter initialEntries={['/dashboard']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByRole('heading', { name: 'Systemupdate' })).toBeInTheDocument()
    expect(screen.getByText('Datenbank wird aktualisiert')).toBeInTheDocument()
    expect(screen.getByText('CloudCraft Hosting')).toBeInTheDocument()
    expect(screen.getByText('Server mit Ruhe')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: i18n.t('wartungsseite.retry') })).toBeInTheDocument()
    expect(screen.queryByTestId('shop-start')).not.toBeInTheDocument()
  })

  it('fuehrt nach Ende der Wartung ueber Wiederholen zurueck in die Anwendung', async () => {
    render(
      <MemoryRouter initialEntries={['/dashboard']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByRole('heading', { name: 'Systemupdate' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: i18n.t('wartungsseite.retry') }))

    await waitFor(() => {
      expect(screen.queryByRole('heading', { name: 'Systemupdate' })).not.toBeInTheDocument()
    })
    expect(
      fetchMock.mock.calls.some(([url]) => String(url).includes('/monitoring/maintenance/public')),
    ).toBe(true)
  })
})

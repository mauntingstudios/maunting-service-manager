import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import i18n from '@/i18n'
import { useAuthStore } from '@/stores/authStore'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { usePanelWartungStore } from '@/stores/panelWartungStore'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { WartungsSeite } from '@/components/layout/WartungsSeite'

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
vi.mock('@/pages/Dashboard', () => ({
  Dashboard: () => <div data-testid="dashboard-page">Dashboard</div>,
}))
vi.mock('./season/SaisonDeko', () => ({
  SaisonDeko: () => null,
}))
vi.mock('./lib/offlineSync', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./lib/offlineSync')>()
  return { ...actual, initOfflineSync: () => () => {} }
})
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
    usePermissionsStore.setState({ me: null, isLoading: false, error: null })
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
      if (url.includes('/monitoring/operator/maintenance/panel/end')) {
        return new Response(JSON.stringify({ id: 77, scope: 'panel', status: 'ended' }), {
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
    expect(screen.getByText(i18n.t('wartungsseite.openEnded'))).toBeInTheDocument()
    expect(screen.getByRole('button', { name: i18n.t('wartungsseite.retry') })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: i18n.t('wartungsseite.endAction') })).not.toBeInTheDocument()
    expect(screen.queryByTestId('shop-start')).not.toBeInTheDocument()
  })

  it('zeigt angemeldeten Betreibern mit Recht einen Banner statt der Vollbild-Wartungsseite und beendet die Wartung', async () => {
    useAuthStore.setState({
      user: { id: 1, username: 'betreiber', is_owner: false } as never,
      isAuthenticated: true,
      isLoading: false,
    })
    usePermissionsStore.setState({
      me: { is_owner: false, global_keys: ['monitoring.operator.manage'], server_keys: {} } as never,
      isLoading: false,
      error: null,
    })
    document.cookie = '__Secure-csrf_token=wartung_csrf;path=/;secure'

    render(
      <MemoryRouter initialEntries={['/dashboard']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByTestId('panel-wartung-banner')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Systemupdate' })).not.toBeInTheDocument()
    expect(await screen.findByTestId('dashboard-page')).toBeInTheDocument()
    expect(screen.getByText(i18n.t('wartungsseite.openEnded'))).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: i18n.t('wartungsseite.endAction') }))

    await waitFor(() => {
      expect(usePanelWartungStore.getState().aktiv).toBe(false)
    })
    expect(screen.queryByTestId('panel-wartung-banner')).not.toBeInTheDocument()
    const endCall = fetchMock.mock.calls.find(([url]) =>
      String(url).includes('/monitoring/operator/maintenance/panel/end'),
    )
    expect(endCall).toBeDefined()
    expect(String(endCall?.[1]?.method).toUpperCase()).toBe('POST')
    expect((endCall?.[1]?.headers as Record<string, string>)['X-CSRF-Token']).toBe('wartung_csrf')
  })

  it('zeigt angemeldeten Nutzern ohne Wartungsrecht weiter die Wartungsseite', async () => {
    useAuthStore.setState({
      user: { id: 2, username: 'nutzer', is_owner: false } as never,
      isAuthenticated: true,
      isLoading: false,
    })
    usePermissionsStore.setState({
      me: { is_owner: false, global_keys: ['ai.chat.use'], server_keys: {} } as never,
      isLoading: false,
      error: null,
    })

    render(
      <MemoryRouter initialEntries={['/dashboard']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByRole('heading', { name: 'Systemupdate' })).toBeInTheDocument()
    expect(screen.queryByTestId('panel-wartung-banner')).not.toBeInTheDocument()
  })

  it('zeigt den Beenden-Knopf auf der Wartungsseite nur mit Berechtigung und fuehrt danach zum Panel', async () => {
    usePanelWartungStore.getState().melde({
      code: 'panel_maintenance',
      title: 'Systemupdate',
      public_reason: 'Datenbank wird aktualisiert',
      retry_after_seconds: 60,
      ends_at: null,
    })
    usePermissionsStore.setState({
      me: { is_owner: true, global_keys: [], server_keys: {} } as never,
      isLoading: false,
      error: null,
    })

    render(<WartungsSeite />)

    fireEvent.click(screen.getByRole('button', { name: i18n.t('wartungsseite.endAction') }))

    expect(await screen.findByRole('heading', { name: i18n.t('wartungsseite.endedTitle') })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: i18n.t('wartungsseite.toPanel') })).toBeInTheDocument()
    expect(usePanelWartungStore.getState().aktiv).toBe(false)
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

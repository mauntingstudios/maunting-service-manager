import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import i18n from '@/i18n'
import { useAuthStore } from './stores/authStore'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from './stores/publicSettingsStore'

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

describe('Initial-Load Datenschutz: SupportWidgetLoader wartet immer auf Bestaetigung', () => {
  let fetchMock: ReturnType<typeof vi.fn>

  beforeEach(async () => {
    localStorage.clear()
    await i18n.changeLanguage('de')
    useAuthStore.setState({ user: null, isAuthenticated: false, isLoading: false })
    vi.spyOn(useAuthStore.getState(), 'checkAuth').mockResolvedValue(undefined)
    vi.spyOn(usePublicSettingsStore.getState(), 'refresh').mockResolvedValue(undefined)
    usePublicSettingsStore.setState({ ...DEFAULT_PUBLIC_SETTINGS, shop_enabled: false })

    fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/auth/setup-status')) {
        return new Response(JSON.stringify({ setup_required: false, email_configured: false }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      if (url.includes('/system/support-widget')) {
        return new Response(
          JSON.stringify({
            enabled: true,
            provider: 'crisp',
            crisp_website_id: 'crisp-test-123',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      return new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } })
    })
    vi.stubGlobal('fetch', fetchMock)
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    document.body.innerHTML = ''
    document.head.querySelectorAll('script[data-msm-support-widget]').forEach((el) => el.remove())
  })

  function widgetCalls(): string[] {
    return fetchMock.mock.calls.map((c) => String(c[0])).filter((u) => u.includes('/system/support-widget'))
  }

  it('laedt auf / bei deaktiviertem Shop vor Hinweis-Bestaetigung kein Support-Widget', async () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByText(i18n.t('privacyNotice.title'))).toBeInTheDocument()
    expect(widgetCalls()).toHaveLength(0)
    expect(document.querySelector('script[data-msm-support-widget]')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: i18n.t('privacyNotice.confirm') }))

    await waitFor(() => expect(widgetCalls()).toHaveLength(1))
    await waitFor(() =>
      expect(document.querySelector('script[data-msm-support-widget="crisp"]')).not.toBeNull(),
    )
  })

  it('laedt auch im aktiven Shop (/shop/conan) vor Hinweis-Bestaetigung kein Support-Widget', async () => {
    usePublicSettingsStore.setState({ ...DEFAULT_PUBLIC_SETTINGS, shop_enabled: true })
    render(
      <MemoryRouter initialEntries={['/shop/conan']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByTestId('shop-spiel')).toBeInTheDocument()
    expect(screen.getByText(i18n.t('privacyNotice.title'))).toBeInTheDocument()
    expect(widgetCalls()).toHaveLength(0)
    expect(document.querySelector('script[data-msm-support-widget]')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: i18n.t('privacyNotice.confirm') }))

    await waitFor(() => expect(widgetCalls()).toHaveLength(1))
  })
})

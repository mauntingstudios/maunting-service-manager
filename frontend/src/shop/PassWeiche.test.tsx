import { render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { useAuthStore } from '@/stores/authStore'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { PassWeiche } from './PassWeiche'
import { SHOP_IS_BETA } from './ShopKopf'

function zeige(start: string) {
  return render(
    <MemoryRouter initialEntries={[start]}>
      <Routes>
        <Route element={<PassWeiche />}>
          <Route path="/pass" element={<div data-testid="pass-seite" />} />
          <Route path="/pass/kasse" element={<div data-testid="pass-kasse" />} />
        </Route>
        <Route path="/dashboard" element={<div data-testid="dashboard" />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('PassWeiche', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('de')
    vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
    useAuthStore.setState({ isAuthenticated: false, user: null })
    usePublicSettingsStore.setState({
      ...DEFAULT_PUBLIC_SETTINGS,
      shop_enabled: false,
      passes_enabled: true,
      branding: undefined,
    })
  })

  afterEach(() => {
    vi.restoreAllMocks()
    usePublicSettingsStore.setState(DEFAULT_PUBLIC_SETTINGS)
  })

  it('zeigt /pass auch bei deaktiviertem Shop im Pass-Branding ohne Shop-/Beta-Titel und ohne tote Produktlinks', () => {
    zeige('/pass')

    expect(screen.getByTestId('pass-seite')).toBeInTheDocument()

    const header = screen.getByRole('banner')
    const logoLink = within(header).getByRole('link', { name: i18n.t('shop.kopf.startseite') })
    expect(logoLink).toHaveTextContent('Maunting Pass')
    expect(logoLink).not.toHaveTextContent('MSM Shop')
    if (SHOP_IS_BETA) {
      expect(within(logoLink).queryByText(i18n.t('shop.betaBadge'))).toBeNull()
    }

    const footer = screen.getByRole('contentinfo')
    expect(within(footer).getByText('Maunting Pass', { selector: 'p' })).toBeInTheDocument()
    expect(within(footer).queryByRole('link', { name: i18n.t('shop.kopf.spiele') })).toBeNull()
    expect(within(footer).queryByRole('link', { name: i18n.t('shop.kopf.addons') })).toBeNull()
    expect(within(footer).getByRole('link', { name: 'Maunting Pass' })).toHaveAttribute('href', '/pass')
  })

  it('leitet auf /dashboard um, wenn sowohl Shop als auch Pass abgeschaltet sind', () => {
    usePublicSettingsStore.setState({
      ...DEFAULT_PUBLIC_SETTINGS,
      shop_enabled: false,
      passes_enabled: false,
    })

    zeige('/pass')
    expect(screen.getByTestId('dashboard')).toBeInTheDocument()
  })
})

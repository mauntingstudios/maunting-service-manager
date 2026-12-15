import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { useAuthStore } from '@/stores/authStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { SHOP_IS_BETA, ShopKopf } from './ShopKopf'

vi.mock('@/hooks/useHasPermission', () => ({
  useHasPermission: () => false,
}))

function Ort() {
  const location = useLocation()
  return <div data-testid="ort">{location.pathname + location.search}</div>
}

describe('ShopKopf', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('de')
    usePublicSettingsStore.setState({ shop_enabled: true, branding: undefined })
    useAuthStore.setState({ isAuthenticated: false, user: null })
  })

  it('zeigt das Beta-Badge neben dem Shop-Namen an', () => {
    render(
      <MemoryRouter>
        <ShopKopf />
      </MemoryRouter>,
    )

    const link = screen.getByRole('link', { name: i18n.t('shop.kopf.startseite') })
    expect(link).toHaveTextContent('MSM Shop')
    if (SHOP_IS_BETA) {
      expect(link).toHaveTextContent(i18n.t('shop.betaBadge'))
    }
  })

  it('führt Profil, Bestellungen und Abos direkt zur Profilseite und ohne doppeltes Dashboard im Menü', () => {
    useAuthStore.setState({
      isAuthenticated: true,
      user: { id: 1, username: 'kundin', email: 'kundin@example.invalid' } as never,
    })

    render(
      <MemoryRouter initialEntries={['/']}>
        <Routes>
          <Route
            path="*"
            element={
              <>
                <ShopKopf />
                <Ort />
              </>
            }
          />
        </Routes>
      </MemoryRouter>,
    )

    fireEvent.click(screen.getByRole('button', { name: i18n.t('common.openUserMenu') }))
    expect(screen.getAllByRole('menuitem').map((eintrag) => eintrag.textContent)).toEqual([
      i18n.t('profile.tabs.profile'),
      i18n.t('shop.konto.nav.bestellungen'),
      i18n.t('shop.konto.nav.abos'),
      i18n.t('nav.logout'),
    ])
    expect(screen.queryByRole('menuitem', { name: i18n.t('shop.kopf.dashboard') })).toBeNull()

    fireEvent.click(screen.getByRole('menuitem', { name: i18n.t('shop.konto.nav.bestellungen') }))
    expect(screen.getByTestId('ort')).toHaveTextContent('/profile?tab=orders')

    fireEvent.click(screen.getByRole('button', { name: i18n.t('common.openUserMenu') }))
    fireEvent.click(screen.getByRole('menuitem', { name: i18n.t('profile.tabs.profile') }))
    expect(screen.getByTestId('ort')).toHaveTextContent(/^\/profile$/)
  })
})

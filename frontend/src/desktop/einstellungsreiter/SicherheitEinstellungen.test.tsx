import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { SicherheitEinstellungen } from './SicherheitEinstellungen'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'

vi.mock('@/pages/profile/PasswordTab', () => ({
  PasswordTab: () => <div data-testid="mock-password-tab">Passwort</div>,
}))

vi.mock('@/pages/profile/TwoFactorTab', () => ({
  TwoFactorTab: () => <div data-testid="mock-2fa-tab">2FA</div>,
}))

vi.mock('@/pages/profile/MessengerSicherheitTab', () => ({
  MessengerSicherheitTab: () => <div data-testid="mock-messenger-tab">Messenger-Karten</div>,
}))

vi.mock('../vault/MauntingCardView', () => ({
  MauntingCard: () => <div data-testid="mock-maunting-card">Maunting Card</div>,
}))

vi.mock('../vault/TresorSicherheitTab', () => ({
  TresorSicherheitTab: ({ offline }: { offline?: boolean }) => (
    <div data-testid="mock-tresor-tab" data-offline={offline ? 'true' : 'false'}>
      Tresor-Karten
    </div>
  ),
}))

describe('SicherheitEinstellungen', () => {
  beforeAll(async () => {
    await i18n.changeLanguage('de')
  })

  beforeEach(() => {
    vi.restoreAllMocks()
    usePublicSettingsStore.setState({ social_enabled: true, vault_enabled: true })
  })

  it('rendert Passwort, 2FA, Messenger und Tresor in getrennten Reitern', async () => {
    render(
      <MemoryRouter>
        <SicherheitEinstellungen />
      </MemoryRouter>,
    )
    expect(screen.getByTestId('mock-password-tab')).toBeInTheDocument()
    expect(screen.getByTestId('mock-2fa-tab')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('tab', { name: i18n.t('profile.securityTabs.messenger') }))
    expect(screen.getByTestId('mock-messenger-tab')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('tab', { name: i18n.t('profile.securityTabs.vault') }))
    expect(await screen.findByTestId('mock-maunting-card')).toBeInTheDocument()
    expect(await screen.findByTestId('mock-tresor-tab')).toBeInTheDocument()
  })

  it('blendet Messenger aus, wenn social inaktiv ist', async () => {
    render(
      <MemoryRouter>
        <SicherheitEinstellungen social={false} />
      </MemoryRouter>,
    )
    expect(screen.getByTestId('mock-password-tab')).toBeInTheDocument()
    expect(screen.getByTestId('mock-2fa-tab')).toBeInTheDocument()
    expect(screen.queryByRole('tab', { name: i18n.t('profile.securityTabs.messenger') })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('tab', { name: i18n.t('profile.securityTabs.vault') }))
    expect(await screen.findByTestId('mock-tresor-tab')).toBeInTheDocument()
  })

  it('blendet Tresor aus, wenn vault_enabled inaktiv ist', () => {
    render(
      <MemoryRouter>
        <SicherheitEinstellungen tresorAn={false} />
      </MemoryRouter>,
    )
    expect(screen.queryByRole('tab', { name: i18n.t('profile.securityTabs.vault') })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('tab', { name: i18n.t('profile.securityTabs.messenger') }))
    expect(screen.getByTestId('mock-messenger-tab')).toBeInTheDocument()
  })

  it('reicht offline an TresorSicherheitTab weiter und blendet Passwort/2FA offline aus', async () => {
    render(
      <MemoryRouter>
        <SicherheitEinstellungen offline={true} />
      </MemoryRouter>,
    )
    expect(screen.queryByRole('tab', { name: i18n.t('profile.securityTabs.auth') })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('tab', { name: i18n.t('profile.securityTabs.vault') }))
    expect(await screen.findByTestId('mock-maunting-card')).toBeInTheDocument()
    expect(screen.getByTestId('mock-tresor-tab')).toHaveAttribute('data-offline', 'true')
  })
})

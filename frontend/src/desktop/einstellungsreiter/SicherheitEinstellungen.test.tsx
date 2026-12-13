import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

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
  beforeEach(() => {
    vi.restoreAllMocks()
    usePublicSettingsStore.setState({ social_enabled: true, vault_enabled: true })
  })

  it('rendert Passwort, 2FA, Messenger und Tresor bei aktiven Modulen ohne doppelte Geräteliste', async () => {
    render(
      <MemoryRouter>
        <SicherheitEinstellungen />
      </MemoryRouter>,
    )
    expect(screen.getByTestId('mock-password-tab')).toBeInTheDocument()
    expect(screen.getByTestId('mock-2fa-tab')).toBeInTheDocument()
    expect(screen.getByTestId('mock-messenger-tab')).toBeInTheDocument()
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
    expect(screen.queryByTestId('mock-messenger-tab')).not.toBeInTheDocument()
    expect(await screen.findByTestId('mock-tresor-tab')).toBeInTheDocument()
  })

  it('blendet Tresor aus, wenn vault_enabled inaktiv ist', () => {
    render(
      <MemoryRouter>
        <SicherheitEinstellungen tresorAn={false} />
      </MemoryRouter>,
    )
    expect(screen.getByTestId('mock-messenger-tab')).toBeInTheDocument()
    expect(screen.queryByTestId('mock-maunting-card')).not.toBeInTheDocument()
    expect(screen.queryByTestId('mock-tresor-tab')).not.toBeInTheDocument()
  })

  it('reicht offline an TresorSicherheitTab weiter und blendet Passwort/2FA offline aus', async () => {
    render(
      <MemoryRouter>
        <SicherheitEinstellungen offline={true} />
      </MemoryRouter>,
    )
    expect(await screen.findByTestId('mock-maunting-card')).toBeInTheDocument()
    expect(screen.getByTestId('mock-tresor-tab')).toHaveAttribute('data-offline', 'true')
    expect(screen.queryByTestId('mock-password-tab')).not.toBeInTheDocument()
    expect(screen.queryByTestId('mock-2fa-tab')).not.toBeInTheDocument()
  })
})

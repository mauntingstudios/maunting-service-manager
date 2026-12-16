import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'

const hoisted = vi.hoisted(() => ({ permissions: [] as string[] }))

vi.mock('@/hooks/useHasPermission', () => ({
  useHasPermission: (key: string) => hoisted.permissions.includes(key),
}))

import { PassActiveQuotaBanner } from './PassActiveQuotaBanner'

function zeige(scope: 'ai' | 'vault' | 'roles' = 'ai') {
  return render(
    <MemoryRouter>
      <PassActiveQuotaBanner scope={scope} />
    </MemoryRouter>,
  )
}

describe('PassActiveQuotaBanner', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('de')
    hoisted.permissions = []
    usePublicSettingsStore.setState({
      ...DEFAULT_PUBLIC_SETTINGS,
      passes_enabled: true,
      default_pass_name: 'Maunting Pass',
    })
  })

  it('zeigt ohne passes.manage keinen Einstellungs-Knopf, auch mit Leserecht auf Einstellungen', () => {
    hoisted.permissions = ['panel.settings.read']
    zeige('ai')

    expect(screen.queryByRole('button', { name: i18n.t('passes.openPassSettingsAction') })).toBeNull()
  })

  it('zeigt mit passes.manage den Einstellungs-Knopf und eine neutrale Formulierung ohne Anrede', () => {
    hoisted.permissions = ['passes.manage']
    zeige('ai')

    expect(
      screen.getByRole('button', { name: i18n.t('passes.openPassSettingsAction') }),
    ).toBeInTheDocument()
    expect(screen.getByText(/KI-Kontingente allein aus/)).toBeInTheDocument()
    expect(screen.queryByText(/deine KI-Kontingente/)).toBeNull()
  })
})

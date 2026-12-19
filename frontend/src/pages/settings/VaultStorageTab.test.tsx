import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it } from 'vitest'

import i18n from '@/i18n'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { VaultStorageTab } from './VaultStorageTab'

describe('VaultStorageTab', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('de')
    usePublicSettingsStore.setState({ passes_enabled: false })
  })

  it('zeigt bei aktivem Pass den Pass-Hinweis', () => {
    usePublicSettingsStore.setState({ passes_enabled: true })
    render(<MemoryRouter><VaultStorageTab /></MemoryRouter>)
    expect(screen.getByText(/nicht pro Rolle einstellbar/)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: i18n.t('vaultStorage.openRolesLink') })).toBeNull()
  })

  it('verlinkt bei deaktiviertem Pass auf die zentrale Rollenverwaltung', () => {
    render(<MemoryRouter><VaultStorageTab /></MemoryRouter>)
    expect(screen.getByText(i18n.t('vaultStorage.movedToRolesHint'))).toBeInTheDocument()
    expect(screen.getByRole('link', { name: i18n.t('vaultStorage.openRolesLink') })).toHaveAttribute('href', '/roles')
  })
})

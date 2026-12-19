import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { DEFAULT_PUBLIC_SETTINGS, usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { useSitzung } from '../services/sitzung'
import { Panel } from './Panel'

vi.mock('@/shop/pages/ShopPass', () => ({
  ShopPass: () => <div data-testid="pontis-paesse-seite" />,
}))

describe('Pontis Panel — Pässe', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('de')
    useSitzung.setState({ stand: 'an' })
    usePublicSettingsStore.setState({ ...DEFAULT_PUBLIC_SETTINGS, passes_enabled: true })
    usePermissionsStore.setState({
      isLoading: false,
      error: null,
      me: {
        is_owner: false,
        role_id: 2,
        role_name: 'Kunde',
        global_keys: ['passes.use'],
        server_keys: {},
      },
    })
  })

  it('rendert das Pass-Panel bei /pass, /passes und /paesse, wenn passes_enabled und passes.use aktiv sind', async () => {
    const { unmount } = render(
      <MemoryRouter initialEntries={['/pass']}>
        <Panel seite="rechts" />
      </MemoryRouter>,
    )
    expect(await screen.findByTestId('pontis-paesse-seite')).toBeInTheDocument()
    unmount()

    const { unmount: unmountLegacy } = render(
      <MemoryRouter initialEntries={['/passes']}>
        <Panel seite="rechts" />
      </MemoryRouter>,
    )
    expect(await screen.findByTestId('pontis-paesse-seite')).toBeInTheDocument()
    unmountLegacy()

    render(
      <MemoryRouter initialEntries={['/paesse']}>
        <Panel seite="rechts" />
      </MemoryRouter>,
    )
    expect(await screen.findByTestId('pontis-paesse-seite')).toBeInTheDocument()
  })

  it('blendet das Pass-Panel aus, wenn passes_enabled false ist oder passes.use fehlt (Negativtest)', () => {
    usePublicSettingsStore.setState({ ...DEFAULT_PUBLIC_SETTINGS, passes_enabled: false })
    const { unmount } = render(
      <MemoryRouter initialEntries={['/passes']}>
        <Panel seite="rechts" />
      </MemoryRouter>,
    )
    expect(screen.queryByTestId('pontis-paesse-seite')).not.toBeInTheDocument()
    unmount()

    usePublicSettingsStore.setState({ ...DEFAULT_PUBLIC_SETTINGS, passes_enabled: true })
    usePermissionsStore.setState({
      isLoading: false,
      error: null,
      me: {
        is_owner: false,
        role_id: 2,
        role_name: 'Kunde',
        global_keys: [],
        server_keys: {},
      },
    })
    render(
      <MemoryRouter initialEntries={['/paesse']}>
        <Panel seite="rechts" />
      </MemoryRouter>,
    )
    expect(screen.queryByTestId('pontis-paesse-seite')).not.toBeInTheDocument()
  })
})

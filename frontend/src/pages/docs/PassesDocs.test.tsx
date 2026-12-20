import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import i18n from '@/i18n'
import { usePermissionsStore } from '@/stores/permissionsStore'
import { Docs } from '../Docs'
import { PassesDocs } from './PassesDocs'

vi.mock('@/hooks/usePublicLegalSettings', () => ({
  usePublicLegalSettings: vi.fn(() => ({ imprint_enabled: false, imprint_url: '' })),
}))

function renderPage() {
  return render(
    <MemoryRouter>
      <PassesDocs />
    </MemoryRouter>,
  )
}

describe('PassesDocs', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
    usePermissionsStore.setState({
      isLoading: false,
      me: {
        is_owner: false,
        role_id: 2,
        role_name: 'docs-reader',
        global_keys: ['panel.docs.read'],
        server_keys: {},
      },
    })
  })

  it('renders the English pass documentation and links back to /docs', () => {
    const { container } = renderPage()

    expect(
      screen.getByRole('heading', { name: 'Passes, cosmetics catalog & quotas' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /back to documentation/i })).toHaveAttribute(
      'href',
      '/docs',
    )
    expect(container.querySelectorAll('select, input[type="file"], [title]')).toHaveLength(0)
  })

  it('documents role separation, downgrade safety, cosmetic specs, and Singra tools', () => {
    renderPage()

    expect(screen.getByText(/512 × 512 px/i)).toBeInTheDocument()
    expect(screen.getByText(/1200 × 320 px/i)).toBeInTheDocument()
    expect(screen.getByText(/1920 × 1080 px/i)).toBeInTheDocument()
    expect(screen.getByText('reconcile_user_after_pass_change')).toBeInTheDocument()
    expect(screen.getByText('read_pass_planning_context')).toBeInTheDocument()
    expect(screen.getByText('propose_pass_plan_upsert')).toBeInTheDocument()
    expect(screen.getByText('tier_roles')).toBeInTheDocument()
    expect(screen.getByText('conflict_limits')).toBeInTheDocument()
    expect(screen.getByText(/pass_plan_roles/)).toBeInTheDocument()
  })

  it('renders German translations without missing keys', async () => {
    await i18n.changeLanguage('de')
    renderPage()

    expect(
      screen.getByRole('heading', { name: 'Pässe, Kosmetik-Katalog & Kontingente' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /zurück zur dokumentation/i })).toHaveAttribute(
      'href',
      '/docs',
    )
  })

  it('links to /docs/passes from the main docs index in EN and DE', async () => {
    const { unmount } = render(
      <MemoryRouter>
        <Docs />
      </MemoryRouter>,
    )
    expect(
      await screen.findByRole('link', {
        name: /account pass, quotas & cosmetics.*open documentation/i,
      }),
    ).toHaveAttribute('href', '/docs/passes')
    unmount()

    await i18n.changeLanguage('de')
    render(
      <MemoryRouter>
        <Docs />
      </MemoryRouter>,
    )
    expect(
      await screen.findByRole('link', {
        name: /konto-pass, kontingente & kosmetik.*dokumentation öffnen/i,
      }),
    ).toHaveAttribute('href', '/docs/passes')
  })
})

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import type { DomainQuotaResponse, DomainTargets, UserDomain } from '@/api/domains'
import { DomainsTab } from './DomainsTab'

vi.mock('@/api/client', () => ({
  api: vi.fn(),
  SanitizedApiError: class extends Error {},
}))
vi.mock('@/stores/confirmStore', () => ({
  confirm: vi.fn(() => Promise.resolve(true)),
}))

const quotaEnabled: DomainQuotaResponse = {
  passes_enabled: true,
  can_manage: true,
  used_domains: 1,
  quota: { domains_enabled: true, max_domains: 1 },
}

const targets: DomainTargets = {
  servers: [{ id: 1, name: 'Survival', game_type: 'minecraft', public_hostname: null }],
  ai_projects: [],
  status_pages: [],
}

function makeDomain(overrides: Partial<UserDomain> = {}): UserDomain {
  return {
    id: 1,
    domain: 'app.example.de',
    verified: false,
    verified_at: null,
    last_checked_at: null,
    last_error: null,
    verify_token: 'token',
    expected_txt_host: '_msm-verify.app.example.de',
    expected_txt_value: 'msm-verify=token',
    created_at: null,
    updated_at: null,
    assignments: [],
    ...overrides,
  }
}

function mockApi(handler: (path: string, method: string, body: unknown) => unknown) {
  vi.mocked(api).mockImplementation(async (path, options) => {
    const method = ((options?.method as string | undefined) ?? 'GET').toUpperCase()
    const body = options?.body ? JSON.parse(String(options.body)) : null
    return handler(String(path), method, body) as never
  })
}

describe('DomainsTab', () => {
  beforeEach(() => {
    vi.mocked(api).mockReset()
  })

  it('zeigt Kontingent, Pass-Status und Sperre bei vollem Kontingent', async () => {
    mockApi((path, method) => {
      if (path === '/domains/quota' && method === 'GET') return quotaEnabled
      if (path === '/domains' && method === 'GET') return [makeDomain()]
      if (path === '/domains/targets' && method === 'GET') return targets
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(<DomainsTab />)

    expect(await screen.findByText('1 von 1 Domains')).toBeInTheDocument()
    expect(screen.getByText('Pass an')).toBeInTheDocument()
    expect(screen.getByText(/Domain-Kontingent ist ausgeschöpft \(1\/1\)/)).toBeInTheDocument()
    expect(screen.getByLabelText('Domain hinzufügen')).toBeDisabled()
    expect(screen.getByText(/TXT _msm-verify.app.example.de/)).toBeInTheDocument()
  })

  it('zeigt ohne Verwaltungsrecht einen verständlichen Hinweis', async () => {
    mockApi((path, method) => {
      if (path === '/domains/quota' && method === 'GET') {
        return {
          passes_enabled: false,
          can_manage: false,
          used_domains: 0,
          quota: { domains_enabled: false, max_domains: 0 },
        } satisfies DomainQuotaResponse
      }
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(<DomainsTab />)

    expect(
      await screen.findByText(/hat nicht das Recht, Domains zu verwalten/),
    ).toBeInTheDocument()
    expect(screen.getByText('Pass aus')).toBeInTheDocument()
    expect(screen.queryByLabelText('Domain hinzufügen')).toBeNull()
  })

  it('prüft eine Domain und ordnet sie einem Server zu', async () => {
    let domain = makeDomain()
    mockApi((path, method, body) => {
      if (path === '/domains/quota' && method === 'GET') {
        return { ...quotaEnabled, used_domains: 1, quota: { domains_enabled: true, max_domains: 5 } }
      }
      if (path === '/domains' && method === 'GET') return [domain]
      if (path === '/domains/targets' && method === 'GET') return targets
      if (path === '/domains/1/verify' && method === 'POST') {
        domain = makeDomain({ verified: true })
        return { verified: true }
      }
      if (path === '/domains/1/assignments' && method === 'POST') {
        domain = makeDomain({
          verified: true,
          assignments: [
            {
              id: 9,
              domain_id: 1,
              purpose: body && typeof body === 'object' ? (body as { purpose: string }).purpose as never : 'server_web',
              hostname: 'app.example.de',
              label: null,
              target_type: 'server',
              target_id: '1',
              state: 'pending_dns',
              last_checked_at: null,
              last_error: null,
              provider_zone_id: null,
              provider_record_ids: null,
              created_at: null,
              updated_at: null,
            },
          ],
        })
        return domain.assignments[0]
      }
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(<DomainsTab />)

    fireEvent.click(await screen.findByRole('button', { name: 'Prüfen' }))
    expect(await screen.findByText('Verifiziert')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Zuordnen' }))
    await waitFor(() => {
      const post = vi.mocked(api).mock.calls.find(
        ([path, options]) => path === '/domains/1/assignments' && options?.method === 'POST',
      )
      expect(JSON.parse(String(post?.[1]?.body))).toEqual({
        purpose: 'server_web',
        target_type: 'server',
        target_id: '1',
      })
    })
    expect(await screen.findByText('DNS ausstehend')).toBeInTheDocument()
  })

  it('lädt das Domain-Kontingent nach dem Löschen neu und hebt die 1/1-Sperre auf', async () => {
    let domains: UserDomain[] = [makeDomain()]
    mockApi((path, method) => {
      if (path === '/domains/quota' && method === 'GET') {
        return {
          ...quotaEnabled,
          used_domains: domains.length,
          quota: { domains_enabled: true, max_domains: 1 },
        } satisfies DomainQuotaResponse
      }
      if (path === '/domains' && method === 'GET') return domains
      if (path === '/domains/targets' && method === 'GET') return targets
      if (path === '/domains/1' && method === 'DELETE') {
        domains = []
        return undefined
      }
      throw new Error(`Unerwarteter Aufruf ${method} ${path}`)
    })

    render(<DomainsTab />)

    expect(await screen.findByText('1 von 1 Domains')).toBeInTheDocument()
    expect(screen.getByLabelText('Domain hinzufügen')).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: 'Entfernen' }))

    expect(await screen.findByText('0 von 1 Domains')).toBeInTheDocument()
    expect(screen.getByLabelText('Domain hinzufügen')).not.toBeDisabled()
  })
})

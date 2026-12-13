import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import i18n from '@/i18n'
import * as passesApi from '@/api/passes'
import { confirm } from '@/stores/confirmStore'
import { PassAdminPanel } from './PassAdminPanel'
import { PassCodePoolsTab } from './PassCodePoolsTab'

vi.mock('@/stores/confirmStore', () => ({
  confirm: vi.fn().mockResolvedValue(true),
}))

vi.mock('@/api/passes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/passes')>()
  return {
    ...actual,
    listCodePoolsAdmin: vi.fn(),
    createCodePoolAdmin: vi.fn(),
    updateCodePoolAdmin: vi.fn(),
    deleteCodePoolAdmin: vi.fn(),
    bulkImportPoolCodesAdmin: vi.fn(),
    createTierAdmin: vi.fn(),
    searchPassUsersAdmin: vi.fn(),
  }
})

const SAMPLE_POOL: passesApi.PassCodePoolResponse = {
  id: 5,
  name: 'Steam Partner Keys',
  description: 'Herbst-Aktion',
  code_format_hint: 'STEAM-XXXX',
  created_by_user_id: 1,
  total_codes: 10,
  available_codes: 8,
  claimed_codes: 2,
  referenced_tiers_count: 1,
  created_at: '2026-12-01T10:00:00Z',
  updated_at: '2026-12-01T10:00:00Z',
}

describe('PassCodePoolsTab', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(passesApi.listCodePoolsAdmin).mockResolvedValue([SAMPLE_POOL])
    vi.mocked(passesApi.createCodePoolAdmin).mockResolvedValue({
      ...SAMPLE_POOL,
      id: 6,
      name: 'Discord Nitro Pool',
      total_codes: 0,
      available_codes: 0,
      claimed_codes: 0,
      referenced_tiers_count: 0,
    })
    vi.mocked(passesApi.bulkImportPoolCodesAdmin).mockResolvedValue({
      added: 2,
      duplicates_skipped: 1,
      invalid_skipped: 0,
      total_codes: 12,
      available_codes: 10,
    })
    vi.mocked(passesApi.deleteCodePoolAdmin).mockResolvedValue(undefined)
    vi.mocked(passesApi.searchPassUsersAdmin).mockResolvedValue([])
  })

  it('listet Pools, legt Pool an, importiert Codes per Textarea und blockiert referenziertes Loeschen', async () => {
    const { container } = render(
      <MemoryRouter>
        <PassCodePoolsTab />
      </MemoryRouter>,
    )

    expect(await screen.findByText('Steam Partner Keys')).toBeInTheDocument()
    expect(screen.getByText('STEAM-XXXX')).toBeInTheDocument()
    expect(container.querySelector('select')).toBeNull()
    expect(container.querySelector('input[type="file"]')).toBeNull()
    expect(container.querySelector('[title]')).toBeNull()

    // Referenzierter Pool hat deaktivierten Loesch-Button.
    const deleteBtn = screen.getByRole('button', { name: i18n.t('passes.codePools.delete') })
    expect(deleteBtn).toBeDisabled()

    // Bulk-Import
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.codePools.importCodes') }))
    const codesInput = await screen.findByLabelText(i18n.t('passes.codePools.fields.codes'))
    fireEvent.change(codesInput, { target: { value: 'KEY-1\nKEY-2\nKEY-1' } })
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.codePools.importSubmit') }))

    await waitFor(() =>
      expect(passesApi.bulkImportPoolCodesAdmin).toHaveBeenCalledWith(
        5,
        'KEY-1\nKEY-2\nKEY-1',
      ),
    )
    expect(await screen.findByTestId('code-pool-import-result-5')).toBeInTheDocument()

    // Neuen Pool anlegen
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.codePools.create') }))
    fireEvent.change(await screen.findByLabelText(i18n.t('passes.codePools.fields.name')), {
      target: { value: 'Discord Nitro Pool' },
    })
    fireEvent.click(screen.getByRole('button', { name: i18n.t('common.save') }))

    await waitFor(() =>
      expect(passesApi.createCodePoolAdmin).toHaveBeenCalledWith({
        name: 'Discord Nitro Pool',
        description: null,
        code_format_hint: null,
      }),
    )

    // Unreferenzierter Pool kann nach Bestaetigung geloescht werden.
    vi.mocked(passesApi.listCodePoolsAdmin).mockResolvedValue([
      { ...SAMPLE_POOL, id: 7, name: 'Freier Pool', referenced_tiers_count: 0 },
    ])
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.codePools.create') }))
    fireEvent.change(await screen.findByLabelText(i18n.t('passes.codePools.fields.name')), {
      target: { value: 'Zweiter Pool' },
    })
    fireEvent.click(screen.getByRole('button', { name: i18n.t('common.save') }))
    expect(await screen.findByText('Freier Pool')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: i18n.t('passes.codePools.delete') }))
    await waitFor(() => expect(confirm).toHaveBeenCalled())
    await waitFor(() => expect(passesApi.deleteCodePoolAdmin).toHaveBeenCalledWith(7))
  })

  it('erlaubt Auswahl von code_pool und Pool-Dropdown im TierFormDialog', async () => {
    const passDetail: passesApi.PassDetailResponse = {
      id: 1,
      slug: 's1',
      title: 'Season 1',
      season_name: 'S1',
      chapter_name: null,
      token_name: 'Token',
      description: null,
      status: 'active',
      starts_at: null,
      ends_at: null,
      paid_price_cents: 999,
      level_price_cents: 199,
      currency: 'EUR',
      max_level: 10,
      xp_per_level: 100,
      daily_checkin_xp: 50,
      streak_bonus_xp: 100,
      instant_perks: null,
      is_featured: true,
      created_at: '2026-12-01T00:00:00Z',
      updated_at: '2026-12-01T00:00:00Z',
      progress: null,
      tiers: [],
      quests: [],
    }
    vi.mocked(passesApi.createTierAdmin).mockResolvedValue({
      id: 42,
      pass_id: 1,
      level: 1,
      track: 'free',
      reward_type: 'code_pool',
      reward_label: 'Steam Partner Keys',
      reward_value: JSON.stringify({ code_pool_id: 5 }),
      code_pool_id: 5,
      code_pool_name: 'Steam Partner Keys',
      claimed: false,
      revoked: false,
      claimable: false,
    })

    render(
      <MemoryRouter>
        <PassAdminPanel passes={[passDetail]} onRefresh={vi.fn().mockResolvedValue(undefined)} />
      </MemoryRouter>,
    )

    fireEvent.click(
      screen.getByRole('tab', { name: new RegExp(i18n.t('passes.admin.subtabs.tiers'), 'i') }),
    )
    fireEvent.click(await screen.findByRole('button', { name: i18n.t('passes.admin.addTier') }))

    const dialog = await screen.findByRole('dialog')
    const typeDropdown = within(dialog).getByRole('button', {
      name: i18n.t('passes.admin.tierFields.rewardType'),
    })
    fireEvent.click(typeDropdown)
    fireEvent.click(await screen.findByRole('option', { name: i18n.t('passes.rewardTypes.code_pool') }))

    const poolDropdown = await within(dialog).findByRole('button', {
      name: i18n.t('passes.codePools.tierSelectLabel'),
    })
    fireEvent.click(poolDropdown)
    fireEvent.click(await screen.findByRole('option', { name: /Steam Partner Keys/i }))

    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('common.save') }))
    await waitFor(() =>
      expect(passesApi.createTierAdmin).toHaveBeenCalledWith(
        1,
        expect.objectContaining({
          reward_type: 'code_pool',
          reward_value: { code_pool_id: 5 },
        }),
      ),
    )
  })
})

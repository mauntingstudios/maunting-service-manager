import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import * as passesApi from '@/api/passes'
import * as cosmeticsApi from '@/api/cosmetics'
import { PassFormDialog, QuestFormDialog, TierFormDialog } from './PassAdminDialogs'
import { summarizeRewardValue } from './passHelpers'

vi.mock('@/api/passes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/passes')>()
  return {
    ...actual,
    createPassAdmin: vi.fn(),
    createTierAdmin: vi.fn(),
    updateTierAdmin: vi.fn(),
    listCodePoolsAdmin: vi.fn(),
  }
})

vi.mock('@/api/cosmetics', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/cosmetics')>()
  return {
    ...actual,
    listCosmeticsAdmin: vi.fn(),
  }
})

describe('PassAdminDialogs (ohne JSON-Konfiguration)', () => {
  beforeAll(async () => {
    await i18n.changeLanguage('de')
  })

  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(cosmeticsApi.listCosmeticsAdmin).mockResolvedValue([])
    vi.mocked(passesApi.listCodePoolsAdmin).mockResolvedValue([])
  })

  it('PassFormDialog blendet Slug aus und speichert Sofort-Vorteile (instant_perks) über einfache Felder', async () => {
    vi.mocked(passesApi.createPassAdmin).mockResolvedValue({
      id: 10,
      slug: 'fruehlings-pass',
      title: 'Frühlings Pass',
      season_name: 'Frühling 2027',
    } as passesApi.PassDetailResponse)

    render(<PassFormDialog open onOpenChange={vi.fn()} passToEdit={null} onSaved={vi.fn()} />)

    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).queryByLabelText(i18n.t('passes.admin.fields.slug'))).toBeNull()

    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.admin.fields.title')), {
      target: { value: 'Frühlings Pass' },
    })
    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.admin.fields.seasonName')), {
      target: { value: 'Frühling 2027' },
    })
    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.admin.fields.perkVaultMb')), {
      target: { value: '500' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('passes.admin.fields.perkXpMultiplier') }))
    fireEvent.click(await screen.findByRole('option', { name: i18n.t('passes.admin.fields.perkXpOptions.x150') }))

    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('common.save') }))
    await waitFor(() =>
      expect(passesApi.createPassAdmin).toHaveBeenCalledWith(
        expect.objectContaining({
          slug: 'fruehlings-pass',
          instant_perks: {
            vault_quota_mb: 500,
            xp_multiplier: 1.5,
          },
        }),
      ),
    )
  })

  it('TierFormDialog konfiguriert Gutschein und Tresor-Speicher visuell ohne JSON-Textfeld', async () => {
    vi.mocked(passesApi.createTierAdmin).mockResolvedValue({ id: 5 } as passesApi.PassTierResponse)

    render(
      <TierFormDialog
        open
        onOpenChange={vi.fn()}
        passId={1}
        maxLevel={50}
        tierToEdit={null}
        onSaved={vi.fn()}
      />,
    )

    const dialog = await screen.findByRole('dialog')
    // Kein rohes "Wert / JSON-Konfiguration"-Feld mehr vorhanden
    expect(within(dialog).queryByText(/JSON/i)).toBeNull()

    // Typ auf Gutschein wechseln
    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('passes.admin.tierFields.rewardType') }))
    fireEvent.click(await screen.findByRole('option', { name: i18n.t('passes.rewardTypes.coupon') }))

    fireEvent.change(within(dialog).getByLabelText(i18n.t('passes.admin.tierFields.couponPercentAmount')), {
      target: { value: '20' },
    })
    // Vorschau bestätigt Einstellung in normaler Sprache
    expect(await within(dialog).findByText(/20 % Rabatt/i)).toBeInTheDocument()

    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('common.save') }))
    await waitFor(() =>
      expect(passesApi.createTierAdmin).toHaveBeenCalledWith(
        1,
        expect.objectContaining({
          reward_type: 'coupon',
          reward_value: {
            discount_type: 'percent',
            discount_value: 20,
            scope: 'all',
            valid_days: 30,
          },
        }),
      ),
    )

    // Typ auf Extra Tresor-Speicher wechseln und Schnellwahl-Button +500 MB nutzen
    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('passes.admin.tierFields.rewardType') }))
    fireEvent.click(await screen.findByRole('option', { name: i18n.t('passes.rewardTypes.vault_quota_mb') }))
    fireEvent.click(within(dialog).getByRole('button', { name: '+500 MB' }))

    fireEvent.click(within(dialog).getByRole('button', { name: i18n.t('common.save') }))
    await waitFor(() =>
      expect(passesApi.createTierAdmin).toHaveBeenLastCalledWith(
        1,
        expect.objectContaining({
          reward_type: 'vault_quota_mb',
          reward_value: { amount_mb: 500 },
        }),
      ),
    )
  })

  it('QuestFormDialog erklärt den gewählten Aufgabentyp in einem Satz', async () => {
    render(
      <QuestFormDialog
        open
        onOpenChange={vi.fn()}
        passId={1}
        questToEdit={null}
        onSaved={vi.fn()}
      />,
    )

    expect(await screen.findByText(i18n.t('passes.admin.questTypeHints.daily_checkin'))).toBeInTheDocument()
  })

  it('summarizeRewardValue formatiert feste Euro-Gutscheine, bare MB-Werte und unterdrückt technische Badge-Keys', () => {
    expect(summarizeRewardValue('coupon', JSON.stringify({ fixed_cents: 500 }))).toBe('5.00 €')
    expect(summarizeRewardValue('vault_quota_mb', '250')).toBe('+250 MB')
    expect(summarizeRewardValue('xp_boost', '150')).toBe('+150 XP')
    expect(summarizeRewardValue('badge', JSON.stringify({ badge_key: 'internal_key' }))).toBeNull()
  })
})

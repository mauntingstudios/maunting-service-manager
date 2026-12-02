import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import type { Order } from '../../api/types'

const hoisted = vi.hoisted(() => ({
  getOrder: vi.fn<(id: string) => Promise<Order | undefined>>(),
}))

vi.mock('../../api/shopApi', () => ({
  shopApi: {
    getOrder: hoisted.getOrder,
  },
}))

import { KontoBestellungDetail } from './KontoBestellungDetail'

function makeOrder(overrides: Partial<Order> = {}): Order {
  return {
    id: '42',
    nummer: 'MSM-2026-000042',
    status: 'paid',
    erstelltAm: '2026-12-01T10:00:00+00:00',
    bezahltAm: '2026-12-01T10:01:00+00:00',
    spielId: 'palworld',
    positionen: [
      {
        id: '1',
        kind: 'plan',
        bezeichnung: 'Palworld Basic',
        menge: 1,
        einzelpreisCent: 699,
        steuersatzProzent: 19,
        gesamtCent: 699,
      },
    ],
    nettoCent: 587,
    steuerCent: 112,
    bruttoCent: 699,
    provisioningStatus: 'ready',
    ...overrides,
  }
}

describe('KontoBestellungDetail', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('de')
    hoisted.getOrder.mockReset()
  })

  it('zeigt bei provisioningStatus=failed nicht Bereitgestellt sondern Bereitstellung fehlgeschlagen', async () => {
    hoisted.getOrder.mockResolvedValueOnce(makeOrder({ provisioningStatus: 'failed' }))

    render(
      <MemoryRouter initialEntries={['/konto/bestellungen/42']}>
        <Routes>
          <Route path="/konto/bestellungen/:id" element={<KontoBestellungDetail />} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText('Bereitstellung fehlgeschlagen')).toBeInTheDocument()
    expect(screen.queryByText('Bereitgestellt')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Zu meinen Abos/i })).not.toBeInTheDocument()
  })

  it('zeigt bei provisioningStatus=ready den Schritt Bereitgestellt und den Abos-Link', async () => {
    hoisted.getOrder.mockResolvedValueOnce(makeOrder({ provisioningStatus: 'ready' }))

    render(
      <MemoryRouter initialEntries={['/konto/bestellungen/42']}>
        <Routes>
          <Route path="/konto/bestellungen/:id" element={<KontoBestellungDetail />} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText('Bereitgestellt')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Zu meinen Abos/i })).toBeInTheDocument()
  })

  it('zeigt Fehlerzustand wenn die Bestellung nicht gefunden wird oder das Laden fehlschlaegt', async () => {
    hoisted.getOrder.mockRejectedValueOnce(new Error('Netzwerkfehler'))

    render(
      <MemoryRouter initialEntries={['/konto/bestellungen/999']}>
        <Routes>
          <Route path="/konto/bestellungen/:id" element={<KontoBestellungDetail />} />
        </Routes>
      </MemoryRouter>,
    )

    expect(
      await screen.findByText(i18n.t('shop.konto.bestellung.nichtGefunden')),
    ).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Zu meinen Abos/i })).not.toBeInTheDocument()
  })

  it('zeigt pending als laufend und ueberschreibt Bereitstellung bei status=refunded/cancelled ohne Abos-Link', async () => {
    hoisted.getOrder.mockResolvedValueOnce(makeOrder({ status: 'paid', provisioningStatus: 'pending' }))
    const { unmount } = render(
      <MemoryRouter initialEntries={['/konto/bestellungen/42']}>
        <Routes>
          <Route path="/konto/bestellungen/:id" element={<KontoBestellungDetail />} />
        </Routes>
      </MemoryRouter>,
    )
    expect(await screen.findByText(i18n.t('shop.konto.bestellung.schrittBereitstellungLaeuft'))).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Zu meinen Abos/i })).not.toBeInTheDocument()
    unmount()

    for (const [st, key] of [['refunded', 'shop.konto.status.refunded'], ['cancelled', 'shop.konto.status.cancelled']] as const) {
      hoisted.getOrder.mockResolvedValueOnce(makeOrder({ status: st, provisioningStatus: 'ready' }))
      const r = render(
        <MemoryRouter initialEntries={['/konto/bestellungen/42']}>
          <Routes>
            <Route path="/konto/bestellungen/:id" element={<KontoBestellungDetail />} />
          </Routes>
        </MemoryRouter>,
      )
      expect((await screen.findAllByText(i18n.t(key))).length).toBeGreaterThanOrEqual(2)
      expect(screen.queryByRole('link', { name: /Zu meinen Abos/i })).not.toBeInTheDocument()
      r.unmount()
    }

    // getOrder liefert undefined (404) -> Fehler-Zustandsflaeche
    hoisted.getOrder.mockResolvedValueOnce(undefined as never)
    render(
      <MemoryRouter initialEntries={['/konto/bestellungen/404']}>
        <Routes>
          <Route path="/konto/bestellungen/:id" element={<KontoBestellungDetail />} />
        </Routes>
      </MemoryRouter>,
    )
    expect(await screen.findByText(i18n.t('shop.konto.bestellung.nichtGefunden'))).toBeInTheDocument()
  })
})

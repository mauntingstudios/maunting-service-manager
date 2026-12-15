import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { KontoWeiterleitung } from './KontoWeiterleitung'

function Ort() {
  const location = useLocation()
  return <div data-testid="ort">{location.pathname + location.search}</div>
}

function zeige(pfad: string) {
  render(
    <MemoryRouter initialEntries={[pfad]}>
      <Routes>
        <Route path="/konto" element={<KontoWeiterleitung />} />
        <Route path="/konto/*" element={<KontoWeiterleitung />} />
        <Route path="/profile" element={<Ort />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('KontoWeiterleitung', () => {
  it.each([
    ['/konto', '/profile?tab=orders'],
    ['/konto/bestellungen', '/profile?tab=orders'],
    ['/konto/bestellungen/42', '/profile?tab=orders&order=42'],
    ['/konto/bestellungen?checkout=erfolg&bestellung=42', '/profile?tab=orders&order=42'],
    ['/konto/rechnungen', '/profile?tab=invoices'],
    ['/konto/zahlungsmethoden', '/profile?tab=payment-methods'],
    ['/konto/abos', '/profile?tab=subscriptions'],
    ['/konto/profil', '/profile'],
    ['/konto/unbekannt', '/profile'],
  ])('leitet %s auf %s um', (alt, neu) => {
    zeige(alt)
    expect(screen.getByTestId('ort')).toHaveTextContent(neu)
  })
})

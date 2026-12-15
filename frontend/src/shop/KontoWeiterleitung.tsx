import { Navigate, useLocation } from 'react-router-dom'
import { KONTO_WEGE } from './kontoWege'

/**
 * Leitet alte Adressen des Kundenbereichs (`/konto/*`) auf die passenden
 * Reiter der Profilseite um. Bestehende Bookmarks und Rechnungs-Mails laufen
 * damit weiter; die alte Kontoseite selbst gibt es nicht mehr.
 */
export function KontoWeiterleitung() {
  const { pathname, search } = useLocation()
  const pfad = pathname.replace(/\/+$/, '') || '/'
  const bestellungImPfad = /^\/konto\/bestellungen\/(\d+)$/.exec(pfad)?.[1]
  const bestellungAusQuery = new URLSearchParams(search).get('bestellung')
  const bestellung = bestellungImPfad ?? (bestellungAusQuery && /^\d+$/.test(bestellungAusQuery) ? bestellungAusQuery : null)

  if (pfad === '/konto' || pfad === '/konto/bestellungen' || pfad.startsWith('/konto/bestellungen/')) {
    return <Navigate to={bestellung ? KONTO_WEGE.bestellung(bestellung) : KONTO_WEGE.bestellungen} replace />
  }
  if (pfad === '/konto/rechnungen') return <Navigate to={KONTO_WEGE.rechnungen} replace />
  if (pfad === '/konto/zahlungsmethoden') return <Navigate to={KONTO_WEGE.zahlungsmethoden} replace />
  if (pfad === '/konto/abos') return <Navigate to={KONTO_WEGE.abos} replace />
  return <Navigate to="/profile" replace />
}

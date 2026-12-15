/**
 * Die festen Ziele des Kundenbereichs auf der Profilseite.
 *
 * Früher lag der Kundenbereich unter `/konto/*`. Alte Adressen leiten dorthin
 * um; alle internen Links kommen aus dieser Datei, damit es nur eine Quelle
 * für die Reiter-Namen gibt.
 */
export const KONTO_WEGE = {
  bestellungen: '/profile?tab=orders',
  rechnungen: '/profile?tab=invoices',
  zahlungsmethoden: '/profile?tab=payment-methods',
  abos: '/profile?tab=subscriptions',
  bestellung: (id: string | number) => `/profile?tab=orders&order=${encodeURIComponent(String(id))}`,
} as const

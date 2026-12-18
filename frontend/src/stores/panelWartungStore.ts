import { create } from 'zustand'

export interface PanelWartungBranding {
  name: string
  tagline: string
  logoMode: 'default' | 'custom'
  logoUrl: string | null
}

interface PanelWartungState {
  aktiv: boolean
  titel: string | null
  grund: string | null
  wiederholenIn: number
  endsAt: string | null
  branding: PanelWartungBranding | null
  melde: (detail: Record<string, unknown>) => void
  beende: () => void
}

function text(wert: unknown): string | null {
  return typeof wert === 'string' && wert.trim() ? wert.trim() : null
}

function zahl(wert: unknown, fallback: number): number {
  const n = Number(wert)
  return Number.isFinite(n) && n > 0 ? Math.round(n) : fallback
}

function brandingAus(detail: Record<string, unknown>): PanelWartungBranding | null {
  const raw = detail.branding
  if (!raw || typeof raw !== 'object') return null
  const b = raw as Record<string, unknown>
  const logoUrl = text(b.logo_url)
  const name = text(b.name)
  if (!name) return null
  return {
    name,
    tagline: text(b.tagline) ?? '',
    logoMode: b.logo_mode === 'custom' && logoUrl ? 'custom' : 'default',
    logoUrl,
  }
}

/**
 * Zustand der Panel-Wartungsseite. Der API-Client meldet hier jede
 * `panel_maintenance`-Antwort (503), damit die Oberfläche unabhängig vom
 * gerade offenen Bereich sofort die Wartungsseite zeigt statt einer
 * generischen Fehlermeldung. Betreiber mit Zugriffsrecht erhalten von der
 * Middleware nie 503 und sehen die Wartungsseite deshalb nicht.
 */
export const usePanelWartungStore = create<PanelWartungState>((set) => ({
  aktiv: false,
  titel: null,
  grund: null,
  wiederholenIn: 300,
  endsAt: null,
  branding: null,
  melde: (detail) =>
    set((state) => {
      const branding = brandingAus(detail)
      return {
        aktiv: true,
        titel: text(detail.title) ?? (detail.title === undefined ? state.titel : null),
        grund: text(detail.public_reason) ?? (detail.public_reason === undefined ? state.grund : null),
        wiederholenIn: zahl(detail.retry_after_seconds, state.wiederholenIn),
        endsAt: text(detail.ends_at) ?? (detail.ends_at === undefined ? state.endsAt : null),
        branding: branding ?? state.branding,
      }
    }),
  beende: () =>
    set({
      aktiv: false,
      titel: null,
      grund: null,
      wiederholenIn: 300,
      endsAt: null,
      branding: null,
    }),
}))

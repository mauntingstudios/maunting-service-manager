import { create } from 'zustand'
import type { MePermissions } from '@/types/permissions'

/** Rechte, die vom Panel-Zugriff während einer Wartung ausgenommen sind. */
export const WARTUNGSZUGRIFF_RECHTE = ['monitoring.operator.manage', 'panel.maintenance.access'] as const

export function hatWartungsBetreiberZugriff(me: MePermissions | null | undefined): boolean {
  if (!me || typeof me !== 'object') return false
  if (me.is_owner) return true
  const keys = Array.isArray(me.global_keys) ? me.global_keys : []
  return WARTUNGSZUGRIFF_RECHTE.some((key) => keys.includes(key))
}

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
 * generischen Fehlermeldung. Betreiber mit Zugriffsrecht sehen stattdessen
 * einen Hinweisbanner über dem Panel und können die Wartung dort beenden.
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

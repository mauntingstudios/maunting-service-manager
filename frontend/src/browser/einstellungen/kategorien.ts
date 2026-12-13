import type { LucideIcon } from 'lucide-react'
import {
  Blocks,
  Bot,
  Clock,
  Download,
  EyeOff,
  Gauge,
  History,
  Info,
  KeyRound,
  Layers,
  Link2,
  Mail,
  Palette,
  Puzzle,
  Search,
  Shield,
  ShieldBan,
  ShieldCheck,
  SlidersHorizontal,
  Smartphone,
  User,
  Users,
} from 'lucide-react'

export type Kategorie =
  | 'allgemein'
  | 'suche'
  | 'schutz'
  | 'jugendschutz'
  | 'verlauf'
  | 'passwoerter'
  | 'downloads'
  | 'erweiterungen'
  | 'design'
  | 'leistung'
  | 'dienste'
  | 'profil'
  | 'konto'
  | 'aktivitaet'
  | 'sammlung'
  | 'sicherheit'
  | 'geraete'
  | 'privatsphaere'
  | 'soziales'
  | 'verbindungen'
  | 'ki'
  | 'ueber'

export const KATEGORIEN: { id: Kategorie; symbol: LucideIcon; unterpunkt?: boolean }[] = [
  { id: 'allgemein', symbol: SlidersHorizontal },
  { id: 'suche', symbol: Search },
  { id: 'schutz', symbol: ShieldCheck },
  { id: 'jugendschutz', symbol: ShieldBan },
  { id: 'verlauf', symbol: History },
  { id: 'passwoerter', symbol: KeyRound },
  { id: 'downloads', symbol: Download },
  { id: 'erweiterungen', symbol: Puzzle },
  { id: 'design', symbol: Palette },
  { id: 'leistung', symbol: Gauge },
  { id: 'dienste', symbol: Blocks },
  { id: 'profil', symbol: User, unterpunkt: true },
  { id: 'konto', symbol: Mail, unterpunkt: true },
  { id: 'aktivitaet', symbol: Clock, unterpunkt: true },
  { id: 'sammlung', symbol: Layers, unterpunkt: true },
  { id: 'sicherheit', symbol: Shield, unterpunkt: true },
  { id: 'geraete', symbol: Smartphone, unterpunkt: true },
  { id: 'privatsphaere', symbol: EyeOff, unterpunkt: true },
  { id: 'soziales', symbol: Users, unterpunkt: true },
  { id: 'verbindungen', symbol: Link2, unterpunkt: true },
  { id: 'ki', symbol: Bot, unterpunkt: true },
  { id: 'ueber', symbol: Info },
]

/**
 * Was das Gerät kann: auf Android schlafen Tabs nicht nach Regeln des Browsers,
 * und Erweiterungen kennt die WebView nicht. Konto-Unterpunkte gehören zum
 * gekoppelten MSM-Konto.
 */
export function sichtbareKategorien(
  android: boolean,
  gekoppelt = false,
  social = true,
  passes = true,
) {
  return KATEGORIEN.filter((k) => {
    if (android && (k.id === 'leistung' || k.id === 'erweiterungen')) return false
    if (
      (k.id === 'sicherheit' ||
        k.id === 'geraete' ||
        k.id === 'verbindungen' ||
        k.id === 'profil' ||
        k.id === 'konto' ||
        k.id === 'ki') &&
      !gekoppelt
    ) {
      return false
    }
    if ((k.id === 'soziales' || k.id === 'aktivitaet' || k.id === 'privatsphaere') && (!gekoppelt || !social)) {
      return false
    }
    if (k.id === 'sammlung' && (!gekoppelt || !passes)) return false
    return true
  })
}

/** Unterseite mit der Datenschutzerklärung, erreichbar aus „Über“. */
export const DATENSCHUTZ_TEIL = 'datenschutzerklaerung'

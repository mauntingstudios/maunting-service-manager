/**
 * Lokale Sicherheitsanalyse für entschlüsselte Passwörter im Tresor.
 * Reine Funktionen ohne Netz oder Store: liefert niemals Klartext-Passwörter
 * in der Rückgabe, damit sie sicher im UI-State gehalten werden können.
 */
import { passwortPunkte, sichtbareEintraege } from './vaultKennzahlen'
import type { VaultItem } from './vaultEintrag'

export const SCHWACH_SCHWELLE = 50

export interface SchwachesPasswort {
  item: VaultItem
  punkte: number
}

export interface MehrfachGruppe {
  id: string
  items: VaultItem[]
  anzahl: number
}

export interface PasswortSicherheitsAnalyse {
  schwach: SchwachesPasswort[]
  mehrfach: MehrfachGruppe[]
  schwachIds: Set<string>
  mehrfachIds: Set<string>
}

export function analysierePasswortSicherheit(items: VaultItem[]): PasswortSicherheitsAnalyse {
  const logins = sichtbareEintraege(items).filter(
    (item) => (item.category ?? 'login') === 'login' && Boolean(item.password),
  )

  const schwach: SchwachesPasswort[] = []
  const schwachIds = new Set<string>()
  const nachPasswort = new Map<string, VaultItem[]>()

  for (const item of logins) {
    const punkte = passwortPunkte(item.password)
    if (punkte < SCHWACH_SCHWELLE) {
      schwach.push({ item, punkte })
      schwachIds.add(item.id)
    }
    const gruppe = nachPasswort.get(item.password)
    if (gruppe) {
      gruppe.push(item)
    } else {
      nachPasswort.set(item.password, [item])
    }
  }

  schwach.sort((a, b) => a.punkte - b.punkte || a.item.service.localeCompare(b.item.service, 'de'))

  const mehrfach: MehrfachGruppe[] = []
  const mehrfachIds = new Set<string>()
  let gruppeNr = 1

  for (const gruppe of nachPasswort.values()) {
    if (gruppe.length < 2) continue
    const sortiert = [...gruppe].sort((a, b) => a.service.localeCompare(b.service, 'de'))
    for (const item of sortiert) mehrfachIds.add(item.id)
    mehrfach.push({
      id: `dup-${gruppeNr++}-${sortiert[0].id}`,
      items: sortiert,
      anzahl: sortiert.length,
    })
  }

  mehrfach.sort((a, b) => b.anzahl - a.anzahl || a.items[0].service.localeCompare(b.items[0].service, 'de'))

  return { schwach, mehrfach, schwachIds, mehrfachIds }
}

/** Zählt eindeutige betroffene Einträge über Datenlecks, schwache und mehrfache Passwörter. */
export function zaehleSicherheitsRisiken(
  analyse: PasswortSicherheitsAnalyse,
  leckTreffer: Record<string, number>,
  gueltigeIds?: Set<string>,
): number {
  const ids = new Set<string>()
  for (const id of analyse.schwachIds) ids.add(id)
  for (const id of analyse.mehrfachIds) ids.add(id)
  for (const [id, count] of Object.entries(leckTreffer)) {
    if (count > 0 && (!gueltigeIds || gueltigeIds.has(id))) ids.add(id)
  }
  return ids.size
}

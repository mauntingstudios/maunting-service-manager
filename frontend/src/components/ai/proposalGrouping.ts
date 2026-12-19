import type { AiActionProposal } from '@/api/ai'

export type GroupedProposalSlot<T> =
  | { kind: 'entry'; entry: T }
  | { kind: 'batch'; id: string; proposals: AiActionProposal[] }

/**
 * Bündelt offene Vorschläge (`status === 'proposed'`) desselben Laufs
 * (`run_id`) zu genau einer Sammel-Bestätigungskarte.
 *
 * - Einzelne Vorschläge bleiben eine normale Einzelkarte (kein Verhalten geht verloren).
 * - Bereits ausgeführte/autonome Aktionen bleiben eigene Einträge, damit im
 *   autonomen Modus nur die offenen kritischen Aktionen gebündelt werden.
 * - Offene Vorschläge ohne `run_id` bleiben einzeln, sofern sie nicht eindeutig
 *   zusammengehören.
 */
export function groupPendingProposalsByRun<T extends { kind: string; id: string; proposal?: AiActionProposal }>(
  entries: T[],
): GroupedProposalSlot<T>[] {
  const counts = new Map<string, number>()
  for (const entry of entries) {
    if (entry.kind === 'proposal' && entry.proposal?.status === 'proposed' && entry.proposal.run_id) {
      const rid = entry.proposal.run_id
      counts.set(rid, (counts.get(rid) ?? 0) + 1)
    }
  }

  const emittedRuns = new Set<string>()
  const grouped = new Map<string, AiActionProposal[]>()
  for (const entry of entries) {
    if (entry.kind === 'proposal' && entry.proposal?.status === 'proposed' && entry.proposal.run_id) {
      const rid = entry.proposal.run_id
      if ((counts.get(rid) ?? 0) >= 2) {
        const list = grouped.get(rid) ?? []
        list.push(entry.proposal)
        grouped.set(rid, list)
      }
    }
  }

  const out: GroupedProposalSlot<T>[] = []
  for (const entry of entries) {
    if (entry.kind === 'proposal' && entry.proposal?.status === 'proposed' && entry.proposal.run_id) {
      const rid = entry.proposal.run_id
      if ((counts.get(rid) ?? 0) >= 2) {
        if (!emittedRuns.has(rid)) {
          emittedRuns.add(rid)
          out.push({ kind: 'batch', id: `batch:${rid}`, proposals: grouped.get(rid) ?? [] })
        }
        continue
      }
    }
    out.push({ kind: 'entry', entry })
  }
  return out
}

/** Wie oben, aber für flache Listen aus `AiActionProposal` (z. B. Voice-Ansicht). */
export function groupOpenProposalList(
  proposals: AiActionProposal[],
): Array<{ kind: 'single'; proposal: AiActionProposal } | { kind: 'batch'; id: string; proposals: AiActionProposal[] }> {
  const counts = new Map<string, number>()
  for (const p of proposals) {
    if (p.status === 'proposed' && p.run_id) {
      counts.set(p.run_id, (counts.get(p.run_id) ?? 0) + 1)
    }
  }
  const emitted = new Set<string>()
  const buckets = new Map<string, AiActionProposal[]>()
  for (const p of proposals) {
    if (p.status === 'proposed' && p.run_id && (counts.get(p.run_id) ?? 0) >= 2) {
      const list = buckets.get(p.run_id) ?? []
      list.push(p)
      buckets.set(p.run_id, list)
    }
  }
  const out: Array<{ kind: 'single'; proposal: AiActionProposal } | { kind: 'batch'; id: string; proposals: AiActionProposal[] }> = []
  for (const p of proposals) {
    if (p.status === 'proposed' && p.run_id && (counts.get(p.run_id) ?? 0) >= 2) {
      if (!emitted.has(p.run_id)) {
        emitted.add(p.run_id)
        out.push({ kind: 'batch', id: `batch:${p.run_id}`, proposals: buckets.get(p.run_id) ?? [] })
      }
      continue
    }
    out.push({ kind: 'single', proposal: p })
  }
  return out
}

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import type { AiActionProposal } from '@/api/ai'
import { groupOpenProposalList, groupPendingProposalsByRun } from './proposalGrouping'
import { AiActionBatchProposalCard } from './AiActionProposalCard'

const mockExecuteBatch = vi.fn()
const mockRejectBatch = vi.fn()
const mockConfirm = vi.fn()

vi.mock('@/api/ai', () => ({
  aiApi: {
    executeActionsBatch: (...args: unknown[]) => mockExecuteBatch(...args),
    rejectActionsBatch: (...args: unknown[]) => mockRejectBatch(...args),
    getAction: vi.fn(),
  },
}))

vi.mock('@/stores/confirmStore', () => ({
  confirm: (...args: unknown[]) => mockConfirm(...args),
}))

vi.mock('@/stores/toastStore', () => ({
  toast: {
    success: vi.fn(),
    warning: vi.fn(),
    error: vi.fn(),
    info: vi.fn(),
  },
}))

function makeProposal(overrides: Partial<AiActionProposal> = {}): AiActionProposal {
  return {
    id: overrides.id ?? 'p-1',
    conversation_id: 'c-1',
    server_id: null,
    tool_name: 'propose_role_set',
    proposal_type: 'write',
    preview: {
      operation: 'role_set',
      name: 'Support',
      changes: [{ field: 'docs_storage_mb', before: 100, after: 500 }],
    },
    expected_revision: null,
    requires_confirmation: true,
    autonomous: false,
    reason: 'Speicher anpassen',
    expected_effect: '500 MiB Docs-Speicher',
    status: 'proposed',
    task_id: null,
    error_code: null,
    run_id: 'run-1',
    created_at: new Date().toISOString(),
    ...overrides,
  }
}

describe('proposalGrouping & AiActionBatchProposalCard', () => {
  beforeAll(async () => {
    await i18n.changeLanguage('de')
  })

  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('bündelt nur offene Vorschläge desselben Laufs und lässt autonome Aktionen getrennt', () => {
    const p1 = makeProposal({ id: 'p-1', run_id: 'r1', status: 'proposed' })
    const p2 = makeProposal({ id: 'p-2', run_id: 'r1', status: 'proposed' })
    const auto = makeProposal({ id: 'p-auto', run_id: 'r1', status: 'succeeded', autonomous: true })
    const single = makeProposal({ id: 'p-3', run_id: 'r2', status: 'proposed' })

    const slots = groupPendingProposalsByRun([
      { kind: 'proposal', id: p1.id, proposal: p1 },
      { kind: 'proposal', id: auto.id, proposal: auto },
      { kind: 'proposal', id: p2.id, proposal: p2 },
      { kind: 'proposal', id: single.id, proposal: single },
    ])

    expect(slots).toHaveLength(3)
    expect(slots[0].kind).toBe('batch')
    if (slots[0].kind === 'batch') {
      expect(slots[0].proposals.map((p) => p.id)).toEqual(['p-1', 'p-2'])
    }
    expect(slots[1].kind).toBe('entry')
    expect(slots[2].kind).toBe('entry')

    const flat = groupOpenProposalList([p1, p2, single])
    expect(flat).toHaveLength(2)
    expect(flat[0].kind).toBe('batch')
    expect(flat[1].kind).toBe('single')
  })

  it('zeigt vorher -> nachher, führt alle aus und meldet Teilfehler klar', async () => {
    const p1 = makeProposal({ id: 'p-1' })
    const p2 = makeProposal({
      id: 'p-2',
      preview: {
        operation: 'role_set',
        name: 'Moderator',
        changes: [{ field: 'monitoring_quota.monitoring_max_servers', before: 2, after: 10 }],
      },
    })
    const onChange = vi.fn()
    mockExecuteBatch.mockResolvedValue({
      results: [
        { id: 'p-1', tool_name: 'propose_role_set', status: 'succeeded', proposal: { ...p1, status: 'succeeded' } },
        { id: 'p-2', tool_name: 'propose_role_set', status: 'failed', error_code: 'AI_ACTION_REVISION_CONFLICT', proposal: { ...p2, status: 'failed' } },
      ],
      succeeded_count: 1,
      executing_count: 0,
      rejected_count: 0,
      failed_count: 1,
    })

    render(<AiActionBatchProposalCard proposals={[p1, p2]} onChange={onChange} />)

    expect(screen.getByText('2 Änderungen warten auf Bestätigung')).toBeInTheDocument()
    expect(screen.getByText('docs_storage_mb: 100 → 500')).toBeInTheDocument()
    expect(screen.getByText('monitoring_quota.monitoring_max_servers: 2 → 10')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Alle bestätigen' }))

    await waitFor(() => expect(mockExecuteBatch).toHaveBeenCalledWith(['p-1', 'p-2']))
    expect(onChange).toHaveBeenCalledTimes(2)
    expect(screen.getByText('1 von 2 ausgeführt, 1 fehlgeschlagen.')).toBeInTheDocument()
    expect(screen.getByText('Fehler: AI_ACTION_REVISION_CONFLICT')).toBeInTheDocument()
  })

  it('zeigt nach vollständigem Erfolg keinen Teilfehler-Hinweis', async () => {
    const p1 = makeProposal({ id: 'p-1' })
    const p2 = makeProposal({ id: 'p-2' })
    mockExecuteBatch.mockResolvedValue({
      results: [
        { id: 'p-1', tool_name: 'propose_role_set', status: 'succeeded', proposal: { ...p1, status: 'succeeded' } },
        { id: 'p-2', tool_name: 'propose_role_set', status: 'succeeded', proposal: { ...p2, status: 'succeeded' } },
      ],
      succeeded_count: 2,
      executing_count: 0,
      rejected_count: 0,
      failed_count: 0,
    })

    render(<AiActionBatchProposalCard proposals={[p1, p2]} onChange={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Alle bestätigen' }))

    await waitFor(() => expect(mockExecuteBatch).toHaveBeenCalledWith(['p-1', 'p-2']))
    expect(screen.getAllByText('2 Änderungen ausgeführt.').length).toBeGreaterThan(0)
    expect(screen.queryByText(/von 2 ausgeführt/)).not.toBeInTheDocument()
  })

  it('meldet beim Ablehnen Teilfehler korrekt', async () => {
    const p1 = makeProposal({ id: 'p-1' })
    const p2 = makeProposal({ id: 'p-2' })
    mockRejectBatch.mockResolvedValue({
      results: [
        { id: 'p-1', tool_name: 'propose_role_set', status: 'rejected', proposal: { ...p1, status: 'expired' } },
        { id: 'p-2', tool_name: 'propose_role_set', status: 'failed', error_code: 'AI_ACTION_EXECUTION_FAILED', proposal: { ...p2 } },
      ],
      succeeded_count: 0,
      executing_count: 0,
      rejected_count: 1,
      failed_count: 1,
    })

    render(<AiActionBatchProposalCard proposals={[p1, p2]} onChange={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Alle ablehnen' }))

    await waitFor(() => expect(mockRejectBatch).toHaveBeenCalledWith(['p-1', 'p-2']))
    expect(screen.getAllByText('1 Änderungen abgelehnt, 1 fehlgeschlagen.').length).toBeGreaterThan(0)
    expect(screen.queryByText('1 Änderungen abgelehnt.')).not.toBeInTheDocument()
  })

  it('verwirft beim Klick auf Alle ablehnen alle Vorschläge', async () => {
    const p1 = makeProposal({ id: 'p-1' })
    const p2 = makeProposal({ id: 'p-2' })
    const onChange = vi.fn()
    mockRejectBatch.mockResolvedValue({
      results: [
        { id: 'p-1', tool_name: 'propose_role_set', status: 'rejected', proposal: { ...p1, status: 'expired' } },
        { id: 'p-2', tool_name: 'propose_role_set', status: 'rejected', proposal: { ...p2, status: 'expired' } },
      ],
      succeeded_count: 0,
      executing_count: 0,
      rejected_count: 2,
      failed_count: 0,
    })

    render(<AiActionBatchProposalCard proposals={[p1, p2]} onChange={onChange} />)
    fireEvent.click(screen.getByRole('button', { name: 'Alle ablehnen' }))

    await waitFor(() => expect(mockRejectBatch).toHaveBeenCalledWith(['p-1', 'p-2']))
    expect(onChange).toHaveBeenCalledTimes(2)
    expect(screen.getByText('2 Änderungen abgelehnt.')).toBeInTheDocument()
  })
})

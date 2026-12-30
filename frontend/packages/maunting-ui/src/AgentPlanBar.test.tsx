import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  AgentPlanBar,
  normalizeAgentPlanSteps,
  summarizeAgentPlan,
  type AgentPlanStep,
} from './AgentPlanBar'

const SAMPLE_STEPS: AgentPlanStep[] = [
  { title: 'Dateien prüfen', status: 'done' },
  { title: 'Logik anpassen', status: 'in_progress' },
  { title: 'Tests ausführen', status: 'pending' },
  { title: 'Altlast entfernt', status: 'skipped' },
  { title: 'Hinweis fehlgeschlagen', status: 'failed' },
]

describe('normalizeAgentPlanSteps & summarizeAgentPlan', () => {
  it('filtert kaputte oder bösartige Payloads sicher aus', () => {
    const cleaned = normalizeAgentPlanSteps([
      null,
      'invalid',
      { title: { foo: 1 }, status: 'in_progress' },
      { title: '   ', status: 'done' },
      { title: 'OK Schritt', status: 'bogus_status' },
      { title: 'Erledigter Schritt', status: 'done' },
    ])

    expect(cleaned).toEqual([
      { title: 'OK Schritt', status: 'pending' },
      { title: 'Erledigter Schritt', status: 'done' },
    ])
    expect(normalizeAgentPlanSteps('not-an-array')).toEqual([])
    expect(normalizeAgentPlanSteps(null)).toEqual([])
  })

  it('unterscheidet erledigte, offene und fehlgeschlagene Pläne korrekt', () => {
    expect(summarizeAgentPlan([
      { title: 'A', status: 'done' },
      { title: 'B', status: 'skipped' },
    ]).allResolved).toBe(true)

    const withFailed = summarizeAgentPlan([
      { title: 'A', status: 'done' },
      { title: 'B', status: 'failed' },
    ])
    expect(withFailed.allResolved).toBe(false)
    expect(withFailed.failedCount).toBe(1)
  })
})

describe('AgentPlanBar', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('rendert nichts bei leerer Schrittliste', () => {
    const { container } = render(<AgentPlanBar steps={[]} active />)
    expect(container.firstChild).toBeNull()
  })

  it('klappt beim ersten Plan automatisch auf und nach autoCollapseMs wieder ein', () => {
    vi.useFakeTimers()
    const { rerender } = render(
      <AgentPlanBar steps={[]} active autoCollapseMs={4000} />,
    )

    rerender(
      <AgentPlanBar steps={SAMPLE_STEPS} active autoCollapseMs={4000} />,
    )

    const toggle = screen.getByRole('button', { name: /Aufgabenliste einklappen/i })
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    expect(screen.getByText('1 / 5')).toBeTruthy()
    const list = screen.getByRole('list')
    expect(within(list).getByText('Logik anpassen')).toBeTruthy()

    act(() => {
      vi.advanceTimersByTime(4000)
    })

    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(screen.getByRole('button', { name: /Aufgabenliste ausklappen/i })).toBeTruthy()
    expect(list.parentElement?.parentElement?.getAttribute('aria-hidden')).toBe('true')
  })

  it('klappt einen bereits abgeschlossenen Plan beim initialen Mount (active=false) nicht unnötig auf', () => {
    render(
      <AgentPlanBar
        steps={[{ title: 'Fertig', status: 'done' }]}
        active={false}
        autoCollapseMs={4000}
      />,
    )
    const toggle = screen.getByRole('button', { name: /Aufgabenliste ausklappen/i })
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(screen.getByText('Erledigt')).toBeTruthy()
  })

  it('bricht den Auto-Collapse-Timer ab und bewahrt die manuelle Entscheidung nach active: true -> false', () => {
    vi.useFakeTimers()
    const { rerender } = render(
      <AgentPlanBar steps={[]} active autoCollapseMs={4000} />,
    )
    rerender(
      <AgentPlanBar steps={SAMPLE_STEPS} active autoCollapseMs={4000} />,
    )

    const toggle = screen.getByRole('button', { name: /Aufgabenliste einklappen/i })
    fireEvent.click(toggle)
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    fireEvent.click(toggle)
    expect(toggle.getAttribute('aria-expanded')).toBe('true')

    act(() => {
      vi.advanceTimersByTime(10_000)
    })
    expect(toggle.getAttribute('aria-expanded')).toBe('true')

    rerender(
      <AgentPlanBar steps={SAMPLE_STEPS} active={false} autoCollapseMs={4000} />,
    )
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
  })

  it('klappt beim Abschluss (active: true -> false) automatisch ein', () => {
    vi.useFakeTimers()
    const doneSteps: AgentPlanStep[] = [
      { title: 'Prüfen', status: 'done' },
      { title: 'Umsetzen', status: 'done' },
    ]
    const { rerender } = render(
      <AgentPlanBar steps={[]} active autoCollapseMs={10_000} />,
    )
    rerender(
      <AgentPlanBar steps={doneSteps} active autoCollapseMs={10_000} />,
    )
    expect(screen.getByRole('button', { name: /Aufgabenliste einklappen/i }).getAttribute('aria-expanded')).toBe('true')

    rerender(
      <AgentPlanBar steps={doneSteps} active={false} autoCollapseMs={10_000} />,
    )
    expect(screen.getByRole('button', { name: /Aufgabenliste ausklappen/i }).getAttribute('aria-expanded')).toBe('false')
    expect(screen.getByText('Erledigt')).toBeTruthy()
  })

  it('klappt nach 0 -> N -> 0 -> M wieder frisch auf und nutzt kein natives title-Attribut', () => {
    const onDismiss = vi.fn()
    const { container, rerender } = render(
      <AgentPlanBar steps={SAMPLE_STEPS} active variant="default" autoCollapseMs={0} onDismiss={onDismiss} />,
    )
    expect(screen.queryByRole('button', { name: /ausblenden/i })).toBeNull()
    expect(container.querySelector('[title]')).toBeNull()

    rerender(<AgentPlanBar steps={[]} active variant="default" autoCollapseMs={0} onDismiss={onDismiss} />)
    expect(container.firstChild).toBeNull()

    rerender(<AgentPlanBar steps={SAMPLE_STEPS} active variant="default" autoCollapseMs={0} onDismiss={onDismiss} />)
    expect(screen.getByRole('button', { name: /Aufgabenliste einklappen/i }).getAttribute('aria-expanded')).toBe('true')

    rerender(<AgentPlanBar steps={SAMPLE_STEPS} active={false} variant="default" autoCollapseMs={0} onDismiss={onDismiss} />)
    const dismissBtn = screen.getByRole('button', { name: /ausblenden/i })
    fireEvent.click(dismissBtn)
    expect(onDismiss).toHaveBeenCalledTimes(1)
    expect(container.querySelector('[title]')).toBeNull()
  })
})

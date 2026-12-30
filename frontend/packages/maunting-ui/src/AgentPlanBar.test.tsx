import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { AgentPlanBar, type AgentPlanStep } from './AgentPlanBar'

const SAMPLE_STEPS: AgentPlanStep[] = [
  { title: 'Dateien prüfen', status: 'done' },
  { title: 'Logik anpassen', status: 'in_progress' },
  { title: 'Tests ausführen', status: 'pending' },
  { title: 'Altlast entfernt', status: 'skipped' },
  { title: 'Hinweis fehlgeschlagen', status: 'failed' },
]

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
    expect(screen.getByText('2 / 5'.replace('2', '1'))).toBeTruthy()
    expect(screen.getAllByText('Logik anpassen').length).toBeGreaterThanOrEqual(1)

    act(() => {
      vi.advanceTimersByTime(4000)
    })

    expect(toggle.getAttribute('aria-expanded')).toBe('false')
  })

  it('bricht den Auto-Collapse-Timer ab, sobald der Nutzer manuell klickt', () => {
    vi.useFakeTimers()
    const { rerender } = render(
      <AgentPlanBar steps={[]} active autoCollapseMs={4000} />,
    )
    rerender(
      <AgentPlanBar steps={SAMPLE_STEPS} active autoCollapseMs={4000} />,
    )

    const toggle = screen.getByRole('button')
    expect(toggle.getAttribute('aria-expanded')).toBe('true')

    // Nutzer klappt zu und direkt wieder auf
    fireEvent.click(toggle)
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    fireEvent.click(toggle)
    expect(toggle.getAttribute('aria-expanded')).toBe('true')

    act(() => {
      vi.advanceTimersByTime(10_000)
    })

    // Bleibt offen, weil der Nutzer manuell gesteuert hat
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
    expect(screen.getByRole('button').getAttribute('aria-expanded')).toBe('true')

    rerender(
      <AgentPlanBar steps={doneSteps} active={false} autoCollapseMs={10_000} />,
    )
    expect(screen.getAllByRole('button')[0].getAttribute('aria-expanded')).toBe('false')
    expect(screen.getByText('Erledigt')).toBeTruthy()
  })

  it('zeigt den Schließen-Knopf nur im inaktiven Zustand und nutzt kein natives title-Attribut', () => {
    const onDismiss = vi.fn()
    const { container, rerender } = render(
      <AgentPlanBar steps={SAMPLE_STEPS} active onDismiss={onDismiss} />,
    )

    expect(screen.queryByRole('button', { name: /ausblenden/i })).toBeNull()
    expect(container.querySelector('[title]')).toBeNull()

    rerender(
      <AgentPlanBar steps={SAMPLE_STEPS} active={false} onDismiss={onDismiss} />,
    )

    const dismissBtn = screen.getByRole('button', { name: /ausblenden/i })
    fireEvent.click(dismissBtn)
    expect(onDismiss).toHaveBeenCalledTimes(1)
    expect(container.querySelector('[title]')).toBeNull()
  })
})

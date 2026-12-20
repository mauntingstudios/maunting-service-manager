import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const reducedMock = vi.fn((url: string | null | undefined) => url ?? null)

vi.mock('@/lib/useReducedMotionUrl', () => ({
  useReducedMotionUrl: (url: string | null | undefined) => reducedMock(url),
}))

vi.mock('@/hooks/useBildquelle', () => ({
  useBildquelle: (url: string | null | undefined) => ({
    quelle: url ?? null,
    fehlgeschlagen: false,
    bildFehler: vi.fn(),
  }),
}))

import { PassPlanIcon } from './PassPlanIcon'

describe('PassPlanIcon', () => {
  beforeEach(() => {
    reducedMock.mockImplementation((url) => url ?? null)
  })

  it('rendert ein hochgeladenes Icon über useReducedMotionUrl', () => {
    reducedMock.mockReturnValue('/api/passes/plans/2/icon?v=abc&static=1')
    render(
      <PassPlanIcon
        iconUrl="/api/passes/plans/2/icon?v=abc"
        planSlug="pro"
        planName="Pro"
      />,
    )
    const img = screen.getByRole('img', { name: 'Pro Icon' })
    expect(img).toHaveAttribute('src', '/api/passes/plans/2/icon?v=abc&static=1')
    expect(reducedMock).toHaveBeenCalledWith('/api/passes/plans/2/icon?v=abc')
  })

  it('nutzt das mitgelieferte Standard-Icon für Standard-Stufen ohne eigenes Bild', () => {
    render(<PassPlanIcon planSlug="max" planName="Max" />)
    const img = screen.getByRole('img', { name: 'Max Icon' })
    expect(img.getAttribute('src')).toBeTruthy()
  })

  it('fällt für unbekannte Stufen ohne Icon auf die Award-Medaille zurück', () => {
    const { container } = render(<PassPlanIcon planSlug="enterprise" planName="Enterprise" />)
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
    expect(container.querySelector('svg')).toBeInTheDocument()
  })

  it('rendert dekorativ ohne Alt-Text', () => {
    const { container } = render(<PassPlanIcon planSlug="free" planName="Free" decorative />)
    const img = container.querySelector('img')
    expect(img).toHaveAttribute('alt', '')
    fireEvent.error(img!)
    expect(img).toBeInTheDocument()
  })
})

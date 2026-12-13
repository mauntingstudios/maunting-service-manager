import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { SeitenPager } from './SeitenPager'

describe('SeitenPager', () => {
  it('zeigt ab Seite 12 und Seite 150 unbegrenzte dynamische Seitenzahlen mit Rücksprung auf 1', () => {
    const onSeite = vi.fn()
    const onWeitere = vi.fn()

    const { rerender } = render(
      <SeitenPager seite={12} mehr={true} laedt={false} onSeite={onSeite} onWeitere={onWeitere} />,
    )

    expect(screen.getByRole('button', { name: '1' })).toBeInTheDocument()
    expect(screen.getByText('…')).toBeInTheDocument()
    for (const nr of ['10', '11', '12', '13', '14']) {
      expect(screen.getByRole('button', { name: nr })).toBeInTheDocument()
    }
    expect(screen.getByRole('button', { name: '12' })).toHaveAttribute('aria-current', 'page')

    rerender(<SeitenPager seite={150} mehr={true} laedt={false} onSeite={onSeite} onWeitere={onWeitere} />)
    for (const nr of ['148', '149', '150', '151', '152']) {
      expect(screen.getByRole('button', { name: nr })).toBeInTheDocument()
    }

    fireEvent.click(screen.getByRole('button', { name: '151' }))
    expect(onSeite).toHaveBeenCalledWith(151)

    fireEvent.click(screen.getByRole('button', { name: '1' }))
    expect(onSeite).toHaveBeenCalledWith(1)
  })

  it('sperrt Folgeseiten bei mehr=false und blendet bei Seite 1 ohne weitere Treffer komplett aus', () => {
    const { container, rerender } = render(
      <SeitenPager seite={12} mehr={false} laedt={false} onSeite={vi.fn()} onWeitere={vi.fn()} />,
    )
    expect(screen.getByRole('button', { name: '12' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '13' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Weiter|Nächste|Next/i })).toBeDisabled()

    rerender(<SeitenPager seite={1} mehr={false} laedt={false} onSeite={vi.fn()} onWeitere={vi.fn()} />)
    expect(container.firstChild).toBeNull()
  })
})

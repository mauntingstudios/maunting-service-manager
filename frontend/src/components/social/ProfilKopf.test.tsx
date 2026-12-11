import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import i18n from '@/i18n'
import { ProfilKopf } from './ProfilKopf'

describe('ProfilKopf', () => {
  it('zeigt Name, optionale Vorbereitungs-Props und setzt keine nativen title-Attribute', () => {
    const { container } = render(
      <ProfilKopf
        username="mara"
        bannerUrl="https://example.invalid/banner.webp"
        frameUrl="https://example.invalid/frame.png"
        accountLevel={12}
      />,
    )

    expect(screen.getByRole('heading', { name: 'mara' })).toBeInTheDocument()
    expect(screen.getByText(i18n.t('social.profile.levelBadge', { level: 12 }))).toBeInTheDocument()

    const bilder = Array.from(container.querySelectorAll('img')).map((img) => img.getAttribute('src'))
    expect(bilder).toContain('https://example.invalid/banner.webp')
    expect(bilder).toContain('https://example.invalid/frame.png')
    expect(container.querySelectorAll('[title]')).toHaveLength(0)
  })

  it('zieht im Kompakt- und Vollmodus nur den Avatar in den Banner und hält Aktions-Buttons darunter', () => {
    const { container } = render(
      <ProfilKopf
        username="mara"
        kompakt
        actions={<button type="button">Nachricht</button>}
      />,
    )

    const aktionKnopf = screen.getByRole('button', { name: 'Nachricht' })
    const aktionWrapper = aktionKnopf.parentElement
    const zeilenWrapper = aktionWrapper?.parentElement
    expect(aktionWrapper?.className).not.toContain('-mt-')
    expect(zeilenWrapper?.className).not.toContain('-mt-')
    expect(zeilenWrapper?.className).not.toContain('sm:flex-row')
    expect(container.querySelector('[class*="-mt-8"]')).not.toBeNull()
  })
})

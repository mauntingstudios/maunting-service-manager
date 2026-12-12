import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const indexCss = readFileSync(resolve(__dirname, '../index.css'), 'utf8')
const stylesCss = readFileSync(resolve(__dirname, '../../packages/maunting-ui/src/styles.css'), 'utf8')

describe('Saisonale CSS-Invarianten (kein outline-none-/Hover-/Header-Drift)', () => {
  it('uebersteuert Tailwind outline-none nicht mit ungelayerter outline-color auf Formularfeldern', () => {
    expect(indexCss).not.toMatch(/html\[data-season\]\s+(?:input|textarea|select):focus-visible/i)
    expect(indexCss).not.toMatch(/html\[data-season\][^}]*outline-color\s*:/i)
  })

  it('setzt keinen pauschalen Glow auf alle button:hover-Elemente', () => {
    expect(indexCss).not.toMatch(/html\[data-season\]\s+button\s*:hover/i)
    expect(indexCss).not.toMatch(/html\[data-season\]\s+button:not\(/i)
  })

  it('haelt .msm-page-header bei aktiver Saison transparent ohne Schatten und mit vertikalem 180deg-Balken', () => {
    const headerBlock = indexCss.match(/html\[data-season\]\s+\.msm-page-header\s*\{([^}]*)\}/)?.[1] ?? ''
    expect(headerBlock).not.toMatch(/box-shadow\s*:/i)
    expect(headerBlock).not.toMatch(/background\s*:/i)
    expect(headerBlock).toMatch(/border-bottom-color\s*:/)

    const beforeBlock = indexCss.match(/html\[data-season\]\s+\.msm-page-header::before\s*\{([^}]*)\}/)?.[1] ?? ''
    expect(beforeBlock).toContain('180deg')
    expect(beforeBlock).not.toContain('90deg')
  })

  it('setzt outline-none auf .msm-input gegen doppelte Fokus-Rahmen', () => {
    const inputBlock = stylesCss.match(/\.msm-input\s*\{([^}]*)\}/)?.[1] ?? ''
    expect(inputBlock).toMatch(/\boutline-none\b/)
  })

  it('verdrahtet --msm-focus-ring in :root, @layer base :focus-visible und html[data-season]', () => {
    expect(indexCss).toMatch(/--msm-focus-ring\s*:\s*var\(--mui-focus\)/)
    expect(indexCss).toMatch(/:focus-visible\s*\{[^}]*--msm-focus-ring/)
    expect(indexCss).toMatch(/html\[data-season\]\s*\{[^}]*--msm-focus-ring\s*:\s*var\(--season-accent\)/)
  })
})

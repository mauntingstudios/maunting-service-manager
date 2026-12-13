import { describe, expect, it } from 'vitest'

import { applyReducedMotionStaticParam } from './useReducedMotionUrl'

describe('applyReducedMotionStaticParam', () => {
  it('hängt bei aktivierter reduzierter Bewegung ?static=1 an API-URLs', () => {
    expect(applyReducedMotionStaticParam('/api/cosmetics/12/asset', true)).toBe(
      '/api/cosmetics/12/asset?static=1',
    )
    expect(applyReducedMotionStaticParam('/api/cosmetics/12/asset?v=2', true)).toBe(
      '/api/cosmetics/12/asset?v=2&static=1',
    )
  })

  it('lässt lokale blob:- und data:-Vorschau-URLs unverändert (kein defektes ?static=1)', () => {
    expect(applyReducedMotionStaticParam('blob:http://localhost/abc-123', true)).toBe(
      'blob:http://localhost/abc-123',
    )
    expect(applyReducedMotionStaticParam('data:image/webp;base64,AAAA', true)).toBe(
      'data:image/webp;base64,AAAA',
    )
  })

  it('verdoppelt ?static=1 nicht und ändert nichts ohne reducedMotion', () => {
    expect(applyReducedMotionStaticParam('/api/cosmetics/12/asset?static=1', true)).toBe(
      '/api/cosmetics/12/asset?static=1',
    )
    expect(applyReducedMotionStaticParam('/api/cosmetics/12/asset', false)).toBe(
      '/api/cosmetics/12/asset',
    )
  })
})

import { describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import { SanitizedApiError } from '@/api/client'
import { shopFehlerText } from './fehler'

describe('shopFehlerText', () => {
  it('macht aus dem Code am Fehler einen Satz', () => {
    const text = shopFehlerText(
      new SanitizedApiError('AI_ROUTER_ONLY_REQUIRED', { status: 403 }),
      'Fallback',
    )

    expect(text).toBe(i18n.t('ai.errors.codes.AI_ROUTER_ONLY_REQUIRED'))
  })

  it('erkennt den Code auch, wenn er nur im Text steht', () => {
    const text = shopFehlerText(
      new SanitizedApiError('AI_PROVIDER_NOT_PERMITTED_FOR_ROLE', { status: 403 }),
      'Fallback',
    )

    expect(text).toBe(i18n.t('ai.errors.codes.AI_PROVIDER_NOT_PERMITTED_FOR_ROLE'))
  })

  it('laesst einen unbekannten Satz des Backends stehen', () => {
    const text = shopFehlerText(
      new SanitizedApiError('Bestellung ist nicht zahlbar', { status: 422 }),
      'Fallback',
    )

    expect(text).toBe('Bestellung ist nicht zahlbar')
  })

  it('faellt bei fremden Fehlern auf den uebergebenen Satz zurueck', () => {
    expect(shopFehlerText(new Error('kaputt'), 'Fallback')).toBe('Fallback')
    expect(shopFehlerText(null, 'Fallback')).toBe('Fallback')
  })
})

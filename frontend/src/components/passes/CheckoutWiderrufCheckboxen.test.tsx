import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { CheckoutWiderrufCheckboxen } from './CheckoutWiderrufCheckboxen'

describe('CheckoutWiderrufCheckboxen', () => {
  beforeAll(async () => {
    await i18n.changeLanguage('de')
  })

  it('haelt Titel, Hinweis und beide Checkbox-Texte im normalen Box-Fluss ohne legend-Randversatz', () => {
    const onImmediate = vi.fn()
    const onLoss = vi.fn()

    render(
      <MemoryRouter>
        <CheckoutWiderrufCheckboxen
          idPrefix="test-kasse"
          immediateExecution={false}
          withdrawalLoss={false}
          onImmediateExecutionChange={onImmediate}
          onWithdrawalLossChange={onLoss}
        />
      </MemoryRouter>,
    )

    const box = screen.getByRole('group', { name: i18n.t('shop.kasse.widerruf.titel') })
    expect(box).toHaveAttribute('data-testid', 'test-kasse-widerruf-box')
    expect(box.tagName).toBe('DIV')
    expect(box.querySelector('legend')).toBeNull()
    expect(box.className).toContain('min-w-0')

    const titel = screen.getByText(i18n.t('shop.kasse.widerruf.titel'))
    expect(box).toContainElement(titel)
    expect(titel.tagName).toBe('P')
    expect(titel.className).toContain('break-words')

    const sofortText = screen.getByText(i18n.t('shop.kasse.widerruf.sofortBeginn'))
    const verlustText = screen.getByText(i18n.t('shop.kasse.widerruf.verlustWiderruf'))
    expect(box).toContainElement(sofortText)
    expect(box).toContainElement(verlustText)
    expect(sofortText.className).toContain('min-w-0')
    expect(sofortText.className).toContain('break-words')
    expect(verlustText.className).toContain('min-w-0')
    expect(verlustText.className).toContain('break-words')

    expect(screen.getByRole('link', { name: i18n.t('shop.kasse.widerruf.datenschutzLink') })).toHaveAttribute(
      'href',
      '/privacy',
    )

    fireEvent.click(screen.getByLabelText(i18n.t('shop.kasse.widerruf.sofortBeginn')))
    fireEvent.click(screen.getByLabelText(i18n.t('shop.kasse.widerruf.verlustWiderruf')))
    expect(onImmediate).toHaveBeenCalledWith(true)
    expect(onLoss).toHaveBeenCalledWith(true)
  })
})

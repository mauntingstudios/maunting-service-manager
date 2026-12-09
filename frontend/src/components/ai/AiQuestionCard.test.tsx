import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { AiQuestionCard } from './AiQuestionCard'

describe('AiQuestionCard', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('de')
  })

  it('sendet im Einzelmodus beim Klick auf eine Option sofort die Beschriftung', () => {
    const onAnswer = vi.fn()
    render(
      <AiQuestionCard
        question={{
          question: 'Welche Version soll es sein?',
          options: [
            { label: '1.20.1', hint: 'weit verbreitet' },
            { label: '1.21.4', hint: null },
          ],
        }}
        answered={false}
        disabled={false}
        onAnswer={onAnswer}
      />,
    )

    expect(screen.getByText('weit verbreitet')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /1\.20\.1/ }))
    expect(onAnswer).toHaveBeenCalledWith('1.20.1')
  })

  it('rendert den dynamischen Frageblock mit Einzel-, Mehrfachauswahl und Freitext', () => {
    const onAnswer = vi.fn()
    render(
      <AiQuestionCard
        question={{
          question: 'Um dir gezielter ein Modell zu empfehlen:',
          options: [],
          allow_free_text: true,
          questions: [
            {
              id: 'bauform',
              question: 'Bauform',
              multi_select: false,
              options: [
                { label: 'Over-Ear', hint: 'umschliessend' },
                { label: 'In-Ear', hint: null },
              ],
            },
            {
              id: 'extras',
              question: 'Wichtige Funktionen',
              multi_select: true,
              options: [
                { label: 'ANC', hint: 'aktive Geräuschunterdrückung' },
                { label: 'Multipoint', hint: null },
              ],
            },
          ],
        }}
        answered={false}
        disabled={false}
        onAnswer={onAnswer}
      />,
    )

    const submit = screen.getByRole('button', { name: 'Auswahl absenden' })
    expect(submit).toBeDisabled()

    // Enter im leeren Freitextfeld darf nichts absenden
    const freeText = screen.getByLabelText('Optionaler Zusatz oder eigener Hinweis …')
    fireEvent.submit(freeText.closest('form')!)
    expect(onAnswer).not.toHaveBeenCalled()

    // Einzelauswahl wählen und wieder abwählen prüfen
    const overEar = screen.getByRole('button', { name: /Over-Ear/ })
    fireEvent.click(overEar)
    expect(overEar).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(overEar)
    expect(overEar).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(overEar)

    // Mehrfachauswahl über Design-DNA Checkbox
    fireEvent.click(screen.getByRole('checkbox', { name: /ANC/ }))
    fireEvent.click(screen.getByRole('checkbox', { name: /Multipoint/ }))

    // Freitext ergänzen
    fireEvent.change(freeText, { target: { value: 'max 150 EUR' } })

    expect(submit).toBeEnabled()
    fireEvent.click(submit)

    expect(onAnswer).toHaveBeenCalledWith(
      '- Bauform: Over-Ear\n- Wichtige Funktionen: ANC, Multipoint\nZusatz: max 150 EUR',
    )
  })

  it('blendet Freitextfeld bei allow_free_text=false aus und zeigt Beantwortet-Zustand', () => {
    const onAnswer = vi.fn()
    const { rerender } = render(
      <AiQuestionCard
        question={{
          question: 'Kurz abstimmen:',
          options: [],
          allow_free_text: false,
          questions: [
            {
              id: 'ziel',
              question: 'Einsatzzweck',
              multi_select: false,
              options: [
                { label: 'Reisen', hint: null },
                { label: 'Büro', hint: null },
              ],
            },
            {
              id: 'budget',
              question: 'Preisrahmen',
              multi_select: false,
              options: [
                { label: 'bis 100 €', hint: null },
                { label: 'bis 250 €', hint: null },
              ],
            },
          ],
        }}
        answered={false}
        disabled={false}
        onAnswer={onAnswer}
      />,
    )

    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()

    rerender(
      <AiQuestionCard
        question={{
          question: 'Kurz abstimmen:',
          options: [],
          allow_free_text: false,
          questions: [
            {
              id: 'ziel',
              question: 'Einsatzzweck',
              multi_select: false,
              options: [
                { label: 'Reisen', hint: null },
                { label: 'Büro', hint: null },
              ],
            },
            {
              id: 'budget',
              question: 'Preisrahmen',
              multi_select: false,
              options: [
                { label: 'bis 100 €', hint: null },
                { label: 'bis 250 €', hint: null },
              ],
            },
          ],
        }}
        answered={true}
        disabled={false}
        onAnswer={onAnswer}
      />,
    )

    expect(screen.getByText('Beantwortet.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Auswahl absenden' })).not.toBeInTheDocument()
  })
})

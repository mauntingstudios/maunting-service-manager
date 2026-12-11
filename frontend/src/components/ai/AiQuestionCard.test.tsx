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
    expect(screen.getByText('0 / 2 gewählt')).toBeInTheDocument()

    // Eingeklappt und leer: nur der Toggle-Button, noch kein Eingabefeld
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Eigener Hinweis/ }))

    // Enter im leeren Freitextfeld darf nichts absenden
    const freeText = screen.getByLabelText('Optionaler Zusatz oder eigener Hinweis …')
    fireEvent.submit(freeText.closest('form')!)
    expect(onAnswer).not.toHaveBeenCalled()

    // Einzelauswahl wählen und wieder abwählen prüfen
    const overEar = screen.getByRole('button', { name: /Over-Ear/ })
    fireEvent.click(overEar)
    expect(overEar).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText('1 / 2 gewählt')).toBeInTheDocument()
    fireEvent.click(overEar)
    expect(overEar).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(overEar)

    // Mehrfachauswahl über einheitliche Pill-Checkboxen
    const ancCheckbox = screen.getByRole('checkbox', { name: /ANC/ })
    expect(ancCheckbox).toHaveAttribute('aria-checked', 'false')
    fireEvent.click(ancCheckbox)
    expect(ancCheckbox).toHaveAttribute('aria-checked', 'true')
    fireEvent.click(screen.getByRole('checkbox', { name: /Multipoint/ }))
    expect(screen.getByText('2 / 2 gewählt')).toBeInTheDocument()

    // Freitext ergänzen
    fireEvent.change(freeText, { target: { value: 'max 150 EUR' } })

    expect(submit).toBeEnabled()
    fireEvent.click(submit)

    expect(onAnswer).toHaveBeenCalledWith(
      '- Bauform: Over-Ear\n- Wichtige Funktionen: ANC, Multipoint\nZusatz: max 150 EUR',
    )
  })

  it('blendet bei allow_free_text=false auch den Hinweis-Button aus und zeigt kompakten Beantwortet-Status', () => {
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
    expect(screen.queryByRole('button', { name: /Eigener Hinweis/ })).not.toBeInTheDocument()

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

    expect(screen.getByText('Kurz abstimmen:')).toBeInTheDocument()
    expect(screen.getByText('Beantwortet.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Auswahl absenden' })).not.toBeInTheDocument()
  })

  it('setzt Auswahl und Freitext bei neuer Frage zurueck und bricht lange Optionen mit break-words um', () => {
    const onAnswer = vi.fn()
    const langeOption = 'Sehr lange Option ohne Truncate damit alles vollstaendig lesbar bleibt'
    const { rerender } = render(
      <AiQuestionCard
        question={{
          question: 'Frage 1',
          options: [],
          allow_free_text: true,
          questions: [
            {
              id: 'q1',
              question: 'Erste Wahl',
              multi_select: false,
              options: [{ label: langeOption, hint: null }],
            },
          ],
        }}
        answered={false}
        disabled={false}
        onAnswer={onAnswer}
      />,
    )

    const optionText = screen.getByText(langeOption)
    expect(optionText).toHaveClass('break-words')
    expect(optionText).not.toHaveClass('truncate')

    fireEvent.click(screen.getByRole('button', { name: langeOption }))
    fireEvent.click(screen.getByRole('button', { name: /Eigener Hinweis/ }))
    fireEvent.change(screen.getByLabelText('Optionaler Zusatz oder eigener Hinweis …'), {
      target: { value: 'Alter Freitext' },
    })
    expect(screen.getByText('1 / 1 gewählt')).toBeInTheDocument()

    rerender(
      <AiQuestionCard
        question={{
          question: 'Frage 2',
          options: [],
          allow_free_text: true,
          questions: [
            {
              id: 'q2',
              question: 'Zweite Wahl',
              multi_select: false,
              options: [{ label: 'Neu', hint: null }],
            },
          ],
        }}
        answered={false}
        disabled={false}
        onAnswer={onAnswer}
      />,
    )

    expect(screen.getByText('0 / 1 gewählt')).toBeInTheDocument()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Auswahl absenden' })).toBeDisabled()

    // Auch identische Fragen-IDs/-Titel mit geaenderten Optionslabels, multi_select oder allow_free_text setzen State zurueck
    fireEvent.click(screen.getByRole('button', { name: 'Neu' }))
    expect(screen.getByText('1 / 1 gewählt')).toBeInTheDocument()

    rerender(
      <AiQuestionCard
        question={{
          question: 'Frage 2',
          options: [],
          allow_free_text: false,
          questions: [
            {
              id: 'q2',
              question: 'Zweite Wahl',
              multi_select: true,
              options: [{ label: 'Geaenderte Option', hint: null }],
            },
          ],
        }}
        answered={false}
        disabled={false}
        onAnswer={onAnswer}
      />,
    )

    expect(screen.getByText('0 / 1 gewählt')).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: 'Geaenderte Option' })).toHaveAttribute('aria-checked', 'false')
    expect(screen.queryByRole('button', { name: /Eigener Hinweis/ })).not.toBeInTheDocument()
  })
})

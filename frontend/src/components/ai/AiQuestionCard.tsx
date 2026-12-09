import { useState, type FormEvent } from 'react'
import { Button, Checkbox, Input } from '@maunting/ui'
import { HelpCircle } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import type { AiQuestion, AiQuestionItem } from '@/api/ai'

/**
 * Eine Rückfrage der KI mit anklickbaren Vorschlägen.
 *
 * Ein Klick sendet sofort — das ist der geringere Widerstand, und wer etwas
 * dranschreiben will, tippt ohnehin ins normale Eingabefeld. Deshalb steht der
 * Hinweis darauf unter den Knöpfen statt als vierte Option „Sonstiges": die
 * freie Antwort ist kein Sonderfall, sondern immer möglich.
 *
 * Beantwortete Fragen bleiben sichtbar, aber ohne Knöpfe. Sie zu entfernen
 * würde den Verlauf unlesbar machen — man sähe nur noch die Antwort und wüsste
 * nicht mehr, worauf sie sich bezieht.
 *
 * **Steht innerhalb der Antwortblase**, nicht daneben. Vorher war sie eine
 * eigenständige Karte im Verlauf, und darunter erschien die leere Nachricht der
 * KI mit „Keine Antwort erhalten" — die Frage wirkte wie ein Fremdkörper
 * zwischen zwei Nachrichten statt wie ein Teil der Antwort. Deshalb hier kein
 * eigener Rahmen und kein eigener Hintergrund mehr, nur ein Abstand nach oben.
 */
export function AiQuestionCard({
  question, answered, disabled, onAnswer,
}: {
  question: AiQuestion
  answered: boolean
  disabled: boolean
  onAnswer: (label: string) => void
}) {
  const { t } = useTranslation()
  const blockFragen = question.questions ?? []
  const istBlock = blockFragen.length > 0

  if (istBlock) {
    return (
      <AiQuestionBlock
        einleitung={question.question}
        fragen={blockFragen}
        allowFreeText={question.allow_free_text !== false}
        answered={answered}
        disabled={disabled}
        onAnswer={onAnswer}
      />
    )
  }

  return (
    <section className="mt-3" aria-label={t('ai.question.title')}>
      <div className="flex items-start gap-2">
        <HelpCircle className="mt-0.5 h-4 w-4 shrink-0 text-tertiary" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <p className="text-sm leading-6 text-on-surface">{question.question}</p>

          {answered ? (
            <p className="mt-2 text-xs text-on-surface-variant">{t('ai.question.answered')}</p>
          ) : (
            <>
              <div className="mt-3 flex flex-wrap gap-2">
                {question.options.map((option) => (
                  <button
                    key={option.label}
                    type="button"
                    disabled={disabled}
                    onClick={() => onAnswer(option.label)}
                    className="group max-w-full rounded-xl border border-outline-variant/50 bg-surface-container-low/60 px-3 py-2 text-left transition-colors hover:border-tertiary/50 hover:bg-tertiary/10 disabled:opacity-50"
                  >
                    <span className="block truncate text-sm font-medium text-on-surface">
                      {option.label}
                    </span>
                    {option.hint && (
                      <span className="mt-0.5 block text-xs leading-5 text-on-surface-variant">
                        {option.hint}
                      </span>
                    )}
                  </button>
                ))}
              </div>
              <p className="mt-2 text-xs text-on-surface-variant">{t('ai.question.freeText')}</p>
            </>
          )}
        </div>
      </div>
    </section>
  )
}

function AiQuestionBlock({
  einleitung,
  fragen,
  allowFreeText,
  answered,
  disabled,
  onAnswer,
}: {
  einleitung: string
  fragen: AiQuestionItem[]
  allowFreeText: boolean
  answered: boolean
  disabled: boolean
  onAnswer: (text: string) => void
}) {
  const { t } = useTranslation()
  const [auswahl, setAuswahl] = useState<Record<string, string[]>>({})
  const [freitext, setFreitext] = useState('')

  const hatAuswahl = fragen.some((item) => (auswahl[item.id]?.length ?? 0) > 0)
  const gekuerzterFreitext = freitext.trim()
  const hatEingabe = hatAuswahl || gekuerzterFreitext.length > 0

  const waehleEinzeln = (frageId: string, label: string) => {
    setAuswahl((prev) => {
      const aktuell = prev[frageId] ?? []
      return {
        ...prev,
        [frageId]: aktuell[0] === label ? [] : [label],
      }
    })
  }

  const schalteMehrfach = (frageId: string, label: string, aktiv: boolean) => {
    setAuswahl((prev) => {
      const aktuell = prev[frageId] ?? []
      const naechste = aktiv
        ? (aktuell.includes(label) ? aktuell : [...aktuell, label])
        : aktuell.filter((wert) => wert !== label)
      return { ...prev, [frageId]: naechste }
    })
  }

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault()
    if (disabled || !hatEingabe) return

    const zeilen: string[] = []
    for (const item of fragen) {
      const gewaehlt = auswahl[item.id] ?? []
      if (gewaehlt.length > 0) {
        zeilen.push(`- ${item.question}: ${gewaehlt.join(', ')}`)
      }
    }
    if (gekuerzterFreitext) {
      zeilen.push(`${t('ai.question.optionalNote')}: ${gekuerzterFreitext}`)
    }
    onAnswer(zeilen.join('\n'))
  }

  return (
    <section className="mt-4 border-t border-outline-variant/25 pt-3" aria-label={t('ai.question.title')}>
      <div className="flex items-start gap-2">
        <HelpCircle className="mt-0.5 h-4 w-4 shrink-0 text-tertiary" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium leading-6 text-on-surface">{einleitung}</p>

          {answered ? (
            <p className="mt-2 text-xs text-on-surface-variant">{t('ai.question.answered')}</p>
          ) : (
            <form onSubmit={handleSubmit} className="mt-3 space-y-3">
              {fragen.map((item) => {
                const gewaehlt = auswahl[item.id] ?? []
                return (
                  <fieldset key={item.id} className="space-y-2">
                    <legend className="text-xs font-medium text-on-surface-variant">
                      {item.question}
                      {item.multi_select && (
                        <span className="ml-1.5 font-normal opacity-80">
                          ({t('ai.question.multiHint')})
                        </span>
                      )}
                    </legend>

                    {item.multi_select ? (
                      <div className="space-y-1.5">
                        {item.options.map((option) => {
                          const checked = gewaehlt.includes(option.label)
                          return (
                            <label
                              key={option.label}
                              className="flex cursor-pointer items-start gap-2.5 rounded-lg border border-outline-variant/40 bg-surface-container-low/50 px-3 py-2 transition-colors hover:border-tertiary/50 hover:bg-tertiary/10"
                            >
                              <Checkbox
                                checked={checked}
                                disabled={disabled}
                                onCheckedChange={(next) => schalteMehrfach(item.id, option.label, next)}
                                className="mt-0.5"
                              />
                              <span className="min-w-0 flex-1">
                                <span className="block text-sm font-medium text-on-surface">
                                  {option.label}
                                </span>
                                {option.hint && (
                                  <span className="block text-xs leading-5 text-on-surface-variant">
                                    {option.hint}
                                  </span>
                                )}
                              </span>
                            </label>
                          )
                        })}
                      </div>
                    ) : (
                      <div className="flex flex-wrap gap-2">
                        {item.options.map((option) => {
                          const selected = gewaehlt.includes(option.label)
                          return (
                            <button
                              key={option.label}
                              type="button"
                              aria-pressed={selected}
                              disabled={disabled}
                              onClick={() => waehleEinzeln(item.id, option.label)}
                              className={`max-w-full rounded-xl border px-3 py-1.5 text-left transition-colors disabled:opacity-50 ${
                                selected
                                  ? 'border-tertiary bg-tertiary/15 text-on-surface'
                                  : 'border-outline-variant/50 bg-surface-container-low/60 text-on-surface hover:border-tertiary/50 hover:bg-tertiary/10'
                              }`}
                            >
                              <span className="block truncate text-sm font-medium">
                                {option.label}
                              </span>
                              {option.hint && (
                                <span className="mt-0.5 block text-xs leading-5 text-on-surface-variant">
                                  {option.hint}
                                </span>
                              )}
                            </button>
                          )
                        })}
                      </div>
                    )}
                  </fieldset>
                )
              })}

              {allowFreeText && (
                <Input
                  value={freitext}
                  onChange={(e) => setFreitext(e.target.value)}
                  disabled={disabled}
                  placeholder={t('ai.question.freeTextPlaceholder')}
                  aria-label={t('ai.question.freeTextPlaceholder')}
                />
              )}

              <div className="flex justify-end">
                <Button
                  type="submit"
                  size="sm"
                  disabled={disabled || !hatEingabe}
                >
                  {t('ai.question.submitBlock')}
                </Button>
              </div>
            </form>
          )}
        </div>
      </div>
    </section>
  )
}

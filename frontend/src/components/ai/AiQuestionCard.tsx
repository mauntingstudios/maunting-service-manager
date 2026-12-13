import { useState, type FormEvent } from 'react'
import { Badge, Button, Input } from '@maunting/ui'
import { Check, CheckCircle2, HelpCircle, Plus } from 'lucide-react'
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
    const blockKey = JSON.stringify([
      question.question,
      question.allow_free_text !== false,
      blockFragen.map((f) => [
        f.id,
        f.question,
        Boolean(f.multi_select),
        f.options.map((o) => o.label),
      ]),
    ])
    return (
      <AiQuestionBlock
        key={blockKey}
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
                    <span className="block break-words text-sm font-medium text-on-surface">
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
  const [freitextOffen, setFreitextOffen] = useState(false)

  const beantwortetAnzahl = fragen.filter((item) => (auswahl[item.id]?.length ?? 0) > 0).length
  const hatAuswahl = beantwortetAnzahl > 0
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

  if (answered) {
    return (
      <section
        className="mt-3 flex items-center gap-2 rounded-xl border border-outline-variant/35 bg-surface-container-low/55 px-3.5 py-2.5 text-xs text-on-surface-variant"
        aria-label={t('ai.question.title')}
      >
        <CheckCircle2 className="h-4 w-4 shrink-0 text-status-success" aria-hidden="true" />
        <span className="min-w-0 flex-1 truncate text-on-surface">{einleitung}</span>
        <span className="shrink-0 font-medium text-on-surface-variant">
          {t('ai.question.answered')}
        </span>
      </section>
    )
  }

  return (
    <section
      className="mt-4 rounded-2xl border border-outline-variant/40 bg-surface-container-low/75 p-4 shadow-sm"
      aria-label={t('ai.question.title')}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex min-w-0 flex-1 items-start gap-2.5">
          <span className="grid h-7 w-7 shrink-0 place-items-center rounded-lg bg-primary/15 text-primary">
            <HelpCircle className="h-4 w-4" aria-hidden="true" />
          </span>
          <p className="min-w-0 flex-1 pt-0.5 text-sm font-medium leading-6 text-on-surface">
            {einleitung}
          </p>
        </div>
        <Badge variant={beantwortetAnzahl === fragen.length ? 'info' : 'default'}>
          {t('ai.question.progress', { answered: beantwortetAnzahl, total: fragen.length })}
        </Badge>
      </div>

      <form onSubmit={handleSubmit} className="mt-3.5 space-y-3.5">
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

              <div className="flex flex-wrap gap-2">
                {item.options.map((option) => {
                  const selected = gewaehlt.includes(option.label)
                  return (
                    <button
                      key={option.label}
                      type="button"
                      role={item.multi_select ? 'checkbox' : undefined}
                      aria-checked={item.multi_select ? selected : undefined}
                      aria-pressed={item.multi_select ? undefined : selected}
                      disabled={disabled}
                      onClick={() =>
                        item.multi_select
                          ? schalteMehrfach(item.id, option.label, !selected)
                          : waehleEinzeln(item.id, option.label)
                      }
                      className={`group inline-flex max-w-full items-start gap-2 rounded-xl border px-3 py-1.5 text-left transition-colors disabled:opacity-50 ${
                        selected
                          ? 'border-primary bg-primary/12 text-on-surface'
                          : 'border-outline-variant/45 bg-surface-container/60 text-on-surface hover:border-primary/45 hover:bg-primary/5'
                      }`}
                    >
                      <span
                        className={`mt-0.5 grid h-4 w-4 shrink-0 place-items-center border transition-colors ${
                          item.multi_select ? 'rounded-[5px]' : 'rounded-full'
                        } ${
                          selected
                            ? 'border-primary bg-primary text-on-primary'
                            : 'border-outline-variant/60 bg-transparent'
                        }`}
                        aria-hidden="true"
                      >
                        {selected && <Check className="h-3 w-3" />}
                      </span>
                      <span className="min-w-0">
                        <span className="block break-words text-sm font-medium">
                          {option.label}
                        </span>
                        {option.hint && (
                          <span className="mt-0.5 block text-xs leading-5 text-on-surface-variant">
                            {option.hint}
                          </span>
                        )}
                      </span>
                    </button>
                  )
                })}
              </div>
            </fieldset>
          )
        })}

        {allowFreeText && (freitextOffen || freitext.length > 0) && (
          <Input
            value={freitext}
            onChange={(e) => setFreitext(e.target.value)}
            disabled={disabled}
            placeholder={t('ai.question.freeTextPlaceholder')}
            aria-label={t('ai.question.freeTextPlaceholder')}
          />
        )}

        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            {allowFreeText && !freitextOffen && freitext.length === 0 && (
              <button
                type="button"
                disabled={disabled}
                onClick={() => setFreitextOffen(true)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-dashed border-outline-variant/60 px-2.5 py-1.5 text-xs font-medium text-on-surface-variant transition-colors hover:border-primary/50 hover:text-on-surface disabled:opacity-50"
              >
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{t('ai.question.addNote')}</span>
              </button>
            )}
          </div>
          <Button
            type="submit"
            size="sm"
            disabled={disabled || !hatEingabe}
          >
            {t('ai.question.submitBlock')}
          </Button>
        </div>
      </form>
    </section>
  )
}

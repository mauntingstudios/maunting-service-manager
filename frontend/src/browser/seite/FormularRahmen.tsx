/**
 * Der Rahmen der Formular-Hinweise über der Seite (Anmeldung, Passwort, Zahlung)
 * im Stil der schwebenden Glaskarte, aber im Fluss statt darüber.
 *
 * Die Leiste nimmt Platz ein und schiebt die Seite ein Stück nach unten, wie
 * `Meldungsleiste`. Ein Ankerfenster (`data-ankerfenster`) blendet den Tab aus
 * (`ueberdeckung.ts`); der Hinweis erscheint aber, während der Nutzer im Feld
 * tippt, und risse damit die Seite samt Fokus weg.
 */
import type { ReactNode } from 'react'
import { KeyRound, X, type LucideIcon } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { Button, Kurzinfo } from '@maunting/ui'

import { useKlickSperre } from './klickSperre'

interface Props {
  text: string
  onSchliessen: () => void
  /** Name der Region für Screenreader; ohne Angabe „Anmeldung“. */
  name?: string
  symbol?: LucideIcon
  /** Name des Schließknopfs; ohne Angabe „Nicht jetzt“. */
  schliessenText?: string
  children?: ReactNode
}

export function Leiste({ text, onSchliessen, name, symbol: Symbol = KeyRound, schliessenText, children }: Props) {
  const { t } = useTranslation()
  const schliessen = schliessenText ?? t('browser.formular.nichtJetzt')
  const sperre = useKlickSperre(text)
  return (
    <div className="shrink-0 px-3 py-2">
      <div
        role="region"
        aria-label={name ?? t('browser.formular.leiste')}
        onClickCapture={sperre}
        className="mx-auto flex w-full max-w-3xl flex-wrap items-center gap-2.5 rounded-2xl border border-outline-variant/30 bg-surface-container-high/95 px-3.5 py-2 text-on-surface shadow-lg backdrop-blur-2xl motion-safe:animate-scale-in"
      >
        <span className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-primary/15 text-primary">
          <Symbol className="h-4 w-4" aria-hidden="true" />
        </span>
        <h2 className="min-w-0 flex-1 break-words text-body-sm font-medium text-on-surface">{text}</h2>
        {children}
        <Kurzinfo text={schliessen} lage="oben" seite="ende">
          <Button type="button" variant="ghost" size="icon" onClick={onSchliessen} aria-label={schliessen} className="shrink-0">
            <X className="h-4 w-4" aria-hidden="true" />
          </Button>
        </Kurzinfo>
      </div>
    </div>
  )
}

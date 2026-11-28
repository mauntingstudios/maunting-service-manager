/**
 * Der Rahmen der Formular-Hinweise über der Seite (Anmeldung, Passwort, Zahlung)
 * im einheitlichen schwebenden Glaskarten-Stil (`SchwebendeKarte`).
 */
import type { ReactNode } from 'react'
import { KeyRound, type LucideIcon } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { useKlickSperre } from './klickSperre'
import { SchwebendeKarte } from './SchwebendeKarte'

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
    <SchwebendeKarte
      role="region"
      ariaLabel={name ?? t('browser.formular.leiste')}
      icon={Symbol}
      titel={text}
      onSchliessen={onSchliessen}
      schliessenLabel={schliessen}
      onClickCapture={sperre}
    >
      {children}
    </SchwebendeKarte>
  )
}

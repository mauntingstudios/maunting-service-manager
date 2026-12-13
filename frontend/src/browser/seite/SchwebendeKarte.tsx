/**
 * Schwebende Glaskarte ueber der Browserseite (Berechtigungen, Formular-Aktionen).
 *
 * Traegt `data-ankerfenster="true"`, damit `ueberdeckung.ts` laufende Tabs
 * sauber mit Standbild schuetzt, waehrend die Karte ueber der WebView2 liegt.
 * Optik und Abstaende folgen `Leisteninhalt.tsx` (`Uebersetzungsleiste`).
 */
import { type ReactNode } from 'react'
import { X, type LucideIcon } from 'lucide-react'

import { Kurzinfo } from '@maunting/ui'

interface Props {
  role: 'region' | 'dialog'
  ariaLabel?: string
  ariaLabelledBy?: string
  ariaDescribedBy?: string
  ariaModal?: boolean
  icon: LucideIcon
  titel: string
  untertitel?: string
  onSchliessen: () => void
  schliessenLabel: string
  onClickCapture?: React.MouseEventHandler<HTMLDivElement>
  zIndexClass?: string
  children: ReactNode
}

export function SchwebendeKarte({
  role,
  ariaLabel,
  ariaLabelledBy,
  ariaDescribedBy,
  ariaModal,
  icon: Icon,
  titel,
  untertitel,
  onSchliessen,
  schliessenLabel,
  onClickCapture,
  zIndexClass = 'z-40',
  children,
}: Props) {
  return (
    <div
      data-ankerfenster="true"
      className={`absolute top-2 right-4 ${zIndexClass} motion-safe:animate-scale-in`}
    >
      <div
        role={role}
        aria-modal={ariaModal}
        aria-label={ariaLabel}
        aria-labelledby={ariaLabelledBy}
        aria-describedby={ariaDescribedBy}
        onClickCapture={onClickCapture}
        className="w-[22rem] sm:w-[26rem] max-w-[calc(100vw-2rem)] rounded-2xl border border-outline-variant/30 bg-surface-container-high/95 backdrop-blur-2xl p-4 shadow-2xl text-on-surface flex flex-col gap-3 select-none"
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-start gap-2.5 min-w-0">
            <div className="mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-full bg-primary/15 text-primary">
              <Icon className="h-4 w-4" aria-hidden="true" />
            </div>
            <div className="min-w-0">
              <h2
                id={ariaLabelledBy}
                className="text-body-sm font-medium text-on-surface break-words"
              >
                {titel}
              </h2>
              {untertitel && (
                <p
                  id={ariaDescribedBy}
                  className="mt-0.5 text-body-sm text-on-surface-variant whitespace-pre-wrap break-words"
                >
                  {untertitel}
                </p>
              )}
            </div>
          </div>
          <Kurzinfo text={schliessenLabel} lage="unten" seite="ende">
            <button
              type="button"
              onClick={onSchliessen}
              aria-label={schliessenLabel}
              className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-surface-container-highest/60 hover:bg-surface-container-highest text-on-surface-variant hover:text-on-surface transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary active:scale-95 [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </Kurzinfo>
        </div>
        <div className="flex flex-wrap items-center justify-end gap-2">{children}</div>
      </div>
    </div>
  )
}

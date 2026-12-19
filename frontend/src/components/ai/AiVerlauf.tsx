import { memo, useEffect, useMemo, useState } from 'react'
import { AlertTriangle, BookOpen, BrainCircuit, Calendar, CalendarClock, Check, ChevronDown, ChevronRight, FileCode2, FolderGit2, GitBranch, Globe2, Loader2, Mail, Monitor, Rocket, Sparkles, Wrench } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button, ChatBubbleSurface, ChatMessageMetaRow, Kurzinfo } from '@maunting/ui'

import type {
  AiActionProposal,
  AiMessage,
  AiSection,
  AiToolPlanAufruf,
  AiToolUse,
} from '@/api/ai'
import { AiActionBatchProposalCard, AiActionProposalCard } from './AiActionProposalCard'
import { groupPendingProposalsByRun } from './proposalGrouping'
import { AiMarkdown } from './AiMarkdown'
import { AiQuestionCard } from './AiQuestionCard'
import { AiReasoningBlock } from './AiReasoningBlock'
import { SaisonLogo } from '@/season/SaisonLogo'
import { still } from '@/lib/still'
import type { Entry } from './useAiLauf'

/**
 * Wie ein Lauf aussieht — einmal, für beide Fenster.
 *
 * Diese Bauteile standen alle in `AiChat.tsx` und waren dort modulprivat. Das
 * ging, solange es genau ein Fenster gab. Seit die Guardian-Reparatur ihr
 * eigenes hat, gäbe es zwei Möglichkeiten: dieselbe Blase ein zweites Mal
 * schreiben, oder sie hierher holen. Zwei Zeichner desselben Verlaufs wären
 * zwei Wahrheiten darüber, wie ein Zug der KI aussieht — und sie liefen
 * auseinander, sobald einer von beiden ein neues Feld bekommt.
 *
 * `AiChat` behält seine eigene Schleife: dort hängen Bearbeiten, Anhänge und
 * das Eingabefeld dran, und das gehört nicht in einen Verlauf, den man nur
 * liest. Geteilt wird, was den **Inhalt** zeichnet.
 */

/**
 * Nachrichten und Vorschläge in einer Liste, chronologisch.
 *
 * Vorschläge stehen zwischen den Nachrichten und nicht gesammelt am Ende:
 * sonst sieht man nicht, auf welche Antwort sie sich beziehen.
 */
export function mergeEntries(
  messages: AiMessage[],
  proposals: AiActionProposal[],
): Entry[] {
  const merged: Entry[] = [
    ...messages.map((message) => ({
      kind: 'message' as const,
      id: message.id,
      message:
        message.role === 'user' && !message.deliveryStatus
          ? {
              ...message,
              deliveryStatus: (message.status === 'failed' ? 'failed' : 'read') as AiMessage['deliveryStatus'],
            }
          : message,
    })),
    ...proposals.map((proposal) => ({ kind: 'proposal' as const, id: proposal.id, proposal })),
  ]
  return merged.sort((a, b) => entryTimestamp(a).localeCompare(entryTimestamp(b)))
}

/** Zeitstempel eines Eintrags; typlose Marken sortieren an den Anfang. */
function entryTimestamp(entry: Entry): string {
  if (entry.kind === 'message') return entry.message.created_at
  if (entry.kind === 'proposal') return entry.proposal.created_at
  return ''
}

/**
 * Formatiert den Sendezeitpunkt einer Chatnachricht lesbar und kompakt.
 * - Heute: 14:05
 * - Gestern: Gestern 14:05
 * - Älter (gleiches Jahr): 20.08. 14:05
 * - Anderes Jahr: 20.08.2025 14:05
 */
export function formatMessageTime(dateInput: string | Date | undefined | null): string {
  if (!dateInput) return ''
  const date = typeof dateInput === 'string' ? new Date(dateInput) : dateInput
  if (isNaN(date.getTime())) return ''

  const now = new Date()
  const timeStr = date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })

  const isToday =
    date.getDate() === now.getDate() &&
    date.getMonth() === now.getMonth() &&
    date.getFullYear() === now.getFullYear()

  if (isToday) {
    return timeStr
  }

  const yesterday = new Date(now)
  yesterday.setDate(now.getDate() - 1)
  const isYesterday =
    date.getDate() === yesterday.getDate() &&
    date.getMonth() === yesterday.getMonth() &&
    date.getFullYear() === yesterday.getFullYear()

  if (isYesterday) {
    return `Gestern ${timeStr}`
  }

  const isSameYear = date.getFullYear() === now.getFullYear()
  const day = String(date.getDate()).padStart(2, '0')
  const month = String(date.getMonth() + 1).padStart(2, '0')

  if (isSameYear) {
    return `${day}.${month}. ${timeStr}`
  }

  return `${day}.${month}.${date.getFullYear()} ${timeStr}`
}

/** Ein gezeichneter Block: ein Absatz, ein Denkkasten oder eine Werkzeuggruppe. */
type Teil =
  | { art: 'text'; inhalt: string }
  | { art: 'denken'; inhalt: string }
  | { art: 'tools'; werkzeuge: AiToolUse[] }

/**
 * Fasst **aufeinanderfolgende** Werkzeuge zu einer Gruppe zusammen.
 *
 * Der Betreiber wollte die Werkzeuge vergangener Nachrichten sehen, aber
 * eingeklappt. Beides zugleich geht nur, wenn die Gruppierung der Reihenfolge
 * folgt: eine einzige Liste am Ende der Blase waere eingeklappt zwar
 * uebersichtlich, verloere aber genau die Zuordnung, um die es geht — welcher
 * Satz vor welchem Aufruf stand.
 *
 * Text und Denkkästen werden **nicht** gruppiert: sie stehen für sich, und
 * zwei Denkkästen hintereinander kann es ohnehin nicht geben — der Vermittler
 * hängt an den laufenden Abschnitt an.
 */
export function gruppiert(abschnitte: AiSection[]): Teil[] {
  const raus: Teil[] = []
  for (const abschnitt of abschnitte) {
    if (abschnitt.art === 'tool' && abschnitt.werkzeug) {
      const letzte = raus[raus.length - 1]
      if (letzte?.art === 'tools') letzte.werkzeuge.push(abschnitt.werkzeug)
      else raus.push({ art: 'tools', werkzeuge: [abschnitt.werkzeug] })
    } else if (abschnitt.art === 'denken' && abschnitt.inhalt) {
      // Leere Denkabschnitte fallen weg wie leere Textabschnitte: ein Kasten
      // ohne Inhalt behauptet eine Überlegung, die es nicht gab.
      raus.push({ art: 'denken', inhalt: abschnitt.inhalt })
    } else if (abschnitt.art === 'text' && abschnitt.inhalt) {
      raus.push({ art: 'text', inhalt: abschnitt.inhalt })
    }
  }
  return raus
}

/**
 * Die leere Ankündigung — **eine** Liste für alle Blasen, die keine haben.
 *
 * Ein frisches `[]` je Render machte den `memo`-Vergleich von `AiAntwortblase`
 * für den gesamten Verlauf wertlos, ohne dass ein Test es merkt.
 */
export const KEINE_AUFRUFE: AiToolPlanAufruf[] = []

/**
 * Eine Antwort der KI: Gedanken, Text, Werkzeuge und eine mögliche Rückfrage.
 *
 * Ein eigenes Bauteil und `memo` — das ist der ganze Grund, warum es sie gibt.
 * Während eine Antwort einläuft, baut `aendere` bei jedem Textstück ein neues
 * `entries`-Array; die nicht betroffenen Einträge gibt es dabei unverändert
 * zurück, ihre `message` bleibt also referenzgleich. Nur deshalb fällt hier
 * jede Blase außer der schreibenden durch den Standardvergleich. Vorher lief
 * `gruppiert` je Textstück über **alle** Nachrichten des Verlaufs.
 *
 * Damit das so bleibt, müssen alle Eigenschaften stabil sein: `onAnswer` ist
 * beim Aufrufer ein `useCallback`. Ein Pfeil an dieser Stelle machte den
 * Vergleich still wertlos, ohne dass ein Test es merkt.
 */
export const AiAntwortblase = memo(function AiAntwortblase({
  message,
  beantwortet,
  busy,
  laufendeWerkzeuge,
  onAnswer,
  isStarred = false,
  onOpenMenu,
  selectionMode = false,
  isSelected = false,
  onToggleSelect,
}: {
  message: AiMessage
  beantwortet: boolean
  busy: boolean
  /** Was gerade läuft — leer, wenn diese Blase nicht mehr schreibt. */
  laufendeWerkzeuge: AiToolPlanAufruf[]
  /**
   * Beantwortet eine Rückfrage. `null` heißt: hier antwortet niemand — das
   * Guardian-Fenster hat kein Eingabefeld, und eine Karte mit Knöpfen, die
   * nichts auslösen, wäre schlimmer als keine.
   *
   * Ein unbeaufsichtigter Lauf stellt ohnehin keine Rückfragen: `ask_user`
   * wird dort als Werkzeugergebnis abgewiesen (`ai_stream_service`). Die Karte
   * kann im Guardian-Fenster also nur aus einem Verlauf von früher stammen.
   */
  onAnswer: ((label: string) => void) | null
  isStarred?: boolean
  onOpenMenu?: (message: AiMessage) => void
  selectionMode?: boolean
  isSelected?: boolean
  onToggleSelect?: (message: AiMessage) => void
}) {
  const { t } = useTranslation()
  const isStreaming = message.status === 'streaming'
  // Einmal je Nachricht gruppieren, nicht je Abschnitt: `gruppiert` geht über
  // alle Abschnitte, zweimal aufgerufen wäre daraus quadratische Arbeit.
  const teile = message.sections?.length
    ? gruppiert(message.sections)
    : null
  const hatWerkzeuge = Boolean(teile?.some((t) => t.art === 'tools'))
  const bubbleWidthClass = isStreaming || hatWerkzeuge
    ? 'w-full max-w-[92%] md:max-w-[85%]'
    : 'w-full sm:w-fit sm:min-w-[22rem] md:min-w-[28rem] max-w-[92%] md:max-w-[85%]'
  return (
    <article
      className={`group flex flex-col items-start transition-colors ${
        selectionMode ? 'cursor-pointer' : ''
      }`}
      onClick={selectionMode && onToggleSelect ? () => onToggleSelect(message) : undefined}
    >
      {selectionMode && (
        <div className="mb-1 flex items-center gap-2">
          <span
            className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full border transition-colors ${
              isSelected
                ? 'border-primary bg-primary text-on-primary'
                : 'border-outline-variant/60 text-transparent'
            }`}
            aria-hidden="true"
          >
            <Check className="h-3.5 w-3.5" />
          </span>
        </div>
      )}
      <div className="flex w-full items-start gap-2.5">
        <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center">
          <SaisonLogo
            art="singra"
            standardSrc="/singra-logo.png"
            alt="Singra"
            className="h-full w-full object-contain drop-shadow-[0_0_8px_rgba(56,189,248,0.35)]"
          />
        </span>
        <div className="flex min-w-0 flex-1 flex-col items-start">
          <div
            className={`${bubbleWidthClass} rounded-2xl transition-colors ${
              isSelected ? 'ring-2 ring-primary bg-primary/15 p-0.5' : ''
            }`}
          >
            <ChatBubbleSurface isSelf={false} size="wide" className="w-full">
            {/* Nachrichten aus der Zeit vor den Denkabschnitten: dort gibt es die
                Gedanken nur am Stück, ohne jede Stelle. Dann steht der Kasten wie
                früher oben — besser als gar nicht, und es ist die einzige
                Anordnung, die sich für sie nicht raten lässt. Alles Neuere
                zeichnet unten in `teile` einen Block je Runde. */}
            {message.reasoning && !teile?.some((teil) => teil.art === 'denken') && (
              <AiReasoningBlock content={message.reasoning} streaming={false} />
            )}
            {teile?.length ? (
              // Der Zug in seiner tatsächlichen Reihenfolge: Gedanke, Satz,
              // Werkzeuge, Gedanke, Satz. Genau so ist er entstanden, und genau so
              // hat der Benutzer ihn live gesehen — nach einem Neuladen soll er
              // nicht anders aussehen.
              <div className="space-y-3">
                {teile.map((teil, stelle) => (
                  teil.art === 'tools' ? (
                    <div key={stelle} className="space-y-2">
                      <AiWerkzeuggruppe
                        werkzeuge={teil.werkzeuge}
                        // Während die Antwort entsteht, ist das Aufgeklappte die
                        // Antwort: der Benutzer sieht, dass gearbeitet wird. Ist sie
                        // fertig, ist es ein Beleg, den man nachschlagen kann — und
                        // der den Verlauf nicht zustellen soll.
                        offenVoreingestellt={isStreaming}
                      />
                      {teil.werkzeuge.map((w, wIdx) => {
                        const proj = w.project_created || (w.tool_name === 'project_create' && (w.ergebnis as any)?.created ? (w.ergebnis as any) : null)
                        const fileDiff = w.file_diff || ((w.tool_name === 'project_workspace' || w.tool_name === 'project_file_write') && (w.ergebnis as any)?.diff ? (w.ergebnis as any).diff : null)
                        const published = w.project_published || (w.tool_name === 'project_workspace' && (w.ergebnis as any)?.published ? (w.ergebnis as any) : null)
                        if (!proj && !fileDiff && !published) return null
                        return (
                          <div key={wIdx} className="space-y-2">
                            {proj && <AiProjectHandoffCard project={proj} />}
                            {fileDiff && <AiFileDiffCard diffInfo={fileDiff} />}
                            {published && <AiProjectPublishedCard publishedInfo={published} />}
                          </div>
                        )
                      })}
                    </div>
                  ) : teil.art === 'denken' ? (
                    <AiReasoningBlock
                      key={stelle}
                      content={teil.inhalt}
                      // Nur der letzte Block denkt noch. Alle früheren sind
                      // abgeschlossen und klappen zu — sonst pulsten drei Kästen
                      // gleichzeitig und behaupteten dasselbe.
                      streaming={isStreaming && stelle === teile.length - 1}
                    />
                  ) : (
                    <AiMarkdown
                      key={stelle}
                      content={teil.inhalt}
                      streaming={isStreaming && stelle === teile.length - 1}
                    />
                  )
                ))}
              </div>
            ) : message.content ? (
              <AiMarkdown content={message.content} streaming={isStreaming} />
            ) : !isStreaming && !message.question && !message.reasoning ? (
              <p className="text-sm text-on-surface-variant">{t('ai.chat.noResponse')}</p>
            ) : null}
            {isStreaming && <AiWartezeile aufrufe={laufendeWerkzeuge} />}
            {message.question && onAnswer && (
              <AiQuestionCard
                question={message.question}
                answered={beantwortet}
                disabled={busy}
                onAnswer={onAnswer}
              />
            )}
            {message.status === 'failed' && (
              <p className="mt-2 text-xs text-status-destructive">{t('ai.chat.failed')}</p>
            )}
          </ChatBubbleSurface>
          </div>
          {!isStreaming && (
            <div className="flex flex-wrap items-center gap-3">
              <ChatMessageMetaRow
                align="end"
                isStarred={isStarred}
                starredLabel="Markiert"
                onOpenMenu={onOpenMenu ? () => onOpenMenu(message) : undefined}
                menuLabel="Nachrichtenaktionen"
                timestamp={message.created_at ? formatMessageTime(message.created_at) : null}
              />
              {message.routed_model && (
                <span
                  className="pointer-events-none select-none text-label-sm text-on-surface-variant/80 opacity-0 transition-opacity duration-150 group-hover:opacity-100 group-focus-within:opacity-100"
                  data-testid="routed-model-hint"
                >
                  {t('ai.router.routedVia', {
                    model: message.routed_model,
                    tier: t(`ai.router.tiers.${message.routed_tier || 'standard'}.short`, {
                      defaultValue: message.routed_tier || 'standard',
                    }),
                  })}
                </span>
              )}
            </div>
          )}
        </div>
      </div>
    </article>
  )
})

/** Projekt-Handoff-Karte, wenn die KI autonom ein neues Projekt angelegt hat. */
export function AiProjectHandoffCard({
  project,
}: {
  project: {
    project_id?: string
    name: string
    created?: boolean
    status?: string
    repo_url?: string | null
    sandbox_path?: string | null
  }
}) {
  const { t } = useTranslation()
  return (
    <div className="mt-2.5 max-w-md rounded-2xl border border-white/10 bg-surface-container-high/80 p-3.5 shadow-lg backdrop-blur-md transition-colors hover:border-primary/40">
      <div className="flex items-start gap-3">
        <div className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-primary/15 text-primary">
          <FolderGit2 className="h-5 w-5" aria-hidden="true" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h4 className="truncate text-sm font-semibold text-on-surface">
              {project.name}
            </h4>
            <span className="rounded-full bg-status-success/15 px-2 py-0.5 text-label-sm font-medium text-status-success">
              {t('ai.projects.statusReady', { defaultValue: 'Projekt bereit' })}
            </span>
          </div>
          {project.repo_url && (
            <p className="mt-0.5 truncate text-xs font-mono text-on-surface-variant">
              {project.repo_url}
            </p>
          )}
          {project.sandbox_path && !project.repo_url && (
            <p className="mt-0.5 truncate text-xs font-mono text-on-surface-variant">
              {project.sandbox_path}
            </p>
          )}
          {project.project_id && (
            <div className="mt-2.5 flex items-center gap-2">
              <Button
                type="button"
                variant="primary"
                size="sm"
                onClick={() => {
                  window.dispatchEvent(
                    new CustomEvent('singra-open-project', {
                      detail: { projectId: project.project_id },
                    }),
                  )
                }}
                className="h-8 gap-1.5 text-xs font-medium"
              >
                <FolderGit2 className="h-3.5 w-3.5" aria-hidden="true" />
                {t('ai.projects.openProject', { defaultValue: 'Projekt öffnen' })}
              </Button>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

/** Aufklappbare Code-Diff-Karte im Chat, wenn eine Projektdatei erstellt oder bearbeitet wurde. */
export function AiFileDiffCard({
  diffInfo,
}: {
  diffInfo: {
    path: string
    branch?: string
    added_lines: number
    removed_lines: number
    is_new_file?: boolean
    diff: string
    project_id?: string | null
  }
}) {
  const [expanded, setExpanded] = useState(false)
  const diffLines = (diffInfo.diff || '').split('\n').filter((line) => line.length > 0)

  return (
    <div className="mt-1.5 w-full max-w-2xl overflow-hidden rounded-2xl border border-white/10 bg-surface-container-high/85 shadow-md backdrop-blur-md">
      <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          className="flex min-w-0 flex-1 items-center gap-2 text-left text-xs font-medium text-on-surface hover:text-primary transition-colors cursor-pointer"
        >
          {expanded ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0 text-on-surface-variant" aria-hidden="true" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 shrink-0 text-on-surface-variant" aria-hidden="true" />
          )}
          <FileCode2 className="h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
          <span className="truncate font-mono text-xs text-on-surface">{diffInfo.path}</span>
          {diffInfo.is_new_file && (
            <span className="rounded-md bg-status-success/15 px-1.5 py-0.5 text-label-sm font-medium text-status-success">
              Neu
            </span>
          )}
          {diffInfo.branch && (
            <span className="inline-flex items-center gap-1 rounded-md border border-white/10 bg-white/5 px-1.5 py-0.5 font-mono text-label-sm text-on-surface-variant">
              <GitBranch className="h-2.5 w-2.5" aria-hidden="true" />
              {diffInfo.branch}
            </span>
          )}
        </button>

        <div className="flex items-center gap-2 shrink-0">
          <span className="inline-flex items-center gap-1.5 font-mono text-xs font-semibold">
            {diffInfo.added_lines > 0 && (
              <span className="rounded bg-status-success/15 px-1.5 py-0.5 text-status-success">
                +{diffInfo.added_lines}
              </span>
            )}
            {diffInfo.removed_lines > 0 && (
              <span className="rounded bg-status-destructive/15 px-1.5 py-0.5 text-status-destructive">
                -{diffInfo.removed_lines}
              </span>
            )}
            {diffInfo.added_lines === 0 && diffInfo.removed_lines === 0 && (
              <span className="text-on-surface-variant">Unverändert</span>
            )}
          </span>
          {diffInfo.project_id && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => {
                const targetDetail = {
                  projectId: diffInfo.project_id,
                  tab: 'files' as const,
                  filePath: diffInfo.path,
                }
                try {
                  sessionStorage.setItem(
                    'singra-open-project-target',
                    JSON.stringify(targetDetail),
                  )
                } catch (err) {
                  still(err, 'ai.diffCard.openTarget')
                }
                window.dispatchEvent(
                  new CustomEvent('singra-open-project', {
                    detail: targetDetail,
                  }),
                )
              }}
              className="h-7 px-2 text-xs"
            >
              Datei öffnen
            </Button>
          )}
        </div>
      </div>

      {expanded && diffLines.length > 0 && (
        <div className="max-h-72 overflow-auto border-t border-white/10 bg-black/55 p-2.5 font-mono text-xs leading-5">
          {diffLines.map((line, idx) => {
            const isHeader = line.startsWith('---') || line.startsWith('+++') || line.startsWith('@@')
            const isAdd = !isHeader && line.startsWith('+')
            const isDel = !isHeader && line.startsWith('-')
            return (
              <div
                key={idx}
                className={`whitespace-pre px-2 py-0.5 rounded-sm ${
                  isHeader
                    ? 'text-primary/80 bg-primary/5'
                    : isAdd
                      ? 'bg-status-success/15 text-status-success'
                      : isDel
                        ? 'bg-status-destructive/15 text-status-destructive'
                        : 'text-white/75'
                }`}
              >
                {line}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

/** Karte im Chat, wenn ein Projekt auf Produktion veröffentlicht wurde. */
export function AiProjectPublishedCard({
  publishedInfo,
}: {
  publishedInfo: {
    project_id?: string
    server_id?: number
    server_name?: string
    node_name?: string
    production_url?: string
    release_count?: number
    files_copied?: number
  }
}) {
  return (
    <div className="mt-2 max-w-md rounded-2xl border border-status-success/30 bg-status-success/10 p-3.5 shadow-lg backdrop-blur-md">
      <div className="flex items-start gap-3">
        <div className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-status-success/20 text-status-success">
          <Rocket className="h-4 w-4" aria-hidden="true" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h4 className="truncate text-sm font-semibold text-on-surface">
              {publishedInfo.server_name || 'Produktion veröffentlicht'}
            </h4>
            <span className="rounded-full bg-status-success/20 px-2 py-0.5 text-label-sm font-medium text-status-success">
              Live #{publishedInfo.release_count ?? 1}
            </span>
          </div>
          {publishedInfo.node_name && (
            <p className="mt-0.5 text-xs text-on-surface-variant">
              Node: {publishedInfo.node_name} · {publishedInfo.files_copied ?? 0} Dateien synchronisiert
            </p>
          )}
          {publishedInfo.production_url && (
            <p className="mt-1 truncate font-mono text-xs text-primary">
              {publishedInfo.production_url}
            </p>
          )}
        </div>
      </div>
    </div>
  )
}

/** Eine einzelne Werkzeugzeile: Symbol, Bezeichnung, ggf. ausklappbarer Fehlschlag. */
function AiWerkzeugzeile({ tool }: { tool: AiToolUse }) {
  const { t } = useTranslation()
  const [errorOpen, setErrorOpen] = useState(false)
  // Die Gruppe kommt aus der Registry mit.
  const gruppe = tool.gruppe
  const skillKey = tool.skill_key
  // Ein Skill bekommt seinen Namen in den Verlauf, nicht den Werkzeugnamen:
  // "Skill *Valheim braucht 6 GB* gelernt" sagt etwas, "learn_skill" nichts.
  const skillLabel = skillKey
    ? t(
        tool.skill_learned
          ? (tool.skill_status === 'pending'
              ? 'ai.skills.learnedPending'
              : 'ai.skills.learned')
          : 'ai.skills.used',
        { name: tool.skill_name || skillKey },
      )
    : null

  const workspaceLabel = useMemo(() => {
    if (tool.tool_name !== 'project_workspace') return null
    const action = tool.workspace_action
    const path = tool.workspace_path
    const actionLabels: Record<string, string> = {
      list_projects: 'Projekte auflisten',
      create_project: 'Projekt anlegen',
      list_files: 'Dateien auflisten',
      read_file: path ? `Datei lesen (${path})` : 'Datei lesen',
      write_file: path ? `Datei schreiben (${path})` : 'Datei schreiben',
      delete_file: path ? `Datei löschen (${path})` : 'Datei löschen',
      configure_preview: 'Vorschau einrichten',
      preview_inspect: 'Sichtprüfung im Browser (preview_inspect)',
      test_project: 'Tests ausführen (test_project)',
      run_command: 'Befehl ausführen',
      get_environment: 'Umgebung abrufen',
      publish_production: 'Auf Produktion schalten',
      search_components: 'Komponenten suchen',
      git_status: 'Git-Status prüfen',
      git_sync: 'Git synchronisieren',
      git_commit: 'Git-Commit erstellen',
    }
    const sub = action ? actionLabels[action] || action : null
    return sub ? `Projekt: ${sub}` : 'Projekt-Workspace'
  }, [tool.tool_name, tool.workspace_action, tool.workspace_path])

  const failureDetail = tool.error_message || tool.error_code || (tool.failed ? t('ai.chat.toolFailedGeneric', { defaultValue: 'Aufruf fehlgeschlagen oder Dienst nicht verfügbar.' }) : null)

  return (
    <div className="space-y-1">
      <div className="flex items-center gap-2 text-xs text-on-surface-variant">
        {gruppe === 'skill'
          ? <Sparkles className="h-3.5 w-3.5 shrink-0 text-tertiary" aria-hidden="true" />
          : gruppe === 'memory'
            ? <BrainCircuit className="h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
            : gruppe === 'projects'
              ? <FolderGit2 className="h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
              : gruppe === 'docs'
              ? <BookOpen className="h-3.5 w-3.5 shrink-0 text-secondary" aria-hidden="true" />
              : gruppe === 'tasks'
                ? <CalendarClock className="h-3.5 w-3.5 shrink-0 text-secondary" aria-hidden="true" />
                : gruppe === 'mailbox'
                  ? <Mail className="h-3.5 w-3.5 shrink-0 text-secondary" aria-hidden="true" />
                  : gruppe === 'calendar'
                    ? <Calendar className="h-3.5 w-3.5 shrink-0 text-secondary" aria-hidden="true" />
                    : gruppe === 'geo'
                      ? <Globe2 className="h-3.5 w-3.5 shrink-0 text-secondary" aria-hidden="true" />
                      : tool.uebergeben
                        ? <Monitor className="h-3.5 w-3.5 shrink-0 text-secondary" aria-hidden="true" />
                        : <Wrench className="h-3.5 w-3.5 shrink-0 text-secondary" aria-hidden="true" />}
        <span>
          {skillLabel ?? workspaceLabel ?? (tool.uebergeben
            ? t('ai.chat.toolHandedOver')
            : t(`ai.tools.${tool.tool_name}`, { defaultValue: tool.tool_name }))}
        </span>
        {/* Ausklappbare Fehlerdetails beim Klick auf den Fehlschlag */}
        {tool.failed && (
          <Kurzinfo text={t('ai.chat.toolFailedToggle')}>
            <button
              type="button"
              onClick={() => setErrorOpen(!errorOpen)}
              className="inline-flex items-center gap-1 text-status-destructive hover:underline cursor-pointer focus:outline-none"
              aria-description={t('ai.chat.toolFailedToggle')}
            >
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>{t('ai.chat.toolFailed')}</span>
              {errorOpen ? (
                <ChevronDown className="h-3 w-3 shrink-0 opacity-80" aria-hidden="true" />
              ) : (
                <ChevronRight className="h-3 w-3 shrink-0 opacity-80" aria-hidden="true" />
              )}
            </button>
          </Kurzinfo>
        )}
      </div>
      {tool.failed && errorOpen && failureDetail && (
        <div className="ml-5 p-2 rounded bg-status-destructive/10 border border-status-destructive/20 text-xs text-status-destructive font-mono break-all whitespace-pre-wrap">
          {tool.error_code && (
            <div className="font-semibold mb-1 text-label-sm uppercase tracking-wider text-status-destructive/90">
              {tool.error_code}
            </div>
          )}
          <div>{failureDetail}</div>
        </div>
      )}
    </div>
  )
}

/**
 * Eine Gruppe aufeinanderfolgender Werkzeuge — aufklappbar.
 *
 * Waehrend die Antwort entsteht, steht sie offen: das Zusehen **ist** hier die
 * Rueckmeldung, und ein zugeklappter Kasten waehrend einer Minute Arbeit waere
 * wieder das, was abgeschafft werden sollte. Ist die Antwort fertig, klappt
 * sie zu — dann ist sie ein Beleg zum Nachschlagen, und ein Verlauf aus
 * zwanzig Werkzeugzeilen liest sich niemand durch.
 *
 * Der Zustand haengt am Bauteil und nicht am Verlauf: was jemand aufgeklappt
 * hat, geht beim naechsten Neuladen wieder zu. Das ist die richtige Richtung —
 * eingeklappt ist der ruhige Zustand.
 */
function AiWerkzeuggruppe(
  { werkzeuge, offenVoreingestellt }: {
    werkzeuge: AiToolUse[]
    offenVoreingestellt: boolean
  },
) {
  const { t } = useTranslation()
  // Eine Übergabe an den Rechner bleibt offen: sie ist die ganze Auskunft
  // dieser Nachricht, zugeklappt stünde nur „1 Werkzeug“ da.
  const vorgabe = offenVoreingestellt || werkzeuge.some((werkzeug) => werkzeug.uebergeben)
  const [offen, setOffen] = useState(vorgabe)
  // Waechst die Gruppe waehrend des Schreibens weiter, soll sie offen bleiben —
  // und beim Uebergang auf "fertig" zugehen, ohne eine Entscheidung des
  // Benutzers zu ueberschreiben, die es vorher gar nicht geben konnte.
  useEffect(() => { setOffen(vorgabe) }, [vorgabe])

  // Die Zeile "es geht weiter" stand früher hier drin, einmal je Rückgabe.
  // Sie gehört nicht der Gruppe: sie sagt etwas über die **Antwort**, nicht
  // über diese Werkzeuge, und sie stand deshalb bei jeder Änderung an dieser
  // Stelle wieder zur Debatte. Jetzt zeichnet `AiAntwortblase` sie einmal am
  // Ende der Blase — siehe `AiWartezeile`.

  if (offen) {
    return (
      <div className="space-y-1">
        {werkzeuge.map((werkzeug, stelle) => (
          <AiWerkzeugzeile key={stelle} tool={werkzeug} />
        ))}
        {!offenVoreingestellt && (
          <button
            type="button"
            onClick={() => setOffen(false)}
            className="flex items-center gap-1 text-xs text-on-surface-variant hover:text-on-surface"
          >
            <ChevronDown className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            {t('ai.chat.toolsCollapse')}
          </button>
        )}
      </div>
    )
  }
  const gescheitert = werkzeuge.some((werkzeug) => werkzeug.failed)
  return (
    <button
      type="button"
      onClick={() => setOffen(true)}
      className="flex items-center gap-2 text-xs text-on-surface-variant hover:text-on-surface"
    >
      <ChevronRight className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      <Wrench className="h-3.5 w-3.5 shrink-0 text-secondary" aria-hidden="true" />
      {t('ai.chat.toolsUsed', { count: werkzeuge.length })}
      {/* Ein Fehlschlag darf sich nicht hinter dem Zuklappen verstecken: er ist
          genau die Auskunft, wegen der die Zeile ueberhaupt existiert. */}
      {gescheitert && (
        <span className="inline-flex items-center gap-1 text-status-destructive">
          <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          {t('ai.chat.toolFailed')}
        </span>
      )}
    </button>
  )
}

/**
 * Die eine Wartezeile einer noch schreibenden Antwort.
 *
 * Gemessen ist das die längste Stille des ganzen Ablaufs: zwischen dem letzten
 * Werkzeugchip und dem ersten Zeichen der nächsten Runde vergingen bis zu 17,5
 * Sekunden, in denen die Oberfläche **nichts** Konkretes anzeigte. Daran, wie
 * lange es dauert, ändert die Anzeige nichts — aber sie kann sagen, woran
 * gerade gearbeitet wird, statt nur, dass gearbeitet wird.
 *
 * Ohne Ankündigung bleibt der allgemeine Hinweis: es steht nie nichts da.
 *
 * **Mehrere gleichzeitige Werkzeuge werden zu je einer Zeile** — und nach
 * Werkzeugnamen zusammengefasst. Die Sätze sind vollständige Ich-Sätze
 * ("Ich sehe mir die Aufgabenliste an"); aneinandergereiht ergäben sie kein
 * Deutsch, und zweimal derselbe Satz untereinander sähe aus wie ein Fehler.
 * Der Unterschied zwischen zwei Aufrufen desselben Werkzeugs liegt allein in
 * den Argumenten — und die dürfen hier nicht stehen (Serverpfade, Dateinamen,
 * IPs).
 */
function AiWartezeile({ aufrufe }: { aufrufe: AiToolPlanAufruf[] }) {
  const { t } = useTranslation()
  const namen = [...new Set(aufrufe.map((aufruf) => aufruf.tool_name))]

  if (namen.length === 0) {
    return (
      <div
        className="space-y-2 py-1"
        role="status"
        aria-label={t('ai.chat.thinking')}
        data-testid="ai-shimmer-wait"
      >
        <div className="singra-shimmer-bar w-48 max-w-full" />
        <div className="singra-shimmer-bar w-64 max-w-full opacity-80" />
        <div className="singra-shimmer-bar w-36 max-w-full opacity-60" />
      </div>
    )
  }
  return (
    <div className="space-y-1">
      {namen.map((name) => (
        <p key={name} className="flex items-center gap-2 text-sm text-on-surface-variant">
          <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" aria-hidden="true" />
          {/* Der Name kommt vom Modell und ist damit Fremdeingabe. Er wird
              übersetzt oder gar nicht gezeigt: der Rückfall ist der
              allgemeine Satz, nie der rohe Werkzeugname. */}
          {t(`ai.toolsRunning.${name}`, { defaultValue: t('ai.chat.working') })}
        </p>
      ))}
    </div>
  )
}

/**
 * Ein Verlauf, den man **liest**.
 *
 * Kein Bearbeiten, keine Anhänge, kein Eingabefeld — das ist der Unterschied
 * zur Schleife in `AiChat`, und er ist Absicht. Eine getippte Nachricht löst
 * über `vorgaenger_abloesen` jeden offenen Lauf ihrer Unterhaltung ab; in
 * einem Fenster, in dem seit vier Uhr eine Reparatur läuft, wäre ein
 * Eingabefeld ein Knopf zum versehentlichen Abbrechen.
 *
 * **Vorschlagskarten bleiben trotzdem bedienbar.** Eine Karte zu bestätigen
 * ist keine Nachricht: sie löst nichts ab, sondern weckt den geparkten Lauf
 * genau dort, wo er steht. Wer gerade im Panel sitzt, soll nicht auf die
 * E-Mail warten müssen.
 */
export function AiVerlauf({ entries, laufendeWerkzeuge, onProposalChange }: {
  entries: Entry[]
  laufendeWerkzeuge: AiToolPlanAufruf[]
  onProposalChange: (proposal: AiActionProposal) => void
}) {
  const { t } = useTranslation()
  return (
    <div className="space-y-4">
      {groupPendingProposalsByRun(entries).map((slot) => {
        if (slot.kind === 'batch') {
          return (
            <AiActionBatchProposalCard
              key={slot.id}
              proposals={slot.proposals}
              onChange={onProposalChange}
            />
          )
        }
        const entry = slot.entry
        if (entry.kind === 'compacted') {
          return (
            <div key={entry.id} className="flex items-center gap-3 py-2">
              <span className="h-px flex-1 bg-outline-variant/40" />
              <span className="text-xs text-on-surface-variant">{t('ai.chat.compacted')}</span>
              <span className="h-px flex-1 bg-outline-variant/40" />
            </div>
          )
        }
        if (entry.kind === 'proposal') {
          return (
            <AiActionProposalCard
              key={entry.id}
              proposal={entry.proposal}
              onChange={onProposalChange}
            />
          )
        }

        const { message } = entry
        if (message.role === 'user') {
          return (
            <article key={entry.id} className="group flex flex-col items-end">
              <ChatBubbleSurface isSelf>
                <p className="w-full whitespace-pre-wrap break-words text-sm leading-6">
                  {message.content}
                </p>
              </ChatBubbleSurface>
              {message.created_at && (
                <ChatMessageMetaRow
                  align="end"
                  timestamp={formatMessageTime(message.created_at)}
                />
              )}
            </article>
          )
        }

        return (
          <AiAntwortblase
            key={entry.id}
            message={message}
            beantwortet
            busy={false}
            laufendeWerkzeuge={
              message.status === 'streaming' ? laufendeWerkzeuge : KEINE_AUFRUFE
            }
            onAnswer={null}
          />
        )
      })}
    </div>
  )
}

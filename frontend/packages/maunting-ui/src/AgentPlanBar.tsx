import { useEffect, useRef, useState } from 'react'
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  Circle,
  ListChecks,
  Loader2,
  MinusCircle,
  X,
} from 'lucide-react'
import { cx } from './intern/cx'

export type AgentPlanStepStatus = 'pending' | 'in_progress' | 'done' | 'skipped' | 'failed'

export interface AgentPlanStep {
  title: string
  status: AgentPlanStepStatus
}

export interface AgentPlanBarLabels {
  regionLabel?: string
  completedTitle?: string
  idleTitle?: string
  toggleExpand?: string
  toggleCollapse?: string
  dismiss?: string
  progress?: (done: number, total: number) => string
}

export interface AgentPlanBarProps {
  steps: AgentPlanStep[]
  active?: boolean
  variant?: 'glass' | 'default'
  autoCollapseMs?: number
  onDismiss?: () => void
  className?: string
  labels?: AgentPlanBarLabels
}

const DEFAULT_PROGRESS = (done: number, total: number) => `${done} / ${total}`
const VALID_STATUSES: ReadonlySet<AgentPlanStepStatus> = new Set([
  'pending',
  'in_progress',
  'done',
  'skipped',
  'failed',
])
const MAX_RENDERED_STEPS = 12
const MAX_TITLE_LENGTH = 120

export function normalizeAgentPlanSteps(raw: unknown): AgentPlanStep[] {
  if (!Array.isArray(raw)) return []
  const result: AgentPlanStep[] = []
  const limit = Math.min(raw.length, MAX_RENDERED_STEPS * 4)
  for (let i = 0; i < limit && result.length < MAX_RENDERED_STEPS; i += 1) {
    const item = raw[i]
    if (!item || typeof item !== 'object') continue
    const record = item as Record<string, unknown>
    const rawTitle = record.title
    if (typeof rawTitle !== 'string') continue
    const trimmed = rawTitle.trim()
    if (!trimmed) continue
    const title = trimmed.length > MAX_TITLE_LENGTH ? `${trimmed.slice(0, MAX_TITLE_LENGTH - 1).trimEnd()}…` : trimmed
    const rawStatus = record.status
    const status: AgentPlanStepStatus =
      typeof rawStatus === 'string' && VALID_STATUSES.has(rawStatus as AgentPlanStepStatus)
        ? (rawStatus as AgentPlanStepStatus)
        : 'pending'
    result.push({ title, status })
  }
  return result
}

export interface AgentPlanSummary {
  totalCount: number
  doneCount: number
  skippedCount: number
  failedCount: number
  currentStep?: AgentPlanStep
  firstPending?: AgentPlanStep
  allResolved: boolean
  hasOpenSteps: boolean
}

export function summarizeAgentPlan(steps: AgentPlanStep[]): AgentPlanSummary {
  const totalCount = steps.length
  let doneCount = 0
  let skippedCount = 0
  let failedCount = 0
  let currentStep: AgentPlanStep | undefined
  let firstPending: AgentPlanStep | undefined

  for (const step of steps) {
    if (step.status === 'done') doneCount += 1
    else if (step.status === 'skipped') skippedCount += 1
    else if (step.status === 'failed') failedCount += 1
    else if (step.status === 'in_progress' && !currentStep) currentStep = step
    else if (step.status === 'pending' && !firstPending) firstPending = step
  }

  const allResolved = totalCount > 0 && doneCount + skippedCount === totalCount && failedCount === 0
  const hasOpenSteps = Boolean(currentStep || firstPending)

  return {
    totalCount,
    doneCount,
    skippedCount,
    failedCount,
    currentStep,
    firstPending,
    allResolved,
    hasOpenSteps,
  }
}

function getStatusIcon(status: AgentPlanStepStatus, active: boolean, glass: boolean) {
  switch (status) {
    case 'done':
      return <CheckCircle2 className="h-4 w-4 shrink-0 text-status-success" aria-hidden="true" />
    case 'in_progress':
      return active ? (
        <Loader2 className="h-4 w-4 shrink-0 animate-spin text-primary motion-reduce:animate-none" aria-hidden="true" />
      ) : (
        <Circle className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
      )
    case 'failed':
      return (
        <AlertCircle
          className="h-4 w-4 shrink-0 text-status-destructive"
          aria-hidden="true"
        />
      )
    case 'skipped':
      return (
        <MinusCircle
          className={cx('h-4 w-4 shrink-0', glass ? 'text-white/45' : 'text-on-surface-variant/70')}
          aria-hidden="true"
        />
      )
    case 'pending':
    default:
      return (
        <Circle
          className={cx('h-4 w-4 shrink-0', glass ? 'text-white/35' : 'text-on-surface-variant/50')}
          aria-hidden="true"
        />
      )
  }
}

export function AgentPlanBar({
  steps: rawSteps,
  active = false,
  variant = 'glass',
  autoCollapseMs = 4500,
  onDismiss,
  className,
  labels,
}: AgentPlanBarProps) {
  const steps = normalizeAgentPlanSteps(rawSteps)
  const [expanded, setExpanded] = useState(false)
  const prevCountRef = useRef(0)
  const prevActiveRef = useRef(active)
  const userToggledRef = useRef(false)
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  const summary = summarizeAgentPlan(steps)
  const shouldAutoExpand = active || summary.hasOpenSteps

  const clearTimer = () => {
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current)
      timerRef.current = null
    }
  }

  useEffect(() => {
    const prevCount = prevCountRef.current
    prevCountRef.current = steps.length

    if (steps.length === 0) {
      clearTimer()
      userToggledRef.current = false
      setExpanded(false)
      return
    }

    if (prevCount === 0 && steps.length > 0) {
      clearTimer()
      userToggledRef.current = false
      if (shouldAutoExpand) {
        setExpanded(true)
        if (autoCollapseMs > 0) {
          timerRef.current = setTimeout(() => {
            if (!userToggledRef.current) {
              setExpanded(false)
            }
            timerRef.current = null
          }, autoCollapseMs)
        }
      } else {
        setExpanded(false)
      }
    }
  }, [steps.length, autoCollapseMs, shouldAutoExpand])

  useEffect(() => {
    const wasActive = prevActiveRef.current
    prevActiveRef.current = active
    if (wasActive && !active && !userToggledRef.current && prevCountRef.current > 0 && steps.length > 0) {
      clearTimer()
      setExpanded(false)
    }
  }, [active, steps.length])

  useEffect(() => {
    return () => {
      clearTimer()
    }
  }, [])

  if (steps.length === 0) {
    return null
  }

  const glass = variant === 'glass'
  const { totalCount, doneCount, failedCount, currentStep, firstPending, allResolved } = summary

  const summaryText = currentStep
    ? currentStep.title
    : allResolved
      ? (labels?.completedTitle ?? 'Erledigt')
      : firstPending
        ? firstPending.title
        : (labels?.idleTitle ?? 'Aufgabenliste')

  const progressText = (labels?.progress ?? DEFAULT_PROGRESS)(doneCount, totalCount)

  const headerIcon =
    active && currentStep ? (
      <Loader2 className="h-4 w-4 shrink-0 animate-spin text-primary motion-reduce:animate-none" aria-hidden="true" />
    ) : allResolved ? (
      <CheckCircle2 className="h-4 w-4 shrink-0 text-status-success" aria-hidden="true" />
    ) : failedCount > 0 && !active ? (
      <AlertCircle
        className="h-4 w-4 shrink-0 text-status-destructive"
        aria-hidden="true"
      />
    ) : (
      <ListChecks
        className={cx('h-4 w-4 shrink-0', glass ? 'text-white/80' : 'text-primary')}
        aria-hidden="true"
      />
    )

  const handleToggle = () => {
    userToggledRef.current = true
    clearTimer()
    setExpanded((prev) => !prev)
  }

  const toggleLabel = expanded
    ? (labels?.toggleCollapse ?? 'Aufgabenliste einklappen')
    : (labels?.toggleExpand ?? 'Aufgabenliste ausklappen')

  return (
    <section
      aria-label={labels?.regionLabel ?? 'Aufgabenliste'}
      className={cx(
        'w-full overflow-hidden rounded-2xl border transition-colors',
        glass
          ? 'border-white/15 bg-black/50 text-white backdrop-blur-xl shadow-[0_10px_30px_rgba(0,0,0,0.35)]'
          : 'border-outline-variant/40 bg-surface-container-high/90 text-on-surface backdrop-blur-md shadow-sm',
        className
      )}
    >
      <span className="sr-only" role="status" aria-live="polite">
        {`${summaryText} (${progressText})`}
      </span>
      <div className="flex min-h-[44px] sm:min-h-[42px] items-center gap-1 pr-1">
        <button
          type="button"
          onClick={handleToggle}
          aria-expanded={expanded}
          aria-label={`${toggleLabel}: ${summaryText} (${progressText})`}
          className={cx(
            'flex min-h-[44px] sm:min-h-[42px] min-w-0 flex-1 items-center gap-2.5 px-3 py-2 text-left text-sm transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/60',
            glass ? 'hover:bg-white/5' : 'hover:bg-surface-container-highest/60'
          )}
        >
          {headerIcon}
          <span
            className={cx(
              'min-w-0 flex-1 truncate font-medium',
              glass ? 'text-white/95' : 'text-on-surface'
            )}
          >
            {summaryText}
          </span>
          <span
            className={cx(
              'shrink-0 text-xs tabular-nums',
              glass ? 'text-white/60' : 'text-on-surface-variant'
            )}
          >
            {progressText}
          </span>
          <ChevronDown
            className={cx(
              'h-4 w-4 shrink-0 transition-transform duration-200 motion-reduce:transition-none',
              glass ? 'text-white/60' : 'text-on-surface-variant',
              expanded && 'rotate-180'
            )}
            aria-hidden="true"
          />
        </button>

        {!active && onDismiss && (
          <button
            type="button"
            onClick={onDismiss}
            aria-label={labels?.dismiss ?? 'Aufgabenliste ausblenden'}
            className={cx(
              'grid h-10 w-10 sm:h-8 sm:w-8 shrink-0 place-items-center rounded-full p-0 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/60',
              glass
                ? 'text-white/60 hover:bg-white/10 hover:text-white'
                : 'text-on-surface-variant hover:bg-surface-container-highest hover:text-on-surface'
            )}
          >
            <X className="h-4 w-4 shrink-0" aria-hidden="true" />
          </button>
        )}
      </div>

      <div
        className={cx(
          'grid transition-[grid-template-rows,opacity] duration-300 ease-out motion-reduce:transition-none',
          expanded ? 'grid-rows-[1fr] opacity-100' : 'grid-rows-[0fr] opacity-0'
        )}
        aria-hidden={!expanded}
      >
        <div className="overflow-hidden">
          <ul
            className={cx(
              'max-h-[32dvh] sm:max-h-52 space-y-1 overflow-y-auto border-t px-3 py-2',
              glass ? 'border-white/10' : 'border-outline-variant/25'
            )}
          >
            {steps.map((step, index) => {
              const isDone = step.status === 'done'
              const isSkipped = step.status === 'skipped'
              const isActiveStep = step.status === 'in_progress'
              const isFailed = step.status === 'failed'

              return (
                <li
                  key={`${index}-${step.title}`}
                  className="flex items-start gap-2.5 py-0.5 text-sm leading-5"
                >
                  <span className="mt-0.5 flex shrink-0">
                    {getStatusIcon(step.status, active, glass)}
                  </span>
                  <span
                    className={cx(
                      'min-w-0 flex-1 break-words',
                      isActiveStep && (glass ? 'font-medium text-white' : 'font-medium text-on-surface'),
                      isDone && (glass ? 'text-white/55 line-through decoration-white/30' : 'text-on-surface-variant line-through decoration-on-surface-variant/40'),
                      isSkipped && (glass ? 'text-white/45 line-through' : 'text-on-surface-variant/70 line-through'),
                      isFailed && 'text-status-destructive',
                      !isActiveStep && !isDone && !isSkipped && !isFailed && (glass ? 'text-white/80' : 'text-on-surface/85')
                    )}
                  >
                    {step.title}
                  </span>
                </li>
              )
            })}
          </ul>
        </div>
      </div>
    </section>
  )
}

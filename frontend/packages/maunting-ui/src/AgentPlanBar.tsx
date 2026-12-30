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

function getStatusIcon(status: AgentPlanStepStatus, active: boolean, glass: boolean) {
  switch (status) {
    case 'done':
      return <CheckCircle2 className="h-4 w-4 shrink-0 text-status-success" aria-hidden="true" />
    case 'in_progress':
      return active ? (
        <Loader2 className="h-4 w-4 shrink-0 animate-spin text-primary" aria-hidden="true" />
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
  steps,
  active = false,
  variant = 'glass',
  autoCollapseMs = 4500,
  onDismiss,
  className,
  labels,
}: AgentPlanBarProps) {
  const [expanded, setExpanded] = useState(false)
  const prevCountRef = useRef(0)
  const prevActiveRef = useRef(active)
  const userToggledRef = useRef(false)
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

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
      setExpanded(true)
      if (autoCollapseMs > 0) {
        timerRef.current = setTimeout(() => {
          if (!userToggledRef.current) {
            setExpanded(false)
          }
          timerRef.current = null
        }, autoCollapseMs)
      }
    }
  }, [steps.length, autoCollapseMs])

  useEffect(() => {
    const wasActive = prevActiveRef.current
    prevActiveRef.current = active
    if (wasActive && !active && !userToggledRef.current && steps.length > 0) {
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
  const totalCount = steps.length
  const doneCount = steps.filter((step) => step.status === 'done').length
  const skippedCount = steps.filter((step) => step.status === 'skipped').length
  const failedCount = steps.filter((step) => step.status === 'failed').length
  const currentStep = steps.find((step) => step.status === 'in_progress')
  const firstPending = steps.find((step) => step.status === 'pending')
  const allResolved = doneCount + skippedCount === totalCount && failedCount === 0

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
      <Loader2 className="h-4 w-4 shrink-0 animate-spin text-primary" aria-hidden="true" />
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
      <div className="flex min-h-[42px] items-center gap-1 pr-1.5">
        <button
          type="button"
          onClick={handleToggle}
          aria-expanded={expanded}
          aria-label={`${toggleLabel}: ${summaryText} (${progressText})`}
          className={cx(
            'flex min-h-[42px] min-w-0 flex-1 items-center gap-2.5 px-3 py-2 text-left text-sm transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/60',
            glass ? 'hover:bg-white/5' : 'hover:bg-surface-container-highest/60'
          )}
        >
          {headerIcon}
          <span
            aria-live="polite"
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
              'grid h-8 w-8 shrink-0 place-items-center rounded-full p-0 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/60',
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

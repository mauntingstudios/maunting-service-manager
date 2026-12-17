import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { CheckCircle2, Globe, RefreshCw, Trash2 } from 'lucide-react'
import { Badge, Button, Dropdown, Spinner } from '@maunting/ui'
import { SanitizedApiError } from '@/api/client'
import {
  domainPurposeLabelKey,
  domainStateLabelKey,
  domainsApi,
  type DomainAssignment,
  type DomainPurpose,
  type DomainTargetType,
  type UserDomain,
} from '@/api/domains'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'

interface DomainAssignmentPickerProps {
  targetType: DomainTargetType
  targetId: string
  purpose: DomainPurpose
  allowAssign?: boolean
  onChanged?: () => void
}

/**
 * Zentrale Domain-Auswahl für Server-Web, KI-Projekt und Statusseite.
 *
 * Verifizierte Domains kommen aus `user_domains`; die Zuordnung landet als
 * `domain_assignment`. Ohne eigene Domain bleibt das Ziel auf der
 * Betreiber-Adresse (Pfad-Route) erreichbar.
 */
export function DomainAssignmentPicker({
  targetType,
  targetId,
  purpose,
  allowAssign = true,
  onChanged,
}: DomainAssignmentPickerProps) {
  const { t } = useTranslation()
  const [domains, setDomains] = useState<UserDomain[]>([])
  const [loading, setLoading] = useState(true)
  const [denied, setDenied] = useState(false)
  const [loadError, setLoadError] = useState(false)
  const [selectedDomainId, setSelectedDomainId] = useState('')
  const [busy, setBusy] = useState<'assign' | 'verify' | 'remove' | null>(null)

  const load = useCallback(async () => {
    try {
      const rows = await domainsApi.list()
      setDomains(rows)
      setDenied(false)
      setLoadError(false)
    } catch (err: unknown) {
      if (err instanceof SanitizedApiError && err.status === 403) {
        setDenied(true)
      } else {
        setLoadError(true)
      }
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const assignment: DomainAssignment | null = useMemo(() => {
    for (const domain of domains) {
      const found = domain.assignments.find(
        (item) =>
          item.target_type === targetType &&
          item.target_id === targetId &&
          item.purpose === purpose,
      )
      if (found) return found
    }
    return null
  }, [domains, targetType, targetId, purpose])

  const verifiedDomains = useMemo(() => domains.filter((d) => d.verified), [domains])

  useEffect(() => {
    if (assignment) {
      setSelectedDomainId(String(assignment.domain_id))
    } else if (verifiedDomains.length > 0 && !verifiedDomains.some((d) => String(d.id) === selectedDomainId)) {
      setSelectedDomainId(String(verifiedDomains[0].id))
    }
  }, [assignment, verifiedDomains, selectedDomainId])

  const handleAssign = async () => {
    if (!selectedDomainId) return
    setBusy('assign')
    try {
      await domainsApi.createAssignment(Number(selectedDomainId), {
        purpose,
        target_type: targetType,
        target_id: targetId,
      })
      await load()
      toast.success(t('domains.picker.assigned'))
      onChanged?.()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('domains.picker.assignFailed'))
    } finally {
      setBusy(null)
    }
  }

  const handleVerify = async () => {
    if (!assignment) return
    setBusy('verify')
    try {
      const res = await domainsApi.verifyAssignment(assignment.domain_id, assignment.id)
      await load()
      if (res.verified) {
        toast.success(t('domains.picker.verifiedToast'))
        onChanged?.()
      } else {
        toast.error(res.error || t('domains.picker.verifyFailed'))
      }
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('domains.picker.verifyFailed'))
    } finally {
      setBusy(null)
    }
  }

  const handleRemove = async () => {
    if (!assignment) return
    const ok = await confirm({
      title: t('domains.picker.removeTitle'),
      message: t('domains.picker.removeMessage'),
      confirmText: t('common.delete'),
      danger: true,
    })
    if (!ok) return
    setBusy('remove')
    try {
      await domainsApi.removeAssignment(assignment.domain_id, assignment.id)
      await load()
      toast.success(t('domains.picker.removed'))
      onChanged?.()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('domains.picker.removeFailed'))
    } finally {
      setBusy(null)
    }
  }

  if (loading) {
    return (
      <div className="flex items-center gap-2 text-xs text-on-surface-variant">
        <Spinner size="sm" />
        {t('common.loading')}
      </div>
    )
  }

  if (denied) {
    return <p className="text-xs text-on-surface-variant">{t('domains.picker.noPermission')}</p>
  }

  if (loadError) {
    return (
      <div className="flex flex-wrap items-center gap-2 text-xs text-on-surface-variant">
        <span className="text-status-destructive">{t('domains.loadFailed')}</span>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          onClick={() => {
            setLoading(true)
            setLoadError(false)
            void load()
          }}
        >
          {t('common.retry')}
        </Button>
      </div>
    )
  }

  if (assignment) {
    const stateVariant =
      assignment.state === 'active' ? 'success' : assignment.state === 'error' ? 'destructive' : 'warning'
    return (
      <div className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <Globe className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
            <code className="truncate font-mono text-sm text-on-surface">{assignment.hostname}</code>
          </div>
          <Badge variant={stateVariant}>
            {t(domainStateLabelKey(assignment.state))}
          </Badge>
        </div>
        <p className="text-xs text-on-surface-variant">
          {t(domainPurposeLabelKey(assignment.purpose))}
        </p>
        {assignment.last_error && (
          <p className="rounded-lg border border-status-warning/40 bg-status-warning/10 p-2 text-xs text-on-surface">
            {assignment.last_error}
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => void handleVerify()}
            disabled={busy !== null}
          >
            <RefreshCw className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
            {busy === 'verify' ? t('common.loading') : t('domains.actions.verify')}
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => void handleRemove()}
            disabled={busy !== null}
          >
            <Trash2 className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
            {t('domains.actions.remove')}
          </Button>
        </div>
      </div>
    )
  }

  if (!allowAssign) {
    return null
  }

  if (verifiedDomains.length === 0) {
    return (
      <div className="space-y-2 text-xs text-on-surface-variant">
        <p>{t('domains.picker.noVerified')}</p>
        <Link
          to="/profile?tab=domains"
          className="inline-flex items-center gap-1 font-medium text-primary hover:underline"
        >
          <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
          {t('domains.picker.openDomainTab')}
        </Link>
      </div>
    )
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-2">
        <div className="min-w-[220px] flex-1">
          <Dropdown
            value={selectedDomainId}
            onChange={setSelectedDomainId}
            options={verifiedDomains.map((domain) => ({
              value: String(domain.id),
              label: domain.domain,
            }))}
            aria-label={t('domains.picker.selectDomain')}
          />
        </div>
        <Button
          type="button"
          size="sm"
          onClick={() => void handleAssign()}
          disabled={!selectedDomainId || busy !== null}
        >
          {busy === 'assign' ? t('common.loading') : t('domains.picker.assign')}
        </Button>
      </div>
      <p className="text-xs text-on-surface-variant">{t('domains.picker.operatorFallbackHint')}</p>
    </div>
  )
}

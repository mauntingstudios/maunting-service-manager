import { useCallback, useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  CheckCircle2,
  Copy,
  Globe,
  Plus,
  RefreshCw,
  ShieldAlert,
  Trash2,
} from 'lucide-react'
import { Badge, Button, Dropdown, Input, Spinner } from '@maunting/ui'
import { SanitizedApiError } from '@/api/client'
import {
  domainPurposeLabelKey,
  domainStateLabelKey,
  domainsApi,
  type DomainAssignment,
  type DomainPurpose,
  type DomainQuotaResponse,
  type DomainTargets,
  type DomainTargetType,
  type UserDomain,
} from '@/api/domains'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'

function targetLabel(
  targets: DomainTargets | null,
  targetType: DomainTargetType,
  targetId: string,
): string {
  if (!targets) return `#${targetId}`
  if (targetType === 'server') {
    return targets.servers.find((s) => String(s.id) === targetId)?.name ?? `Server #${targetId}`
  }
  if (targetType === 'ai_project') {
    return targets.ai_projects.find((p) => p.id === targetId)?.name ?? targetId
  }
  return targets.status_pages.find((p) => String(p.id) === targetId)?.label ?? `Statusseite #${targetId}`
}

interface DomainCardProps {
  domain: UserDomain
  targets: DomainTargets | null
  onChanged: () => Promise<void>
}

function DomainCard({ domain, targets, onChanged }: DomainCardProps) {
  const { t } = useTranslation()
  const [busy, setBusy] = useState<string | null>(null)
  const [targetType, setTargetType] = useState<DomainTargetType>('server')
  const [targetId, setTargetId] = useState('')
  const [purpose, setPurpose] = useState<DomainPurpose>('server_web')

  const serverTargets = targets?.servers ?? []
  const projectTargets = targets?.ai_projects ?? []
  const pageTargets = (targets?.status_pages ?? []).filter((p) => p.custom_domain_enabled)

  const availableTypes = useMemo(() => {
    const types: DomainTargetType[] = []
    if (serverTargets.length > 0) types.push('server')
    if (projectTargets.length > 0) types.push('ai_project')
    if (pageTargets.length > 0) types.push('status_page')
    return types
  }, [serverTargets.length, projectTargets.length, pageTargets.length])

  const optionsForType = useCallback(
    (type: DomainTargetType) => {
      if (type === 'server') {
        return serverTargets.map((s) => ({ value: String(s.id), label: s.name }))
      }
      if (type === 'ai_project') {
        return projectTargets.map((p) => ({ value: p.id, label: p.name }))
      }
      return pageTargets.map((p) => ({ value: String(p.id), label: p.label }))
    },
    [serverTargets, projectTargets, pageTargets],
  )

  const purposeOptions = useMemo(() => {
    if (targetType === 'server') {
      return [
        { value: 'server_web', label: t('domains.purposes.server_web') },
        { value: 'server_connect', label: t('domains.purposes.server_connect') },
      ]
    }
    if (targetType === 'ai_project') {
      return [{ value: 'ai_project_prod', label: t('domains.purposes.ai_project_prod') }]
    }
    return [{ value: 'monitoring_status', label: t('domains.purposes.monitoring_status') }]
  }, [targetType, t])

  useEffect(() => {
    if (availableTypes.length > 0 && !availableTypes.includes(targetType)) {
      setTargetType(availableTypes[0])
    }
  }, [availableTypes, targetType])

  useEffect(() => {
    const options = optionsForType(targetType)
    if (options.length === 0) {
      setTargetId('')
      return
    }
    if (!options.some((o) => o.value === targetId)) {
      setTargetId(options[0].value)
    }
  }, [targetType, optionsForType, targetId])

  useEffect(() => {
    if (!purposeOptions.some((p) => p.value === purpose)) {
      setPurpose(purposeOptions[0]?.value as DomainPurpose)
    }
  }, [purposeOptions, purpose])

  const copyValue = (value: string) => {
    void navigator.clipboard?.writeText(value)
    toast.success(t('domains.copied'))
  }

  const handleVerifyDomain = async () => {
    setBusy('verify-domain')
    try {
      const res = await domainsApi.verify(domain.id)
      await onChanged()
      if (res.verified) {
        toast.success(t('domains.verifiedToast'))
      } else {
        toast.error(res.error || t('domains.verifyFailed'))
      }
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('domains.verifyFailed'))
    } finally {
      setBusy(null)
    }
  }

  const handleDeleteDomain = async () => {
    const ok = await confirm({
      title: t('domains.deleteTitle'),
      message: t('domains.deleteMessage', { domain: domain.domain }),
      confirmText: t('common.delete'),
      danger: true,
    })
    if (!ok) return
    setBusy('delete-domain')
    try {
      await domainsApi.remove(domain.id)
      await onChanged()
      toast.success(t('domains.deleted'))
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('domains.deleteFailed'))
    } finally {
      setBusy(null)
    }
  }

  const handleAssign = async () => {
    if (!targetId) return
    setBusy('assign')
    try {
      await domainsApi.createAssignment(domain.id, {
        purpose,
        target_type: targetType,
        target_id: targetId,
      })
      await onChanged()
      toast.success(t('domains.picker.assigned'))
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('domains.picker.assignFailed'))
    } finally {
      setBusy(null)
    }
  }

  const handleVerifyAssignment = async (assignment: DomainAssignment) => {
    setBusy(`verify-${assignment.id}`)
    try {
      const res = await domainsApi.verifyAssignment(domain.id, assignment.id)
      await onChanged()
      if (res.verified) {
        toast.success(t('domains.picker.verifiedToast'))
      } else {
        toast.error(res.error || t('domains.picker.verifyFailed'))
      }
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('domains.picker.verifyFailed'))
    } finally {
      setBusy(null)
    }
  }

  const handleDeleteAssignment = async (assignment: DomainAssignment) => {
    const ok = await confirm({
      title: t('domains.picker.removeTitle'),
      message: t('domains.picker.removeMessage'),
      confirmText: t('common.delete'),
      danger: true,
    })
    if (!ok) return
    setBusy(`delete-${assignment.id}`)
    try {
      await domainsApi.removeAssignment(domain.id, assignment.id)
      await onChanged()
      toast.success(t('domains.picker.removed'))
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('domains.picker.removeFailed'))
    } finally {
      setBusy(null)
    }
  }

  return (
    <section className="rounded-xl border border-outline-variant/40 bg-surface-container p-4 sm:p-5 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 items-center gap-2">
          <Globe className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
          <h3 className="truncate font-mono text-sm font-semibold text-on-surface">{domain.domain}</h3>
          <Badge variant={domain.verified ? 'success' : 'warning'}>
            {domain.verified ? t('domains.verified') : t('domains.unverified')}
          </Badge>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => void handleVerifyDomain()}
            disabled={busy !== null}
          >
            <RefreshCw className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
            {busy === 'verify-domain' ? t('common.loading') : t('domains.actions.verify')}
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => void handleDeleteDomain()}
            disabled={busy !== null}
          >
            <Trash2 className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
            {t('domains.actions.remove')}
          </Button>
        </div>
      </div>

      {!domain.verified && (
        <div className="rounded-lg border border-outline-variant/40 bg-surface-container-low p-3 text-xs space-y-2">
          <p className="font-medium text-on-surface">{t('domains.dnsInstructions')}</p>
          <div className="flex flex-wrap items-center gap-2">
            <code className="break-all rounded bg-surface-container px-1.5 py-0.5 font-mono">
              TXT {domain.expected_txt_host} → {domain.expected_txt_value}
            </code>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label={t('domains.copyTxt')}
              onClick={() => copyValue(domain.expected_txt_value)}
            >
              <Copy className="h-3.5 w-3.5" aria-hidden="true" />
            </Button>
          </div>
          <p className="text-on-surface-variant">{t('domains.aRecordHint')}</p>
          {domain.last_error && (
            <p className="text-status-destructive">{domain.last_error}</p>
          )}
        </div>
      )}

      {domain.assignments.length > 0 && (
        <ul className="space-y-2">
          {domain.assignments.map((assignment) => {
            const variant =
              assignment.state === 'active'
                ? 'success'
                : assignment.state === 'error'
                  ? 'destructive'
                  : 'warning'
            return (
              <li
                key={assignment.id}
                className="rounded-lg border border-outline-variant/35 bg-surface-container-low px-3 py-2.5 text-xs space-y-2"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="min-w-0">
                    <p className="truncate font-medium text-on-surface">
                      {t(domainPurposeLabelKey(assignment.purpose))} ·{' '}
                      {targetLabel(targets, assignment.target_type, assignment.target_id)}
                    </p>
                    <p className="truncate font-mono text-on-surface-variant">{assignment.hostname}</p>
                  </div>
                  <div className="flex items-center gap-2">
                    <Badge variant={variant}>{t(domainStateLabelKey(assignment.state))}</Badge>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => void handleVerifyAssignment(assignment)}
                      disabled={busy !== null}
                    >
                      {t('domains.actions.verify')}
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      aria-label={t('domains.actions.removeAssignment')}
                      onClick={() => void handleDeleteAssignment(assignment)}
                      disabled={busy !== null}
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    </Button>
                  </div>
                </div>
                {assignment.last_error && (
                  <p className="text-status-destructive">{assignment.last_error}</p>
                )}
              </li>
            )
          })}
        </ul>
      )}

      {domain.verified && availableTypes.length > 0 && (
        <div className="border-t border-outline-variant/30 pt-3 space-y-2">
          <p className="text-xs font-medium text-on-surface-variant">{t('domains.assignTitle')}</p>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            <Dropdown
              value={targetType}
              onChange={(val) => setTargetType(val as DomainTargetType)}
              options={availableTypes.map((type) => ({
                value: type,
                label: t(`domains.targetTypes.${type}`),
              }))}
              aria-label={t('domains.targetType')}
            />
            <Dropdown
              value={targetId}
              onChange={setTargetId}
              options={optionsForType(targetType)}
              aria-label={t('domains.target')}
            />
            <Dropdown
              value={purpose}
              onChange={(val) => setPurpose(val as DomainPurpose)}
              options={purposeOptions}
              aria-label={t('domains.purpose')}
            />
          </div>
          <div className="flex justify-end">
            <Button
              type="button"
              size="sm"
              onClick={() => void handleAssign()}
              disabled={!targetId || busy !== null}
            >
              <Plus className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
              {busy === 'assign' ? t('common.loading') : t('domains.assign')}
            </Button>
          </div>
        </div>
      )}

      {domain.verified && availableTypes.length === 0 && (
        <p className="border-t border-outline-variant/30 pt-3 text-xs text-on-surface-variant">
          {t('domains.noTargets')}
        </p>
      )}
    </section>
  )
}

/** Profil-Reiter „Domains“: zentrale Domain-Verwaltung und Zuordnungen. */
export function DomainsTab() {
  const { t } = useTranslation()
  const [quota, setQuota] = useState<DomainQuotaResponse | null>(null)
  const [domains, setDomains] = useState<UserDomain[]>([])
  const [targets, setTargets] = useState<DomainTargets | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState(false)
  const [newDomain, setNewDomain] = useState('')
  const [creating, setCreating] = useState(false)

  const loadAll = useCallback(async () => {
    setLoadError(false)
    try {
      const q = await domainsApi.quota()
      setQuota(q)
      if (!q.can_manage) {
        setDomains([])
        setTargets(null)
        return
      }
      const [list, targetList] = await Promise.all([domainsApi.list(), domainsApi.targets()])
      setDomains(list)
      setTargets(targetList)
    } catch {
      setLoadError(true)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadAll()
  }, [loadAll])

  const reloadDomains = useCallback(async () => {
    const [list, q] = await Promise.all([domainsApi.list(), domainsApi.quota()])
    setDomains(list)
    setQuota(q)
  }, [])

  const handleCreate = async (event: React.FormEvent) => {
    event.preventDefault()
    const value = newDomain.trim()
    if (!value) return
    setCreating(true)
    try {
      await domainsApi.create(value)
      setNewDomain('')
      await loadAll()
      toast.success(t('domains.created'))
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('domains.createFailed'))
    } finally {
      setCreating(false)
    }
  }

  const maxDomains = quota?.quota.max_domains ?? null
  const usedDomains = quota?.used_domains ?? 0
  const quotaExhausted = maxDomains !== null && usedDomains >= maxDomains
  const canCreate =
    Boolean(quota?.can_manage)
    && Boolean(quota?.quota.domains_enabled)
    && !quotaExhausted

  if (loading) {
    return (
      <div className="flex justify-center py-12">
        <Spinner />
      </div>
    )
  }

  if (loadError) {
    return (
      <div className="msm-card flex flex-col items-center gap-3 p-8 text-center text-sm text-on-surface-variant">
        <p>{t('domains.loadFailed')}</p>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          onClick={() => {
            setLoading(true)
            void loadAll()
          }}
        >
          <RefreshCw className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
          {t('common.retry')}
        </Button>
      </div>
    )
  }

  return (
    <div className="space-y-5">
      <section className="msm-card space-y-4 p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="font-headline text-headline-sm text-primary">{t('domains.title')}</h2>
            <p className="mt-1 text-xs text-on-surface-variant">{t('domains.subtitle')}</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant={quota?.passes_enabled ? 'info' : 'default'}>
              {quota?.passes_enabled ? t('domains.passOn') : t('domains.passOff')}
            </Badge>
            <Badge variant={quota?.quota.domains_enabled ? 'success' : 'warning'}>
              {quota?.quota.domains_enabled
                ? maxDomains === null
                  ? t('domains.quotaUnlimited', { used: usedDomains })
                  : t('domains.quotaUsed', { used: usedDomains, max: maxDomains })
                : t('domains.quotaDisabled')}
            </Badge>
          </div>
        </div>

        <p className="text-xs text-on-surface-variant">
          {quota?.passes_enabled ? t('domains.quotaPassHint') : t('domains.quotaRoleHint')}
        </p>

        {!quota?.can_manage && (
          <p className="flex items-start gap-2 rounded-lg border border-status-warning/40 bg-status-warning/10 p-3 text-xs text-on-surface">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-status-warning" aria-hidden="true" />
            {t('domains.noPermission')}
          </p>
        )}

        {quota?.can_manage && !quota.quota.domains_enabled && (
          <p className="flex items-start gap-2 rounded-lg border border-status-warning/40 bg-status-warning/10 p-3 text-xs text-on-surface">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-status-warning" aria-hidden="true" />
            {t('domains.quotaDisabledHint')}
          </p>
        )}

        {quota?.can_manage && quota.quota.domains_enabled && quotaExhausted && (
          <p className="flex items-start gap-2 rounded-lg border border-status-warning/40 bg-status-warning/10 p-3 text-xs text-on-surface">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-status-warning" aria-hidden="true" />
            {t('domains.quotaFull', { used: usedDomains, max: maxDomains })}
          </p>
        )}

        {quota?.can_manage && (
          <form onSubmit={handleCreate} className="flex flex-wrap items-end gap-2 border-t border-outline-variant/30 pt-4">
            <div className="min-w-[240px] flex-1">
              <Input
                label={t('domains.addLabel')}
                value={newDomain}
                onChange={(event) => setNewDomain(event.target.value)}
                placeholder="app.deinedomain.de"
                disabled={!canCreate || creating}
              />
            </div>
            <Button type="submit" disabled={!canCreate || creating || !newDomain.trim()}>
              <Plus className="mr-1.5 h-4 w-4" aria-hidden="true" />
              {creating ? t('common.loading') : t('domains.add')}
            </Button>
          </form>
        )}
      </section>

      {quota?.can_manage && domains.length === 0 && (
        <div className="msm-card flex flex-col items-center gap-2 p-8 text-center text-sm text-on-surface-variant">
          <CheckCircle2 className="h-6 w-6 text-primary" aria-hidden="true" />
          <p>{t('domains.empty')}</p>
        </div>
      )}

      {quota?.can_manage && domains.map((domain) => (
        <DomainCard
          key={domain.id}
          domain={domain}
          targets={targets}
          onChanged={reloadDomains}
        />
      ))}
    </div>
  )
}

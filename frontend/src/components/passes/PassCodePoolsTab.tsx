import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { KeyRound, Pencil, Plus, Trash2, Upload } from 'lucide-react'
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Input,
  Spinner,
  Textarea,
  Zustandsflaeche,
} from '@maunting/ui'
import {
  bulkImportPoolCodesAdmin,
  createCodePoolAdmin,
  deleteCodePoolAdmin,
  listCodePoolsAdmin,
  updateCodePoolAdmin,
  type PassCodeBulkImportResponse,
  type PassCodePoolResponse,
} from '@/api/passes'
import { SanitizedApiError } from '@/api/client'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'

export function PassCodePoolsTab() {
  const { t } = useTranslation()
  const [pools, setPools] = useState<PassCodePoolResponse[]>([])
  const [loading, setLoading] = useState(true)

  const [formOpen, setFormOpen] = useState(false)
  const [editingPool, setEditingPool] = useState<PassCodePoolResponse | null>(null)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [formatHint, setFormatHint] = useState('')
  const [saving, setSaving] = useState(false)

  const [importPool, setImportPool] = useState<PassCodePoolResponse | null>(null)
  const [codesText, setCodesText] = useState('')
  const [importing, setImporting] = useState(false)
  const [lastImportResult, setLastImportResult] = useState<{
    poolId: number
    result: PassCodeBulkImportResponse
  } | null>(null)

  const loadPools = useCallback(async () => {
    setLoading(true)
    try {
      const list = await listCodePoolsAdmin()
      setPools(Array.isArray(list) ? list : [])
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setLoading(false)
    }
  }, [t])

  useEffect(() => {
    void loadPools()
  }, [loadPools])

  const openCreate = () => {
    setEditingPool(null)
    setName('')
    setDescription('')
    setFormatHint('')
    setFormOpen(true)
  }

  const openEdit = (pool: PassCodePoolResponse) => {
    setEditingPool(pool)
    setName(pool.name)
    setDescription(pool.description ?? '')
    setFormatHint(pool.code_format_hint ?? '')
    setFormOpen(true)
  }

  const handleSavePool = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!name.trim()) return
    setSaving(true)
    try {
      const payload = {
        name: name.trim(),
        description: description.trim() || null,
        code_format_hint: formatHint.trim() || null,
      }
      if (editingPool) {
        await updateCodePoolAdmin(editingPool.id, payload)
      } else {
        await createCodePoolAdmin(payload)
      }
      toast.success(t('passes.codePools.saved'))
      setFormOpen(false)
      await loadPools()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setSaving(false)
    }
  }

  const handleDeletePool = async (pool: PassCodePoolResponse) => {
    const ok = await confirm({
      title: t('passes.codePools.delete'),
      message: t('passes.codePools.deleteConfirm', { name: pool.name }),
      danger: true,
    })
    if (!ok) return
    try {
      await deleteCodePoolAdmin(pool.id)
      toast.success(t('passes.codePools.deleted'))
      await loadPools()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    }
  }

  const handleImportCodes = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!importPool || !codesText.trim()) return
    setImporting(true)
    try {
      const res = await bulkImportPoolCodesAdmin(importPool.id, codesText)
      setLastImportResult({ poolId: importPool.id, result: res })
      setCodesText('')
      setImportPool(null)
      toast.success(
        t('passes.codePools.importSummary', {
          added: res.added,
          duplicates: res.duplicates_skipped,
          invalid: res.invalid_skipped,
        }),
      )
      await loadPools()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('passes.loadFailed'))
    } finally {
      setImporting(false)
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold text-on-surface">{t('passes.codePools.heading')}</h3>
          <p className="text-xs text-on-surface-variant">{t('passes.codePools.subtitle')}</p>
        </div>
        <Button type="button" size="sm" variant="primary" onClick={openCreate} className="gap-1.5">
          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
          <span>{t('passes.codePools.create')}</span>
        </Button>
      </div>

      {loading ? (
        <div className="flex items-center justify-center py-10" role="status">
          <Spinner size="md" className="text-primary" />
          <span className="sr-only">{t('common.loading')}</span>
        </div>
      ) : pools.length === 0 ? (
        <Zustandsflaeche
          art="leer"
          titel={t('passes.codePools.emptyTitle')}
          text={t('passes.codePools.emptyText')}
        />
      ) : (
        <div className="space-y-3">
          {pools.map((pool) => {
            const importBanner =
              lastImportResult && lastImportResult.poolId === pool.id
                ? lastImportResult.result
                : null
            return (
              <div
                key={pool.id}
                data-testid={`code-pool-row-${pool.id}`}
                className="flex flex-col gap-3 rounded-2xl border border-outline-variant/30 bg-surface-container-low/80 p-4 sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="min-w-0 space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <KeyRound className="h-4 w-4 text-primary" aria-hidden="true" />
                    <span className="font-semibold text-on-surface">{pool.name}</span>
                    <Badge variant={pool.available_codes > 0 ? 'success' : 'warning'}>
                      {t('passes.codePools.stockCounter', {
                        available: pool.available_codes,
                        total: pool.total_codes,
                      })}
                    </Badge>
                    {pool.code_format_hint && (
                      <Badge variant="default" className="font-mono">
                        {pool.code_format_hint}
                      </Badge>
                    )}
                    {pool.referenced_tiers_count > 0 && (
                      <Badge variant="info">
                        {t('passes.codePools.referencedTiers', {
                          count: pool.referenced_tiers_count,
                        })}
                      </Badge>
                    )}
                  </div>
                  {pool.description && (
                    <p className="text-xs text-on-surface-variant">{pool.description}</p>
                  )}
                  <p className="text-xs text-on-surface-variant">
                    {t('passes.codePools.claimedCount', { count: pool.claimed_codes })}
                  </p>
                  {importBanner && (
                    <p
                      data-testid={`code-pool-import-result-${pool.id}`}
                      className="text-xs font-medium text-primary"
                    >
                      {t('passes.codePools.importSummary', {
                        added: importBanner.added,
                        duplicates: importBanner.duplicates_skipped,
                        invalid: importBanner.invalid_skipped,
                      })}
                    </p>
                  )}
                </div>

                <div className="flex shrink-0 flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    onClick={() => {
                      setImportPool(pool)
                      setCodesText('')
                    }}
                    className="gap-1.5"
                  >
                    <Upload className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{t('passes.codePools.importCodes')}</span>
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    onClick={() => openEdit(pool)}
                    aria-label={t('passes.codePools.edit')}
                  >
                    <Pencil className="h-4 w-4" aria-hidden="true" />
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    onClick={() => void handleDeletePool(pool)}
                    disabled={pool.referenced_tiers_count > 0}
                    aria-label={t('passes.codePools.delete')}
                  >
                    <Trash2 className="h-4 w-4 text-status-destructive" aria-hidden="true" />
                  </Button>
                </div>
              </div>
            )
          })}
        </div>
      )}

      <Dialog open={formOpen} onOpenChange={setFormOpen}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>
              {editingPool ? t('passes.codePools.edit') : t('passes.codePools.create')}
            </DialogTitle>
          </DialogHeader>
          <form onSubmit={(e) => void handleSavePool(e)} className="flex flex-col gap-4">
            <div className="space-y-4 p-6">
              <Input
                label={t('passes.codePools.fields.name')}
                value={name}
                onChange={(e) => setName(e.target.value)}
                maxLength={120}
                required
              />
              <Input
                label={t('passes.codePools.fields.formatHint')}
                value={formatHint}
                onChange={(e) => setFormatHint(e.target.value)}
                placeholder="STEAM-XXXX-YYYY"
                maxLength={120}
              />
              <Textarea
                id="code-pool-description"
                label={t('passes.codePools.fields.description')}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                rows={3}
                maxLength={2000}
              />
            </div>
            <DialogFooter>
              <Button
                type="button"
                variant="secondary"
                onClick={() => setFormOpen(false)}
                disabled={saving}
              >
                {t('common.cancel')}
              </Button>
              <Button type="submit" variant="primary" disabled={saving || !name.trim()}>
                {t('common.save')}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={importPool !== null} onOpenChange={(next) => !next && setImportPool(null)}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>
              {t('passes.codePools.importTitle', { name: importPool?.name ?? '' })}
            </DialogTitle>
          </DialogHeader>
          <form onSubmit={(e) => void handleImportCodes(e)} className="flex flex-col">
            <div className="space-y-3 p-6">
              <p className="text-xs text-on-surface-variant">{t('passes.codePools.importHint')}</p>
              <Textarea
                id="code-pool-bulk-codes"
                label={t('passes.codePools.fields.codes')}
                value={codesText}
                onChange={(e) => setCodesText(e.target.value)}
                rows={8}
                mono
                placeholder={'CODE-0001\nCODE-0002\nCODE-0003'}
                required
              />
            </div>
            <DialogFooter>
              <Button
                type="button"
                variant="secondary"
                onClick={() => setImportPool(null)}
                disabled={importing}
              >
                {t('common.cancel')}
              </Button>
              <Button
                type="submit"
                variant="primary"
                disabled={importing || !codesText.trim()}
              >
                {t('passes.codePools.importSubmit')}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  )
}

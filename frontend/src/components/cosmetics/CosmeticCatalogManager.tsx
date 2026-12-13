import { useCallback, useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Download, ExternalLink, Pencil, Plus, ShoppingBag, Sparkles, Trash2, Upload } from 'lucide-react'
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Dropdown,
  FileButton,
  Input,
  Spinner,
  Switch,
  Zustandsflaeche,
} from '@maunting/ui'
import {
  createCosmeticAdmin,
  deleteCosmeticAdmin,
  downloadCosmeticTemplate,
  listCosmeticsAdmin,
  updateCosmeticAdmin,
  type CosmeticItemDto,
  type CosmeticKind,
} from '@/api/cosmetics'
import { SanitizedApiError } from '@/api/client'
import { CosmeticPreview } from '@/components/cosmetics/CosmeticPreview'
import { formatPassCurrency } from '@/components/passes/passHelpers'
import { useAuthStore } from '@/stores/authStore'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'

const COSMETIC_KINDS: CosmeticKind[] = ['avatar_frame', 'profile_banner', 'profile_background']

const MAX_MB_BY_KIND: Record<CosmeticKind, number> = {
  avatar_frame: 10,
  profile_banner: 15,
  profile_background: 25,
}

type CatalogFilter = 'all' | 'shop' | 'pass'

function parseEuroToCents(raw: string): number {
  const normalized = raw.trim().replace(',', '.')
  const val = Number(normalized)
  if (!Number.isFinite(val) || val < 0) return 0
  return Math.round(val * 100)
}

export interface CosmeticCatalogManagerProps {
  mode: 'pass' | 'shop'
  canWrite?: boolean
  onOpenShopCosmetics?: () => void
}

/**
 * Gemeinsame Kosmetik-Verwaltung fuer Paesse (`mode="pass"`) und Shop-Sortiment (`mode="shop"`).
 * Design-Vorlagen, Upload (ohne technisches Slug-Feld), Live-Vorschau und Bearbeiten-Dialog
 * greifen auf denselben Kosmetik-Katalog zu.
 */
export function CosmeticCatalogManager({
  mode,
  canWrite = true,
  onOpenShopCosmetics,
}: CosmeticCatalogManagerProps) {
  const { t, i18n } = useTranslation()
  const locale = i18n.language || 'de-DE'
  const currentUser = useAuthStore((s) => s.user)

  const [items, setItems] = useState<CosmeticItemDto[]>([])
  const [loading, setLoading] = useState(true)
  const [downloadingKind, setDownloadingKind] = useState<CosmeticKind | null>(null)

  const [kind, setKind] = useState<CosmeticKind>('avatar_frame')
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [previewUrl, setPreviewUrl] = useState<string | null>(null)
  const [shopEnabled, setShopEnabled] = useState(mode === 'shop')
  const [priceEuro, setPriceEuro] = useState('2.99')
  const [submitting, setSubmitting] = useState(false)
  const [busyId, setBusyId] = useState<number | null>(null)

  const [filter, setFilter] = useState<CatalogFilter>(mode === 'shop' ? 'all' : 'all')
  const [editingItem, setEditingItem] = useState<CosmeticItemDto | null>(null)
  const [editTitle, setEditTitle] = useState('')
  const [editDescription, setEditDescription] = useState('')
  const [editShopEnabled, setEditShopEnabled] = useState(false)
  const [editPriceEuro, setEditPriceEuro] = useState('2.99')
  const [editActive, setEditActive] = useState(true)
  const [savingEdit, setSavingEdit] = useState(false)

  const loadItems = useCallback(async () => {
    setLoading(true)
    try {
      const rows = await listCosmeticsAdmin()
      setItems(Array.isArray(rows) ? rows : [])
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('cosmetics.admin.loadFailed'))
    } finally {
      setLoading(false)
    }
  }, [t])

  useEffect(() => {
    void loadItems()
  }, [loadItems])

  useEffect(() => {
    if (!file) {
      setPreviewUrl(null)
      return
    }
    const url = URL.createObjectURL(file)
    setPreviewUrl(url)
    return () => {
      URL.revokeObjectURL(url)
    }
  }, [file])

  const kindOptions = useMemo(
    () =>
      COSMETIC_KINDS.map((k) => ({
        value: k,
        label: t(`cosmetics.kinds.${k}`),
      })),
    [t],
  )

  const filteredItems = useMemo(() => {
    if (filter === 'shop') return items.filter((item) => item.shop_enabled)
    if (filter === 'pass') return items.filter((item) => !item.shop_enabled)
    return items
  }, [filter, items])

  const acceptMime =
    kind === 'avatar_frame'
      ? 'image/png,image/webp,image/gif'
      : 'image/png,image/webp,image/gif,image/jpeg'

  const handleSelectFile = (nextFile: File | null) => {
    if (!nextFile) {
      setFile(null)
      return
    }
    const maxMb = MAX_MB_BY_KIND[kind]
    if (nextFile.size > maxMb * 1024 * 1024) {
      toast.error(t('cosmetics.admin.fileTooLarge', { limit: maxMb }))
      return
    }
    setFile(nextFile)
  }

  const handleDownloadTemplate = async (targetKind: CosmeticKind) => {
    setDownloadingKind(targetKind)
    try {
      await downloadCosmeticTemplate(targetKind)
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : t('cosmetics.admin.templateFailed'))
    } finally {
      setDownloadingKind(null)
    }
  }

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!canWrite || !title.trim() || !file) return
    setSubmitting(true)
    try {
      const formData = new FormData()
      formData.append('file', file)
      formData.append('title', title.trim())
      formData.append('kind', kind)
      if (description.trim()) formData.append('description', description.trim())
      const sellInShop = mode === 'shop' ? shopEnabled : false
      formData.append('shop_enabled', sellInShop ? 'true' : 'false')
      formData.append('price_cents', String(sellInShop ? parseEuroToCents(priceEuro) : 0))
      formData.append('currency', 'EUR')
      formData.append('active', 'true')
      await createCosmeticAdmin(formData)
      toast.success(t('cosmetics.admin.created'))
      setTitle('')
      setDescription('')
      setFile(null)
      await loadItems()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('cosmetics.admin.createFailed'))
    } finally {
      setSubmitting(false)
    }
  }

  const openEditDialog = (item: CosmeticItemDto) => {
    setEditingItem(item)
    setEditTitle(item.title)
    setEditDescription(item.description ?? '')
    setEditShopEnabled(item.shop_enabled)
    setEditPriceEuro(((item.price_cents || 299) / 100).toFixed(2))
    setEditActive(item.active)
  }

  const handleSaveEdit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!canWrite || !editingItem || !editTitle.trim()) return
    setSavingEdit(true)
    try {
      const patchPayload: Record<string, unknown> = {
        title: editTitle.trim(),
        description: editDescription.trim() || null,
        active: editActive,
      }
      if (mode === 'shop') {
        patchPayload.shop_enabled = editShopEnabled
        patchPayload.price_cents = editShopEnabled ? parseEuroToCents(editPriceEuro) : editingItem.price_cents
      }
      const updated = await updateCosmeticAdmin(editingItem.id, patchPayload)
      setItems((prev) => prev.map((row) => (row.id === updated.id ? updated : row)))
      toast.success(t('cosmetics.admin.updated'))
      setEditingItem(null)
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('cosmetics.admin.updateFailed'))
    } finally {
      setSavingEdit(false)
    }
  }

  const handleToggleField = async (
    item: CosmeticItemDto,
    field: 'active' | 'shop_enabled',
    value: boolean,
  ) => {
    if (!canWrite) return
    setBusyId(item.id)
    try {
      const updated = await updateCosmeticAdmin(item.id, { [field]: value })
      setItems((prev) => prev.map((row) => (row.id === updated.id ? updated : row)))
      toast.success(t('cosmetics.admin.updated'))
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('cosmetics.admin.updateFailed'))
    } finally {
      setBusyId(null)
    }
  }

  const handleDelete = async (item: CosmeticItemDto) => {
    if (!canWrite) return
    const ok = await confirm({
      title: t('cosmetics.admin.deleteTitle'),
      message: t('cosmetics.admin.deleteConfirm', { title: item.title }),
      danger: true,
    })
    if (!ok) return
    setBusyId(item.id)
    try {
      await deleteCosmeticAdmin(item.id)
      setItems((prev) => prev.filter((row) => row.id !== item.id))
      toast.success(t('cosmetics.admin.deleted'))
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('cosmetics.admin.deleteFailed'))
    } finally {
      setBusyId(null)
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-outline-variant/30 bg-surface-container-low/65 p-4">
        <p className="max-w-3xl text-xs leading-relaxed text-on-surface-variant">
          {mode === 'shop' ? t('cosmetics.admin.shopHint') : t('cosmetics.admin.passHint')}
        </p>
        {mode === 'pass' && onOpenShopCosmetics && (
          <Button
            type="button"
            size="sm"
            variant="secondary"
            onClick={onOpenShopCosmetics}
            className="shrink-0 gap-1.5"
          >
            <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{t('cosmetics.admin.manageInShop')}</span>
          </Button>
        )}
      </div>

      {/* Design-Vorlagen (mit Ampel-Zonen für Menschen & Bild-KI) */}
      <div className="space-y-3 rounded-2xl border border-outline-variant/35 bg-surface-container-low/75 p-4">
        <div>
          <h3 className="font-headline text-sm font-semibold text-on-surface">
            {t('cosmetics.admin.templatesTitle')}
          </h3>
          <p className="mt-0.5 text-xs leading-relaxed text-on-surface-variant">
            {t('cosmetics.admin.templatesHint')}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {COSMETIC_KINDS.map((k) => (
            <Button
              key={k}
              type="button"
              size="sm"
              variant="secondary"
              disabled={downloadingKind === k}
              onClick={() => void handleDownloadTemplate(k)}
              className="gap-1.5"
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{t(`cosmetics.admin.templateButton.${k}`)}</span>
            </Button>
          ))}
        </div>
      </div>

      {/* Upload-Formular (ohne technisches Slug-Feld) */}
      {canWrite && (
        <form
          onSubmit={(e) => void handleCreate(e)}
          className="space-y-4 rounded-2xl border border-outline-variant/35 bg-surface-container-low/75 p-4"
        >
          <div className="flex items-center gap-2">
            <Upload className="h-4 w-4 text-primary" aria-hidden="true" />
            <h3 className="font-headline text-sm font-semibold text-on-surface">
              {t('cosmetics.admin.createTitle')}
            </h3>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <span className="block text-sm font-medium text-on-surface">
                {t('cosmetics.admin.fields.kind')}
              </span>
              <Dropdown
                value={kind}
                onChange={(val) => {
                  setKind(val as CosmeticKind)
                  setFile(null)
                }}
                options={kindOptions}
                aria-label={t('cosmetics.admin.fields.kind')}
              />
              <p className="text-xs leading-relaxed text-on-surface-variant">
                {t(`cosmetics.specs.${kind}`)}
              </p>
            </div>

            <Input
              label={t('cosmetics.admin.fields.title')}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              maxLength={160}
              required
            />

            <Input
              label={t('cosmetics.admin.fields.description')}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              maxLength={500}
            />

            {mode === 'shop' && (
              <div className="flex flex-wrap items-end gap-3">
                <label className="flex items-center gap-2.5 rounded-xl border border-outline-variant/30 bg-surface-container px-3 py-2">
                  <Switch
                    checked={shopEnabled}
                    onCheckedChange={setShopEnabled}
                    aria-label={t('cosmetics.admin.fields.shopEnabled')}
                  />
                  <span className="text-xs font-medium text-on-surface">
                    {t('cosmetics.admin.fields.shopEnabled')}
                  </span>
                </label>

                {shopEnabled && (
                  <div className="w-32">
                    <Input
                      label={t('cosmetics.admin.fields.priceEuro')}
                      type="text"
                      inputMode="decimal"
                      value={priceEuro}
                      onChange={(e) => setPriceEuro(e.target.value)}
                    />
                  </div>
                )}
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-4 border-t border-outline-variant/25 pt-4">
            <div className="flex flex-wrap items-center gap-4">
              <FileButton
                accept={acceptMime}
                onFile={handleSelectFile}
                variant="secondary"
                size="sm"
              >
                <Plus className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                <span>{t('cosmetics.admin.fields.chooseFile')}</span>
              </FileButton>

              {previewUrl && (
                <div className="flex items-center gap-3">
                  <CosmeticPreview
                    kind={kind}
                    assetUrl={previewUrl}
                    avatarUrl={currentUser?.avatar_url}
                    avatarName={currentUser?.username}
                    label={title || file?.name || ''}
                    size="lg"
                  />
                  {file && (
                    <span className="text-xs text-on-surface-variant">{file.name}</span>
                  )}
                </div>
              )}
            </div>

            <Button
              type="submit"
              variant="primary"
              size="sm"
              disabled={submitting || !title.trim() || !file}
            >
              {submitting ? t('common.loading') : t('cosmetics.admin.createSubmit')}
            </Button>
          </div>
        </form>
      )}

      {/* Katalogliste */}
      {mode === 'shop' && items.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          {(['all', 'shop', 'pass'] as const).map((key) => (
            <button
              key={key}
              type="button"
              aria-pressed={filter === key}
              onClick={() => setFilter(key)}
              className={`inline-flex min-h-8 items-center rounded-full border px-3 py-1 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary ${
                filter === key
                  ? 'border-primary bg-primary/15 text-on-surface'
                  : 'border-outline-variant/40 bg-surface-container-low text-on-surface-variant hover:text-on-surface'
              }`}
            >
              {t(`cosmetics.admin.filters.${key}`)}
            </button>
          ))}
        </div>
      )}

      {loading ? (
        <div className="flex items-center justify-center py-8" role="status">
          <Spinner size="md" className="text-primary" />
          <span className="sr-only">{t('common.loading')}</span>
        </div>
      ) : filteredItems.length === 0 ? (
        <Zustandsflaeche
          art="leer"
          titel={t('cosmetics.admin.emptyTitle')}
          text={t('cosmetics.admin.emptyText')}
        />
      ) : (
        <div className="space-y-2.5">
          {filteredItems.map((item) => {
            const busy = busyId === item.id
            return (
              <div
                key={item.id}
                className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-outline-variant/30 bg-surface-container-low/75 p-4"
              >
                <div className="flex min-w-0 items-center gap-3.5">
                  <div className={!item.active ? 'opacity-55' : undefined}>
                    <CosmeticPreview
                      kind={item.kind}
                      assetUrl={item.asset_url}
                      avatarUrl={currentUser?.avatar_url}
                      avatarName={currentUser?.username}
                      label={item.title}
                      size="sm"
                    />
                  </div>
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="truncate text-sm font-semibold text-on-surface">
                        {item.title}
                      </span>
                      <Badge variant="default">
                        <Sparkles className="mr-1 h-3 w-3" aria-hidden="true" />
                        {t(`cosmetics.kinds.${item.kind}`)}
                      </Badge>
                      {item.is_animated && (
                        <Badge variant="info">{t('cosmetics.badges.animated')}</Badge>
                      )}
                      {!item.active && (
                        <Badge variant="warning">{t('cosmetics.badges.inactive')}</Badge>
                      )}
                      {item.shop_enabled ? (
                        <Badge variant="success">
                          <ShoppingBag className="mr-1 h-3 w-3" aria-hidden="true" />
                          {t('cosmetics.badges.inShop', {
                            price: formatPassCurrency(item.price_cents, item.currency, locale),
                          })}
                        </Badge>
                      ) : (
                        <Badge variant="default">{t('cosmetics.badges.passOnly')}</Badge>
                      )}
                    </div>
                    <p className="text-xs text-on-surface-variant">
                      {item.width} × {item.height} px
                      {item.description ? ` · ${item.description}` : ''}
                    </p>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-3">
                  {canWrite && mode === 'shop' && (
                    <label className="flex items-center gap-2 text-xs text-on-surface-variant">
                      <span>{t('cosmetics.admin.fields.shopToggle')}</span>
                      <Switch
                        checked={item.shop_enabled}
                        disabled={busy}
                        onCheckedChange={(checked) =>
                          void handleToggleField(item, 'shop_enabled', checked)
                        }
                        aria-label={`${t('cosmetics.admin.fields.shopToggle')}: ${item.title}`}
                      />
                    </label>
                  )}

                  {canWrite && (
                    <label className="flex items-center gap-2 text-xs text-on-surface-variant">
                      <span>{t('cosmetics.admin.fields.activeToggle')}</span>
                      <Switch
                        checked={item.active}
                        disabled={busy}
                        onCheckedChange={(checked) => void handleToggleField(item, 'active', checked)}
                        aria-label={`${t('cosmetics.admin.fields.activeToggle')}: ${item.title}`}
                      />
                    </label>
                  )}

                  {canWrite && (
                    <Button
                      type="button"
                      size="icon"
                      variant="ghost"
                      disabled={busy}
                      aria-label={`${t('cosmetics.admin.editAction')}: ${item.title}`}
                      onClick={() => openEditDialog(item)}
                    >
                      <Pencil className="h-4 w-4" aria-hidden="true" />
                    </Button>
                  )}

                  {canWrite && (
                    <Button
                      type="button"
                      size="icon"
                      variant="ghost"
                      disabled={busy}
                      aria-label={`${t('cosmetics.admin.deleteTitle')}: ${item.title}`}
                      onClick={() => void handleDelete(item)}
                    >
                      <Trash2 className="h-4 w-4 text-status-destructive" aria-hidden="true" />
                    </Button>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      )}

      {/* Bearbeiten-Dialog für Titel, Beschreibung, Preis & Status */}
      <Dialog open={editingItem !== null} onOpenChange={(next) => { if (!next) setEditingItem(null) }}>
        <DialogContent className="max-w-md" aria-labelledby="cosmetic-edit-title">
          <DialogHeader>
            <DialogTitle id="cosmetic-edit-title">
              {t('cosmetics.admin.editTitle')}
            </DialogTitle>
          </DialogHeader>
          <form onSubmit={(e) => void handleSaveEdit(e)} className="space-y-4 p-6">
            {editingItem && (
              <div className="flex items-center gap-3 rounded-xl border border-outline-variant/25 bg-surface-container-low/60 p-3">
                <CosmeticPreview
                  kind={editingItem.kind}
                  assetUrl={editingItem.asset_url}
                  avatarUrl={currentUser?.avatar_url}
                  avatarName={currentUser?.username}
                  label={editTitle || editingItem.title}
                  size="md"
                />
                <div className="text-xs text-on-surface-variant">
                  <p className="font-semibold text-on-surface">
                    {t(`cosmetics.kinds.${editingItem.kind}`)}
                  </p>
                  <p>
                    {editingItem.width} × {editingItem.height} px
                  </p>
                </div>
              </div>
            )}

            <Input
              label={t('cosmetics.admin.fields.title')}
              value={editTitle}
              onChange={(e) => setEditTitle(e.target.value)}
              maxLength={160}
              required
            />

            <Input
              label={t('cosmetics.admin.fields.description')}
              value={editDescription}
              onChange={(e) => setEditDescription(e.target.value)}
              maxLength={500}
            />

            {mode === 'shop' && (
              <div className="space-y-3 rounded-xl border border-outline-variant/30 bg-surface-container-low/60 p-3">
                <label className="flex items-center justify-between gap-3">
                  <span className="text-sm font-medium text-on-surface">
                    {t('cosmetics.admin.fields.shopEnabled')}
                  </span>
                  <Switch
                    checked={editShopEnabled}
                    onCheckedChange={setEditShopEnabled}
                    aria-label={t('cosmetics.admin.fields.shopEnabled')}
                  />
                </label>
                {editShopEnabled && (
                  <Input
                    label={t('cosmetics.admin.fields.priceEuro')}
                    type="text"
                    inputMode="decimal"
                    value={editPriceEuro}
                    onChange={(e) => setEditPriceEuro(e.target.value)}
                  />
                )}
              </div>
            )}

            <label className="flex items-center justify-between gap-3 rounded-xl border border-outline-variant/30 bg-surface-container-low/60 p-3">
              <span className="text-sm font-medium text-on-surface">
                {t('cosmetics.admin.fields.activeToggle')}
              </span>
              <Switch
                checked={editActive}
                onCheckedChange={setEditActive}
                aria-label={t('cosmetics.admin.fields.activeToggle')}
              />
            </label>

            <DialogFooter>
              <Button
                type="button"
                variant="secondary"
                onClick={() => setEditingItem(null)}
                disabled={savingEdit}
              >
                {t('common.cancel')}
              </Button>
              <Button type="submit" variant="primary" disabled={savingEdit || !editTitle.trim()}>
                {t('common.save')}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  )
}

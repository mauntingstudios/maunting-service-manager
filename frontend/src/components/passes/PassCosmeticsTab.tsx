import { useCallback, useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Download, Plus, ShoppingBag, Sparkles, Trash2, Upload } from 'lucide-react'
import {
  Badge,
  Button,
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

function parseEuroToCents(raw: string): number {
  const normalized = raw.trim().replace(',', '.')
  const val = Number(normalized)
  if (!Number.isFinite(val) || val < 0) return 0
  return Math.round(val * 100)
}

export function PassCosmeticsTab() {
  const { t, i18n } = useTranslation()
  const locale = i18n.language || 'de-DE'
  const currentUser = useAuthStore((s) => s.user)

  const [items, setItems] = useState<CosmeticItemDto[]>([])
  const [loading, setLoading] = useState(true)
  const [downloadingKind, setDownloadingKind] = useState<CosmeticKind | null>(null)

  const [kind, setKind] = useState<CosmeticKind>('avatar_frame')
  const [title, setTitle] = useState('')
  const [slug, setSlug] = useState('')
  const [description, setDescription] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [previewUrl, setPreviewUrl] = useState<string | null>(null)
  const [shopEnabled, setShopEnabled] = useState(false)
  const [priceEuro, setPriceEuro] = useState('2.99')
  const [submitting, setSubmitting] = useState(false)
  const [busyId, setBusyId] = useState<number | null>(null)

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

  const acceptMime =
    kind === 'avatar_frame'
      ? 'image/png,image/webp,image/gif'
      : 'image/png,image/webp,image/gif,image/jpeg'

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
    if (!title.trim() || !file) return
    setSubmitting(true)
    try {
      const formData = new FormData()
      formData.append('file', file)
      formData.append('title', title.trim())
      formData.append('kind', kind)
      if (slug.trim()) formData.append('slug', slug.trim())
      if (description.trim()) formData.append('description', description.trim())
      formData.append('shop_enabled', shopEnabled ? 'true' : 'false')
      formData.append('price_cents', String(shopEnabled ? parseEuroToCents(priceEuro) : 0))
      formData.append('currency', 'EUR')
      formData.append('active', 'true')
      await createCosmeticAdmin(formData)
      toast.success(t('cosmetics.admin.created'))
      setTitle('')
      setSlug('')
      setDescription('')
      setFile(null)
      await loadItems()
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('cosmetics.admin.createFailed'))
    } finally {
      setSubmitting(false)
    }
  }

  const handleToggleField = async (
    item: CosmeticItemDto,
    field: 'active' | 'shop_enabled',
    value: boolean,
  ) => {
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
    const ok = await confirm({
      title: t('cosmetics.admin.deleteTitle'),
      message: t('cosmetics.admin.deleteConfirm', { title: item.title }),
      danger: true,
    })
    if (!ok) return
    setBusyId(item.id)
    try {
      await deleteCosmeticAdmin(item.id)
      toast.success(t('cosmetics.admin.deleted'))
      setItems((prev) => prev.filter((row) => row.id !== item.id))
    } catch (err: unknown) {
      toast.error(err instanceof SanitizedApiError ? err.message : t('cosmetics.admin.deleteFailed'))
    } finally {
      setBusyId(null)
    }
  }

  return (
    <div className="space-y-6">
      {/* 1:1-Vorlagen */}
      <div className="rounded-2xl border border-outline-variant/30 bg-surface-container-low/75 p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h4 className="font-headline text-sm font-semibold text-on-surface">
              {t('cosmetics.admin.templatesTitle')}
            </h4>
            <p className="text-xs text-on-surface-variant">{t('cosmetics.admin.templatesHint')}</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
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
      </div>

      {/* Upload-Formular */}
      <form
        onSubmit={(e) => void handleCreate(e)}
        className="rounded-2xl border border-outline-variant/30 bg-surface-container-low/75 p-5 space-y-4"
      >
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-primary" aria-hidden="true" />
          <h4 className="font-headline text-sm font-semibold text-on-surface">
            {t('cosmetics.admin.createTitle')}
          </h4>
        </div>

        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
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
            <p className="text-xs text-on-surface-variant">{t(`cosmetics.specs.${kind}`)}</p>
          </div>

          <Input
            label={t('cosmetics.admin.fields.title')}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            maxLength={160}
            required
          />

          <Input
            label={t('cosmetics.admin.fields.slug')}
            placeholder={t('cosmetics.admin.fields.slugPlaceholder')}
            value={slug}
            onChange={(e) => setSlug(e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, ''))}
            maxLength={80}
          />
        </div>

        <div className="grid gap-4 sm:grid-cols-2">
          <Input
            label={t('cosmetics.admin.fields.description')}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            maxLength={500}
          />

          <div className="grid gap-3 sm:grid-cols-2 items-end">
            <div className="flex items-center justify-between gap-3 rounded-xl border border-outline-variant/30 bg-surface-container px-3.5 py-2.5">
              <span
                id="cosmetic-shop-enabled-label"
                className="text-sm font-medium text-on-surface"
              >
                {t('cosmetics.admin.fields.shopEnabled')}
              </span>
              <Switch
                aria-labelledby="cosmetic-shop-enabled-label"
                checked={shopEnabled}
                onCheckedChange={setShopEnabled}
              />
            </div>

            {shopEnabled && (
              <Input
                label={t('cosmetics.admin.fields.priceEuro')}
                value={priceEuro}
                onChange={(e) => setPriceEuro(e.target.value)}
                inputMode="decimal"
              />
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-4 border-t border-outline-variant/25 pt-4">
          <div className="flex flex-wrap items-center gap-4">
            <FileButton
              variant="secondary"
              size="sm"
              accept={acceptMime}
              onFile={(picked) => setFile(picked ?? null)}
              className="gap-1.5"
            >
              <Upload className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
              <span>{t('cosmetics.admin.fields.chooseFile')}</span>
            </FileButton>
            {file && <span className="text-xs text-on-surface-variant">{file.name}</span>}
            {previewUrl && (
              <CosmeticPreview
                kind={kind}
                assetUrl={previewUrl}
                label={title || file?.name || ''}
                avatarUrl={currentUser?.avatar_url}
                avatarName={currentUser?.username}
                size="sm"
              />
            )}
          </div>

          <Button
            type="submit"
            variant="primary"
            size="sm"
            disabled={submitting || !title.trim() || !file}
            className="gap-1.5"
          >
            <Plus className="h-4 w-4" aria-hidden="true" />
            <span>{t('cosmetics.admin.createSubmit')}</span>
          </Button>
        </div>
      </form>

      {/* Katalog-Liste */}
      {loading ? (
        <div className="flex justify-center py-8">
          <Spinner size="md" className="text-primary" />
        </div>
      ) : items.length === 0 ? (
        <Zustandsflaeche
          art="leer"
          titel={t('cosmetics.admin.emptyTitle')}
          text={t('cosmetics.admin.emptyText')}
        />
      ) : (
        <div className="space-y-2.5">
          {items.map((item) => (
            <div
              key={item.id}
              data-testid={`cosmetic-admin-row-${item.id}`}
              className="flex flex-col gap-4 rounded-2xl border border-outline-variant/30 bg-surface-container-low/80 p-4 sm:flex-row sm:items-center sm:justify-between"
            >
              <div className="flex min-w-0 items-center gap-4">
                <CosmeticPreview
                  kind={item.kind}
                  assetUrl={item.active ? item.asset_url : null}
                  label={item.title}
                  avatarUrl={currentUser?.avatar_url}
                  avatarName={currentUser?.username}
                  size="sm"
                />
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="truncate font-headline text-sm font-semibold text-on-surface">
                      {item.title}
                    </span>
                    <Badge variant="default">{t(`cosmetics.kinds.${item.kind}`)}</Badge>
                    {item.is_animated && (
                      <Badge variant="info">{t('cosmetics.badges.animated')}</Badge>
                    )}
                    {item.shop_enabled && (
                      <Badge variant="success">
                        <ShoppingBag className="mr-1 h-3 w-3" aria-hidden="true" />
                        {formatPassCurrency(item.price_cents, item.currency, locale)}
                      </Badge>
                    )}
                    {!item.active && (
                      <Badge variant="warning">{t('cosmetics.badges.inactive')}</Badge>
                    )}
                  </div>
                  <p className="text-xs text-on-surface-variant font-mono">
                    {item.slug} · {item.width}×{item.height} px
                  </p>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-3 shrink-0">
                <div className="flex items-center gap-2">
                  <span className="text-xs text-on-surface-variant">
                    {t('cosmetics.admin.fields.shopToggle')}
                  </span>
                  <Switch
                    checked={item.shop_enabled}
                    disabled={busyId === item.id}
                    aria-label={`${t('cosmetics.admin.fields.shopToggle')}: ${item.title}`}
                    onCheckedChange={(checked) =>
                      void handleToggleField(item, 'shop_enabled', checked)
                    }
                  />
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-xs text-on-surface-variant">
                    {t('cosmetics.admin.fields.activeToggle')}
                  </span>
                  <Switch
                    checked={item.active}
                    disabled={busyId === item.id}
                    aria-label={`${t('cosmetics.admin.fields.activeToggle')}: ${item.title}`}
                    onCheckedChange={(checked) => void handleToggleField(item, 'active', checked)}
                  />
                </div>
                <Button
                  type="button"
                  size="icon"
                  variant="ghost"
                  disabled={busyId === item.id}
                  aria-label={`${t('common.delete')}: ${item.title}`}
                  onClick={() => void handleDelete(item)}
                >
                  <Trash2 className="h-4 w-4 text-status-destructive" aria-hidden="true" />
                </Button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { Download, Sparkles, Upload } from 'lucide-react'
import { Button, FileButton, Input } from '@maunting/ui'
import {
  downloadCosmeticTemplate,
  uploadMyCustomCosmetic,
  type CosmeticKind,
  type CosmeticRightsDto,
} from '@/api/cosmetics'
import { SanitizedApiError } from '@/api/client'
import { getPassBrandName } from '@/stores/passSummaryStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { toast } from '@/stores/toastStore'

export interface CustomCosmeticUploadSectionProps {
  kind: CosmeticKind
  rights?: CosmeticRightsDto | null
  onUploaded: () => Promise<void> | void
  onNavigateAway?: () => void
}

export function CustomCosmeticUploadSection({
  kind,
  rights,
  onUploaded,
  onNavigateAway,
}: CustomCosmeticUploadSectionProps) {
  const { t } = useTranslation()
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const defaultPassName = usePublicSettingsStore((s) => s.default_pass_name)
  const customName = usePublicSettingsStore((s) => s.branding?.custom_name)
  const brandName = defaultPassName || getPassBrandName(customName)

  const [title, setTitle] = useState('')
  const [uploading, setUploading] = useState(false)
  const [downloading, setDownloading] = useState(false)

  const handleDownloadTemplate = async () => {
    setDownloading(true)
    try {
      await downloadCosmeticTemplate(kind)
    } catch {
      toast.error(t('profile.appearance.templateDownloadFailed'))
    } finally {
      setDownloading(false)
    }
  }

  const handleUploadFile = async (file: File | null) => {
    if (!file || uploading) return
    const fallbackTitle = file.name.replace(/\.[^.]+$/, '').slice(0, 80) || t('profile.appearance.customDefaultTitle')
    const finalTitle = title.trim() || fallbackTitle
    const formData = new FormData()
    formData.append('file', file)
    formData.append('title', finalTitle)
    formData.append('kind', kind)
    setUploading(true)
    try {
      await uploadMyCustomCosmetic(formData)
      setTitle('')
      toast.success(t('profile.appearance.customUploaded'))
      await onUploaded()
    } catch (err: unknown) {
      toast.error(
        err instanceof SanitizedApiError ? err.message : t('profile.appearance.customUploadFailed'),
      )
    } finally {
      setUploading(false)
    }
  }

  const maxCustom = rights?.max_custom_cosmetics
  const unlimitedUploads = maxCustom === null
  const zeroQuota = maxCustom === 0
  const canUpload = Boolean(rights?.can_upload_custom_cosmetics) && !zeroQuota
  const limitReached =
    !unlimitedUploads &&
    (zeroQuota || (rights?.custom_count ?? 0) >= (maxCustom ?? 0))

  return (
    <div className="space-y-3 rounded-2xl border border-outline-variant/30 bg-surface-container-low/70 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-primary" aria-hidden="true" />
          <h3 className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
            {t('profile.appearance.customUploadHeading')}
          </h3>
        </div>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          disabled={downloading}
          className="gap-1.5"
          onClick={() => void handleDownloadTemplate()}
        >
          <Download className="h-3.5 w-3.5" aria-hidden="true" />
          <span>{t('profile.appearance.downloadTemplate')}</span>
        </Button>
      </div>

      {canUpload ? (
        <div className="space-y-2.5">
          <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
            <div className="flex-1">
              <Input
                label={t('profile.appearance.customTitleLabel')}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder={t('profile.appearance.customTitlePlaceholder')}
                maxLength={120}
              />
            </div>
            <FileButton
              variant="secondary"
              size="sm"
              accept="image/png,image/webp,image/gif,image/jpeg"
              disabled={uploading || limitReached}
              onFile={(file) => void handleUploadFile(file)}
              className="gap-1.5 shrink-0"
            >
              <Upload className="h-4 w-4 text-primary" aria-hidden="true" />
              <span>
                {uploading
                  ? t('common.saving')
                  : t('profile.appearance.customUploadButton')}
              </span>
            </FileButton>
          </div>
          <p className="text-xs text-on-surface-variant">
            {limitReached
              ? t('profile.appearance.customLimitReached', {
                  count: rights?.custom_count ?? 0,
                  max: maxCustom ?? 0,
                })
              : t('profile.appearance.customUploadHint', {
                  count: rights?.custom_count ?? 0,
                  max: unlimitedUploads ? t('passes.unlimited') : (maxCustom ?? 0),
                })}
          </p>
        </div>
      ) : (
        <p className="text-xs text-on-surface-variant">
          {t('profile.appearance.customUploadLocked', { brand: brandName })}{' '}
          {passesEnabled && (
            <Link
              to="/passes"
              onClick={onNavigateAway}
              className="font-medium text-primary hover:underline"
            >
              {brandName}
            </Link>
          )}
        </p>
      )}
    </div>
  )
}

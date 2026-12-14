import { Camera, Check, Sparkles, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import {
  Button,
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  FileButton,
} from '@maunting/ui'

import type { CosmeticRightsDto, UserCosmeticEntryDto } from '@/api/cosmetics'
import { Avatar } from '@/components/app/Avatar'
import { CustomCosmeticUploadSection } from '@/components/cosmetics/CustomCosmeticUploadSection'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import type { User } from '@/types'

export interface AvatarFrameDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  user: User | null
  frames: UserCosmeticEntryDto[]
  equippedFrameId?: number | null
  rights?: CosmeticRightsDto | null
  uploadingAvatar: boolean
  savingFrame: boolean
  onUploadAvatar: (file?: File | null) => void
  onDeleteAvatar: () => void
  onSelectFrame: (cosmeticId: string) => void
  onDeleteCustom?: (cosmeticId: number) => void
  onRefreshCosmetics?: () => Promise<void> | void
}

/**
 * Gemeinsamer Dialog fuer Profilbild und Avatar-Rahmen.
 * Zeigt alle freigeschalteten Rahmen direkt als Live-Vorschau um das eigene Foto.
 */
export function AvatarFrameDialog({
  open,
  onOpenChange,
  user,
  frames,
  equippedFrameId,
  rights,
  uploadingAvatar,
  savingFrame,
  onUploadAvatar,
  onDeleteAvatar,
  onSelectFrame,
  onDeleteCustom,
  onRefreshCosmetics,
}: AvatarFrameDialogProps) {
  const { t } = useTranslation()
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const shopEnabled = usePublicSettingsStore((s) => s.shop_enabled)

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{t('profile.appearance.avatarDialogTitle')}</DialogTitle>
        </DialogHeader>

        <div className="space-y-6 p-6 overflow-y-auto max-h-[75vh]">
          <div className="flex flex-col sm:flex-row items-start sm:items-center gap-5 rounded-2xl border border-outline-variant/30 bg-surface-container p-4">
            <Avatar
              src={user?.avatar_url}
              frameSrc={user?.avatar_frame_url}
              name={user?.username}
              size="2xl"
              className="shrink-0"
            />
            <div className="min-w-0 flex-1 space-y-2.5">
              <div className="flex flex-wrap items-center gap-2">
                <FileButton
                  variant="secondary"
                  size="sm"
                  accept="image/png,image/jpeg,image/webp,image/gif"
                  disabled={uploadingAvatar}
                  onFile={(file) => onUploadAvatar(file)}
                  className="gap-1.5"
                >
                  <Camera className="h-4 w-4 text-primary" aria-hidden="true" />
                  <span>{user?.avatar_url ? t('profile.changeAvatar') : t('profile.uploadAvatar')}</span>
                </FileButton>
                {user?.avatar_url && (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    disabled={uploadingAvatar}
                    onClick={onDeleteAvatar}
                    className="gap-1.5 text-status-destructive hover:bg-status-destructive/10"
                  >
                    <Trash2 className="h-4 w-4" aria-hidden="true" />
                    <span>{t('common.remove')}</span>
                  </Button>
                )}
              </div>
              <p className="text-xs text-on-surface-variant">{t('profile.avatarHint')}</p>
            </div>
          </div>

          <div className="space-y-3">
            <div className="flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-primary" aria-hidden="true" />
              <h2 className="font-label-md text-label-md uppercase tracking-wider text-on-surface-variant">
                {t('profile.appearance.frame')}
              </h2>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
              <button
                type="button"
                disabled={savingFrame}
                aria-pressed={!equippedFrameId}
                onClick={() => onSelectFrame('')}
                className={`group relative flex flex-col items-center gap-2.5 rounded-2xl border p-3 text-center transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary ${
                  !equippedFrameId
                    ? 'border-primary bg-primary/10 text-on-surface'
                    : 'border-outline-variant/35 bg-surface-container-low/80 text-on-surface-variant hover:border-primary/40 hover:text-on-surface'
                }`}
              >
                <Avatar src={user?.avatar_url} name={user?.username} size="lg" />
                <span className="text-xs font-medium line-clamp-1">{t('profile.appearance.none')}</span>
                {!equippedFrameId && (
                  <span
                    aria-hidden="true"
                    className="absolute right-2.5 top-2.5 flex h-5 w-5 items-center justify-center rounded-full bg-primary text-on-primary"
                  >
                    <Check className="h-3 w-3" />
                  </span>
                )}
              </button>

              {frames.map((item) => {
                const active = equippedFrameId === item.cosmetic_id
                return (
                  <div key={item.id} className="relative">
                    <button
                      type="button"
                      disabled={savingFrame}
                      aria-pressed={active}
                      onClick={() => onSelectFrame(String(item.cosmetic_id))}
                      className={`group relative flex w-full flex-col items-center gap-2.5 rounded-2xl border p-3 text-center transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary ${
                        active
                          ? 'border-primary bg-primary/10 text-on-surface'
                          : 'border-outline-variant/35 bg-surface-container-low/80 text-on-surface-variant hover:border-primary/40 hover:text-on-surface'
                      }`}
                    >
                      <Avatar
                        src={user?.avatar_url}
                        frameSrc={item.asset_url}
                        name={user?.username}
                        size="lg"
                      />
                      <span className="text-xs font-medium line-clamp-1">{item.title}</span>
                      {active && (
                        <span
                          aria-hidden="true"
                          className="absolute right-2.5 top-2.5 flex h-5 w-5 items-center justify-center rounded-full bg-primary text-on-primary"
                        >
                          <Check className="h-3 w-3" />
                        </span>
                      )}
                    </button>
                    {item.is_custom && onDeleteCustom && (
                      <button
                        type="button"
                        aria-label={t('common.delete')}
                        onClick={() => onDeleteCustom(item.cosmetic_id)}
                        className="absolute left-2 top-2 grid h-6 w-6 place-items-center rounded-full bg-surface-container-high/90 text-status-destructive hover:bg-status-destructive/15"
                      >
                        <Trash2 className="h-3 w-3" aria-hidden="true" />
                      </button>
                    )}
                  </div>
                )
              })}
            </div>

            {frames.length === 0 && (
              <p className="rounded-xl border border-outline-variant/25 bg-surface-container px-3 py-2.5 text-xs text-on-surface-variant">
                {t('profile.appearance.emptyFrames')}{' '}
                {passesEnabled && (
                  <Link
                    to="/passes"
                    onClick={() => onOpenChange(false)}
                    className="font-medium text-primary hover:underline"
                  >
                    {t('nav.passes')}
                  </Link>
                )}
                {passesEnabled && shopEnabled ? ' · ' : null}
                {shopEnabled && (
                  <Link
                    to="/shop"
                    onClick={() => onOpenChange(false)}
                    className="font-medium text-primary hover:underline"
                  >
                    {t('shop.kopf.shopLink')}
                  </Link>
                )}
              </p>
            )}

            {onRefreshCosmetics && (
              <CustomCosmeticUploadSection
                kind="avatar_frame"
                rights={rights}
                onUploaded={onRefreshCosmetics}
                onNavigateAway={() => onOpenChange(false)}
              />
            )}
          </div>
        </div>

        <DialogFooter>
          <Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>
            {t('common.close')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

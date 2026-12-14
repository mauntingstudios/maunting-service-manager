import { useState } from 'react'
import { Check, ImageOff, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import {
  Button,
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  TabBar,
} from '@maunting/ui'

import type {
  CosmeticEquippedState,
  CosmeticKind,
  CosmeticRightsDto,
  UserCosmeticEntryDto,
} from '@/api/cosmetics'
import { CosmeticPreview } from '@/components/cosmetics/CosmeticPreview'
import { CustomCosmeticUploadSection } from '@/components/cosmetics/CustomCosmeticUploadSection'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'

export interface ProfileAppearanceDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  initialKind?: 'profile_banner' | 'profile_background'
  items: UserCosmeticEntryDto[]
  equipped: CosmeticEquippedState
  rights?: CosmeticRightsDto | null
  savingKind: CosmeticKind | null
  onSelect: (kind: 'profile_banner' | 'profile_background', cosmeticId: string) => void
  onDeleteCustom?: (cosmeticId: number) => void
  onRefreshCosmetics?: () => Promise<void> | void
}

/**
 * Visuelle Galerie fuer Profil-Banner und Seitenhintergrund ohne Text-Dropdowns.
 */
export function ProfileAppearanceDialog({
  open,
  onOpenChange,
  initialKind = 'profile_banner',
  items,
  equipped,
  rights,
  savingKind,
  onSelect,
  onDeleteCustom,
  onRefreshCosmetics,
}: ProfileAppearanceDialogProps) {
  const { t } = useTranslation()
  const [activeKind, setActiveKind] = useState<'profile_banner' | 'profile_background'>(initialKind)
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const shopEnabled = usePublicSettingsStore((s) => s.shop_enabled)

  const slotItems = items.filter((item) => item.kind === activeKind)
  const equippedId =
    activeKind === 'profile_banner' ? equipped.banner_id : equipped.background_id

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{t('profile.appearance.title')}</DialogTitle>
        </DialogHeader>

        <div className="space-y-5 p-6 overflow-y-auto max-h-[75vh]">
          <TabBar
            tabs={[
              { id: 'profile_banner', label: t('profile.appearance.banner') },
              { id: 'profile_background', label: t('profile.appearance.background') },
            ]}
            active={activeKind}
            onChange={(id) => setActiveKind(id as 'profile_banner' | 'profile_background')}
            ariaLabel={t('profile.appearance.title')}
          />

          <p className="text-xs text-on-surface-variant">
            {activeKind === 'profile_banner'
              ? t('profile.appearance.bannerHint')
              : t('profile.appearance.backgroundHint')}
          </p>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <button
              type="button"
              disabled={savingKind === activeKind}
              aria-pressed={!equippedId}
              onClick={() => onSelect(activeKind, '')}
              className={`relative flex flex-col gap-2.5 rounded-2xl border p-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary ${
                !equippedId
                  ? 'border-primary bg-primary/10 text-on-surface'
                  : 'border-outline-variant/35 bg-surface-container-low/80 text-on-surface-variant hover:border-primary/40 hover:text-on-surface'
              }`}
            >
              <div
                className={`flex w-full items-center justify-center rounded-xl border border-dashed border-outline-variant/50 bg-surface-container ${
                  activeKind === 'profile_banner' ? 'aspect-[15/4]' : 'aspect-video'
                }`}
              >
                <ImageOff className="h-5 w-5 text-on-surface-variant" aria-hidden="true" />
              </div>
              <span className="text-xs font-medium">{t('profile.appearance.none')}</span>
              {!equippedId && (
                <span
                  aria-hidden="true"
                  className="absolute right-2.5 top-2.5 flex h-5 w-5 items-center justify-center rounded-full bg-primary text-on-primary"
                >
                  <Check className="h-3 w-3" />
                </span>
              )}
            </button>

            {slotItems.map((item) => {
              const active = equippedId === item.cosmetic_id
              return (
                <div key={item.id} className="relative">
                  <button
                    type="button"
                    disabled={savingKind === activeKind}
                    aria-pressed={active}
                    onClick={() => onSelect(activeKind, String(item.cosmetic_id))}
                    className={`relative flex w-full flex-col gap-2.5 rounded-2xl border p-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary ${
                      active
                        ? 'border-primary bg-primary/10 text-on-surface'
                        : 'border-outline-variant/35 bg-surface-container-low/80 text-on-surface-variant hover:border-primary/40 hover:text-on-surface'
                    }`}
                  >
                    <CosmeticPreview
                      kind={activeKind}
                      assetUrl={item.asset_url}
                      label={item.title}
                      size="md"
                      className="!w-full"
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
                      className="absolute left-4 top-4 grid h-6 w-6 place-items-center rounded-full bg-surface-container-high/90 text-status-destructive hover:bg-status-destructive/15"
                    >
                      <Trash2 className="h-3 w-3" aria-hidden="true" />
                    </button>
                  )}
                </div>
              )
            })}
          </div>

          {slotItems.length === 0 && (
            <p className="rounded-xl border border-outline-variant/25 bg-surface-container px-3 py-2.5 text-xs text-on-surface-variant">
              {t('profile.appearance.emptySlot')}{' '}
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
              kind={activeKind}
              rights={rights}
              onUploaded={onRefreshCosmetics}
              onNavigateAway={() => onOpenChange(false)}
            />
          )}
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

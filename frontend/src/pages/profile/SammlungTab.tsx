import { useCallback, useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { Award, Check, Sparkles, Trash2 } from 'lucide-react'
import { Badge, Button, Card, Spinner, TabBar, Zustandsflaeche } from '@maunting/ui'

import {
  cosmeticSlotKey,
  deleteMyCustomCosmetic,
  equipMyCosmetics,
  equippedCosmeticUrlsPatch,
  getMyCosmetics,
  type CosmeticEquippedState,
  type CosmeticKind,
  type CosmeticRightsDto,
  type UserCosmeticEntryDto,
} from '@/api/cosmetics'
import { SanitizedApiError } from '@/api/client'
import { Avatar } from '@/components/app/Avatar'
import { CosmeticPreview } from '@/components/cosmetics/CosmeticPreview'
import { CustomCosmeticUploadSection } from '@/components/cosmetics/CustomCosmeticUploadSection'
import { useAuthStore } from '@/stores/authStore'
import { getPassBrandName } from '@/stores/passSummaryStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { toast } from '@/stores/toastStore'

export function SammlungTab() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { user, updateUser } = useAuthStore()
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)
  const defaultPassName = usePublicSettingsStore((s) => s.default_pass_name)
  const customName = usePublicSettingsStore((s) => s.branding?.custom_name)
  const passBrandName = defaultPassName || getPassBrandName(customName)

  const [items, setItems] = useState<UserCosmeticEntryDto[]>([])
  const [equipped, setEquipped] = useState<CosmeticEquippedState>({})
  const [rights, setRights] = useState<CosmeticRightsDto | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [activeKind, setActiveKind] = useState<CosmeticKind>('avatar_frame')
  const [savingKind, setSavingKind] = useState<CosmeticKind | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setLoadError(null)
    try {
      const res = await getMyCosmetics()
      setItems((res.items ?? []).filter((item) => item.active))
      setEquipped(res.equipped ?? {})
      setRights(res.rights ?? null)
    } catch (err: unknown) {
      setLoadError(err instanceof SanitizedApiError ? err.message : t('profile.collection.loadFailed'))
    } finally {
      setLoading(false)
    }
  }, [t])

  useEffect(() => {
    void load()
  }, [load])

  const filteredItems = useMemo(
    () => items.filter((item) => item.kind === activeKind),
    [items, activeKind],
  )

  const equippedIdForKind = (kind: CosmeticKind): number | null => {
    if (kind === 'avatar_frame') return equipped.frame_id ?? null
    if (kind === 'profile_banner') return equipped.banner_id ?? null
    return equipped.background_id ?? null
  }

  const handleEquip = async (kind: CosmeticKind, cosmeticId: number | null) => {
    const key = cosmeticSlotKey(kind)
    if (!key) return
    setSavingKind(kind)
    try {
      const res = await equipMyCosmetics({ [key]: cosmeticId })
      setEquipped(res.equipped ?? {})
      if (res.rights) setRights(res.rights)
      updateUser(equippedCosmeticUrlsPatch(res.equipped))
      toast.success(t('profile.appearance.saved'))
    } catch {
      toast.error(t('profile.appearance.saveFailed'))
    } finally {
      setSavingKind(null)
    }
  }

  const handleDeleteCustom = async (cosmeticId: number) => {
    try {
      await deleteMyCustomCosmetic(cosmeticId)
      toast.success(t('profile.appearance.customDeleted'))
      await load()
    } catch {
      toast.error(t('profile.appearance.customDeleteFailed'))
    }
  }

  if (loading && items.length === 0 && !rights) {
    return (
      <div className="flex min-h-[12rem] items-center justify-center">
        <Spinner size="lg" className="text-primary" />
      </div>
    )
  }

  if (loadError && items.length === 0 && !rights) {
    return (
      <Zustandsflaeche
        art="fehler"
        titel={t('profile.collection.loadFailed')}
        text={loadError}
        erneutLabel={t('common.retry')}
        onErneut={() => void load()}
      />
    )
  }

  const activeEquippedId = equippedIdForKind(activeKind)
  const tabs = [
    {
      id: 'avatar_frame',
      label: t('profile.appearance.framesTitle'),
      count: items.filter((i) => i.kind === 'avatar_frame').length,
    },
    {
      id: 'profile_banner',
      label: t('profile.appearance.bannerTab'),
      count: items.filter((i) => i.kind === 'profile_banner').length,
    },
    {
      id: 'profile_background',
      label: t('profile.appearance.backgroundTab'),
      count: items.filter((i) => i.kind === 'profile_background').length,
    },
  ]

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="font-headline text-xl font-bold text-on-surface">
            {t('profile.tabs.collection')}
          </h2>
          <p className="mt-0.5 text-sm text-on-surface-variant">
            {t('profile.collectionSubtitle', { passName: passBrandName })}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {rights?.profile_badge_text && (
            <Badge variant="info">{rights.profile_badge_text}</Badge>
          )}
          {passesEnabled && (
            <Button
              type="button"
              size="sm"
              variant="secondary"
              className="gap-1.5"
              onClick={() => navigate('/passes')}
            >
              <Award className="h-4 w-4" aria-hidden="true" />
              <span>{passBrandName}</span>
            </Button>
          )}
        </div>
      </div>

      <TabBar
        tabs={tabs}
        active={activeKind}
        onChange={(id) => setActiveKind(id as CosmeticKind)}
      />

      {filteredItems.length === 0 ? (
        <Zustandsflaeche
          art="leer"
          titel={t('profile.collection.emptyTitle')}
          text={t('profile.collection.emptyHint')}
        />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {filteredItems.map((item) => {
            const isEquipped = activeEquippedId === item.cosmetic_id
            return (
              <Card key={item.id} className="flex flex-col justify-between gap-3 p-4">
                <div className="space-y-3">
                  <div className="flex items-center justify-center rounded-xl bg-surface-container-low/70 p-3">
                    {item.kind === 'avatar_frame' ? (
                      <Avatar
                        name={user?.username || ''}
                        src={user?.avatar_url}
                        frameSrc={item.asset_url}
                        size="lg"
                      />
                    ) : (
                      <CosmeticPreview
                        kind={item.kind}
                        assetUrl={item.asset_url}
                        label={item.title}
                        className="h-24 w-full rounded-lg"
                      />
                    )}
                  </div>
                  <div>
                    <div className="flex items-center justify-between gap-2">
                      <h3 className="truncate font-semibold text-on-surface">{item.title}</h3>
                      {item.is_animated && (
                        <Badge variant="info" className="shrink-0 gap-1">
                          <Sparkles className="h-3 w-3" aria-hidden="true" />
                          <span>{t('passes.cosmetics.animated')}</span>
                        </Badge>
                      )}
                    </div>
                    <p className="mt-0.5 text-xs text-on-surface-variant">
                      {t(`passes.cosmetics.source.${item.source}`, {
                        defaultValue: item.source,
                      })}
                    </p>
                  </div>
                </div>

                <div className="flex items-center gap-2">
                  <Button
                    type="button"
                    size="sm"
                    variant={isEquipped ? 'secondary' : 'primary'}
                    disabled={savingKind === item.kind}
                    className="flex-1 gap-1.5"
                    onClick={() =>
                      void handleEquip(item.kind, isEquipped ? null : item.cosmetic_id)
                    }
                  >
                    {isEquipped && <Check className="h-3.5 w-3.5" aria-hidden="true" />}
                    <span>
                      {isEquipped
                        ? t('profile.appearance.unequip')
                        : t('profile.appearance.equip')}
                    </span>
                  </Button>
                  {item.is_custom && (
                    <Button
                      type="button"
                      size="icon"
                      variant="ghost"
                      aria-label={`${t('common.delete')} ${item.title}`}
                      onClick={() => void handleDeleteCustom(item.cosmetic_id)}
                    >
                      <Trash2 className="h-4 w-4 text-error" aria-hidden="true" />
                    </Button>
                  )}
                </div>
              </Card>
            )
          })}
        </div>
      )}

      <CustomCosmeticUploadSection
        kind={activeKind}
        rights={rights}
        onUploaded={load}
      />
    </div>
  )
}

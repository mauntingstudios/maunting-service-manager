import { useCallback, useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { ExternalLink, Lock, Pencil, Shield } from 'lucide-react'

import { api } from '@/api/client'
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
import {
  getOwnInfo,
  getProfile,
  type PublicProfileResponse,
  type UserInfoSichtbarkeit,
} from '@/api/social'
import { still } from '@/lib/still'
import { BenutzernameInline } from '@/components/BenutzernameInline'
import { AvatarFrameDialog } from '@/components/profile/AvatarFrameDialog'
import { ProfileAppearanceDialog } from '@/components/profile/ProfileAppearanceDialog'
import { ProfileBioDialog } from '@/components/profile/ProfileBioDialog'
import { ProfilInhaltSektionen } from '@/components/social/ProfilInhaltSektionen'
import { ProfilKopf } from '@/components/social/ProfilKopf'
import { Button } from '@maunting/ui'
import { useAuthStore } from '@/stores/authStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { toast } from '@/stores/toastStore'

export type ProfilZielTab = 'activity' | 'collection' | 'privacy'

export interface ProfilTabProps {
  social?: boolean
  onOpenTab?: (tab: ProfilZielTab) => void
}

/**
 * WYSIWYG-Profilseite (Steam- und Discord-Stil):
 * Zeigt exakt denselben Aufbau wie das oeffentliche Profil, mit direkter
 * Bearbeitung an Bild, Rahmen, Banner/Hintergrund, Name und Beschreibung.
 */
export function ProfilTab({ social = true, onOpenTab }: ProfilTabProps) {
  const { t, i18n } = useTranslation()
  const navigate = useNavigate()
  const { user, updateUser } = useAuthStore()
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)

  const [uploadingAvatar, setUploadingAvatar] = useState(false)
  const [myCosmetics, setMyCosmetics] = useState<UserCosmeticEntryDto[]>([])
  const [equippedCosmetics, setEquippedCosmetics] = useState<CosmeticEquippedState>({})
  const [cosmeticRights, setCosmeticRights] = useState<CosmeticRightsDto | null>(null)
  const [savingCosmeticSlot, setSavingCosmeticSlot] = useState<CosmeticKind | null>(null)

  const [publicProfile, setPublicProfile] = useState<PublicProfileResponse | null>(null)
  const [bioState, setBioState] = useState<{
    text: string
    visibility: UserInfoSichtbarkeit
    expires_at: string | null
  }>({
    text: '',
    visibility: 'public',
    expires_at: null,
  })

  const [avatarDialogOpen, setAvatarDialogOpen] = useState(false)
  const [appearanceDialogOpen, setAppearanceDialogOpen] = useState(false)
  const [bioDialogOpen, setBioDialogOpen] = useState(false)

  const refreshCosmetics = useCallback(async () => {
    if (!user?.id) return
    try {
      const res = await getMyCosmetics()
      if (!res || !Array.isArray(res.items)) return
      setMyCosmetics(res.items.filter((item) => item.active))
      setEquippedCosmetics(res.equipped ?? {})
      setCosmeticRights(res.rights ?? null)
    } catch (err) {
      still(err, 'ProfilTab.getMyCosmetics')
    }
  }, [user?.id])

  useEffect(() => {
    if (!user?.id) return
    let active = true
    Promise.resolve(getMyCosmetics())
      .then((res) => {
        if (!active || !res || !Array.isArray(res.items)) return
        setMyCosmetics(res.items.filter((item) => item.active))
        setEquippedCosmetics(res.equipped ?? {})
        setCosmeticRights(res.rights ?? null)
      })
      .catch((err) => {
        still(err, 'ProfilTab.getMyCosmetics')
      })
    return () => {
      active = false
    }
  }, [user?.id, user?.avatar_frame_url, user?.profile_banner_url, user?.profile_background_url])

  useEffect(() => {
    if (!user?.id || !social) return
    let active = true
    Promise.resolve(getProfile(user.id))
      .then((res) => {
        if (active && res) setPublicProfile(res)
      })
      .catch((err) => {
        still(err, 'ProfilTab.getProfile')
      })
    Promise.resolve(getOwnInfo())
      .then((info) => {
        if (!active) return
        if (!info) {
          setBioState({ text: '', visibility: 'public', expires_at: null })
          return
        }
        setBioState({
          text: info.text ?? '',
          visibility: (info.visibility as UserInfoSichtbarkeit) || 'friends',
          expires_at: info.expires_at ?? null,
        })
      })
      .catch((err) => {
        still(err, 'ProfilTab.getOwnInfo')
      })
    return () => {
      active = false
    }
  }, [user?.id, social])

  const frames = useMemo(
    () => myCosmetics.filter((c) => c.kind === 'avatar_frame'),
    [myCosmetics],
  )

  const handleEquipSlot = async (kind: CosmeticKind, rawId: string) => {
    const payloadKey = cosmeticSlotKey(kind)
    if (!payloadKey) return
    setSavingCosmeticSlot(kind)
    try {
      const parsedId = rawId ? Number(rawId) : null
      const res = await equipMyCosmetics({ [payloadKey]: parsedId })
      setEquippedCosmetics(res.equipped ?? {})
      if (res.rights) setCosmeticRights(res.rights)
      updateUser(equippedCosmeticUrlsPatch(res.equipped))
      toast.success(t('profile.appearance.saved'))
    } catch {
      toast.error(t('profile.appearance.saveFailed'))
    } finally {
      setSavingCosmeticSlot(null)
    }
  }

  const handleDeleteCustomCosmetic = async (cosmeticId: number) => {
    try {
      await deleteMyCustomCosmetic(cosmeticId)
      toast.success(t('profile.appearance.customDeleted'))
      await refreshCosmetics()
    } catch {
      toast.error(t('profile.appearance.customDeleteFailed'))
    }
  }

  const handleAvatarChange = async (file?: File | null) => {
    if (!file) return
    if (file.size > 5 * 1024 * 1024) {
      toast.error(t('profile.avatarSizeLimit'))
      return
    }
    const allowedTypes = ['image/jpeg', 'image/png', 'image/webp', 'image/gif']
    if (!allowedTypes.includes(file.type)) {
      toast.error(t('profile.avatarInvalidType'))
      return
    }

    setUploadingAvatar(true)
    try {
      const formData = new FormData()
      formData.append('file', file)
      const res = await api<{ avatar_url: string }>('/auth/me/avatar', {
        method: 'POST',
        body: formData,
      })
      updateUser({ avatar_url: res.avatar_url })
      toast.success(t('profile.avatarUpdated'))
    } catch (err: any) {
      toast.error(err?.detail || t('profile.avatarUpdateFailed'))
    } finally {
      setUploadingAvatar(false)
    }
  }

  const handleDeleteAvatar = async () => {
    if (!user?.avatar_url) return
    setUploadingAvatar(true)
    try {
      await api('/auth/me/avatar', { method: 'DELETE' })
      updateUser({ avatar_url: null })
      toast.success(t('profile.avatarRemoved'))
    } catch (err: any) {
      toast.error(err?.detail || t('profile.avatarRemoveFailed'))
    } finally {
      setUploadingAvatar(false)
    }
  }

  const rawMemberSince =
    publicProfile?.member_since ??
    (user?.created_at ? user.created_at.slice(0, 10) : null)
  const memberSince = rawMemberSince
    ? new Date(`${rawMemberSince}T00:00:00`).toLocaleDateString(i18n.language, {
        month: 'long',
        year: 'numeric',
      })
    : null

  const accountLevel = publicProfile?.account_level ?? null
  const profilAktionen =
    social && (onOpenTab || user?.id) ? (
      <>
        {onOpenTab && (
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => onOpenTab('privacy')}
            className="gap-1.5"
          >
            <Shield className="h-4 w-4" aria-hidden="true" />
            <span>{t('profile.tabs.privacy')}</span>
          </Button>
        )}
        {user?.id && (
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => navigate(`/user/${user.id}`)}
            className="gap-1.5"
          >
            <ExternalLink className="h-4 w-4" aria-hidden="true" />
            <span>{t('profile.viewPublicProfile')}</span>
          </Button>
        )}
      </>
    ) : undefined

  return (
    <div className="space-y-6">
      <section className="msm-panel overflow-hidden p-0" aria-labelledby="profile-identity-title">
        <ProfilKopf
          username={user?.username ?? ''}
          avatarUrl={user?.avatar_url}
          frameUrl={user?.avatar_frame_url}
          bannerUrl={user?.profile_banner_url}
          backgroundFallbackUrl={user?.profile_background_url}
          presence={publicProfile?.presence}
          status={publicProfile?.presence?.status}
          memberSince={memberSince}
          accountLevel={accountLevel?.account_level ?? null}
          selbst
          titleId="profile-identity-title"
          onEditAvatar={() => setAvatarDialogOpen(true)}
          uploadingAvatar={uploadingAvatar}
          onEditBanner={() => setAppearanceDialogOpen(true)}
          nameSlot={
            <BenutzernameInline className="font-headline text-2xl font-bold text-on-surface" />
          }
          bioSlot={
            social ? (
              <div className="flex flex-wrap items-start gap-2">
                <div className="min-w-0 space-y-1">
                  {bioState.text ? (
                    <p className="whitespace-pre-line break-words text-sm text-on-surface">
                      {bioState.text}
                    </p>
                  ) : (
                    <p className="text-sm italic text-on-surface-variant">
                      {t('profile.bio.emptyPlaceholder')}
                    </p>
                  )}
                  {bioState.visibility === 'nobody' && (
                    <span className="inline-flex items-center gap-1 text-label-sm text-on-surface-variant">
                      <Lock className="h-3 w-3" aria-hidden="true" />
                      <span>{t('social.info.previewHidden')}</span>
                    </span>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => setBioDialogOpen(true)}
                  aria-label={t('profile.bio.editButton')}
                  className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-control text-on-surface-variant transition-colors hover:bg-surface-container-high hover:text-on-surface focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
                >
                  <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            ) : undefined
          }
          actions={profilAktionen}
        />
      </section>

      {(social || (passesEnabled && publicProfile?.pass_summary)) && (
        <ProfilInhaltSektionen
          userId={user?.id ?? 0}
          stats={social ? publicProfile?.stats : null}
          achievements={social ? publicProfile?.achievements : null}
          passesEnabled={passesEnabled}
          passSummary={publicProfile?.pass_summary}
          activityAction={
            onOpenTab ? (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => onOpenTab('activity')}
              >
                {t('profile.showcase.openActivity')}
              </Button>
            ) : undefined
          }
          passesAction={
            onOpenTab ? (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => onOpenTab('collection')}
              >
                {t('profile.showcase.openCollection')}
              </Button>
            ) : undefined
          }
        />
      )}

      <AvatarFrameDialog
        open={avatarDialogOpen}
        onOpenChange={setAvatarDialogOpen}
        user={user}
        frames={frames}
        equippedFrameId={equippedCosmetics.frame_id}
        rights={cosmeticRights}
        uploadingAvatar={uploadingAvatar}
        savingFrame={savingCosmeticSlot === 'avatar_frame'}
        onUploadAvatar={(file) => void handleAvatarChange(file)}
        onDeleteAvatar={() => void handleDeleteAvatar()}
        onSelectFrame={(id) => void handleEquipSlot('avatar_frame', id)}
        onDeleteCustom={(id) => void handleDeleteCustomCosmetic(id)}
        onRefreshCosmetics={refreshCosmetics}
      />

      <ProfileAppearanceDialog
        open={appearanceDialogOpen}
        onOpenChange={setAppearanceDialogOpen}
        items={myCosmetics}
        equipped={equippedCosmetics}
        rights={cosmeticRights}
        savingKind={savingCosmeticSlot}
        onSelect={(kind, id) => void handleEquipSlot(kind, id)}
        onDeleteCustom={(id) => void handleDeleteCustomCosmetic(id)}
        onRefreshCosmetics={refreshCosmetics}
      />

      <ProfileBioDialog
        open={bioDialogOpen}
        onOpenChange={setBioDialogOpen}
        initialText={bioState.text}
        initialVisibility={bioState.visibility}
        initialExpiresAt={bioState.expires_at}
        onSaved={(next) => {
          if (!next) {
            setBioState({ text: '', visibility: 'public', expires_at: null })
          } else {
            setBioState(next)
          }
        }}
      />
    </div>
  )
}

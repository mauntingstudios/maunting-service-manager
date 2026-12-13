import { lazy, Suspense, useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { Camera, ExternalLink, Loader2, Phone, Shield, Sparkles, Trash2, User } from 'lucide-react'

import { api } from '@/api/client'
import {
  cosmeticSlotKey,
  equipMyCosmetics,
  equippedCosmeticUrlsPatch,
  getMyCosmetics,
  type CosmeticEquippedState,
  type CosmeticKind,
  type UserCosmeticEntryDto,
} from '@/api/cosmetics'
import { updatePrivacy } from '@/api/social'
import { still } from '@/lib/still'
import { BenutzernameInline } from '@/components/BenutzernameInline'
import { InfoKarte } from '@/components/social/InfoKarte'
import { Avatar } from '@/components/app/Avatar'
import { Button, Dropdown, DropdownOption, FileButton, Switch } from '@maunting/ui'
import { useAuthStore } from '@/stores/authStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { toast } from '@/stores/toastStore'

const MauntingCard =
  import.meta.env.MODE !== 'test' && typeof __MSM_APP__ === 'string' && __MSM_APP__ === 'web'
    ? null
    : lazy(() =>
        import('@/desktop/vault/MauntingCardView').then((m) => ({
          default: m.MauntingCard,
        })),
      )

/**
 * Reiter „Profil": was andere von diesem Konto sehen.
 *
 * Bild, Name, die freiwillige Info und die Sichtbarkeit des Profils. Dieselbe
 * Karte steht im Panel (Profil), in MSS und in Pontis (MSM-Dienste → Profil) —
 * bis 10/2026 lag das in drei fast gleichen Kopien.
 */
export function ProfilTab({ social = true }: { social?: boolean }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { user, updateUser } = useAuthStore()
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)

  const [uploadingAvatar, setUploadingAvatar] = useState(false)
  const [myCosmetics, setMyCosmetics] = useState<UserCosmeticEntryDto[]>([])
  const [equippedCosmetics, setEquippedCosmetics] = useState<CosmeticEquippedState>({})
  const [savingCosmeticSlot, setSavingCosmeticSlot] = useState<CosmeticKind | null>(null)

  useEffect(() => {
    if (!user?.id) return
    let active = true
    Promise.resolve(getMyCosmetics())
      .then((res) => {
        if (!active || !res || !Array.isArray(res.items)) return
        setMyCosmetics(res.items.filter((item) => item.active))
        setEquippedCosmetics(res.equipped ?? {})
      })
      .catch((err) => {
        still(err, 'ProfilTab.getMyCosmetics')
      })
    return () => {
      active = false
    }
  }, [user?.id, user?.avatar_frame_url, user?.profile_banner_url, user?.profile_background_url])

  const cosmeticSlots: Array<{
    kind: CosmeticKind
    stateKey: 'frame_id' | 'banner_id' | 'background_id'
    labelKey: string
  }> = useMemo(
    () => [
      { kind: 'avatar_frame', stateKey: 'frame_id', labelKey: 'profile.appearance.frame' },
      { kind: 'profile_banner', stateKey: 'banner_id', labelKey: 'profile.appearance.banner' },
      { kind: 'profile_background', stateKey: 'background_id', labelKey: 'profile.appearance.background' },
    ],
    [],
  )

  const handleEquipSlot = async (kind: CosmeticKind, rawId: string) => {
    const payloadKey = cosmeticSlotKey(kind)
    if (!payloadKey) return
    setSavingCosmeticSlot(kind)
    try {
      const parsedId = rawId ? Number(rawId) : null
      const res = await equipMyCosmetics({ [payloadKey]: parsedId })
      setEquippedCosmetics(res.equipped ?? {})
      updateUser(equippedCosmeticUrlsPatch(res.equipped))
      toast.success(t('profile.appearance.saved'))
    } catch {
      toast.error(t('profile.appearance.saveFailed'))
    } finally {
      setSavingCosmeticSlot(null)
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

  const [privacyLevel, setPrivacyLevel] = useState<'public' | 'friends' | 'private'>(
    (user?.social_privacy as 'public' | 'friends' | 'private') || 'friends'
  )
  const [sectionVisibility, setSectionVisibility] = useState({
    social_show_info: user?.social_show_info ?? true,
    social_show_activity: user?.social_show_activity ?? true,
    social_show_achievements: user?.social_show_achievements ?? true,
    social_show_passes: user?.social_show_passes ?? true,
  })
  const [savingPrivacy, setSavingPrivacy] = useState(false)

  useEffect(() => {
    if (user?.social_privacy) {
      setPrivacyLevel(user.social_privacy as 'public' | 'friends' | 'private')
    }
  }, [user?.social_privacy])

  useEffect(() => {
    setSectionVisibility({
      social_show_info: user?.social_show_info ?? true,
      social_show_activity: user?.social_show_activity ?? true,
      social_show_achievements: user?.social_show_achievements ?? true,
      social_show_passes: user?.social_show_passes ?? true,
    })
  }, [user?.social_show_info, user?.social_show_activity, user?.social_show_achievements, user?.social_show_passes])

  const handleSavePrivacy = async (levelToSave?: 'public' | 'friends' | 'private') => {
    const level = levelToSave || privacyLevel
    setSavingPrivacy(true)
    try {
      const res = await updatePrivacy({ privacy: level })
      const validPrivacy = (res.social_privacy === 'public' || res.social_privacy === 'friends' || res.social_privacy === 'private')
        ? res.social_privacy
        : level
      updateUser({ social_privacy: validPrivacy })
      setPrivacyLevel(validPrivacy)
      toast.success(t('profile.privacySaved'))
    } catch {
      toast.error(t('profile.privacySaveFailed'))
    } finally {
      setSavingPrivacy(false)
    }
  }

  type BereichsSchalter = keyof typeof sectionVisibility
  const handleToggleSection = async (key: BereichsSchalter, nextValue: boolean) => {
    const previous = sectionVisibility[key]
    setSectionVisibility((prev) => ({ ...prev, [key]: nextValue }))
    setSavingPrivacy(true)
    try {
      const res = await updatePrivacy({ [key]: nextValue })
      const persisted = typeof res[key] === 'boolean' ? res[key] : nextValue
      setSectionVisibility((prev) => ({ ...prev, [key]: persisted }))
      updateUser({ [key]: persisted })
      toast.success(t('profile.privacySaved'))
    } catch {
      setSectionVisibility((prev) => ({ ...prev, [key]: previous }))
      toast.error(t('profile.privacySaveFailed'))
    } finally {
      setSavingPrivacy(false)
    }
  }

  // Die Sichtbarkeit regelt auch das Profil: bei „Privat" ist es für alle
  // anderen nicht erreichbar, Freunde eingeschlossen (Server: 404).
  const privacyOptions: DropdownOption[] = (['friends', 'public', 'private'] as const).map((value) => ({
    value,
    label: t(`social.visibility.options.${value}`),
  }))

  const isPrivate = privacyLevel === 'private'
  const bereichsSchalter: Array<{ key: BereichsSchalter; labelKey: string; hintKey: string }> = [
    { key: 'social_show_info', labelKey: 'profile.privacySections.infoLabel', hintKey: 'profile.privacySections.infoHint' },
    { key: 'social_show_activity', labelKey: 'profile.privacySections.activityLabel', hintKey: 'profile.privacySections.activityHint' },
    { key: 'social_show_achievements', labelKey: 'profile.privacySections.achievementsLabel', hintKey: 'profile.privacySections.achievementsHint' },
    ...(passesEnabled
      ? [{ key: 'social_show_passes' as const, labelKey: 'profile.privacySections.passesLabel', hintKey: 'profile.privacySections.passesHint' }]
      : []),
  ]

  return (
    <div className="space-y-6">
      {/* Die freiwillige Info steht ganz oben: sie ist der Satz, den andere
          unter dem Namen sehen. */}
      {social && <InfoKarte />}

      <section className="msm-card p-6" aria-labelledby="profile-identity-title">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-6">
          <div className="flex items-center gap-2">
            <User className="h-5 w-5 text-secondary" aria-hidden="true" />
            <h2 id="profile-identity-title" className="font-headline text-title-lg font-semibold text-on-surface">
              {t('profile.tabs.profile')}
            </h2>
          </div>

          {social && user?.id && (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={() => navigate(`/user/${user.id}`)}
              className="gap-1.5 shrink-0"
            >
              <ExternalLink className="w-4 h-4" aria-hidden="true" />
              <span>{t('profile.viewPublicProfile')}</span>
            </Button>
          )}
        </div>

        <div className="flex flex-col sm:flex-row items-start sm:items-center gap-6">
          <div className="relative group">
            <Avatar
              src={user?.avatar_url}
              frameSrc={user?.avatar_frame_url}
              name={user?.username}
              size="xl"
            />
            {uploadingAvatar && (
              <div className="absolute inset-0 rounded-full bg-black/60 flex items-center justify-center">
                <Loader2 className="w-6 h-6 text-primary animate-spin" />
              </div>
            )}
          </div>

          <div className="space-y-3 flex-1">
            <BenutzernameInline className="font-label-md text-base text-on-surface font-semibold" />

            <div className="flex flex-wrap items-center gap-2.5 pt-1">
              <FileButton
                variant="secondary"
                size="sm"
                accept="image/png,image/jpeg,image/webp,image/gif"
                disabled={uploadingAvatar}
                onFile={(file) => void handleAvatarChange(file)}
                className="flex items-center gap-1.5"
              >
                <Camera className="w-4 h-4 text-primary" aria-hidden="true" />
                {user?.avatar_url ? t('profile.changeAvatar') : t('profile.uploadAvatar')}
              </FileButton>

              {user?.avatar_url && (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={uploadingAvatar}
                  onClick={() => void handleDeleteAvatar()}
                  className="flex items-center gap-1.5 text-status-destructive hover:bg-status-destructive/10"
                >
                  <Trash2 className="w-4 h-4" aria-hidden="true" />
                  {t('common.remove')}
                </Button>
              )}
            </div>
            <p className="text-xs text-on-surface-variant/70">
              {t('profile.avatarHint')}
            </p>
          </div>
        </div>

        <div className="mt-5 border-t border-outline-variant/25 pt-5 space-y-3">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-primary" aria-hidden="true" />
            <h3 className="font-label-md text-label-md uppercase tracking-wider text-on-surface-variant">
              {t('profile.appearance.title')}
            </h3>
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            {cosmeticSlots.map(({ kind, stateKey, labelKey }) => {
              const itemsForSlot = myCosmetics.filter((c) => c.kind === kind)
              const options: DropdownOption[] = [
                { value: '', label: t('profile.appearance.none') },
                ...itemsForSlot.map((item) => ({
                  value: String(item.cosmetic_id),
                  label: item.title,
                })),
              ]
              return (
                <div key={kind} className="space-y-1.5">
                  <span className="block text-xs font-medium text-on-surface-variant">
                    {t(labelKey)}
                  </span>
                  <Dropdown
                    value={equippedCosmetics[stateKey] ? String(equippedCosmetics[stateKey]) : ''}
                    onChange={(val) => void handleEquipSlot(kind, val)}
                    options={options}
                    disabled={savingCosmeticSlot === kind}
                    aria-label={t(labelKey)}
                  />
                </div>
              )
            })}
          </div>
        </div>
      </section>

      {/* ── Maunting Card (Zero-Knowledge Identität & Smartcard) ── */}
      {MauntingCard && (
        <section className="msm-card p-6" aria-labelledby="maunting-card-title">
          <div className="flex items-center justify-between gap-2 mb-4">
            <div className="flex items-center gap-2">
              <Shield className="h-5 w-5 text-secondary" aria-hidden="true" />
              <h2 id="maunting-card-title" className="font-headline text-title-lg font-semibold text-on-surface">
                {t('mss.card.sectionTitle', 'Maunting Card')}
              </h2>
            </div>
            <span className="text-xs text-on-surface-variant font-mono">
              Zero-Knowledge Identity
            </span>
          </div>
          <p className="max-w-2xl font-body-md text-sm leading-6 text-on-surface-variant mb-6">
            {t(
              'mss.card.sectionDescription',
              'Deine persönliche kryptographische Chipkarte schützt deinen privaten Tresor und berechtigt dich für Team-Bereiche. Sie läuft lokal und Zero-Knowledge auf deinem Endgerät.'
            )}
          </p>

          <div className="flex justify-center py-2">
            <Suspense fallback={null}>
              <MauntingCard />
            </Suspense>
          </div>
        </section>
      )}

      {social && (
        <section className="msm-card p-6" aria-labelledby="privacy-settings-title">
          <div className="flex items-center gap-2 mb-4">
            <Shield className="h-5 w-5 text-secondary" aria-hidden="true" />
            <h2 id="privacy-settings-title" className="font-headline text-title-lg font-semibold text-on-surface">
              {t('profile.privacyTitle')}
            </h2>
          </div>
          <p className="max-w-2xl font-body-md text-sm leading-6 text-on-surface-variant mb-4">
            {t('profile.privacyDescription')}
          </p>

          <div className="max-w-md space-y-4">
            <div>
              <label
                htmlFor="profile-privacy-dropdown"
                className="block font-label-md text-label-md text-on-surface-variant mb-1.5 uppercase tracking-wider"
              >
                {t('profile.privacyVisibility')}
              </label>
              <Dropdown
                id="profile-privacy-dropdown"
                value={privacyLevel}
                onChange={(val: string) => {
                  const next = val as 'public' | 'friends' | 'private'
                  setPrivacyLevel(next)
                  void handleSavePrivacy(next)
                }}
                options={privacyOptions}
                disabled={savingPrivacy}
                aria-label={t('profile.privacyVisibility')}
              />
            </div>
            <p className="text-xs text-on-surface-variant/70">
              {t(`social.visibility.hints.${privacyLevel}`)}
            </p>
            {/* Die Sichtbarkeit regelt Status und Profil, nie das Klingeln. Wer
                hier „Öffentlich" wählt, soll nicht vermuten müssen, dass er damit
                auch Fremden das Anrufen erlaubt. */}
            <p className="flex items-start gap-2 rounded-lg bg-surface-container-high/60 px-3 py-2 text-xs text-on-surface-variant">
              <Phone className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
              <span>{t('profile.privacyCallsFriendsOnly')}</span>
            </p>
          </div>

          <div className="mt-6 max-w-2xl border-t border-outline-variant/25 pt-5">
            <h3 className="font-label-md text-label-md uppercase tracking-wider text-on-surface-variant mb-1">
              {t('profile.privacySections.title')}
            </h3>
            {isPrivate && (
              <p className="text-xs text-on-surface-variant/80 mb-3">
                {t('profile.privacySections.privateHint')}
              </p>
            )}
            <div className={`divide-y divide-outline-variant/20 transition-opacity ${isPrivate ? 'opacity-50' : ''}`}>
              {bereichsSchalter.map(({ key, labelKey, hintKey }) => {
                const labelId = `privacy-section-${key}`
                return (
                  <div key={key} className="flex items-center justify-between gap-4 py-3 first:pt-2 last:pb-0">
                    <div className="min-w-0 space-y-0.5">
                      <span id={labelId} className="block text-sm font-medium text-on-surface">
                        {t(labelKey)}
                      </span>
                      <p className="text-xs text-on-surface-variant">{t(hintKey)}</p>
                    </div>
                    <Switch
                      aria-labelledby={labelId}
                      checked={sectionVisibility[key]}
                      disabled={savingPrivacy || isPrivate}
                      onCheckedChange={(checked) => void handleToggleSection(key, checked)}
                    />
                  </div>
                )
              })}
            </div>
          </div>
        </section>
      )}
    </div>
  )
}

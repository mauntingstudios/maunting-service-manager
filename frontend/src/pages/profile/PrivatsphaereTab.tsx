import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Lock, Phone, Shield } from 'lucide-react'

import { updatePrivacy } from '@/api/social'
import { Dropdown, Switch, type DropdownOption } from '@maunting/ui'
import { meldeErrungenschaft } from '@/lib/errungenschaft'
import { useAuthStore } from '@/stores/authStore'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { toast } from '@/stores/toastStore'

/**
 * Zentraler Tab „Privatsphaere“ fuer Web, MSS und Maunting Pontis:
 * Profil-Sichtbarkeit, granulare Bereichsschalter und Chat-Lesebestaetigungen.
 */
export function PrivatsphaereTab() {
  const { t } = useTranslation()
  const { user, updateUser } = useAuthStore()
  const passesEnabled = usePublicSettingsStore((s) => s.passes_enabled)

  const [privacyLevel, setPrivacyLevel] = useState<'public' | 'friends' | 'private'>(
    (user?.social_privacy as 'public' | 'friends' | 'private') || 'friends',
  )
  const [sectionVisibility, setSectionVisibility] = useState({
    social_show_info: user?.social_show_info ?? true,
    social_show_activity: user?.social_show_activity ?? true,
    social_show_achievements: user?.social_show_achievements ?? true,
    social_show_passes: user?.social_show_passes ?? true,
  })
  const [savingPrivacy, setSavingPrivacy] = useState(false)

  const [readReceiptsEnabled, setReadReceiptsEnabled] = useState(() => {
    try {
      return localStorage.getItem('msm_read_receipts_enabled') !== 'false'
    } catch {
      return true
    }
  })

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
  }, [
    user?.social_show_info,
    user?.social_show_activity,
    user?.social_show_achievements,
    user?.social_show_passes,
  ])

  const handleSavePrivacy = async (levelToSave: 'public' | 'friends' | 'private') => {
    setSavingPrivacy(true)
    try {
      const res = await updatePrivacy({ privacy: levelToSave })
      const validPrivacy =
        res.social_privacy === 'public' ||
        res.social_privacy === 'friends' ||
        res.social_privacy === 'private'
          ? res.social_privacy
          : levelToSave
      updateUser({ social_privacy: validPrivacy })
      setPrivacyLevel(validPrivacy)
      toast.success(t('profile.privacySaved'))
    } catch {
      toast.error(t('profile.privacySaveFailed'))
    } finally {
      setSavingPrivacy(false)
    }
  }

  type SectionKey = keyof typeof sectionVisibility
  const handleToggleSection = async (key: SectionKey, nextValue: boolean) => {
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

  const handleToggleReadReceipts = () => {
    const nextVal = !readReceiptsEnabled
    setReadReceiptsEnabled(nextVal)
    meldeErrungenschaft('social_read_receipts')
    try {
      localStorage.setItem('msm_read_receipts_enabled', String(nextVal))
      toast.success(nextVal ? t('social.privacy.receiptsOn') : t('social.privacy.receiptsOff'))
    } catch {
      // Non-blocking
    }
  }

  const privacyOptions: DropdownOption[] = (['friends', 'public', 'private'] as const).map(
    (value) => ({
      value,
      label: t(`social.visibility.options.${value}`),
    }),
  )

  const isPrivate = privacyLevel === 'private'
  const sectionToggles: Array<{ key: SectionKey; labelKey: string; hintKey: string }> = [
    {
      key: 'social_show_info',
      labelKey: 'profile.privacySections.infoLabel',
      hintKey: 'profile.privacySections.infoHint',
    },
    {
      key: 'social_show_activity',
      labelKey: 'profile.privacySections.activityLabel',
      hintKey: 'profile.privacySections.activityHint',
    },
    {
      key: 'social_show_achievements',
      labelKey: 'profile.privacySections.achievementsLabel',
      hintKey: 'profile.privacySections.achievementsHint',
    },
    ...(passesEnabled
      ? [
          {
            key: 'social_show_passes' as const,
            labelKey: 'profile.privacySections.passesLabel',
            hintKey: 'profile.privacySections.passesHint',
          },
        ]
      : []),
  ]

  return (
    <div className="space-y-6">
      <section className="msm-card p-6" aria-labelledby="privacy-settings-title">
        <div className="flex items-center gap-2 mb-3">
          <Shield className="h-5 w-5 text-secondary" aria-hidden="true" />
          <h2
            id="privacy-settings-title"
            className="font-headline text-title-lg font-semibold text-on-surface"
          >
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
          <p className="text-xs text-on-surface-variant/80">
            {t(`social.visibility.hints.${privacyLevel}`)}
          </p>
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
          <div
            className={`divide-y divide-outline-variant/20 transition-opacity ${
              isPrivate ? 'opacity-50' : ''
            }`}
          >
            {sectionToggles.map(({ key, labelKey, hintKey }) => {
              const labelId = `privacy-section-${key}`
              return (
                <div
                  key={key}
                  className="flex items-center justify-between gap-4 py-3 first:pt-2 last:pb-0"
                >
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

      <section className="msm-card p-6" aria-labelledby="chat-privacy-title">
        <div className="flex items-center gap-2 mb-2">
          <Lock className="h-5 w-5 text-secondary" aria-hidden="true" />
          <h2
            id="chat-privacy-title"
            className="font-headline text-title-lg font-semibold text-on-surface"
          >
            {t('social.privacy.title')}
          </h2>
        </div>
        <p className="max-w-2xl font-body-md text-sm leading-6 text-on-surface-variant mb-4">
          {t('social.privacy.description')}
        </p>

        <div className="flex items-center justify-between gap-4 pt-4 border-t border-outline-variant/25">
          <div className="space-y-0.5 max-w-2xl">
            <span id="privacy-read-receipts-label" className="text-sm font-medium text-on-surface">
              {t('social.privacy.receipts')}
            </span>
            <p className="text-xs text-on-surface-variant">{t('social.privacy.receiptsHint')}</p>
          </div>

          <Switch
            checked={readReceiptsEnabled}
            onCheckedChange={() => handleToggleReadReceipts()}
            aria-labelledby="privacy-read-receipts-label"
          />
        </div>
      </section>
    </div>
  )
}

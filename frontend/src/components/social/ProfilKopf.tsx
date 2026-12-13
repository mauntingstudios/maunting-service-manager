import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { CalendarDays, Camera, Loader2, Pencil } from 'lucide-react'

import { Avatar } from '@/components/app/Avatar'
import { useBildquelle } from '@/hooks/useBildquelle'
import { useReducedMotionUrl } from '@/lib/useReducedMotionUrl'
import { aktivitaetText } from '@/services/praesenz/aktivitaeten'
import { DeviceBadge } from './DeviceBadge'
import { StatusDot } from './StatusIndicator'

export interface ProfilKopfProps {
  username: string
  avatarUrl?: string | null
  status?: string | null
  presence?: { client?: string | null; device_type?: string | null; activity_key?: string | null } | null
  infoText?: string | null
  /** Für die Vorschau: die Info ist gerade niemandem sichtbar. */
  infoVerborgen?: boolean
  memberSince?: string | null
  istFreund?: boolean
  selbst?: boolean
  funke?: ReactNode
  actions?: ReactNode
  titleId?: string
  /** Auf der Profilseite eine h1, in der Vorschau eine h2. */
  titleTag?: 'h1' | 'h2'
  /** Kleinere Fassung für die Vorschau in der Info-Karte. */
  kompakt?: boolean
  /** Optionales Profil-Banner. */
  bannerUrl?: string | null
  /** Fallback-Bild fuer den Kopfbereich, wenn kein eigenes Banner gesetzt ist. */
  backgroundFallbackUrl?: string | null
  /** Optionaler Avatar-Rahmen. */
  frameUrl?: string | null
  /** Optionale Konto-Stufe. */
  accountLevel?: number | null
  /** WYSIWYG-Modus: Klick auf Avatar oeffnet Foto-/Rahmen-Dialog. */
  onEditAvatar?: () => void
  uploadingAvatar?: boolean
  /** WYSIWYG-Modus: Klick auf Banner oeffnet Banner-/Hintergrund-Dialog. */
  onEditBanner?: () => void
  /** Optionaler eigener Namens-Slot (z. B. BenutzernameInline im eigenen Profil). */
  nameSlot?: ReactNode
  /** Optionaler eigener Beschreibungs-Slot inkl. Bearbeiten-Stift im eigenen Profil. */
  bioSlot?: ReactNode
}

/**
 * Der Kopf eines Profils: ruhiger Banner-Kopfbereich, überlappender Avatar,
 * Name, Profilbeschreibung, Status, Mitgliedszeit und die Aktionen daneben.
 *
 * Dieselbe Darstellung steht auf der Profilseite (`Benutzerprofil`), im
 * eigenen WYSIWYG-Profil (`ProfilTab`) und in der Vorschau der Info-Karte.
 */
export function ProfilKopf({
  username,
  avatarUrl,
  status,
  presence,
  infoText,
  infoVerborgen = false,
  memberSince,
  istFreund = false,
  selbst = false,
  funke,
  actions,
  titleId = 'profil-name',
  titleTag: Titel = 'h1',
  kompakt = false,
  bannerUrl = null,
  backgroundFallbackUrl = null,
  frameUrl = null,
  accountLevel = null,
  onEditAvatar,
  uploadingAvatar = false,
  onEditBanner,
  nameSlot,
  bioSlot,
}: ProfilKopfProps) {
  const { t } = useTranslation()
  const aktivitaet = presence ? aktivitaetText(presence.activity_key, t) : ''
  const effektivesBanner = useReducedMotionUrl(bannerUrl || backgroundFallbackUrl || null)
  const {
    quelle: bannerQuelle,
    fehlgeschlagen: bannerFehlgeschlagen,
    bildFehler: bannerBildFehler,
  } = useBildquelle(effektivesBanner)

  const avatarElement = (
    <Avatar
      src={avatarUrl}
      frameSrc={frameUrl}
      name={username}
      size={kompakt ? 'lg' : '2xl'}
    />
  )

  return (
    <div>
      {/* Ruhiger Banner-Kopfbereich */}
      <div
        className={`group/banner relative overflow-hidden border-b border-outline-variant/20 bg-gradient-to-br from-primary/15 via-surface-container-high/80 to-secondary/10 ${
          kompakt ? 'h-14' : 'h-28 sm:h-36'
        }`}
      >
        {bannerQuelle && !bannerFehlgeschlagen && (
          <img
            src={bannerQuelle}
            alt=""
            aria-hidden="true"
            onError={bannerBildFehler}
            className="h-full w-full object-cover"
          />
        )}
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 bg-gradient-to-t from-surface-container/85 via-transparent to-transparent"
        />
        {onEditBanner && (
          <>
            <button
              type="button"
              onClick={onEditBanner}
              aria-label={t('profile.appearance.editBannerAria')}
              className="absolute inset-0 z-0 cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary"
            />
            <button
              type="button"
              onClick={onEditBanner}
              className="absolute right-3 top-3 z-10 inline-flex min-h-8 items-center gap-1.5 rounded-full border border-outline-variant/40 bg-surface-container-high/85 px-3 py-1 text-xs font-medium text-on-surface shadow-sm backdrop-blur-md transition-colors hover:border-primary/50 hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
            >
              <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{t('profile.appearance.editBannerButton')}</span>
            </button>
          </>
        )}
      </div>

      {/* Inhalt strikt unter dem Banner — nur der Avatar ueberlappt den unteren Bannerrand */}
      <div className={kompakt ? 'px-3 pb-3 pt-2.5' : 'px-5 pb-5 pt-3 sm:px-6 sm:pb-6'}>
        <div className={`flex flex-col gap-3 ${kompakt ? '' : 'sm:flex-row sm:items-center sm:justify-between'}`}>
          <div className="flex min-w-0 items-center gap-3 sm:gap-4">
            <div
              className={`relative z-10 shrink-0 rounded-full bg-surface-container p-1 shadow-sm ${
                kompakt ? '-mt-8' : '-mt-14 sm:-mt-16'
              }`}
            >
              {onEditAvatar ? (
                <button
                  type="button"
                  onClick={onEditAvatar}
                  disabled={uploadingAvatar}
                  aria-label={t('profile.appearance.editAvatarAria')}
                  className="group/avatar relative block cursor-pointer rounded-full focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2 focus-visible:ring-offset-surface-container"
                >
                  {avatarElement}
                  <span
                    aria-hidden="true"
                    className="pointer-events-none absolute inset-0 flex items-center justify-center rounded-full bg-black/50 opacity-0 transition-opacity group-hover/avatar:opacity-100 group-focus-visible/avatar:opacity-100"
                  >
                    {uploadingAvatar ? (
                      <Loader2 className="h-5 w-5 animate-spin text-white" />
                    ) : (
                      <Camera className="h-5 w-5 text-white" />
                    )}
                  </span>
                  <span
                    aria-hidden="true"
                    className="pointer-events-none absolute -bottom-0.5 -right-0.5 flex h-6 w-6 items-center justify-center rounded-full border border-outline-variant/40 bg-surface-container-high text-on-surface shadow-sm transition-colors group-hover/avatar:text-primary"
                  >
                    <Pencil className="h-3 w-3" />
                  </span>
                </button>
              ) : (
                avatarElement
              )}
              {status && !onEditAvatar && (
                <StatusDot
                  status={status}
                  size={kompakt ? 'md' : 'lg'}
                  className="absolute bottom-1.5 right-1.5 z-10"
                />
              )}
            </div>

            <div className="min-w-0">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                {nameSlot ? (
                  <div className="min-w-0">{nameSlot}</div>
                ) : (
                  <Titel
                    id={titleId}
                    className={`min-w-0 truncate font-headline font-bold text-on-surface ${kompakt ? 'text-lg' : 'text-2xl'}`}
                  >
                    {username}
                  </Titel>
                )}
                {typeof accountLevel === 'number' && (
                  <span className="inline-flex shrink-0 items-center rounded-full border border-outline-variant/40 bg-surface-container-high/80 px-2 py-0.5 text-label-sm font-medium text-on-surface-variant">
                    {t('social.profile.levelBadge', { level: accountLevel })}
                  </span>
                )}
                {funke}
              </div>
            </div>
          </div>

          {actions && (
            <div className={`flex flex-wrap gap-2 ${kompakt ? '' : 'shrink-0 sm:justify-end'}`}>
              {actions}
            </div>
          )}
        </div>

        {(bioSlot || infoVerborgen || infoText || presence || memberSince || (istFreund && !selbst)) && (
          <div className="mt-3 space-y-1.5">
            {bioSlot ? (
              bioSlot
            ) : infoVerborgen ? (
              <p className="truncate text-sm italic text-on-surface-variant">{t('social.info.previewHidden')}</p>
            ) : infoText ? (
              <p className="whitespace-pre-line text-sm text-on-surface break-words">{infoText}</p>
            ) : null}

            {presence && (
              <p className="flex flex-wrap items-center gap-1.5 text-sm text-on-surface-variant">
                <span>{t(`social.status.${status}`)}</span>
                {status !== 'offline' && <DeviceBadge client={presence.client} deviceType={presence.device_type} />}
                {status !== 'offline' && aktivitaet && <span className="truncate">· {aktivitaet}</span>}
              </p>
            )}

            {(memberSince || (istFreund && !selbst)) && (
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-on-surface-variant">
                {memberSince && (
                  <span className="inline-flex items-center gap-1">
                    <CalendarDays className="h-3.5 w-3.5" aria-hidden="true" />
                    {t('social.profile.memberSince', { date: memberSince })}
                  </span>
                )}
                {istFreund && !selbst && <span className="text-primary">{t('social.profile.friend')}</span>}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  )
}

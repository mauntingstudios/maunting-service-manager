import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { CalendarDays } from 'lucide-react'

import { Avatar } from '@/components/app/Avatar'
import { useBildquelle } from '@/hooks/useBildquelle'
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
  /** Optionales Profil-Banner (Vorbereitung für spätere Stufen). */
  bannerUrl?: string | null
  /** Optionaler Avatar-Rahmen (Vorbereitung für spätere Stufen). */
  frameUrl?: string | null
  /** Optionale Konto-Stufe (Vorbereitung für spätere Stufen). */
  accountLevel?: number | null
}

/**
 * Der Kopf eines Profils: ruhiger Banner-Kopfbereich, überlappender Avatar,
 * Name, Info, Status, Mitgliedszeit und die Aktionen daneben.
 *
 * Dieselbe Darstellung steht auf der Profilseite (`Benutzerprofil`) und in der
 * Vorschau der Info-Karte.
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
  frameUrl = null,
  accountLevel = null,
}: ProfilKopfProps) {
  const { t } = useTranslation()
  const aktivitaet = presence ? aktivitaetText(presence.activity_key, t) : ''
  const {
    quelle: bannerQuelle,
    fehlgeschlagen: bannerFehlgeschlagen,
    bildFehler: bannerBildFehler,
  } = useBildquelle(bannerUrl ?? null)
  const {
    quelle: frameQuelle,
    fehlgeschlagen: frameFehlgeschlagen,
    bildFehler: frameBildFehler,
  } = useBildquelle(frameUrl ?? null)

  return (
    <div>
      {/* Ruhiger Banner-Kopfbereich */}
      <div
        className={`relative overflow-hidden border-b border-outline-variant/20 bg-gradient-to-br from-primary/15 via-surface-container-high/80 to-secondary/10 ${
          kompakt ? 'h-14' : 'h-24 sm:h-32'
        }`}
        aria-hidden="true"
      >
        {bannerQuelle && !bannerFehlgeschlagen && (
          <img
            src={bannerQuelle}
            alt=""
            onError={bannerBildFehler}
            className="h-full w-full object-cover"
          />
        )}
        <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-surface-container-low/75 via-transparent to-transparent" />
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
              <Avatar src={avatarUrl} name={username} size={kompakt ? 'lg' : '2xl'} />
              {frameQuelle && !frameFehlgeschlagen && (
                <img
                  src={frameQuelle}
                  alt=""
                  aria-hidden="true"
                  onError={frameBildFehler}
                  className="pointer-events-none absolute inset-0 h-full w-full object-contain"
                />
              )}
              {status && (
                <StatusDot
                  status={status}
                  size={kompakt ? 'md' : 'lg'}
                  className="absolute bottom-1.5 right-1.5"
                />
              )}
            </div>

            <div className="min-w-0">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <Titel
                  id={titleId}
                  className={`min-w-0 truncate font-headline font-bold text-on-surface ${kompakt ? 'text-lg' : 'text-2xl'}`}
                >
                  {username}
                </Titel>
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

        {(infoVerborgen || infoText || presence || memberSince || (istFreund && !selbst)) && (
          <div className="mt-3 space-y-1.5">
            {infoVerborgen ? (
              <p className="truncate text-sm italic text-on-surface-variant">{t('social.info.previewHidden')}</p>
            ) : infoText ? (
              <p className="text-sm text-on-surface break-words">{infoText}</p>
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

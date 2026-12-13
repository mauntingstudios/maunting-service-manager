import { SEASON_ASSETS } from './assets'
import { apiUrl } from '@/config/api'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'

interface SaisonLogoProps {
  /** `msm` nutzt das Datenportal, `pontis` das Browser-Emblem, `singra` den KI-Avatar. */
  art: 'msm' | 'pontis' | 'singra'
  /** Das bestehende Standard-Logo; es wird nicht ersetzt, nur ausgeblendet. */
  standardSrc: string
  className?: string
  alt: string
  onError?: () => void
}

function seasonAssetFor(art: 'msm' | 'pontis' | 'singra', season: 'birthday' | 'halloween' | 'christmas'): string {
  if (art === 'msm') return SEASON_ASSETS[season].logoMsm
  if (art === 'pontis') return SEASON_ASSETS[season].logoPontis
  return SEASON_ASSETS[season].logoSingra
}

/**
 * Standard-, Halloween- und Weihnachts-Logo nebeneinander im DOM. Welches
 * sichtbar ist, entscheidet `data-season` per CSS. Bei benutzerdefiniertem
 * Whitelabeling (`branding`) werden eigene WebP-Logos oder deaktivierte
 * Saisonlogos beruecksichtigt.
 */
export function SaisonLogo({ art, standardSrc, className = '', alt, onError }: SaisonLogoProps) {
  const branding = usePublicSettingsStore((s) => s.branding)

  const effectiveStandard =
    art === 'msm' && branding?.logo_mode === 'custom' && branding.logo_url
      ? apiUrl(branding.logo_url)
      : standardSrc

  if (art === 'msm' && branding?.season_logo_mode === 'disabled') {
    return (
      <img
        src={effectiveStandard}
        alt={alt}
        className={className}
        onError={onError}
      />
    )
  }

  const useCustomSeasons = art === 'msm' && branding?.season_logo_mode === 'custom'
  const birthday =
    (useCustomSeasons && branding?.season_logos?.birthday ? apiUrl(branding.season_logos.birthday) : '') ||
    seasonAssetFor(art, 'birthday')
  const halloween =
    (useCustomSeasons && branding?.season_logos?.halloween ? apiUrl(branding.season_logos.halloween) : '') ||
    seasonAssetFor(art, 'halloween')
  const christmas =
    (useCustomSeasons && branding?.season_logos?.christmas ? apiUrl(branding.season_logos.christmas) : '') ||
    seasonAssetFor(art, 'christmas')

  return (
    <>
      <img src={effectiveStandard} alt={alt} className={`season-logo-standard ${className}`} onError={onError} />
      <img src={birthday} alt="" aria-hidden="true" loading="lazy" decoding="async" className={`season-logo-birthday ${className}`} />
      <img src={halloween} alt="" aria-hidden="true" loading="lazy" decoding="async" className={`season-logo-halloween ${className}`} />
      <img src={christmas} alt="" aria-hidden="true" loading="lazy" decoding="async" className={`season-logo-christmas ${className}`} />
    </>
  )
}

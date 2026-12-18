import { useEffect } from 'react'

import { apiUrl } from '@/config/api'
import { usePublicSettingsStore } from '@/stores/publicSettingsStore'
import { SaisonHintergrund } from './SaisonHintergrund'
import { useSaison } from './useSaison'

function setLinkHref(selector: string, href: string): void {
  const el = document.querySelector<HTMLLinkElement>(selector)
  if (el && el.getAttribute('href') !== href) {
    el.setAttribute('href', href)
  }
}

/**
 * Zentrale Saison-Wache. Setzt `data-season` auf dem Wurzelelement, haelt
 * Favicon/App-Icon mit Branding und aktiver Saison synchron und bringt die
 * Hintergrund-Animation mit. Alle anderen saisonalen Elemente (Logo, Deko,
 * Farben) lesen nur dieses Attribut.
 *
 * `gekoppelt` ist das Gate fuer Pontis und MSS: nur wer mit dem Panel
 * verbunden ist, bekommt den Server-Stand. Ohne Kopplung bleibt das
 * Standard-Design aktiv, egal was im lokalen Cache steht.
 */
export function SaisonDeko({ gekoppelt = true }: { gekoppelt?: boolean }) {
  const aktiveSaison = useSaison(gekoppelt)
  const branding = usePublicSettingsStore((s) => s.branding)

  useEffect(() => {
    const hatEigenesLogo = branding.logo_mode === 'custom' && Boolean(branding.logo_url)
    const saisonAktiv = Boolean(aktiveSaison) && branding.season_logo_mode !== 'disabled'
    const hatEigenesSaisonLogo =
      saisonAktiv &&
      branding.season_logo_mode === 'custom' &&
      Boolean(aktiveSaison && branding.season_logos?.[aktiveSaison])

    if (!gekoppelt || (!hatEigenesLogo && !saisonAktiv && !hatEigenesSaisonLogo)) {
      setLinkHref('link[rel="icon"][sizes="any"]', '/favicon.ico')
      setLinkHref('link[rel="icon"][sizes="192x192"]', '/pwa-192.png')
      setLinkHref('link[rel="apple-touch-icon"]', '/apple-touch-icon.png')
      return
    }

    const versionRaw =
      (hatEigenesSaisonLogo && aktiveSaison
        ? branding.season_logos[aktiveSaison]
        : hatEigenesLogo
          ? branding.logo_url
          : '') || aktiveSaison || 'default'
    const versionParam = encodeURIComponent(versionRaw.split('v=')[1] || `${aktiveSaison || 'default'}-${branding.season_logo_mode}`)

    setLinkHref(
      'link[rel="icon"][sizes="any"]',
      apiUrl(`/api/settings/public/branding/icon/favicon.ico?v=${versionParam}`),
    )
    setLinkHref(
      'link[rel="icon"][sizes="192x192"]',
      apiUrl(`/api/settings/public/branding/icon/icon-192.png?v=${versionParam}`),
    )
    setLinkHref(
      'link[rel="apple-touch-icon"]',
      apiUrl(`/api/settings/public/branding/icon/apple-touch-icon.png?v=${versionParam}`),
    )
  }, [
    aktiveSaison,
    branding.logo_mode,
    branding.logo_url,
    branding.season_logo_mode,
    branding.season_logos,
    gekoppelt,
  ])

  return <SaisonHintergrund />
}

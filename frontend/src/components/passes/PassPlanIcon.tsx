import { Award } from 'lucide-react'
import { useBildquelle } from '@/hooks/useBildquelle'
import { useReducedMotionUrl } from '@/lib/useReducedMotionUrl'
import freeIcon from '@/assets/pass-icons/free.png'
import plusIcon from '@/assets/pass-icons/plus.png'
import proIcon from '@/assets/pass-icons/pro.png'
import maxIcon from '@/assets/pass-icons/max.png'

const DEFAULT_PASS_ICONS: Record<string, string> = {
  free: freeIcon,
  plus: plusIcon,
  pro: proIcon,
  max: maxIcon,
}

const SIZE_CLASSES = {
  xs: 'h-5 w-5',
  sm: 'h-7 w-7',
  md: 'h-10 w-10',
  lg: 'h-14 w-14',
} as const

const FALLBACK_ICON_CLASSES = {
  xs: 'h-4 w-4',
  sm: 'h-5 w-5',
  md: 'h-5 w-5',
  lg: 'h-7 w-7',
} as const

export interface PassPlanIconProps {
  /** URL eines hochgeladenen Stufen-Icons (oder lokales `blob:`-Preview). */
  iconUrl?: string | null
  /** Slug der Stufe für das mitgelieferte Standard-Icon (`free`, `plus`, `pro`, `max`). */
  planSlug?: string | null
  /** Name der Stufe für Alt-Texte bei nicht-dekorativer Nutzung. */
  planName?: string | null
  size?: keyof typeof SIZE_CLASSES
  className?: string
  iconClassName?: string
  /** `true`, wenn der Stufenname direkt daneben steht (reine Dekoration). */
  decorative?: boolean
}

/**
 * Zeigt das personalisierte Icon einer Pass-Stufe (inkl. animiertem GIF/WebP).
 *
 * Nutzt dieselbe Pipeline wie `Avatar` und `ProfilKopf`:
 * - `useReducedMotionUrl` hängt bei `prefers-reduced-motion: reduce` `?static=1` an.
 * - `useBildquelle` lädt in Web und Tauri-App zuverlässig (inkl. Blob-Fallback & Reconnect).
 * - Fällt sauber auf das mitgelieferte Standard-Icon (`free`/`plus`/`pro`/`max`) oder `Award` zurück.
 */
export function PassPlanIcon({
  iconUrl,
  planSlug,
  planName,
  size = 'md',
  className = '',
  iconClassName = '',
  decorative = false,
}: PassPlanIconProps) {
  const effectiveCustomUrl = useReducedMotionUrl(iconUrl ?? null)
  const {
    quelle: customQuelle,
    fehlgeschlagen: customFehlgeschlagen,
    bildFehler: customBildFehler,
  } = useBildquelle(effectiveCustomUrl)

  const normalizedSlug = (planSlug ?? '').trim().toLowerCase()
  const defaultSrc = normalizedSlug ? DEFAULT_PASS_ICONS[normalizedSlug] ?? null : null
  const showCustom = Boolean(customQuelle) && !customFehlgeschlagen
  const altText = decorative ? '' : (planName ? `${planName} Icon` : 'Pass Icon')

  if (showCustom) {
    return (
      <span
        className={`inline-flex shrink-0 items-center justify-center overflow-hidden ${SIZE_CLASSES[size]} ${className}`}
        aria-hidden={decorative ? 'true' : undefined}
      >
        <img
          src={customQuelle!}
          alt={altText}
          onError={customBildFehler}
          className="h-full w-full object-contain"
          loading="lazy"
        />
      </span>
    )
  }

  if (defaultSrc) {
    return (
      <span
        className={`inline-flex shrink-0 items-center justify-center overflow-hidden ${SIZE_CLASSES[size]} ${className}`}
        aria-hidden={decorative ? 'true' : undefined}
      >
        <img
          src={defaultSrc}
          alt={altText}
          className="h-full w-full object-contain"
          loading="lazy"
        />
      </span>
    )
  }

  return (
    <span
      className={`inline-flex shrink-0 items-center justify-center ${SIZE_CLASSES[size]} ${className}`}
      aria-hidden={decorative ? 'true' : undefined}
    >
      <Award
        className={`${FALLBACK_ICON_CLASSES[size]} ${iconClassName}`}
        aria-hidden="true"
      />
    </span>
  )
}

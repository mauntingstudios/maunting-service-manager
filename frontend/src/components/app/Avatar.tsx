import { User as UserIcon } from 'lucide-react'
import { useBildquelle } from '@/hooks/useBildquelle'
import { useReducedMotionUrl } from '@/lib/useReducedMotionUrl'

export interface AvatarProps {
  src?: string | null
  frameSrc?: string | null
  name?: string | null
  size?: 'xs' | 'sm' | 'md' | 'lg' | 'xl' | '2xl'
  status?: 'online' | 'offline' | 'idle' | 'dnd' | null
  className?: string
  alt?: string
  resolveUrl?: (url: string) => string
}

/**
 * Die Größe sitzt am äußeren Element, und der Kreis füllt es aus.
 *
 * Bis 09/2026 war es umgekehrt: `className` landete außen, `size` maß den Kreis
 * innen. Wer beides setzte — und das taten alle, die etwas Größeres als `xl`
 * brauchten —, bekam einen Kasten in der einen und einen Kreis in der anderen
 * Größe. Der Kreis saß dann oben links statt in der Mitte, und ein Ring, der
 * sich am äußeren Kasten ausrichtete, lag sichtbar daneben. Im Anruf fiel das
 * auf: der pulsierende Ring war 112 Pixel groß, das Bild darin 80.
 *
 * `2xl` gibt es, damit der Anruf keine eigenen Maße mehr erfinden muss.
 */
const sizeClasses = {
  xs: 'h-6 w-6 text-label-sm',
  sm: 'h-8 w-8 text-xs',
  md: 'h-10 w-10 text-sm',
  lg: 'h-12 w-12 text-base font-semibold',
  xl: 'h-20 w-20 text-2xl font-bold',
  '2xl': 'h-28 w-28 text-3xl font-bold',
}

const iconSizes = {
  xs: 'h-3 w-3',
  sm: 'h-4 w-4',
  md: 'h-5 w-5',
  lg: 'h-6 w-6',
  xl: 'h-10 w-10',
  '2xl': 'h-14 w-14',
}

const statusIndicatorSizes = {
  xs: 'h-1.5 w-1.5 -bottom-0.5 -right-0.5 border',
  sm: 'h-2 w-2 bottom-0 right-0 border-2',
  md: 'h-2.5 w-2.5 bottom-0 right-0 border-2',
  lg: 'h-3.5 w-3.5 bottom-0.5 right-0.5 border-2',
  xl: 'h-5 w-5 bottom-1 right-1 border-[3px]',
  '2xl': 'h-6 w-6 bottom-1.5 right-1.5 border-[3px]',
}

const statusColors = {
  online: 'bg-status-success',
  offline: 'bg-on-surface-variant/45',
  idle: 'bg-status-warning',
  dnd: 'bg-status-destructive',
}

export function Avatar({
  src,
  frameSrc,
  name,
  size = 'md',
  status,
  className = '',
  alt,
  resolveUrl,
}: AvatarProps) {
  const { quelle, fehlgeschlagen, bildFehler } = useBildquelle(src ?? null, resolveUrl)
  const effektiverRahmen = useReducedMotionUrl(frameSrc)
  const {
    quelle: rahmenQuelle,
    fehlgeschlagen: rahmenFehlgeschlagen,
    bildFehler: rahmenBildFehler,
  } = useBildquelle(effektiverRahmen, resolveUrl)

  const initials = name
    ? name.trim().slice(0, 2).toUpperCase()
    : ''

  const showImage = Boolean(quelle) && !fehlgeschlagen
  const showFrame = Boolean(rahmenQuelle) && !rahmenFehlgeschlagen

  return (
    <div
      className={`relative inline-flex shrink-0 select-none rounded-full ${sizeClasses[size]} ${className}`}
    >
      <div className="h-full w-full rounded-full flex items-center justify-center overflow-hidden border border-outline-variant/40 bg-surface-container-high text-primary font-medium">
        {showImage ? (
          <img
            src={quelle!}
            alt={alt || name || 'Avatar'}
            onError={bildFehler}
            className="h-full w-full object-cover"
            loading="lazy"
          />
        ) : initials ? (
          <span>{initials}</span>
        ) : (
          <UserIcon className={`${iconSizes[size]} text-on-surface-variant`} aria-hidden="true" />
        )}
      </div>

      {showFrame && (
        <img
          src={rahmenQuelle!}
          alt=""
          aria-hidden="true"
          onError={rahmenBildFehler}
          className="pointer-events-none absolute inset-0 z-[5] h-full w-full object-contain"
        />
      )}

      {status && (
        <span
          className={`absolute z-10 rounded-full border-background ${statusColors[status]} ${statusIndicatorSizes[size]}`}
          aria-label={status}
        />
      )}
    </div>
  )
}

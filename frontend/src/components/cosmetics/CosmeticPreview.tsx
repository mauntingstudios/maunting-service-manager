import { Image as ImageIcon } from 'lucide-react'
import type { CosmeticKind } from '@/api/cosmetics'
import { Avatar } from '@/components/app/Avatar'
import { useBildquelle } from '@/hooks/useBildquelle'
import { useReducedMotionUrl } from '@/lib/useReducedMotionUrl'

export interface CosmeticPreviewProps {
  kind: CosmeticKind | string
  assetUrl?: string | null
  label?: string
  avatarUrl?: string | null
  avatarName?: string | null
  size?: 'sm' | 'md' | 'lg'
  className?: string
}

export function CosmeticPreview({
  kind,
  assetUrl,
  label = '',
  avatarUrl,
  avatarName,
  size = 'md',
  className = '',
}: CosmeticPreviewProps) {
  const effectiveUrl = useReducedMotionUrl(assetUrl)
  const { quelle, fehlgeschlagen, bildFehler } = useBildquelle(
    kind === 'avatar_frame' ? null : effectiveUrl,
  )

  if (kind === 'avatar_frame') {
    const avatarSize = size === 'lg' ? '2xl' : size === 'sm' ? 'md' : 'lg'
    return (
      <Avatar
        src={avatarUrl}
        frameSrc={assetUrl}
        name={avatarName}
        size={avatarSize}
        className={className}
      />
    )
  }

  const dims =
    kind === 'profile_banner'
      ? size === 'lg'
        ? 'w-56 aspect-[15/4]'
        : size === 'sm'
          ? 'w-14 aspect-[15/4]'
          : 'w-44 aspect-[15/4]'
      : size === 'lg'
        ? 'w-52 aspect-video'
        : size === 'sm'
          ? 'w-14 aspect-video'
          : 'w-40 aspect-video'

  return (
    <div
      className={`relative overflow-hidden rounded-xl border border-outline-variant/40 bg-surface-container-high ${dims} ${className}`}
    >
      {quelle && !fehlgeschlagen ? (
        <img
          src={quelle}
          alt={label}
          onError={bildFehler}
          className="h-full w-full object-cover"
          loading="lazy"
        />
      ) : (
        <div className="flex h-full w-full items-center justify-center text-on-surface-variant">
          <ImageIcon className="h-5 w-5" aria-hidden="true" />
        </div>
      )}
    </div>
  )
}

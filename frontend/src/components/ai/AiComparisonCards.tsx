import { useEffect, useMemo, useState } from 'react'
import { Badge } from '@maunting/ui'
import { ExternalLink } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { api } from '@/api/client'
import { useBildquelle } from '@/hooks/useBildquelle'
import { still } from '@/lib/still'

interface ParsedComparisonItem {
  title: string
  subtitle?: string
  badge?: string
  price?: string
  image?: string
  pros: string[]
  cons: string[]
  url?: string
  source?: string
}

const HTTP_URL_RE = /^https?:\/\/\S+$/i
const MAX_CARDS = 6
const MAX_PROS = 4
const MAX_CONS = 2
const MAX_BILD_CACHE = 200
const BILD_HIT_TTL_MS = 15 * 60 * 1000
const BILD_MISS_TTL_MS = 60 * 1000

interface KartenBildCacheEintrag {
  url: string | null
  expiresAt: number
}

const kartenBildCache = new Map<string, KartenBildCacheEintrag>()

function cacheGetEntry(titel: string): KartenBildCacheEintrag | undefined {
  const entry = kartenBildCache.get(titel)
  if (!entry) return undefined
  if (Date.now() > entry.expiresAt) {
    kartenBildCache.delete(titel)
    return undefined
  }
  return entry
}

function cacheSet(titel: string, bildUrl: string | null): void {
  const ttl = bildUrl ? BILD_HIT_TTL_MS : BILD_MISS_TTL_MS
  if (kartenBildCache.size >= MAX_BILD_CACHE && !kartenBildCache.has(titel)) {
    const aeltester = kartenBildCache.keys().next().value
    if (aeltester !== undefined) kartenBildCache.delete(aeltester)
  }
  kartenBildCache.set(titel, { url: bildUrl, expiresAt: Date.now() + ttl })
}

/** Setzt den modulweiten Kartenbild-Cache für isolierte Tests zurück. */
export function resetKartenBildCacheForTests(): void {
  kartenBildCache.clear()
}

function KartenVorschauBild({
  url,
  alt,
  ladenAktiv = false,
}: {
  url?: string
  alt: string
  ladenAktiv?: boolean
}) {
  const pfad = url ? `/browser/suche/bild?u=${encodeURIComponent(url)}` : null
  const { quelle, fehlgeschlagen, bildFehler } = useBildquelle(pfad)

  if (ladenAktiv || (Boolean(url) && !fehlgeschlagen && !quelle)) {
    return (
      <div
        aria-hidden="true"
        className="mb-2.5 h-28 animate-pulse rounded-lg bg-surface-container-low/60"
      />
    )
  }

  if (!url || fehlgeschlagen || !quelle) {
    return null
  }

  return (
    <div className="mb-2.5 flex h-28 items-center justify-center overflow-hidden rounded-lg bg-white/90 p-2">
      <img
        src={quelle}
        alt={alt}
        loading="lazy"
        decoding="async"
        onError={bildFehler}
        className="h-full w-full object-contain"
      />
    </div>
  )
}

function cleanText(value: unknown, maxLen: number): string | undefined {
  if (typeof value !== 'string') return undefined
  const trimmed = value.trim()
  return trimmed ? trimmed.slice(0, maxLen) : undefined
}

function cleanHttpUrl(value: unknown): string | undefined {
  if (typeof value !== 'string') return undefined
  const trimmed = value.trim()
  if (!HTTP_URL_RE.test(trimmed)) return undefined
  try {
    const parsed = new URL(trimmed)
    return parsed.protocol === 'http:' || parsed.protocol === 'https:' ? trimmed : undefined
  } catch {
    return undefined
  }
}

function cleanStringList(value: unknown, maxItems: number): string[] {
  if (!Array.isArray(value)) return []
  const out: string[] = []
  for (const entry of value) {
    if (out.length >= maxItems) break
    const text = cleanText(entry, 160)
    if (text) out.push(text)
  }
  return out
}

const COMPARISON_KEYS = ['subtitle', 'badge', 'price', 'image', 'pros', 'cons', 'url', 'source'] as const
const STREAM_ITEMS_START_RE = /^\s*\{\s*"items"\s*:\s*\[/
const STREAM_TITLE_RE = /"title"\s*:\s*"/
const STREAM_CARD_FIELD_RE = /"(?:subtitle|badge|price|pros|cons|source)"\s*:/

function hasComparisonShape(rawEntry: unknown): boolean {
  if (!rawEntry || typeof rawEntry !== 'object' || Array.isArray(rawEntry)) return false
  const record = rawEntry as Record<string, unknown>
  if (!cleanText(record.title, 160)) return false
  if (Array.isArray(record.pros) || Array.isArray(record.cons)) return true
  if (cleanText(record.price, 64) || cleanText(record.badge, 48)) return true
  let hits = 0
  for (const key of COMPARISON_KEYS) {
    if (key in record && record[key] !== undefined && record[key] !== null && record[key] !== '') {
      hits += 1
    }
  }
  return hits >= 2
}

/**
 * Erkennt, ob ein ```json-Codeblock fachlich eine Produkt-/Vergleichskarten-Liste
 * enthält (statt normaler JSON-Antworten oder Code-Beispiele).
 */
export function istVergleichsJsonPayload(raw: string, streaming = false): boolean {
  const trimmed = raw.trim()
  if (!trimmed) return false

  try {
    const parsed: unknown = JSON.parse(trimmed)
    const rawList = Array.isArray(parsed)
      ? parsed
      : parsed && typeof parsed === 'object' && Array.isArray((parsed as { items?: unknown }).items)
        ? (parsed as { items: unknown[] }).items
        : null
    if (!rawList || rawList.length === 0) return false
    return rawList.some(hasComparisonShape)
  } catch {
    if (!streaming) return false
    return (
      STREAM_ITEMS_START_RE.test(trimmed) &&
      STREAM_TITLE_RE.test(trimmed) &&
      STREAM_CARD_FIELD_RE.test(trimmed)
    )
  }
}

function parseComparisonItems(raw: string): ParsedComparisonItem[] | null {
  const trimmed = raw.trim()
  if (!trimmed) return null

  let parsed: unknown
  try {
    parsed = JSON.parse(trimmed)
  } catch {
    return null
  }

  let rawList: unknown[] | null = null
  if (Array.isArray(parsed)) {
    rawList = parsed
  } else if (parsed && typeof parsed === 'object' && Array.isArray((parsed as { items?: unknown }).items)) {
    rawList = (parsed as { items: unknown[] }).items
  }
  if (!rawList) return null

  const items: ParsedComparisonItem[] = []
  for (const entry of rawList) {
    if (items.length >= MAX_CARDS) break
    if (!entry || typeof entry !== 'object' || Array.isArray(entry)) continue
    const record = entry as Record<string, unknown>
    const title = cleanText(record.title, 160)
    if (!title) continue

    items.push({
      title,
      subtitle: cleanText(record.subtitle, 200),
      badge: cleanText(record.badge, 48),
      price: cleanText(record.price, 64),
      image: cleanHttpUrl(record.image),
      pros: cleanStringList(record.pros, MAX_PROS),
      cons: cleanStringList(record.cons, MAX_CONS),
      url: cleanHttpUrl(record.url),
      source: cleanText(record.source, 80),
    })
  }

  return items
}

/**
 * Rendert generische ```cards / ```comparison JSON-Bloecke als ruhige
 * Vergleichskarten mit datenschutzkonformen Proxy-Vorschaubildern (`SuchBild`).
 */
export function AiComparisonCards({ raw, streaming = false }: { raw: string; streaming?: boolean }) {
  const { t } = useTranslation()
  const items = useMemo(() => parseComparisonItems(raw), [raw])
  const [aufgeloesteBilder, setAufgeloesteBilder] = useState<Record<string, string | null>>({})
  const [ladendeTitel, setLadendeTitel] = useState<Set<string>>(() => new Set())

  useEffect(() => {
    if (streaming || !items || items.length === 0) return

    const fehlende: string[] = []
    const gesehen = new Set<string>()
    for (const item of items) {
      if (item.image || cacheGetEntry(item.title) !== undefined || gesehen.has(item.title)) continue
      gesehen.add(item.title)
      fehlende.push(item.title)
    }
    if (fehlende.length === 0) return

    let cancelled = false
    setLadendeTitel(new Set(fehlende))
    api<{ bilder?: Record<string, string | null> }>('/browser/suche/kartenbilder', {
      method: 'POST',
      body: JSON.stringify({ titel: fehlende }),
    })
      .then((res) => {
        if (cancelled) return
        const roheBilder = res?.bilder ?? {}
        const bereinigt: Record<string, string | null> = {}
        for (const titel of fehlende) {
          const valid = cleanHttpUrl(roheBilder[titel]) ?? null
          cacheSet(titel, valid)
          bereinigt[titel] = valid
        }
        setAufgeloesteBilder((prev) => ({ ...prev, ...bereinigt }))
        setLadendeTitel(new Set())
      })
      .catch((err) => {
        if (cancelled) return
        still(err, 'AiComparisonCards.kartenbilder')
        setLadendeTitel(new Set())
      })

    return () => {
      cancelled = true
      setLadendeTitel(new Set())
    }
  }, [items, streaming])

  if (!items || items.length === 0) {
    if (streaming) {
      return (
        <div
          className="my-3 rounded-xl border border-outline-variant/40 bg-surface-container/60 p-3 text-xs text-on-surface-variant"
          role="status"
        >
          {t('ai.comparison.loading')}
        </div>
      )
    }
    return null
  }

  return (
    <div className="my-3 grid gap-3 sm:grid-cols-2">
      {items.map((item, idx) => {
        const cached = cacheGetEntry(item.title)
        const bildUrl = item.image ?? aufgeloesteBilder[item.title] ?? cached?.url ?? undefined
        const ladenAktiv = !streaming && !item.image && ladendeTitel.has(item.title)
        return (
        <article
          key={`${item.title}-${idx}`}
          className="flex flex-col rounded-xl border border-outline-variant/40 bg-surface-container/60 p-3"
        >
          <KartenVorschauBild url={bildUrl} alt={item.title} ladenAktiv={ladenAktiv} />

          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0 flex-1">
              <h4 className="font-headline text-sm font-semibold leading-snug text-on-surface">
                {item.title}
              </h4>
              {item.subtitle && (
                <p className="mt-0.5 text-xs text-on-surface-variant">{item.subtitle}</p>
              )}
            </div>
            {item.badge && (
              <Badge variant="info" className="shrink-0">
                {item.badge}
              </Badge>
            )}
          </div>

          {item.price && (
            <p className="mt-1.5 text-sm font-semibold text-primary">{item.price}</p>
          )}

          {item.pros.length > 0 && (
            <ul aria-label={t('ai.comparison.prosLabel')} className="mt-2 space-y-1">
              {item.pros.map((pro, pIdx) => (
                <li key={pIdx} className="flex items-start gap-1.5 text-xs text-on-surface">
                  <span className="font-semibold text-status-success" aria-hidden="true">+</span>
                  <span>{pro}</span>
                </li>
              ))}
            </ul>
          )}

          {item.cons.length > 0 && (
            <ul aria-label={t('ai.comparison.consLabel')} className="mt-2 space-y-1">
              {item.cons.map((con, cIdx) => (
                <li key={cIdx} className="flex items-start gap-1.5 text-xs text-on-surface-variant">
                  <span className="font-semibold text-status-destructive" aria-hidden="true">-</span>
                  <span>{con}</span>
                </li>
              ))}
            </ul>
          )}

          {item.url && (
            <a
              href={item.url}
              target="_blank"
              rel="noopener noreferrer"
              className="mt-auto inline-flex items-center gap-1 pt-2.5 text-xs font-medium text-primary hover:underline"
            >
              <span>{item.source ?? t('ai.comparison.openSource')}</span>
              <ExternalLink className="h-3 w-3 shrink-0" aria-hidden="true" />
            </a>
          )}
        </article>
        )
      })}
    </div>
  )
}

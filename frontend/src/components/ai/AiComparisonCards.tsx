import { useMemo } from 'react'
import { Badge } from '@maunting/ui'
import { ExternalLink, Package } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { SuchBild } from '@/browser/seite/SuchBild'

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
      {items.map((item, idx) => (
        <article
          key={`${item.title}-${idx}`}
          className="flex flex-col rounded-xl border border-outline-variant/40 bg-surface-container/60 p-3"
        >
          <div className="mb-2.5 flex h-28 items-center justify-center overflow-hidden rounded-lg bg-surface-container-low/60 p-2">
            <SuchBild
              url={item.image}
              alt={item.title}
              className="h-full w-full object-contain"
              fallback={<Package className="h-7 w-7 text-on-surface-variant/50" aria-hidden="true" />}
            />
          </div>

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
      ))}
    </div>
  )
}

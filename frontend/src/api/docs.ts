import { api, apiStream, SanitizedApiError } from '@/api/client'
import { apiUrl } from '@/config/api'

export type DocRole = 'viewer' | 'commenter' | 'editor'
export type ShareRole = 'viewer' | 'commenter'

export interface DocSummary {
  uid: string
  title: string
  folder_uid: string | null
  icon?: string | null
  team_id: number
  team_name: string | null
  role: DocRole
  can_edit: boolean
  can_comment: boolean
  can_manage: boolean
  rev: number
  archived: boolean
  deleted: boolean
  content_truncated: boolean
  updated_at: string
  last_edited_at: string
  owner: string | null
}

export interface DocDetail extends DocSummary {
  default_role: DocRole
  schema_version: number
  shared: boolean
  share_role: ShareRole | null
  share_expires_at: string | null
}

export interface DocFolder {
  uid: string
  name: string
  parent_uid: string | null
  team_id: number
  created_at: string
}

export interface DocComment {
  uid: string
  parent_uid: string | null
  body: string
  anchor: { quote?: string; from?: unknown; to?: unknown } | null
  status: 'open' | 'resolved'
  author: string | null
  author_user_id: number | null
  created_at: string
  updated_at: string
}

export interface DocRevision {
  rev: number
  reason: string
  label: string | null
  preview: string
  size_bytes: number
  author: string | null
  author_kind: 'user' | 'ai' | 'system'
  ai_run_id: string | null
  created_at: string
}

export interface DocMemberRow {
  user_id: number
  username: string
  role: DocRole | null
  effective_role: DocRole
  source: 'manual' | 'team'
  is_team_owner: boolean
  is_doc_owner: boolean
}

export type DocPendingOp =
  | 'append'
  | 'replace_block'
  | 'insert_before'
  | 'insert_after'
  | 'append_to_section'
  | 'replace_text'
  | 'delete_block'

export interface DocPendingEditPart {
  op: DocPendingOp
  summary: string | null
  target: {
    index: number | null
    fingerprint: string | null
  }
}

export interface DocPendingEdit {
  uid: string
  operation: 'append' | 'replace_block' | 'batch'
  status: 'pending' | 'applying' | 'stale'
  summary: string | null
  anchor_quote: string | null
  edits?: DocPendingEditPart[] | null
  created_at: string
  expires_at: string
}

export interface DocPendingPreviewPart {
  index: number
  op: DocPendingOp
  html: string
  target_index: number | null
  target_fingerprint: string | null
}

export interface DocPendingPreview {
  uid: string
  html: string
  previews?: DocPendingPreviewPart[] | null
  target_block: string | null
  target_index: number | null
}

export interface DocPendingView extends DocPendingEdit {
  html?: string
  previews?: DocPendingPreviewPart[] | null
  target_block?: string | null
  target_index?: number | null
  stale?: boolean
}

export interface CollabToken {
  url: string
  token: string
  expires_at: string
  readonly: boolean
  role: DocRole
  rev: number
}

export interface DocsStorageSummary {
  used_bytes: number
  quota_bytes: number | null
  docs_storage_mb: number | null
  unlimited: boolean
  source: string
}

export interface DocsStatus {
  enabled: boolean
  sidecar_ok: boolean
  sidecar_version: string | null
  can_edit?: boolean
  storage?: DocsStorageSummary
  limits: Record<string, number>
}

function query(params: Record<string, string | number | boolean | null | undefined>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue
    search.set(key, String(value))
  }
  const text = search.toString()
  return text ? `?${text}` : ''
}

/**
 * Liste ohne Suche. Die Suche nutzt `DocSearchResult`: Sie blättert nicht,
 * sondern nennt Suchtiefe und Kürzung.
 */
export interface DocListe {
  items: DocSummary[]
  /** Opaker Stand für die nächste Seite; `null` heißt: nichts mehr dahinter. */
  next_cursor: string | null
}

/**
 * Ein alter Server liefert noch die nackte Liste. Der Client darf daran nicht
 * scheitern, sonst bricht die Dokumentliste in der Uebergangszeit.
 */
function alsListe(daten: unknown): DocListe {
  if (Array.isArray(daten)) {
    return { items: daten as DocSummary[], next_cursor: null }
  }
  const eintrag = (daten ?? {}) as Partial<DocListe>
  return {
    items: Array.isArray(eintrag.items) ? eintrag.items : [],
    next_cursor: eintrag.next_cursor ?? null,
  }
}

export async function listDocuments(params: {
  teamId?: number | null
  folderUid?: string | null
  archived?: boolean
  trash?: boolean
  member?: string
  limit?: number
  cursor?: string | null
} = {}): Promise<DocListe> {
  return alsListe(
    await api<DocListe | DocSummary[]>(
      `/docs${query({
        team_id: params.teamId ?? undefined,
        folder_uid: params.folderUid ?? undefined,
        archived: params.archived || undefined,
        trash: params.trash || undefined,
        member: params.member,
        limit: params.limit,
        cursor: params.cursor ?? undefined,
      })}`,
    ),
  )
}

export interface DocSearchResult {
  items: DocSummary[]
  /** Wie viele der jüngsten Dokumente durchsucht wurden (Grenze: 200). */
  searched: number
  /** Ob ältere Dokumente außerhalb der Suche blieben. */
  truncated: boolean
}

/**
 * Sucht in den jüngsten Dokumenten. Der Server durchsucht höchstens die 200
 * jüngsten und sagt über `truncated`, wenn ältere außen vor blieben — statt
 * still zu schweigen.
 */
export async function searchDocuments(params: {
  search: string
  limit?: number
}): Promise<DocSearchResult> {
  const daten = await api<DocSearchResult | DocSummary[]>(
    `/docs${query({ search: params.search, limit: params.limit })}`,
  )
  if (Array.isArray(daten)) {
    return { items: daten, searched: daten.length, truncated: false }
  }
  return {
    items: Array.isArray(daten?.items) ? daten.items : [],
    searched: typeof daten?.searched === 'number' ? daten.searched : 0,
    truncated: Boolean(daten?.truncated),
  }
}

export function getDocument(uid: string): Promise<DocDetail> {
  return api<DocDetail>(`/docs/${encodeURIComponent(uid)}`)
}

export function createDocument(input: { teamId?: number | null; folderUid?: string | null; title?: string } = {}): Promise<DocDetail> {
  return api<DocDetail>('/docs', {
    method: 'POST',
    body: JSON.stringify({
      team_id: input.teamId ?? null,
      folder_uid: input.folderUid ?? null,
      title: input.title ?? null,
    }),
  })
}

export function updateDocument(
  uid: string,
  input: Partial<Pick<DocDetail, 'title' | 'archived'>> & {
    icon?: string | null
    folder_uid?: string | null
    default_role?: DocRole
    team_id?: number
  },
): Promise<DocDetail> {
  return api<DocDetail>(`/docs/${encodeURIComponent(uid)}`, {
    method: 'PATCH',
    body: JSON.stringify(input),
  })
}

export function trashDocument(uid: string): Promise<{ ok: boolean }> {
  return api(`/docs/${encodeURIComponent(uid)}`, { method: 'DELETE' })
}

export function restoreDocument(uid: string): Promise<DocDetail> {
  return api(`/docs/${encodeURIComponent(uid)}/restore`, { method: 'POST' })
}

export function deleteDocumentPermanent(uid: string): Promise<{ ok: boolean }> {
  return api(`/docs/${encodeURIComponent(uid)}/permanent`, { method: 'DELETE' })
}

export function duplicateDocument(uid: string): Promise<DocDetail> {
  return api(`/docs/${encodeURIComponent(uid)}/duplicate`, { method: 'POST' })
}

export function listFolders(teamId?: number | null): Promise<DocFolder[]> {
  return api<DocFolder[]>(`/docs/folders${query({ team_id: teamId ?? undefined })}`)
}

export function createFolder(input: { teamId?: number | null; parentUid?: string | null; name: string }): Promise<DocFolder> {
  return api<DocFolder>('/docs/folders', {
    method: 'POST',
    body: JSON.stringify({
      team_id: input.teamId ?? null,
      parent_uid: input.parentUid ?? null,
      name: input.name,
    }),
  })
}

export function updateFolder(uid: string, input: { name?: string; parentUid?: string | null }): Promise<DocFolder> {
  return api<DocFolder>(`/docs/folders/${encodeURIComponent(uid)}`, {
    method: 'PATCH',
    body: JSON.stringify({ name: input.name, parent_uid: input.parentUid }),
  })
}

export function deleteFolder(uid: string): Promise<{ ok: boolean }> {
  return api(`/docs/folders/${encodeURIComponent(uid)}`, { method: 'DELETE' })
}

export function listMembers(uid: string): Promise<DocMemberRow[]> {
  return api<DocMemberRow[]>(`/docs/${encodeURIComponent(uid)}/members`)
}

export function putMember(uid: string, userId: number, role: DocRole): Promise<{ ok: boolean }> {
  return api(`/docs/${encodeURIComponent(uid)}/members/${userId}`, {
    method: 'PUT',
    body: JSON.stringify({ role }),
  })
}

export function deleteMember(uid: string, userId: number): Promise<{ ok: boolean }> {
  return api(`/docs/${encodeURIComponent(uid)}/members/${userId}`, { method: 'DELETE' })
}

export function createShare(uid: string, role: ShareRole, expiresInDays = 7): Promise<{ url: string; role: ShareRole; expires_at: string }> {
  return api(`/docs/${encodeURIComponent(uid)}/share`, {
    method: 'POST',
    body: JSON.stringify({ role, expires_in_days: expiresInDays }),
  })
}

export function deleteShare(uid: string): Promise<{ ok: boolean }> {
  return api(`/docs/${encodeURIComponent(uid)}/share`, { method: 'DELETE' })
}

export function claimShare(token: string): Promise<DocDetail> {
  // Das Token steht im Body, nie im Pfad (Befund 50).
  return api('/docs/shared/claim', { method: 'POST', body: JSON.stringify({ token }) })
}

export function listComments(uid: string, status?: 'open' | 'resolved'): Promise<DocComment[]> {
  return api(`/docs/${encodeURIComponent(uid)}/comments${query({ status })}`)
}

export function createComment(
  uid: string,
  body: string,
  parentUid?: string | null,
  anchor?: DocComment['anchor'],
): Promise<{ uid: string }> {
  return api(`/docs/${encodeURIComponent(uid)}/comments`, {
    method: 'POST',
    body: JSON.stringify({ body, parent_uid: parentUid ?? null, anchor: anchor ?? null }),
  })
}

export function updateComment(
  uid: string,
  commentUid: string,
  input: { body?: string; status?: 'open' | 'resolved' },
): Promise<{ ok: boolean }> {
  return api(`/docs/${encodeURIComponent(uid)}/comments/${encodeURIComponent(commentUid)}`, {
    method: 'PATCH',
    body: JSON.stringify(input),
  })
}

export function deleteComment(uid: string, commentUid: string): Promise<{ ok: boolean }> {
  return api(`/docs/${encodeURIComponent(uid)}/comments/${encodeURIComponent(commentUid)}`, {
    method: 'DELETE',
  })
}

export function listRevisions(uid: string): Promise<DocRevision[]> {
  return api(`/docs/${encodeURIComponent(uid)}/revisions`)
}

export function createRevision(uid: string, label?: string): Promise<{ rev: number }> {
  return api(`/docs/${encodeURIComponent(uid)}/revisions`, {
    method: 'POST',
    body: JSON.stringify({ label: label ?? null }),
  })
}

export function restoreRevision(uid: string, rev: number): Promise<{ rev: number }> {
  return api(`/docs/${encodeURIComponent(uid)}/revisions/${rev}/restore`, { method: 'POST' })
}

export function undoAiEdit(uid: string): Promise<{ rev: number; undone: boolean }> {
  return api(`/docs/${encodeURIComponent(uid)}/ai-undo`, { method: 'POST' })
}

export function listPendingEdits(uid: string): Promise<{ pending_edits: DocPendingEdit[] }> {
  return api(`/docs/${encodeURIComponent(uid)}/pending-edits`)
}

export function previewPendingEdit(uid: string, pendingUid: string): Promise<DocPendingPreview> {
  return api(
    `/docs/${encodeURIComponent(uid)}/pending-edits/${encodeURIComponent(pendingUid)}/preview`,
  )
}

export function applyPendingEdit(uid: string, pendingUid: string): Promise<{ rev: number }> {
  return api(
    `/docs/${encodeURIComponent(uid)}/pending-edits/${encodeURIComponent(pendingUid)}/apply`,
    { method: 'POST' },
  )
}

export function rejectPendingEdit(uid: string, pendingUid: string): Promise<{ rejected: boolean }> {
  return api(
    `/docs/${encodeURIComponent(uid)}/pending-edits/${encodeURIComponent(pendingUid)}/reject`,
    { method: 'POST' },
  )
}

export function getCollabToken(uid: string): Promise<CollabToken> {
  return api(`/docs/${encodeURIComponent(uid)}/collab-token`, { method: 'POST' })
}

export function getDocsStatus(): Promise<DocsStatus> {
  return api('/docs/status')
}

async function sha256Hex(bytes: ArrayBuffer): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', bytes)
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('')
}

function arrayBufferToBase64(bytes: ArrayBuffer): string {
  let binary = ''
  const view = new Uint8Array(bytes)
  const chunk = 0x8000
  for (let i = 0; i < view.length; i += chunk) {
    binary += String.fromCharCode(...view.subarray(i, i + chunk))
  }
  return btoa(binary)
}

/** Upload-Grenzen des Servers (`status.limits`) — der Aufrufer reicht sie
 * herein, wenn er den Status schon haelt; sonst laedt `uploadAsset` ihn. */
export interface UploadGrenzen {
  assetBytes: number
  assetsPerDoc: number
}

export function grenzenAusStatus(status: DocsStatus): UploadGrenzen {
  return {
    assetBytes: status.limits['asset_bytes'] ?? 4 * 1024 * 1024,
    assetsPerDoc: status.limits['assets_per_doc'] ?? 100,
  }
}

/** MIME-Allowlist des Servers (`ERLAUBTE_ASSET_MIMES`) — der Client lehnt
 * frueh ab, der Server bleibt massgeblich. */
const ERLAUBTE_UPLOAD_MIMES = new Set([
  'image/png',
  'image/jpeg',
  'image/gif',
  'image/webp',
  'image/avif',
  'application/pdf',
])

export async function uploadAsset(
  uid: string,
  file: File,
  optionen?: { grenzen?: UploadGrenzen; anzahlAssets?: number },
): Promise<{ asset_uid: string; signed_url: string; expires_at: string }> {
  // Grenzen VOR dem Lesen pruefen: Eine zu grosse Datei darf nie als
  // ArrayBuffer in den Speicher (Befund 32). Die Fehler tragen die
  // Server-Codes, damit die Anzeige dieselbe Sprache spricht.
  const grenzen = optionen?.grenzen ?? grenzenAusStatus(await getDocsStatus())
  const mime = file.type || 'application/octet-stream'
  if (!ERLAUBTE_UPLOAD_MIMES.has(mime)) {
    throw new SanitizedApiError('Dateityp ist nicht erlaubt', {
      status: 422,
      code: 'DOC_INVALID_MIME',
    })
  }
  if (file.size > grenzen.assetBytes) {
    throw new SanitizedApiError('Anhang ist zu gross', {
      status: 413,
      code: 'ASSET_BYTES_EXCEEDED',
    })
  }
  if (optionen?.anzahlAssets !== undefined && optionen.anzahlAssets >= grenzen.assetsPerDoc) {
    throw new SanitizedApiError('Anhangsgrenze erreicht', {
      status: 413,
      code: 'ASSET_QUOTA_EXCEEDED',
    })
  }
  const buffer = await file.arrayBuffer()
  const sha256 = await sha256Hex(buffer)
  return api(`/docs/${encodeURIComponent(uid)}/assets`, {
    method: 'POST',
    body: JSON.stringify({
      file_name: file.name,
      mime: file.type || 'application/octet-stream',
      data_base64: arrayBufferToBase64(buffer),
      sha256,
    }),
  })
}

export function assetUrl(signedUrl: string): string {
  return apiUrl(signedUrl)
}

export function getAssetSignedUrl(
  uid: string,
  assetUid: string,
  ttl = 3600,
): Promise<{ signed_url: string; expires_at: string }> {
  return api(
    `/docs/${encodeURIComponent(uid)}/assets/${encodeURIComponent(assetUid)}/signed-url?ttl=${ttl}`,
  )
}

export async function downloadExport(
  uid: string,
  format: 'html' | 'md' | 'txt',
  rev?: number,
): Promise<{ blob: Blob; filename: string }> {
  const response = await apiStream(
    `/docs/${encodeURIComponent(uid)}/export${query({ format, rev })}`,
    { method: 'GET' },
  )
  const blob = await response.blob()
  return {
    blob,
    filename: `dokument-${uid.slice(0, 8)}.${format === 'md' ? 'md' : format}`,
  }
}

export function docsErrorCode(error: unknown): string | null {
  if (error instanceof SanitizedApiError) return error.code ?? null
  return null
}

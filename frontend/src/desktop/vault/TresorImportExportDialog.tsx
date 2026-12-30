/**
 * TresorImportExportDialog: Lokaler JSON/CSV-Export und Import (MSM-JSON,
 * Bitwarden-JSON inkl. Ordner & TOTP, sowie CSV) für den geöffneten Tresor.
 */
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AlertTriangle, CheckCircle2, Download, FileJson, FileSpreadsheet, Upload } from 'lucide-react'
import { Button, Dialog, DialogContent, DialogHeader, DialogTitle } from '@maunting/ui'
import { inDerApp } from '@/services/passkeyService'
import { blobTeile, inDerAppSpeichern } from '@/lib/geraetSpeichern'
import { blobHerunterladen } from '@/lib/herunterladen'
import { istBekannteKategorie, istPasswortKategorie, type VaultItem, type VaultKategorie } from './vaultEintrag'

export interface ImportierterEintrag {
  service: string
  username: string
  password: string
  url?: string
  notes?: string
  totpSecret?: string
  ordnerName?: string
  category?: VaultKategorie
}

export interface TresorImportExportDialogProps {
  offen: boolean
  items: VaultItem[]
  onSchliessen: () => void
  onImportieren: (eintraege: ImportierterEintrag[]) => Promise<number>
  onErfolgMeldung?: (text: string) => void
  onFehlerMeldung?: (text: string) => void
}

const MAX_IMPORT_BYTES = 10 * 1024 * 1024
const MAX_IMPORT_EINTRAEGE = 10_000
const IMPORT_KATEGORIEN = new Set<VaultKategorie>(['login', 'authenticator', 'secure_note'])

function alsText(wert: unknown): string {
  return typeof wert === 'string' ? wert : ''
}

function csvZelle(wert: string | undefined, gegenFormel = true): string {
  let text = String(wert ?? '')
  if (gegenFormel && /^[=+\-@\t\r]/.test(text)) {
    text = `'${text}`
  }
  return `"${text.replace(/"/g, '""')}"`
}

/** RFC-4180 CSV-Parser (kompatibel mit Anführungszeichen, Kommas und Umbrüchen in Zellen). */
export function parseCsvZeilen(text: string): string[][] {
  const ergebnis: string[][] = []
  let zeile: string[] = []
  let zelle = ''
  let inQuotes = false
  const bereinigt = text.replace(/^\uFEFF/, '')

  for (let i = 0; i < bereinigt.length; i++) {
    const ch = bereinigt[i]
    if (inQuotes) {
      if (ch === '"') {
        if (bereinigt[i + 1] === '"') {
          zelle += '"'
          i++
        } else {
          inQuotes = false
        }
      } else {
        zelle += ch
      }
      continue
    }

    if (ch === '"' && zelle.length === 0) {
      inQuotes = true
    } else if (ch === ',') {
      zeile.push(zelle)
      zelle = ''
    } else if (ch === '\r') {
      if (bereinigt[i + 1] === '\n') i++
      zeile.push(zelle)
      zelle = ''
      if (zeile.some((feld) => feld.length > 0)) ergebnis.push(zeile)
      zeile = []
    } else if (ch === '\n') {
      zeile.push(zelle)
      zelle = ''
      if (zeile.some((feld) => feld.length > 0)) ergebnis.push(zeile)
      zeile = []
    } else {
      zelle += ch
    }
  }

  if (inQuotes) {
    throw new Error('Ungeschlossenes Anführungszeichen in CSV-Datei.')
  }

  zeile.push(zelle)
  if (zeile.some((feld) => feld.length > 0)) ergebnis.push(zeile)
  return ergebnis
}

/** Liest MSM-JSON, Bitwarden-JSON oder CSV (MSM / Bitwarden) in eine einheitliche Liste. */
export function parseImportDatei(dateiname: string, inhalt: string): ImportierterEintrag[] {
  const getrimmt = inhalt.replace(/^\uFEFF/, '').trim()
  if (!getrimmt) return []

  const lowerName = dateiname.toLowerCase()
  const istJsonEndung = lowerName.endsWith('.json')
  const istCsv =
    !istJsonEndung &&
    (lowerName.endsWith('.csv') || (!getrimmt.startsWith('{') && !getrimmt.startsWith('[')))

  if (istCsv) {
    const zeilen = parseCsvZeilen(getrimmt)
    if (zeilen.length < 2) return []
    const kopf = zeilen[0].map((spalte) => spalte.trim().toLowerCase())
    const finde = (satz: string[], namen: string[], trimmen = true): string => {
      for (const name of namen) {
        const idx = kopf.indexOf(name)
        if (idx >= 0 && idx < satz.length) {
          return trimmen ? satz[idx].trim() : satz[idx]
        }
      }
      return ''
    }

    const ergebnis: ImportierterEintrag[] = []
    for (let i = 1; i < zeilen.length; i++) {
      if (ergebnis.length >= MAX_IMPORT_EINTRAEGE) break
      const satz = zeilen[i]
      const service = finde(satz, ['service', 'name', 'title'])
      if (!service) continue
      const typRoh = finde(satz, ['category', 'type']).toLowerCase()
      let category: VaultKategorie = 'login'
      if (typRoh === 'note' || typRoh === 'secure_note' || typRoh === 'secure note') {
        category = 'secure_note'
      } else if (typRoh === 'card' || typRoh === 'identity' || typRoh === 'ordner' || typRoh === 'album' || typRoh === 'datei' || typRoh === 'zahlung') {
        continue
      } else if (istBekannteKategorie(typRoh) && IMPORT_KATEGORIEN.has(typRoh as VaultKategorie)) {
        category = typRoh as VaultKategorie
      }
      const ordnerName = finde(satz, ['ordner', 'folder'])
      const url = finde(satz, ['url', 'login_uri', 'uri'])
      const notes = finde(satz, ['notes', 'notizen'], false)
      const totpSecret = finde(satz, ['totpsecret', 'login_totp', 'totp'])
      ergebnis.push({
        service,
        username: finde(satz, ['username', 'login_username', 'login']),
        password: finde(satz, ['password', 'login_password'], false),
        url: url || undefined,
        notes: notes || undefined,
        totpSecret: totpSecret || undefined,
        ordnerName: ordnerName || undefined,
        category,
      })
    }
    return ergebnis
  }

  const roh = JSON.parse(getrimmt) as unknown
  const ordnerNamen = new Map<string, string>()
  let liste: unknown[] = []

  if (Array.isArray(roh)) {
    liste = roh
  } else if (roh && typeof roh === 'object') {
    const obj = roh as { folders?: unknown[]; items?: unknown[] }
    if (Array.isArray(obj.folders)) {
      for (const f of obj.folders) {
        if (f && typeof f === 'object') {
          const rec = f as Record<string, unknown>
          const id = typeof rec.id === 'string' ? rec.id : ''
          const name = typeof rec.name === 'string' ? rec.name.trim() : ''
          if (id && name) ordnerNamen.set(id, name)
        }
      }
    }
    if (Array.isArray(obj.items)) {
      liste = obj.items
    }
  }

  const vorbereitet: ImportierterEintrag[] = []
  for (const element of liste) {
    if (vorbereitet.length >= MAX_IMPORT_EINTRAEGE) break
    if (!element || typeof element !== 'object') continue
    const satz = element as Record<string, unknown>

    // Bitwarden-Item erkennen (`login`-Objekt oder numerisches `type`)
    const bwLogin = satz.login && typeof satz.login === 'object' ? (satz.login as Record<string, unknown>) : null
    const service = (alsText(satz.service) || alsText(satz.name) || alsText(satz.title)).trim()
    if (!service) continue

    const bwTyp = typeof satz.type === 'number' ? satz.type : null
    const rohKategorie = alsText(satz.category)
    let category: VaultKategorie = 'login'
    if (bwTyp === 2) {
      category = 'secure_note'
    } else if (bwTyp === 1) {
      category = 'login'
    } else if (bwTyp !== null) {
      // Bitwarden-Karten/Identitäten (Typ 3/4) enthalten keine unterstützten Login-/Notiz-Strukturen.
      continue
    } else if (istBekannteKategorie(rohKategorie) && IMPORT_KATEGORIEN.has(rohKategorie as VaultKategorie)) {
      category = rohKategorie as VaultKategorie
    } else if (rohKategorie) {
      continue
    }

    const uris = bwLogin && Array.isArray(bwLogin.uris) ? (bwLogin.uris as Array<Record<string, unknown>>) : []
    const ersteUri = uris.find((u) => typeof u?.uri === 'string' && u.uri.trim())?.uri
    const url = alsText(satz.url) || alsText(ersteUri)
    const username = bwLogin ? alsText(bwLogin.username) : (alsText(satz.username) || alsText(satz.login))
    const password = bwLogin ? alsText(bwLogin.password) : alsText(satz.password)
    const totpSecret = (bwLogin ? alsText(bwLogin.totp) : alsText(satz.totpSecret)).trim() || undefined
    const notes = alsText(satz.notes) || undefined
    const folderId = typeof satz.folderId === 'string' ? satz.folderId : ''
    const ordnerName =
      (typeof satz.ordner === 'string' && satz.ordner.trim()) ||
      (folderId ? ordnerNamen.get(folderId) : undefined) ||
      undefined

    vorbereitet.push({
      service,
      username,
      password,
      url: url || undefined,
      notes,
      totpSecret,
      ordnerName,
      category,
    })
  }
  return vorbereitet
}

export function TresorImportExportDialog({
  offen,
  items,
  onSchliessen,
  onImportieren,
  onErfolgMeldung,
  onFehlerMeldung,
}: TresorImportExportDialogProps) {
  const { t } = useTranslation()
  const dateiRef = useRef<HTMLInputElement | null>(null)
  const [importLaeuft, setImportLaeuft] = useState(false)
  const [exportLaeuft, setExportLaeuft] = useState(false)
  const [vorschau, setVorschau] = useState<ImportierterEintrag[] | null>(null)

  useEffect(() => {
    if (!offen) setVorschau(null)
  }, [offen])

  const sichtbareEintraege = items.filter(
    (item) => istPasswortKategorie(item.category) && !item.trashedAt && !item.archivedAt,
  )
  const ordnerMap = new Map(
    items.filter((item) => item.category === 'ordner' && !item.trashedAt && !item.archivedAt).map((item) => [item.id, item.service]),
  )

  const schliessen = () => {
    if (importLaeuft || exportLaeuft) return
    setVorschau(null)
    onSchliessen()
  }

  const speichern = async (inhalt: string, dateiname: string, mime: string) => {
    setExportLaeuft(true)
    try {
      const blob = new Blob([inhalt], { type: mime })
      if (inDerApp()) {
        const ok = await inDerAppSpeichern(dateiname, blobTeile(blob))
        if (ok) {
          onErfolgMeldung?.(t('mss.vault.dashboard.importExportDialog.exportErfolg'))
        }
        return
      }
      blobHerunterladen(blob, dateiname)
      onErfolgMeldung?.(t('mss.vault.dashboard.importExportDialog.exportErfolg'))
    } catch {
      onFehlerMeldung?.(t('mss.vault.dashboard.importExportDialog.exportFehler'))
    } finally {
      setExportLaeuft(false)
    }
  }

  const exportiereJson = () => {
    const daten = {
      format: 'msm-vault-export-v1',
      exportedAt: new Date().toISOString(),
      items: sichtbareEintraege.map((item) => ({
        service: item.service,
        username: item.username,
        password: item.password,
        url: item.url ?? '',
        notes: item.notes ?? '',
        totpSecret: item.totpSecret ?? '',
        ordner: item.ordner ? ordnerMap.get(item.ordner) ?? '' : '',
        category: item.category ?? 'login',
      })),
    }
    const datum = new Date().toISOString().slice(0, 10)
    void speichern(JSON.stringify(daten, null, 2), `msm-tresor-${datum}.json`, 'application/json')
  }

  const exportiereCsv = () => {
    const kopf = ['service', 'username', 'password', 'url', 'notes', 'totpSecret', 'ordner', 'category'].join(',')
    const zeilen = sichtbareEintraege.map((item) =>
      [
        csvZelle(item.service),
        csvZelle(item.username),
        csvZelle(item.password, false),
        csvZelle(item.url),
        csvZelle(item.notes),
        csvZelle(item.totpSecret),
        csvZelle(item.ordner ? ordnerMap.get(item.ordner) ?? '' : ''),
        csvZelle(item.category ?? 'login'),
      ].join(','),
    )
    const datum = new Date().toISOString().slice(0, 10)
    void speichern([kopf, ...zeilen].join('\n'), `msm-tresor-${datum}.csv`, 'text/csv;charset=utf-8')
  }

  const dateiAusgewaehlt = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const datei = event.target.files?.[0]
    event.target.value = ''
    if (!datei) return
    if (datei.size > MAX_IMPORT_BYTES) {
      setVorschau(null)
      onFehlerMeldung?.(t('mss.vault.dashboard.importExportDialog.importFehler'))
      return
    }
    try {
      const text = await datei.text()
      const vorbereitet = parseImportDatei(datei.name, text)
      if (vorbereitet.length === 0) {
        setVorschau(null)
        onFehlerMeldung?.(t('mss.vault.dashboard.importExportDialog.importLeer'))
        return
      }
      setVorschau(vorbereitet)
    } catch {
      setVorschau(null)
      onFehlerMeldung?.(t('mss.vault.dashboard.importExportDialog.importFehler'))
    }
  }

  const importBestaetigen = async () => {
    if (!vorschau || vorschau.length === 0 || importLaeuft) return
    setImportLaeuft(true)
    try {
      const anzahl = await onImportieren(vorschau)
      onErfolgMeldung?.(t('mss.vault.dashboard.importExportDialog.importErfolg', { count: anzahl }))
      setVorschau(null)
      onSchliessen()
    } catch {
      onFehlerMeldung?.(t('mss.vault.dashboard.importExportDialog.importFehler'))
    } finally {
      setImportLaeuft(false)
    }
  }

  const vorschauLogins = vorschau?.filter((e) => (e.category ?? 'login') === 'login' || e.category === 'authenticator').length ?? 0
  const vorschauNotizen = vorschau?.filter((e) => e.category === 'secure_note').length ?? 0
  const vorschauOrdner = new Set((vorschau ?? []).map((e) => e.ordnerName).filter(Boolean)).size

  return (
    <Dialog
      open={offen}
      onOpenChange={(open) => {
        if (!open) schliessen()
      }}
    >
      <DialogContent className="max-w-md">
        <DialogHeader className="px-5 py-4 pr-14">
          <DialogTitle className="text-sm">
            {t('mss.vault.dashboard.importExportDialog.titel')}
          </DialogTitle>
          <p className="text-xs text-on-surface-variant">
            {t('mss.vault.dashboard.importExportDialog.beschreibung')}
          </p>
        </DialogHeader>
        <div className="space-y-4 p-5">
          <div className="rounded-xl border border-outline-variant/20 bg-surface-container-low/70 p-4 space-y-3">
            <div className="flex items-center gap-2 text-sm font-semibold text-on-surface">
              <Download className="h-4 w-4 text-primary" aria-hidden="true" />
              <span>{t('mss.vault.dashboard.importExportDialog.exportBereich')}</span>
            </div>
            <p className="flex items-start gap-1.5 text-label-sm text-status-warning">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>{t('mss.vault.dashboard.importExportDialog.exportWarnung')}</span>
            </p>
            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={exportLaeuft}
                onClick={exportiereJson}
              >
                <FileJson className="h-4 w-4" aria-hidden="true" />
                {t('mss.vault.dashboard.importExportDialog.exportJson')}
              </Button>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={exportLaeuft}
                onClick={exportiereCsv}
              >
                <FileSpreadsheet className="h-4 w-4" aria-hidden="true" />
                {t('mss.vault.dashboard.importExportDialog.exportCsv')}
              </Button>
            </div>
          </div>

          <div className="rounded-xl border border-outline-variant/20 bg-surface-container-low/70 p-4 space-y-3">
            <div className="flex items-center gap-2 text-sm font-semibold text-on-surface">
              <Upload className="h-4 w-4 text-primary" aria-hidden="true" />
              <span>{t('mss.vault.dashboard.importExportDialog.importBereich')}</span>
            </div>
            <p className="text-xs text-on-surface-variant">
              {t('mss.vault.dashboard.importExportDialog.importHinweis')}
            </p>
            <input
              ref={dateiRef}
              type="file"
              accept=".json,.csv,application/json,text/csv"
              onChange={(event) => void dateiAusgewaehlt(event)}
              className="hidden"
            />

            {vorschau ? (
              <div className="space-y-3 rounded-xl border border-primary/30 bg-primary/10 p-3">
                <div className="flex items-center gap-2 text-xs font-medium text-on-surface">
                  <CheckCircle2 className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
                  <span>
                    {t('mss.vault.dashboard.importExportDialog.importVorschau', {
                      logins: vorschauLogins,
                      notizen: vorschauNotizen,
                      ordner: vorschauOrdner,
                    })}
                  </span>
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button
                    type="button"
                    variant="primary"
                    size="sm"
                    disabled={importLaeuft}
                    onClick={() => void importBestaetigen()}
                  >
                    <Upload className="h-4 w-4" aria-hidden="true" />
                    {t('mss.vault.dashboard.importExportDialog.importBestaetigen')}
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    disabled={importLaeuft}
                    onClick={() => setVorschau(null)}
                  >
                    {t('common.cancel')}
                  </Button>
                </div>
              </div>
            ) : (
              <Button
                type="button"
                variant="primary"
                size="sm"
                disabled={importLaeuft}
                onClick={() => dateiRef.current?.click()}
              >
                <Upload className="h-4 w-4" aria-hidden="true" />
                {t('mss.vault.dashboard.importExportDialog.importDateiWaehlen')}
              </Button>
            )}
          </div>

          <div className="flex justify-end pt-1">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={importLaeuft || exportLaeuft}
              onClick={schliessen}
            >
              {t('common.close')}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}

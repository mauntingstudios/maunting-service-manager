/**
 * Eine Webview liegt immer über der Oberfläche: das Betriebssystem zeichnet
 * sie als eigenes Fenster. Ein Dialog, ein Menü oder eine Vorschlagsliste,
 * die in den Seitenbereich ragt, wäre darunter unsichtbar.
 *
 * Deshalb verschwinden die Tabs, solange so etwas offen ist. Erkannt wird es
 * am DOM, nicht an jeder einzelnen Komponente: alles mit `aria-modal="true"`
 * oder `role="dialog"` (Dialoge, Blätter, Lichtbox, Kalender-Menüs),
 * `role="menu"`/`role="listbox"` (Menüs, Auswahllisten, Vorschläge) und jedes
 * `Ankerfenster`. Kurzinfos zählen nicht, sonst verschwände die Seite beim
 * Überfahren jedes Knopfs.
 *
 * Was darüber hinaus verdecken muss, trägt `data-msb-verdeckt`.
 *
 * Panel-Dialoge neben der Seite verdecken die Seite nur, wenn sie in den
 * Seitenbereich ragen. Zeigt ein Panel eine native WebView
 * (`[data-msb-panel-webview]`, etwa WhatsApp), liegt alles darüber unter
 * dieser WebView und muss genauso weichen.
 *
 * Damit die Seite dabei nicht verschwindet, nimmt Rust vorher Standbilder auf,
 * für geteilte Ansicht von beiden Seiten, und die Seitenfläche zeigt sie an
 * ihrer Stelle, bis die Tabs wieder vorne liegen.
 */
import { useEffect } from 'react'
import { create } from 'zustand'

import { nativ } from './nativ'
import { useTabsStore } from './tabsStore'

const UEBERLAGERUNG =
  '[aria-modal="true"], [role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"], [data-ankerfenster], [data-msb-verdeckt]'
const NATIVE_PANEL_WEBVIEW = '[data-msb-panel-webview]'

export interface Standbild {
  tab: string
  /** Blob-Adresse des JPEG, nur im Speicher. */
  url: string
}

/** Ein Standbild je sichtbarem Tab (in der geteilten Ansicht sind es zwei). */
export const useStandbild = create<{ bilder: Record<string, string> }>(() => ({ bilder: {} }))

export function bytesZuBlob(daten: unknown): Blob | null {
  if (!daten) return null
  let bytes: Uint8Array | null = null
  if (daten instanceof Uint8Array) {
    bytes = daten
  } else if (daten instanceof ArrayBuffer) {
    bytes = new Uint8Array(daten)
  } else if (ArrayBuffer.isView(daten)) {
    bytes = new Uint8Array(daten.buffer, daten.byteOffset, daten.byteLength)
  } else if (Array.isArray(daten)) {
    bytes = new Uint8Array(daten)
  } else if (typeof daten === 'string') {
    try {
      const roh = atob(daten)
      bytes = new Uint8Array(roh.length)
      for (let i = 0; i < roh.length; i++) bytes[i] = roh.charCodeAt(i)
    } catch {
      return null
    }
  } else if (typeof daten === 'object' && daten !== null) {
    const o = daten as Record<string, unknown>
    if ('data' in o && Array.isArray(o.data)) bytes = new Uint8Array(o.data)
    else if ('body' in o && Array.isArray(o.body)) bytes = new Uint8Array(o.body)
  }
  if (!bytes || bytes.length === 0) return null
  const istPng = bytes.length >= 4 && bytes[0] === 0x89 && bytes[1] === 0x50 && bytes[2] === 0x4e && bytes[3] === 0x47
  return new Blob([bytes as unknown as BlobPart], { type: istPng ? 'image/png' : 'image/jpeg' })
}

export function bilderSetzen(neu: Record<string, string>): void {
  const behalten = new Set(Object.values(neu))
  for (const url of Object.values(useStandbild.getState().bilder)) {
    if (!behalten.has(url)) URL.revokeObjectURL(url)
  }
  useStandbild.setState({ bilder: neu })
}

/** Nimmt ein einzelnes Standbild zurück, etwa wenn der Browser es nicht zeichnen kann. */
export function bilderEntfernen(tab: string): void {
  const alt = useStandbild.getState().bilder
  const url = alt[tab]
  if (!url) return
  URL.revokeObjectURL(url)
  const { [tab]: _, ...rest } = alt
  useStandbild.setState({ bilder: rest })
}

const naechstesBild = () => new Promise<void>((fertig) => requestAnimationFrame(() => requestAnimationFrame(() => fertig())))

/** Externe Web-App in der Seitenleiste, deren Standbild mit aufgenommen wird. */
let externePanelId: string | null = null

export function panelRegistrieren(id: string | null): void {
  if (externePanelId && externePanelId !== id) bilderEntfernen(externePanelId)
  externePanelId = id
}

async function standbildAufnehmen(): Promise<void> {
  const { aktivId, split } = useTabsStore.getState()
  // In der geteilten Ansicht liegen beide Seiten als eigene Webview vor; nur
  // ein Bild ließe die andere Hälfte leer zurück.
  const ids = [aktivId, ...(split ? [split.sekundaerId] : []), ...(externePanelId ? [externePanelId] : [])].filter((id): id is string => Boolean(id))
  const neu: Record<string, string> = {}
  for (const id of ids) {
    try {
      const daten = await nativ.tabStandbild(id)
      const blob = bytesZuBlob(daten)
      if (blob) neu[id] = URL.createObjectURL(blob)
    } catch {
      // Startseite, abgestürzter Tab oder zu langsam: dieser Tab geht ohne Bild weg.
    }
  }
  if (Object.keys(neu).length === 0) return
  bilderSetzen(neu)
  // Erst wenn die Bilder gezeichnet sind, dürfen die Tabs weg.
  await naechstesBild()
}

/** Was das DOM verlangt und was Rust zuletzt bestätigt hat. */
let gewuenscht = false
let angewandt = false
let laeuft = false

async function nachziehen(): Promise<void> {
  if (laeuft) return
  laeuft = true
  try {
    while (angewandt !== gewuenscht) {
      const ziel = gewuenscht
      if (ziel) await standbildAufnehmen()
      await nativ.tabsVerdecken(ziel)
      angewandt = ziel
      if (!ziel) bilderSetzen({})
    }
  } catch {
    // Der nächste Wechsel im DOM versucht es erneut.
  } finally {
    laeuft = false
  }
}

function schneidet(a: DOMRect, b: DOMRect): boolean {
  return !(a.right <= b.left || a.left >= b.right || a.bottom <= b.top || a.top >= b.bottom)
}

function istUeberdeckung(el: Element, mainRect: DOMRect | null, panelRect: DOMRect | null): boolean {
  if (el.hasAttribute('data-msb-verdeckt')) return true
  // Der Vollbild-Panelrahmen enthält selbst die native Panel-WebView. Er darf
  // sie nicht wegen seines eigenen aria-modal ausblenden; Overlays darin
  // werden weiter unten geprüft.
  if (el.hasAttribute('data-msb-panel-rahmen')) return false

  const r = el.getBoundingClientRect()
  const hatMasse = r.width > 0 && r.height > 0
  const mainGueltig = mainRect !== null && mainRect.width > 0 && mainRect.height > 0
  const panelGueltig = panelRect !== null && panelRect.width > 0 && panelRect.height > 0
  // Nur verdecken, wenn das Overlay tatsächlich über die Seite oder über die
  // native WebView eines Seitenpanels ragt. Panel-Dialoge, die im Panel
  // bleiben, liegen daneben und verdecken nichts.
  if (hatMasse && (mainGueltig || panelGueltig)) {
    return (mainGueltig && schneidet(r, mainRect)) || (panelGueltig && schneidet(r, panelRect))
  }

  // Ohne messbare Abmessungen (z. B. JSDOM): was im Seitenpanel bleibt, liegt
  // neben der Seite; alles andere muss die Seite freigeben.
  if (el.closest('.msb-bereich, aside:not([role="dialog"])')) return false
  return true
}

/** Die Seitenfläche, nicht ein `<main>` in einem Panel (Teams, Dokumente). */
function seitenflaeche(): Element | null {
  const kandidaten = document.querySelectorAll('main')
  for (let i = 0; i < kandidaten.length; i++) {
    if (!kandidaten[i].closest('.msb-bereich, aside')) return kandidaten[i]
  }
  return kandidaten[0] ?? null
}

function abgleichen(): void {
  const main = seitenflaeche()
  const mainRect = main ? main.getBoundingClientRect() : null
  const panel = document.querySelector(NATIVE_PANEL_WEBVIEW)
  const panelRect = panel ? panel.getBoundingClientRect() : null
  const kandidaten = document.querySelectorAll(UEBERLAGERUNG)
  let gefunden = false
  for (let i = 0; i < kandidaten.length; i++) {
    if (istUeberdeckung(kandidaten[i], mainRect, panelRect)) {
      gefunden = true
      break
    }
  }
  gewuenscht = gefunden
  void nachziehen()
}

/**
 * Wartet, bis nichts mehr über der Seite liegt und der Tab wieder vorne ist,
 * etwa nach dem Schließen eines Menüs. Ein verdeckter Tab gibt kein Bild her.
 */
export async function seiteFrei(frist = 2000): Promise<boolean> {
  const ende = performance.now() + frist
  while (performance.now() < ende) {
    abgleichen()
    if (!gewuenscht && !angewandt && !laeuft) {
      await naechstesBild()
      return true
    }
    await naechstesBild()
  }
  return false
}

/** Einmal in der Wurzel. */
export function useUeberdeckungBeobachten(): void {
  useEffect(() => {
    let geplant = 0
    const beobachter = new MutationObserver(() => {
      if (geplant) return
      geplant = requestAnimationFrame(() => {
        geplant = 0
        abgleichen()
      })
    })
    beobachter.observe(document.body, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: [
        'aria-modal',
        'role',
        'data-ankerfenster',
        'data-msb-verdeckt',
        'data-msb-panel-rahmen',
        'data-msb-panel-webview',
      ],
    })
    abgleichen()
    return () => {
      beobachter.disconnect()
      cancelAnimationFrame(geplant)
    }
  }, [])
}

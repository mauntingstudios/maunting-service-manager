import '@testing-library/jest-dom'
import { beforeEach } from 'vitest'
import i18n, { textBereit } from '@/i18n'

// Die Sprachdateien laden seit 27.09.2026 nach (`config/locales.ts`). Ein Test,
// der sofort rendert oder die Sprache wechselt, sähe sonst Schlüssel statt Text.
await textBereit
await i18n.loadLanguages(['de', 'en'])
// Erkannt würde über Nodes `navigator.language`, und das ist die Systemsprache:
// lokal Deutsch, auf dem CI-Runner Englisch. Die Tests erwarten deutsche Texte.
await i18n.changeLanguage('de')

beforeEach(() => {
  try {
    localStorage.clear()
    sessionStorage.clear()
  } catch {
    // Falls Storage in bestimmter Umgebung nicht vorhanden
  }
})

// jsdom 31 bringt keinen `ResizeObserver` mehr mit. Komponenten, die ihre Größe
// messen (Karte, Lichtbox, Pdf, Sprache), brauchen ihn. Der Ersatz meldet beim
// Beobachten einmal die aktuelle Größe und danach nichts mehr; wer echte
// Messungen braucht, stubbt ihn im Test selbst.
if (typeof globalThis.ResizeObserver === 'undefined') {
  globalThis.ResizeObserver = class {
    #cb: ResizeObserverCallback
    constructor(cb: ResizeObserverCallback) {
      this.#cb = cb
    }
    observe(target: Element) {
      queueMicrotask(() => {
        // Ohne Layout misst jsdom 0 x 0. Komponenten, die auf eine Groesse
        // warten, blieben dann leer; deshalb eine brauchbare Ersatzgroesse.
        const gemessen = target.getBoundingClientRect()
        const breite = gemessen.width || 300
        const hoehe = gemessen.height || 150
        const inhalt = { width: breite, height: hoehe, top: 0, left: 0, right: breite, bottom: hoehe, x: 0, y: 0 }
        this.#cb([{ target, contentRect: inhalt } as ResizeObserverEntry], this as unknown as ResizeObserver)
      })
    }
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver
}

// jsdom 31 wirft in `URL.createObjectURL(blob)` einen TypeError („_buffer").
// Tresor-Bilder, Lichtbox und Downloads brauchen die Adresse aber. Der Ersatz
// vergibt eigene Adressen und vergisst sie bei `revokeObjectURL` wieder.
if (typeof URL.createObjectURL === 'function') {
  try {
    URL.createObjectURL(new Blob(['probe']))
  } catch {
    const adressen = new Map<string, Blob>()
    let nummer = 0
    URL.createObjectURL = (blob: Blob) => {
      const adresse = `blob:msm-test/${(nummer += 1)}`
      adressen.set(adresse, blob)
      return adresse
    }
    URL.revokeObjectURL = (adresse: string) => {
      adressen.delete(adresse)
    }
  }
}

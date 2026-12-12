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

// jsdom 31 bringt keinen `ResizeObserver` mit. Komponenten, die ihre Größe
// messen (Karte, Lichtbox, Pdf), brauchen ihn. Der Ersatz meldet wie der echte
// einmal beim Beobachten und danach nichts mehr; wer echte Messungen braucht,
// stubbt ihn im Test selbst.
if (typeof globalThis.ResizeObserver === 'undefined') {
  globalThis.ResizeObserver = class {
    #cb: ResizeObserverCallback
    constructor(cb: ResizeObserverCallback) {
      this.#cb = cb
    }
    observe(target: Element) {
      queueMicrotask(() => {
        this.#cb(
          [{ target, contentRect: target.getBoundingClientRect() } as ResizeObserverEntry],
          this as unknown as ResizeObserver,
        )
      })
    }
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver
}

import { act, cleanup, render } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const offen: { befehl: string; args: unknown; fertig: (wert?: unknown) => void }[] = []

vi.mock('@tauri-apps/api/core', () => ({
  invoke: (befehl: string, args: unknown) =>
    new Promise((fertig) => {
      offen.push({ befehl, args, fertig })
    }),
}))

const { nativ } = await import('./nativ')
const { useUeberdeckungBeobachten, useStandbild, bytesZuBlob, panelRegistrieren } = await import('./ueberdeckung')
const { useTabsStore } = await import('./tabsStore')

const warten = (ms = 150) => act(() => new Promise((r) => setTimeout(r, ms)))

function box(left: number, top: number, right: number, bottom: number): DOMRect {
  return { left, top, right, bottom, width: right - left, height: bottom - top, x: left, y: top, toJSON: () => ({}) } as DOMRect
}

function setzeRect(el: Element, rechteck: DOMRect): void {
  Object.defineProperty(el, 'getBoundingClientRect', { configurable: true, value: () => rechteck })
}

async function verdeckenAbwarten(ids: string[]) {
  for (let i = 0; i < ids.length; i++) {
    await vi.waitFor(
      () => expect(offen.filter((o) => o.befehl === 'tab_standbild')).toHaveLength(i + 1),
      { timeout: 5000 },
    )
    const standbild = offen.filter((o) => o.befehl === 'tab_standbild')[i]
    expect(standbild.args).toEqual({ id: ids[i] })
    standbild.fertig(new ArrayBuffer(4))
  }
  await vi.waitFor(
    () =>
      expect(
        offen.find((o) => o.befehl === 'tabs_verdecken' && (o.args as { verdeckt?: boolean })?.verdeckt === true),
      ).toBeDefined(),
    { timeout: 5000 },
  )
  offen
    .find((o) => o.befehl === 'tabs_verdecken' && (o.args as { verdeckt?: boolean })?.verdeckt === true)!
    .fertig()
}

async function aufdecken(el: Element) {
  el.remove()
  await vi.waitFor(
    () =>
      expect(
        offen.find((o) => o.befehl === 'tabs_verdecken' && (o.args as { verdeckt?: boolean })?.verdeckt === false),
      ).toBeDefined(),
    { timeout: 5000 },
  )
  offen
    .find((o) => o.befehl === 'tabs_verdecken' && (o.args as { verdeckt?: boolean })?.verdeckt === false)!
    .fertig()
  await warten(300)
}

function Wurzel() {
  useUeberdeckungBeobachten()
  return null
}

describe('Sichtbarkeit der Tabs', () => {
  beforeEach(() => {
    document.body.innerHTML = ''
    offen.length = 0
    ;(window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {}
    URL.createObjectURL = vi.fn(() => 'blob:standbild')
    URL.revokeObjectURL = vi.fn()
    panelRegistrieren(null)
    useTabsStore.setState({ aktivId: 'tab-a', split: null })
    useStandbild.setState({ bilder: {} })
  })
  afterEach(() => {
    cleanup()
    document.body.innerHTML = ''
    delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__
  })

  it('schickt verdecken und zeigen nacheinander, nie gleichzeitig', async () => {
    const erst = nativ.tabsVerdecken(true)
    const dann = nativ.tabsVerdecken(false)
    await Promise.resolve()
    await Promise.resolve()
    // Solange Rust das erste nicht bestätigt hat, ist das zweite nicht unterwegs.
    const verdecken = () => offen.filter((o) => o.befehl === 'tabs_verdecken')
    expect(verdecken().map((o) => o.args)).toEqual([{ verdeckt: true }])
    verdecken()[0].fertig()
    await erst
    await vi.waitFor(() => expect(verdecken()).toHaveLength(2))
    expect(verdecken()[1].args).toEqual({ verdeckt: false })
    verdecken()[1].fertig()
    await dann
  })

  it('zeigt die Seite als Standbild, solange ein Fenster darüber liegt', async () => {
    useTabsStore.setState({ aktivId: 'tab-a' })
    render(<Wurzel />)
    const fenster = document.createElement('div')
    fenster.setAttribute('data-ankerfenster', '')
    document.body.appendChild(fenster)

    await vi.waitFor(() => expect(offen.find((o) => o.befehl === 'tab_standbild')).toBeDefined(), { timeout: 5000 })
    const standbild = offen.find((o) => o.befehl === 'tab_standbild')!
    expect(standbild.args).toEqual({ id: 'tab-a' })
    standbild.fertig(new ArrayBuffer(4))

    await vi.waitFor(
      () =>
        expect(
          offen.find((o) => o.befehl === 'tabs_verdecken' && (o.args as { verdeckt?: boolean })?.verdeckt === true),
        ).toBeDefined(),
      { timeout: 5000 },
    )
    // Erst das Bild, dann verschwindet der Tab.
    expect(useStandbild.getState().bilder).toEqual({ 'tab-a': 'blob:standbild' })
    const verdecken = offen.find(
      (o) => o.befehl === 'tabs_verdecken' && (o.args as { verdeckt?: boolean })?.verdeckt === true,
    )!
    expect(verdecken.args).toEqual({ verdeckt: true })
    verdecken.fertig()

    fenster.remove()
    await vi.waitFor(
      () =>
        expect(
          offen.find((o) => o.befehl === 'tabs_verdecken' && (o.args as { verdeckt?: boolean })?.verdeckt === false),
        ).toBeDefined(),
      { timeout: 5000 },
    )
    const zeigen = offen.find(
      (o) => o.befehl === 'tabs_verdecken' && (o.args as { verdeckt?: boolean })?.verdeckt === false,
    )!
    expect(zeigen.args).toEqual({ verdeckt: false })
    zeigen.fertig()
    await warten(300)
    expect(useStandbild.getState().bilder).toEqual({})
  })

  it('nimmt in der geteilten Ansicht beide Seiten als Standbild auf', async () => {
    useTabsStore.setState({
      aktivId: 'tab-a',
      split: { primaerId: 'tab-a', sekundaerId: 'tab-b', richtung: 'vertikal', anteil: 0.5, aktiveHaelfte: 'primaer' },
    })
    render(<Wurzel />)
    const fenster = document.createElement('div')
    fenster.setAttribute('data-ankerfenster', '')
    document.body.appendChild(fenster)

    await vi.waitFor(() => expect(offen.filter((o) => o.befehl === 'tab_standbild')).toHaveLength(1), { timeout: 5000 })
    const erste = offen.filter((o) => o.befehl === 'tab_standbild')[0]
    expect(erste.args).toEqual({ id: 'tab-a' })
    erste.fertig(new ArrayBuffer(4))

    // Die zweite Seite hat ihre eigene Webview; ohne ihr Bild bliebe sie leer.
    await vi.waitFor(() => expect(offen.filter((o) => o.befehl === 'tab_standbild')).toHaveLength(2), { timeout: 5000 })
    const zweite = offen.filter((o) => o.befehl === 'tab_standbild')[1]
    expect(zweite.args).toEqual({ id: 'tab-b' })
    zweite.fertig(new ArrayBuffer(4))

    await vi.waitFor(
      () =>
        expect(Object.keys(useStandbild.getState().bilder).sort()).toEqual(['tab-a', 'tab-b']),
      { timeout: 5000 },
    )

    await vi.waitFor(
      () =>
        expect(
          offen.find((o) => o.befehl === 'tabs_verdecken' && (o.args as { verdeckt?: boolean })?.verdeckt === true),
        ).toBeDefined(),
      { timeout: 5000 },
    )

    // Aufräumen: erst das Verdecken abschließen, dann das Zeigen, sonst
    // bliebe die Befehlskette für den nächsten Test stehen.
    offen
      .find((o) => o.befehl === 'tabs_verdecken' && (o.args as { verdeckt?: boolean })?.verdeckt === true)!
      .fertig()
    fenster.remove()
    await vi.waitFor(
      () =>
        expect(
          offen.find((o) => o.befehl === 'tabs_verdecken' && (o.args as { verdeckt?: boolean })?.verdeckt === false),
        ).toBeDefined(),
      { timeout: 5000 },
    )
    offen
      .find((o) => o.befehl === 'tabs_verdecken' && (o.args as { verdeckt?: boolean })?.verdeckt === false)!
      .fertig()
    await warten(300)
    expect(useStandbild.getState().bilder).toEqual({})
  })

  it('wandelt rohe Zahlen-Arrays aus der IPC korrekt in Blob um', async () => {
    const blobAusArray = bytesZuBlob([255, 216, 255, 224])
    expect(blobAusArray).not.toBeNull()
    expect(blobAusArray?.type).toBe('image/jpeg')
    const bufferAusArray = await blobAusArray!.arrayBuffer()
    expect(Array.from(new Uint8Array(bufferAusArray))).toEqual([255, 216, 255, 224])

    const blobAusBuffer = bytesZuBlob(new Uint8Array([255, 216, 255, 224]).buffer)
    expect(blobAusBuffer).not.toBeNull()
    expect(blobAusBuffer?.type).toBe('image/jpeg')

    expect(bytesZuBlob(null)).toBeNull()
    expect(bytesZuBlob([])).toBeNull()
  })

  it('ignoriert Panel-Menüs ohne Überlappung und den Vollbild-Rahmen der nativen Panel-Webview', async () => {
    useTabsStore.setState({ aktivId: 'tab-a' })
    const main = document.createElement('main')
    setzeRect(main, box(0, 0, 860, 800))
    document.body.appendChild(main)
    render(<Wurzel />)

    const panel = document.createElement('aside')
    panel.className = 'msb-bereich'
    setzeRect(panel, box(860, 0, 1280, 800))
    const listbox = document.createElement('div')
    listbox.setAttribute('role', 'listbox')
    setzeRect(listbox, box(900, 100, 1200, 300))
    const dialog = document.createElement('div')
    dialog.setAttribute('role', 'dialog')
    dialog.setAttribute('aria-modal', 'true')
    setzeRect(dialog, box(880, 50, 1260, 750))
    panel.append(listbox, dialog)
    document.body.appendChild(panel)

    const rahmen = document.createElement('aside')
    rahmen.setAttribute('role', 'dialog')
    rahmen.setAttribute('aria-modal', 'true')
    rahmen.setAttribute('data-msb-panel-rahmen', '')
    setzeRect(rahmen, box(0, 0, 1280, 800))
    document.body.appendChild(rahmen)

    await warten(250)
    // Kein tabs_verdecken aufgerufen
    expect(offen.filter((o) => o.befehl === 'tabs_verdecken')).toHaveLength(0)

    panel.remove()
    rahmen.remove()
  })

  it('ignoriert Menüs und Dialoge im linken Panel mit eigenem main', async () => {
    useTabsStore.setState({ aktivId: 'tab-a' })
    const panel = document.createElement('aside')
    panel.className = 'msb-bereich'
    setzeRect(panel, box(0, 0, 420, 800))
    const panelMain = document.createElement('main')
    setzeRect(panelMain, box(0, 0, 420, 800))
    const listbox = document.createElement('div')
    listbox.setAttribute('role', 'listbox')
    setzeRect(listbox, box(20, 100, 400, 300))
    const dialog = document.createElement('div')
    dialog.setAttribute('role', 'dialog')
    dialog.setAttribute('aria-modal', 'true')
    setzeRect(dialog, box(10, 50, 410, 750))
    panelMain.append(listbox, dialog)
    panel.appendChild(panelMain)
    document.body.appendChild(panel)

    // Portaliertes Menü aus dem Panel, das im Panel bleibt.
    const menue = document.createElement('div')
    menue.setAttribute('role', 'menu')
    setzeRect(menue, box(20, 320, 400, 500))
    document.body.appendChild(menue)

    const main = document.createElement('main')
    setzeRect(main, box(420, 0, 1280, 800))
    document.body.appendChild(main)
    render(<Wurzel />)

    await warten(250)
    expect(offen.filter((o) => o.befehl === 'tabs_verdecken')).toHaveLength(0)

    // Ein Overlay über der Seitenfläche verdeckt weiterhin.
    const ueberSeite = document.createElement('div')
    ueberSeite.setAttribute('role', 'menu')
    setzeRect(ueberSeite, box(500, 100, 800, 300))
    document.body.appendChild(ueberSeite)

    await verdeckenAbwarten(['tab-a'])
    await aufdecken(ueberSeite)
    panel.remove()
    menue.remove()
    main.remove()
  })

  it('verdeckt Tabs, wenn ein Menü aus dem Seitenpanel in die Seite ragt', async () => {
    useTabsStore.setState({ aktivId: 'tab-a' })
    const main = document.createElement('main')
    setzeRect(main, box(0, 0, 860, 800))
    document.body.appendChild(main)
    render(<Wurzel />)

    const menue = document.createElement('div')
    menue.setAttribute('role', 'listbox')
    setzeRect(menue, box(756, 100, 1076, 300))
    // Altes Dropdown-Attribut aus dem Panel darf das Verdecken nicht mehr verhindern.
    menue.setAttribute('data-msm-in-panel', '')
    document.body.appendChild(menue)

    await verdeckenAbwarten(['tab-a'])
    await aufdecken(menue)
  })

  it('verdeckt Tabs, wenn ein Kalender-/Dialogfenster (role=dialog) über die Seite ragt', async () => {
    useTabsStore.setState({ aktivId: 'tab-a' })
    const main = document.createElement('main')
    setzeRect(main, box(0, 0, 860, 800))
    document.body.appendChild(main)
    render(<Wurzel />)

    const kalender = document.createElement('div')
    kalender.setAttribute('role', 'dialog')
    setzeRect(kalender, box(700, 120, 1020, 460))
    document.body.appendChild(kalender)

    await verdeckenAbwarten(['tab-a'])
    await aufdecken(kalender)
  })

  it('verdeckt Tabs samt nativer Panel-Webview, wenn ein Dialog über dem Panel liegt', async () => {
    useTabsStore.setState({ aktivId: 'tab-a' })
    panelRegistrieren('tab-panel-whatsapp')
    const main = document.createElement('main')
    setzeRect(main, box(0, 0, 860, 800))
    document.body.appendChild(main)
    const panelWebview = document.createElement('div')
    panelWebview.setAttribute('data-msb-panel-webview', '')
    setzeRect(panelWebview, box(860, 0, 1280, 800))
    document.body.appendChild(panelWebview)
    render(<Wurzel />)

    const panel = document.createElement('aside')
    panel.className = 'msb-bereich'
    const dialog = document.createElement('div')
    dialog.setAttribute('role', 'dialog')
    dialog.setAttribute('aria-modal', 'true')
    setzeRect(dialog, box(860, 40, 1280, 760))
    panel.appendChild(dialog)
    document.body.appendChild(panel)

    await verdeckenAbwarten(['tab-a', 'tab-panel-whatsapp'])
    await aufdecken(panel)
  })

  it('verdeckt Tabs, wenn ein Menü über der nativen Panel-Webview liegt', async () => {
    useTabsStore.setState({ aktivId: 'tab-a' })
    panelRegistrieren('tab-panel-whatsapp')
    const main = document.createElement('main')
    setzeRect(main, box(0, 0, 860, 800))
    document.body.appendChild(main)
    const panelWebview = document.createElement('div')
    panelWebview.setAttribute('data-msb-panel-webview', '')
    setzeRect(panelWebview, box(860, 0, 1280, 800))
    document.body.appendChild(panelWebview)
    render(<Wurzel />)

    const menue = document.createElement('div')
    menue.setAttribute('role', 'menu')
    setzeRect(menue, box(900, 300, 1180, 520))
    document.body.appendChild(menue)

    await verdeckenAbwarten(['tab-a', 'tab-panel-whatsapp'])
    await aufdecken(menue)
  })

  it('verdeckt Tabs, wenn ein Overlay mit data-msb-verdeckt (z. B. PasskeyFernBestaetigung) erscheint', async () => {
    useTabsStore.setState({ aktivId: 'tab-a' })
    const main = document.createElement('main')
    setzeRect(main, box(0, 0, 1280, 800))
    document.body.appendChild(main)
    render(<Wurzel />)

    const passkeyBanner = document.createElement('div')
    passkeyBanner.setAttribute('data-msb-verdeckt', '')
    passkeyBanner.setAttribute('role', 'status')
    setzeRect(passkeyBanner, box(900, 620, 1264, 780))
    document.body.appendChild(passkeyBanner)

    await verdeckenAbwarten(['tab-a'])
    await aufdecken(passkeyBanner)
  })
})

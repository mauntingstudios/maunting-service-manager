/**
 * Notizen und Kalender: Schluessel, Umschlag, Bindung.
 *
 * Der Schluessel reist seit dem Einheits-Transport im Konto-Schluesselbund;
 * eine eigene Geraete-Mailbox gibt es nicht mehr. Diese Probe haelt die
 * Kryptographie und die lokale Schluesselablage fest.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'

import { setzeAngemeldetesKonto } from '@/lib/angemeldetesKonto'

const konto = vi.hoisted(() => ({ ensureAccountKeys: vi.fn(async () => ({})) }))
vi.mock('./accountKeys', () => konto)

import {
  clearNotesKeyCache,
  decryptCalendarField,
  decryptNoteContent,
  decryptNoteTitle,
  encryptCalendarField,
  encryptNoteContent,
  encryptNoteTitle,
  exportUserNotesKey,
  exportUserNotesKeyAsync,
  getOrCreateUserNotesKey,
  hasUserNotesKey,
  setUserNotesKey,
  syncNotesKeyToPairedDevices,
} from './notesCalendarCrypto'

const KONTO = 7

beforeEach(() => {
  setzeAngemeldetesKonto(KONTO)
  localStorage.clear()
  clearNotesKeyCache()
  vi.clearAllMocks()
})

describe('Notizenschluessel', () => {
  it('erzeugt und behaelt einen Schluessel je Konto', async () => {
    expect(hasUserNotesKey(KONTO)).toBe(false)
    const key = await getOrCreateUserNotesKey(KONTO)
    expect(key).toBeTruthy()
    expect(hasUserNotesKey(KONTO)).toBe(true)
    expect(exportUserNotesKey(KONTO)).toBeTruthy()

    clearNotesKeyCache()
    const wieder = await getOrCreateUserNotesKey(KONTO)
    expect(exportUserNotesKey(KONTO)).toBeTruthy()
    expect(wieder).toBeTruthy()
  })

  it('nimmt einen gelieferten Konto-Schluessel an', async () => {
    const roh = btoa(String.fromCharCode(...new Uint8Array(32).fill(5)))
    await setUserNotesKey(KONTO, roh)
    expect(exportUserNotesKey(KONTO)).toBe(roh)
    expect(hasUserNotesKey(KONTO)).toBe(true)
  })

  it('verschluesselt Titel und Inhalt mit eigenem Praefix und bindet die Notizkennung', async () => {
    const titel = await encryptNoteTitle('Streng vertraulich', 'note-1', undefined, KONTO)
    const inhalt = await encryptNoteContent('Nur fuer mich', 'note-1', undefined, KONTO)

    expect(titel.startsWith('sv-note-v1:')).toBe(true)
    expect(inhalt.startsWith('sv-note-v1:')).toBe(true)
    expect(await decryptNoteTitle(titel, 'note-1', undefined, KONTO)).toBe('Streng vertraulich')
    expect(await decryptNoteContent(inhalt, 'note-1', undefined, KONTO)).toBe('Nur fuer mich')
  })

  it('oeffnet eine Notiz nicht unter einer anderen Kennung', async () => {
    const titel = await encryptNoteTitle('Geheim', 'note-a', undefined, KONTO)
    await expect(decryptNoteTitle(titel, 'note-b', undefined, KONTO)).rejects.toThrow()
  })

  it('laesst Klartext-Altbestand unveraendert', async () => {
    expect(await decryptNoteTitle('alter Titel', 'note-1', undefined, KONTO)).toBe('alter Titel')
    expect(await decryptCalendarField('Berlin', 'event-1', 'location', undefined, KONTO)).toBe('Berlin')
  })

  it('verschluesselt Kalenderfelder mit eigener Bindung', async () => {
    const titel = await encryptCalendarField('Termin', 'event-1', 'title', undefined, KONTO)
    const ort = await encryptCalendarField('Berlin', 'event-1', 'location', undefined, KONTO)
    expect(titel.startsWith('sv-cal-v1:')).toBe(true)
    expect(await decryptCalendarField(titel, 'event-1', 'title', undefined, KONTO)).toBe('Termin')
    expect(await decryptCalendarField(ort, 'event-1', 'location', undefined, KONTO)).toBe('Berlin')
    await expect(decryptCalendarField(ort, 'event-1', 'title', undefined, KONTO)).rejects.toThrow()
  })

  it('sichert den Notizenschluessel im Konto-Bund statt in einer Geraete-Mailbox', async () => {
    await getOrCreateUserNotesKey(KONTO)
    expect(await syncNotesKeyToPairedDevices(KONTO)).toBe(1)
    expect(konto.ensureAccountKeys).toHaveBeenCalled()
  })

  it('meldet ohne eigenen Schluessel nichts zum Verteilen', async () => {
    expect(await syncNotesKeyToPairedDevices(KONTO)).toBe(0)
    expect(konto.ensureAccountKeys).not.toHaveBeenCalled()
  })

  it('entschluesselt sowohl v2 (:personal) als auch Legacy-v1-Chiffrate ohne Bindungsverlust', async () => {
    const key = await getOrCreateUserNotesKey(KONTO)
    const { encryptString } = await import('@msdis/shield/aead')
    const { formatEnvelope } = await import('@msdis/shield/format-versioning')
    const legacyTitle = formatEnvelope(
      { currentPrefix: 'sv-note-v1:', familyPrefix: 'sv-note-', subject: 'note ciphertext envelope' },
      await encryptString('Altbestand Titel', key, 'msm:note:note-legacy'),
    )
    const legacyCal = formatEnvelope(
      { currentPrefix: 'sv-cal-v1:', familyPrefix: 'sv-cal-', subject: 'calendar ciphertext envelope' },
      await encryptString('Altbestand Ort', key, 'msm:cal:ev-legacy:location'),
    )
    expect(await decryptNoteTitle(legacyTitle, 'note-legacy', key, KONTO)).toBe('Altbestand Titel')
    expect(await decryptCalendarField(legacyCal, 'ev-legacy', 'location', key, KONTO)).toBe('Altbestand Ort')

    const v2 = await encryptNoteTitle('Neu v2', 'note-v2', key, KONTO)
    expect(await decryptNoteTitle(v2, 'note-v2', key, KONTO)).toBe('Neu v2')
    await expect(decryptNoteTitle(v2, 'note-other', key, KONTO)).rejects.toThrow()
  })

  it('versiegelt lokalen Notizschluessel im Speicher bei aktivem Messenger-PIN und haelt gesperrt dicht', async () => {
    const { MessengerVerschlossenError, setzeInhaltsSchluessel } = await import('./lokaleVersiegelung')
    const { getUserNotesKey } = await import('./notesCalendarCrypto')
    const { importAesGcmRawKey } = await import('@msdis/shield/aead')
    const key = await importAesGcmRawKey(new Uint8Array(32).fill(9), ['encrypt', 'decrypt'])

    localStorage.setItem(`mss:messenger_siegel_aktiv:konto:${KONTO}`, 'true')
    setzeInhaltsSchluessel(key)
    const roh = btoa(String.fromCharCode(...new Uint8Array(32).fill(3)))
    await setUserNotesKey(KONTO, roh)

    const stored = localStorage.getItem(`msm_e2ee_notes_key_${KONTO}`)
    expect(stored?.startsWith('sv-noteskey-sealed:')).toBe(true)
    expect(stored).not.toContain(roh)

    // Im gesperrten Zustand liefert getUserNotesKey null, getOrCreateUserNotesKey bricht fail-closed ab
    clearNotesKeyCache()
    setzeInhaltsSchluessel(null)
    expect(exportUserNotesKey(KONTO)).toBeNull()
    expect(await exportUserNotesKeyAsync(KONTO)).toBeNull()
    expect(await getUserNotesKey(KONTO)).toBeNull()
    await expect(getOrCreateUserNotesKey(KONTO)).rejects.toBeInstanceOf(MessengerVerschlossenError)
    expect(localStorage.getItem(`msm_e2ee_notes_key_${KONTO}`)).toBe(stored)

    // Nach Entsperren (ohne clearNotesKeyCache) ist der urspruengliche Schluessel wiederhergestellt
    setzeInhaltsSchluessel(key)
    expect(await exportUserNotesKeyAsync(KONTO)).toBe(roh)
    clearNotesKeyCache()
    const entschluesselt = await getUserNotesKey(KONTO)
    expect(entschluesselt).toBeTruthy()
    expect(exportUserNotesKey(KONTO)).toBe(roh)

    // Beim Abschalten der PIN wird der versiegelte Notizschluessel wieder entsiegelt
    const { schreibeNotizSchluesselBestandNeu } = await import('./notesCalendarCrypto')
    localStorage.removeItem(`mss:messenger_siegel_aktiv:konto:${KONTO}`)
    await schreibeNotizSchluesselBestandNeu(KONTO)
    expect(localStorage.getItem(`msm_e2ee_notes_key_${KONTO}`)).toBe(roh)
    clearNotesKeyCache()
    setzeInhaltsSchluessel(null)
    expect(exportUserNotesKey(KONTO)).toBe(roh)

    // Bei aktiver aber geschlossener PIN-Sperre wird auch ein unversiegelter Altschluessel blockiert
    localStorage.setItem(`mss:messenger_siegel_aktiv:konto:${KONTO}`, 'true')
    clearNotesKeyCache()
    setzeInhaltsSchluessel(null)
    expect(exportUserNotesKey(KONTO)).toBeNull()
    expect(await getUserNotesKey(KONTO)).toBeNull()

    // Beim Einrichten wird ein vorhandener unversiegelter Schluessel versiegelt
    setzeInhaltsSchluessel(key)
    await schreibeNotizSchluesselBestandNeu(KONTO)
    expect(localStorage.getItem(`msm_e2ee_notes_key_${KONTO}`)?.startsWith('sv-noteskey-sealed:')).toBe(true)

    localStorage.removeItem(`mss:messenger_siegel_aktiv:konto:${KONTO}`)
  })

  it('versiegelt einen fremden Altschluessel (Konto 1) nie unter der Messenger-PIN eines anderen Kontos', async () => {
    const { setzeInhaltsSchluessel } = await import('./lokaleVersiegelung')
    const { altschluessel, getUserNotesKey } = await import('./notesCalendarCrypto')
    const { importAesGcmRawKey } = await import('@msdis/shield/aead')

    const konto1Roh = btoa(String.fromCharCode(...new Uint8Array(32).fill(4)))
    localStorage.setItem('msm_e2ee_notes_key_1', konto1Roh)

    // Konto 2 meldet sich an und hat eine aktive, entsperrte Messenger-PIN
    setzeAngemeldetesKonto(2)
    localStorage.setItem('mss:messenger_siegel_aktiv:konto:2', 'true')
    const pin2Key = await importAesGcmRawKey(new Uint8Array(32).fill(8), ['encrypt', 'decrypt'])
    setzeInhaltsSchluessel(pin2Key)

    expect(await exportUserNotesKeyAsync(1)).toBe(konto1Roh)
    expect(await altschluessel()).toBeTruthy()
    // Konto 1s Eintrag darf weiterhin nicht mit Konto 2s PIN ueberschrieben sein
    expect(localStorage.getItem('msm_e2ee_notes_key_1')).toBe(konto1Roh)

    // Konto 1 meldet sich spaeter ohne eigene PIN an und kann seinen Schluessel weiter lesen
    clearNotesKeyCache()
    setzeInhaltsSchluessel(null)
    setzeAngemeldetesKonto(1)
    expect(await exportUserNotesKeyAsync(1)).toBe(konto1Roh)
    expect(await getUserNotesKey(1)).toBeTruthy()

    localStorage.removeItem('mss:messenger_siegel_aktiv:konto:2')
    setzeAngemeldetesKonto(KONTO)
  })
})

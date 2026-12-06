/**
 * Team-Tresor Store (E2EE Zero-Knowledge für Teams / Familien).
 *
 * Seit 11/2026 gibt es kein geteiltes Team-Passwort mehr: Pro Team existiert
 * ein zufälliger Schlüssel (DEK), der pro Mitglied gegen dessen
 * E2EE-Konto-Identität verpackt auf dem Server liegt (`teamVaultKeys.ts`).
 * Entsperren heißt: eigener privater Tresor offen (die Karte steckt),
 * eigene Hülle holen, mit dem Konto-Schlüssel öffnen. Einstellungen
 * (Sperrfrist, Fensterwechsel, Leak-Prüfung, Biometrie) gelten zentral aus
 * dem persönlichen Tresor — dieser Store hält keine eigenen mehr.
 */

import { create } from 'zustand'
import { sha256Hex } from '@msdis/shield/integrity'
import i18n from '@/i18n'
import { still } from '@/lib/still'
import { angemeldetesKonto, beiKontowechsel } from '@/lib/angemeldetesKonto'
import { registerSessionCleanup } from '@/stores/sessionCleanupRegistry'
import { teamsApi, type TeamVaultMutationItem, type TeamVaultStatusResponse, type TeamVaultSyncResult } from '@/api/teams'
import { isNetworkOrOfflineError, SanitizedApiError } from '@/api/client'
import { istZeitueberschreitung } from '@/lib/networkErrors'
import {
  base64ToBytes,
  decryptVaultEntry,
  encryptVaultEntry,
} from './vaultCrypto'
import { biometrieLoeschen } from '../tauri'
import { useVaultStore } from './vaultStore'
import { ensureAccountKeys, kontoOeffentlichViele, KontoSchluesselNichtUebertragenError } from '@/services/accountKeys'
import { pruefe } from '@/services/absenderSignatur'
import {
  erzeugeTeamSchluessel,
  teamFingerprint,
  TeamHuelleVertrauensFehler,
  teamSchluesselAuspacken,
  teamSchluesselVerpacken,
  type TeamHuelleKontext,
} from './teamVaultKeys'
import type { AutoSperrQuelle } from '@/services/autoSperre'
import { ALBUM_HOECHSTENS, VAULT_TOMBSTONE_MARKER, type VaultItem } from './vaultEintrag'
import {
  angeheftet,
  blobLesen,
  dateiBlobs,
  dateiVorbereiten,
  offlineAnheften,
  offlineLoesen,
  uploadsFortsetzen,
  vorbereitungAbschliessen,
  VERSIONEN,
  type DateiVersion,
} from './tresorDateien'
import { bildAngaben } from './tresorBilder'
import { blobBasisSetzen, blobLoeschen, teamFuerBucketMerken } from './tresorBlobApi'
import { ablageLaden, blobsLesen, blobsSchreiben } from './tresorAblage'
import { blobSchluesselNeuWickeln, istBlobKopf } from './tresorDatei'
import { miniaturenFuerSchluesselLeeren } from './tresorMiniaturen'

export interface TeamVaultRotationNachweis {
  password?: string | null
  otp_code?: string | null
  passkey?: unknown | null
}

export interface TeamVaultState {
  teamId: number | null
  bucketId: string | null
  /** Aktiver Schlüsselstand des DEK (steigt mit jeder Rotation). */
  keyVersion: number | null
  /** Kurzer Prüfwert des Team-Schlüssels für Out-of-Band-Abgleich. */
  fingerprint: string | null
  isInitialized: boolean
  isUnlocked: boolean
  isUnlocking: boolean
  needsRotation: boolean
  /** Entsperrt, aber keine eigene Hülle: wartet auf Freischaltung durch den Gründer. */
  needsSlot: boolean
  isOwner: boolean
  canAccessVault: boolean
  userKey: CryptoKey | null
  items: VaultItem[]
  serverRevision: number
  syncStatus: 'idle' | 'syncing' | 'offline' | 'error'
  error: string | null
  anchorConflictFingerprint: string | null
  rotationState: string | null
  pendingBucketId: string | null
  lastActivityTime: number

  loadStatus: (teamId: number) => Promise<TeamVaultStatusResponse | null>
  recordActivity: () => void
  checkAutoLock: () => void

  setup: (teamId: number) => Promise<boolean>
  unlock: (teamId: number, opts?: { bestaetigterFingerprint?: string }) => Promise<boolean>
  ankerBestaetigen: (teamId: number) => Promise<boolean>
  /**
   * Verpackt den DEK für alle Mitglieder mit Tresor-Zugriff (Upsert).
   * Gibt zurück, für wen verpackt und wer übersprungen wurde (noch keine
   * E2EE-Identität). Nur der Gründer ruft das auf.
   */
  huellenHinterlegen: (teamId: number, dek: Uint8Array, keyVersion: number) => Promise<{ verpackt: number; uebersprungen: string[] }>
  rotateVault: (teamId: number, nachweis?: TeamVaultRotationNachweis) => Promise<boolean>
  abortRotation: (teamId: number) => Promise<void>
  rollbackRotation: (teamId: number, nachweis?: TeamVaultRotationNachweis) => Promise<boolean>
  resetVault: (teamId: number, nachweis: Record<string, unknown>, bestaetigung: string) => Promise<void>
  lock: () => void
  syncWithServer: (teamId: number) => Promise<void>
  saveItem: (item: Partial<VaultItem>) => Promise<string>
  aendern: (id: string, aenderung: Partial<VaultItem> | ((frisch: VaultItem) => Partial<VaultItem> | undefined)) => Promise<void>
  trashItem: (id: string) => Promise<void>
  restoreItem: (id: string) => Promise<void>
  setArchived: (id: string, archiviert: boolean) => Promise<void>
  deleteItem: (id: string) => Promise<void>
  emptyTrash: () => Promise<void>
  toggleFavorite: (id: string) => Promise<void>
  markUsed: (id: string) => Promise<void>
  ordnerAnlegen: (name: string, ordner?: string) => Promise<string>
  dateiHinzufuegen: (datei: File, ordner?: string) => Promise<string>
  dateiErsetzen: (id: string, inhalt: Blob) => Promise<void>
  fassungZurueckholen: (id: string, originalId: string) => Promise<void>
  albumAnlegen: (name: string, eintraege: string[]) => Promise<string>
  albumAendern: (id: string, aenderung: { hinzu?: string[]; weg?: string[] }) => Promise<void>
  migriereBase64Datei: (item: VaultItem) => Promise<void>
}

const migrierendeDateien = new Set<string>()
let teamSitzungsEpoche = 0
let aktiverTeamSync: {
  teamId: number
  epoche: number
  konto: number | null
  bucketId: string
  userKey: CryptoKey
  promise: Promise<void>
} | null = null
let teamAbgleichNachholen: 'netz' | 'sitzung' | null = null
const ANKER_PRAEFIX = 'mss:team_vault_anchor:konto:'

interface TeamAnker {
  lastBucketId: string
  lastKeyVersion: number
  hasSeenV2: boolean
  ownerUserId?: number
  ownerSigningPublicKey?: string
}

function ankerSchluessel(konto: number | null, teamId: number): string | null {
  if (konto === null || typeof localStorage === 'undefined') return null
  return `${ANKER_PRAEFIX}${konto}:team:${teamId}`
}

function ankerLesen(konto: number | null, teamId: number): TeamAnker | null {
  const schluessel = ankerSchluessel(konto, teamId)
  if (!schluessel) return null
  try {
    const roh = localStorage.getItem(schluessel)
    if (!roh) return null
    const parsed = JSON.parse(roh) as Partial<TeamAnker>
    if (typeof parsed.lastBucketId !== 'string' || typeof parsed.lastKeyVersion !== 'number') return null
    return {
      lastBucketId: parsed.lastBucketId,
      lastKeyVersion: parsed.lastKeyVersion,
      hasSeenV2: parsed.hasSeenV2 === true,
      ...(typeof parsed.ownerUserId === 'number' ? { ownerUserId: parsed.ownerUserId } : {}),
      ...(typeof parsed.ownerSigningPublicKey === 'string' && parsed.ownerSigningPublicKey
        ? { ownerSigningPublicKey: parsed.ownerSigningPublicKey }
        : {}),
    }
  } catch {
    return null
  }
}

function ankerSchreiben(konto: number | null, teamId: number, anker: TeamAnker): void {
  const schluessel = ankerSchluessel(konto, teamId)
  if (!schluessel) return
  try {
    localStorage.setItem(schluessel, JSON.stringify(anker))
  } catch {
    // Quota-Fehler darf Entsperren nicht blockieren.
  }
}

function ankerLoeschen(konto: number | null, teamId: number): void {
  const schluessel = ankerSchluessel(konto, teamId)
  if (!schluessel) return
  try {
    localStorage.removeItem(schluessel)
  } catch (err) {
    still(err, 'teamVaultStore:ankerLoeschen')
  }
}

/**
 * Räumt die Reste des geteilten Team-Passworts weg: eigene Sperrfrist,
 * eigenen Leak-Schalter und das eigene Biometrie-Fach samt Keyring-Eintrag.
 * Alles davon gilt seit 11/2026 zentral aus dem privaten Tresor.
 */
function altlastenAufraeumen(teamId: number): void {
  if (typeof localStorage === 'undefined') return
  const schluessel = [
    `mss_team_vault_auto_lock_${teamId}`,
    `mss_team_vault_lock_blur_${teamId}`,
    `mss_team_vault_leak_check_${teamId}`,
    `mss_team_vault_bio_${teamId}`,
  ]
  let hatteBio = false
  for (const k of schluessel) {
    if (k.endsWith(`_bio_${teamId}`) && localStorage.getItem(k) === 'true') hatteBio = true
    localStorage.removeItem(k)
  }
  if (hatteBio) {
    biometrieLoeschen(`team_vault_biometric_key_${teamId}`).catch((err: unknown) => {
      still(err, 'teamVaultStore:bioAltAufraeumen')
    })
  }
}

export const useTeamVaultStore = create<TeamVaultState>((set, get) => ({
  teamId: null,
  bucketId: null,
  keyVersion: null,
  fingerprint: null,
  isInitialized: false,
  isUnlocked: false,
  isUnlocking: false,
  needsRotation: false,
  needsSlot: false,
  isOwner: false,
  canAccessVault: true,
  userKey: null,
  items: [],
  serverRevision: 0,
  syncStatus: 'idle',
  error: null,
  anchorConflictFingerprint: null,
  rotationState: null,
  pendingBucketId: null,
  lastActivityTime: Date.now(),

  recordActivity: () => {
    set({ lastActivityTime: Date.now() })
  },

  checkAutoLock: () => {
    const { isUnlocked, lastActivityTime } = get()
    if (!isUnlocked) return
    // Der Team-Tresor folgt der Karte: Ist der private Tresor zu, ist er es auch.
    const persoenlich = useVaultStore.getState()
    if (!persoenlich.isUnlocked) {
      get().lock()
      return
    }
    // Die Frist kommt zentral aus dem privaten Tresor.
    if (persoenlich.autoLockMinutes <= 0) return
    const vergangenMs = Date.now() - lastActivityTime
    if (vergangenMs >= persoenlich.autoLockMinutes * 60 * 1000) {
      get().lock()
    }
  },

  loadStatus: async (teamId: number) => {
    const epoche = teamSitzungsEpoche
    const konto = angemeldetesKonto()
    try {
      const res = await teamsApi.getVaultStatus(teamId)
      if (teamSitzungsEpoche !== epoche || angemeldetesKonto() !== konto) return null
      if (res.bucket_id) teamFuerBucketMerken(res.bucket_id, teamId)
      if (res.pending_bucket_id) teamFuerBucketMerken(res.pending_bucket_id, teamId)
      altlastenAufraeumen(teamId)
      const vorher = get()
      if (vorher.teamId !== teamId) {
        if (vorher.userKey) {
          miniaturenFuerSchluesselLeeren(vorher.userKey)
        }
        aktiverTeamSync = null
        teamAbgleichNachholen = null
      }
      set((state) => ({
        teamId,
        isInitialized: res.is_setup,
        // Solange entsperrt, gehören Schlüsselstand und Bucket dem DEK im
        // Speicher — nicht dem Serverstand. So erkennt die Ansicht, wenn
        // anderswo rotiert wurde, ohne den offenen Tresor zu zerreißen.
        ...(state.isUnlocked && state.teamId === teamId
          ? {}
          : { keyVersion: res.key_version, bucketId: res.bucket_id }),
        needsRotation: res.needs_rotation,
        isOwner: res.is_owner,
        canAccessVault: res.can_access_vault ?? true,
        rotationState: res.rotation_state ?? null,
        pendingBucketId: res.pending_bucket_id ?? null,
        // Wenn das Team wechselt und vorher ein anderer Tresor offen war:
        ...(state.teamId !== teamId
          ? {
              fingerprint: null,
              anchorConflictFingerprint: null,
              isUnlocked: false,
              userKey: null,
              items: [],
              serverRevision: 0,
              syncStatus: 'idle',
              needsSlot: false,
            }
          : {}),
      }))
      return res
    } catch (err: unknown) {
      if (teamSitzungsEpoche !== epoche || angemeldetesKonto() !== konto) return null
      set({ error: err instanceof Error ? err.message : 'Fehler beim Laden des Team-Tresors' })
      return null
    }
  },

  setup: async (teamId: number) => {
    const epoche = teamSitzungsEpoche
    const konto = angemeldetesKonto()
    const istAbgebrochen = () => teamSitzungsEpoche !== epoche || angemeldetesKonto() !== konto || !useVaultStore.getState().isUnlocked
    try {
      // Die Karte steckt: Ohne offenen privaten Tresor gibt es keinen Team-Tresor.
      if (!useVaultStore.getState().isUnlocked) {
        set({ error: i18n.t('teams.vaultBrauchtKarte') })
        return false
      }
      if (konto === null) {
        set({ error: i18n.t('teams.vaultKeinKonto') })
        return false
      }
      let geraet: Awaited<ReturnType<typeof ensureAccountKeys>>
      try {
        geraet = await ensureAccountKeys()
      } catch (err) {
        if (err instanceof KontoSchluesselNichtUebertragenError) {
          set({ error: i18n.t('teams.vaultBrauchtSchluesselUebertragung') })
          return false
        }
        throw err
      }
      if (istAbgebrochen()) return false
      if (!geraet.kontoPaar) {
        set({ error: i18n.t('messenger.accountKeyMissing') })
        return false
      }
      const { dek, schluessel, bucketId } = await erzeugeTeamSchluessel()
      try {
        if (istAbgebrochen()) return false
        await teamsApi.setupVault(teamId, { bucket_id: bucketId })
        if (istAbgebrochen()) return false
        teamFuerBucketMerken(bucketId, teamId)
        await get().huellenHinterlegen(teamId, dek, 1)
        if (istAbgebrochen()) return false
        try {
          await teamsApi.getOwnKeyslot(teamId)
        } catch {
          // Die eigene Hülle liegt nicht: Ohne sie sperrt sich der Gründer
          // mit dem frischen Tresor selbst aus. Der Tresor ist leer (niemand
          // konnte je entsperren), also zurücksetzen und neu anfangen.
          set({ error: i18n.t('teams.vaultSetupUnvollstaendig') })
          return false
        }
        if (istAbgebrochen()) return false
        const fp = await teamFingerprint(teamId, bucketId)
        if (istAbgebrochen()) return false
        ankerSchreiben(konto, teamId, {
          lastBucketId: bucketId,
          lastKeyVersion: 1,
          hasSeenV2: true,
          ownerUserId: konto,
          ...(geraet.kontoSignaturPaar?.publicKeyJwk
            ? { ownerSigningPublicKey: geraet.kontoSignaturPaar.publicKeyJwk }
            : {}),
        })
        set({
          teamId,
          bucketId,
          keyVersion: 1,
          fingerprint: fp,
          isInitialized: true,
          isUnlocked: true,
          needsRotation: false,
          needsSlot: false,
          userKey: schluessel,
          items: [],
          serverRevision: 0,
          error: null,
        })
        blobBasisSetzen(teamId)
        await ablageLaden(bucketId).catch(() => {})
        return true
      } finally {
        dek.fill(0)
      }
    } catch (err: unknown) {
      if (istAbgebrochen()) return false
      set({ error: err instanceof Error ? err.message : 'Fehler beim Einrichten des Team-Tresors' })
      return false
    }
  },

  huellenHinterlegen: async (teamId: number, dek: Uint8Array, keyVersion: number) => {
    // Alle Mitglieder bekommen eine Hülle — auch ohne Tresor-Recht: Lesen
    // sperrt der Server (Sync, Blobs und Slot-Abruf sind getrennt verriegelt).
    // Dafür ist eine spätere Rechtevergabe sofort wirksam, ohne Rotation.
    const detail = await teamsApi.get(teamId)
    const mitglieder = detail.members ?? []
    const aktuellesKonto = angemeldetesKonto()
    if (aktuellesKonto == null) {
      throw new Error(i18n.t('teams.vaultKeinKonto'))
    }
    const teamOwnerId =
      detail.owner_user_id ??
      mitglieder.find((m) => m.role === 'owner')?.user_id
    if (teamOwnerId === undefined || teamOwnerId !== aktuellesKonto) {
      throw new Error(i18n.t('teams.vaultNurGruenderHuellen'))
    }
    const issuerUserId = aktuellesKonto
    const bucketId = await sha256Hex(dek)
    const oeffentlich = await kontoOeffentlichViele(mitglieder.map((m) => m.user_id))
    const slots: { user_id: number; wrapped_dek: string }[] = []
    const uebersprungen: string[] = []
    for (const m of mitglieder) {
      const konto = oeffentlich.get(m.user_id)
      if (!konto) {
        // Noch keine E2EE-Identität (nie im Messenger gewesen): Die nächste
        // Rotation holt die Hülle nach, sobald die Identität existiert.
        uebersprungen.push(m.username)
        continue
      }
      const kontext: TeamHuelleKontext = {
        teamId,
        bucketId,
        keyVersion,
        recipientUserId: m.user_id,
        issuerUserId,
      }
      slots.push({ user_id: m.user_id, wrapped_dek: await teamSchluesselVerpacken(dek, konto.public_key, kontext) })
    }
    if (slots.length > 0) {
      await teamsApi.uploadKeyslots(teamId, { key_version: keyVersion, slots })
    }
    return { verpackt: slots.length, uebersprungen }
  },

  unlock: async (teamId: number, opts?: { bestaetigterFingerprint?: string }) => {
    // Die Karte steckt: Ohne offenen privaten Tresor öffnet auch der Team-Tresor nicht.
    if (!useVaultStore.getState().isUnlocked) {
      set({ error: i18n.t('teams.vaultBrauchtKarte') })
      return false
    }
    const konto = angemeldetesKonto()
    if (konto === null) {
      set({ error: i18n.t('teams.vaultKeinKonto') })
      return false
    }
    const epoche = (teamSitzungsEpoche += 1)
    const istAbgebrochen = () => teamSitzungsEpoche !== epoche || angemeldetesKonto() !== konto || !useVaultStore.getState().isUnlocked
    const abbrechen = (): false => {
      if (teamSitzungsEpoche === epoche) set({ isUnlocking: false })
      return false
    }
    const bestaetigterFp = opts?.bestaetigterFingerprint
    set({
      isUnlocking: true,
      error: null,
      needsSlot: false,
      ...(bestaetigterFp ? {} : { anchorConflictFingerprint: null }),
    })
    let hatteGepinntenSignaturSchluessel = false
    let hatteAnkerIssuer = false
    let konfliktBucketId: string | null = null
    try {
      const status = await get().loadStatus(teamId)
      if (istAbgebrochen()) return abbrechen()
      const stand = get()
      if (!status || stand.teamId !== teamId) {
        set({ isUnlocking: false })
        return false
      }
      if (!stand.isInitialized || !stand.bucketId) {
        set({ isUnlocking: false, error: 'Team-Tresor ist noch nicht eingerichtet' })
        return false
      }
      konfliktBucketId = stand.bucketId
      if (!stand.canAccessVault) {
        set({ isUnlocking: false, error: i18n.t('teams.vaultKeinZugriff') })
        return false
      }
      let slot: { key_version: number; wrapped_dek: string }
      try {
        slot = await teamsApi.getOwnKeyslot(teamId)
      } catch (err) {
        if (istAbgebrochen()) return abbrechen()
        // Nur 404 heißt „noch nicht freigeschaltet“ — alles andere (Netz,
        // Server) ist ein echter Fehler und läuft in die äußere Behandlung.
        if (err instanceof SanitizedApiError && err.status === 404) {
          set({ isUnlocking: false, needsSlot: true })
          return false
        }
        throw err
      }
      if (istAbgebrochen()) return abbrechen()
      if (stand.keyVersion !== null && slot.key_version !== stand.keyVersion) {
        set({ isUnlocking: false, error: i18n.t('teams.vaultAnkerKonflikt') })
        return false
      }
      const aktuellerFp = await teamFingerprint(teamId, stand.bucketId)
      if (istAbgebrochen()) return abbrechen()
      if (bestaetigterFp && aktuellerFp !== bestaetigterFp) {
        set({
          isUnlocking: false,
          error: i18n.t('teams.vaultAnkerKonflikt'),
          anchorConflictFingerprint: null,
        })
        return false
      }
      const anker = ankerLesen(konto, teamId)
      hatteAnkerIssuer = anker?.ownerUserId !== undefined
      if (
        !bestaetigterFp &&
        anker &&
        (slot.key_version < anker.lastKeyVersion ||
          (anker.lastKeyVersion === slot.key_version &&
            anker.lastBucketId.toLowerCase() !== stand.bucketId.toLowerCase()))
      ) {
        set({
          isUnlocking: false,
          error: i18n.t('teams.vaultAnkerKonflikt'),
          anchorConflictFingerprint: aktuellerFp,
        })
        return false
      }
      let geraet: Awaited<ReturnType<typeof ensureAccountKeys>>
      try {
        geraet = await ensureAccountKeys()
      } catch (err) {
        if (istAbgebrochen()) return abbrechen()
        if (err instanceof KontoSchluesselNichtUebertragenError) {
          set({ isUnlocking: false, error: i18n.t('teams.vaultBrauchtSchluesselUebertragung') })
          return false
        }
        throw err
      }
      if (istAbgebrochen()) return abbrechen()
      if (!geraet.kontoPaar) {
        set({ isUnlocking: false, error: i18n.t('messenger.accountKeyMissing') })
        return false
      }
      const detail = await teamsApi.get(teamId).catch(() => null)
      if (istAbgebrochen()) return abbrechen()
      const detailOwnerId = detail?.owner_user_id ?? detail?.members?.find((m) => m.role === 'owner')?.user_id
      const issuerUserId = bestaetigterFp ? detailOwnerId : (anker?.ownerUserId ?? detailOwnerId)
      if (issuerUserId === undefined) {
        set({ isUnlocking: false, error: i18n.t('teams.vaultAnkerKonflikt') })
        return false
      }

      hatteGepinntenSignaturSchluessel = Boolean(anker?.ownerSigningPublicKey)
      let gepinnterSignaturSchluessel = bestaetigterFp ? undefined : anker?.ownerSigningPublicKey
      if (!gepinnterSignaturSchluessel) {
        const geladen = await kontoOeffentlichViele([issuerUserId]).catch(() => null)
        if (istAbgebrochen()) return abbrechen()
        gepinnterSignaturSchluessel = geladen?.get(issuerUserId)?.signing_public_key
      }
      // Fail-closed: kein Signaturschlüssel geladen -> v2-Hüllen niemals ungepinnt annehmen.
      const pruefFn = gepinnterSignaturSchluessel
        ? (daten: string, signatur: string, userId: number) =>
            userId === issuerUserId ? pruefe(daten, signatur, gepinnterSignaturSchluessel) : Promise.resolve(false)
        : async () => false

      const ausgepackt = await teamSchluesselAuspacken(
        slot.wrapped_dek,
        geraet.kontoPaar.privateKeyJwk,
        {
          teamId,
          bucketId: stand.bucketId,
          keyVersion: slot.key_version,
          recipientUserId: konto,
          issuerUserId,
          erlaubeLegacyV1: Boolean(bestaetigterFp) || !anker?.hasSeenV2,
        },
        pruefFn,
      )
      const { dek, schluessel, bucketId: abgeleitet, huelleVersion } = ausgepackt
      try {
        if (istAbgebrochen()) return abbrechen()
        if (abgeleitet.toLowerCase() !== stand.bucketId.toLowerCase()) {
          set({ isUnlocking: false, error: i18n.t('teams.vaultHuellePasstNicht') })
          return false
        }

        teamFuerBucketMerken(stand.bucketId, teamId)

        // Cached Blobs vorab entschlüsseln für sofortige Anzeige
        const gespeicherte = blobsLesen(stand.bucketId)
        const vorabItems: VaultItem[] = []
        for (const b of gespeicherte) {
          if (b.is_deleted) continue
          try {
            const dec = await decryptVaultEntry(b.ciphertext, schluessel, b.id)
            if (istAbgebrochen()) return abbrechen()
            if (dec && dec[VAULT_TOMBSTONE_MARKER] !== true) {
              vorabItems.push({ ...(dec as unknown as VaultItem), id: b.id, revision: b.revision })
            }
          } catch (err) {
            still(err, 'teamVaultStore:vorabDecrypt')
          }
        }

        ankerSchreiben(konto, teamId, {
          lastBucketId: stand.bucketId,
          lastKeyVersion: slot.key_version,
          hasSeenV2: huelleVersion === 2 || (!bestaetigterFp && Boolean(anker?.hasSeenV2)),
          ownerUserId: ausgepackt.issuerUserId ?? issuerUserId,
          ...(huelleVersion === 2 && gepinnterSignaturSchluessel
            ? { ownerSigningPublicKey: gepinnterSignaturSchluessel }
            : !bestaetigterFp && anker?.ownerSigningPublicKey
              ? { ownerSigningPublicKey: anker.ownerSigningPublicKey }
              : {}),
        })

        set({
          teamId,
          userKey: schluessel,
          keyVersion: slot.key_version,
          bucketId: stand.bucketId,
          fingerprint: aktuellerFp,
          anchorConflictFingerprint: null,
          isUnlocked: true,
          isUnlocking: false,
          needsSlot: false,
          items: vorabItems,
          error: null,
        })
        blobBasisSetzen(teamId)
        await ablageLaden(stand.bucketId).catch(() => {})
        if (istAbgebrochen()) return false
        await get().syncWithServer(teamId)
        return !istAbgebrochen()
      } finally {
        dek.fill(0)
      }
    } catch (err: unknown) {
      if (istAbgebrochen()) return abbrechen()
      let anchorConflictFingerprint: string | null = null
      if (
        !bestaetigterFp &&
        konfliktBucketId &&
        err instanceof TeamHuelleVertrauensFehler &&
        ((err.grund === 'signatur' && hatteGepinntenSignaturSchluessel) ||
          (err.grund === 'issuer' && hatteAnkerIssuer))
      ) {
        anchorConflictFingerprint = await teamFingerprint(teamId, konfliktBucketId)
        if (istAbgebrochen()) return abbrechen()
      }
      set({
        isUnlocking: false,
        error: err instanceof Error ? err.message : 'Fehler beim Entsperren des Team-Tresors',
        anchorConflictFingerprint,
      })
      return false
    }
  },

  ankerBestaetigen: async (teamId: number) => {
    const { teamId: aktuellesTeam, anchorConflictFingerprint: erwarteterFp } = get()
    if (!erwarteterFp || aktuellesTeam !== teamId) return false
    return await get().unlock(teamId, { bestaetigterFingerprint: erwarteterFp })
  },

  rotateVault: async (teamId: number, nachweis: TeamVaultRotationNachweis = {}) => {
    const { teamId: aktivesTeam, items, userKey, bucketId } = get()
    if (aktivesTeam !== teamId || !userKey || !bucketId || !useVaultStore.getState().isUnlocked) return false
    const epoche = teamSitzungsEpoche
    const konto = angemeldetesKonto()
    const istAbgebrochen = () =>
      teamSitzungsEpoche !== epoche ||
      angemeldetesKonto() !== konto ||
      get().teamId !== teamId ||
      get().userKey !== userKey ||
      !useVaultStore.getState().isUnlocked

    try {
      // Eine hängende Vorbereitung (z. B. nach Absturz) trägt einen verlorenen
      // Schlüssel: Der DEK liegt nirgends, also Abbruch und von vorn. Der
      // Abbruch ohne Vorbereitung ist ein harmloser Nullauf.
      await teamsApi.rotationAbort(teamId).catch(() => {})
      if (istAbgebrochen()) return false
      const { rotationJournalSchreiben } = await import('./vaultRotation')
      rotationJournalSchreiben(`team-${teamId}`, null)

      const status = await teamsApi.getVaultStatus(teamId)
      if (istAbgebrochen()) return false
      const naechsterStand = (status.key_version ?? 1) + 1
      const neu = await erzeugeTeamSchluessel()
      try {
        if (istAbgebrochen()) return false
        const { rotateVaultCore } = await import('./vaultRotation')
        await rotateVaultCore({
          scope: `team-${teamId}`,
          items,
          neuerKey: neu.schluessel,
          neueBucketId: neu.bucketId,
          istAbgebrochen,
          // Kein Salt (kein KDF-Produkt), kein Datei-Backup (Rollback-Fenster genügt).
          transformItem: async (item) => {
            // Blob-Schluessel auf den neuen Team-Schluessel umwickeln; Chunks bleiben.
            if (!item.datei) return item
            const wickeln = async (kopf: unknown) =>
              istBlobKopf(kopf) ? blobSchluesselNeuWickeln(kopf, userKey, neu.schluessel, item.id) : kopf
            const datei = { ...item.datei }
            datei.original = (await wickeln(datei.original)) as typeof datei.original
            if (datei.vorschau) datei.vorschau = (await wickeln(datei.vorschau)) as typeof datei.vorschau
            if (datei.miniatur) datei.miniatur = (await wickeln(datei.miniatur)) as typeof datei.miniatur
            if (datei.frueher) {
              const frueher = []
              for (const f of datei.frueher) {
                const kopf = { ...f }
                kopf.original = (await wickeln(kopf.original)) as typeof kopf.original
                if (kopf.vorschau) kopf.vorschau = (await wickeln(kopf.vorschau)) as typeof kopf.vorschau
                if (kopf.miniatur) kopf.miniatur = (await wickeln(kopf.miniatur)) as typeof kopf.miniatur
                frueher.push(kopf)
              }
              datei.frueher = frueher as typeof datei.frueher
            }
            return { ...item, datei }
          },
          transport: {
            prepare: async (b) => {
              await teamsApi.rotationPrepare(teamId, { bucket_id: b, ...nachweis })
              // Erst weiter, wenn die Hüllen für den neuen Stand liegen —
              // sonst sperrt der Commit die Mitglieder aus. Scheitert das,
              // das Staging sofort wieder abräumen, weil rotateVaultCore
              // erst nach Rückkehr aus prepare() als vorbereitet gilt.
              try {
                await get().huellenHinterlegen(teamId, neu.dek, naechsterStand)
              } catch (err) {
                if (angemeldetesKonto() === konto) {
                  await teamsApi.rotationAbort(teamId).catch(() => {})
                }
                throw err
              }
            },
            sync: async (b, mutationen) => {
              if (mutationen.length > 0) {
                const res = await teamsApi.syncVault(teamId, {
                  bucket_id: b,
                  since_revision: 0,
                  mutations: mutationen,
                })
                return res
              }
              // Alles lesen (Seiten über server_revision).
              const alle: TeamVaultSyncResult['entries'] = []
              let seit = 0
              for (;;) {
                const res = await teamsApi.syncVault(teamId, { bucket_id: b, since_revision: seit })
                alle.push(...res.entries)
                seit = res.server_revision
                if (!res.has_more) return { server_revision: seit, entries: alle, has_more: false }
              }
            },
            commit: async () => {
              await teamsApi.rotationCommit(teamId, nachweis)
            },
            abort: async () => {
              if (angemeldetesKonto() !== konto) return
              await teamsApi.rotationAbort(teamId)
            },
          },
        })

        if (istAbgebrochen()) return false
        const fp = await teamFingerprint(teamId, neu.bucketId)
        if (istAbgebrochen()) return false

        teamFuerBucketMerken(neu.bucketId, teamId)
        try { await ablageLaden(neu.bucketId) } catch (err) { still(err, 'teamVaultStore:ablageLaden') }
        if (istAbgebrochen()) return false

        const vorherAnker = ankerLesen(konto, teamId)
        const geraet = await ensureAccountKeys().catch(() => null)
        if (istAbgebrochen()) return false
        const ownerSigningPublicKey = geraet?.kontoSignaturPaar?.publicKeyJwk ?? vorherAnker?.ownerSigningPublicKey
        ankerSchreiben(konto, teamId, {
          lastBucketId: neu.bucketId,
          lastKeyVersion: naechsterStand,
          hasSeenV2: true,
          ownerUserId: konto ?? vorherAnker?.ownerUserId,
          ...(ownerSigningPublicKey ? { ownerSigningPublicKey } : {}),
        })

        miniaturenFuerSchluesselLeeren(userKey)
        set({
          bucketId: neu.bucketId,
          keyVersion: naechsterStand,
          fingerprint: fp,
          userKey: neu.schluessel,
          needsRotation: false,
          rotationState: 'committed',
          pendingBucketId: null,
          serverRevision: 0,
          error: null,
        })
        await get().syncWithServer(teamId)
        return true
      } finally {
        neu.dek.fill(0)
      }
    } catch (err: unknown) {
      if (istAbgebrochen()) return false
      set({ error: err instanceof Error ? err.message : 'Fehler beim Erneuern des Team-Schlüssels' })
      return false
    }
  },
  abortRotation: async (teamId: number) => {
    try {
      await teamsApi.rotationAbort(teamId)
    } finally {
      const { rotationJournalSchreiben } = await import('./vaultRotation')
      rotationJournalSchreiben(`team-${teamId}`, null)
      set({ rotationState: null, pendingBucketId: null })
    }
  },

  rollbackRotation: async (teamId: number, nachweis: TeamVaultRotationNachweis = {}) => {
    const konto = angemeldetesKonto()
    const bisherigerBucket = get().bucketId
    try {
      await teamsApi.rotationRollback(teamId, nachweis)
      ankerLoeschen(konto, teamId)
      if (angemeldetesKonto() !== konto) return true
      teamSitzungsEpoche += 1
      aktiverTeamSync = null
      teamAbgleichNachholen = null
      miniaturenFuerSchluesselLeeren(get().userKey)
      blobBasisSetzen(null)
      if (bisherigerBucket) blobsSchreiben(bisherigerBucket, [])
      set({
        rotationState: null,
        pendingBucketId: null,
        fingerprint: null,
        anchorConflictFingerprint: null,
        isUnlocked: false,
        userKey: null,
        items: [],
        serverRevision: 0,
        syncStatus: 'idle',
      })
      await get().loadStatus(teamId)
      return true
    } catch {
      return false
    }
  },

  resetVault: async (teamId: number, nachweis: Record<string, unknown>, bestaetigung: string) => {
    const konto = angemeldetesKonto()
    const bisherigerBucket = get().bucketId
    await teamsApi.resetVault(teamId, {
      ...nachweis,
      confirmation: bestaetigung,
    })
    ankerLoeschen(konto, teamId)
    if (angemeldetesKonto() !== konto) return
    teamSitzungsEpoche += 1
    aktiverTeamSync = null
    teamAbgleichNachholen = null
    miniaturenFuerSchluesselLeeren(get().userKey)
    blobBasisSetzen(null)
    if (bisherigerBucket) blobsSchreiben(bisherigerBucket, [])
    set({
      isInitialized: false,
      isUnlocked: false,
      userKey: null,
      bucketId: null,
      keyVersion: null,
      fingerprint: null,
      anchorConflictFingerprint: null,
      needsRotation: false,
      needsSlot: false,
      items: [],
      serverRevision: 0,
      syncStatus: 'idle',
      error: null,
    })
  },

  lock: () => {
    teamSitzungsEpoche += 1
    aktiverTeamSync = null
    teamAbgleichNachholen = null
    miniaturenFuerSchluesselLeeren(get().userKey)
    blobBasisSetzen(null)
    set({
      isUnlocked: false,
      isUnlocking: false,
      fingerprint: null,
      anchorConflictFingerprint: null,
      userKey: null,
      items: [],
      serverRevision: 0,
      syncStatus: 'idle',
      error: null,
    })
  },

  syncWithServer: async (teamId: number) => {
    const { bucketId, userKey, serverRevision, syncStatus } = get()
    const epoche = teamSitzungsEpoche
    const konto = angemeldetesKonto()
    if (
      aktiverTeamSync &&
      aktiverTeamSync.teamId === teamId &&
      aktiverTeamSync.epoche === epoche &&
      aktiverTeamSync.konto === konto &&
      aktiverTeamSync.bucketId === bucketId &&
      aktiverTeamSync.userKey === userKey &&
      syncStatus === 'syncing'
    ) {
      return aktiverTeamSync.promise
    }
    if (!bucketId || !userKey) return
    const istAbgebrochen = () =>
      teamSitzungsEpoche !== epoche ||
      angemeldetesKonto() !== konto ||
      get().userKey !== userKey

    set({ syncStatus: 'syncing' })
    const lauf = (async () => {
      try {
        const map = new Map(get().items.map((i) => [i.id, i]))
        const gespeicherte = new Map(blobsLesen(bucketId).map((b) => [b.id, b]))
        let aktuelleRevision = serverRevision
        let hasMore = true

        while (hasMore) {
          const res = await teamsApi.syncVault(teamId, {
            bucket_id: bucketId,
            since_revision: aktuelleRevision,
          })
          if (istAbgebrochen()) return

          for (const entry of res.entries) {
            // Revisions-Rückschritt: ein älterer Serverstand ersetzt keinen neueren.
            const bekannt = map.get(entry.id)
            if (bekannt && typeof bekannt.revision === 'number' && entry.revision < bekannt.revision) {
              console.warn(`Team-Tresor-Sync: Revisions-Rückschritt für ${entry.id} ignoriert.`)
              continue
            }
            // Löschungen nur mit Tombstone-Beweis im Umschlag (wie privat seit dem Audit).
            let entschluesselt: Record<string, unknown> | null = null
            try {
              entschluesselt = await decryptVaultEntry(entry.ciphertext, userKey, entry.id)
            } catch {
              entschluesselt = null
            }
            if (istAbgebrochen()) return
            const istGrab = entschluesselt?.[VAULT_TOMBSTONE_MARKER] === true
            if (entry.is_deleted || istGrab) {
              if (istGrab) {
                map.delete(entry.id)
              } else {
                console.warn(`Team-Tresor-Sync: unbelegte Löschung für ${entry.id} ignoriert.`)
              }
              continue
            }
            if (!entschluesselt) {
              console.error(`Konnte Team-Tresor Eintrag ${entry.id} nicht entschlüsseln.`)
              continue
            }
            map.set(entry.id, {
              ...(entschluesselt as unknown as VaultItem),
              id: entry.id,
              revision: entry.revision,
            })
          }

          for (const entry of res.entries) {
            gespeicherte.set(entry.id, {
              id: entry.id,
              ciphertext: entry.ciphertext,
              revision: entry.revision,
              is_deleted: entry.is_deleted,
            })
          }

          aktuelleRevision = res.server_revision
          hasMore = !!res.has_more
        }

        if (istAbgebrochen()) return
        blobsSchreiben(bucketId, Array.from(gespeicherte.values()))

        set({
          items: Array.from(map.values()),
          serverRevision: aktuelleRevision,
          syncStatus: 'idle',
          error: null,
        })
      } catch (err: unknown) {
        if (istAbgebrochen()) return
        const istNetzAusfall =
          isNetworkOrOfflineError(err) ||
          istZeitueberschreitung(err) ||
          (err instanceof SanitizedApiError &&
            (err.status === 502 || err.status === 503 || err.status === 504))
        set({
          syncStatus: istNetzAusfall ? 'offline' : 'error',
          error: err instanceof Error ? err.message : 'Sync-Fehler',
        })
      }
    })().finally(() => {
      if (aktiverTeamSync?.promise === lauf) {
        aktiverTeamSync = null
      }
    })
    aktiverTeamSync = { teamId, epoche, konto, bucketId, userKey, promise: lauf }
    return lauf
  },

  saveItem: async (item: Partial<VaultItem>) => {
    const { teamId, bucketId, userKey, items } = get()
    if (!teamId || !bucketId || !userKey) throw new Error('Team-Tresor ist gesperrt')

    const id = item.id || crypto.randomUUID()
    const now = Date.now()
    const existing = items.find((i) => i.id === id)
    const revision = (existing?.revision || 0) + 1

    const vollstaendig: VaultItem = {
      service: '',
      username: '',
      password: '',
      ...existing,
      ...item,
      id,
      revision,
      createdAt: existing?.createdAt || now,
      updatedAt: now,
    }

    const ciphertext = await encryptVaultEntry(vollstaendig as unknown as Record<string, unknown>, userKey, id)
    const mutation: TeamVaultMutationItem = {
      id,
      ciphertext,
      revision,
      // Papierkorb ist ein Flag im Umschlag, keine Löschung. Gelöscht wird
      // ausschließlich über deleteItem mit Tombstone-Beweis.
      is_deleted: false,
    }

    const res = await teamsApi.syncVault(teamId, {
      bucket_id: bucketId,
      since_revision: get().serverRevision,
      mutations: [mutation],
    })

    // Konflikt: ein anderes Mitglied war schneller. Serverstand holen statt
    // lokal so zu tun, als wäre gespeichert worden.
    if (Array.isArray(res.conflicts) && res.conflicts.includes(id)) {
      await get().syncWithServer(teamId)
      throw new Error('Konflikt: Eintrag wurde zwischenzeitlich geändert. Neueste Fassung wurde geladen.')
    }

    const aktuelleBlobs = blobsLesen(bucketId).filter((b) => b.id !== id)
    blobsSchreiben(bucketId, [...aktuelleBlobs, { id, ciphertext, revision, is_deleted: false }])

    set((state) => ({
      items: [...state.items.filter((i) => i.id !== id), vollstaendig],
      serverRevision: res.server_revision,
    }))
    return id
  },

  aendern: async (id: string, aenderung: Partial<VaultItem> | ((frisch: VaultItem) => Partial<VaultItem> | undefined)) => {
    const frisch = get().items.find((i) => i.id === id)
    if (!frisch) return
    const ergebnis = typeof aenderung === 'function' ? aenderung(frisch) : aenderung
    if (!ergebnis) return
    await get().saveItem({ ...frisch, ...ergebnis })
  },

  deleteItem: async (id: string) => {
    const { teamId, bucketId, userKey, items } = get()
    if (!teamId || !bucketId || !userKey) throw new Error('Team-Tresor ist gesperrt')

    const existing = items.find((i) => i.id === id)
    if (!existing) return

    if (existing.datei) {
      blobBasisSetzen(teamId)
      const blobs = dateiBlobs(existing.datei)
      for (const b of blobs) {
        blobLoeschen(bucketId, b.id, b.loeschen).catch(() => {})
        void offlineLoesen(b.id)
      }
    }

    const now = Date.now()
    // Endgültiges Löschen trägt seinen Beweis im Umschlag (Tombstone-Marker),
    // wie im privaten Tresor. `is_deleted` allein löscht nirgendwo mehr.
    const grab = {
      [VAULT_TOMBSTONE_MARKER]: true,
      deletedAt: now,
      updatedAt: now,
    }
    const ciphertext = await encryptVaultEntry(grab, userKey, id)
    const trashed: VaultItem = {
      ...existing,
      trashedAt: now,
      updatedAt: now,
      revision: existing.revision + 1,
    }
    const mutation: TeamVaultMutationItem = {
      id,
      ciphertext,
      revision: trashed.revision,
      is_deleted: true,
    }

    const res = await teamsApi.syncVault(teamId, {
      bucket_id: bucketId,
      since_revision: get().serverRevision,
      mutations: [mutation],
    })

    if (Array.isArray(res.conflicts) && res.conflicts.includes(id)) {
      await get().syncWithServer(teamId)
      throw new Error('Konflikt: Eintrag wurde zwischenzeitlich geändert. Neueste Fassung wurde geladen.')
    }

    const aktuelleBlobs = blobsLesen(bucketId).filter((b) => b.id !== id)
    blobsSchreiben(bucketId, [...aktuelleBlobs, { id, ciphertext, revision: mutation.revision, is_deleted: true }])

    set((state) => ({
      items: state.items.filter((i) => i.id !== id),
      serverRevision: res.server_revision,
    }))
  },

  trashItem: async (id: string) => {
    const existing = get().items.find((i) => i.id === id)
    if (!existing) return
    await get().saveItem({ ...existing, trashedAt: Date.now() })
  },

  restoreItem: async (id: string) => {
    const { items, saveItem } = get()
    const existing = items.find((i) => i.id === id)
    if (!existing) return
    const restored = { ...existing }
    delete restored.trashedAt
    await saveItem(restored)
  },

  setArchived: async (id: string, archiviert: boolean) => {
    const existing = get().items.find((i) => i.id === id)
    if (!existing) return
    const updated = { ...existing }
    if (archiviert) {
      updated.archivedAt = Date.now()
    } else {
      delete updated.archivedAt
    }
    await get().saveItem(updated)
  },

  emptyTrash: async () => {
    const imPapierkorb = get().items.filter((i) => i.trashedAt)
    for (const item of imPapierkorb) {
      await get().deleteItem(item.id)
    }
  },

  toggleFavorite: async (id: string) => {
    const existing = get().items.find((i) => i.id === id)
    if (!existing) return
    await get().saveItem({ ...existing, isFavorite: !existing.isFavorite })
  },

  markUsed: async (id: string) => {
    const existing = get().items.find((i) => i.id === id)
    if (!existing) return
    await get().saveItem({ ...existing, lastUsedAt: Date.now() })
  },

  ordnerAnlegen: async (name: string, ordner?: string) => {
    return await get().saveItem({
      service: name,
      category: 'ordner',
      ordner,
    })
  },

  dateiHinzufuegen: async (datei: File, ordner?: string) => {
    const { teamId, userKey, bucketId } = get()
    if (!teamId || !userKey || !bucketId) throw new Error(i18n.t('mss.vault.errors.locked'))
    blobBasisSetzen(teamId)
    const id = window.crypto.randomUUID()
    const { vorschau, miniatur, ...bild } = await bildAngaben(datei)
    const angaben = await dateiVorbereiten(datei, userKey, bucketId, id, () => get().userKey !== userKey, { vorschau, miniatur })
    try {
      if (get().userKey !== userKey) throw new Error(i18n.t('mss.vault.errors.locked'))
      await get().saveItem({ id, service: datei.name, category: 'datei', datei: { ...angaben, ...bild }, ordner })
    } finally {
      vorbereitungAbschliessen(angaben)
    }
    await uploadsFortsetzen(bucketId).catch(() => {})
    return id
  },

  dateiErsetzen: async (id: string, inhalt: Blob) => {
    const { teamId, userKey, bucketId } = get()
    if (!teamId || !userKey || !bucketId) throw new Error(i18n.t('mss.vault.errors.locked'))
    blobBasisSetzen(teamId)
    const alt = get().items.find((i) => i.id === id)
    if (!alt?.datei) throw new Error(i18n.t('mss.vault.dateien.oeffnenFehler'))
    const { vorschau, miniatur, ...bild } = await bildAngaben(inhalt)
    const warAngeheftet = (await angeheftet([alt.datei.original.id])).size > 0
    const neu = await dateiVorbereiten(inhalt, userKey, bucketId, id, () => get().userKey !== userKey, {
      vorschau,
      miniatur,
      original: warAngeheftet ? 'immer' : undefined,
    })
    try {
      if (get().userKey !== userKey) throw new Error(i18n.t('mss.vault.errors.locked'))
      let gefunden = false
      let loeschBlobs: { id: string; loeschen: string }[] = []
      await get().aendern(id, (jetzt) => {
        if (!jetzt.datei) throw new Error(i18n.t('mss.vault.dateien.oeffnenFehler'))
        gefunden = true
        const { frueher = [], ...bisher } = jetzt.datei
        const versionen: DateiVersion[] = [
          { typ: bisher.typ, ersetzt: Date.now(), original: bisher.original, vorschau: bisher.vorschau, miniatur: bisher.miniatur },
          ...frueher,
        ]
        const weg = versionen.slice(VERSIONEN).flatMap((v) => [v.original, v.vorschau, v.miniatur])
        loeschBlobs = weg.map((k) => ({ id: k.id, loeschen: k.loeschen }))
        return {
          datei: {
            ...bisher,
            ...bild,
            typ: inhalt.type || bisher.typ,
            geaendert: Date.now(),
            original: neu.original,
            vorschau: neu.vorschau,
            miniatur: neu.miniatur,
            frueher: versionen.slice(0, VERSIONEN),
          },
        }
      })
      if (!gefunden) throw new Error(i18n.t('mss.vault.dateien.oeffnenFehler'))
      for (const b of loeschBlobs) {
        blobLoeschen(bucketId, b.id, b.loeschen).catch(() => {})
      }
      if (warAngeheftet) {
        await offlineAnheften(neu.original, id, userKey)
        await offlineLoesen(alt.datei.original.id)
      }
    } finally {
      vorbereitungAbschliessen(neu)
    }
    await uploadsFortsetzen(bucketId).catch(() => {})
  },

  fassungZurueckholen: async (id: string, originalId: string) => {
    const { userKey, teamId } = get()
    if (!userKey || !teamId) throw new Error(i18n.t('mss.vault.errors.locked'))
    blobBasisSetzen(teamId)
    const fassung = get().items.find((i) => i.id === id)?.datei?.frueher?.find((v) => v.original.id === originalId)
    if (!fassung) throw new Error(i18n.t('mss.vault.dateien.oeffnenFehler'))
    const inhalt = await blobLesen(fassung.original, id, userKey, fassung.typ)
    await get().dateiErsetzen(id, inhalt)
  },

  albumAnlegen: async (name: string, eintraege: string[]) => {
    const liste = [...new Set(eintraege)]
    if (liste.length > ALBUM_HOECHSTENS) throw new Error(i18n.t('mss.vault.fotos.albumVoll', { max: ALBUM_HOECHSTENS }))
    const id = window.crypto.randomUUID()
    await get().saveItem({ id, service: name, category: 'album', album: { eintraege: liste } })
    return id
  },

  albumAendern: async (id: string, { hinzu = [], weg = [] }: { hinzu?: string[]; weg?: string[] }) => {
    await get().aendern(id, (album) => {
      if (album.category !== 'album') return undefined
      const raus = new Set(weg)
      const liste = [...new Set([...(album.album?.eintraege ?? []), ...hinzu])].filter((e) => !raus.has(e))
      if (liste.length > ALBUM_HOECHSTENS) throw new Error(i18n.t('mss.vault.fotos.albumVoll', { max: ALBUM_HOECHSTENS }))
      return { album: { eintraege: liste } }
    })
  },

  migriereBase64Datei: async (item: VaultItem) => {
    const { teamId, userKey, bucketId } = get()
    if (!teamId || !userKey || !bucketId || !item.extra?.base64) return
    if (migrierendeDateien.has(item.id)) return
    migrierendeDateien.add(item.id)
    blobBasisSetzen(teamId)
    const base64Str = item.extra.base64 as string
    const bytes = base64ToBytes(base64Str)
    try {
      const mimeType = (item.extra.type as string) || 'application/octet-stream'
      const dateiBlob = new Blob([bytes as unknown as BlobPart], { type: mimeType })
      const { vorschau, miniatur, ...bild } = await bildAngaben(dateiBlob)
      const angaben = await dateiVorbereiten(dateiBlob, userKey, bucketId, item.id, () => get().userKey !== userKey, { vorschau, miniatur })
      try {
        if (get().userKey !== userKey) return
        const updatedExtra = { ...item.extra }
        delete updatedExtra.base64
        await get().saveItem({
          ...item,
          datei: { ...angaben, ...bild },
          extra: Object.keys(updatedExtra).length > 0 ? updatedExtra : undefined,
        })
      } finally {
        vorbereitungAbschliessen(angaben)
      }
      void uploadsFortsetzen(bucketId)
    } finally {
      migrierendeDateien.delete(item.id)
      bytes.fill(0)
    }
  },
}))

export const teamTresorAutoSperrQuelle: AutoSperrQuelle = {
  istEntsperrt: () => useTeamVaultStore.getState().isUnlocked,
  istBeschaeftigt: () => useTeamVaultStore.getState().isUnlocking,
  // Zentral aus dem privaten Tresor: eine Einstellung für beide.
  sperrtBeiFensterwechsel: () => useVaultStore.getState().lockOnWindowBlur,
  merkeAktivitaet: () => useTeamVaultStore.getState().recordActivity(),
  pruefeFrist: () => {
    useTeamVaultStore.getState().checkAutoLock()
  },
  sperre: () => useTeamVaultStore.getState().lock(),
}

let teamOfflineWiederholungTimer: ReturnType<typeof setInterval> | null = null
const TEAM_OFFLINE_WIEDERHOLUNG_MS = 20_000

function teamTresorZuruecksetzen(): void {
  teamSitzungsEpoche += 1
  aktiverTeamSync = null
  teamAbgleichNachholen = null
  if (teamOfflineWiederholungTimer !== null) {
    clearInterval(teamOfflineWiederholungTimer)
    teamOfflineWiederholungTimer = null
  }
  miniaturenFuerSchluesselLeeren(useTeamVaultStore.getState().userKey)
  blobBasisSetzen(null)
  useTeamVaultStore.setState({
    teamId: null,
    bucketId: null,
    keyVersion: null,
    fingerprint: null,
    anchorConflictFingerprint: null,
    isInitialized: false,
    isUnlocked: false,
    isUnlocking: false,
    needsRotation: false,
    needsSlot: false,
    isOwner: false,
    canAccessVault: true,
    userKey: null,
    items: [],
    serverRevision: 0,
    syncStatus: 'idle',
    error: null,
    rotationState: null,
    pendingBucketId: null,
  })
}

registerSessionCleanup(teamTresorZuruecksetzen)

function teamAbgleichAnstossen(anlass: 'netz' | 'vordergrund' | 'sitzung'): void {
  const { isUnlocked, teamId, userKey, bucketId, syncStatus } = useTeamVaultStore.getState()
  if (!isUnlocked || !teamId || !userKey || !bucketId) return
  if (syncStatus === 'error') {
    if (anlass !== 'sitzung') return
    useTeamVaultStore.setState({ syncStatus: 'idle', error: null })
  }
  if (anlass === 'vordergrund' && syncStatus !== 'offline') return
  if (syncStatus === 'syncing') {
    teamAbgleichNachholen =
      anlass === 'sitzung' || teamAbgleichNachholen === 'sitzung' ? 'sitzung' : 'netz'
    return
  }
  void useTeamVaultStore.getState().syncWithServer(teamId)
}

function teamOfflineWiederholungSteuern(): void {
  if (typeof window === 'undefined') return
  const { isUnlocked, teamId, userKey, bucketId, syncStatus } = useTeamVaultStore.getState()
  const sollLaufen =
    isUnlocked && Boolean(teamId) && Boolean(userKey) && Boolean(bucketId) && syncStatus === 'offline'
  if (sollLaufen && teamOfflineWiederholungTimer === null) {
    teamOfflineWiederholungTimer = setInterval(() => {
      teamAbgleichAnstossen('netz')
    }, TEAM_OFFLINE_WIEDERHOLUNG_MS)
  } else if (!sollLaufen && teamOfflineWiederholungTimer !== null) {
    clearInterval(teamOfflineWiederholungTimer)
    teamOfflineWiederholungTimer = null
  }
}

useTeamVaultStore.subscribe((jetzt, vorher) => {
  teamOfflineWiederholungSteuern()
  if (!teamAbgleichNachholen || vorher.syncStatus !== 'syncing' || jetzt.syncStatus === 'syncing') {
    return
  }
  const anlass = teamAbgleichNachholen
  teamAbgleichNachholen = null
  teamAbgleichAnstossen(anlass)
})

if (typeof window !== 'undefined') {
  window.addEventListener('online', () => teamAbgleichAnstossen('netz'))
  window.addEventListener('msm:network-online', () => teamAbgleichAnstossen('netz'))
  window.addEventListener('msm:session-restored', () => teamAbgleichAnstossen('sitzung'))
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') teamAbgleichAnstossen('vordergrund')
  })
}
beiKontowechsel(() => {
  teamTresorZuruecksetzen()
})


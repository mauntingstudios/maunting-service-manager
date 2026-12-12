import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Trash2 } from 'lucide-react'

import type { E2eeGeraetItem, EntfernenNachweis } from '@/api/social'
import { Button, Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, PasswordInput } from '@maunting/ui'
import { entferneGeraet, entferneGeraete } from '@/services/e2eeGeraet'
import { useZweitfaktor, ZweitfaktorFeld } from '@/components/auth/ZweitfaktorNachweis'
import { useAuthStore } from '@/stores/authStore'
import { toast } from '@/stores/toastStore'

interface Props {
  geraet?: E2eeGeraetItem
  geraete?: E2eeGeraetItem[]
  /** Die Vergleichszahl aus der Liste — sie steht auch auf dem Gerät selbst. */
  sicherheitsnummer?: string
  /** Vergleichszahlen für mehrere Geräte (per device_id). */
  sicherheitsnummern?: Record<string, string>
  /** Die Auswahl entfernt alle verbleibenden freigegebenen Träger des Kontoschlüssels. */
  letzterSchluesselhalter?: boolean
  onOpenChange: (offen: boolean) => void
  onEntfernt: () => Promise<void> | void
}

/**
 * Die Rückfrage vor dem Entfernen eines oder mehrerer Geräte — mit Nachweis, nicht nur mit Klick.
 *
 * Bis 10/2026 genügte „Abbrechen / Entfernen“. Wer eine offene Sitzung vorfand,
 * warf damit jedes echte Gerät aus dem Verzeichnis, und danach war sein eigenes
 * das erste — und damit freigegeben. Deshalb kommt jetzt die Kaskade aus dem
 * Fehlerbericht, in dieser Reihenfolge und nur mit dem, was das Konto hat:
 *
 * 1. eingerichteter zweiter Faktor — Passkey, sonst Authenticator-Code,
 * 2. sonst das Passwort,
 * 3. nur bei einem Social-Login-Konto ohne beides: die Sitzung selbst.
 *
 * Die Reihenfolge entscheidet `useZweitfaktor`: es wählt den zuletzt benutzten
 * Faktor und lässt zwischen Passkey und App umschalten, wenn das Gerät keinen
 * Passkey bedienen kann. Der Server prüft dieselbe Kaskade noch einmal an den
 * gespeicherten Faktoren (`_entfernen_nachweis`) — was hier steht, ist Bedienung,
 * nicht Beweis.
 *
 * Die eigene Unterschrift (`entfernenDaten`) kommt aus `entferneGeraet` bzw.
 * `entferneGeraete`; ohne sie nimmt der Server ein freigegebenes Gerät nicht an.
 */
export function GeraetEntfernenDialog({
  geraet,
  geraete,
  sicherheitsnummer,
  sicherheitsnummern,
  letzterSchluesselhalter = false,
  onOpenChange,
  onEntfernt,
}: Props) {
  const { t } = useTranslation()
  const user = useAuthStore((s) => s.user)
  const faktor = useZweitfaktor()
  const [passwort, setPasswort] = useState('')
  const [laeuft, setLaeuft] = useState(false)
  const titelId = useId()
  const textId = useId()
  const feldId = useId()

  const ziele = geraete && geraete.length > 0 ? geraete : geraet ? [geraet] : []
  if (ziele.length === 0) return null

  const istMehrfach = ziele.length > 1
  // Wartende Geräte haben nie etwas bekommen. Verlangt wird der Nachweis nur,
  // sobald mindestens ein freigegebenes Gerät in der Auswahl liegt.
  const wartet = ziele.every((g) => g.is_approved === false)
  const mitFaktor = !wartet && faktor.methoden.length > 0
  const mitPasswort = !wartet && !mitFaktor && user?.has_password !== false
  const bereit = mitFaktor ? faktor.bereit : mitPasswort ? passwort.length > 0 : true

  const nachweis = async (): Promise<EntfernenNachweis> => {
    if (mitFaktor) return await faktor.nachweis('e2ee_remove')
    if (mitPasswort) return { password: passwort }
    return {}
  }

  const bestaetigen = async () => {
    setLaeuft(true)
    try {
      if (istMehrfach) {
        const res = await entferneGeraete(ziele, await nachweis())
        toast.success(
          t('profile.e2eeDevices.removedBatch', {
            count: res.removed.length || ziele.length,
          }),
        )
      } else {
        await entferneGeraet(ziele[0], await nachweis())
        toast.success(t('profile.e2eeDevices.removed'))
      }
      await onEntfernt()
      onOpenChange(false)
    } catch (err: any) {
      toast.error(err?.message || t('common.error'))
    } finally {
      setLaeuft(false)
    }
  }

  return (
    <Dialog open onOpenChange={(offen) => !offen && onOpenChange(false)}>
      <DialogContent aria-labelledby={titelId} aria-describedby={textId}>
        <DialogHeader>
          <DialogTitle id={titelId}>
            {istMehrfach
              ? t('profile.e2eeDevices.removeBatchTitle', { count: ziele.length })
              : t('profile.e2eeDevices.removeTitle')}
          </DialogTitle>
          <DialogDescription id={textId}>
            {istMehrfach
              ? t('profile.e2eeDevices.removeBatchMessage')
              : t('profile.e2eeDevices.removeMessage')}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3 p-6">
          {istMehrfach ? (
            <ul className="max-h-48 divide-y divide-outline-variant/20 overflow-y-auto rounded-lg border border-outline-variant/30 px-3">
              {ziele.map((ziel) => {
                const nr = sicherheitsnummern?.[ziel.device_id]
                return (
                  <li key={ziel.device_id} className="space-y-0.5 py-2">
                    <p className="text-sm font-medium text-on-surface">
                      {ziel.label || t('profile.e2eeDevices.unnamed')}
                    </p>
                    {nr && (
                      <p className="font-mono text-xs text-on-surface-variant">
                        {t('profile.e2eeDevices.safetyNumber')}: {nr}
                      </p>
                    )}
                  </li>
                )
              })}
            </ul>
          ) : (
            <div className="space-y-1">
              <p className="text-sm font-medium text-on-surface">
                {ziele[0].label || t('profile.e2eeDevices.unnamed')}
              </p>
              {(sicherheitsnummer ?? sicherheitsnummern?.[ziele[0].device_id]) && (
                <p className="font-mono text-xs text-on-surface-variant">
                  {t('profile.e2eeDevices.safetyNumber')}:{' '}
                  {sicherheitsnummer ?? sicherheitsnummern?.[ziele[0].device_id]}
                </p>
              )}
            </div>
          )}

          {letzterSchluesselhalter && (
            <p
              role="alert"
              className="rounded-lg border border-error/30 bg-error/10 p-3 text-sm text-on-surface"
            >
              {istMehrfach
                ? t('profile.e2eeDevices.lastKeyHolderBatchWarning')
                : t('profile.e2eeDevices.lastKeyHolderRemoveWarning')}
            </p>
          )}

          {wartet ? (
            <p className="text-sm text-on-surface-variant">
              {istMehrfach
                ? t('profile.e2eeDevices.removeBatchPendingHelp')
                : t('profile.e2eeDevices.removePendingHelp')}
            </p>
          ) : mitFaktor ? (
            <>
              <p className="text-sm text-on-surface-variant">
                {t('profile.e2eeDevices.removeStepUpHelp')}
              </p>
              <ZweitfaktorFeld
                faktor={faktor}
                id={feldId}
                label={t('profile.e2eeDevices.removeTotp')}
                disabled={laeuft}
              />
            </>
          ) : mitPasswort ? (
            <>
              <p className="text-sm text-on-surface-variant">
                {t('profile.e2eeDevices.removeStepUpHelp')}
              </p>
              <PasswordInput
                id={feldId}
                label={t('common.password')}
                autoComplete="current-password"
                value={passwort}
                onChange={(e) => setPasswort(e.target.value)}
                disabled={laeuft}
              />
            </>
          ) : (
            <p className="text-sm text-on-surface-variant">
              {t('profile.e2eeDevices.removeSessionHelp')}
            </p>
          )}
        </div>

        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)} disabled={laeuft}>
            {t('common.cancel')}
          </Button>
          <Button
            variant="destructive"
            disabled={!bereit || laeuft || letzterSchluesselhalter}
            onClick={() => void bestaetigen()}
          >
            <Trash2 className="h-4 w-4 mr-1" aria-hidden="true" />
            {t('common.remove')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

import { useEffect, useMemo, useState } from 'react'
import { Save, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import {
  Button,
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Dropdown,
  Input,
  Textarea,
  type DropdownOption,
} from '@maunting/ui'

import { setOwnInfo, type UserInfoSichtbarkeit } from '@/api/social'
import { INFO_MAX_ZEICHEN, INFO_VORSCHLAEGE } from '@/components/social/InfoKarte'
import { toast } from '@/stores/toastStore'

const DAUER_WERTE: Record<string, number> = {
  h1: 3600,
  h8: 8 * 3600,
  d1: 86_400,
  d2: 2 * 86_400,
  w1: 7 * 86_400,
}

export interface ProfileBioDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  initialText: string
  initialVisibility: UserInfoSichtbarkeit
  initialExpiresAt: string | null
  onSaved: (info: { text: string; visibility: UserInfoSichtbarkeit; expires_at: string | null } | null) => void
}

/**
 * Dialog fuer die allgemeine Profilbeschreibung („Ueber mich“ / Messenger-Info).
 */
export function ProfileBioDialog({
  open,
  onOpenChange,
  initialText,
  initialVisibility,
  initialExpiresAt,
  onSaved,
}: ProfileBioDialogProps) {
  const { t } = useTranslation()
  const [text, setText] = useState(initialText)
  const [visibility, setVisibility] = useState<UserInfoSichtbarkeit>(initialVisibility)
  const [duration, setDuration] = useState('forever')
  const [customHours, setCustomHours] = useState('1')
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!open) return
    setText(initialText)
    setVisibility(initialVisibility)
    const rest = initialExpiresAt
      ? Math.max(1, Math.ceil((Date.parse(initialExpiresAt) - Date.now()) / 3_600_000))
      : 0
    setDuration(rest > 0 ? 'custom' : 'forever')
    setCustomHours(rest > 0 ? String(rest) : '1')
  }, [open, initialText, initialVisibility, initialExpiresAt])

  const seconds = useMemo(() => {
    if (duration === 'forever') return 0
    if (duration === 'custom') {
      const value = Math.round(Number(customHours))
      if (!Number.isFinite(value) || value <= 0) return -1
      return Math.min(value, 365 * 24) * 3600
    }
    return DAUER_WERTE[duration] ?? 0
  }, [duration, customHours])

  const visibilityOptions: DropdownOption[] = (['public', 'friends', 'nobody'] as const).map((val) => ({
    value: val,
    label: t(`social.info.visibility.${val}`),
  }))

  const durationOptions: DropdownOption[] = [
    { value: 'forever', label: t('social.info.duration.forever') },
    { value: 'h1', label: t('social.info.duration.h1') },
    { value: 'h8', label: t('social.info.duration.h8') },
    { value: 'd1', label: t('social.info.duration.d1') },
    { value: 'd2', label: t('social.info.duration.d2') },
    { value: 'w1', label: t('social.info.duration.w1') },
    { value: 'custom', label: t('social.info.duration.custom') },
  ]

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault()
    if (saving || seconds < 0) return
    setSaving(true)
    try {
      const saved = await setOwnInfo({
        text: text.trim(),
        visibility,
        dauer_sekunden: seconds,
      })
      onSaved(
        saved
          ? {
              text: saved.text,
              visibility: saved.visibility as UserInfoSichtbarkeit,
              expires_at: saved.expires_at ?? null,
            }
          : null,
      )
      toast.success(saved ? t('social.info.saved') : t('social.info.removed'))
      onOpenChange(false)
    } catch {
      toast.error(t('social.info.failed'))
    } finally {
      setSaving(false)
    }
  }

  const handleRemove = async () => {
    if (saving) return
    setSaving(true)
    try {
      await setOwnInfo({ text: '', visibility, dauer_sekunden: 0 })
      onSaved(null)
      toast.success(t('social.info.removed'))
      onOpenChange(false)
    } catch {
      toast.error(t('social.info.failed'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{t('profile.bio.dialogTitle')}</DialogTitle>
        </DialogHeader>

        <form onSubmit={(e) => void handleSave(e)} className="flex flex-col">
          <div className="space-y-4 p-6">
            <p className="text-xs text-on-surface-variant">{t('profile.bio.dialogHint')}</p>

            <div className="space-y-1.5">
              <Textarea
                id="profile-bio-textarea"
                label={t('profile.bio.fieldLabel')}
                value={text}
                maxLength={INFO_MAX_ZEICHEN}
                rows={4}
                onChange={(e) => setText(e.target.value)}
                placeholder={t('profile.bio.placeholder')}
              />
              <div className="flex justify-end text-label-sm tabular-nums text-on-surface-variant">
                {text.length}/{INFO_MAX_ZEICHEN}
              </div>
            </div>

            <div className="flex flex-wrap gap-1.5">
              {INFO_VORSCHLAEGE.map(({ key, emoji }) => {
                const chip = `${emoji} ${t(`social.info.suggestion.${key}`)}`
                return (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setText(chip.slice(0, INFO_MAX_ZEICHEN))}
                    className="rounded-full border border-outline-variant/40 bg-surface-container-high/60 px-2.5 py-1 text-label-sm text-on-surface-variant transition-colors hover:border-primary/40 hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
                  >
                    {chip}
                  </button>
                )
              })}
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label
                  htmlFor="profile-bio-visibility"
                  className="block text-label-sm uppercase tracking-wider text-on-surface-variant"
                >
                  {t('social.info.visibility.label')}
                </label>
                <Dropdown
                  id="profile-bio-visibility"
                  value={visibility}
                  onChange={(val) => setVisibility(val as UserInfoSichtbarkeit)}
                  options={visibilityOptions}
                  aria-label={t('social.info.visibility.label')}
                />
              </div>
              <div className="space-y-1.5">
                <label
                  htmlFor="profile-bio-duration"
                  className="block text-label-sm uppercase tracking-wider text-on-surface-variant"
                >
                  {t('social.info.duration.label')}
                </label>
                <Dropdown
                  id="profile-bio-duration"
                  value={duration}
                  onChange={setDuration}
                  options={durationOptions}
                  aria-label={t('social.info.duration.label')}
                />
              </div>
            </div>

            {duration === 'custom' && (
              <div className="max-w-[12rem] space-y-1.5">
                <label
                  htmlFor="profile-bio-custom-hours"
                  className="block text-label-sm uppercase tracking-wider text-on-surface-variant"
                >
                  {t('social.info.duration.customLabel')}
                </label>
                <Input
                  id="profile-bio-custom-hours"
                  type="number"
                  min={1}
                  max={8760}
                  value={customHours}
                  onChange={(e) => setCustomHours(e.target.value)}
                  aria-label={t('social.info.duration.customLabel')}
                />
              </div>
            )}
          </div>

          <DialogFooter className="flex-wrap justify-between gap-2">
            {initialText ? (
              <Button
                type="button"
                variant="ghost"
                disabled={saving}
                onClick={() => void handleRemove()}
                className="gap-1.5 text-status-destructive hover:bg-status-destructive/10"
              >
                <Trash2 className="h-4 w-4" aria-hidden="true" />
                <span>{t('social.info.remove')}</span>
              </Button>
            ) : (
              <span />
            )}
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="secondary"
                disabled={saving}
                onClick={() => onOpenChange(false)}
              >
                {t('common.cancel')}
              </Button>
              <Button type="submit" variant="primary" disabled={saving || seconds < 0} className="gap-1.5">
                <Save className="h-4 w-4" aria-hidden="true" />
                <span>{saving ? t('common.saving') : t('social.info.save')}</span>
              </Button>
            </div>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

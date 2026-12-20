import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '@/api/client'
import { toast } from '@/stores/toastStore'
import type { Server } from '@/types'

interface UseServerRenameOptions {
  serverId: number
  currentName: string
  onRenamed?: (updated: Server) => void
}

/**
 * Gemeinsamer Zustand für das Inline-Umbenennen von Servern auf
 * `ServerCard` und `ServerDetail` (ein PATCH-Pfad, keine doppelte Logik).
 */
export function useServerRename({
  serverId,
  currentName,
  onRenamed,
}: UseServerRenameOptions) {
  const { t } = useTranslation()
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(currentName)
  const [saving, setSaving] = useState(false)
  const serverIdRef = useRef(serverId)
  serverIdRef.current = serverId

  useEffect(() => {
    setEditing(false)
    setDraft(currentName)
    setSaving(false)
  }, [serverId, currentName])

  const start = () => {
    setDraft(currentName)
    setEditing(true)
  }

  const cancel = () => {
    if (saving) return
    setDraft(currentName)
    setEditing(false)
  }

  const submit = async () => {
    if (saving) return
    const cleaned = draft.trim()
    if (!cleaned) {
      toast.error(t('servers.renameEmpty'))
      return
    }
    if (cleaned === currentName) {
      setEditing(false)
      return
    }
    const aktionsId = serverId
    setSaving(true)
    try {
      const updated = await api<Server>(`/servers/${aktionsId}`, {
        method: 'PATCH',
        body: JSON.stringify({ name: cleaned }),
      })
      toast.success(t('servers.renameSaved'))
      if (aktionsId === serverIdRef.current) {
        setEditing(false)
        setDraft(updated.name)
      }
      onRenamed?.(updated)
    } catch (err: unknown) {
      const raw = err instanceof Error ? err.message : String(err)
      toast.error(t(raw, { defaultValue: raw }) || t('common.error'))
    } finally {
      if (aktionsId === serverIdRef.current) {
        setSaving(false)
      }
    }
  }

  return {
    editing,
    draft,
    saving,
    setDraft,
    start,
    cancel,
    submit,
  }
}

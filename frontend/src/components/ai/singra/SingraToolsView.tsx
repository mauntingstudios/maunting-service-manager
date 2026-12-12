import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import {
  Activity,
  ArrowRight,
  Bot,
  CalendarClock,
  ChevronDown,
  ChevronUp,
  Cpu,
  ExternalLink,
  Layers,
  LayoutGrid,
  Mail,
  MessageSquare,
  Monitor,
  Plug,
  Plus,
  RefreshCw,
  Search,
  Server,
  ShieldAlert,
  Trash2,
} from 'lucide-react'
import {
  aiApi,
  type AiMcpServer,
  type AiMcpServerWrite,
  type AiWorkerInfo,
} from '@/api/ai'
import { api, SanitizedApiError } from '@/api/client'
import { teamsApi, type Team } from '@/api/teams'
import { AiAutonomyButton } from '@/components/ai/AiAutonomyButton'
import { AufgabenAnsicht } from '@/components/ai/AufgabenAnsicht'
import { GuardianAnsicht } from '@/components/ai/GuardianAnsicht'
import { WorkerAnsicht } from '@/components/ai/WorkerAnsicht'
import { useHasPermission } from '@/hooks/useHasPermission'
import { entdeckeStdioWerkzeuge, stdioVerfuegbar } from '@/services/mcpStdio'
import {
  MCP_CATEGORIES,
  SINGRA_MCP_PRESETS,
  type McpCategory,
  type SingraMcpPreset,
} from './singraTemplates'
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  Dropdown,
  Input,
  Kurzinfo,
  Spinner,
  Switch,
} from '@maunting/ui'
import { AI_ZUSTELLUNG_EVENT } from '@/lib/aiZustellung'
import { confirm } from '@/stores/confirmStore'
import { toast } from '@/stores/toastStore'

type WorkerGruppeKategorie = 'projekt' | 'chat' | 'aufgabe' | 'sonstige'

export interface WorkerGruppe {
  key: string
  kategorie: WorkerGruppeKategorie
  kategorieLabel: string
  titel: string
  workers: AiWorkerInfo[]
}

const KATEGORIE_RANG: Record<WorkerGruppeKategorie, number> = {
  projekt: 0,
  chat: 1,
  aufgabe: 2,
  sonstige: 3,
}

const WORKER_STATUS_META: Record<string, { label: string; badgeClass: string; dotClass: string }> = {
  running: {
    label: 'Läuft',
    badgeClass: 'border-primary/35 bg-primary/10 text-primary',
    dotClass: 'bg-primary animate-pulse',
  },
  waiting_confirmation: {
    label: 'Wartet auf Freigabe',
    badgeClass: 'border-status-warning/35 bg-status-warning/10 text-status-warning',
    dotClass: 'bg-status-warning animate-pulse',
  },
  waiting_user: {
    label: 'Rückfrage',
    badgeClass: 'border-status-warning/35 bg-status-warning/10 text-status-warning',
    dotClass: 'bg-status-warning animate-pulse',
  },
  waiting_wake: {
    label: 'Pausiert',
    badgeClass: 'border-outline-variant/40 bg-surface-container-high text-on-surface-variant',
    dotClass: 'bg-on-surface-variant/60',
  },
}

export function gruppiereWorker(workers: AiWorkerInfo[]): WorkerGruppe[] {
  const gruppenMap = new Map<string, WorkerGruppe>()

  for (const w of workers) {
    let key: string
    let kategorie: WorkerGruppeKategorie
    let kategorieLabel: string
    let titel: string

    if (w.task_id) {
      key = `aufgabe:${w.task_id}`
      kategorie = 'aufgabe'
      kategorieLabel = 'Geplante Aufgabe'
      titel = w.task_title || 'Geplante Aufgabe'
    } else if (w.project_id) {
      key = `projekt:${w.project_id}`
      kategorie = 'projekt'
      kategorieLabel = 'Projekt'
      titel = w.project_name || 'Projekt'
    } else if (w.parent_conversation_id) {
      key = `chat:${w.parent_conversation_id}`
      kategorie = 'chat'
      kategorieLabel = 'Chat'
      titel = w.parent_conversation_title || 'Chat'
    } else {
      key = 'sonstige'
      kategorie = 'sonstige'
      kategorieLabel = 'Hintergrund'
      titel = 'Weitere Aufträge'
    }

    const bestehend = gruppenMap.get(key)
    if (bestehend) {
      bestehend.workers.push(w)
    } else {
      gruppenMap.set(key, { key, kategorie, kategorieLabel, titel, workers: [w] })
    }
  }

  const gruppen = Array.from(gruppenMap.values())
  for (const gruppe of gruppen) {
    gruppe.workers.sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime())
  }
  gruppen.sort((a, b) => {
    const rangDiff = KATEGORIE_RANG[a.kategorie] - KATEGORIE_RANG[b.kategorie]
    if (rangDiff !== 0) return rangDiff
    return a.titel.localeCompare(b.titel, 'de')
  })
  return gruppen
}

export type ToolSubTab = 'mcp' | 'tasks' | 'workers' | 'guardian'

interface ServerOption {
  id: number
  name: string
}

interface SingraToolsViewProps {
  initialSubTab?: ToolSubTab
  onSubTabChange?: (tab: ToolSubTab) => void
  initialWorkerId?: string | null
  appFaehigkeiten?: {
    computer_use?: boolean | null
    artifact_install?: boolean | null
  }
}

const TRANSPORT_OPTIONS: Array<{ value: 'http' | 'sse' | 'stdio'; label: string }> = [
  { value: 'http', label: 'Web-Verbindung (HTTP)' },
  { value: 'sse', label: 'Live-Stream (SSE)' },
  { value: 'stdio', label: 'Lokales Programm (Kommandozeile)' },
]

export function SingraToolsView({
  initialSubTab = 'mcp',
  onSubTabChange,
  initialWorkerId = null,
  appFaehigkeiten,
}: SingraToolsViewProps) {
  const canUseAutonomy = useHasPermission('ai.autonomous.use')
  const canManageTasks = useHasPermission('ai.tasks.manage')
  const canManageGlobalSettings = useHasPermission('ai.settings.manage')

  const [subTab, setSubTab] = useState<ToolSubTab>(() =>
    initialSubTab === 'tasks' && !canManageTasks ? 'mcp' : initialSubTab,
  )
  const [selectedWorkerId, setSelectedWorkerId] = useState<string | null>(initialWorkerId)
  const [servers, setServers] = useState<ServerOption[]>([])
  const [workers, setWorkers] = useState<AiWorkerInfo[]>([])
  const [mcpServers, setMcpServers] = useState<AiMcpServer[]>([])
  const [teams, setTeams] = useState<Team[]>([])
  const [loadingMcp, setLoadingMcp] = useState(true)
  const [selectedCategory, setSelectedCategory] = useState<'all' | McpCategory>('all')
  const [presetSearch, setPresetSearch] = useState('')

  // Create MCP Integration Modal
  const [mcpModalOpen, setMcpModalOpen] = useState(false)
  const [selectedPreset, setSelectedPreset] = useState<SingraMcpPreset | null>(null)
  const [isPresetModal, setIsPresetModal] = useState(false)
  const [showTechnicalMcp, setShowTechnicalMcp] = useState(false)
  const [savingMcp, setSavingMcp] = useState(false)
  const [pruefendMcp, setPruefendMcp] = useState<string | null>(null)
  const [searchParams, setSearchParams] = useSearchParams()
  const [mcpDraft, setMcpDraft] = useState<
    AiMcpServerWrite & { name: string; scopeChoice: string }
  >({
    name: '',
    description: '',
    transport: 'http',
    endpoint_url: '',
    command: '',
    args: [],
    auth_header: '',
    enabled: true,
    scopeChoice: 'personal',
  })
  const [argsInput, setArgsInput] = useState('')
  // Ein lokales Programm lässt sich nur in der Desktop-App starten. Im Panel
  // bleibt die Auswahl verborgen; ein bereits gespeicherter stdio-Server
  // bleibt sichtbar und bearbeitbar, damit Umstellen nichts zerstört.
  const desktopApp = stdioVerfuegbar()
  const transportOptionen = useMemo(
    () =>
      TRANSPORT_OPTIONS.filter(
        (option) => option.value !== 'stdio' || desktopApp || mcpDraft.transport === 'stdio',
      ),
    [desktopApp, mcpDraft.transport],
  )

  const selectSubTab = useCallback(
    (nextTab: ToolSubTab) => {
      const sanitized: ToolSubTab = nextTab === 'tasks' && !canManageTasks ? 'mcp' : nextTab
      setSubTab(sanitized)
      onSubTabChange?.(sanitized)
    },
    [canManageTasks, onSubTabChange],
  )

  useEffect(() => {
    const sanitized: ToolSubTab = initialSubTab === 'tasks' && !canManageTasks ? 'mcp' : initialSubTab
    setSubTab(sanitized)
  }, [initialSubTab, canManageTasks])

  useEffect(() => {
    if (initialWorkerId) {
      setSelectedWorkerId(initialWorkerId)
      setSubTab('workers')
    }
  }, [initialWorkerId])

  useEffect(() => {
    let active = true
    if (canUseAutonomy && typeof api === 'function') {
      api<ServerOption[]>('/servers')
        .then((rows) => {
          if (active && Array.isArray(rows)) setServers(rows)
        })
        .catch(() => undefined)
    }
    return () => {
      active = false
    }
  }, [canUseAutonomy])

  const loadToolsData = useCallback(async () => {
    setLoadingMcp(true)
    try {
      const [mcpRows, workerRows, teamRows] = await Promise.all([
        typeof aiApi?.listMcpServers === 'function'
          ? aiApi.listMcpServers().catch(() => [] as AiMcpServer[])
          : Promise.resolve([] as AiMcpServer[]),
        typeof aiApi?.listWorkers === 'function'
          ? aiApi.listWorkers().catch(() => [] as AiWorkerInfo[])
          : Promise.resolve([] as AiWorkerInfo[]),
        typeof teamsApi?.list === 'function'
          ? teamsApi.list().catch(() => [] as Team[])
          : Promise.resolve([] as Team[]),
      ])
      setMcpServers(mcpRows)
      setWorkers(workerRows)
      setTeams(teamRows.filter((t) => !t.is_personal))
    } finally {
      setLoadingMcp(false)
    }
  }, [])

  useEffect(() => {
    void loadToolsData()
  }, [loadToolsData])

  useEffect(() => {
    const refreshWorkers = () => {
      if (typeof aiApi?.listWorkers === 'function') {
        aiApi.listWorkers().then(setWorkers).catch(() => undefined)
      }
    }
    window.addEventListener(AI_ZUSTELLUNG_EVENT, refreshWorkers)
    return () => window.removeEventListener(AI_ZUSTELLUNG_EVENT, refreshWorkers)
  }, [])

  const gruppierteWorker = useMemo(() => gruppiereWorker(workers), [workers])

  const handleApplyPreset = (preset: SingraMcpPreset) => {
    setSelectedPreset(preset)
    setMcpDraft({
      name: preset.name,
      description: preset.description,
      transport: preset.transport,
      endpoint_url: preset.endpoint_url || '',
      command: preset.command || '',
      args: preset.args || [],
      auth_header:
        preset.authType === 'none' || preset.authType === 'connection_string'
          ? ''
          : (preset.auth_header || ''),
      enabled: true,
      scopeChoice: 'personal',
    })
    setArgsInput((preset.args || []).join(' '))
    setIsPresetModal(true)
    setShowTechnicalMcp(false)
    setMcpModalOpen(true)
  }

  const handleOpenCustomModal = () => {
    setSelectedPreset(null)
    setMcpDraft({
      name: '',
      description: '',
      transport: 'http',
      endpoint_url: '',
      command: '',
      args: [],
      auth_header: '',
      enabled: true,
      scopeChoice: 'personal',
    })
    setArgsInput('')
    setIsPresetModal(false)
    setShowTechnicalMcp(true)
    setMcpModalOpen(true)
  }

  useEffect(() => {
    const oauthStatus = searchParams.get('mcp_oauth')
    if (!oauthStatus) return
    if (oauthStatus === '1') {
      toast.success('MCP-Konto erfolgreich per OAuth verbunden.')
      void loadToolsData()
    } else if (oauthStatus === 'error') {
      const reason = searchParams.get('reason') || 'unbekannt'
      toast.error(`MCP-OAuth fehlgeschlagen: ${reason}`)
    }
    const next = new URLSearchParams(searchParams)
    next.delete('mcp_oauth')
    next.delete('reason')
    next.delete('server_id')
    setSearchParams(next, { replace: true })
  }, [searchParams, setSearchParams, loadToolsData])

  const handleStartMcpOAuth = async (serverId: string) => {
    try {
      const { authorize_url } = await aiApi.startMcpOAuth(serverId)
      window.location.assign(authorize_url)
    } catch (err: unknown) {
      toast.error(
        err instanceof SanitizedApiError
          ? err.message
          : 'OAuth-Anmeldung konnte nicht gestartet werden.',
      )
    }
  }

  const handleCreateMcp = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!mcpDraft.name.trim() || savingMcp) return
    setSavingMcp(true)
    try {
      const isGlobal = mcpDraft.scopeChoice === 'global'
      const teamId =
        mcpDraft.scopeChoice !== 'personal' && mcpDraft.scopeChoice !== 'global'
          ? Number(mcpDraft.scopeChoice)
          : null
      const parsedArgs = argsInput
        .split(/\s+/)
        .map((s) => s.trim())
        .filter(Boolean)
      const transport = mcpDraft.transport ?? 'http'
      const authMode: 'none' | 'token' | 'oauth' =
        selectedPreset?.authType === 'oauth' && transport !== 'stdio'
          ? 'oauth'
          : selectedPreset?.authType === 'none'
          ? 'none'
          : 'token'

      const created = await aiApi.createMcpServer({
        name: mcpDraft.name.trim(),
        description: mcpDraft.description?.trim() || null,
        transport,
        endpoint_url:
          transport === 'stdio'
            ? null
            : mcpDraft.endpoint_url?.trim() || null,
        command:
          transport === 'stdio' ? mcpDraft.command?.trim() || null : null,
        args: transport === 'stdio' ? parsedArgs : [],
        auth_header:
          authMode === 'oauth' ||
          selectedPreset?.authType === 'none' ||
          selectedPreset?.authType === 'connection_string'
            ? null
            : mcpDraft.auth_header?.trim() || null,
        auth_mode: authMode,
        team_id: teamId,
        is_global: isGlobal,
        enabled: true,
      })
      setMcpServers((prev) => [created, ...prev])
      setMcpModalOpen(false)
      setSelectedPreset(null)
      if (authMode === 'oauth' && transport !== 'stdio') {
        await handleStartMcpOAuth(created.id)
        return
      }
      toast.success('Integration verbunden.')
    } catch (err: unknown) {
      toast.error(
        err instanceof SanitizedApiError
          ? err.message
          : 'Integration konnte nicht gespeichert werden.',
      )
    } finally {
      setSavingMcp(false)
    }
  }

  const handleToggleMcp = async (srv: AiMcpServer, enabled: boolean) => {
    try {
      const updated = await aiApi.updateMcpServer(srv.id, { enabled })
      setMcpServers((prev) => prev.map((s) => (s.id === updated.id ? updated : s)))
    } catch (err: unknown) {
      toast.error(
        err instanceof SanitizedApiError
          ? err.message
          : 'Status konnte nicht geändert werden.',
      )
    }
  }

  const handlePruefenMcp = async (srv: AiMcpServer) => {
    setPruefendMcp(srv.id)
    try {
      if (srv.transport === 'stdio') {
        // Der Prozess läuft am Rechner des Benutzers. Nur die App kann ihn
        // starten; sie meldet die gefundene Liste anschließend zurück.
        if (!stdioVerfuegbar() || !srv.command) {
          toast.error('Lokale Programme lassen sich nur in der Desktop-App prüfen.')
          return
        }
        const werkzeuge = await entdeckeStdioWerkzeuge(srv.command, srv.args)
        await aiApi.meldeMcpWerkzeuge(srv.id, werkzeuge)
        if (werkzeuge.length > 0) {
          toast.success(`${werkzeuge.length} Werkzeuge gefunden.`)
        } else {
          toast.error('Der MCP-Prozess hat keine Werkzeuge gemeldet.')
        }
      } else {
        const ergebnis = await aiApi.pruefeMcpServer(srv.id)
        if (ergebnis.status === 'ok') {
          toast.success(`${ergebnis.tools.length} Werkzeuge gefunden.`)
        } else {
          toast.error(`Prüfung fehlgeschlagen: ${ergebnis.status}`)
        }
      }
      await loadToolsData()
    } catch (err: unknown) {
      toast.error(
        err instanceof SanitizedApiError
          ? err.message
          : 'Die Verbindung konnte nicht geprüft werden.',
      )
    } finally {
      setPruefendMcp(null)
    }
  }

  const handleDeleteMcp = async (srv: AiMcpServer) => {
    const ok = await confirm({
      title: 'Integration entfernen',
      message: `Soll die Integration „${srv.name}“ wirklich getrennt werden?`,
      confirmText: 'Entfernen',
      danger: true,
    })
    if (!ok) return
    try {
      await aiApi.deleteMcpServer(srv.id)
      setMcpServers((prev) => prev.filter((s) => s.id !== srv.id))
      toast.success('Integration entfernt.')
    } catch (err: unknown) {
      toast.error(
        err instanceof SanitizedApiError
          ? err.message
          : 'Integration konnte nicht entfernt werden.',
      )
    }
  }

  const filteredPresets = useMemo(() => {
    const q = presetSearch.trim().toLowerCase()
    return SINGRA_MCP_PRESETS.filter((p) => {
      const matchCategory = selectedCategory === 'all' || p.category === selectedCategory
      if (!matchCategory) return false
      if (!q) return true
      return (
        p.name.toLowerCase().includes(q) ||
        p.description.toLowerCase().includes(q) ||
        p.badge.toLowerCase().includes(q)
      )
    })
  }, [selectedCategory, presetSearch])

  return (
    <div className="flex-1 min-h-0 overflow-y-auto bg-surface px-4 py-5 sm:px-6 lg:px-8">
      <div className="mx-auto max-w-4xl space-y-5">
        {/* Calm Header */}
        <div className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-outline-variant/25 bg-surface-container-low/40 p-5">
          <div className="flex items-start gap-3 max-w-xl">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-primary/15 text-primary">
              <LayoutGrid className="h-5 w-5" aria-hidden="true" />
            </div>
            <div>
              <h2 className="font-headline text-lg font-semibold text-on-surface">
                Werkzeuge & Integrationen
              </h2>
              <p className="text-xs text-on-surface-variant mt-0.5 leading-relaxed">
                Verbinde externe Dienste, verwalte geplante Aufgaben und lege fest, was Singra selbstständig ausführen darf.
              </p>
            </div>
          </div>

          {subTab === 'mcp' && (
            <Button
              type="button"
              size="sm"
              className="rounded-full px-4"
              onClick={handleOpenCustomModal}
            >
              <Plus className="h-4 w-4" aria-hidden="true" />
              Eigene Integration
            </Button>
          )}
        </div>

        {/* Compact Capability Cards: Selbstständiger Modus & Gerät */}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="flex items-center justify-between gap-3 rounded-2xl border border-outline-variant/25 bg-surface-container-low/35 p-4">
            <div className="flex items-start gap-3 min-w-0">
              <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-primary/12 text-primary">
                <Bot className="h-4 w-4" aria-hidden="true" />
              </div>
              <div className="min-w-0">
                <div className="text-sm font-semibold text-on-surface">
                  Selbstständiges Handeln
                </div>
                <p className="text-xs text-on-surface-variant mt-0.5">
                  Freigegebene Schritte ohne einzelne Rückfrage erledigen.
                </p>
              </div>
            </div>
            {canUseAutonomy ? (
              <div className="shrink-0">
                <AiAutonomyButton servers={servers} />
              </div>
            ) : (
              <span className="text-xs text-on-surface-variant">Gesperrt</span>
            )}
          </div>

          <div className="flex items-center justify-between gap-3 rounded-2xl border border-outline-variant/25 bg-surface-container-low/35 p-4">
            <div className="flex items-start gap-3 min-w-0">
              <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-primary/12 text-primary">
                <Monitor className="h-4 w-4" aria-hidden="true" />
              </div>
              <div className="min-w-0">
                <div className="text-sm font-semibold text-on-surface">
                  Lokale App-Werkzeuge
                </div>
                <p className="text-xs text-on-surface-variant mt-0.5">
                  {appFaehigkeiten?.computer_use === true
                    ? 'In deiner Desktop-App aktiv.'
                    : 'Über Projekt-Arbeitsbereich verfügbar.'}
                </p>
              </div>
            </div>
            <span
              className={[
                'shrink-0 rounded-full px-2.5 py-1 text-xs font-medium border',
                appFaehigkeiten?.computer_use
                  ? 'border-status-success/30 bg-status-success/15 text-status-success'
                  : 'border-outline-variant/35 bg-surface-container text-on-surface-variant',
              ].join(' ')}
            >
              {appFaehigkeiten?.computer_use ? 'Aktiv' : 'Bereit'}
            </span>
          </div>
        </div>

        {/* Sub-Navigation: Mobile Grid (kein horizontales Swipen), Desktop Pills */}
        <div className="grid grid-cols-2 gap-2 sm:hidden">
          <button
            type="button"
            onClick={() => selectSubTab('mcp')}
            className={[
              'flex items-center justify-center gap-2 rounded-xl px-3 py-2 text-xs font-medium transition-colors border',
              subTab === 'mcp'
                ? 'bg-primary/15 text-primary border-primary/30'
                : 'bg-surface-container-low/60 text-on-surface-variant border-outline-variant/25 hover:text-on-surface',
            ].join(' ')}
          >
            <Plug className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span className="truncate">Integrationen ({mcpServers.length})</span>
          </button>

          {canManageTasks && (
            <button
              type="button"
              onClick={() => selectSubTab('tasks')}
              className={[
                'flex items-center justify-center gap-2 rounded-xl px-3 py-2 text-xs font-medium transition-colors border',
                subTab === 'tasks'
                  ? 'bg-primary/15 text-primary border-primary/30'
                  : 'bg-surface-container-low/60 text-on-surface-variant border-outline-variant/25 hover:text-on-surface',
              ].join(' ')}
            >
              <CalendarClock className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span className="truncate">Geplante Aufträge</span>
            </button>
          )}

          <button
            type="button"
            onClick={() => selectSubTab('workers')}
            className={[
              'flex items-center justify-center gap-2 rounded-xl px-3 py-2 text-xs font-medium transition-colors border',
              subTab === 'workers'
                ? 'bg-primary/15 text-primary border-primary/30'
                : 'bg-surface-container-low/60 text-on-surface-variant border-outline-variant/25 hover:text-on-surface',
            ].join(' ')}
          >
            <Cpu className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span className="truncate">Aufträge ({workers.length})</span>
          </button>

          <button
            type="button"
            onClick={() => selectSubTab('guardian')}
            className={[
              'flex items-center justify-center gap-2 rounded-xl px-3 py-2 text-xs font-medium transition-colors border',
              subTab === 'guardian'
                ? 'bg-primary/15 text-primary border-primary/30'
                : 'bg-surface-container-low/60 text-on-surface-variant border-outline-variant/25 hover:text-on-surface',
            ].join(' ')}
          >
            <ShieldAlert className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span className="truncate">Selbstheilung</span>
          </button>
        </div>

        <div className="hidden sm:flex items-center gap-1.5 overflow-x-auto msm-ohne-rollbalken pb-1">
          <button
            type="button"
            onClick={() => selectSubTab('mcp')}
            className={[
              'inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-medium transition-colors shrink-0 border',
              subTab === 'mcp'
                ? 'bg-primary/15 text-primary border-primary/30'
                : 'text-on-surface-variant hover:bg-surface-container-high/50 hover:text-on-surface border-transparent',
            ].join(' ')}
          >
            <Plug className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Integrationen ({mcpServers.length})</span>
          </button>

          {canManageTasks && (
            <button
              type="button"
              onClick={() => selectSubTab('tasks')}
              className={[
                'inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-medium transition-colors shrink-0 border',
                subTab === 'tasks'
                  ? 'bg-primary/15 text-primary border-primary/30'
                  : 'text-on-surface-variant hover:bg-surface-container-high/50 hover:text-on-surface border-transparent',
              ].join(' ')}
            >
              <CalendarClock className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Geplante Aufträge</span>
            </button>
          )}

          <button
            type="button"
            onClick={() => selectSubTab('workers')}
            className={[
              'inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-medium transition-colors shrink-0 border',
              subTab === 'workers'
                ? 'bg-primary/15 text-primary border-primary/30'
                : 'text-on-surface-variant hover:bg-surface-container-high/50 hover:text-on-surface border-transparent',
            ].join(' ')}
          >
            <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Laufende Aufträge ({workers.length})</span>
          </button>

          <button
            type="button"
            onClick={() => selectSubTab('guardian')}
            className={[
              'inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-medium transition-colors shrink-0 border',
              subTab === 'guardian'
                ? 'bg-primary/15 text-primary border-primary/30'
                : 'text-on-surface-variant hover:bg-surface-container-high/50 hover:text-on-surface border-transparent',
            ].join(' ')}
          >
            <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Selbstheilung</span>
          </button>
        </div>

        {/* Sub-Tab Content */}
        {subTab === 'mcp' && (
          <div className="space-y-5">
            {/* Connected Integrations First */}
            <div className="space-y-3">
              <h3 className="text-sm font-semibold text-on-surface">
                Verbundene Dienste
              </h3>
              {loadingMcp ? (
                <div className="flex h-28 items-center justify-center">
                  <Spinner size="md" className="text-primary" />
                </div>
              ) : mcpServers.length === 0 ? (
                <div className="rounded-2xl border border-outline-variant/25 bg-surface-container-low/30 p-6 text-center">
                  <Server className="mx-auto h-7 w-7 text-primary/50 mb-2" />
                  <p className="text-sm font-medium text-on-surface">
                    Alle Grundwerkzeuge sind bereits aktiv
                  </p>
                  <p className="mt-1 text-xs text-on-surface-variant max-w-md mx-auto leading-relaxed">
                    Server-Steuerung, Dokumente, Projekte, Git und Web-Suche stehen ohne Einrichtung bereit. Unten kannst du bei Bedarf weitere Dienste verbinden.
                  </p>
                </div>
              ) : (
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  {mcpServers.map((srv) => {
                    const nurDesktopStdio = srv.transport === 'stdio' && !desktopApp
                    const pruefenButton = (
                      <button
                        type="button"
                        onClick={() => void handlePruefenMcp(srv)}
                        disabled={pruefendMcp === srv.id || nurDesktopStdio}
                        aria-label={
                          nurDesktopStdio
                            ? 'Prüfen (nur in der Desktop-App verfügbar)'
                            : undefined
                        }
                        className="inline-flex items-center gap-1 text-xs text-on-surface-variant hover:text-primary transition-colors disabled:opacity-50"
                      >
                        <RefreshCw
                          className={`h-3.5 w-3.5 ${pruefendMcp === srv.id ? 'animate-spin' : ''}`}
                          aria-hidden="true"
                        />
                        Prüfen
                      </button>
                    )
                    return (
                      <div
                        key={srv.id}
                        className="flex flex-col justify-between rounded-2xl border border-outline-variant/25 bg-surface-container-low/40 p-4"
                      >
                        <div className="flex items-start justify-between gap-3">
                          <div className="min-w-0">
                            <div className="flex items-center gap-2">
                              <span className="font-semibold text-sm text-on-surface truncate">
                                {srv.name}
                              </span>
                              <span className="rounded-full bg-primary/12 px-2 py-0.5 text-label-sm font-medium text-primary">
                                {srv.is_global
                                  ? 'Global'
                                  : srv.team_id
                                    ? 'Team'
                                    : 'Persönlich'}
                              </span>
                            </div>
                            {srv.description && (
                              <p className="mt-1 text-xs text-on-surface-variant leading-relaxed">
                                {srv.description}
                              </p>
                            )}
                          </div>
                          <Switch
                            checked={srv.enabled}
                            onCheckedChange={(val) => void handleToggleMcp(srv, val)}
                            aria-label={`${srv.name} aktivieren`}
                          />
                        </div>
                        <div className="mt-3 flex items-center justify-end gap-3 border-t border-outline-variant/15 pt-2">
                          {nurDesktopStdio ? (
                            <Kurzinfo
                              text="Lokale stdio-Programme können nur in der Desktop-App geprüft und ausgeführt werden."
                              lage="oben"
                              seite="anfang"
                              aussen="mr-auto"
                            >
                              <span className="text-xs text-on-surface-variant">
                                Nur in der Desktop-App nutzbar
                              </span>
                            </Kurzinfo>
                          ) : srv.transport !== 'stdio' &&
                            (srv.auth_mode === 'oauth' || !srv.auth_header_configured) ? (
                            <button
                              type="button"
                              onClick={() => void handleStartMcpOAuth(srv.id)}
                              className="mr-auto inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline"
                            >
                              <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                              {srv.oauth_connected ? 'OAuth erneuern' : 'Mit Konto anmelden'}
                            </button>
                          ) : null}
                          {nurDesktopStdio ? (
                            <Kurzinfo
                              text="Lokale stdio-Programme lassen sich nur in der Desktop-App prüfen."
                              lage="oben"
                              seite="ende"
                            >
                              {pruefenButton}
                            </Kurzinfo>
                          ) : (
                            pruefenButton
                          )}
                          <button
                            type="button"
                            onClick={() => void handleDeleteMcp(srv)}
                            className="inline-flex items-center gap-1 text-xs text-on-surface-variant hover:text-status-destructive transition-colors"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                            Trennen
                          </button>
                        </div>
                      </div>
                    )
                  })}
                </div>
              )}
            </div>

            {/* Hinweis auf native E-Mail- & Kalender-Integration */}
            <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-3 rounded-2xl border border-primary/20 bg-primary/8 p-4">
              <div className="flex items-start sm:items-center gap-3">
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-primary/15 text-primary">
                  <Mail className="h-4 w-4" aria-hidden="true" />
                </div>
                <div>
                  <div className="text-sm font-semibold text-on-surface">
                    E-Mail & Kalender sind bereits nativ integriert
                  </div>
                  <p className="text-xs text-on-surface-variant">
                    Postfächer (IMAP/SMTP) und Kalender (CalDAV) bindest du direkt unter Profil → Verbindungen an, ganz ohne externen MCP-Server.
                  </p>
                </div>
              </div>
              <Link
                to="/profile?tab=connections"
                className="inline-flex items-center gap-1 shrink-0 text-xs font-semibold text-primary hover:underline self-end sm:self-center"
              >
                <span>Zu den Verbindungen</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </div>

            {/* 1-Click Integration Cards */}
            <div className="rounded-2xl border border-outline-variant/25 bg-surface-container-low/25 p-4 sm:p-5 space-y-4">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div>
                  <h4 className="text-sm font-semibold text-on-surface">
                    Vorkonfigurierte MCP-Erweiterungen ({filteredPresets.length})
                  </h4>
                  <p className="text-xs text-on-surface-variant">
                    Wähle aus fertigen Vorlagen für Cloud, Design, Office, E-Commerce und Medien.
                  </p>
                </div>

                {/* Preset Search */}
                <div className="relative w-full sm:w-64">
                  <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-on-surface-variant" />
                  <input
                    type="search"
                    value={presetSearch}
                    onChange={(e) => setPresetSearch(e.target.value)}
                    placeholder="Erweiterung suchen…"
                    aria-label="MCP-Erweiterung suchen"
                    className="h-8 w-full rounded-xl border border-outline-variant/30 bg-surface-container/60 pl-8 pr-3 text-xs text-on-surface placeholder:text-on-surface-variant/70 focus:border-primary/50 focus:outline-none"
                  />
                </div>
              </div>

              {/* Category Filter: Mobile Dropdown (kein Swipen), Desktop Wrapping Pills */}
              <div className="sm:hidden">
                <Dropdown
                  value={selectedCategory}
                  onChange={(val) => setSelectedCategory(val as McpCategory)}
                  options={MCP_CATEGORIES.map((cat) => ({
                    value: cat.id,
                    label: cat.label,
                  }))}
                  aria-label="MCP-Kategorie auswählen"
                />
              </div>

              <div className="hidden sm:flex flex-wrap items-center gap-1.5 pb-1">
                {MCP_CATEGORIES.map((cat) => {
                  const active = selectedCategory === cat.id
                  return (
                    <button
                      key={cat.id}
                      type="button"
                      onClick={() => setSelectedCategory(cat.id)}
                      className={[
                        'inline-flex items-center gap-1 rounded-full px-3 py-1 text-xs font-medium transition-colors shrink-0 border',
                        active
                          ? 'border-primary/40 bg-primary/15 text-primary'
                          : 'border-outline-variant/25 bg-surface-container-low text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high',
                      ].join(' ')}
                    >
                      <span>{cat.label}</span>
                    </button>
                  )
                })}
              </div>

              {filteredPresets.length === 0 ? (
                <div className="py-8 text-center text-xs text-on-surface-variant">
                  Keine Erweiterung für diese Suche gefunden.
                </div>
              ) : (
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
                  {filteredPresets.map((preset) => (
                    <div
                      key={preset.id}
                      className="flex flex-col justify-between rounded-xl border border-outline-variant/20 bg-surface-container-low/60 p-3.5 hover:border-primary/35 transition-colors"
                    >
                      <div>
                        <div className="flex items-center justify-between gap-1.5 mb-1">
                          <span className="text-xs font-semibold text-on-surface truncate">
                            {preset.name}
                          </span>
                          <span className="rounded-full bg-surface-container-high px-2 py-0.5 text-label-sm font-medium text-primary shrink-0">
                            {preset.badge}
                          </span>
                        </div>
                        <p className="text-xs text-on-surface-variant line-clamp-2 leading-relaxed">
                          {preset.description}
                        </p>
                      </div>
                      <div className="mt-3 flex items-center justify-between gap-2 pt-2 border-t border-outline-variant/15">
                        {preset.transport === 'stdio' && !desktopApp ? (
                          <span className="text-label-sm text-on-surface-variant">
                            Desktop-App
                          </span>
                        ) : (
                          <span />
                        )}
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          className="h-7 px-3 text-xs rounded-full"
                          onClick={() => handleApplyPreset(preset)}
                        >
                          Verbinden
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}

        {subTab === 'tasks' && canManageTasks && (
          <div className="rounded-2xl border border-outline-variant/25 bg-surface-container-low/20 overflow-hidden">
            <AufgabenAnsicht />
          </div>
        )}

        {subTab === 'workers' && (
          <div className="space-y-4">
            {selectedWorkerId ? (
              <div className="space-y-3">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold text-on-surface">
                    Auftragsverlauf
                  </h3>
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    className="rounded-full"
                    onClick={() => setSelectedWorkerId(null)}
                  >
                    Zurück zur Übersicht
                  </Button>
                </div>
                <div className="h-[540px] flex flex-col">
                  <WorkerAnsicht
                    key={selectedWorkerId}
                    conversationId={selectedWorkerId}
                    compact
                    onClose={() => setSelectedWorkerId(null)}
                  />
                </div>
              </div>
            ) : workers.length === 0 ? (
              <div className="rounded-2xl border border-outline-variant/25 bg-surface-container-low/30 p-8 text-center">
                <Activity className="mx-auto h-8 w-8 text-on-surface-variant/60 mb-2" />
                <p className="text-sm font-medium text-on-surface">
                  Momentan laufen keine Aufträge im Hintergrund
                </p>
                <p className="mt-1 text-xs text-on-surface-variant max-w-md mx-auto">
                  Wenn Singra größere Aufgaben für dich im Hintergrund abarbeitet, kannst du den Fortschritt direkt im jeweiligen Chat oder hier sortiert nach Projekt, Chat und Aufgabe verfolgen.
                </p>
              </div>
            ) : (
              <div className="space-y-5">
                {gruppierteWorker.map((gruppe) => {
                  const GruppeIcon =
                    gruppe.kategorie === 'projekt'
                      ? Layers
                      : gruppe.kategorie === 'chat'
                        ? MessageSquare
                        : gruppe.kategorie === 'aufgabe'
                          ? CalendarClock
                          : Cpu
                  return (
                    <section key={gruppe.key} className="space-y-2">
                      <div className="flex items-center justify-between px-1">
                        <div className="flex items-center gap-2 min-w-0">
                          <GruppeIcon className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
                          <span className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant shrink-0">
                            {gruppe.kategorieLabel}:
                          </span>
                          <h3 className="truncate text-sm font-semibold text-on-surface">
                            {gruppe.titel}
                          </h3>
                        </div>
                        <span className="shrink-0 rounded-full bg-surface-container-high px-2 py-0.5 text-xs font-medium text-on-surface-variant">
                          {gruppe.workers.length}
                        </span>
                      </div>

                      <div className="space-y-2">
                        {gruppe.workers.map((w) => {
                          const meta = WORKER_STATUS_META[w.status] ?? WORKER_STATUS_META.running
                          return (
                            <div
                              key={w.conversation_id}
                              className="flex items-center justify-between gap-3 rounded-2xl border border-outline-variant/25 bg-surface-container-low/45 px-4 py-3 transition-colors hover:border-outline-variant/45"
                            >
                              <div className="min-w-0 flex-1">
                                <div className="flex flex-wrap items-center gap-2">
                                  <span className="truncate text-sm font-medium text-on-surface">
                                    {w.title}
                                  </span>
                                  <span
                                    className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs font-medium ${meta.badgeClass}`}
                                  >
                                    <span className={`h-1.5 w-1.5 rounded-full ${meta.dotClass}`} aria-hidden="true" />
                                    {meta.label}
                                  </span>
                                </div>
                                <div className="mt-0.5 text-xs text-on-surface-variant">
                                  Gestartet um {new Date(w.created_at).toLocaleTimeString()}
                                </div>
                              </div>
                              <Button
                                type="button"
                                size="sm"
                                className="shrink-0 rounded-full"
                                onClick={() => setSelectedWorkerId(w.conversation_id)}
                              >
                                Ansehen
                              </Button>
                            </div>
                          )
                        })}
                      </div>
                    </section>
                  )
                })}
              </div>
            )}
          </div>
        )}

        {subTab === 'guardian' && (
          <div className="rounded-2xl border border-outline-variant/25 bg-surface-container-low/20 overflow-hidden min-h-[480px]">
            <GuardianAnsicht />
          </div>
        )}
      </div>

      {/* Connect Integration Modal */}
      <Dialog
        open={mcpModalOpen}
        onOpenChange={(open) => {
          setMcpModalOpen(open)
          if (!open) setSelectedPreset(null)
        }}
      >
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle>
              {isPresetModal ? `${mcpDraft.name} verbinden` : 'Eigene Integration verbinden'}
            </DialogTitle>
            <DialogDescription>
              {isPresetModal
                ? mcpDraft.description || 'Verbinde diesen Dienst mit deinem Arbeitsbereich.'
                : 'Binde einen externen Werkzeug-Dienst für dich oder dein Team an.'}
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={handleCreateMcp} className="space-y-4 px-6 pb-6 pt-5">
            {isPresetModal && mcpDraft.transport === 'stdio' && !desktopApp && (
              <div className="rounded-xl border border-status-warning/35 bg-status-warning/10 p-3 text-xs text-on-surface">
                Dieses Preset startet ein lokales Programm und läuft nur in der Desktop-App
                (Windows, macOS, Linux). Im Browser oder auf dem Handy funktionieren nur
                Remote-MCP-Server über HTTP oder SSE.
              </div>
            )}
            {!isPresetModal && (
              <div>
                <label className="block text-xs font-medium text-on-surface-variant mb-1">
                  Name der Integration
                </label>
                <Input
                  value={mcpDraft.name}
                  onChange={(e) => setMcpDraft((d) => ({ ...d, name: e.target.value }))}
                  placeholder="z. B. Firmen-Wiki oder GitLab"
                  required
                  aria-label="MCP-Server Name"
                />
              </div>
            )}

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-medium text-on-surface-variant mb-1">
                  Wer darf die Integration nutzen?
                </label>
                <Dropdown
                  value={mcpDraft.scopeChoice}
                  onChange={(val) =>
                    setMcpDraft((d) => ({ ...d, scopeChoice: val }))
                  }
                  options={[
                    { value: 'personal', label: 'Nur ich (Persönlich)' },
                    ...teams.map((t) => ({
                      value: String(t.id),
                      label: `Team: ${t.name}`,
                    })),
                    ...(canManageGlobalSettings
                      ? [{ value: 'global', label: 'Alle Nutzer (Global)' }]
                      : []),
                  ]}
                  aria-label="Sichtbarkeit"
                />
                <p className="mt-1 text-xs text-on-surface-variant/80">
                  {mcpDraft.scopeChoice === 'personal'
                    ? 'Nur für dein eigenes Benutzerkonto aktiv.'
                    : mcpDraft.scopeChoice === 'global'
                    ? 'Global für alle Benutzer aktiv.'
                    : 'Alle Mitglieder dieses Teams teilen sich diese Zugangsdaten.'}
                </p>
              </div>

              <div>
                <label className="block text-xs font-medium text-on-surface-variant mb-1">
                  {selectedPreset?.authLabel || 'Zugangsschlüssel / Token (optional)'}
                </label>
                {selectedPreset?.authType === 'none' ? (
                  <div className="flex h-10 items-center rounded-xl border border-outline-variant/30 bg-surface-container-high/40 px-3 text-xs text-on-surface-variant">
                    Kein Zugangsschlüssel nötig (Lokales Werkzeug)
                  </div>
                ) : selectedPreset?.authType === 'oauth' ? (
                  <div className="flex h-10 items-center rounded-xl border border-primary/30 bg-primary/8 px-3 text-xs text-primary">
                    Weiterleitung zur OAuth-Anmeldung beim Speichern
                  </div>
                ) : (
                  <Input
                    type={selectedPreset?.authType === 'connection_string' ? 'text' : 'password'}
                    value={mcpDraft.auth_header ?? ''}
                    onChange={(e) => {
                      const val = e.target.value
                      setMcpDraft((d) => ({ ...d, auth_header: val }))
                      if (selectedPreset?.id === 'postgres' && val.trim()) {
                        setArgsInput(`-y @modelcontextprotocol/server-postgres ${val.trim()}`)
                      }
                    }}
                    placeholder={selectedPreset?.authPlaceholder || 'Bearer …'}
                    aria-label={selectedPreset?.authLabel || 'Authorization Header'}
                  />
                )}
              </div>
            </div>

            {selectedPreset && (selectedPreset.authHelp || selectedPreset.docUrl) && (
              <div className="rounded-xl border border-primary/20 bg-primary/5 p-3.5 text-xs text-on-surface-variant">
                <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-2.5">
                  <div className="space-y-1">
                    <p className="font-semibold text-primary">
                      {selectedPreset.authType === 'none'
                        ? 'Lokale Ausführung'
                        : selectedPreset.authType === 'oauth_or_token'
                        ? 'Anmeldung & Token'
                        : selectedPreset.authType === 'connection_string'
                        ? 'Verbindungsanleitung'
                        : 'Zugangsdaten & Einrichtung'}
                    </p>
                    {selectedPreset.authHelp && (
                      <p className="leading-relaxed text-on-surface-variant/90">
                        {selectedPreset.authHelp}
                      </p>
                    )}
                  </div>
                  {selectedPreset.docUrl && (
                    <a
                      href={selectedPreset.docUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="shrink-0 inline-flex items-center gap-1 rounded-lg border border-primary/30 bg-primary/10 px-2.5 py-1 text-xs font-medium text-primary hover:bg-primary/20 transition-colors self-start"
                    >
                      <span>Dashboard / Token ↗</span>
                      <ExternalLink className="h-3 w-3" />
                    </a>
                  )}
                </div>
              </div>
            )}

            {isPresetModal && (
              <div>
                <button
                  type="button"
                  onClick={() => setShowTechnicalMcp((v) => !v)}
                  className="inline-flex items-center gap-1 text-xs text-on-surface-variant hover:text-on-surface"
                >
                  {showTechnicalMcp ? (
                    <ChevronUp className="h-3.5 w-3.5" />
                  ) : (
                    <ChevronDown className="h-3.5 w-3.5" />
                  )}
                  <span>Verbindungsdetails anpassen</span>
                </button>
              </div>
            )}

            {showTechnicalMcp && (
              <div className="space-y-3 rounded-xl border border-outline-variant/20 bg-surface-container-low/40 p-3.5">
                <div>
                  <label className="block text-xs font-medium text-on-surface-variant mb-1">
                    Verbindungsart
                  </label>
                  <Dropdown
                    value={mcpDraft.transport ?? 'http'}
                    onChange={(val) =>
                      setMcpDraft((d) => ({
                        ...d,
                        transport: val as 'http' | 'sse' | 'stdio',
                      }))
                    }
                    options={transportOptionen}
                    aria-label="Transport-Protokoll"
                  />
                </div>

                {mcpDraft.transport === 'stdio' ? (
                  <>
                    {!desktopApp && (
                      <p className="text-xs text-status-warning">
                        Lokale Programme laufen nur in der Desktop-App. Hier lässt sich die
                        Verbindung nicht prüfen; die Einstellung bleibt erhalten.
                      </p>
                    )}
                    <div>
                      <label className="block text-xs font-medium text-on-surface-variant mb-1">
                        Programm / Befehl
                      </label>
                      <Input
                        value={mcpDraft.command ?? ''}
                        onChange={(e) =>
                          setMcpDraft((d) => ({ ...d, command: e.target.value }))
                        }
                        placeholder="npx"
                        aria-label="Befehl"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-on-surface-variant mb-1">
                        Startparameter
                      </label>
                      <Input
                        value={argsInput}
                        onChange={(e) => setArgsInput(e.target.value)}
                        placeholder="-y @modelcontextprotocol/server-filesystem /pfad"
                        aria-label="Argumente"
                      />
                    </div>
                  </>
                ) : (
                  <div>
                    <label className="block text-xs font-medium text-on-surface-variant mb-1">
                      Server-Adresse (HTTPS)
                    </label>
                    <Input
                      value={mcpDraft.endpoint_url ?? ''}
                      onChange={(e) =>
                        setMcpDraft((d) => ({ ...d, endpoint_url: e.target.value }))
                      }
                      placeholder="https://mcp.example.com/mcp"
                      aria-label="Endpunkt-URL"
                    />
                  </div>
                )}

                {!isPresetModal && (
                  <div>
                    <label className="block text-xs font-medium text-on-surface-variant mb-1">
                      Kurzbeschreibung (optional)
                    </label>
                    <Input
                      value={mcpDraft.description ?? ''}
                      onChange={(e) =>
                        setMcpDraft((d) => ({ ...d, description: e.target.value }))
                      }
                      placeholder="Wofür wird dieser Dienst genutzt?"
                      aria-label="Kurzbeschreibung"
                    />
                  </div>
                )}
              </div>
            )}

            <div className="flex justify-end gap-2 pt-2 border-t border-outline-variant/20">
              <Button
                type="button"
                variant="ghost"
                onClick={() => setMcpModalOpen(false)}
              >
                Abbrechen
              </Button>
              <Button type="submit" disabled={savingMcp || !mcpDraft.name.trim()}>
                {savingMcp ? 'Verbindet…' : 'Verbinden'}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  )
}

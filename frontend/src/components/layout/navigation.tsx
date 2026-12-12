import type { LucideIcon } from 'lucide-react'
import { Archive, Award, BookOpen, Bot, Boxes, Calendar as CalendarIcon, Database, FileText, History, LayoutDashboard, MessageSquare, Network, Server, Settings, Shield, StickyNote, Users, UsersRound } from 'lucide-react'

export type NavGroupName = 'Overview' | 'Infrastructure' | 'Administration' | 'Panel' | 'Help'
export interface NavigationItem { to: string; icon: LucideIcon; label: string; group: NavGroupName }

interface NavigationAccess {
  owner: boolean
  canManageUsers: boolean
  canManageRoles: boolean
  /** system.audit.read — privilegiertes Operator-Audit. */
  canViewAudit: boolean
  canViewSettings: boolean
  canManagePanelBackups: boolean
  canReadPanelDatabase: boolean
  canViewNodes: boolean
  canUseAi: boolean
  /**
   * ai.skills.use — reicht für /teams, aber nicht für den Chat.
   *
   * Seit die Skills aus den Profileinstellungen unter Teams gezogen sind, ist
   * das der einzige Weg zu den eigenen. Ohne diesen Eintrag verlöre ihn, wer
   * lesen darf, aber nicht chatten.
   */
  canUseSkills: boolean
  canCreateTeams?: boolean
  hasTeamMembership?: boolean
  teamInvitationCount?: number
  calendarEnabled?: boolean
  canUseCalendar?: boolean
  notesEnabled?: boolean
  canUseNotes?: boolean
  /** Modulschalter `docs_enabled`; unabhaengig davon braucht es `docs.use`. */
  docsEnabled?: boolean
  canUseDocs?: boolean
  socialEnabled?: boolean
  canUseMessenger?: boolean
  passesEnabled?: boolean
  canUsePasses?: boolean
  canViewOperatorDocs?: boolean
  /** Web-Panel: `/dashboard`; Desktop-App bleibt bei `/`. */
  dashboardPath?: string
  /**
   * Ist das Gerät offline, werden nur offline-fähige Bereiche angezeigt:
   * Dashboard, Kalender und Notizen. Alle anderen Einträge (Server, KI,
   * Teams, Administration, Panel, Docs) werden ausgeblendet.
   */
  isOnline?: boolean
}

/**
 * Baut die Panel-Navigation anhand von Labels und Permission-Flags.
 * Keine Secrets, keine Fachlogik — reine Sichtbarkeitsregeln.
 */
export function buildNavigation(labels: Record<string, string>, access: NavigationAccess): NavigationItem[] {
  const online = access.isOnline !== false

  // Häufige Ziele zuerst: Messenger direkt nach dem Dashboard, der
  // KI-Chat am Anfang seiner Gruppe. Nur Reihenfolge — Gruppen, Rechte
  // und Offline-Regeln bleiben, wie sie sind.
  return [
    { to: access.dashboardPath ?? '/', icon: LayoutDashboard, label: labels.dashboard, group: 'Overview' },
    ...(online && access.socialEnabled !== false && (access.owner || access.canUseMessenger) ? [{ to: '/chat', icon: MessageSquare, label: labels.chat, group: 'Overview' as const }] : []),
    ...(access.calendarEnabled !== false && (access.owner || access.canUseCalendar) ? [{ to: '/calendar', icon: CalendarIcon, label: labels.calendar, group: 'Overview' as const }] : []),
    ...(access.notesEnabled !== false && (access.owner || access.canUseNotes) ? [{ to: '/notes', icon: StickyNote, label: labels.notes, group: 'Overview' as const }] : []),
    // Dokumente sind offline-faehig: kein `online &&`. Wer eine lokale Kopie
    // hat, oeffnet sie auch ohne Netz.
    ...(access.docsEnabled !== false && (access.owner || access.canUseDocs)
      ? [{ to: '/dokumente', icon: FileText, label: labels.documents, group: 'Overview' as const }]
      : []),
    ...(online && access.passesEnabled !== false && (access.owner || access.canUsePasses)
      ? [{ to: '/passes', icon: Award, label: labels.passes ?? 'Passes', group: 'Overview' as const }]
      : []),
    ...(online && (access.owner || access.canUseAi) ? [{ to: '/ai', icon: Bot, label: labels.ai, group: 'Infrastructure' as const }] : []),
    ...(online ? [{ to: '/servers', icon: Server, label: labels.servers, group: 'Infrastructure' as const }] : []),
    ...(online && (access.owner || access.canViewNodes) ? [{ to: '/admin/nodes', icon: Network, label: labels.nodes, group: 'Infrastructure' as const }] : []),
    ...(online && (access.owner || access.canUseSkills || access.canCreateTeams || access.hasTeamMembership || (access.teamInvitationCount ?? 0) > 0) ? [{ to: '/teams', icon: UsersRound, label: labels.teams, group: 'Infrastructure' as const }] : []),
    ...(online && (access.owner || access.canManageUsers) ? [{ to: '/users', icon: Users, label: labels.users, group: 'Administration' as const }] : []),
    ...(online && (access.owner || access.canManageRoles) ? [{ to: '/roles', icon: Shield, label: labels.roles, group: 'Administration' as const }] : []),
    ...(online && (access.owner || access.canViewAudit) ? [{ to: '/admin/audit', icon: History, label: labels.audit, group: 'Administration' as const }] : []),
    ...(online && (access.owner || access.canViewSettings) ? [
      { to: '/settings', icon: Settings, label: labels.settings, group: 'Panel' as const },
      { to: '/blueprints', icon: Boxes, label: labels.blueprints, group: 'Panel' as const },
    ] : []),
    ...(online && (access.owner || access.canManagePanelBackups) ? [{ to: '/panel-backups', icon: Archive, label: labels.panelBackups, group: 'Panel' as const }] : []),
    ...(online && (access.owner || access.canReadPanelDatabase) ? [{ to: '/panel-database', icon: Database, label: labels.panelDatabase, group: 'Panel' as const }] : []),
    ...(online && (access.owner || access.canViewOperatorDocs) ? [{ to: '/docs', icon: BookOpen, label: labels.docs, group: 'Help' as const }] : []),
  ]
}

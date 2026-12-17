import { describe, expect, it } from 'vitest'
import { buildNavigation } from './navigation'

const labels = {
  dashboard: 'Dashboard',
  calendar: 'Calendar',
  notes: 'Notes',
  social: 'Social & Hub',
  servers: 'Servers',
  users: 'Users',
  roles: 'Roles',
  audit: 'Audit',
  settings: 'Settings',
  blueprints: 'Blueprints',
  panelBackups: 'Panel Backups',
  panelDatabase: 'Panel Database',
  nodes: 'Nodes',
  docs: 'Docs',
  ai: 'AI',
  teams: 'Teams',
  passes: 'Passes',
  monitoring: 'Monitoring',
}

describe('buildNavigation', () => {
  it('shows audit under Administration only when canViewAudit', () => {
    const denied = buildNavigation(labels, {
      owner: false,
      canManageUsers: false,
      canManageRoles: false,
      canViewAudit: false,
      canViewSettings: false,
      canManagePanelBackups: false,
      canReadPanelDatabase: false,
      canViewNodes: false,
      canUseAi: false,
      canUseSkills: false,
    })
    expect(denied.some((i) => i.to === '/admin/audit')).toBe(false)

    const allowed = buildNavigation(labels, {
      owner: false,
      canManageUsers: false,
      canManageRoles: false,
      canViewAudit: true,
      canViewSettings: false,
      canManagePanelBackups: false,
      canReadPanelDatabase: false,
      canViewNodes: false,
      canUseAi: false,
      canUseSkills: false,
    })
    const audit = allowed.find((i) => i.to === '/admin/audit')
    expect(audit).toBeDefined()
    expect(audit?.group).toBe('Administration')
    expect(audit?.label).toBe('Audit')
  })

  it('shows audit for owner even without explicit flag', () => {
    const nav = buildNavigation(labels, {
      owner: true,
      canManageUsers: false,
      canManageRoles: false,
      canViewAudit: false,
      canViewSettings: false,
      canManagePanelBackups: false,
      canReadPanelDatabase: false,
      canViewNodes: false,
      canUseAi: false,
      canUseSkills: false,
    })
    expect(nav.some((i) => i.to === '/admin/audit')).toBe(true)
  })

  it('shows AI only for AI chat, skill management, or owner under Infrastructure', () => {
    const access = {
      owner: false,
      canManageUsers: false,
      canManageRoles: false,
      canViewAudit: false,
      canViewSettings: false,
      canManagePanelBackups: false,
      canReadPanelDatabase: false,
      canViewNodes: false,
      canUseAi: true,
      canUseSkills: false,
    }
    const items = buildNavigation(labels, access)
    const aiItem = items.find((item) => item.to === '/ai')
    expect(aiItem).toBeDefined()
    expect(aiItem?.group).toBe('Infrastructure')
    expect(buildNavigation(labels, { ...access, canUseAi: false }).some((item) => item.to === '/ai')).toBe(false)
  })

  it('zeigt Teams auch dem, der nur Skills lesen darf', () => {
    // Seit die Skills aus dem Profil unter Teams gezogen sind, ist das der
    // einzige Weg zu den eigenen. Wer lesen, aber nicht chatten darf, haette
    // sie sonst verloren — ohne dass ihm ein Recht genommen wurde.
    const access = {
      owner: false,
      canManageUsers: false,
      canManageRoles: false,
      canViewAudit: false,
      canViewSettings: false,
      canManagePanelBackups: false,
      canReadPanelDatabase: false,
      canViewNodes: false,
      canUseAi: false,
      canUseSkills: true,
    }
    expect(buildNavigation(labels, access).some((item) => item.to === '/teams')).toBe(true)
    // Der Chat bleibt davon unberuehrt: Skills lesen ist kein Chatrecht.
    expect(buildNavigation(labels, access).some((item) => item.to === '/ai')).toBe(false)
    expect(
      buildNavigation(labels, { ...access, canUseSkills: false }).some((item) => item.to === '/teams'),
    ).toBe(false)
  })

  it('zeigt Teams dem, der Teams gruenden darf oder eine Einladung hat', () => {
    const access = {
      owner: false,
      canManageUsers: false,
      canManageRoles: false,
      canViewAudit: false,
      canViewSettings: false,
      canManagePanelBackups: false,
      canReadPanelDatabase: false,
      canViewNodes: false,
      canUseAi: false,
      canUseSkills: false,
      canCreateTeams: true,
    }
    expect(buildNavigation(labels, access).some((item) => item.to === '/teams')).toBe(true)
    expect(
      buildNavigation(labels, { ...access, canCreateTeams: false, teamInvitationCount: 1 }).some(
        (item) => item.to === '/teams',
      ),
    ).toBe(true)
    expect(
      buildNavigation(labels, { ...access, canCreateTeams: false, teamInvitationCount: 0 }).some(
        (item) => item.to === '/teams',
      ),
    ).toBe(false)
  })

  it('hides calendar from navigation when calendarEnabled is false', () => {
    const access = {
      owner: false,
      canManageUsers: false,
      canManageRoles: false,
      canViewAudit: false,
      canViewSettings: false,
      canManagePanelBackups: false,
      canReadPanelDatabase: false,
      canViewNodes: false,
      canUseAi: false,
      canUseSkills: false,
      canUseCalendar: true,
    }
    expect(buildNavigation(labels, access).some((item) => item.to === '/calendar')).toBe(true)
    expect(buildNavigation(labels, { ...access, calendarEnabled: true }).some((item) => item.to === '/calendar')).toBe(true)
    expect(buildNavigation(labels, { ...access, calendarEnabled: false }).some((item) => item.to === '/calendar')).toBe(false)
    expect(buildNavigation(labels, { ...access, canUseCalendar: false }).some((item) => item.to === '/calendar')).toBe(false)
  })

  it('blendet Kalender, Notizen, Messenger, Docs und Teams fuer unberechtigte Kunden konsequent aus', () => {
    const customer = buildNavigation(labels, {
      owner: false,
      canManageUsers: false,
      canManageRoles: false,
      canViewAudit: false,
      canViewSettings: false,
      canManagePanelBackups: false,
      canReadPanelDatabase: false,
      canViewNodes: false,
      canUseAi: true,
      canUseSkills: false,
      calendarEnabled: true,
      notesEnabled: true,
      socialEnabled: true,
      docsEnabled: true,
    })
    const routes = customer.map((item) => item.to)
    expect(routes).toEqual(['/', '/ai', '/servers', '/docs'])

    const withMemberships = buildNavigation(labels, {
      owner: false,
      canManageUsers: false,
      canManageRoles: false,
      canViewAudit: false,
      canViewSettings: false,
      canManagePanelBackups: false,
      canReadPanelDatabase: false,
      canViewNodes: false,
      canUseAi: false,
      canUseSkills: false,
      hasTeamMembership: true,
      canUseNotes: true,
      canUseMessenger: true,
    }).map((item) => item.to)
    expect(withMemberships).toContain('/teams')
    expect(withMemberships).toContain('/notes')
    expect(withMemberships).toContain('/chat')
    expect(withMemberships).toContain('/docs')
  })

  it('zeigt offline nur Dashboard, Kalender und Notizen', () => {
    const access = {
      owner: true,
      canManageUsers: true,
      canManageRoles: true,
      canViewAudit: true,
      canViewSettings: true,
      canManagePanelBackups: true,
      canReadPanelDatabase: true,
      canViewNodes: true,
      canUseAi: true,
      canUseSkills: true,
      isOnline: false,
    }
    const items = buildNavigation(labels, access)
    const routes = items.map((i) => i.to)

    // Offline-fähige Bereiche bleiben sichtbar
    expect(routes).toContain('/')
    expect(routes).toContain('/calendar')
    expect(routes).toContain('/notes')

    // Online-only Bereiche sind ausgeblendet
    expect(routes).not.toContain('/servers')
    expect(routes).not.toContain('/ai')
    expect(routes).not.toContain('/teams')
    expect(routes).not.toContain('/admin/nodes')
    expect(routes).not.toContain('/users')
    expect(routes).not.toContain('/roles')
    expect(routes).not.toContain('/admin/audit')
    expect(routes).not.toContain('/settings')
    expect(routes).not.toContain('/blueprints')
    expect(routes).not.toContain('/panel-backups')
    expect(routes).not.toContain('/panel-database')
    expect(routes).not.toContain('/docs')
  })

  it('zeigt online alle Bereiche wie bisher (isOnline=true)', () => {
    const access = {
      owner: true,
      canManageUsers: true,
      canManageRoles: true,
      canViewAudit: true,
      canViewSettings: true,
      canManagePanelBackups: true,
      canReadPanelDatabase: true,
      canViewNodes: true,
      canUseAi: true,
      canUseSkills: true,
      isOnline: true,
    }
    const items = buildNavigation(labels, access)
    const routes = items.map((i) => i.to)

    expect(routes).toContain('/')
    expect(routes).toContain('/calendar')
    expect(routes).toContain('/notes')
    expect(routes).toContain('/servers')
    expect(routes).toContain('/ai')
    expect(routes).toContain('/teams')
    expect(routes).toContain('/docs')
  })

  it('behandelt fehlendes isOnline als online (Abwärtskompatibilität)', () => {
    const access = {
      owner: true,
      canManageUsers: true,
      canManageRoles: true,
      canViewAudit: true,
      canViewSettings: true,
      canManagePanelBackups: true,
      canReadPanelDatabase: true,
      canViewNodes: true,
      canUseAi: true,
      canUseSkills: true,
      // isOnline absichtlich weggelassen
    }
    const items = buildNavigation(labels, access)
    const routes = items.map((i) => i.to)

    // Alle Bereiche sichtbar, weil isOnline undefined => online
    expect(routes).toContain('/servers')
    expect(routes).toContain('/ai')
    expect(routes).toContain('/docs')
  })

  it('stellt häufige Ziele nach vorn: Messenger nach Dashboard, KI-Chat an den Gruppenanfang', () => {
    const items = buildNavigation(labels, {
      owner: true,
      canManageUsers: true,
      canManageRoles: true,
      canViewAudit: true,
      canViewSettings: true,
      canManagePanelBackups: true,
      canReadPanelDatabase: true,
      canViewNodes: true,
      canUseAi: true,
      canUseSkills: true,
      socialEnabled: true,
    })
    const routen = items.map((i) => i.to)
    // Gleiche Gruppen wie bisher, nur näher am Anfang.
    expect(routen.slice(0, 5)).toEqual(['/', '/chat', '/calendar', '/notes', '/dokumente'])
    const infra = items.filter((i) => i.group === 'Infrastructure').map((i) => i.to)
    expect(infra[0]).toBe('/ai')
  })

  it('zeigt Social & Hub nicht mehr, sondern den neuen Chat in der primären Navigation', () => {
    const access = {
      owner: true,
      canManageUsers: true,
      canManageRoles: true,
      canViewAudit: true,
      canViewSettings: true,
      canManagePanelBackups: true,
      canReadPanelDatabase: true,
      canViewNodes: true,
      canUseAi: true,
      canUseSkills: true,
      socialEnabled: true,
    }
    const items = buildNavigation(labels, access)
    // Social Hub ist aus der Haupt-Navigation entfernt und in Profil/Dock verlegt
    expect(items.some((i) => i.to === '/social')).toBe(false)
    // /chat ersetzt die alte Route in der Navigation
    expect(items.some((i) => i.to === '/chat')).toBe(true)

    const disabledItems = buildNavigation(labels, { ...access, socialEnabled: false })
    expect(disabledItems.some((i) => i.to === '/chat')).toBe(false)
  })

  it('zeigt Monitoring nur online und mit gesetztem monitoringEnabled', () => {
    const base = {
      owner: false,
      canManageUsers: false,
      canManageRoles: false,
      canViewAudit: false,
      canViewSettings: false,
      canManagePanelBackups: false,
      canReadPanelDatabase: false,
      canViewNodes: false,
      canUseAi: false,
      canUseSkills: false,
    }
    const items = buildNavigation(labels, { ...base, monitoringEnabled: true })
    const item = items.find((i) => i.to === '/monitoring')
    expect(item?.group).toBe('Infrastructure')
    expect(item?.label).toBe('Monitoring')
    expect(buildNavigation(labels, base).some((i) => i.to === '/monitoring')).toBe(false)
    expect(
      buildNavigation(labels, { ...base, monitoringEnabled: true, isOnline: false }).some(
        (i) => i.to === '/monitoring',
      ),
    ).toBe(false)
  })

  it('nimmt /passes nie in die Hauptnavigation auf (Pässe liegen im Shop)', () => {
    const base = {
      owner: true,
      canManageUsers: true,
      canManageRoles: true,
      canViewAudit: true,
      canViewSettings: true,
      canManagePanelBackups: true,
      canReadPanelDatabase: true,
      canViewNodes: true,
      canUseAi: true,
      canUseSkills: true,
    }
    expect(buildNavigation(labels, base).some((i) => i.to === '/passes')).toBe(false)
    expect(buildNavigation(labels, { ...base, owner: false }).some((i) => i.to === '/passes')).toBe(false)
  })
})

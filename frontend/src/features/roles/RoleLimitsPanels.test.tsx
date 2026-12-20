import { fireEvent, render, screen } from '@testing-library/react'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'

import { RoleLimitsTabContent, RoleMonitoringTabContent } from './RoleLimitsPanels'

describe('RoleLimitsPanels Frontend-Grenzen', () => {
  beforeAll(async () => {
    await i18n.changeLanguage('de')
  })

  it('nutzt dieselben Build-Grenzen wie die Backend-Route', () => {
    render(
      <RoleLimitsTabContent
        disabled={false}
        aiProjectQuota={{ loaded: true, max_projects: 1, max_storage_mb: 1 }}
        onChangeAiProjectQuota={vi.fn()}
        aiLimits={{
          loaded: true,
          canEdit: true,
          five_hour_token_limit: null,
          daily_token_limit: null,
          weekly_token_limit: null,
          monthly_token_limit: null,
          monthly_realtime_minutes_limit: null,
          monthly_dictation_minutes_limit: null,
          max_reasoning_effort: null,
          max_memory_entries: null,
          max_attachment_storage_mb: null,
          max_context_tokens: null,
          allow_all_models: true,
          router_only: false,
          soft_cap_downgrade: false,
          model_access: [],
        }}
        onChangeAiLimits={vi.fn()}
        aiProviders={[]}
        roleName="Testrolle"
        vaultQuota={{ loaded: true, canEdit: true, quotaBytes: null, exakt: false }}
        onChangeVaultQuota={vi.fn()}
        resourceQuota={{
          max_backups_per_server: 1,
          max_backup_storage_mb: 100,
          max_custom_cosmetics: 0,
        }}
        onChangeResourceQuota={vi.fn()}
        docsQuota={{ docs_storage_mb: 100 }}
        onChangeDocsQuota={vi.fn()}
        domainQuota={{ domains_enabled: true, max_domains: 1 }}
        onChangeDomainQuota={vi.fn()}
        frontendQuota={{
          max_cpu_cores: 2,
          max_memory_mb: 2048,
          build_timeout_seconds: 900,
          max_concurrent_builds: 1,
          max_previews_per_server: 5,
        }}
        onChangeFrontendQuota={vi.fn()}
      />,
    )

    const felder: Array<[string, string, string]> = [
      ['roles.frontendQuota.maxCpuCores', '1', '16'],
      ['roles.frontendQuota.maxMemoryMb', '256', '32768'],
      ['roles.frontendQuota.buildTimeoutSeconds', '60', '3600'],
      ['roles.frontendQuota.maxConcurrentBuilds', '1', '8'],
      ['roles.frontendQuota.maxPreviewsPerServer', '0', '50'],
    ]
    for (const [key, min, max] of felder) {
      const feld = screen.getByLabelText(i18n.t(key))
      expect(feld).toHaveAttribute('min', min)
      expect(feld).toHaveAttribute('max', max)
    }
  })

  it('schneidet das Monitoring-Mindestintervall nicht bei 10000 s ab sondern erlaubt bis 86400 s', () => {
    const onChange = vi.fn()
    render(
      <RoleMonitoringTabContent
        disabled={false}
        monitoringQuota={{
          monitoring_min_interval_seconds: 300,
          monitoring_max_servers: 5,
          monitoring_max_endpoints: 5,
          monitoring_custom_domain_enabled: false,
          monitoring_uptime_history_days: 7,
          monitoring_discord_alerts_enabled: false,
        }}
        onChangeMonitoringQuota={onChange}
      />,
    )

    const input = screen.getByLabelText(i18n.t('roles.monitoringQuota.minInterval'))
    fireEvent.change(input, { target: { value: '86400' } })
    expect(onChange).toHaveBeenCalledWith(
      expect.objectContaining({ monitoring_min_interval_seconds: 86400 }),
    )
  })
})

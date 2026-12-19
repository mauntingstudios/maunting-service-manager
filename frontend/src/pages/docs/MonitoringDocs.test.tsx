import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeAll, describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import { MonitoringDocs } from './MonitoringDocs'

function renderPage() {
  return render(
    <MemoryRouter>
      <MonitoringDocs />
    </MemoryRouter>,
  )
}

describe('MonitoringDocs', () => {
  beforeAll(async () => {
    await i18n.changeLanguage('en')
  })

  it('rendert EN-Hilfeseite ohne native Selects oder title-Attribute', () => {
    const { container } = renderPage()
    expect(screen.getByRole('heading', { name: 'Monitoring & public status pages' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /back to docs/i })).toHaveAttribute('href', '/docs')
    expect(container.querySelectorAll('select, input[type="file"], [title]')).toHaveLength(0)
    expect(screen.getAllByText(/outbound Discord alert channel/i).length).toBeGreaterThan(0)
  })

  it('rendert DE-Begriff Prüfart, Trennung Prüfziel vs. Alarmkanal und Glossar', async () => {
    await i18n.changeLanguage('de')
    renderPage()
    expect(screen.getByRole('heading', { name: 'Monitoring & öffentliche Statusseiten' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Prüfziele vs. Alarmkanäle' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Prüfarten' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Glossar' })).toBeInTheDocument()
    expect(screen.getAllByText(/ausgehender Discord-Alarmkanal/i).length).toBeGreaterThan(0)
  })
})

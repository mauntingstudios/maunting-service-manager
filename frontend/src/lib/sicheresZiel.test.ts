import { afterEach, describe, expect, it, vi } from 'vitest'
import { abschliessenUndWeiterleiten, istPreviewSsoZiel, sicheresZiel } from './sicheresZiel'

describe('sicheresZiel', () => {
  it('lässt Pfade dieses Panels durch', () => {
    expect(sicheresZiel('/chat')).toBe('/chat')
    expect(sicheresZiel('/servers/3?tab=konsole#unten')).toBe('/servers/3?tab=konsole#unten')
  })

  it('schickt nie auf eine fremde Seite', () => {
    for (const roh of [
      '//fremd.example',
      '/\\fremd.example',
      '/\\/fremd.example',
      '/\t/fremd.example',
      '/\n/fremd.example',
      'https://fremd.example',
      'javascript:alert(1)',
      'fremd.example',
    ]) {
      expect(sicheresZiel(roh), roh).toBe('/dashboard')
    }
  })

  it('nimmt ohne Ziel die Panel-Startseite', () => {
    expect(sicheresZiel(null)).toBe('/dashboard')
    expect(sicheresZiel('')).toBe('/dashboard')
  })

  it('erkennt ausschliesslich /api/frontend-previews/sso als Preview-SSO-Ziel', () => {
    expect(istPreviewSsoZiel('/api/frontend-previews/sso?server_id=5')).toBe(true)
    expect(istPreviewSsoZiel('/api/oauth/google/start')).toBe(false)
    expect(istPreviewSsoZiel('/dashboard')).toBe(false)
  })
})

describe('abschliessenUndWeiterleiten', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('nutzt window.location.assign fuer Preview-SSO vor finishLogin und navigate fuer andere Pfade', async () => {
    const assignMock = vi.fn()
    const origLocation = window.location
    vi.stubGlobal('location', { ...origLocation, origin: origLocation.origin, assign: assignMock })
    const finishLogin = vi.fn(async () => {})
    const navigate = vi.fn()

    await abschliessenUndWeiterleiten('/api/frontend-previews/sso?server_id=3', finishLogin, navigate)
    expect(assignMock).toHaveBeenCalledWith('/api/frontend-previews/sso?server_id=3')
    expect(finishLogin).not.toHaveBeenCalled()
    expect(navigate).not.toHaveBeenCalled()

    assignMock.mockClear()
    await abschliessenUndWeiterleiten('/api/oauth/google/start', finishLogin, navigate)
    expect(assignMock).not.toHaveBeenCalled()
    expect(finishLogin).toHaveBeenCalledTimes(1)
    expect(navigate).toHaveBeenCalledWith('/api/oauth/google/start', { replace: true })
  })
})

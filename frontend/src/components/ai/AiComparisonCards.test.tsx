import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '@/api/client'
import i18n from '@/i18n'
import { AiComparisonCards, resetKartenBildCacheForTests } from './AiComparisonCards'
import { AiMarkdown } from './AiMarkdown'

vi.mock('@/api/client', async () => {
  const actual = await vi.importActual<typeof import('@/api/client')>('@/api/client')
  return {
    ...actual,
    api: vi.fn().mockResolvedValue({ bilder: {} }),
  }
})

const mockedApi = vi.mocked(api)

describe('AiComparisonCards', () => {
  beforeEach(async () => {
    resetKartenBildCacheForTests()
    mockedApi.mockReset()
    mockedApi.mockResolvedValue({ bilder: {} })
    await i18n.changeLanguage('de')
  })

  it('rendert Vergleichskarten mit Proxy-Bildern, Badge, Preis, Pros/Cons und sicherem Link', () => {
    const payload = JSON.stringify({
      items: [
        {
          title: 'GeForce RTX 5070',
          subtitle: '12 GB GDDR7',
          badge: 'Preis-Leistung',
          price: '589 EUR',
          image: 'https://cdn.example.org/rtx5070.webp',
          pros: ['Leise im Idle', 'DLSS 4'],
          cons: ['12 GB VRAM'],
          url: 'https://shop.example.org/rtx5070',
          source: 'ShopBeispiel',
        },
        {
          title: 'Radeon RX 9070',
          price: '619 EUR',
          pros: ['16 GB VRAM'],
          cons: ['Hoeherer Stromverbrauch'],
          url: 'https://shop.example.org/rx9070',
        },
      ],
    })

    render(<AiComparisonCards raw={payload} />)

    expect(screen.getByText('GeForce RTX 5070')).toBeInTheDocument()
    expect(screen.getByText('12 GB GDDR7')).toBeInTheDocument()
    expect(screen.getByText('Preis-Leistung')).toBeInTheDocument()
    expect(screen.getByText('589 EUR')).toBeInTheDocument()
    expect(screen.getByText('Leise im Idle')).toBeInTheDocument()
    expect(screen.getByText('12 GB VRAM')).toBeInTheDocument()

    const img = screen.getByRole('img', { name: 'GeForce RTX 5070' })
    expect(img).toHaveAttribute(
      'src',
      `/api/browser/suche/bild?u=${encodeURIComponent('https://cdn.example.org/rtx5070.webp')}`,
    )

    const shopLink = screen.getByRole('link', { name: /ShopBeispiel/ })
    expect(shopLink).toHaveAttribute('href', 'https://shop.example.org/rtx5070')
    expect(shopLink).toHaveAttribute('target', '_blank')
    expect(shopLink).toHaveAttribute('rel', 'noopener noreferrer')

    const fallbackLink = screen.getByRole('link', { name: /Quelle öffnen/ })
    expect(fallbackLink).toHaveAttribute('href', 'https://shop.example.org/rx9070')
  })

  it('verwirft unsichere javascript-URLs bei Link und Bild und begrenzt auf maximal 6 Karten', () => {
    const items = Array.from({ length: 8 }, (_, idx) => ({
      title: `Option ${idx + 1}`,
      image: idx === 0 ? 'javascript:alert(1)' : undefined,
      url: idx === 0 ? 'javascript:alert(1)' : `https://example.org/${idx + 1}`,
      pros: ['P1', 'P2', 'P3', 'P4', 'P5'],
      cons: ['C1', 'C2', 'C3'],
    }))

    render(<AiComparisonCards raw={JSON.stringify(items)} />)

    expect(screen.getByText('Option 1')).toBeInTheDocument()
    expect(screen.getByText('Option 6')).toBeInTheDocument()
    expect(screen.queryByText('Option 7')).not.toBeInTheDocument()

    // Option 1 hat javascript:-URL und darf keinen Link und kein Proxy-Bild rendern
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
    expect(screen.getAllByRole('link')).toHaveLength(5)
    expect(screen.getAllByText('P4')).toHaveLength(6)
    expect(screen.queryByText('P5')).not.toBeInTheDocument()
    expect(screen.getAllByText('C2')).toHaveLength(6)
    expect(screen.queryByText('C3')).not.toBeInTheDocument()
  })

  it('zeigt beim Streaming ruhigen Ladezustand und gibt nach Stream-Ende bei kaputtem JSON null zurueck', () => {
    const { container, rerender } = render(
      <AiComparisonCards raw={'{"items":[{"title":"Unvollstaendig'} streaming={true} />,
    )

    expect(screen.getByRole('status')).toHaveTextContent('Vergleich wird aufgebaut …')

    rerender(<AiComparisonCards raw={'{"items":[{"title":"Unvollstaendig'} streaming={false} />)
    expect(container.firstChild).toBeNull()
  })

  it('integriert cards-Codebloecke direkt ueber AiMarkdown ohne pre-Rahmen', () => {
    const markdown = [
      'Hier der direkte Vergleich:',
      '',
      '```cards',
      JSON.stringify({
        items: [{ title: 'Karte A', price: '199 EUR' }],
      }),
      '```',
    ].join('\n')

    const { container } = render(<AiMarkdown content={markdown} />)
    expect(screen.getByText('Karte A')).toBeInTheDocument()
    expect(screen.getByText('199 EUR')).toBeInTheDocument()
    expect(container.querySelector('pre')).toBeNull()
  })

  it('laedt fehlende Kartenbilder nach Stream-Ende automatisch ueber den Proxy-Endpunkt', async () => {
    mockedApi.mockResolvedValueOnce({
      bilder: {
        'Sennheiser Accentum Plus': 'https://cdn.example.org/accentum.jpg',
        'Sony WH-1000XM4': null,
      },
    })

    const payload = JSON.stringify({
      items: [
        { title: 'Sennheiser Accentum Plus', price: 'ca. 130 EUR' },
        { title: 'Sony WH-1000XM4', price: 'ca. 190 EUR' },
      ],
    })

    render(<AiComparisonCards raw={payload} />)

    await waitFor(() => {
      expect(mockedApi).toHaveBeenCalledWith('/browser/suche/kartenbilder', {
        method: 'POST',
        body: JSON.stringify({ titel: ['Sennheiser Accentum Plus', 'Sony WH-1000XM4'] }),
      })
    })

    const img = await screen.findByRole('img', { name: 'Sennheiser Accentum Plus' })
    expect(img).toHaveAttribute(
      'src',
      `/api/browser/suche/bild?u=${encodeURIComponent('https://cdn.example.org/accentum.jpg')}`,
    )
    expect(screen.queryByRole('img', { name: 'Sony WH-1000XM4' })).not.toBeInTheDocument()
  })

  it('ruft kartenbilder waehrend streaming oder bei bereits gesetzten Bildern nicht auf', () => {
    const mitBild = JSON.stringify({
      items: [{ title: 'Schon da', image: 'https://cdn.example.org/da.png' }],
    })
    const ohneBild = JSON.stringify({
      items: [{ title: 'Waehrend Stream' }],
    })

    render(<AiComparisonCards raw={ohneBild} streaming={true} />)
    render(<AiComparisonCards raw={mitBild} streaming={false} />)

    expect(mockedApi).not.toHaveBeenCalled()
  })

  it('blendet fehlende oder fehlgeschlagene Vorschaubilder sauber ohne leere Platzhalter-Box aus', () => {
    const payload = JSON.stringify({
      items: [
        { title: 'Mit Fehlerbild', image: 'https://cdn.example.org/kaputt.png' },
        { title: 'Ganz ohne Bild' },
      ],
    })

    const { container } = render(<AiComparisonCards raw={payload} />)

    const img = screen.getByRole('img', { name: 'Mit Fehlerbild' })
    fireEvent.error(img)

    expect(screen.queryByRole('img', { name: 'Mit Fehlerbild' })).not.toBeInTheDocument()
    expect(container.querySelector('.h-28')).toBeNull()
  })
})

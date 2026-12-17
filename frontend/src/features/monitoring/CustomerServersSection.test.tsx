import { describe, expect, it } from 'vitest'
import type { Server } from '@/types'
import { serverEndpoints } from './CustomerServersSection'

function makeServer(overrides: Partial<Server>): Server {
  return {
    id: 1,
    name: 'Testserver',
    public_hostname: 'mc.example.de',
    ports: [],
    game_port: null,
    query_port: null,
    ...overrides,
  } as Server
}

describe('serverEndpoints', () => {
  it('zeigt für deklarierte Ports keine doppelten Chips aus game_port und query_port', () => {
    const entries = serverEndpoints(
      makeServer({
        ports: [
          { role: 'game', port: 25565, protocol: 'tcp' },
          { role: 'query', port: 25566, protocol: 'udp' },
        ],
        game_port: 25565,
        query_port: 25566,
      }),
    )

    expect(entries).toEqual([
      { role: 'game', address: 'TCP mc.example.de:25565' },
      { role: 'query', address: 'UDP mc.example.de:25566' },
    ])
  })

  it('nutzt game_port und query_port als Fallback, wenn keine Portliste vorliegt', () => {
    const entries = serverEndpoints(
      makeServer({ ports: [], game_port: 25565, query_port: 25566 }),
    )

    expect(entries).toEqual([
      { role: 'game', address: 'mc.example.de:25565' },
      { role: 'query', address: 'mc.example.de:25566' },
    ])
  })
})

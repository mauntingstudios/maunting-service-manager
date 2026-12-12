/**
 * Die Schleife, die den Rechner mitarbeiten lässt.
 *
 * Einmal pro Sekunde fragen, ob etwas ansteht, es an Rust weiterreichen, das
 * Ergebnis melden. Fragen statt gehalten werden: eine offene Verbindung je
 * Rechner müsste jeden Abbruch selbst bemerken und wäre bei mehreren
 * Arbeitsprozessen im Panel im falschen Prozess. Eine Sekunde Verzug fällt
 * neben den gut drei Sekunden nicht auf, die ein Anbieter allein bis zum
 * ersten Byte braucht.
 *
 * Läuft nur, solange jemand angemeldet ist — vorher gibt es kein Token, und
 * jede Frage wäre ein 401.
 */
import { useEffect, useRef, useState } from 'react'

import { getRateLimitRemainingMs } from '@/api/client'
import { getIsLiveConnected } from '@/lib/offlineSync'
import { rufeStdioWerkzeug } from '@/services/mcpStdio'
import { confirm } from '@/stores/confirmStore'
import { auftragAusfuehren, konfigLaden } from './tauri'
import { ergebnisMelden, naechsterAuftrag, type Auftrag } from './desktopJobs'

const FALLBACK_TAKT_MS = 4_000
const SSE_TAKT_MS = 15_000
/** Nach so vielen Fehlschlägen am Stück wird der Takt langsamer. */
const RUHE_NACH = 3
const RUHE_MS = 15_000

/**
 * Wartet dieser Auftrag auf eine Entscheidung des Menschen am Rechner?
 *
 * Zwei tun das: die Bitte um Maus und Tastatur und das Aufräumen, das seit
 * dem 23.09.2026 auch im autonomen Modus fragt (Löschen fragt immer). Ob es
 * wirklich fragt, weiß hier trotzdem niemand: das entscheidet Rust anhand des
 * `autonom`, das allein das Panel setzt. Deshalb wird die Kennung schon **vor** dem Ausführen gemerkt und
 * hinterher wieder verworfen, wenn doch ein Ergebnis kam.
 *
 * Seit die Kennung mit in den Aufruf geht, ist dieser gemerkte Wert nur noch
 * der Rückfall: die Karte liest sie aus ihrem eigenen Ereignis.
 */
function fragtEinenMenschen(auftrag: Auftrag): boolean {
  if (auftrag.tool_name === 'desktop_aufraeumen') {
    return true
  }
  return (
    auftrag.tool_name === 'desktop_steuern' &&
    (auftrag.arguments as { aktion?: unknown } | null)?.aktion === 'freigabe'
  )
}

/**
 * Startet die Schleife und gibt die Kennung des Auftrags zurück, der gerade
 * auf einen Menschen wartet — oder `null`. Genau diese Aufträge beantwortet
 * nicht die Schleife, sondern die jeweilige Karte.
 */
const isAndroidClient = typeof navigator !== 'undefined' && /android/i.test(navigator.userAgent)

export function useAuftragsschleife(aktiv: boolean): string | null {
  const [offeneUebernahme, setOffeneUebernahme] = useState<string | null>(null)
  // In einem Ref und nicht im State: die Schleife soll sich davon nicht neu
  // aufbauen, und niemand rendert deswegen.
  const laeuft = useRef(false)

  useEffect(() => {
    if (!aktiv || isAndroidClient) {
      return
    }
    let gestoppt = false
    let fehlschlaege = 0

    async function abarbeiten(auftrag: Auftrag) {
      let ergebnis: Record<string, unknown> | null
      try {
        // Die Kennung **vor** dem Ausführen merken: Rust schickt das Ereignis
        // für die Karte noch im Aufruf los, und eine Karte ohne Auftrag könnte
        // nichts beantworten. Dieser Weg ist aber nur der Rückfall — er hängt
        // daran, dass das `set` samt Neu-Render vor dem Ereignis durchläuft,
        // und niemand sichert das zu.
        if (fragtEinenMenschen(auftrag)) {
          setOffeneUebernahme(auftrag.id)
        }
        // Der verlässliche Weg ist dieser: die Kennung reist im Aufruf mit,
        // Rust legt sie in die Nutzlast der Karte, und die Karte beantwortet
        // damit genau **diesen** Auftrag — auch wenn oben noch eine ältere
        // Kennung steht oder das Ereignis schneller war als React.
        if (auftrag.tool_name === 'desktop_mcp_call') {
          const mcpArgs = auftrag.arguments as {
            command?: unknown
            args?: unknown
            env?: unknown
            tool?: unknown
            arguments?: unknown
            server_name?: unknown
            autonom?: unknown
          }
          const cmd = typeof mcpArgs.command === 'string' ? mcpArgs.command : ''
          const cmdArgs = Array.isArray(mcpArgs.args)
            ? mcpArgs.args.filter((a): a is string => typeof a === 'string')
            : []
          const toolName = typeof mcpArgs.tool === 'string' ? mcpArgs.tool : ''
          const toolParams =
            typeof mcpArgs.arguments === 'object' && mcpArgs.arguments !== null
              ? (mcpArgs.arguments as Record<string, unknown>)
              : {}
          const envVars =
            typeof mcpArgs.env === 'object' && mcpArgs.env !== null
              ? (mcpArgs.env as Record<string, string>)
              : undefined
          const serverName = typeof mcpArgs.server_name === 'string' ? mcpArgs.server_name : 'MCP'
          const konfig = await konfigLaden()
          if (!konfig.computer_use_aktiv) {
            ergebnis = {
              mcp_server: serverName,
              tool: toolName,
              abgelehnt: true,
              hinweis: 'Computer-Use ist in den Desktop-Einstellungen deaktiviert.',
            }
          } else {
            const befehlAnzeige = [cmd, ...cmdArgs].filter(Boolean).join(' ')
            const ok = await confirm({
              title: `${serverName}: ${toolName}`,
              message: `Soll das lokale MCP-Werkzeug „${toolName}“ ausgeführt werden? Befehl: ${befehlAnzeige}`,
              confirmText: 'Ausführen',
            })
            if (!ok) {
              ergebnis = {
                mcp_server: serverName,
                tool: toolName,
                abgelehnt: true,
                hinweis: 'Der Benutzer hat den MCP-Aufruf abgelehnt.',
              }
            } else {
              const res = await rufeStdioWerkzeug(cmd, cmdArgs, toolName, toolParams, envVars)
              ergebnis = {
                mcp_server: serverName,
                tool: toolName,
                content: res.content,
                ...(res.isError ? { fehler: true } : {}),
              }
            }
          }
        } else {
          ergebnis = await auftragAusfuehren(auftrag.tool_name, auftrag.arguments, auftrag.id)
        }
      } catch (fehler) {
        setOffeneUebernahme(null)
        // Der Fehlertext geht als Werkzeugergebnis an das Modell — er nennt
        // den Grund, damit es nicht dasselbe dreimal versucht. Pfade darin
        // sind die des Benutzers und bleiben auf seinem Rechner: gemeldet
        // wird nur, was Rust selbst formuliert hat.
        const text = fehler instanceof Error ? fehler.message : String(fehler)
        await ergebnisMelden(auftrag.id, false, { fehler: text }, 'DESKTOP_TOOL_FAILED')
        return
      }
      // `null` heißt: das Ergebnis kommt später, weil ein Mensch entscheidet.
      // Die jeweilige Karte meldet dann selbst (Uebernahmekarte.tsx,
      // Aufraeumkarte.tsx). Kommt statt `null` ein fertiges Ergebnis (ein
      // älterer Panelstand setzte `autonom` beim Aufräumen noch), läuft es
      // hier normal weiter.
      if (ergebnis === null) {
        return
      }
      setOffeneUebernahme(null)

      // **Melden ist nicht Ausführen.** Beides stand einmal in demselben
      // try-Block, und ein Netzfehler beim Melden landete deshalb im
      // Fehlerzweig darüber: der meldete denselben Auftrag ein zweites Mal —
      // als gescheitertes Werkzeug, mit dem Transportfehler als Grund. Das
      // fertige Ergebnis war damit weg, obwohl der Rechner es hatte.
      //
      // Stattdessen zweimal nachfassen. Das Ergebnis liegt noch hier, der
      // Auftrag ist panelseitig offen, und die Frist (180 s) lässt Luft.
      // Bleibt es dabei, wird nichts erfunden: der Auftrag verfällt, und das
      // Modell erfährt genau das.
      for (let versuch = 0; versuch < 3; versuch += 1) {
        try {
          await ergebnisMelden(auftrag.id, true, ergebnis)
          return
        } catch {
          if (versuch === 2) {
            return
          }
          await new Promise((weiter) => setTimeout(weiter, 800 * (versuch + 1)))
        }
      }
    }

    let wakeWaiter: (() => void) | null = null
    const warten = (ms: number) =>
      new Promise<void>((resolve) => {
        const t = setTimeout(() => {
          wakeWaiter = null
          resolve()
        }, ms)
        wakeWaiter = () => {
          clearTimeout(t)
          wakeWaiter = null
          resolve()
        }
      })

    const onSyncEvent = (event: Event) => {
      const detail = (event as CustomEvent<{ type?: string }>).detail
      if (detail?.type === 'desktop_job') {
        setTimeout(() => wakeWaiter?.(), 50)
      }
    }
    if (typeof window !== 'undefined') {
      window.addEventListener('msm:sync-event', onSyncEvent)
    }

    async function schleife() {
      if (laeuft.current) {
        return
      }
      laeuft.current = true
      try {
        while (!gestoppt) {
          const rlWait = getRateLimitRemainingMs()
          if (rlWait > 0) {
            await warten(rlWait + 250)
            continue
          }
          try {
            const auftrag = await naechsterAuftrag()
            fehlschlaege = 0
            if (auftrag) {
              await abarbeiten(auftrag)
              // Sofort weiterfragen: eine Runde besteht oft aus mehreren
              // Aufträgen, und der Lauf wartet auf den letzten davon.
              continue
            }
          } catch {
            // Panel nicht erreichbar, Sitzung abgelaufen, Netz weg. Kein
            // Grund aufzugeben — nur ein Grund, seltener zu fragen.
            fehlschlaege += 1
          }
          const basisPause = fehlschlaege >= RUHE_NACH
            ? RUHE_MS
            : getIsLiveConnected()
              ? SSE_TAKT_MS
              : FALLBACK_TAKT_MS
          const pause = Math.max(basisPause, getRateLimitRemainingMs())
          await warten(pause)
        }
      } finally {
        laeuft.current = false
      }
    }

    void schleife()
    return () => {
      gestoppt = true
      wakeWaiter?.()
      if (typeof window !== 'undefined') {
        window.removeEventListener('msm:sync-event', onSyncEvent)
      }
    }
  }, [aktiv])

  return offeneUebernahme
}

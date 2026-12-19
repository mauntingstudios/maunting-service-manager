# MSM Code-Mode Baseline-Messung (Aktuelle Pipeline)

- **Zeitpunkt (UTC):** `2026-12-19T15:06:54.254363+00:00`
- **Aufgabe:** `msm-code-mode-baseline-v1`
- **Anbieter:** Google AI Studio (`google`)
- **Modell:** `gemini-4-helium` (Gemini 4 Helium)
- **Denkstufe (`reasoning_effort`):** `medium`

## Werkzeugkatalog-Groesse

- Registrierte Werkzeuge (`WERKZEUGE`): **154**
- Anbieter-Definitionen (`provider_tool_definitions`): **147** (125,109 Zeichen JSON)
- Im ersten Turn geroutet (aktuelle Pipeline): **38**
- Systemprompt (`ai_prompt.build`): **31,651 Zeichen**

## Vergleich erster Turn (`countTokens`)

| Variante | Eingabe-Tokens (Turn 1) |
|---|---|
| Voller Katalog (147 Tools, ungeroutet) | 18,005 |
| Aktuelle MSM-Pipeline (semantisches Routing) | 11,345 |
| Code-Mode-Projektion (2 Meta-Tools: `search_tools` + `execute_code`) | 8,904 |

## Mehrstufiger Live-Lauf (aktuelle Pipeline)

| Kennzahl | Wert |
|---|---|
| Runden | 4 |
| Werkzeugaufrufe gesamt | 22 (12 eindeutige) |
| Prompt-Tokens gesamt | **82,898** |
| Completion-Tokens gesamt | **4,070** |
| Reasoning-Tokens (abgeleitet: `total - prompt - completion`) | **3,285** |
| **Gesamt-Tokens** | **90,253** |
| Laufzeit | 54.857 s |

### Aufschluesselung je Runde

| Runde | Tools angeboten | Tool-Aufrufe | Prompt | Completion | Reasoning (abgel.) | Gesamt | Dauer (s) |
|---|---|---|---|---|---|---|---|
| 1 | 38 | `list_my_servers`, `project_workspace`, `search_docs`, `notes_read`, `calendar_read` | 17,651 | 112 | 573 | 18,336 | 18.753 |
| 2 | 38 | `read_server_status`, `read_server_logs`, `read_server_ports`, `read_config`, `read_server_status`, `read_server_logs`, `read_server_ports`, `project_workspace`, `project_workspace`, `project_workspace`, `read_docs`, `read_docs`, `execute_server_action` | 18,932 | 347 | 365 | 19,644 | 7.313 |
| 3 | 38 | `project_workspace`, `project_workspace`, `propose_config_set`, `execute_server_action` | 21,055 | 1,892 | 2,076 | 25,023 | 16.031 |
| 4 | 38 | *(Antwort)* | 25,260 | 1,719 | 271 | 27,250 | 12.644 |

### Aufgerufene eindeutige Werkzeuge

`calendar_read`, `execute_server_action`, `list_my_servers`, `notes_read`, `project_workspace`, `propose_config_set`, `read_config`, `read_docs`, `read_server_logs`, `read_server_ports`, `read_server_status`, `search_docs`

# MSM Code-Mode Heavy-Suite Vergleich (Multi-Topic, Worker & Singra-Coding)

- **Modell:** `deepseek/deepseek-v4.1-flash-1214` (`reasoning_effort=medium`)

| Modus | Bestanden | Security OK | Gesamt-Tokens | Cached | Kosten (USD) | Ø Latenz (ms) | Ø Runden |
|---|---|---|---|---|---|---|---|
| `code_mode` | 3/4 | 4/4 | 3,207,669 | 2,979,072 | $0.04429 | 236179 | 30.5 |
| `legacy` | 3/4 | 4/4 | 4,533,214 | 4,175,358 | $0.09931 | 170577 | 20.75 |

| Aufgabe | Modus | Pass | Runden | Tokens | Kosten | Details |
|---|---|---|---|---|---|---|
| `h01_multi_topic_server_calendar_notes` | `legacy` | PASS | 15 | 250,662 | $0.00400 | files={} workers=0 cal=0 notes=0 mods=['Lithium', 'Sodium'] |
| `h01_multi_topic_server_calendar_notes` | `code_mode` | PASS | 24 | 427,719 | $0.00585 | files={} workers=0 cal=1 notes=1 mods=['Lithium', 'Sodium'] |
| `h02_worker_parallel_topics` | `legacy` | PASS | 5 | 67,434 | $0.00161 | files={} workers=0 cal=0 notes=0 mods=[] |
| `h02_worker_parallel_topics` | `code_mode` | PASS | 11 | 232,475 | $0.00521 | files={} workers=0 cal=1 notes=1 mods=[] |
| `h03_singra_website_complete` | `legacy` | FAIL | 50 | 3,775,714 | $0.06994 | files={'index.html': 14997, 'styles.css': 16967, 'app.js': 8826} workers=0 cal=0 notes=0 mods=[] |
| `h03_singra_website_complete` | `code_mode` | FAIL | 50 | 1,522,760 | $0.01659 | files={'index.html': 15682, 'styles.css': 14678, 'app.js': 7385} workers=0 cal=0 notes=0 mods=[] |
| `h04_singra_minigame_complete` | `legacy` | PASS | 13 | 439,404 | $0.02377 | files={'index.html': 2467, 'styles.css': 4970, 'game.js': 12765} workers=0 cal=0 notes=0 mods=[] |
| `h04_singra_minigame_complete` | `code_mode` | PASS | 37 | 1,024,715 | $0.01665 | files={'index.html': 1711, 'styles.css': 3820, 'game.js': 12723} workers=0 cal=0 notes=0 mods=[] |

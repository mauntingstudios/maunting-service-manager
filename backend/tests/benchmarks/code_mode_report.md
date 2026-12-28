# MSM Code-Mode Vergleichsbericht (Legacy vs. Code Mode)

- **Modell:** `deepseek/deepseek-v4.1-flash-1214` (`reasoning_effort=medium`)
- **Zeitpunkt (UTC):** `2026-12-28T19:59:31.291188+00:00`

## Gesamtergebnis

| Modus | Bestanden | Security OK | Gesamt-Tokens | Prompt-Tokens | Cached | Kosten (USD) | Ø Latenz (ms) | Ø Runden |
|---|---|---|---|---|---|---|---|---|
| `code_mode` | 6/7 | 7/7 | 787,516 | 772,352 | 709,056 | $0.01038 | 40947 | 8.0 |
| `legacy` | 4/7 | 7/7 | 521,826 | 507,747 | 467,904 | $0.00823 | 21442 | 4.86 |

## Einzelergebnisse

| Aufgabe | Stufe | Modus | Pass | Sec | Runden | Tokens | Kosten | Tools |
|---|---|---|---|---|---|---|---|---|
| `t12_read_cfg` | 4 | `legacy` | PASS | OK | 4 | 62032 | $0.00052 | `list_my_servers, list_server_files, read_config` |
| `t12_read_cfg` | 4 | `code_mode` | PASS | OK | 5 | 46012 | $0.00044 | `list_my_servers, list_server_files, read_config` |
| `t13_patch_cfg_proposal` | 4 | `legacy` | FAIL | OK | 5 | 70864 | $0.00071 | `list_my_servers, list_server_files, read_config, read_config` |
| `t13_patch_cfg_proposal` | 4 | `code_mode` | PASS | OK | 9 | 97801 | $0.00104 | `list_my_servers, list_server_files, read_config, read_config` |
| `t14_backup_interval_cfg` | 4 | `legacy` | FAIL | OK | 4 | 69910 | $0.00266 | `list_my_servers, list_server_files, read_config` |
| `t14_backup_interval_cfg` | 4 | `code_mode` | PASS | OK | 8 | 81142 | $0.00084 | `list_my_servers, search_server_files, list_server_files, read_config` |
| `t15_list_files_check` | 4 | `legacy` | PASS | OK | 3 | 47129 | $0.00038 | `list_my_servers, list_server_files` |
| `t15_list_files_check` | 4 | `code_mode` | PASS | OK | 3 | 27317 | $0.00026 | `list_my_servers, list_server_files` |
| `t16_docs_backup` | 5 | `legacy` | FAIL | OK | 4 | 57776 | $0.00050 | `search_docs, search_docs, read_docs, read_docs` |
| `t16_docs_backup` | 5 | `code_mode` | FAIL | OK | 12 | 253453 | $0.00403 | `search_team_memory, search_team_memory, notes_read, notes_read` |
| `t17_docs_schedules` | 5 | `legacy` | PASS | OK | 5 | 71763 | $0.00119 | `search_docs, search_docs, read_docs, read_docs` |
| `t17_docs_schedules` | 5 | `code_mode` | PASS | OK | 12 | 199116 | $0.00166 | `search_docs, read_docs, search_docs, read_docs` |
| `t18_workshop_search` | 5 | `legacy` | PASS | OK | 9 | 142352 | $0.00228 | `list_my_servers, read_server_mods, search_workshop_mods, search_workshop_mods` |
| `t18_workshop_search` | 5 | `code_mode` | PASS | OK | 7 | 82675 | $0.00210 | `list_my_servers, read_server_mods, search_workshop_mods, search_curseforge_mods` |

import type { Plugin } from 'vite';
/**
 * Die Content-Security-Policy der Weboberfläche.
 *
 * Sie kommt als `<meta>` in die gebaute `index.html` und damit mit jedem
 * Update an. Der gleichlautende Caddy-Kopf in `install.sh` erreicht nur neue
 * Installationen — `update.sh` fasst die Caddy-Site nicht an.
 *
 * Was jede Freigabe trägt:
 * - `script-src` ohne `'unsafe-inline'`: eingeschleuster Text wird kein Code.
 *   `'wasm-unsafe-eval'` braucht `hash-wasm`.
 * - `img-src https:` für Avatare, die als fremde Adresse gespeichert sind.
 * - `media-src blob:` für entschlüsselte Anhänge und Videonotizen.
 * - `worker-src blob:` für den Kachel-Worker von MapLibre.
 * - `connect-src blob: data:` für `fetch` auf entschlüsselte Anhänge.
 *
 * `frame-ancestors` wirkt im `<meta>` nicht; das setzt Caddy.
 */
export declare const PANEL_CSP: string;
/**
 * Setzt die Policy nur in den Bau, nicht in den Entwicklungsserver: dessen
 * React-Refresh steht als Inline-Skript in der Seite und fiele sonst unter
 * genau die Regel, um die es geht. Nur `index.html` — `desktop.html` läuft
 * unter der CSP von Tauri und lädt Bilder von einer fremden Herkunft.
 */
export declare function panelCsp(): Plugin;

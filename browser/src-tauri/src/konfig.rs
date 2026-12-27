//! Die Gerätekonfiguration des Browsers: was Rust selbst braucht.
//!
//! Hier steht nur, was die native Seite liest (Panel-Adresse, Schild,
//! Download-Ordner). Darstellung, Suchmaschine und Startseite bleiben in der
//! Oberfläche. Kein Token, kein Geheimnis: das Refresh-Token liegt im
//! Schlüsselbund (Crate `schluesselfach`), das Access-Token nur im Speicher der
//! Oberfläche.
//!
//! Die Befehle heißen wie in MSS (`konfig_laden`, `konfig_aendern`), damit die
//! geteilten Bausteine der Oberfläche (Kopplung, Transport) hier unverändert
//! laufen.

use std::fs;
use std::path::PathBuf;
use std::sync::Mutex;

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Manager, State};

const DATEI: &str = "msb_konfig.json";

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct Konfig {
    /// Adresse der Panel-API. `None`, solange der Browser nicht gekoppelt ist.
    pub backend_url: Option<String>,
    /// Eine Kopplung wurde abgeschlossen.
    pub eingerichtet: bool,
    /// Werbe- und Trackerfilter an.
    pub schild_aktiv: bool,
    /// Hosts, auf denen der Filter pausiert.
    pub schild_ausnahmen: Vec<String>,
    /// Zielordner für Downloads. `None` = Download-Ordner des Systems.
    pub download_ordner: Option<String>,
    /// Vor jedem Download fragen, wohin die Datei soll.
    pub download_fragen: bool,
    /// Optionales Download-Tempolimit in KB/s (0 = unbegrenzt).
    pub download_limit_kbs: u64,
    /// Maximale parallele Segmente pro Download (1–8, Vorgabe 4).
    pub download_segmente: u8,
    /// Cookies, Cache und Website-Daten beim Schließen löschen.
    pub vergessen_beim_schliessen: bool,
    /// Hardwarebeschleunigung (GPU) für Webseiten und Oberfläche nutzen.
    pub hardwarebeschleunigung: bool,
    /// Ob fremde Audioquellen während aktiver Mikrofonnutzung abgesenkt werden.
    pub audio_ducking_aktiv: bool,
    /// Stärke der Audio-Absenkung in Prozent (10–90, Vorgabe 60 = 40 % Restlautstärke).
    pub audio_ducking_prozent: u8,
}

impl Default for Konfig {
    fn default() -> Self {
        Self {
            backend_url: None,
            eingerichtet: false,
            schild_aktiv: true,
            schild_ausnahmen: Vec::new(),
            download_ordner: None,
            download_fragen: false,
            download_limit_kbs: 0,
            download_segmente: 4,
            vergessen_beim_schliessen: false,
            hardwarebeschleunigung: true,
            audio_ducking_aktiv: true,
            audio_ducking_prozent: audio_ducking::PROZENT_STANDARD,
        }
    }
}

/// Die geladene Konfiguration, damit Schild und Downloads nicht bei jeder
/// Anfrage die Datei lesen.
#[derive(Default)]
pub struct KonfigZustand(pub Mutex<Konfig>);

fn pfad(app: &AppHandle) -> Result<PathBuf, String> {
    let ordner = app
        .path()
        .app_config_dir()
        .map_err(|e| format!("Konfigurationsordner unbekannt: {e}"))?;
    fs::create_dir_all(&ordner).map_err(|e| format!("Konfigurationsordner nicht anlegbar: {e}"))?;
    Ok(ordner.join(DATEI))
}

/// Liest die Datei. Fehlt sie oder ist sie kaputt, gilt der Standard: eine
/// unlesbare Konfiguration soll den Browser nicht am Start hindern.
///
/// Steht darin mehr, als `Konfig` kennt, wird sie gleich neu geschrieben. Die
/// erste Fassung des Browsers legte dort das Access-Token im Klartext ab; ohne
/// das Neuschreiben bliebe es in der Datei liegen.
pub(crate) fn aus_wert(roh: &serde_json::Value) -> Konfig {
    let mut konfig: Konfig = serde_json::from_value(roh.clone()).unwrap_or_default();
    konfig.audio_ducking_prozent = audio_ducking::prozent_klemmen(konfig.audio_ducking_prozent);
    konfig.download_segmente = konfig.download_segmente.clamp(1, crate::downloads::manager::SEGMENTE_MAX);
    konfig
}

pub fn laden(app: &AppHandle) -> Konfig {
    let Ok(p) = pfad(app) else {
        return Konfig::default();
    };
    let Some(roh) = fs::read_to_string(&p).ok().and_then(|i| serde_json::from_str::<serde_json::Value>(&i).ok()) else {
        return Konfig::default();
    };
    let konfig = aus_wert(&roh);
    if hat_fremde_felder(&roh) {
        if let Err(fehler) = speichern(app, &konfig) {
            eprintln!("[MSB] Alte Konfiguration nicht bereinigt: {fehler}");
        }
    }
    konfig
}

/// Liest `hardwarebeschleunigung` vor dem Aufbau der Tauri-Fenster aus dem
/// Plattform-Konfigurationsordner, damit `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS`
/// schon für `main` und `kontextmenue` konsistent gesetzt ist.
#[cfg(windows)]
pub fn hardwarebeschleunigung_vor_start(identifier: &str) -> bool {
    let Some(basis) = std::env::var_os("APPDATA").filter(|v| !v.is_empty()) else {
        return true;
    };
    hardwarebeschleunigung_aus_datei(&PathBuf::from(basis).join(identifier).join(DATEI))
}

#[cfg(any(windows, test))]
fn hardwarebeschleunigung_aus_datei(pfad: &std::path::Path) -> bool {
    let Some(roh) = fs::read_to_string(pfad).ok().and_then(|i| serde_json::from_str::<serde_json::Value>(&i).ok()) else {
        return true;
    };
    aus_wert(&roh).hardwarebeschleunigung
}

fn hat_fremde_felder(roh: &serde_json::Value) -> bool {
    let bekannt = serde_json::to_value(Konfig::default()).unwrap_or_default();
    match (roh.as_object(), bekannt.as_object()) {
        (Some(roh), Some(bekannt)) => roh.keys().any(|k| !bekannt.contains_key(k)),
        _ => true,
    }
}

fn speichern(app: &AppHandle, konfig: &Konfig) -> Result<(), String> {
    let json = serde_json::to_string_pretty(konfig).map_err(|e| e.to_string())?;
    crate::datei::ersetzen(&pfad(app)?, json).map_err(|e| format!("Konfiguration nicht schreibbar: {e}"))
}

const LOKALE_HOSTS: [&str; 3] = ["localhost", "127.0.0.1", "[::1]"];

/// Dieselbe Regel wie in MSS: `https://` ist Pflicht, `http://` nur auf dem
/// eigenen Rechner. Über diese Adresse gehen Kopplungscode und Refresh-Token.
pub fn backend_url_verboten(url: &str) -> Option<String> {
    let Ok(geparst) = url::Url::parse(url) else {
        return Some("Die Adresse ist keine gültige URL.".into());
    };
    if !geparst.username().is_empty() || geparst.password().is_some() {
        return Some("Die Adresse darf keine Zugangsdaten enthalten.".into());
    }
    match geparst.scheme() {
        "https" => None,
        "http" => {
            let host = geparst.host_str().unwrap_or_default();
            if LOKALE_HOSTS.contains(&host) {
                None
            } else {
                Some("Die Panel-Adresse muss mit https:// beginnen.".into())
            }
        }
        _ => Some("Die Panel-Adresse muss mit https:// beginnen.".into()),
    }
}

/// Mischt einzelne Felder in die Konfiguration. Unbekannte Felder werden
/// abgewiesen statt still übergangen: ein Tippfehler in der Oberfläche soll
/// auffallen.
pub fn felder_einmischen(basis: &Konfig, felder: serde_json::Value) -> Result<Konfig, String> {
    let serde_json::Value::Object(felder) = felder else {
        return Err("Erwartet wurde ein Objekt mit Feldern.".into());
    };
    let mut wert = serde_json::to_value(basis).map_err(|e| e.to_string())?;
    let ziel = wert.as_object_mut().expect("Konfig ist ein Objekt");
    for (name, neu) in felder {
        if !ziel.contains_key(&name) {
            return Err(format!("Unbekanntes Konfigurationsfeld: {name}"));
        }
        ziel.insert(name, neu);
    }
    let mut konfig: Konfig = serde_json::from_value(wert).map_err(|e| e.to_string())?;
    if let Some(url) = konfig.backend_url.as_deref() {
        let url = url.trim().trim_end_matches('/').to_string();
        if let Some(grund) = backend_url_verboten(&url) {
            return Err(grund);
        }
        konfig.backend_url = Some(url);
    }
    konfig.schild_ausnahmen = konfig
        .schild_ausnahmen
        .iter()
        .map(|h| h.trim().to_lowercase())
        .filter(|h| !h.is_empty())
        .collect();
    konfig.schild_ausnahmen.sort();
    konfig.schild_ausnahmen.dedup();
    konfig.audio_ducking_prozent = audio_ducking::prozent_klemmen(konfig.audio_ducking_prozent);
    konfig.download_segmente = konfig.download_segmente.clamp(1, crate::downloads::manager::SEGMENTE_MAX);
    Ok(konfig)
}

#[tauri::command(async)]
pub fn konfig_laden(app: AppHandle) -> Konfig {
    // Immer die Datei: der Zustand daneben entsteht erst im Setup des
    // Programms, die Oberflaeche fragt aber schon beim Laden nach der
    // Panel-Adresse (`__MSM_API_URL` in `browser/main.tsx`). Aus dem
    // Zustand kam dann der leere Standard, die Adresse blieb leer und der
    // Refresh ging an die eigene Herkunft (404) — die Sitzung kam nach einem
    // Neustart nie wieder, ohne dass die Oberflaeche es zeigte (bis 12.12.2026).
    laden(&app)
}

#[tauri::command(async)]
pub fn konfig_aendern(
    app: AppHandle,
    zustand: State<'_, KonfigZustand>,
    felder: serde_json::Value,
) -> Result<Konfig, String> {
    let mut aktuell = zustand.0.lock().unwrap();
    let neu = felder_einmischen(&aktuell, felder)?;
    speichern(&app, &neu)?;
    crate::schild::konfig_uebernehmen(&neu);
    let schild_anders = neu.schild_aktiv != aktuell.schild_aktiv || neu.schild_ausnahmen != aktuell.schild_ausnahmen;
    *aktuell = neu.clone();
    drop(aktuell);
    // Erst nach dem Lösen der Sperre: das wartet auf den UI-Faden.
    if schild_anders {
        crate::tabs::cookies_erneuern(&app);
    }
    Ok(neu)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn panel_adresse_nur_mit_tls_oder_lokal() {
        assert!(backend_url_verboten("https://panel.example.com").is_none());
        assert!(backend_url_verboten("http://localhost:8000").is_none());
        assert!(backend_url_verboten("http://127.0.0.1:8000").is_none());
        assert!(backend_url_verboten("http://panel.example.com").is_some());
        assert!(backend_url_verboten("http://localhost@fremd.example").is_some());
        assert!(backend_url_verboten("ftp://panel.example.com").is_some());
        assert!(backend_url_verboten("kein link").is_some());
    }

    #[test]
    fn einmischen_setzt_nur_bekannte_felder() {
        let basis = Konfig::default();
        let neu = felder_einmischen(&basis, json!({"backend_url": "https://p.example/", "eingerichtet": true})).unwrap();
        assert_eq!(neu.backend_url.as_deref(), Some("https://p.example"));
        assert!(neu.eingerichtet);
        assert!(felder_einmischen(&basis, json!({"access_token": "x"})).is_err());
        assert!(felder_einmischen(&basis, json!({"backend_url": "http://fremd.example"})).is_err());
    }

    #[test]
    fn ausnahmen_werden_bereinigt() {
        let neu = felder_einmischen(
            &Konfig::default(),
            json!({"schild_ausnahmen": [" Heise.de ", "heise.de", ""]}),
        )
        .unwrap();
        assert_eq!(neu.schild_ausnahmen, vec!["heise.de".to_string()]);
    }

    #[test]
    fn alte_datei_mit_unbekannten_feldern_bleibt_lesbar() {
        // Die erste Fassung schrieb `access_token` und weitere Felder in die
        // Datei. Gelesen werden nur noch die bekannten, das Token fällt weg.
        let alt = r#"{"backend_url":null,"access_token":"geheim","adblock_aktiv":true}"#;
        let k: Konfig = serde_json::from_str(alt).unwrap();
        assert_eq!(k, Konfig::default());
        // … und die Datei wird beim Laden neu geschrieben, damit das Token
        // nicht in ihr liegen bleibt.
        assert!(hat_fremde_felder(&serde_json::from_str(alt).unwrap()));
        assert!(!hat_fremde_felder(&serde_json::to_value(Konfig::default()).unwrap()));
    }

    #[test]
    fn ducking_vorgaben_und_klemmung_gelten_fuer_laden_und_einmischen() {
        let standard = Konfig::default();
        assert!(standard.audio_ducking_aktiv);
        assert_eq!(standard.audio_ducking_prozent, audio_ducking::PROZENT_STANDARD);

        let alt = aus_wert(&json!({"eingerichtet": true}));
        assert!(alt.audio_ducking_aktiv);
        assert_eq!(alt.audio_ducking_prozent, audio_ducking::PROZENT_STANDARD);

        assert_eq!(aus_wert(&json!({"audio_ducking_prozent": 4})).audio_ducking_prozent, 10);
        assert_eq!(aus_wert(&json!({"audio_ducking_prozent": 99})).audio_ducking_prozent, 90);

        let neu = felder_einmischen(
            &standard,
            json!({"audio_ducking_aktiv": false, "audio_ducking_prozent": 0}),
        )
        .unwrap();
        assert!(!neu.audio_ducking_aktiv);
        assert_eq!(neu.audio_ducking_prozent, 10);

        let hoch = felder_einmischen(&neu, json!({"audio_ducking_prozent": 120})).unwrap();
        assert_eq!(hoch.audio_ducking_prozent, 90);
    }

    #[test]
    fn liest_hardwarebeschleunigung_vor_start_mit_standard_true() {
        let pfad = std::env::temp_dir().join(format!("msb-konfig-gpu-{}.json", std::process::id()));
        let _ = fs::remove_file(&pfad);
        assert!(hardwarebeschleunigung_aus_datei(&pfad));
        fs::write(&pfad, r#"{"hardwarebeschleunigung":false}"#).unwrap();
        assert!(!hardwarebeschleunigung_aus_datei(&pfad));
        let _ = fs::remove_file(&pfad);
    }
}

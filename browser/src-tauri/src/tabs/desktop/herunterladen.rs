//! Downloads eines Tabs: die Datei lädt in die Quarantäne, auf Wunsch kommt
//! vorher der Speicherdialog, nach dem Laden prüft der Virenschutz, und erst
//! dann liegt sie am Ziel (`crate::downloads`). Edge zeigt keine eigene Leiste.
//!
//! Wie unter Android (`Herunterladen.kt`) laufen je Tab höchstens [`JE_TAB`]
//! Downloads zugleich, und auf dem Laufwerk der Quarantäne bleibt [`RESERVE`]
//! frei; bis 10.10.2026 füllte ein endloser Download die Platte.
//!
//! Der Speicherdialog läuft außerhalb des UI-Fadens. Bis er zurückkommt, hält
//! ein Deferral den Download an; Ereignisargumente und Deferral warten in
//! `OFFEN`, weil WebView2-Objekte den UI-Faden nicht verlassen dürfen.

use std::cell::{Cell, RefCell};
use std::collections::{HashMap, HashSet};
use std::rc::Rc;
use std::time::{Duration, Instant};
use std::path::PathBuf;

use tauri::{AppHandle, Manager};
use tauri_plugin_dialog::DialogExt;
use webview2_com::Microsoft::Web::WebView2::Win32::*;
use webview2_com::{
    BytesReceivedChangedEventHandler, DownloadStartingEventHandler,
    IsDefaultDownloadDialogOpenChangedEventHandler, SaveFileSecurityCheckStartingEventHandler, StateChangedEventHandler,
};
use windows::core::{Interface, HSTRING};

use super::webview2::text;
use crate::downloads::manager::RatenMesser;
use crate::downloads::{self, manager, pruefung, quarantaene};
use crate::konfig::KonfigZustand;
use crate::tabs::{melden, DownloadStand, TabEreignis};

/// Höchstens so viele Downloads je Tab zugleich, wartende Speicherdialoge mitgezählt.
const JE_TAB: usize = 10;
/// So viel bleibt auf dem Laufwerk der Quarantäne mindestens frei.
const RESERVE: u64 = 512 << 20;
/// Der freie Platz wird alle so viele Bytes neu gemessen, nicht bei jedem Ereignis.
const MESSEN_ALLE: i64 = 8 << 20;

/// Bleibt nach `noch` weiteren Bytes die Reserve frei?
fn passt(frei: u64, noch: u64) -> bool {
    frei.saturating_sub(noch) >= RESERVE
}

#[derive(Clone)]
struct Lauf {
    tab: String,
    /// Aus einem privaten Tab: die Datei nennt ihre Adresse nicht (`pruefung`).
    privat: bool,
    nr: u64,
    url: String,
    name: String,
    /// Im Speicherdialog gewählt; sonst der Download-Ordner.
    gewaehlt: Option<PathBuf>,
}

impl Lauf {
    fn melden(&self, app: &AppHandle, stand: DownloadStand, datei: Option<String>) {
        melden(app, TabEreignis::Download { id: self.tab.clone(), nr: self.nr, stand, url: self.url.clone(), datei });
    }
}

struct Offen {
    args: ICoreWebView2DownloadStartingEventArgs,
    deferral: ICoreWebView2Deferral,
    lauf: Lauf,
}

#[derive(Clone)]
struct Vorab {
    nr: u64,
    url: String,
    name: String,
}

/// Dateinamensendungen, die im Browser praktisch immer als Dateidownload und
/// nicht als Webseite gerendert werden. Erlaubt sofortige Rückmeldung schon
/// beim Klick, bevor langsame Server ihre HTTP-Antwortheader senden.
const DIREKTE_DOWNLOAD_ENDUNGEN: &[&str] = &[
    ".zip", ".7z", ".rar", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".zst",
    ".exe", ".msi", ".msix", ".appx", ".iso", ".img", ".dmg", ".pkg",
    ".deb", ".rpm", ".apk", ".aab", ".bin", ".nupkg", ".vsix",
];

fn hex_nibble(b: u8) -> Option<u8> {
    match b {
        b'0'..=b'9' => Some(b - b'0'),
        b'a'..=b'f' => Some(b - b'a' + 10),
        b'A'..=b'F' => Some(b - b'A' + 10),
        _ => None,
    }
}

fn pfadsegment_dekodieren(roh: &str) -> String {
    let mit_leer = roh.replace('+', " ");
    let mut bytes = Vec::with_capacity(mit_leer.len());
    let b = mit_leer.as_bytes();
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'%' && i + 2 < b.len() {
            if let (Some(hi), Some(lo)) = (hex_nibble(b[i + 1]), hex_nibble(b[i + 2])) {
                bytes.push((hi << 4) | lo);
                i += 3;
                continue;
            }
        }
        bytes.push(b[i]);
        i += 1;
    }
    String::from_utf8_lossy(&bytes).into_owned()
}

pub(super) fn dateiname_aus_url(url: &str) -> Option<String> {
    let parsed = url::Url::parse(url).ok()?;
    if !matches!(parsed.scheme(), "http" | "https") {
        return None;
    }
    let letztes = parsed.path_segments()?.filter(|s| !s.is_empty()).next_back()?;
    let dekodiert = pfadsegment_dekodieren(letztes);
    let sauber = downloads::sicherer_name(&dekodiert);
    (!sauber.is_empty() && sauber != "download").then_some(sauber)
}

pub(super) fn ist_direkter_download_pfad(url: &str) -> bool {
    let Some(name) = dateiname_aus_url(url) else { return false };
    let klein = name.to_ascii_lowercase();
    DIREKTE_DOWNLOAD_ENDUNGEN.iter().any(|endung| klein.ends_with(endung))
}

thread_local! {
    static OFFEN: RefCell<HashMap<u64, Offen>> = RefCell::new(HashMap::new());
    /// Downloads, die bereits bei `NavigationStarting` anhand einer eindeutigen
    /// Archiv-/Installer-URL vorgemerkt wurden, bis `DownloadStarting` übernimmt.
    static VORAB: RefCell<HashMap<String, Vorab>> = RefCell::new(HashMap::new());
    /// Laufende Downloads je Tab.
    static LAUFEND: RefCell<HashMap<String, usize>> = RefCell::new(HashMap::new());
    /// Laufende WebView2-Vorgänge je Download-`nr`, für `abbrechen`. Sie
    /// gehören der Umgebung, nicht dem Tab: ein geschlossener Tab bricht
    /// seinen Download nicht ab. Nur auf dem UI-Faden.
    static VORGAENGE: RefCell<HashMap<u64, ICoreWebView2DownloadOperation>> = RefCell::new(HashMap::new());
    /// Ein geschlossener Tab bleibt unsichtbar am Leben, bis auch sein letzter
    /// Download endet. Nur die DownloadOperation zu halten reicht nicht:
    /// Controller.Close() kappt deren Rückrufe, obwohl die Datei weiterlädt.
    static VERBORGEN: RefCell<HashMap<String, Vec<ICoreWebView2Controller>>> = RefCell::new(HashMap::new());
    /// Downloads, deren Abbruch der Nutzer angestoßen hat (`abbrechen`).
    static NUTZER_ABBRUCH: RefCell<HashSet<u64>> = RefCell::new(HashSet::new());
    /// Downloads, die nahtlos an den segmentierten Manager übergeben wurden;
    /// das Abbruch-Ereignis des abgelösten WebView2-Vorgangs wird unterdrückt.
    static UEBERNOMMEN: RefCell<HashSet<u64>> = RefCell::new(HashSet::new());
    /// Zeitpunkt des letzten Download-Starts je Tab (für `ist_download_navigation`).
    static LETZTER_DOWNLOAD: RefCell<HashMap<String, Instant>> = RefCell::new(HashMap::new());
}

/// Wahr, wenn für diesen Tab gerade ein Download vorgemerkt ist oder erst vor
/// wenigen Sekunden gestartet wurde. Unterdrückt falsche „Verbindung fehlgeschlagen“-
/// Fehlerseiten während WebView2 eine Navigation in einen Download umschaltet.
pub(super) fn ist_download_navigation(tab: &str) -> bool {
    if VORAB.with(|v| v.borrow().contains_key(tab)) {
        return true;
    }
    LETZTER_DOWNLOAD.with(|l| {
        l.borrow()
            .get(tab)
            .is_some_and(|t| t.elapsed() < Duration::from_secs(4))
    })
}

fn markiere_download_navigation(tab: &str) {
    LETZTER_DOWNLOAD.with(|l| {
        l.borrow_mut().insert(tab.to_string(), Instant::now());
    });
}

fn anzahl(tab: &str) -> usize {
    let laufend = LAUFEND.with(|l| l.borrow().get(tab).copied().unwrap_or(0));
    let wartend = OFFEN.with(|o| o.borrow().values().filter(|x| x.lauf.tab == tab).count());
    let vorab = VORAB.with(|v| usize::from(v.borrow().contains_key(tab)));
    laufend + wartend + vorab
}

pub(super) fn laeuft(tab: &str) -> bool {
    anzahl(tab) > 0
}

/// Der Browserprozess ist beendet: laufende Downloads sind es auch. Zähler
/// und Register fallen mit, sonst nimmt ein Tab nach dem Neuaufbau keinen
/// Download mehr an (`JE_TAB`). Halbe Dateien in der Quarantäne räumt der
/// nächste Start (`quarantaene::beim_start`). UI-Faden.
pub(super) fn verwerfen() {
    OFFEN.with(|o| o.borrow_mut().clear());
    VORAB.with(|v| v.borrow_mut().clear());
    LAUFEND.with(|l| l.borrow_mut().clear());
    VORGAENGE.with(|v| v.borrow_mut().clear());
    VERBORGEN.with(|v| v.borrow_mut().clear());
    NUTZER_ABBRUCH.with(|n| n.borrow_mut().clear());
    UEBERNOMMEN.with(|u| u.borrow_mut().clear());
    LETZTER_DOWNLOAD.with(|l| l.borrow_mut().clear());
}

/// UI-Faden beim Beenden der App: schließt auch alle versteckten Download-Controller,
/// damit WebView2 Cookies und Profildaten sauber auf die Platte schreibt.
pub(super) unsafe fn alle_schliessen() {
    let verborgene: Vec<ICoreWebView2Controller> =
        VERBORGEN.with(|v| v.borrow_mut().drain().flat_map(|(_, l)| l).collect());
    for controller in verborgene {
        if let Err(e) = controller.Close() {
            eprintln!("[MSB] Verborgener Download-Tab beim Beenden nicht geschlossen: {e}");
        }
    }
    verwerfen();
}

/// Registriert einen offensichtlichen Dateidownload bereits bei `NavigationStarting`,
/// damit langsame Server (25+ s TTFB bis zu den HTTP-Antwortheadern) sofort sichtbares
/// Download-Feedback liefern. Gibt `true` zurück, wenn die URL als direkter Download
/// erkannt wurde (dann bleibt `tab.url` auf der Webseite, damit Neuladen sie nicht
/// erneut als Download anstößt).
pub(super) fn vorab_starten(app: &AppHandle, tab: &str, url: &str) -> bool {
    if !ist_direkter_download_pfad(url) {
        return false;
    }
    markiere_download_navigation(tab);
    if downloads::fragen(app) {
        return true;
    }
    let schon_gleich = VORAB.with(|v| v.borrow().get(tab).is_some_and(|e| e.url == url));
    if schon_gleich {
        return true;
    }
    if zu_viele(tab) {
        return true;
    }
    let nr = downloads::naechste_nr();
    let name = dateiname_aus_url(url).unwrap_or_else(|| "download".to_string());
    let eintrag = Vorab { nr, url: url.to_string(), name: name.clone() };
    // Ein bestehender Vorab-Eintrag wird NICHT als abgebrochen gemeldet, nur
    // weil der Nutzer auf der Seite weiterklickt.
    VORAB.with(|v| v.borrow_mut().insert(tab.to_string(), eintrag));
    melden(
        app,
        TabEreignis::Download {
            id: tab.to_string(),
            nr,
            stand: DownloadStand::Start,
            url: url.to_string(),
            datei: Some(name),
        },
    );
    true
}

/// Bereinigt eine Vorab-Vormerkung bei `NavigationCompleted`, falls `DownloadStarting`
/// sie nicht übernommen hat (z. B. Netzwerkfehler, Server liefert HTML oder Abbruch).
pub(super) fn vorab_beenden(app: &AppHandle, tab: &str, erfolg: bool, abgebrochen: bool) {
    let Some(eintrag) = VORAB.with(|v| v.borrow().get(tab).cloned()) else { return };
    if !erfolg && abgebrochen {
        // WebView2 meldet `OPERATION_CANCELED` oder `CONNECTION_ABORTED` beim
        // Umschalten einer Navigation auf einen Download oft vor `DownloadStarting`.
        // Karenzzeit 3 s statt 500 ms, damit langsame Server nicht vorschnell
        // als abgebrochen gelten.
        let (app2, tab2, nr) = (app.clone(), tab.to_string(), eintrag.nr);
        std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(3000));
            let app_ui = app2.clone();
            let _ = app2.run_on_main_thread(move || {
                let noch_offen = VORAB.with(|v| {
                    let mut m = v.borrow_mut();
                    if m.get(&tab2).is_some_and(|e| e.nr == nr) {
                        m.remove(&tab2)
                    } else {
                        None
                    }
                });
                if let Some(alt) = noch_offen {
                    melden(
                        &app_ui,
                        TabEreignis::Download {
                            id: tab2.clone(),
                            nr: alt.nr,
                            stand: DownloadStand::Abgebrochen,
                            url: alt.url,
                            datei: Some(alt.name),
                        },
                    );
                    freigeben(&app_ui, &tab2);
                }
            });
        });
        return;
    }
    VORAB.with(|v| v.borrow_mut().remove(tab));
    let stand = if erfolg { DownloadStand::Abgebrochen } else { DownloadStand::Fehler };
    melden(
        app,
        TabEreignis::Download {
            id: tab.to_string(),
            nr: eintrag.nr,
            stand,
            url: eintrag.url,
            datei: Some(eintrag.name),
        },
    );
    freigeben(app, tab);
}

fn zu_viele(tab: &str) -> bool {
    anzahl(tab) >= JE_TAB
}

/// UI-Faden: ein Tab darf verschwinden, sein Controller während eines Downloads nicht.
/// Gilt auch für das Popup einer Erweiterung und offene Speicherdialoge.
pub(super) unsafe fn schliessen(tab: &str, controller: ICoreWebView2Controller) {
    if laeuft(tab) {
        if let Err(e) = controller.SetIsVisible(false) {
            eprintln!("[MSB] Download-Tab nicht verborgen: {e}");
        }
        VERBORGEN.with(|v| v.borrow_mut().entry(tab.to_string()).or_default().push(controller));
    } else if let Err(e) = controller.Close() {
        eprintln!("[MSB] Download-Tab nicht geschlossen: {e}");
    }
}

/// Nicht im eigenen WebView2-Rückruf schließen. Von einem anderen Faden
/// eingereiht läuft dies erst nach dessen Rückkehr; auf dem UI-Faden würde
/// run_on_main_thread die Arbeit sofort verschachtelt ausführen (Regel 161).
fn freigeben(app: &AppHandle, tab: &str) {
    let (app, tab) = (app.clone(), tab.to_string());
    std::thread::spawn(move || {
        if let Err(e) = app.run_on_main_thread(move || {
            if !laeuft(&tab) {
                let controller = VERBORGEN.with(|v| v.borrow_mut().remove(&tab)).unwrap_or_default();
                for controller in controller {
                    unsafe {
                        if let Err(e) = controller.Close() {
                            eprintln!("[MSB] Download-Tab nicht freigegeben: {e}");
                        }
                    }
                }
            }
        }) {
            eprintln!("[MSB] Download-Tab nicht zur Freigabe eingereiht: {e}");
        }
    });
}

fn zaehlen(tab: &str, plus: bool) {
    LAUFEND.with(|l| {
        let mut l = l.borrow_mut();
        let n = l.entry(tab.to_string()).or_insert(0);
        *n = if plus { *n + 1 } else { n.saturating_sub(1) };
        if *n == 0 {
            l.remove(tab);
        }
    });
}

/// Die Laufzeit prüft vor dem Speichern ihre eigene **Dateityp-Richtlinie**,
/// sobald die Endung auf ihrer Liste gefährlicher Endungen steht (`.exe`,
/// `.msi`, `.bat` …). Diese Prüfung geht an den Einbetter (`SaveFileSecurityCheckStarting`).
///
/// Blieb sie unbeantwortet, kam kein Download zustande: `SetHandled(true)`
/// unterdrückt die Downloadleiste, in der die Standardwarnung erschiene.
/// Entweder stand die Datei bei 0 B und es floss kein einziges Byte, oder sie
/// lag vollständig in der Quarantäne und die Fertigmeldung kam nie — dann wurde
/// sie nie geprüft und nie abgelegt. In beiden Fällen erfuhr die Oberfläche
/// nichts, und der Eintrag hing, bis die App endete (bis 13.10.2026, belegt an
/// jedem `.exe`-Klick des Nutzers (`History`: `danger_type=1`, 0 Byte) und in
/// der Laufzeitprobe mit und ohne Antwort auf diese Frage).
///
/// Die Standardrichtlinie wird deshalb übersprungen; geprüft wird danach hier,
/// in der Quarantäne (`crate::downloads::pruefung`), bevor die Datei an ihr
/// Ziel wandert. Ohne `ICoreWebView2_26` (Laufzeit vor 130) bleibt es beim
/// bisherigen Verhalten.
unsafe fn dateityp_richtlinie(core: &ICoreWebView2) -> windows::core::Result<()> {
    let Ok(core26) = core.cast::<ICoreWebView2_26>() else { return Ok(()) };
    let mut token = 0i64;
    core26.add_SaveFileSecurityCheckStarting(
        &SaveFileSecurityCheckStartingEventHandler::create(Box::new(|_, args| {
            let Some(args) = args else { return Ok(()) };
            args.SetCancelSave(false)?;
            args.SetSuppressDefaultPolicy(true)?;
            Ok(())
        })),
        &mut token,
    )
}

/// Handled unterdrückt das normale Downloadfenster. Falls die Laufzeit es
/// dennoch öffnet (etwa per Browser-Kürzel), bleibt nur unsere Downloadliste.
unsafe fn ohne_downloadfenster(core: &ICoreWebView2) -> windows::core::Result<()> {
    let Ok(core9) = core.cast::<ICoreWebView2_9>() else { return Ok(()) };
    core9.CloseDefaultDownloadDialog()?;
    let mut token = 0i64;
    core9.add_IsDefaultDownloadDialogOpenChanged(
        &IsDefaultDownloadDialogOpenChangedEventHandler::create(Box::new(|sender, _| {
            let Some(core) = sender else { return Ok(()) };
            let core9 = core.cast::<ICoreWebView2_9>()?;
            let mut offen = windows::core::BOOL::default();
            core9.IsDefaultDownloadDialogOpen(&mut offen)?;
            if offen.as_bool() {
                core9.CloseDefaultDownloadDialog()?;
            }
            Ok(())
        })),
        &mut token,
    )
}

pub(super) unsafe fn anbinden(app: &AppHandle, id: &str, core: &ICoreWebView2, privat: bool) -> windows::core::Result<()> {
    let Ok(core4) = core.cast::<ICoreWebView2_4>() else { return Ok(()) };
    ohne_downloadfenster(core)?;
    dateityp_richtlinie(core)?;
    let (app, id) = (app.clone(), id.to_string());
    let mut token = 0i64;
    core4.add_DownloadStarting(
        &DownloadStartingEventHandler::create(Box::new(move |_, args| {
            let Some(args) = args else { return Ok(()) };
            args.SetHandled(true)?;
            let vorgang = args.DownloadOperation()?;
            let url = text(|p| vorgang.Uri(p));
            let vorschlag = PathBuf::from(text(|p| args.ResultFilePath(p)));
            let vorab = VORAB.with(|v| v.borrow_mut().remove(&id));
            markiere_download_navigation(&id);
            let lauf = Lauf {
                tab: id.clone(),
                privat,
                nr: vorab.as_ref().map(|v| v.nr).unwrap_or_else(downloads::naechste_nr),
                name: downloads::name_fuer(&url, &vorschlag),
                url,
                gewaehlt: None,
            };
            if zu_viele(&lauf.tab) {
                lauf.melden(&app, DownloadStand::Fehler, Some(lauf.name.clone()));
                return args.SetCancel(true);
            }
            if !downloads::fragen(&app) {
                starten(&app, &args, lauf)?;
            } else {
                let deferral = args.GetDeferral()?;
                let (nr, name) = (lauf.nr, lauf.name.clone());
                OFFEN.with(|o| o.borrow_mut().insert(nr, Offen { args, deferral, lauf }));
                fragen(&app, nr, name);
            }
            // Ein nur für den Download geöffnetes, leeres Popup-Fenster (`target="_blank"`)
            // wird automatisch geschlossen; `schliessen()` behält den Controller verborgen
            // in `VERBORGEN`, bis der Download endet.
            let leeres_popup = id.starts_with("tab-p")
                && super::NATIV.with(|n| {
                    let karte = n.borrow();
                    karte.len() > 1
                        && karte.get(&id).is_some_and(|t| {
                            let quelle = super::webview2::quelle(&t.core);
                            let mut zurueck = windows::core::BOOL::default();
                            let _ = t.core.CanGoBack(&mut zurueck);
                            (quelle.is_empty() || quelle == "about:blank") && !zurueck.as_bool()
                        })
                });
            if leeres_popup {
                melden(&app, TabEreignis::Schliessen { id: id.clone() });
            }
            Ok(())
        })),
        &mut token,
    )
}

fn fragen(app: &AppHandle, nr: u64, name: String) {
    let mut dialog = app.dialog().file().set_file_name(name).set_directory(downloads::ordner(app));
    if let Some(fenster) = app.get_webview_window("main") {
        dialog = dialog.set_parent(&fenster);
    }
    let app = app.clone();
    dialog.save_file(move |wahl| {
        let ziel = wahl.and_then(|p| p.into_path().ok());
        let app2 = app.clone();
        let _ = app.run_on_main_thread(move || entschieden(&app2, nr, ziel));
    });
}

/// UI-Faden: der Speicherdialog ist zu. Ohne Ziel fällt der Download weg.
fn entschieden(app: &AppHandle, nr: u64, ziel: Option<PathBuf>) {
    let Some(offen) = OFFEN.with(|o| o.borrow_mut().remove(&nr)) else { return };
    let tab = offen.lauf.tab.clone();
    unsafe {
        let _ = match ziel {
            Some(ziel) => starten(app, &offen.args, Lauf { gewaehlt: Some(ziel), ..offen.lauf }),
            None => offen.args.SetCancel(true),
        };
        let _ = offen.deferral.Complete();
    }
    freigeben(app, &tab);
}

fn blockiert(grund: COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON) -> bool {
    grund == COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_FILE_MALICIOUS
        || grund == COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_FILE_BLOCKED_BY_POLICY
        || grund == COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_FILE_SECURITY_CHECK_FAILED
}

/// `TotalBytesToReceive == -1` heißt unbekannte Länge; 0 ist eine leere
/// Datei mit bekannter Größe — beides nicht verwechseln.
fn gesamt_optisch(gesamt: i64) -> Option<u64> {
    u64::try_from(gesamt).ok()
}

/// Geglättete Empfangsrate aus (Sekunden, Bytes)-Proben. `None`, solange sie
/// nicht brauchbar ist: weniger als zwei Proben oder kein Zeitabstand. Ohne
/// brauchbare Rate gibt es keine ETA.
fn rate_pro_sekunde(proben: &[(f64, i64)]) -> Option<f64> {
    let (erste, letzte) = (proben.first()?, proben.last()?);
    let dauer = letzte.0 - erste.0;
    if dauer < 0.2 {
        return None;
    }
    let rate = (letzte.1 - erste.1) as f64 / dauer;
    (rate > 0.0).then_some(rate)
}

/// Ungefähre Restzeit in Sekunden; nur mit Restmenge und brauchbarer Rate.
fn rest_sekunden(noch: u64, rate: Option<f64>) -> Option<f64> {
    Some(noch as f64 / rate.filter(|r| *r > 0.0)?)
}

/// Höchstens vier Fortschrittsmeldungen je Sekunde und Download; die erste
/// Meldung geht immer sofort raus.
fn drossel_frei(letzte: Option<Instant>, jetzt: Instant) -> bool {
    match letzte {
        None => true,
        Some(l) => jetzt.duration_since(l).as_millis() >= MELDEN_ALLE_MS,
    }
}

/// Ordnet eine Unterbrechung verständlich ein: kein Platz, Abbruch durch den
/// Nutzer, Sicherheitsblockierung des Virenschutzes oder sonst ein Fehler
/// (Netz, Server, Berechtigung).
fn interrupt_stand(voll: bool, nutzerabbruch: bool, grund: COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON) -> DownloadStand {
    if voll || grund == COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_FILE_NO_SPACE {
        DownloadStand::Speicher
    } else if nutzerabbruch || grund == COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_USER_CANCELED {
        DownloadStand::Abgebrochen
    } else if blockiert(grund) {
        DownloadStand::Blockiert
    } else {
        DownloadStand::Fehler
    }
}

/// Höchstens so viele Millisekunden zwischen zwei Fortschrittsmeldungen.
const MELDEN_ALLE_MS: u128 = 250;

/// Glättung und Takt eines laufenden Downloads. Nutzt `manager::RatenMesser`
/// (10-s-Fenster gegen springende ETA-Werte). Nur auf dem UI-Faden.
struct Fort {
    app: AppHandle,
    tab: String,
    nr: u64,
    messer: RefCell<RatenMesser>,
}

impl Fort {
    /// Eine neue Messung; meldet gedrosselt `DownloadFortschritt`.
    fn probe(&self, empfangen: i64, gesamt_roh: i64) {
        let gesamt = gesamt_optisch(gesamt_roh);
        let Some((rate, rest, ohne_daten)) =
            self.messer.borrow_mut().messen(Instant::now(), empfangen, gesamt, false)
        else {
            return;
        };
        melden(
            &self.app,
            TabEreignis::DownloadFortschritt {
                id: self.tab.clone(),
                nr: self.nr,
                empfangen,
                gesamt: gesamt.map(|g| g as i64),
                bytes_pro_sekunde: rate,
                rest_sekunden: rest,
                ohne_daten_sekunden: ohne_daten,
            },
        );
    }
}

/// Pausiert einen laufenden Download (Manager-Job oder nativer WebView2-Vorgang).
pub(super) fn pausieren(app: &AppHandle, nr: u64) -> bool {
    if manager::pausieren(nr) {
        return true;
    }
    let vorgang = VORGAENGE.with(|v| v.borrow().get(&nr).cloned());
    if let Some(vorgang) = vorgang {
        let ok = unsafe { vorgang.Pause().is_ok() };
        if ok {
            let url = unsafe { text(|p| vorgang.Uri(p)) };
            let datei = unsafe { text(|p| vorgang.ResultFilePath(p)) };
            let name = PathBuf::from(&datei)
                .file_name()
                .map(|n| n.to_string_lossy().into_owned());
            melden(
                app,
                TabEreignis::Download {
                    id: String::new(),
                    nr,
                    stand: DownloadStand::Pausiert,
                    url,
                    datei: name,
                },
            );
        }
        return ok;
    }
    false
}

/// Setzt einen pausierten Download fort (Manager-Job oder nativer WebView2-Vorgang).
pub(super) fn fortsetzen(app: &AppHandle, nr: u64) -> bool {
    if manager::fortsetzen(nr) {
        return true;
    }
    let vorgang = VORGAENGE.with(|v| v.borrow().get(&nr).cloned());
    if let Some(vorgang) = vorgang {
        let mut kann = windows::core::BOOL::default();
        let ok = unsafe { vorgang.CanResume(&mut kann).is_ok() && kann.as_bool() && vorgang.Resume().is_ok() };
        if ok {
            let url = unsafe { text(|p| vorgang.Uri(p)) };
            let datei = unsafe { text(|p| vorgang.ResultFilePath(p)) };
            let name = PathBuf::from(&datei)
                .file_name()
                .map(|n| n.to_string_lossy().into_owned());
            melden(
                app,
                TabEreignis::Download {
                    id: String::new(),
                    nr,
                    stand: DownloadStand::Start,
                    url,
                    datei: name,
                },
            );
        }
        return ok;
    }
    false
}

/// Bricht einen laufenden Download ab. Nur auf dem UI-Faden. Gibt an, ob ein
/// Vorgang gefunden und `Cancel` angestoßen wurde; das Ende meldet danach
/// der `StateChanged`-Rückruf als `Abgebrochen`, Teilreste räumt er weg und
/// Quotas gibt er frei.
pub(super) fn abbrechen(app: &AppHandle, nr: u64) -> bool {
    if manager::abbrechen(nr) {
        return true;
    }
    let vorgang = VORGAENGE.with(|v| v.borrow().get(&nr).cloned());
    if let Some(vorgang) = vorgang {
        NUTZER_ABBRUCH.with(|a| a.borrow_mut().insert(nr));
        // UI-Faden: der einzige Faden, der den Vorgang anfassen darf.
        return unsafe { vorgang.Cancel().is_ok() };
    }
    let vorab_treffer = VORAB.with(|v| {
        let mut m = v.borrow_mut();
        let tab = m.iter().find(|(_, e)| e.nr == nr).map(|(k, _)| k.clone())?;
        m.remove(&tab).map(|e| (tab, e))
    });
    if let Some((tab, eintrag)) = vorab_treffer {
        super::NATIV.with(|n| {
            if let Some(t) = n.borrow().get(&tab) {
                unsafe {
                    let _ = t.core.Stop();
                }
            }
        });
        VERBORGEN.with(|v| {
            if let Some(liste) = v.borrow().get(&tab) {
                for c in liste {
                    unsafe {
                        if let Ok(core) = c.CoreWebView2() {
                            let _ = core.Stop();
                        }
                    }
                }
            }
        });
        melden(
            app,
            TabEreignis::Download {
                id: tab.clone(),
                nr: eintrag.nr,
                stand: DownloadStand::Abgebrochen,
                url: eintrag.url,
                datei: Some(eintrag.name),
            },
        );
        freigeben(app, &tab);
        return true;
    }
    false
}

/// Einmaliges Ende eines Downloads: Zähler, Register und Teilreste werden
/// aufgeräumt; nur die erste Meldung zählt, verspätete kommen nicht mehr an.
fn beenden(
    app: &AppHandle,
    lauf: &Lauf,
    platz: &PathBuf,
    voll: &Cell<bool>,
    fertig: &Cell<bool>,
    geladen: bool,
    grund: COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON,
) {
    if fertig.replace(true) {
        return;
    }
    VORGAENGE.with(|v| v.borrow_mut().remove(&lauf.nr));
    zaehlen(&lauf.tab, false);
    freigeben(app, &lauf.tab);
    if geladen {
        lauf.melden(app, DownloadStand::Pruefung, Some(lauf.name.clone()));
        let (app, lauf, platz) = (app.clone(), lauf.clone(), platz.clone());
        std::thread::spawn(move || nach_dem_laden(&app, lauf, platz));
        return;
    }
    let uebernommen = UEBERNOMMEN.with(|u| u.borrow_mut().remove(&lauf.nr));
    let nutzerabbruch = NUTZER_ABBRUCH.with(|a| a.borrow_mut().remove(&lauf.nr));
    quarantaene::wegraeumen(platz);
    if uebernommen {
        return;
    }
    lauf.melden(app, interrupt_stand(voll.get(), nutzerabbruch, grund), Some(lauf.name.clone()));
}

unsafe fn starten(app: &AppHandle, args: &ICoreWebView2DownloadStartingEventArgs, lauf: Lauf) -> windows::core::Result<()> {
    let Some(platz) = quarantaene::neuer_platz(app, &lauf.name) else {
        lauf.melden(app, DownloadStand::Fehler, Some(lauf.name.clone()));
        return args.SetCancel(true);
    };
    let vorgang = args.DownloadOperation()?;
    let mut gesamt = 0i64;
    vorgang.TotalBytesToReceive(&mut gesamt)?;
    // Die angekündigte Größe zuerst; ohne Angabe misst erst das Laden.
    if !quarantaene::frei(&platz).is_some_and(|f| passt(f, gesamt.max(0) as u64)) {
        quarantaene::wegraeumen(&platz);
        lauf.melden(app, DownloadStand::Speicher, Some(lauf.name.clone()));
        return args.SetCancel(true);
    }
    args.SetResultFilePath(&HSTRING::from(platz.as_os_str()))?;
    lauf.melden(app, DownloadStand::Start, Some(lauf.name.clone()));
    zaehlen(&lauf.tab, true);
    let voll = Rc::new(Cell::new(false));
    let fertig = Rc::new(Cell::new(false));
    let start = Instant::now();
    let fort = Rc::new(Fort {
        app: app.clone(),
        tab: lauf.tab.clone(),
        nr: lauf.nr,
        messer: RefCell::new(RatenMesser::neu(start)),
    });
    VORGAENGE.with(|v| v.borrow_mut().insert(lauf.nr, vorgang.clone()));
    // Wenn der Server `Accept-Ranges: bytes` liefert und die Datei groß genug ist,
    // übernimmt der segmentierte Download-Manager die Übertragung parallel.
    // Schlägt die Vorprüfung fehl (z. B. Cookies/401/403/kein Range), läuft
    // WebView2 ungestört weiter.
    {
        let (app_m, lauf_m) = (app.clone(), lauf.clone());
        let max_seg = app.state::<KonfigZustand>().0.lock().unwrap().download_segmente;
        let limit_kbs = app.state::<KonfigZustand>().0.lock().unwrap().download_limit_kbs;
        if max_seg > 1 && (lauf_m.url.starts_with("https://") || lauf_m.url.starts_with("http://")) {
            tauri::async_runtime::spawn(async move {
                let Some(probe) = manager::sondieren(&lauf_m.url).await else { return };
                let app_ui = app_m.clone();
                let _ = app_m.run_on_main_thread(move || {
                    let Some(wv_vorgang) = VORGAENGE.with(|v| v.borrow().get(&lauf_m.nr).cloned()) else {
                        return;
                    };
                    let started = manager::starten(
                        app_ui.clone(),
                        lauf_m.tab.clone(),
                        lauf_m.privat,
                        lauf_m.nr,
                        probe.url,
                        lauf_m.name.clone(),
                        lauf_m.gewaehlt.clone(),
                        probe.gesamt,
                        probe.accept_ranges,
                        max_seg,
                        limit_kbs,
                    );
                    if started.is_ok() {
                        UEBERNOMMEN.with(|u| u.borrow_mut().insert(lauf_m.nr));
                        unsafe {
                            let _ = wv_vorgang.Cancel();
                        }
                    }
                });
            });
        }
    }
    let mut token = 0i64;
    {
        let (platz, voll, fertig, fort) = (platz.clone(), voll.clone(), fertig.clone(), fort.clone());
        let geprueft = Cell::new(0i64);
        vorgang.add_BytesReceivedChanged(
            &BytesReceivedChangedEventHandler::create(Box::new(move |sender, _| {
                if fertig.get() {
                    return Ok(()); // Verspätete Messung nach dem Ende.
                }
                let Some(vorgang) = sender else { return Ok(()) };
                let mut bisher = 0i64;
                vorgang.BytesReceived(&mut bisher)?;
                let mut gesamt = 0i64;
                vorgang.TotalBytesToReceive(&mut gesamt)?;
                if bisher - geprueft.get() >= MESSEN_ALLE {
                    geprueft.set(bisher);
                    let noch = (gesamt - bisher).max(0) as u64;
                    if !quarantaene::frei(&platz).is_some_and(|f| passt(f, noch)) {
                        voll.set(true);
                        vorgang.Cancel()?;
                    }
                }
                fort.probe(bisher, gesamt);
                Ok(())
            })),
            &mut token,
        )?;
    }
    {
        let (app, lauf, platz, voll, fertig) = (app.clone(), lauf.clone(), platz.clone(), voll.clone(), fertig.clone());
        vorgang.add_StateChanged(
            &StateChangedEventHandler::create(Box::new(move |sender, _| {
                let Some(vorgang) = sender else { return Ok(()) };
                let mut stand = COREWEBVIEW2_DOWNLOAD_STATE_IN_PROGRESS;
                vorgang.State(&mut stand)?;
                if stand == COREWEBVIEW2_DOWNLOAD_STATE_COMPLETED {
                    beenden(&app, &lauf, &platz, &voll, &fertig, true, COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_NONE);
                } else if stand == COREWEBVIEW2_DOWNLOAD_STATE_INTERRUPTED {
                    let mut grund = COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_NONE;
                    vorgang.InterruptReason(&mut grund)?;
                    beenden(&app, &lauf, &platz, &voll, &fertig, false, grund);
                }
                Ok(())
            })),
            &mut token,
        )?;
    }
    // Der Stand nach dem Anmelden: ein schneller Download ist schon fertig,
    // bevor seine erste Änderung ankommt — ohne dies bliebe der Eintrag
    // ewig auf „Wird geladen“ stehen.
    {
        let mut stand = COREWEBVIEW2_DOWNLOAD_STATE_IN_PROGRESS;
        vorgang.State(&mut stand)?;
        let mut bisher = 0i64;
        vorgang.BytesReceived(&mut bisher)?;
        let mut gesamt = 0i64;
        vorgang.TotalBytesToReceive(&mut gesamt)?;
        if stand == COREWEBVIEW2_DOWNLOAD_STATE_COMPLETED {
            beenden(app, &lauf, &platz, &voll, &fertig, true, COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_NONE);
        } else if stand == COREWEBVIEW2_DOWNLOAD_STATE_INTERRUPTED {
            let mut grund = COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_NONE;
            vorgang.InterruptReason(&mut grund)?;
            beenden(app, &lauf, &platz, &voll, &fertig, false, grund);
        } else {
            fort.probe(bisher, gesamt); // Der Anfang kommt sofort.
        }
        Ok(())
    }
}

/// Eigener Faden: prüfen, dann ablegen. Was der Virenschutz ablehnt, wird gelöscht.
fn nach_dem_laden(app: &AppHandle, lauf: Lauf, platz: PathBuf) {
    if !pruefung::pruefen(&platz, &lauf.url, lauf.privat) {
        quarantaene::wegraeumen(&platz);
        lauf.melden(app, DownloadStand::Blockiert, Some(lauf.name.clone()));
        return;
    }
    let ergebnis = downloads::ablegen(app, &platz, &lauf.name, lauf.gewaehlt.clone());
    quarantaene::wegraeumen(&platz);
    match ergebnis {
        Ok(ziel) => lauf.melden(app, DownloadStand::Fertig, Some(ziel.to_string_lossy().into_owned())),
        Err(fehler) => {
            eprintln!("[MSB] Download nicht abgelegt: {fehler}");
            lauf.melden(app, DownloadStand::Fehler, Some(lauf.name.clone()));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn die_reserve_bleibt_frei() {
        assert!(passt(RESERVE + 10, 10));
        assert!(!passt(RESERVE + 10, 11));
        assert!(!passt(RESERVE - 1, 0), "schon vorher zu wenig");
        assert!(!passt(0, u64::MAX));
    }

    #[test]
    fn unbekannt_bleibt_null_leer_bleibt_null() {
        assert_eq!(gesamt_optisch(-1), None);
        assert_eq!(gesamt_optisch(0), Some(0));
        assert_eq!(gesamt_optisch(41), Some(41));
    }

    #[test]
    fn rate_braucht_zwei_proben_mit_abstand() {
        assert_eq!(rate_pro_sekunde(&[]), None);
        assert_eq!(rate_pro_sekunde(&[(0.0, 100)]), None);
        assert_eq!(rate_pro_sekunde(&[(0.0, 0), (0.1, 100)]), None);
        assert_eq!(rate_pro_sekunde(&[(0.0, 0), (2.0, 4000)]), Some(2000.0));
        assert_eq!(rate_pro_sekunde(&[(1.0, 5000), (3.0, 5000)]), None);
    }

    #[test]
    fn rest_nur_mit_brauchbarer_rate() {
        assert_eq!(rest_sekunden(8000, Some(2000.0)), Some(4.0));
        assert_eq!(rest_sekunden(0, Some(2000.0)), Some(0.0));
        assert_eq!(rest_sekunden(8000, None), None);
        assert_eq!(rest_sekunden(8000, Some(0.0)), None);
    }

    #[test]
    fn drossel_laesst_hoechstens_vier_je_sekunde() {
        use std::time::Duration;
        let jetzt = Instant::now();
        assert!(drossel_frei(None, jetzt));
        assert!(!drossel_frei(Some(jetzt), jetzt));
        assert!(!drossel_frei(Some(jetzt), jetzt + Duration::from_millis(100)));
        assert!(drossel_frei(Some(jetzt), jetzt + Duration::from_millis(250)));
    }

    #[test]
    fn unterbrechungen_treffen_die_richtige_kategorie() {
        assert!(matches!(
            interrupt_stand(true, false, COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_NONE),
            DownloadStand::Speicher
        ));
        assert!(matches!(
            interrupt_stand(false, true, COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_NONE),
            DownloadStand::Abgebrochen
        ));
        assert!(matches!(
            interrupt_stand(false, false, COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_USER_CANCELED),
            DownloadStand::Abgebrochen
        ));
        assert!(matches!(
            interrupt_stand(false, false, COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_FILE_MALICIOUS),
            DownloadStand::Blockiert
        ));
        assert!(matches!(
            interrupt_stand(false, false, COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_NETWORK_FAILED),
            DownloadStand::Fehler
        ));
    }

    /// Für gefährliche Endungen (`.exe`, `.msi` …) fragt die Laufzeit ihre
    /// Dateityp-Richtlinie beim Einbetter ab. Wer darauf nicht antwortet,
    /// bekommt keinen Download: die Standardwarnung liegt in der
    /// Downloadleiste, die `SetHandled(true)` unterdrückt, und es fließt kein
    /// Byte — der Eintrag stand ewig auf 0 B (bis 13.10.2026, jeder echte
    /// `.exe`-Klick des Nutzers). Die Richtlinie wird deshalb übersprungen und
    /// geprüft wird danach in der Quarantäne.
    #[test]
    fn der_gefaehrliche_dateityp_haengt_nicht_mehr() {
        // Auskommentiertes zählt nicht: nur gelesen wird, was auch läuft.
        let aktiv = include_str!("herunterladen.rs")
            .lines()
            .filter(|z| !z.trim_start().starts_with("//"))
            .collect::<Vec<_>>()
            .join("\n");
        let anmelden = concat!("add_SaveFileSecurity", "CheckStarting");
        let ueberspringen = concat!("SetSuppressDefaultPolicy(", "true)");
        let behalten = concat!("SetCancelSave(", "false)");
        let aufruf = concat!("dateityp_richtlinie", "(core)?");
        assert!(aktiv.contains(anmelden), "die Dateityp-Richtlinie wird nicht beantwortet");
        assert!(aktiv.contains(ueberspringen), "die Standardrichtlinie bleibt an");
        assert!(aktiv.contains(behalten), "das Speichern darf nicht abgebrochen werden");
        assert!(aktiv.contains(aufruf), "die Dateityp-Richtlinie wird nicht angemeldet");
    }

    /// Die Laufzeitprobe deckt den tatsächlichen Rückrufverlust ab. Dieser
    /// Vertrag verhindert, dass einer der Schließwege ihn wieder einführt.
    #[test]
    fn jeder_schliessweg_erhaelt_den_download_controller() {
        for quelle in [include_str!("../desktop.rs"), include_str!("popup.rs"), include_str!("schlaf.rs")] {
            let aktiv = quelle.lines().filter(|z| !z.trim_start().starts_with("//")).collect::<Vec<_>>().join("\n");
            assert!(!aktiv.contains(".controller.Close()"), "ein Schließweg kappt Download-Rückrufe");
            assert!(aktiv.contains("herunterladen::schliessen("), "der Controller gehört während des Ladens dem Download");
        }
    }

    #[test]
    fn edge_downloadfenster_wird_auch_beim_oeffnen_geschlossen() {
        let quelle = include_str!("herunterladen.rs");
        let funktion = quelle.split("unsafe fn ohne_downloadfenster(").nth(1).unwrap().split("pub(super) unsafe fn anbinden").next().unwrap();
        assert!(funktion.contains("add_IsDefaultDownloadDialogOpenChanged("));
        assert!(funktion.contains("IsDefaultDownloadDialogOpen(&mut offen)"));
        assert!(funktion.contains("if offen.as_bool()"));
        assert!(funktion.contains("CloseDefaultDownloadDialog()?"));
        let anbinden = quelle.split("pub(super) unsafe fn anbinden").nth(1).unwrap().split("fn fragen(").next().unwrap();
        assert!(anbinden.contains("ohne_downloadfenster(core)?"));
        assert!(anbinden.contains("args.SetHandled(true)?"));
    }

    #[test]
    fn controller_bleibt_bis_zum_letzten_download_noetig() {
        let tab = "tab-controller-bleibt";
        assert!(!laeuft(tab));
        zaehlen(tab, true);
        zaehlen(tab, true);
        assert!(laeuft(tab));
        zaehlen(tab, false);
        assert!(laeuft(tab), "der zweite Download braucht den Controller noch");
        zaehlen(tab, false);
        assert!(!laeuft(tab));
    }

    #[test]
    fn je_tab_hoechstens_drei() {
        let tab = "tab-grenze";
        for _ in 0..JE_TAB {
            assert!(!zu_viele(tab));
            zaehlen(tab, true);
        }
        assert!(zu_viele(tab));
        assert!(!zu_viele("tab-anderer"));
        zaehlen(tab, false);
        assert!(!zu_viele(tab));
        for _ in 0..(JE_TAB + 2) {
            zaehlen(tab, false);
        }
        assert!(LAUFEND.with(|l| !l.borrow().contains_key(tab)));
    }

    #[test]
    fn erkennt_direkte_download_pfade_und_dekodiert_dateinamen() {
        let wt = "https://cdn-live.warthunder.com/uploads/48/95/4d/ba82a801a29a0b66823a318b4ebcc98111/OPEX+Overhaul+1.1.5.zip";
        assert!(ist_direkter_download_pfad(wt));
        assert_eq!(dateiname_aus_url(wt).as_deref(), Some("OPEX Overhaul 1.1.5.zip"));

        assert!(ist_direkter_download_pfad("https://example.com/setup/Installer%20v2.EXE?dl=1#top"));
        assert_eq!(
            dateiname_aus_url("https://example.com/setup/Installer%20v2.EXE?dl=1#top").as_deref(),
            Some("Installer v2.EXE")
        );

        assert!(ist_direkter_download_pfad("https://example.com/release.tar.gz"));
        assert!(!ist_direkter_download_pfad("https://example.com/seite.html"));
        assert!(!ist_direkter_download_pfad("https://example.com/dokument.pdf"));
        assert!(!ist_direkter_download_pfad("file:///C:/Temp/archiv.zip"));
    }

    #[test]
    fn erkennt_download_navigation_fuer_fehlerseiten_unterdrueckung() {
        let tab = "tab-dl-nav-check";
        let fremd = "tab-ohne-dl-check";
        assert!(!ist_download_navigation(tab));
        assert!(!ist_download_navigation(fremd));
        markiere_download_navigation(tab);
        assert!(ist_download_navigation(tab));
        assert!(!ist_download_navigation(fremd));
    }
}

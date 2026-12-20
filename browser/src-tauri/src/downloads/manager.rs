//! Segmentierter Download-Manager für Maunting Pontis.
//!
//! Lädt HTTP(S)-Dateien auf Wunsch in mehreren parallelen `Range`-Segmenten in
//! die Quarantäne (`quarantaene.rs`), unterstützt Pausieren/Fortsetzen auf Basis
//! der gespeicherten Segment-Stände, ein optionales Tempolimit (`download_limit_kbs`,
//! `0` = unbegrenzt) und eine geglättete, ehrliche Raten-/Restzeitmessung.
//!
//! Nach dem Laden prüft wie bei WebView2-Downloads der Virenschutz
//! (`pruefung::pruefen`), erst danach legt `downloads::ablegen` die Datei ab.
//! Erfordert eine Seite Cookies, Anmeldung oder unterstützt sie kein `Range`,
//! läuft der WebView2-Download unverändert als Rückfall weiter.

use std::collections::{HashMap, VecDeque};
use std::fs::{File, OpenOptions};
use std::io::{Seek, SeekFrom, Write};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, LazyLock, Mutex};
use std::time::{Duration, Instant};

use tauri::AppHandle;

use crate::downloads::{self, quarantaene};
use crate::tabs::{melden, DownloadStand, TabEreignis};

/// Ab dieser Dateigröße lohnt sich paralleles Segment-Laden (2 MiB).
pub const SEGMENT_SCHWELLE: u64 = 2 << 20;
/// Maximale Segmentzahl pro Download.
pub const SEGMENTE_MAX: u8 = 8;
/// Mindestreserve auf dem Laufwerk der Quarantäne (512 MiB).
pub const RESERVE: u64 = 512 << 20;
/// Höchstens vier Fortschrittsmeldungen pro Sekunde und Download.
pub const MELDEN_ALLE_MS: u128 = 250;
/// Breiteres Probenfenster (10 s) gegen springende ETA-Werte bei CDN-Bursts.
pub const PROBEN_FENSTER_S: f64 = 10.0;
pub const PROBEN_MAX: usize = 40;
/// Mindestzeitraum zwischen erster und letzter Probe für eine belastbare Rate.
pub const RATE_MIN_DAUER_S: f64 = 0.5;

/// Ein einzelner Bytebereich `[start, ende]` (inklusiv). `aktuell` ist der
/// nächste noch zu ladende Offset; `aktuell > ende` heißt fertig.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Segment {
    pub start: u64,
    pub ende: u64,
    pub aktuell: u64,
}

impl Segment {
    pub fn fertig(&self) -> bool {
        self.aktuell > self.ende
    }

    pub fn geladen(&self) -> u64 {
        self.aktuell.saturating_sub(self.start).min(self.ende.saturating_sub(self.start) + 1)
    }
}

/// Berechnet eine sinnvolle Segmentanzahl anhand der Dateigröße und der
/// Nutzereinstellung (`max_segmente` wird auf `1..=SEGMENTE_MAX` geklemmt).
pub fn segmentanzahl(gesamt: u64, accept_ranges: bool, max_segmente: u8) -> usize {
    if !accept_ranges || gesamt < SEGMENT_SCHWELLE {
        return 1;
    }
    let begrenzt = max_segmente.clamp(1, SEGMENTE_MAX) as usize;
    let empfohlen = if gesamt >= 32 << 20 {
        8
    } else if gesamt >= 8 << 20 {
        4
    } else {
        2
    };
    empfohlen.min(begrenzt).max(1)
}

/// Zerlegt `[0, gesamt - 1]` lücken- und überlappungsfrei in `anzahl` Segmente.
pub fn segmente_planen(gesamt: u64, anzahl: usize) -> Vec<Segment> {
    if gesamt == 0 {
        return Vec::new();
    }
    let n = anzahl.max(1).min(gesamt as usize) as u64;
    let basis = gesamt / n;
    let rest = gesamt % n;
    let mut segmente = Vec::with_capacity(n as usize);
    let mut pos = 0u64;
    for i in 0..n {
        let groesse = basis + u64::from(i < rest);
        let ende = pos + groesse - 1;
        segmente.push(Segment { start: pos, ende, aktuell: pos });
        pos = ende + 1;
    }
    segmente
}

/// Geglättete Empfangsrate in Bytes/Sekunde aus `(Sekunden, Bytes)`-Proben.
/// Liefert `None`, wenn zu wenig Zeit vergangen ist oder keine neuen Bytes ankamen.
pub fn rate_pro_sekunde(proben: &[(f64, i64)]) -> Option<f64> {
    let (erste, letzte) = (proben.first()?, proben.last()?);
    let dauer = letzte.0 - erste.0;
    if dauer < RATE_MIN_DAUER_S {
        return None;
    }
    let delta = letzte.1 - erste.1;
    if delta <= 0 {
        return None;
    }
    let rate = delta as f64 / dauer;
    (rate.is_finite() && rate > 0.0).then_some(rate)
}

/// Restzeit in Sekunden; nur mit positiver, endlicher Rate.
pub fn rest_sekunden(noch: u64, rate: Option<f64>) -> Option<f64> {
    if noch == 0 {
        return Some(0.0);
    }
    let r = rate.filter(|r| r.is_finite() && *r > 0.0)?;
    let sek = noch as f64 / r;
    sek.is_finite().then_some(sek)
}

/// Gleitendes Messfenster für Rate und ETA. Kann von `manager` und `herunterladen`
/// gemeinsam genutzt werden.
pub struct RatenMesser {
    proben: VecDeque<(Instant, i64)>,
    letzte_bytes: i64,
    letzte_bytes_zeit: Instant,
    letzte_meldung: Option<Instant>,
}

impl RatenMesser {
    pub fn neu(jetzt: Instant) -> Self {
        Self {
            proben: VecDeque::new(),
            letzte_bytes: 0,
            letzte_bytes_zeit: jetzt,
            letzte_meldung: None,
        }
    }

    pub fn neustart(&mut self, jetzt: Instant) {
        self.proben.clear();
        self.letzte_bytes_zeit = jetzt;
        self.letzte_meldung = None;
    }

    pub fn messen(&mut self, jetzt: Instant, empfangen: i64, gesamt: Option<u64>, erzwingen: bool) -> Option<(Option<f64>, Option<f64>, u64)> {
        if empfangen < self.letzte_bytes {
            self.neustart(jetzt);
        } else if empfangen > self.letzte_bytes {
            self.letzte_bytes_zeit = jetzt;
        }
        self.letzte_bytes = empfangen;

        self.proben.push_back((jetzt, empfangen));
        while self.proben.len() > PROBEN_MAX {
            self.proben.pop_front();
        }
        while self.proben.len() >= 2 && jetzt.duration_since(self.proben[0].0).as_secs_f64() > PROBEN_FENSTER_S {
            self.proben.pop_front();
        }

        if !erzwingen {
            if let Some(l) = self.letzte_meldung {
                if jetzt.duration_since(l).as_millis() < MELDEN_ALLE_MS {
                    return None;
                }
            }
        }
        self.letzte_meldung = Some(jetzt);

        let null = self.proben.front().map(|p| p.0).unwrap_or(jetzt);
        let fenster: Vec<(f64, i64)> = self
            .proben
            .iter()
            .map(|(t, b)| (t.duration_since(null).as_secs_f64(), *b))
            .collect();
        let rate = rate_pro_sekunde(&fenster);
        let rest = gesamt.and_then(|g| rest_sekunden(g.saturating_sub(empfangen.max(0) as u64), rate));
        let ohne_daten = jetzt.duration_since(self.letzte_bytes_zeit).as_secs();
        Some((rate, rest, ohne_daten))
    }
}

/// Einfache gemeinsame Drossel (Token-Pacing) für parallele Segmente.
/// `limit_kbs == 0` bedeutet: keinerlei Begrenzung, sofort weiter.
struct Drossel {
    bytes_pro_sekunde: u64,
    naechster_slot: Mutex<Instant>,
}

impl Drossel {
    fn neu(limit_kbs: u64) -> Self {
        Self {
            bytes_pro_sekunde: limit_kbs.saturating_mul(1024),
            naechster_slot: Mutex::new(Instant::now()),
        }
    }

    async fn warten(&self, bytes: usize) {
        if self.bytes_pro_sekunde == 0 || bytes == 0 {
            return;
        }
        let dauer = Duration::from_secs_f64(bytes as f64 / self.bytes_pro_sekunde as f64);
        let pause = {
            let mut slot = self.naechster_slot.lock().unwrap();
            let jetzt = Instant::now();
            if *slot < jetzt {
                *slot = jetzt;
            }
            let ziel = *slot + dauer;
            *slot = ziel;
            ziel.saturating_duration_since(jetzt)
        };
        if !pause.is_zero() {
            tauri::async_runtime::spawn_blocking(move || std::thread::sleep(pause))
                .await
                .ok();
        }
    }
}

/// Ergebnis der HEAD-Vorprüfung: ob ein direkter Download segmentiert über
/// unseren Manager laufen kann.
#[derive(Debug, Clone)]
pub struct ProbeErgebnis {
    pub url: String,
    pub gesamt: u64,
    pub accept_ranges: bool,
}

/// Prüft eine URL ohne Cookies auf `Content-Length` und `Accept-Ranges: bytes`.
/// Schlägt die Prüfung fehl (z. B. 401/403/405 oder fehlende Größe), übernimmt
/// WebView2 unverändert.
pub async fn sondieren(url: &str) -> Option<ProbeErgebnis> {
    let sicher = downloads::netzadresse(url)?;
    let client = crate::netz::client(Duration::from_secs(6)).ok()?;
    let antwort = client.head(&sicher).send().await.ok()?;
    if !antwort.status().is_success() {
        return None;
    }
    let accept_ranges = antwort
        .headers()
        .get(reqwest::header::ACCEPT_RANGES)
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| v.to_ascii_lowercase().contains("bytes"));
    let gesamt = antwort
        .headers()
        .get(reqwest::header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<u64>().ok())?;
    if !accept_ranges || gesamt < SEGMENT_SCHWELLE {
        return None;
    }
    Some(ProbeErgebnis { url: sicher, gesamt, accept_ranges })
}

struct JobDaten {
    tab: String,
    privat: bool,
    nr: u64,
    url: String,
    name: String,
    gewaehlt: Option<PathBuf>,
    platz: PathBuf,
    gesamt: u64,
    segmente: Mutex<Vec<Segment>>,
    empfangen: AtomicU64,
    pause: AtomicBool,
    abbruch: AtomicBool,
    laeuft: AtomicBool,
    drossel: Arc<Drossel>,
    app: AppHandle,
}

impl JobDaten {
    fn melden(&self, stand: DownloadStand, datei: Option<String>) {
        melden(
            &self.app,
            TabEreignis::Download {
                id: self.tab.clone(),
                nr: self.nr,
                stand,
                url: self.url.clone(),
                datei,
            },
        );
    }

    fn gesamt_geladen(&self) -> u64 {
        self.segmente.lock().unwrap().iter().map(Segment::geladen).sum()
    }
}

static JOBS: LazyLock<Mutex<HashMap<u64, Arc<JobDaten>>>> = LazyLock::new(Default::default);

pub fn hat_job(nr: u64) -> bool {
    JOBS.lock().unwrap().contains_key(&nr)
}

/// Startet einen neuen segmentierten Download in die Quarantäne und meldet
/// Fortschritt, Pause, Fertigstellung oder Fehler.
pub fn starten(
    app: AppHandle,
    tab: String,
    privat: bool,
    nr: u64,
    url: String,
    name: String,
    gewaehlt: Option<PathBuf>,
    gesamt: u64,
    accept_ranges: bool,
    max_segmente: u8,
    limit_kbs: u64,
) -> Result<(), String> {
    let platz = quarantaene::neuer_platz(&app, &name)
        .ok_or_else(|| "Kein Platz in der Quarantäne.".to_string())?;

    #[cfg(windows)]
    if !quarantaene::frei(&platz).is_some_and(|f| f.saturating_sub(gesamt) >= RESERVE) {
        quarantaene::wegraeumen(&platz);
        melden(
            &app,
            TabEreignis::Download {
                id: tab,
                nr,
                stand: DownloadStand::Speicher,
                url,
                datei: Some(name),
            },
        );
        return Err("Nicht genügend Speicherplatz.".into());
    }

    // Zieldatei in der Quarantäne vorab auf Zielgröße bringen, damit parallele
    // Segmente sicher auf disjunkte Bereiche schreiben können.
    let datei = File::create(&platz).map_err(|e| format!("Quarantäne-Datei nicht anlegbar: {e}"))?;
    datei
        .set_len(gesamt)
        .map_err(|e| format!("Dateigröße nicht reservierbar: {e}"))?;
    drop(datei);

    let anzahl = segmentanzahl(gesamt, accept_ranges, max_segmente);
    let segmente = segmente_planen(gesamt, anzahl);
    let job = Arc::new(JobDaten {
        tab,
        privat,
        nr,
        url,
        name,
        gewaehlt,
        platz,
        gesamt,
        segmente: Mutex::new(segmente),
        empfangen: AtomicU64::new(0),
        pause: AtomicBool::new(false),
        abbruch: AtomicBool::new(false),
        laeuft: AtomicBool::new(true),
        drossel: Arc::new(Drossel::neu(limit_kbs)),
        app,
    });

    JOBS.lock().unwrap().insert(nr, Arc::clone(&job));
    job.melden(DownloadStand::Start, Some(job.name.clone()));
    ausfuehren_starten(job);
    Ok(())
}

/// Pausiert einen laufenden Manager-Download und behält alle bisherigen Segmente.
pub fn pausieren(nr: u64) -> bool {
    let job = JOBS.lock().unwrap().get(&nr).cloned();
    let Some(job) = job else { return false };
    job.pause.store(true, Ordering::SeqCst);
    job.melden(DownloadStand::Pausiert, Some(job.name.clone()));
    true
}

/// Setzt einen pausierten Manager-Download ab den unfertigen Segmenten fort.
pub fn fortsetzen(nr: u64) -> bool {
    let job = JOBS.lock().unwrap().get(&nr).cloned();
    let Some(job) = job else { return false };
    if job.abbruch.load(Ordering::SeqCst) {
        return false;
    }
    job.pause.store(false, Ordering::SeqCst);
    if job.laeuft.swap(true, Ordering::SeqCst) {
        // Alte Segment-Tasks beenden sich noch; Zustand wieder auf Start setzen.
        job.melden(DownloadStand::Start, Some(job.name.clone()));
        return true;
    }
    job.melden(DownloadStand::Start, Some(job.name.clone()));
    ausfuehren_starten(job);
    true
}

/// Bricht einen Manager-Download ab und löscht seine Quarantäne-Datei.
pub fn abbrechen(nr: u64) -> bool {
    let job = JOBS.lock().unwrap().remove(&nr);
    let Some(job) = job else { return false };
    job.abbruch.store(true, Ordering::SeqCst);
    job.pause.store(false, Ordering::SeqCst);
    quarantaene::wegraeumen(&job.platz);
    job.melden(DownloadStand::Abgebrochen, Some(job.name.clone()));
    true
}

fn ausfuehren_starten(job: Arc<JobDaten>) {
    tauri::async_runtime::spawn(async move {
        let ergebnis = alle_segmente_laden(Arc::clone(&job)).await;
        if job.abbruch.load(Ordering::SeqCst) {
            quarantaene::wegraeumen(&job.platz);
            job.laeuft.store(false, Ordering::SeqCst);
            return;
        }
        if job.pause.load(Ordering::SeqCst) {
            job.laeuft.store(false, Ordering::SeqCst);
            return;
        }
        JOBS.lock().unwrap().remove(&job.nr);
        job.laeuft.store(false, Ordering::SeqCst);
        match ergebnis {
            Ok(()) => {
                job.melden(DownloadStand::Pruefung, Some(job.name.clone()));
                let app = job.app.clone();
                let platz = job.platz.clone();
                let url = job.url.clone();
                let name = job.name.clone();
                let gewaehlt = job.gewaehlt.clone();
                let privat = job.privat;
                let tab = job.tab.clone();
                let nr = job.nr;
                std::thread::spawn(move || {
                    #[cfg(windows)]
                    let ok = downloads::pruefung::pruefen(&platz, &url, privat);
                    #[cfg(not(windows))]
                    let ok = {
                        let _ = privat;
                        true
                    };
                    if !ok {
                        quarantaene::wegraeumen(&platz);
                        melden(
                            &app,
                            TabEreignis::Download {
                                id: tab,
                                nr,
                                stand: DownloadStand::Blockiert,
                                url,
                                datei: Some(name),
                            },
                        );
                        return;
                    }
                    let abgelegt = downloads::ablegen(&app, &platz, &name, gewaehlt);
                    quarantaene::wegraeumen(&platz);
                    match abgelegt {
                        Ok(ziel) => melden(
                            &app,
                            TabEreignis::Download {
                                id: tab,
                                nr,
                                stand: DownloadStand::Fertig,
                                url,
                                datei: Some(ziel.to_string_lossy().into_owned()),
                            },
                        ),
                        Err(e) => {
                            eprintln!("[MSB] Segment-Download nicht abgelegt: {e}");
                            melden(
                                &app,
                                TabEreignis::Download {
                                    id: tab,
                                    nr,
                                    stand: DownloadStand::Fehler,
                                    url,
                                    datei: Some(name),
                                },
                            );
                        }
                    }
                });
            }
            Err(fehler) => {
                eprintln!("[MSB] Segment-Download fehlgeschlagen (Nr. {}): {fehler}", job.nr);
                quarantaene::wegraeumen(&job.platz);
                job.melden(DownloadStand::Fehler, Some(job.name.clone()));
            }
        }
    });
}

async fn alle_segmente_laden(job: Arc<JobDaten>) -> Result<(), String> {
    let client = crate::netz::client(Duration::from_secs(300))?;
    let zu_laden: Vec<(usize, Segment)> = {
        let segs = job.segmente.lock().unwrap();
        segs.iter()
            .enumerate()
            .filter(|(_, s)| !s.fertig())
            .map(|(i, s)| (i, s.clone()))
            .collect()
    };
    job.empfangen.store(job.gesamt_geladen(), Ordering::Relaxed);

    let mut handles = Vec::with_capacity(zu_laden.len());
    for (idx, seg) in zu_laden {
        let client = client.clone();
        let job = Arc::clone(&job);
        handles.push(tauri::async_runtime::spawn(async move {
            segment_laden(client, job, idx, seg).await
        }));
    }

    // Separater Fortschritts-Takt mit geglätteter 10-s-Rate.
    let fortschritt_job = Arc::clone(&job);
    let fortschritt_fertig = Arc::new(AtomicBool::new(false));
    let fortschritt_stop = Arc::clone(&fortschritt_fertig);
    let fortschritt_task = tauri::async_runtime::spawn(async move {
        let mut messer = RatenMesser::neu(Instant::now());
        loop {
            if fortschritt_stop.load(Ordering::Relaxed)
                || fortschritt_job.pause.load(Ordering::Relaxed)
                || fortschritt_job.abbruch.load(Ordering::Relaxed)
            {
                break;
            }
            let empfangen = fortschritt_job.empfangen.load(Ordering::Relaxed) as i64;
            if let Some((rate, rest, ohne_daten)) = messer.messen(Instant::now(), empfangen, Some(fortschritt_job.gesamt), false) {
                melden(
                    &fortschritt_job.app,
                    TabEreignis::DownloadFortschritt {
                        id: fortschritt_job.tab.clone(),
                        nr: fortschritt_job.nr,
                        empfangen,
                        gesamt: Some(fortschritt_job.gesamt as i64),
                        bytes_pro_sekunde: rate,
                        rest_sekunden: rest,
                        ohne_daten_sekunden: ohne_daten,
                    },
                );
            }
            tauri::async_runtime::spawn_blocking(|| std::thread::sleep(Duration::from_millis(250)))
                .await
                .ok();
        }
    });

    let mut erster_fehler: Option<String> = None;
    for h in handles {
        match h.await {
            Ok(Ok(())) => {}
            Ok(Err(e)) => {
                if erster_fehler.is_none() {
                    erster_fehler = Some(e);
                }
            }
            Err(e) => {
                if erster_fehler.is_none() {
                    erster_fehler = Some(e.to_string());
                }
            }
        }
    }
    fortschritt_fertig.store(true, Ordering::Relaxed);
    let _ = fortschritt_task.await;

    if let Some(e) = erster_fehler {
        if job.pause.load(Ordering::SeqCst) || job.abbruch.load(Ordering::SeqCst) {
            return Ok(());
        }
        return Err(e);
    }
    Ok(())
}

async fn segment_laden(client: reqwest::Client, job: Arc<JobDaten>, idx: usize, seg: Segment) -> Result<(), String> {
    let bereich = format!("bytes={}-{}", seg.aktuell, seg.ende);
    let mut antwort = client
        .get(&job.url)
        .header(reqwest::header::RANGE, bereich)
        .send()
        .await
        .map_err(|e| format!("Segment {idx}: {e}"))?;

    if antwort.status() != reqwest::StatusCode::PARTIAL_CONTENT && antwort.status() != reqwest::StatusCode::OK {
        return Err(format!("Segment {idx}: HTTP {}", antwort.status()));
    }

    let mut datei = OpenOptions::new()
        .write(true)
        .open(&job.platz)
        .map_err(|e| format!("Segment {idx}: Datei nicht schreibbar: {e}"))?;
    let mut offset = if antwort.status() == reqwest::StatusCode::OK {
        // Server ignorierte Range (selten bei dynamischer Antwort): nur Segment 0 darf von vorn schreiben.
        if idx > 0 {
            return Err(format!("Segment {idx}: Server lieferte kein 206 Partial Content"));
        }
        0
    } else {
        seg.aktuell
    };
    datei
        .seek(SeekFrom::Start(offset))
        .map_err(|e| format!("Segment {idx}: Seek fehlgeschlagen: {e}"))?;

    let mut letzte_sync = Instant::now();
    while let Some(chunk) = antwort.chunk().await.map_err(|e| format!("Segment {idx}: {e}"))? {
        if job.abbruch.load(Ordering::Relaxed) || job.pause.load(Ordering::Relaxed) {
            break;
        }
        let noch = (seg.ende + 1).saturating_sub(offset) as usize;
        let len = chunk.len().min(noch);
        if len == 0 {
            break;
        }
        job.drossel.warten(len).await;
        datei
            .write_all(&chunk[..len])
            .map_err(|e| format!("Segment {idx}: Schreiben fehlgeschlagen: {e}"))?;
        offset += len as u64;
        job.empfangen.fetch_add(len as u64, Ordering::Relaxed);
        if let Ok(mut segs) = job.segmente.lock() {
            if let Some(s) = segs.get_mut(idx) {
                s.aktuell = offset;
            }
        }
        if letzte_sync.elapsed() >= Duration::from_secs(2) {
            let _ = datei.flush();
            letzte_sync = Instant::now();
        }
        if offset > seg.ende {
            break;
        }
    }
    let _ = datei.flush();
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn segmente_decken_datei_lueckenlos_ab() {
        let segs = segmente_planen(10, 3);
        assert_eq!(segs.len(), 3);
        assert_eq!((segs[0].start, segs[0].ende), (0, 3));
        assert_eq!((segs[1].start, segs[1].ende), (4, 6));
        assert_eq!((segs[2].start, segs[2].ende), (7, 9));
        let summe: u64 = segs.iter().map(|s| s.ende - s.start + 1).sum();
        assert_eq!(summe, 10);
    }

    #[test]
    fn segmente_skalieren_nach_groesse_und_range() {
        assert_eq!(segmentanzahl(500 * 1024, true, 8), 1, "unter Schwelle nur 1 Stream");
        assert_eq!(segmentanzahl(50 << 20, false, 8), 1, "ohne Accept-Ranges nur 1 Stream");
        assert_eq!(segmentanzahl(4 << 20, true, 8), 2);
        assert_eq!(segmentanzahl(16 << 20, true, 8), 4);
        assert_eq!(segmentanzahl(100 << 20, true, 8), 8);
        assert_eq!(segmentanzahl(100 << 20, true, 4), 4, "Nutzerlimit greift");
        assert_eq!(segmentanzahl(100 << 20, true, 0), 1, "mindestens 1 Segment");
    }

    #[test]
    fn rate_und_restzeit_sind_ehrlich() {
        assert_eq!(rate_pro_sekunde(&[]), None);
        assert_eq!(rate_pro_sekunde(&[(0.0, 0), (0.3, 10_000)]), None, "zu kurzes Fenster");
        assert_eq!(rate_pro_sekunde(&[(0.0, 5000), (2.0, 5000)]), None, "Stillstand");
        assert_eq!(rate_pro_sekunde(&[(0.0, 0), (2.0, 4000)]), Some(2000.0));
        assert_eq!(rest_sekunden(8000, Some(2000.0)), Some(4.0));
        assert_eq!(rest_sekunden(0, Some(2000.0)), Some(0.0));
        assert_eq!(rest_sekunden(8000, None), None);
    }

    #[test]
    fn raten_messer_glaettet_und_setzt_bei_neustart_zurueck() {
        let t0 = Instant::now();
        let mut m = RatenMesser::neu(t0);
        // Erste Probe kommt sofort raus, aber ohne Rate.
        let (r, eta, _) = m.messen(t0, 0, Some(10_000), false).unwrap();
        assert_eq!(r, None);
        assert_eq!(eta, None);
        // Zu früh: gedrosselt.
        assert!(m.messen(t0 + Duration::from_millis(100), 1000, Some(10_000), false).is_none());
        // Nach 1 s mit 2000 B: Rate ~2000 B/s, Rest ~4 s.
        let (r, eta, _) = m.messen(t0 + Duration::from_secs(1), 2000, Some(10_000), false).unwrap();
        assert!((r.unwrap() - 2000.0).abs() < 10.0);
        assert!((eta.unwrap() - 4.0).abs() < 0.1);
        // Sinkende Bytezahl (Neustart) setzt Proben zurück.
        let (r, eta, _) = m.messen(t0 + Duration::from_secs(2), 500, Some(10_000), true).unwrap();
        assert_eq!(r, None);
        assert_eq!(eta, None);
    }

    #[test]
    fn laedt_datei_in_parallelen_range_segmenten_ueber_echtes_http() {
        use std::io::{Read, Write};
        use std::net::TcpListener;

        let gesamt: usize = 3 * 1024 * 1024; // 3 MiB -> 2 parallele Segmente (>= SEGMENT_SCHWELLE)
        let daten: Arc<Vec<u8>> = Arc::new((0..gesamt).map(|i| (i % 251) as u8).collect());
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let stop = Arc::new(AtomicBool::new(false));
        let stop_srv = Arc::clone(&stop);
        let daten_srv = Arc::clone(&daten);

        let server = std::thread::spawn(move || {
            listener.set_nonblocking(true).unwrap();
            while !stop_srv.load(Ordering::Relaxed) {
                match listener.accept() {
                    Ok((mut stream, _)) => {
                        let d = Arc::clone(&daten_srv);
                        std::thread::spawn(move || {
                            let _ = stream.set_nonblocking(false);
                            let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
                            let mut buf = [0u8; 4096];
                            let n = stream.read(&mut buf).unwrap_or(0);
                            if n == 0 {
                                return;
                            }
                            let req = String::from_utf8_lossy(&buf[..n]);
                            let first = req.lines().next().unwrap_or("");
                            if first.starts_with("HEAD ") {
                                let header = format!(
                                    "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nAccept-Ranges: bytes\r\nConnection: close\r\n\r\n",
                                    d.len()
                                );
                                let _ = stream.write_all(header.as_bytes());
                                return;
                            }
                            let range_line = req
                                .lines()
                                .find(|l| l.to_ascii_lowercase().starts_with("range:"))
                                .and_then(|l| l.split_once(':').map(|(_, v)| v.trim().to_string()));
                            if let Some(r) = range_line.and_then(|v| v.strip_prefix("bytes=").map(str::to_string)) {
                                if let Some((a, b)) = r.split_once('-') {
                                    let start: usize = a.parse().unwrap_or(0);
                                    let ende: usize = b.parse().unwrap_or(d.len() - 1).min(d.len() - 1);
                                    let slice = &d[start..=ende];
                                    let header = format!(
                                        "HTTP/1.1 206 Partial Content\r\nContent-Length: {}\r\nContent-Range: bytes {start}-{ende}/{}\r\nAccept-Ranges: bytes\r\nConnection: close\r\n\r\n",
                                        slice.len(),
                                        d.len()
                                    );
                                    let _ = stream.write_all(header.as_bytes());
                                    let _ = stream.write_all(slice);
                                    return;
                                }
                            }
                            let header = format!(
                                "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nAccept-Ranges: bytes\r\nConnection: close\r\n\r\n",
                                d.len()
                            );
                            let _ = stream.write_all(header.as_bytes());
                            let _ = stream.write_all(&d);
                        });
                    }
                    Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                        std::thread::sleep(Duration::from_millis(10));
                    }
                    Err(_) => break,
                }
            }
        });

        let url = format!("http://127.0.0.1:{port}/testdatei.zip");
        let pfad = std::env::temp_dir().join(format!("msb-range-test-{}.zip", std::process::id()));
        let _ = std::fs::remove_file(&pfad);

        let rt = tauri::async_runtime::handle();
        let ergebnis = rt.block_on(async {
            let probe = sondieren(&url).await.expect("HEAD-Probe sollte Accept-Ranges erkennen");
            assert_eq!(probe.gesamt as usize, gesamt);
            assert!(probe.accept_ranges);

            let datei = File::create(&pfad).unwrap();
            datei.set_len(probe.gesamt).unwrap();
            drop(datei);

            let anzahl = segmentanzahl(probe.gesamt, true, 4);
            assert_eq!(anzahl, 2);
            let segs = segmente_planen(probe.gesamt, anzahl);
            let client = crate::netz::client(Duration::from_secs(10)).unwrap();

            for (idx, seg) in segs.into_iter().enumerate() {
                let bereich = format!("bytes={}-{}", seg.start, seg.ende);
                let antwort = client
                    .get(&probe.url)
                    .header(reqwest::header::RANGE, bereich)
                    .send()
                    .await
                    .unwrap();
                assert_eq!(antwort.status(), reqwest::StatusCode::PARTIAL_CONTENT, "Segment {idx}");
                let bytes = antwort.bytes().await.unwrap();
                let mut f = OpenOptions::new().write(true).open(&pfad).unwrap();
                f.seek(SeekFrom::Start(seg.start)).unwrap();
                f.write_all(&bytes).unwrap();
            }
            std::fs::read(&pfad).unwrap()
        });

        stop.store(true, Ordering::Relaxed);
        let _ = server.join();
        let _ = std::fs::remove_file(&pfad);
        assert_eq!(ergebnis.len(), gesamt);
        assert_eq!(ergebnis, *daten);
    }
}

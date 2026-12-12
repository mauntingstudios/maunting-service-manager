//! Erkennt automatisch per lokalem OS-/Router-DNS, ob das aktuelle Netzwerk
//! SafeSearch erzwingt (z. B. Cloudflare `1.1.1.3`, AdGuard Family, NextDNS,
//! CleanBrowsing oder Schul-/Firmen-DNS).
//!
//! Es werden ausschließlich DNS-Abfragen über den System-Resolver ausgeführt
//! (kein HTTP-Traffic, kein Tracking). Läuft niemals auf dem WebView2-UI-Thread.

use std::net::{IpAddr, ToSocketAddrs};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{LazyLock, Mutex};
use std::time::{Duration, Instant};

const CACHE_TTL: Duration = Duration::from_secs(60);
const KALTE_FRIST: Duration = Duration::from_millis(600);

const PROBE_PAARE: &[(&str, &str)] = &[
    ("duckduckgo.com", "safe.duckduckgo.com"),
    ("www.google.com", "forcesafesearch.google.com"),
];

static CACHE: LazyLock<Mutex<Option<(Instant, bool)>>> = LazyLock::new(|| Mutex::new(None));
static LAEUFT: AtomicBool = AtomicBool::new(false);

fn ist_oeffentlich(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(v4) => {
            let [a, b, ..] = v4.octets();
            let cgnat = a == 100 && (64..128).contains(&b);
            !(v4.is_private()
                || v4.is_loopback()
                || v4.is_link_local()
                || v4.is_unspecified()
                || v4.is_broadcast()
                || v4.is_multicast()
                || cgnat)
        }
        IpAddr::V6(v6) => {
            if let Some(v4) = v6.to_ipv4_mapped() {
                return ist_oeffentlich(IpAddr::V4(v4));
            }
            let erstes = v6.segments()[0];
            let ula = erstes & 0xfe00 == 0xfc00;
            let link_local = erstes & 0xffc0 == 0xfe80;
            !(v6.is_loopback() || v6.is_unspecified() || v6.is_multicast() || ula || link_local)
        }
    }
}

/// Prüft, ob ein Such-Host über den System-DNS auf die SafeSearch-VIP umgebogen wurde.
///
/// Private/Loopback/Unspecified-IPs (Captive Portals, Sinkholes wie `0.0.0.0`,
/// Offline-Zustände) werden herausgefiltert, damit sie keinen Fehlalarm auslösen.
pub fn ist_erzwungen(normal_ips: &[IpAddr], safe_ips: &[IpAddr]) -> bool {
    let normal_pub: Vec<IpAddr> = normal_ips.iter().copied().filter(|ip| ist_oeffentlich(*ip)).collect();
    let safe_pub: Vec<IpAddr> = safe_ips.iter().copied().filter(|ip| ist_oeffentlich(*ip)).collect();
    if normal_pub.is_empty() || safe_pub.is_empty() {
        return false;
    }
    normal_pub.iter().all(|ip| safe_pub.contains(ip))
}

fn loese_ips(host: &str) -> Vec<IpAddr> {
    (host, 443)
        .to_socket_addrs()
        .map(|iter| iter.map(|addr| addr.ip()).collect())
        .unwrap_or_default()
}

pub fn pruefe_jetzt() -> bool {
    for &(normal, safe) in PROBE_PAARE {
        let normal_ips = loese_ips(normal);
        if normal_ips.is_empty() {
            continue;
        }
        let safe_ips = loese_ips(safe);
        if ist_erzwungen(&normal_ips, &safe_ips) {
            return true;
        }
    }
    false
}

fn pruefe_und_speichern() -> bool {
    let wert = pruefe_jetzt();
    if let Ok(mut guard) = CACHE.lock() {
        *guard = Some((Instant::now(), wert));
    }
    wert
}

/// Liefert den zuletzt ermittelten Stand ohne Blockieren (`false` vor erster Probe).
pub fn zwischengespeichert() -> bool {
    CACHE
        .lock()
        .ok()
        .and_then(|guard| guard.map(|(_, wert)| wert))
        .unwrap_or(false)
}

/// Startet bei leerem oder abgelaufenem Cache einmalig eine Hintergrund-Probe.
pub fn vorwaermen() {
    let braucht_refresh = CACHE
        .lock()
        .ok()
        .map(|guard| match *guard {
            Some((zeit, _)) => zeit.elapsed() >= CACHE_TTL,
            None => true,
        })
        .unwrap_or(false);
    if !braucht_refresh {
        return;
    }
    if LAEUFT
        .compare_exchange(false, true, Ordering::AcqRel, Ordering::Acquire)
        .is_err()
    {
        return;
    }
    std::thread::spawn(|| {
        let _ = pruefe_und_speichern();
        LAEUFT.store(false, Ordering::Release);
    });
}

/// Ermittelt den aktuellen DNS-SafeSearch-Status asynchron ohne spürbare Wartezeit.
pub async fn aktiv() -> bool {
    let stand = CACHE.lock().ok().and_then(|guard| *guard);
    match stand {
        Some((zeit, wert)) => {
            if zeit.elapsed() >= CACHE_TTL {
                vorwaermen();
            }
            wert
        }
        None => {
            let (tx, rx) = std::sync::mpsc::sync_channel(1);
            let gestarted = LAEUFT
                .compare_exchange(false, true, Ordering::AcqRel, Ordering::Acquire)
                .is_ok();
            if gestarted {
                std::thread::spawn(move || {
                    let res = pruefe_und_speichern();
                    LAEUFT.store(false, Ordering::Release);
                    let _ = tx.send(res);
                });
            } else {
                drop(tx);
            }
            tauri::async_runtime::spawn_blocking(move || {
                if gestarted {
                    return rx.recv_timeout(KALTE_FRIST).unwrap_or_else(|_| zwischengespeichert());
                }
                let start = Instant::now();
                while LAEUFT.load(Ordering::Acquire) && start.elapsed() < KALTE_FRIST {
                    std::thread::sleep(Duration::from_millis(25));
                }
                zwischengespeichert()
            })
            .await
            .unwrap_or_else(|_| zwischengespeichert())
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::{Ipv4Addr, Ipv6Addr};

    #[test]
    fn erkennt_identische_oeffentliche_vip_wie_cloudflare_1_1_1_3() {
        let normal = [IpAddr::V4(Ipv4Addr::new(216, 239, 38, 120))];
        let safe = [IpAddr::V4(Ipv4Addr::new(216, 239, 38, 120))];
        assert!(ist_erzwungen(&normal, &safe));
    }

    #[test]
    fn unterscheidet_normales_dns() {
        let normal = [IpAddr::V4(Ipv4Addr::new(52, 142, 124, 215))];
        let safe = [IpAddr::V4(Ipv4Addr::new(52, 149, 246, 39))];
        assert!(!ist_erzwungen(&normal, &safe));
    }

    #[test]
    fn ignoriert_captive_portal_und_private_ips() {
        let normal = [IpAddr::V4(Ipv4Addr::new(192, 168, 1, 1))];
        let safe = [IpAddr::V4(Ipv4Addr::new(192, 168, 1, 1))];
        assert!(!ist_erzwungen(&normal, &safe));
    }

    #[test]
    fn ignoriert_sinkhole_unspecified_ips() {
        let normal_v4 = [IpAddr::V4(Ipv4Addr::UNSPECIFIED)];
        let safe_v4 = [IpAddr::V4(Ipv4Addr::UNSPECIFIED)];
        assert!(!ist_erzwungen(&normal_v4, &safe_v4));

        let normal_v6 = [IpAddr::V6(Ipv6Addr::UNSPECIFIED)];
        let safe_v6 = [IpAddr::V6(Ipv6Addr::UNSPECIFIED)];
        assert!(!ist_erzwungen(&normal_v6, &safe_v6));
    }

    #[test]
    fn leere_listen_liefern_false() {
        let pub_ip = [IpAddr::V4(Ipv4Addr::new(216, 239, 38, 120))];
        assert!(!ist_erzwungen(&[], &pub_ip));
        assert!(!ist_erzwungen(&pub_ip, &[]));
        assert!(!ist_erzwungen(&[], &[]));
    }
}

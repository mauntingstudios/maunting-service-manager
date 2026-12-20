# Rootless-Container-Ownership & 3-User-Isolation

Verbindliche Regel für `msm-agent`, `backend`, `install.sh`, `update.sh` und alle Blueprints/Runtimes.

## 1. Warum der Fehler entsteht

Auf MSM-Produktionshosts laufen drei getrennte Systembenutzer:
- `msm` (Panel/Backend)
- `msm-agent` (Datei-/Docker-Agent auf dem Node)
- `msm-docker` (Rootless Docker mit eigenem `/etc/subuid`-/`/etc/subgid`-Bereich, z. B. `427680:65536`)

Wenn `msm-agent` ein Serververzeichnis (`ensure_server_root`) oder Konfigurationsordner (`POST /files/write`, `mkdir`, Uploads, Seed-Dateien) anlegt, gehören diese Pfade auf dem Host dem Benutzer `msm-agent` (z. B. UID `992`).
Innerhalb des Rootless-User-Namespaces von `msm-docker` ist die Host-UID `992` nicht gemappt und erscheint als `nobody` (`65534`).

Daraus folgen zwei Effekte:
1. Ein ephemeral `alpine:3.21`-Container mit `user="0:0"` und `CAP_CHOWN` kann Dateien außerhalb des eigenen Sub-UID-Bereichs **nicht** umchownen (`EPERM: Operation not permitted`).
2. Jede Runtime mit Ownership-Prüfung (z. B. Wine: `wine: '/home/container' is not owned by you, refusing to create a configuration directory there`) bricht sofort ab.

Bis 20.12.2026 wurde dieser Fehler doppelt verdeckt:
- `repair_bind_mount_permissions()` hängte `2>/dev/null || true` an jeden `chown` und endete mit `; exit 0`.
- `create_container()` ignorierte den Rückgabewert der Reparatur.

## 2. Verbindliche Regeln (keine Einzelfixes)

1. **Immer generisch für alle bestehenden und zukünftigen Server:**
   Ownership- und Rechte-Korrekturen dürfen niemals für ein einzelnes Spiel, einen einzelnen Container, eine einzelne Software oder eine einzelne Server-ID gebaut werden. Sie müssen immer für beliebige Runtimes (Wine, Proton, Java, Node, Linux-nativ, künftige Blueprints) und für bestehende wie neu erstellte Server gelten.
2. **Einzige Root-Schnittstelle: `/usr/local/sbin/msm-server-chown`:**
   Nur `root` darf Dateien von `msm-agent`/`msm`/`root` in den Sub-UID-/Sub-GID-Bereich von `msm-docker` umchownen. Dafür existiert der eng geprüfte Wrapper `backend/scripts/msm-server-chown` (installiert nach `/usr/local/sbin/msm-server-chown`, `root:root 0755`, in `backend/scripts/msm-agent.sudoers`).
   - Striktes Subcommand: `align <server_key> <container_uid> <container_gid>` (plus `--version`).
   - Keine Symlink-Verfolgung (`-P`, `chown -h`), strikte Allowlist für `server_key`, Ziel muss direktes Kind von `MSM_SERVERS_DIR` sein.
   - Nur Einträge mit abweichender UID oder GID werden angefasst (performant auch bei zehntausenden Mod-Dateien).
   - Geschützte Unterbäume (`pgdata`, `tls`, `.msm/postgres-data`, `lost+found`) bleiben strikt unberührt.
3. **Kein `setgid` bei explizitem Container-Owner:**
   Wenn `owner_uid_gid` gesetzt ist, darf `repair_bind_mount_permissions()` weder `chgrp -R <host_gid>` noch `chmod g+rwxs` setzen; stattdessen gilt `u+rwx,g+rwx,o-rwx` und `g-s`, damit keine ungemappten Host-GIDs vererbt werden.
4. **Keine stillen Fehler:**
   Nach jeder Reparatur mit gesetztem `owner_uid_gid` wird der tatsächliche Host-Owner gegen die gemappte Container-UID geprüft. Abweichungen werden als `ok: False` geliefert, in `msm-agent` geloggt und in der Server-Konsole sichtbar ausgegeben (inkl. Ist-UID, Soll-UID und Ursache).
5. **SSOT in `install.sh`, `update.sh` und `msm-agent.sudoers`:**
   Jede Änderung an `backend/scripts/msm-server-chown` muss synchron in `install.sh` und `update.sh` übernommen werden. `install.sh` sichert Neuinstallationen ab; `update.sh` gleicht zusätzlich bestehende Server mit ungemapptem Root-Owner automatisch ab.

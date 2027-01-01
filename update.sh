#!/usr/bin/env bash
set -euo pipefail
umask 077

# ═══════════════════════════════════════════════════════════════
#  Maunting Service Manager — Updater
#
#  Usage:  sudo bash update.sh [--check-only] [--force] [--restart-all] [--no-drain]
#
#  Prüft zuerst GitHub-Releases, falls keine existieren
#  wird der neueste main-Branch-Commit verwendet.
#
#  Die Desktop-Apps aktualisieren sich über Velopack
#  (releases.mss.json / releases.pontis.json auf GitHub).
# ═══════════════════════════════════════════════════════════════

MSM_DIR="/opt/msm"
MSM_USER="msm"
MSM_AGENT_USER="msm-agent"
MSM_DOCKER_USER="msm-docker"
MSM_SERVERS_GROUP="msm-servers"
MSM_DOCKER_HOME="/var/lib/msm-docker"
LOG_FILE="/tmp/msm-update.log"
BACKUP_DIR="/opt/msm/backups"
ENV_FILE="$MSM_DIR/backend/.env"
UPDATE_STATUS_FILE="$MSM_DIR/backend/.update-status.json"

RED='\033[0;31m'
GREEN='\033[0;32m'
CYAN='\033[0;36m'
YELLOW='\033[1;33m'
BOLD='\033[1m'
NC='\033[0m'

log()  { echo -e "${CYAN}[UPDATE]${NC} $1" | tee -a "$LOG_FILE"; }
ok()   { echo -e "${GREEN}[OK]${NC}   $1" | tee -a "$LOG_FILE"; }
warn() { echo -e "${YELLOW}[WARN]${NC} $1" | tee -a "$LOG_FILE"; }
err()  { echo -e "${RED}[ERR]${NC}  $1" | tee -a "$LOG_FILE"; exit 1; }

# Schreibt den Ausfuehrungszustand fuer das Panel (running/success/error).
# Best-effort: ein Fehler hier darf das Update selbst nicht abbrechen.
write_update_status() {
    local state="$1"
    local tmp_file="${UPDATE_STATUS_FILE}.tmp.$$"
    mkdir -p "$(dirname "$UPDATE_STATUS_FILE")" 2>/dev/null || return 0
    printf '{"state":"%s","updated_at":"%s"}\n' \
        "$state" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$tmp_file" 2>/dev/null || {
        rm -f "$tmp_file" 2>/dev/null || true
        return 0
    }
    chmod 0644 "$tmp_file" 2>/dev/null || true
    if id "$MSM_USER" &>/dev/null; then
        chown "$MSM_USER:$MSM_USER" "$tmp_file" 2>/dev/null || true
    fi
    mv -f "$tmp_file" "$UPDATE_STATUS_FILE" 2>/dev/null || {
        rm -f "$tmp_file" 2>/dev/null || true
    }
}

# Normalisiert Versions-Strings fuer den Vergleich:
# Entfernt v-Prefix und git-describe-Suffixe (-N-gHASH).
# Beispiel: 'v1.7.8-2-gabcdef' -> '1.7.8', 'recovery-v1.7.8' -> '1.7.8'
normalize_version() {
    local v="$1"
    # Entferne alles vor 'v' (z.B. 'recovery-v1.7.8' -> 'v1.7.8')
    v="${v##*v}"
    # Entferne git-describe-Suffix (-N-gHASH)
    v=$(echo "$v" | sed -E 's/^([0-9]+\.[0-9]+\.[0-9]+).*/\1/')
    echo "$v"
}

# Setzt Besitz der Panel-Dateien zurueck auf $MSM_USER.
# WICHTIG: /opt/msm/servers (per-Game-Server-User) und /opt/msm/backups
# (eigene Backup-Daten) NICHT anfassen, sonst kippen Datei-Rechte fuer
# laufende Game-Server-Container. Wir chownen nur die Panel-Code-Pfade,
# die `git pull` als root ueberschrieben hat.
restore_panel_ownership() {
    [[ -d "$MSM_DIR" ]] || return 0
    # Wenn der msm-User noch gar nicht existiert (z.B. allererster Run vor
    # install.sh), gibt es nichts zu chownen.
    id "$MSM_USER" &>/dev/null || return 0
    # .git muss msm geschrieben werden koennen (sonst kann msm spaeter nicht
    # `git describe` o.ae. ausfuehren).
    if [[ -d "$MSM_DIR/.git" ]]; then
        chown -R "$MSM_USER:$MSM_USER" "$MSM_DIR/.git" 2>/dev/null || true
    fi
    # ACHTUNG: Auf Produktions-Servern (root server) NIEMALS `git clean -fd` (oder -x)
    # im $MSM_DIR ausfuehren! Auch wenn server-Daten unter $MSM_DIR/servers liegen:
    # git clean loescht untracked Dirs. Die .gitignore schuetzt jetzt die Daten-Pfade,
    # aber manuelle "Sauberkeit" Befehle sind riskant. Immer --dry-run zuerst.
    # Es gibt helper-scripts/recover-docker-storage.sh als Recovery (für den Docker-Store-Corruption-Fall).
    mkdir -p "$MSM_DIR/blueprints/community" 2>/dev/null || true
    for sub in backend frontend docs dis-sidecar docs-sidecar scripts helper-scripts blueprints; do
        if [[ -d "$MSM_DIR/$sub" ]]; then
            chown -R "$MSM_USER:$MSM_USER" "$MSM_DIR/$sub" \
                || err "chown $MSM_USER:$MSM_USER auf $MSM_DIR/$sub fehlgeschlagen"
            if [[ "$sub" == "blueprints" ]]; then
                chmod -R u+rwX,g+rwX "$MSM_DIR/$sub" 2>/dev/null || true
            fi
        fi
    done
    local agent_owner="$MSM_USER"
    id "$MSM_AGENT_USER" &>/dev/null && agent_owner="$MSM_AGENT_USER"
    if [[ -d "$MSM_DIR/msm-agent" ]]; then
        chown -R "$agent_owner:$agent_owner" "$MSM_DIR/msm-agent" \
            || err "chown $agent_owner:$agent_owner auf $MSM_DIR/msm-agent fehlgeschlagen"
    fi
    local docker_owner="$MSM_USER"
    id "$MSM_DOCKER_USER" &>/dev/null && docker_owner="$MSM_DOCKER_USER"
    for dsub in searxng-sidecar livekit-sidecar wetter-sidecar; do
        if [[ -d "$MSM_DIR/$dsub" ]]; then
            chown -R "$docker_owner:$docker_owner" "$MSM_DIR/$dsub" 2>/dev/null || true
        fi
    done
    # npm-Cache des msm-Users (HOME=/opt/msm). Falls ein frueherer fehlge-
    # schlagener Run als root in den Cache geschrieben hat, scheitert npm
    # sonst beim naechsten Lauf.
    if [[ -d "$MSM_DIR/.npm" ]]; then
        chown -R "$MSM_USER:$MSM_USER" "$MSM_DIR/.npm" 2>/dev/null || true
    fi
    # Top-Level-Dateien (Scripts, Templates, README, etc.).
    # `find -maxdepth 1` haelt /opt/msm/servers und /opt/msm/backups raus.
    find "$MSM_DIR" -maxdepth 1 -type f \
        -exec chown "$MSM_USER:$MSM_USER" {} + 2>/dev/null || true
    # Git kann den Ausfuehrungs-Bit verlieren (Mode 100644); das Panel startet
    # update.sh zwar per bash, direkte Aufrufe brauchen ihn aber.
    chmod +x "$MSM_DIR/update.sh" 2>/dev/null || true
}

# Create/repair a per-app Python venv as target_user (defaults to $MSM_USER; no system pip / PEP 668).
prepare_app_venv() {
    local app_dir="$1"
    local label="$2"
    local recreate="${3:-false}"
    local target_user="${4:-$MSM_USER}"

    [[ -d "$app_dir" ]] || err "$label: Verzeichnis fehlt: $app_dir"
    id "$target_user" &>/dev/null || err "$label: Systemuser $target_user existiert nicht"
    command -v python3 &>/dev/null || err "$label: python3 fehlt"
    if ! python3 -c "import venv" 2>/dev/null; then
        err "$label: python3-venv fehlt (apt install python3-venv)"
    fi

    chown -R "$target_user:$target_user" "$app_dir" \
        || err "$label: chown $target_user:$target_user auf $app_dir fehlgeschlagen"

    if [[ -e "$app_dir/venv" ]]; then
        local vowner
        vowner=$(stat -c '%U' "$app_dir/venv" 2>/dev/null || echo "")
        if [[ "$recreate" == "true" ]] \
            || [[ "$vowner" != "$target_user" ]] \
            || [[ ! -x "$app_dir/venv/bin/python" ]]; then
            rm -rf "$app_dir/venv"
        fi
    fi

    local tmp_dir="$app_dir/.pip-tmp"
    rm -rf "$tmp_dir"
    mkdir -p "$tmp_dir" \
        || err "$label: Temp-Verzeichnis $tmp_dir konnte nicht angelegt werden"
    chown "$target_user:$target_user" "$tmp_dir" \
        || err "$label: Temp-Verzeichnis $tmp_dir konnte nicht zugewiesen werden"
    local tmp_q
    tmp_q=$(printf '%q' "$tmp_dir")
    local setup_ok=false
    if su -s /bin/bash "$target_user" -c "
        set -euo pipefail
        export TMPDIR=$tmp_q
        cd $(printf '%q' "$app_dir")
        if [[ ! -x venv/bin/python ]]; then
            rm -rf venv
            python3 -m venv venv
        fi
        # shellcheck disable=SC1091
        source venv/bin/activate
        test -n \"\${VIRTUAL_ENV:-}\"
        case \"\$(command -v python)\" in
            */venv/bin/python*) ;;
            *) echo \"ERROR: $label: not using venv python: \$(command -v python)\" >&2; exit 1 ;;
        esac
        pip install --upgrade pip -q
        pip install -r requirements.txt -q
        test -x venv/bin/python
    " 2>&1 | tee -a "$LOG_FILE"; then
        setup_ok=true
    fi
    rm -rf "$tmp_dir" || true
    if [[ "$setup_ok" != "true" ]]; then
        err "$label: venv-Setup fehlgeschlagen (Ownership/PEP 668). Ownership: $(stat -c '%U:%G' "$app_dir" 2>/dev/null || echo '?')"
    fi

    [[ -x "$app_dir/venv/bin/python" ]] || err "$label: venv/bin/python fehlt nach Setup"
    local venv_owner
    venv_owner=$(stat -c '%U' "$app_dir/venv" 2>/dev/null || echo "")
    [[ "$venv_owner" == "$target_user" ]] || err "$label: venv gehört $venv_owner, nicht $target_user"
}

# Update-Backups wachsen sonst unbegrenzt und fuellen die Platte.
# Behalten werden die neuesten $MSM_UPDATE_BACKUP_KEEP Sicherungen je Typ.
prune_update_backups() {
    local keep="${MSM_UPDATE_BACKUP_KEEP:-5}"
    [[ "$keep" =~ ^[0-9]+$ ]] || keep=5
    (( keep >= 1 )) || keep=1
    local pattern files count i
    for pattern in "msm-backup-*.tar.gz" "msm-postgres-*.dump"; do
        mapfile -t files < <(compgen -G "$BACKUP_DIR/$pattern" | sort)
        count=${#files[@]}
        if (( count > keep )); then
            for (( i = 0; i < count - keep; i++ )); do
                rm -f -- "${files[$i]}" || true
            done
        fi
    done
}

CHECK_ONLY=false
FORCE=false
RESTART_ALL=false
SKIP_DRAIN=false
UPDATE_SUCCEEDED=false
PANEL_WAS_ACTIVE=false
DB_BACKUP_FILE=""
DRAIN_FLAG_FILE="$MSM_DIR/.msm-draining.json"
MSM_UPDATE_DRAIN_TIMEOUT="${MSM_UPDATE_DRAIN_TIMEOUT:-60}"

NEED_FRONTEND=true
NEED_BACKEND=true
NEED_AGENT=true
NEED_DIS=true
NEED_DOCS=true
NEED_SEARXNG=true
NEED_WETTER=true
NEED_LIVEKIT=true
FRONTEND_STAGED=false
DRAIN_ENABLED_BY_UPDATER=false

cleanup_on_failure() {
    local exit_code=$?
    if $DRAIN_ENABLED_BY_UPDATER; then
        rm -f "$DRAIN_FLAG_FILE" 2>/dev/null || true
    fi
    rm -rf "$MSM_DIR/frontend/dist.next" 2>/dev/null || true
    if [[ "$UPDATE_SUCCEEDED" != "true" && $exit_code -ne 0 ]]; then
        write_update_status "error"
        warn "Update nicht abgeschlossen. Es wird bewusst kein Erfolg gemeldet."
        [[ -n "$DB_BACKUP_FILE" ]] && warn "PostgreSQL-Sicherung: $DB_BACKUP_FILE"
        if ${SYSTEMD_AVAILABLE:-false} && $PANEL_WAS_ACTIVE; then
            # Sidecar zuerst: der Code ist womoeglich schon neu, und das neue
            # Panel verweigert den Dienst mit einem alten Sidecar.
            if $NEED_DIS || ! systemctl is-active --quiet msm-dis-sidecar.service 2>/dev/null; then
                systemctl restart msm-dis-sidecar.service 2>/dev/null || true
            fi
            if [[ -f /etc/systemd/system/msm-docs-sidecar.service ]] \
                && { $NEED_DOCS || ! systemctl is-active --quiet msm-docs-sidecar.service 2>/dev/null; }; then
                systemctl restart msm-docs-sidecar.service 2>/dev/null || true
            fi
            if $NEED_BACKEND || $NEED_DIS || ! systemctl is-active --quiet msm-panel.service 2>/dev/null; then
                systemctl restart msm-panel.service 2>/dev/null || true
                if [[ -f /etc/systemd/system/msm-worker.service ]] && systemctl is-enabled --quiet msm-worker.service 2>/dev/null; then
                    systemctl restart msm-worker.service 2>/dev/null || true
                fi
            fi
        fi
    fi
}
trap cleanup_on_failure EXIT

for arg in "$@"; do
    case "$arg" in
        --check-only) CHECK_ONLY=true ;;
        --force) FORCE=true ;;
        --restart-all) RESTART_ALL=true ;;
        --no-drain) SKIP_DRAIN=true ;;
    esac
done

# ── Config laden ──
if [[ -f "$ENV_FILE" ]]; then
    # Shell-sicheres Einlesen der .env
    GITHUB_OWNER=$(grep -E '^MSM_GITHUB_OWNER=' "$ENV_FILE" | cut -d'"' -f2 || echo "")
    GITHUB_REPO=$(grep -E '^MSM_GITHUB_REPO=' "$ENV_FILE" | cut -d'"' -f2 || echo "")
    AUTO_UPDATE=$(grep -E '^MSM_AUTO_UPDATE=' "$ENV_FILE" | cut -d'=' -f2 || echo "false")
fi

GITHUB_OWNER="${GITHUB_OWNER:-mauntingstudios}"
GITHUB_REPO="${GITHUB_REPO:-maunting-service-manager}"
AUTO_UPDATE="${AUTO_UPDATE:-false}"

# Umzug des offiziellen Repos (10/2026): bestehende .env-Dateien tragen noch
# den alten Owner und den alten Repo-Namen. Nur die exakten alten offiziellen
# Werte werden ersetzt; ein bewusst eingetragener Fork bleibt unangetastet.
if [[ "$GITHUB_OWNER" == "einmalmaik" || "$GITHUB_REPO" == "maunting-server-manager" ]]; then
    if [[ "$GITHUB_OWNER" == "einmalmaik" ]]; then
        GITHUB_OWNER="mauntingstudios"
        if [[ -f "$ENV_FILE" ]]; then
            sed -i 's#^MSM_GITHUB_OWNER=.*#MSM_GITHUB_OWNER="mauntingstudios"#' "$ENV_FILE" 2>/dev/null || true
        fi
    fi
    if [[ "$GITHUB_REPO" == "maunting-server-manager" ]]; then
        GITHUB_REPO="maunting-service-manager"
        if [[ -f "$ENV_FILE" ]]; then
            sed -i 's#^MSM_GITHUB_REPO=.*#MSM_GITHUB_REPO="maunting-service-manager"#' "$ENV_FILE" 2>/dev/null || true
        fi
    fi
    log "Offizielles Repository umgestellt: $GITHUB_OWNER/$GITHUB_REPO"
fi

SYSTEMD_AVAILABLE=false
if [[ -d /run/systemd/system ]] && command -v systemctl &>/dev/null; then
    SYSTEMD_AVAILABLE=true
fi

log "=== Maunting Service Manager Updater ==="
log "Repository: $GITHUB_OWNER/$GITHUB_REPO"
log ""

# ── Root-Check ──
if [[ $EUID -ne 0 ]]; then
    err "Bitte als root ausführen: sudo bash update.sh"
fi

# ── Aktuelle Version und Branch ermitteln ──
CURRENT_VERSION="unknown"
CURRENT_BRANCH="main"
IS_DEV_BRANCH=false
UPDATE_MODE="release"   # "release" oder "git"
LATEST_TAG=""
RELEASE_JSON=""

if [[ -d "$MSM_DIR/.git" ]]; then
    cd "$MSM_DIR"
    CURRENT_VERSION=$(git describe --tags --always --match "v*" 2>/dev/null || echo "unknown")
    CURRENT_BRANCH=$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo "main")
    # Falls der aktuelle Branch nicht main/master/HEAD ist, sind wir im Dev-Modus
    if [[ "$CURRENT_BRANCH" != "main" && "$CURRENT_BRANCH" != "master" && "$CURRENT_BRANCH" != "HEAD" ]]; then
        IS_DEV_BRANCH=true
    fi
fi

log "Aktuelle Version: $CURRENT_VERSION"
if $IS_DEV_BRANCH; then
    log "Entwicklungs-Branch aktiv: $CURRENT_BRANCH (überspringe GitHub Release-Check)"
fi

# ═══════════════════════════════════════════════════════════════
# 1) Zuerst: GitHub Release prüfen (nur wenn kein Dev-Branch aktiv ist)
# ═══════════════════════════════════════════════════════════════
if ! $IS_DEV_BRANCH; then
    log "Prüfe GitHub Releases..."
    RELEASE_JSON=$(curl -s -L \
        -H "Accept: application/vnd.github+json" \
        "https://api.github.com/repos/$GITHUB_OWNER/$GITHUB_REPO/releases/latest" 2>/dev/null) || true

    if [[ -n "$RELEASE_JSON" ]] && [[ "$RELEASE_JSON" != *"Not Found"* ]]; then
        LATEST_TAG=$(echo "$RELEASE_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin).get('tag_name',''))" 2>/dev/null || echo "")
    fi
fi

# ═══════════════════════════════════════════════════════════════
# 2) Kein Release oder Dev-Branch? → Git-Branch als Fallback/Quelle verwenden
# ═══════════════════════════════════════════════════════════════
if [[ -z "$LATEST_TAG" ]]; then
    if [[ -d "$MSM_DIR/.git" ]]; then
        UPDATE_MODE="git"
        log "Verwende Git-Branch: $CURRENT_BRANCH..."
        cd "$MSM_DIR"
        git fetch origin "$CURRENT_BRANCH" 2>/dev/null || {
            warn "Konnte origin/$CURRENT_BRANCH nicht fetchen. Prüfe Internet-Verbindung."
            if ! $FORCE; then exit 0; fi
        }
        LOCAL_SHA=$(git rev-parse HEAD 2>/dev/null || echo "")
        REMOTE_SHA=$(git rev-parse "origin/$CURRENT_BRANCH" 2>/dev/null || echo "")

        # Never continue inside a script that is about to overwrite itself.
        # Execute the updater from the target revision in /tmp first.
        if [[ -n "$LOCAL_SHA" && -n "$REMOTE_SHA" && "$LOCAL_SHA" != "$REMOTE_SHA" ]] \
            && [[ "${MSM_UPDATE_STAGE2:-}" != "1" ]]; then
            NEXT_UPDATER="/tmp/msm-update-${REMOTE_SHA:0:12}.sh"
            git show "${REMOTE_SHA}:update.sh" > "$NEXT_UPDATER" \
                || err "Updater der Zielversion konnte nicht geladen werden."
            chmod 700 "$NEXT_UPDATER"
            bash -n "$NEXT_UPDATER" \
                || err "Updater der Zielversion ist syntaktisch ungültig."
            log "Übergabe an geprüften Updater der Zielversion..."
            export MSM_UPDATE_STAGE2=1
            exec bash "$NEXT_UPDATER" "$@"
        fi

        if [[ -z "$LOCAL_SHA" ]] || [[ -z "$REMOTE_SHA" ]]; then
            warn "Konnte Git-Commits nicht ermitteln."
            if ! $FORCE; then exit 0; fi
            LATEST_TAG="unknown"
        elif [[ "$LOCAL_SHA" == "$REMOTE_SHA" ]] && ! $FORCE; then
            if $SYSTEMD_AVAILABLE && ! $CHECK_ONLY \
                && [[ -d "$MSM_DIR/wetter-sidecar" ]] \
                && { [[ ! -f /etc/systemd/system/msm-wetter.service ]] \
                    || ! systemctl is-enabled --quiet msm-wetter.service 2>/dev/null; }; then
                # 5.6.0 -> 5.7.0 hat das Verzeichnis kopiert, aber die Unit mit
                # dem alten Updater nicht angelegt. Ein zweiter Lauf stieg hier
                # bisher aus und ließ den Sidecar dauerhaft aus.
                warn "Wetter-Sidecar ist vorhanden, aber nicht als Dienst eingerichtet; der Lauf richtet ihn jetzt ein."
                FORCE=true
                LATEST_TAG="$CURRENT_BRANCH-${REMOTE_SHA:0:8}"
            else
                ok "Panel ist bereits auf dem neuesten Stand ($CURRENT_BRANCH: ${LOCAL_SHA:0:8})."
                # Recovery: ein frueherer Run (z.B. mit der alten update.sh ohne
                # Chown-Fix) kann Dateien als root zurueckgelassen haben. Bevor wir
                # frueh aussteigen, stellen wir Besitz wieder her, damit der
                # Panel-Service als msm-User schreibend zugreifen kann.
                restore_panel_ownership
                exit 0
            fi
        else
            LATEST_TAG="$CURRENT_BRANCH-${REMOTE_SHA:0:8}"
            log "Neuer Commit auf $CURRENT_BRANCH: ${REMOTE_SHA:0:8}"
        fi
    else
        warn "Kein GitHub-Release und kein Git-Repo gefunden."
        if ! $FORCE; then exit 0; fi
        LATEST_TAG="unknown"
    fi
else
    log "Neueste Release: $LATEST_TAG"
fi

# ── Vergleich (nur bei Release-Mode) ──
if [[ "$UPDATE_MODE" == "release" ]] && [[ "$(normalize_version "$CURRENT_VERSION")" == "$(normalize_version "$LATEST_TAG")" ]] && ! $FORCE; then
    if $SYSTEMD_AVAILABLE && ! $CHECK_ONLY \
        && [[ -d "$MSM_DIR/wetter-sidecar" ]] \
        && { [[ ! -f /etc/systemd/system/msm-wetter.service ]] \
            || ! systemctl is-enabled --quiet msm-wetter.service 2>/dev/null; }; then
        # Siehe Git-Pfad: eine bestehende 5.7.0-Installation holt die fehlende
        # Wetter-Unit beim nächsten Lauf nach, statt vorher auszusteigen.
        warn "Wetter-Sidecar ist vorhanden, aber nicht als Dienst eingerichtet; der Lauf richtet ihn jetzt ein."
        FORCE=true
    else
        ok "Panel ist bereits auf dem neuesten Stand ($CURRENT_VERSION)."
        # Recovery wie im Git-Pfad: Besitz zurueck auf msm, falls ein frueherer
        # Run Dateien als root liegen gelassen hat.
        restore_panel_ownership
        exit 0
    fi
fi

# ── Nur prüfen? ──
if $CHECK_ONLY; then
    echo ""
    if [[ "$UPDATE_MODE" == "git" ]]; then
        echo -e "${YELLOW}Update verfügbar auf $CURRENT_BRANCH!${NC}"
        echo -e "  Aktuell: ${CYAN}${LOCAL_SHA:0:8}${NC}"
        echo -e "  Neu:     ${CYAN}${REMOTE_SHA:0:8}${NC}"
    else
        echo -e "${YELLOW}Update verfügbar!${NC}"
        echo -e "  Aktuell: ${CYAN}$CURRENT_VERSION${NC}"
        echo -e "  Neu:     ${CYAN}$LATEST_TAG${NC}"
    fi
    echo -e "  Installieren: ${BOLD}sudo bash update.sh${NC}"
    echo ""
    exit 0
fi

# ── Auto-Update deaktiviert? ──
if [[ "$AUTO_UPDATE" != "true" ]] && ! $FORCE; then
    warn "Automatisches Update ist deaktiviert."
    echo "  Setze MSM_AUTO_UPDATE=true in $ENV_FILE"
    echo "  Oder führe aus: sudo bash update.sh --force"
    exit 0
fi

# ═══════════════════════════════════════════════════════════════
# Update durchführen
# ═══════════════════════════════════════════════════════════════

write_update_status "running"
echo ""
if [[ "$UPDATE_MODE" == "git" ]]; then
    echo -e "${YELLOW}Update wird installiert:${NC} $CURRENT_BRANCH ${LOCAL_SHA:0:8} → ${REMOTE_SHA:0:8}"
else
    echo -e "${YELLOW}Update wird installiert:${NC} $CURRENT_VERSION → $LATEST_TAG"
fi
echo ""

# ── Backup ──
log "Erstelle Backup..."
mkdir -p "$BACKUP_DIR"
prune_update_backups
MIN_FREE_MB="${MSM_UPDATE_MIN_FREE_MB:-512}"
FREE_MB="$(df -Pk "$MSM_DIR" 2>/dev/null | awk 'NR==2 {print int($4/1024)}' || true)"
if [[ "$FREE_MB" =~ ^[0-9]+$ ]] && (( FREE_MB < MIN_FREE_MB )); then
    err "Zu wenig freier Speicher auf $MSM_DIR (${FREE_MB} MB frei, benötigt mindestens ${MIN_FREE_MB} MB). Alte Backups prüfen oder Platz schaffen."
fi
BACKUP_FILE="$BACKUP_DIR/msm-backup-$(date +%Y%m%d-%H%M%S).tar.gz"

tar -czf "$BACKUP_FILE" \
    -C "$MSM_DIR" \
    --exclude=venv \
    --exclude=node_modules \
    --exclude=__pycache__ \
    --exclude='*.db' \
    --exclude='*.db.*' \
    backend frontend 2>>"$LOG_FILE" \
    || err "Code-/Konfigurationsbackup fehlgeschlagen."
[[ -s "$BACKUP_FILE" ]] || err "Code-/Konfigurationsbackup ist leer."

# PostgreSQL is the only panel database. A remaining SQLite installation has to
# move with an older MSM release first; this version no longer carries the import.
CURRENT_DATABASE_URL=$(grep -E '^MSM_DATABASE_URL=' "$ENV_FILE" | head -1 | cut -d'=' -f2- | sed 's/^"//;s/"$//' || true)
if [[ "$CURRENT_DATABASE_URL" != postgresql* ]]; then
    err "Die Panel-Datenbank ist keine PostgreSQL-Datenbank (MSM_DATABASE_URL). SQLite wird nicht mehr unterstützt — zuerst mit einer älteren MSM-Version nach PostgreSQL umziehen."
fi
DB_BACKUP_FILE="$BACKUP_DIR/msm-postgres-$(date +%Y%m%d-%H%M%S).dump"
DB_BACKUP_HELPER="/tmp/msm-update-db-backup.py"
if [[ "$UPDATE_MODE" == "git" ]]; then
    git show "${REMOTE_SHA}:backend/scripts/update_database_backup.py" > "$DB_BACKUP_HELPER" \
        || err "PostgreSQL-Backuphelfer der Zielversion fehlt."
elif [[ -f "$MSM_DIR/backend/scripts/update_database_backup.py" ]]; then
    cp "$MSM_DIR/backend/scripts/update_database_backup.py" "$DB_BACKUP_HELPER"
else
    curl -fsSL \
        "https://raw.githubusercontent.com/$GITHUB_OWNER/$GITHUB_REPO/$LATEST_TAG/backend/scripts/update_database_backup.py" \
        -o "$DB_BACKUP_HELPER" || err "PostgreSQL-Backuphelfer konnte nicht geladen werden."
fi
python3 -m py_compile "$DB_BACKUP_HELPER" \
    || err "PostgreSQL-Backuphelfer ist ungültig."
python3 "$DB_BACKUP_HELPER" --env-file "$ENV_FILE" --output "$DB_BACKUP_FILE" \
    2>&1 | tee -a "$LOG_FILE" || err "PostgreSQL-Sicherung fehlgeschlagen. Update abgebrochen."

ok "Code-/Konfigurationsbackup erstellt: $BACKUP_FILE"
ok "Datenbank-Backup erstellt und verifiziert: $DB_BACKUP_FILE"

# ── Git Pull oder Tarball ──
cd "$MSM_DIR"
OLD_COMMIT_SHA=""
if [[ -d "$MSM_DIR/.git" ]]; then
    OLD_COMMIT_SHA=$(git rev-parse HEAD 2>/dev/null || echo "")
fi

if [[ "$UPDATE_MODE" == "git" ]]; then
    log "Aktualisiere via Git pull..."
    if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
        err "Lokale Änderungen erkannt. Update sicher abgebrochen; bitte Änderungen zuerst sichern."
    fi
    git pull --ff-only origin "$CURRENT_BRANCH" \
        || err "Git-Update ist kein sicherer Fast-Forward und wurde abgebrochen."
    # Bestehendes frontend/dist bleibt bis zum atomaren Swap aktiv!
    # git pull lief als root -> neue/geaenderte Dateien sind jetzt root-owned.
    # Ohne den folgenden Chown scheitert `su - msm -c 'npm install'` mit EACCES
    # auf z.B. frontend/package-lock.json.
    restore_panel_ownership
elif [[ -d ".git" ]]; then
    log "Aktualisiere via Git checkout..."
    git fetch origin --tags --force
    git checkout "$LATEST_TAG" || {
        err "Konnte nicht auf $LATEST_TAG wechseln. Rollback..."
        git checkout "$CURRENT_VERSION" 2>/dev/null || true
        exit 1
    }
    restore_panel_ownership
else
    log "Lade Release-Tarball..."
    readarray -t RELEASE_URLS < <(echo "$RELEASE_JSON" | python3 -c '
import sys, json
data = json.load(sys.stdin)
expected = "msm-panel-{}.tar.gz".format(data.get("tag_name", ""))
tarball_url = ""
checksum_url = ""
for asset in data.get("assets", []):
    if asset.get("name") == expected:
        tarball_url = asset.get("browser_download_url", "")
    elif asset.get("name") == "SHA256SUMS":
        checksum_url = asset.get("browser_download_url", "")
print(tarball_url)
print(checksum_url)
' 2>/dev/null || true)
    TARBALL_URL="${RELEASE_URLS[0]:-}"
    CHECKSUM_URL="${RELEASE_URLS[1]:-}"

    if [[ -z "$TARBALL_URL" || -z "$CHECKSUM_URL" ]]; then
        warn "Kein vollständig prüfbares Panel-Artefakt gefunden. Versuche git clone..."
        git clone --depth 1 --branch "$LATEST_TAG" \
            "https://github.com/$GITHUB_OWNER/$GITHUB_REPO.git" /tmp/msm-update
        cp -r /tmp/msm-update/* "$MSM_DIR/"
        rm -rf /tmp/msm-update
    else
        RELEASE_TMP=$(mktemp -d /tmp/msm-release-update.XXXXXX)
        PANEL_ASSET="msm-panel-$LATEST_TAG.tar.gz"
        curl -fsSL "$TARBALL_URL" -o "$RELEASE_TMP/$PANEL_ASSET" \
            || err "Panel-Release konnte nicht geladen werden."
        curl -fsSL "$CHECKSUM_URL" -o "$RELEASE_TMP/SHA256SUMS" \
            || err "Release-Prüfsummen konnten nicht geladen werden."
        awk -v expected="$PANEL_ASSET" \
            '$2 == expected && $1 ~ /^[[:xdigit:]]{64}$/ { print; found=1 } END { exit found ? 0 : 1 }' \
            "$RELEASE_TMP/SHA256SUMS" > "$RELEASE_TMP/panel.sha256" \
            || err "Prüfsumme für Panel-Artefakt fehlt oder ist ungültig."
        (cd "$RELEASE_TMP" && sha256sum --check panel.sha256) \
            || err "Panel-Release hat eine ungültige Prüfsumme."
        tar -xzf "$RELEASE_TMP/$PANEL_ASSET" -C "$RELEASE_TMP" \
            || err "Panel-Release konnte nicht sicher entpackt werden."
        EXTRACTED="$RELEASE_TMP/mauntingservermanager-$LATEST_TAG"
        [[ -d "$EXTRACTED/backend" && -f "$EXTRACTED/update.sh" ]] \
            || err "Panel-Release hat nicht die erwartete Struktur."
        cp -r "$EXTRACTED"/. "$MSM_DIR/"
        rm -rf "$RELEASE_TMP"
    fi
    restore_panel_ownership
fi

NEW_COMMIT_SHA=""
if [[ -d "$MSM_DIR/.git" ]]; then
    NEW_COMMIT_SHA=$(git rev-parse HEAD 2>/dev/null || echo "")
fi

if ! $RESTART_ALL && [[ -n "$OLD_COMMIT_SHA" && -n "$NEW_COMMIT_SHA" && "$OLD_COMMIT_SHA" != "$NEW_COMMIT_SHA" ]]; then
    CHANGED_FILES=$(git diff --name-only "$OLD_COMMIT_SHA" "$NEW_COMMIT_SHA" 2>/dev/null || true)
    if [[ -n "$CHANGED_FILES" ]]; then
        NEED_FRONTEND=false
        NEED_BACKEND=false
        NEED_AGENT=false
        NEED_DIS=false
        NEED_DOCS=false
        NEED_SEARXNG=false
        NEED_WETTER=false
        NEED_LIVEKIT=false
        while IFS= read -r _cf; do
            case "$_cf" in
                frontend/*) NEED_FRONTEND=true ;;
                backend/*|scripts/*|update.sh|msm.service.template) NEED_BACKEND=true ;;
                msm-agent/*|helper-scripts/install-msm-agent.sh) NEED_AGENT=true ;;
                dis-sidecar/*) NEED_DIS=true ;;
                docs-sidecar/*) NEED_DOCS=true ;;
                searxng-sidecar/*) NEED_SEARXNG=true ;;
                wetter-sidecar/*) NEED_WETTER=true ;;
                livekit-sidecar/*) NEED_LIVEKIT=true ;;
            esac
        done <<< "$CHANGED_FILES"
        log "Betroffene Bereiche: frontend=$NEED_FRONTEND backend=$NEED_BACKEND agent=$NEED_AGENT dis=$NEED_DIS docs=$NEED_DOCS"
    fi
fi

# Fehlende Artefakte oder nicht laufende Dienste sicherheitshalber mitziehen
if [[ ! -f "$MSM_DIR/frontend/dist/index.html" ]]; then
    NEED_FRONTEND=true
fi
if $SYSTEMD_AVAILABLE; then
    systemctl is-active --quiet msm-panel.service 2>/dev/null || NEED_BACKEND=true
    systemctl is-active --quiet msm-dis-sidecar.service 2>/dev/null || NEED_DIS=true
fi

# ── sudoers + iptables-Wrapper direkt als root schreiben (Sicherheitsfix) ──
# Nie aus dem (nach restore_panel_ownership) msm-owned $MSM_DIR lesen.
# Direkte Heredocs als root (Wrapper + Policy). SSOT im Repo bleibt Review-Master.
if [[ -d /etc/sudoers.d ]]; then
    log "Aktualisiere sudoers-Regeln..."
    mkdir -p /usr/local/sbin
    # Wrapper direkt als root (inkl. apply-isolation + quota)
    cat > /usr/local/sbin/msm-iptables <<'WRAPEOF'
#!/bin/sh
set -eu
IPT="/usr/sbin/iptables"
if [ ! -x "$IPT" ]; then
    IPT="$(command -v iptables 2>/dev/null || echo /usr/sbin/iptables)"
fi
if [ $# -eq 0 ]; then
    printf 'msm-iptables: refused disallowed invocation (no args)\n' >&2
    exit 1
fi
case "${1:-}" in
    --version)
        exec "$IPT" "$@"
        ;;
    -L)
        if [ $# -eq 3 ] && [ "${2:-}" = "DOCKER-USER" ] && [ "${3:-}" = "-n" ]; then
            exec "$IPT" "$@"
        fi
        ;;
    -C|-A|-D|-I)
        if [ "${2:-}" = "DOCKER-USER" ]; then
            exec "$IPT" "$@"
        fi
        ;;
    apply-isolation)
        if [ $# -eq 2 ]; then
            exec /usr/bin/python3 - "$2" <<'PYEOF'
import ipaddress, json, os, pwd, re, shutil, subprocess, sys
IPT = shutil.which("iptables") or "/usr/sbin/iptables"
IPT6 = shutil.which("ip6tables") or "/usr/sbin/ip6tables"
NSENTER = shutil.which("nsenter") or "/usr/bin/nsenter"
CHAIN_EGRESS, CHAIN_ISO, CHAIN_OUT = "MSM-EGRESS-BLOCK", "MSM-ISOLATION", "MSM-DOCKER-OUTPUT"
BRIDGE_RE = re.compile(r"^(docker0|br-[0-9a-f]{12})$")

def _norm_nets(items, *, v6=False, limit=128):
    if not isinstance(items, list) or len(items) > limit:
        raise ValueError("invalid network list")
    cls = ipaddress.IPv6Network if v6 else ipaddress.IPv4Network
    return [str(cls(str(i).strip(), strict=False)) for i in items]

def _parse(raw):
    p = json.loads(raw)
    if not isinstance(p, dict):
        raise ValueError("plan must be JSON object")
    grants = []
    for g in (p.get("db_allows") or [])[:512]:
        port = int(g["port"])
        if port < 1 or port > 65535:
            raise ValueError("invalid port")
        grants.append((
            str(ipaddress.IPv4Network(str(g["src"]).strip(), strict=False)),
            str(ipaddress.IPv4Network(str(g["dst"]).strip(), strict=False)),
            str(port),
        ))
    bridges = []
    for b in (p.get("icc_drop_bridges") or [])[:512]:
        bs = str(b).strip()
        if not BRIDGE_RE.match(bs):
            raise ValueError("invalid bridge")
        bridges.append(bs)
    gws = [f"{ipaddress.IPv4Address(str(g).strip().split('/', 1)[0])}/32" for g in (p.get("dns_gateways") or [])[:128]]
    return {
        "blocked_v4": _norm_nets(p.get("blocked_v4") or []),
        "blocked_v6": _norm_nets(p.get("blocked_v6") or [], v6=True),
        "sources": _norm_nets(p.get("container_sources") or [], limit=64),
        "gateways": list(dict.fromkeys(gws)),
        "grants": grants,
        "bridges": list(dict.fromkeys(bridges)),
    }

def _run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=10)

def _apply_nf(prefix, binary, data, *, v6=False):
    cmds = [["-N", CHAIN_EGRESS], ["-F", CHAIN_EGRESS], ["-N", CHAIN_ISO], ["-F", CHAIN_ISO], ["-N", "DOCKER-USER"]]
    if v6:
        for c in data["blocked_v6"]:
            cmds.append(["-A", CHAIN_EGRESS, "-d", c, "-j", "DROP"])
        cmds += [["-A", CHAIN_EGRESS, "-j", "RETURN"], ["-A", CHAIN_ISO, "-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED", "-j", "ACCEPT"], ["-A", CHAIN_ISO, "-i", "br-+", "-j", CHAIN_EGRESS], ["-A", CHAIN_ISO, "-i", "docker0", "-j", CHAIN_EGRESS], ["-A", CHAIN_ISO, "-j", "RETURN"]]
    else:
        for c in data["blocked_v4"]:
            cmds.append(["-A", CHAIN_EGRESS, "-d", c, "-j", "DROP"])
        cmds += [["-A", CHAIN_EGRESS, "-j", "RETURN"], ["-A", CHAIN_ISO, "-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED", "-j", "ACCEPT"]]
        for s, d, port in data["grants"]:
            cmds.append(["-A", CHAIN_ISO, "-s", s, "-d", d, "-p", "tcp", "--dport", port, "-j", "ACCEPT"])
        for gw in data["gateways"]:
            for proto in ("udp", "tcp"):
                cmds.append(["-A", CHAIN_ISO, "-d", gw, "-p", proto, "--dport", "53", "-j", "ACCEPT"])
        for br in data["bridges"]:
            cmds.append(["-A", CHAIN_ISO, "-i", br, "-o", br, "-j", "DROP"])
        for sn in data["sources"]:
            cmds.append(["-A", CHAIN_ISO, "-s", sn, "-j", CHAIN_EGRESS])
        cmds += [["-A", CHAIN_ISO, "-i", "br-+", "-j", CHAIN_EGRESS], ["-A", CHAIN_ISO, "-i", "docker0", "-j", CHAIN_EGRESS], ["-A", CHAIN_ISO, "-j", "RETURN"]]
    for a in cmds:
        r = _run([*prefix, binary, "-w", "5", *a])
        if r.returncode != 0 and a[0] != "-N":
            return False
    if _run([*prefix, binary, "-w", "5", "-C", "DOCKER-USER", "-j", CHAIN_ISO]).returncode != 0:
        if _run([*prefix, binary, "-w", "5", "-I", "DOCKER-USER", "1", "-j", CHAIN_ISO]).returncode != 0:
            return False
    return True

def _resolv_ns():
    v4, v6 = ["127.0.0.53", "127.0.0.1"], ["::1"]
    try:
        with open("/etc/resolv.conf", "r", encoding="utf-8") as fh:
            for line in fh:
                parts = line.strip().split()
                if len(parts) >= 2 and parts[0] == "nameserver":
                    try:
                        ip = ipaddress.ip_address(parts[1])
                        (v4 if ip.version == 4 else v6).append(str(ip))
                    except ValueError:
                        pass
    except OSError:
        pass
    return list(dict.fromkeys(v4)), list(dict.fromkeys(v6))

def _apply_output_guard(data):
    try:
        uid = str(pwd.getpwnam("msm-docker").pw_uid)
    except KeyError:
        return True
    ns4, ns6 = _resolv_ns()
    cmds = [["-N", CHAIN_OUT], ["-F", CHAIN_OUT], ["-A", CHAIN_OUT, "-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED", "-j", "ACCEPT"]]
    for ns in ns4:
        for proto in ("udp", "tcp"):
            cmds.append(["-A", CHAIN_OUT, "-d", f"{ns}/32", "-p", proto, "--dport", "53", "-j", "ACCEPT"])
    for c in data["blocked_v4"]:
        cmds.append(["-A", CHAIN_OUT, "-d", c, "-j", "DROP"])
    cmds.append(["-A", CHAIN_OUT, "-j", "RETURN"])
    for a in cmds:
        r = _run([IPT, "-w", "5", *a])
        if r.returncode != 0 and a[0] != "-N":
            return False
    if _run([IPT, "-w", "5", "-C", "OUTPUT", "-m", "owner", "--uid-owner", uid, "-j", CHAIN_OUT]).returncode != 0:
        _run([IPT, "-w", "5", "-I", "OUTPUT", "1", "-m", "owner", "--uid-owner", uid, "-j", CHAIN_OUT])
    if os.path.exists(IPT6):
        c6 = [["-N", CHAIN_OUT], ["-F", CHAIN_OUT], ["-A", CHAIN_OUT, "-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED", "-j", "ACCEPT"]]
        for ns in ns6:
            for proto in ("udp", "tcp"):
                c6.append(["-A", CHAIN_OUT, "-d", f"{ns}/128", "-p", proto, "--dport", "53", "-j", "ACCEPT"])
        for c in data["blocked_v6"]:
            c6.append(["-A", CHAIN_OUT, "-d", c, "-j", "DROP"])
        c6.append(["-A", CHAIN_OUT, "-j", "RETURN"])
        for a in c6:
            _run([IPT6, "-w", "5", *a])
        if _run([IPT6, "-w", "5", "-C", "OUTPUT", "-m", "owner", "--uid-owner", uid, "-j", CHAIN_OUT]).returncode != 0:
            _run([IPT6, "-w", "5", "-I", "OUTPUT", "1", "-m", "owner", "--uid-owner", uid, "-j", CHAIN_OUT])
    return True

def _rootless_pids():
    try:
        self_ns = os.readlink("/proc/self/ns/net")
    except OSError:
        return []
    out = []
    for ent in os.listdir("/proc"):
        if not ent.isdigit():
            continue
        pid = int(ent)
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                cmd = fh.read().replace(b"\x00", b" ").decode("utf-8", "ignore").lower()
            if ("rootlesskit" in cmd or "dockerd-rootless" in cmd) and os.readlink(f"/proc/{pid}/ns/net") != self_ns:
                out.append(pid)
        except OSError:
            continue
    return out

parsed = _parse(sys.argv[1])
ok = _apply_nf([], IPT, parsed, v6=False)
if os.path.exists(IPT6):
    _apply_nf([], IPT6, parsed, v6=True)
for rpid in _rootless_pids():
    pfx = [NSENTER, "--user", "--net", "-t", str(rpid)]
    if _apply_nf(pfx, IPT, parsed, v6=False):
        ok = True
    if os.path.exists(IPT6):
        _apply_nf(pfx, IPT6, parsed, v6=True)
sys.exit(0 if (ok and _apply_output_guard(parsed)) else 1)
PYEOF
        fi
        ;;
esac
printf 'msm-iptables: refused disallowed invocation\n' >&2
exit 1
WRAPEOF
    chown root:root /usr/local/sbin/msm-iptables
    chmod 755 /usr/local/sbin/msm-iptables

    cat > /usr/local/sbin/msm-quota <<'QUOTAEOF'
#!/usr/bin/env bash
set -euo pipefail
BASE_DIR="${MSM_QUOTA_SERVERS_DIR:-/opt/msm/servers}"
IMG_DIR="${MSM_QUOTA_IMAGE_DIR:-/var/lib/msm-quotas}"
FSTAB_FILE="/etc/fstab"
validate_sid() { case "${1:-}" in ""|*[!0-9]*|0*) return 1 ;; esac; }
validate_limit_mb() { case "${1:-}" in ""|*[!0-9]*|0*) return 1 ;; esac; [ "$1" -ge 1024 ] && [ "$1" -le 104857600 ]; }
resolve_owners() {
    AGENT_USER=$(id -u msm-agent >/dev/null 2>&1 && echo msm-agent || echo msm)
    DOCKER_USER=$(id -u msm-docker >/dev/null 2>&1 && echo msm-docker || echo "$AGENT_USER")
    SERVERS_GROUP=$(getent group msm-servers >/dev/null 2>&1 && echo msm-servers || echo "$AGENT_USER")
}
apply_shared_acl() {
    local target="$1"
    resolve_owners
    chown "$DOCKER_USER:$SERVERS_GROUP" "$target"
    chmod 2770 "$target"
    command -v setfacl >/dev/null 2>&1 && setfacl -R -m "u:${AGENT_USER}:rwX,u:${DOCKER_USER}:rwX,d:u:${AGENT_USER}:rwX,d:u:${DOCKER_USER}:rwX,m::rwx" "$target" 2>/dev/null || true
}
ensure_safe_dir() {
    local sid="$1"
    [ ! -L "$BASE_DIR" ] || exit 1
    mkdir -p "$BASE_DIR"
    local srv_dir="${BASE_DIR}/${sid}"
    [ ! -L "$srv_dir" ] || exit 1
    mkdir -p "$srv_dir"
    local rb rs
    rb="$(readlink -f "$BASE_DIR")"; rs="$(readlink -f "$srv_dir")"
    [ "$rs" = "${rb}/${sid}" ] || exit 1
    SRV_DIR="$rs"
}
rm_fstab() {
    local marker="# MSM-QUOTA-SRV-${1}"
    [ -f "$FSTAB_FILE" ] || return 0
    if grep -qF "$marker" "$FSTAB_FILE" 2>/dev/null; then
        local t; t="$(mktemp /tmp/msm-fstab.XXXXXX)"
        grep -vF "$marker" "$FSTAB_FILE" > "$t" || true
        cat "$t" > "$FSTAB_FILE"; rm -f "$t"
    fi
}
case "${1:-}" in
    --version) printf 'msm-quota 1.0\n'; exit 0 ;;
    apply-prjquota)
        [ $# -eq 3 ] && validate_sid "$2" && validate_limit_mb "$3" || exit 2
        ensure_safe_dir "$2"; proj_id=$((10000 + $2))
        mnt="$(findmnt -rn -T "$SRV_DIR" -o TARGET | head -n1)"
        fstype="$(findmnt -rn -T "$SRV_DIR" -o FSTYPE | head -n1)"
        opts="$(findmnt -rn -T "$SRV_DIR" -o OPTIONS | head -n1)"
        case ",${opts}," in *,prjquota,*|*,pquota,*|*,uqnoenforce,*) ;; *) exit 3 ;; esac
        apply_shared_acl "$SRV_DIR"
        if [ "$fstype" = "xfs" ] && command -v xfs_quota >/dev/null 2>&1; then
            xfs_quota -x -c "project -s -p ${SRV_DIR} ${proj_id}" "$mnt"
            xfs_quota -x -c "limit -p bsoft=${3}m bhard=${3}m ${proj_id}" "$mnt"
            exit 0
        elif [ "$fstype" = "ext4" ] && command -v chattr >/dev/null 2>&1 && command -v setquota >/dev/null 2>&1; then
            chattr -R +P -p "$proj_id" "$SRV_DIR"; kb=$(($3 * 1024))
            setquota -P "$proj_id" "$kb" "$kb" 0 0 "$mnt"
            exit 0
        fi
        exit 3
        ;;
    apply-loopback)
        [ $# -eq 3 ] && validate_sid "$2" && validate_limit_mb "$3" || exit 2
        ensure_safe_dir "$2"; mkdir -p "$IMG_DIR"; chmod 0700 "$IMG_DIR"
        img="${IMG_DIR}/srv-${2}.img"; marker="# MSM-QUOTA-SRV-${2}"
        msrc="$(findmnt -rn -M "$SRV_DIR" -o SOURCE 2>/dev/null | head -n1 || true)"
        if [ -n "$msrc" ]; then
            cb="$(stat -c '%s' "$img" 2>/dev/null || echo 0)"; cm=$((cb / 1048576))
            if [ "$3" -gt "$cm" ]; then
                truncate -s "${3}M" "$img"; losetup -c "$msrc" 2>/dev/null || true; resize2fs "$msrc" >/dev/null
            elif [ "$3" -lt "$cm" ]; then
                umount "$SRV_DIR"; e2fsck -fy "$img" >/dev/null 2>&1 || true; resize2fs "$img" "${3}M" >/dev/null
                truncate -s "${3}M" "$img"; mount -o loop,nosuid,nodev "$img" "$SRV_DIR"
            fi
        else
            [ -f "$img" ] || { truncate -s "${3}M" "$img"; mkfs.ext4 -q -F "$img"; }
            if [ -n "$(ls -A "$SRV_DIR" 2>/dev/null || true)" ]; then
                st="$(mktemp -d /run/msm-quota-stage.XXXXXX)"
                mount -o loop,nosuid,nodev "$img" "$st"
                cp -a "${SRV_DIR}/." "${st}/"
                umount "$st"; rmdir "$st"
                find "$SRV_DIR" -mindepth 1 -maxdepth 1 -exec rm -rf {} +
            fi
            mount -o loop,nosuid,nodev "$img" "$SRV_DIR"
        fi
        rm_fstab "$2"; printf '%s %s ext4 loop,nosuid,nodev,nofail 0 0 %s\n' "$img" "$SRV_DIR" "$marker" >> "$FSTAB_FILE"
        apply_shared_acl "$SRV_DIR"
        ;;
    remove)
        [ $# -eq 2 ] && validate_sid "$2" || exit 2
        srv_dir="${BASE_DIR}/${2}"; img="${IMG_DIR}/srv-${2}.img"
        mountpoint -q "$srv_dir" 2>/dev/null && { umount "$srv_dir" 2>/dev/null || umount -l "$srv_dir" 2>/dev/null || true; }
        rm_fstab "$2"
        if [ -f "$img" ]; then
            command -v losetup >/dev/null 2>&1 && for dev in $(losetup -j "$img" | cut -d: -f1); do losetup -d "$dev" 2>/dev/null || true; done
            rm -f "$img"
        fi
        if [ -d "$srv_dir" ] && [ ! -L "$srv_dir" ]; then
            mnt="$(findmnt -rn -T "$srv_dir" -o TARGET | head -n1 || true)"
            fstype="$(findmnt -rn -T "$srv_dir" -o FSTYPE | head -n1 || true)"
            proj_id=$((10000 + $2))
            [ "$fstype" = "xfs" ] && command -v xfs_quota >/dev/null 2>&1 && [ -n "$mnt" ] && xfs_quota -x -c "limit -p bsoft=0 bhard=0 ${proj_id}" "$mnt" 2>/dev/null || true
            [ "$fstype" = "ext4" ] && command -v setquota >/dev/null 2>&1 && [ -n "$mnt" ] && setquota -P "$proj_id" 0 0 0 0 "$mnt" 2>/dev/null || true
        fi
        ;;
    *) printf 'msm-quota: disallowed invocation\n' >&2; exit 1 ;;
esac
QUOTAEOF
    chown root:root /usr/local/sbin/msm-quota
    chmod 755 /usr/local/sbin/msm-quota

    # Server-Ownership-Wrapper (Root-Gate für Rootless-Docker-Sub-UID-Abgleich)
    cat > /usr/local/sbin/msm-server-chown <<'CHOWNEOF'
#!/usr/bin/env bash
# MSM Server Ownership Wrapper — narrow root-only privilege boundary.
# Invoked exclusively via `sudo -n /usr/local/sbin/msm-server-chown ...` by `msm-agent`.
set -euo pipefail

BASE_DIR="${MSM_SERVERS_DIR:-/opt/msm/servers}"
DOCKER_USER="${MSM_DOCKER_USER:-msm-docker}"
SUBUID_FILE="${MSM_SUBUID_FILE:-/etc/subuid}"
SUBGID_FILE="${MSM_SUBGID_FILE:-/etc/subgid}"

die() {
    printf 'msm-server-chown: %s\n' "$*" >&2
    exit 1
}

if [[ $# -eq 1 && "$1" == "--version" ]]; then
    printf 'msm-server-chown 1.0\n'
    exit 0
fi

if [[ $# -ne 4 || "$1" != "align" ]]; then
    die "disallowed invocation (expected: align <server_key> <container_uid> <container_gid>)"
fi

SERVER_KEY="$2"
CONTAINER_UID="$3"
CONTAINER_GID="$4"

if [[ ! "$SERVER_KEY" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$ ]] || [[ "$SERVER_KEY" == *".."* ]]; then
    die "invalid server_key"
fi
if [[ ! "$CONTAINER_UID" =~ ^[0-9]{1,5}$ ]] || [[ ! "$CONTAINER_GID" =~ ^[0-9]{1,5}$ ]]; then
    die "invalid container uid/gid"
fi
if (( CONTAINER_UID > 65534 || CONTAINER_GID > 65534 )); then
    die "container uid/gid out of allowed range (0..65534)"
fi

[[ -d "$BASE_DIR" && ! -L "$BASE_DIR" ]] || die "base directory missing or is a symlink: $BASE_DIR"
REAL_BASE="$(realpath -e -- "$BASE_DIR")" || die "failed to resolve base directory"

RAW_TARGET="$REAL_BASE/$SERVER_KEY"
[[ -e "$RAW_TARGET" ]] || die "server directory does not exist: $SERVER_KEY"
[[ ! -L "$RAW_TARGET" ]] || die "refusing symlink server directory: $SERVER_KEY"
[[ -d "$RAW_TARGET" ]] || die "target is not a directory: $SERVER_KEY"

REAL_TARGET="$(realpath -e -- "$RAW_TARGET")" || die "failed to resolve target directory"
if [[ "$REAL_TARGET" == "$REAL_BASE" || "$(dirname -- "$REAL_TARGET")" != "$REAL_BASE" ]]; then
    die "target must be a direct child of $REAL_BASE"
fi

map_id() {
    local kind="$1"
    local cid="$2"
    local map_file="$3"
    local user_name="$4"
    local base_host_id=""
    local entry_user start count _rest

    if [[ -r "$map_file" ]]; then
        while IFS=: read -r entry_user start count _rest; do
            if [[ "$entry_user" == "$user_name" && "$start" =~ ^[0-9]+$ && "$count" =~ ^[0-9]+$ && "$count" -gt 0 ]]; then
                if (( cid == 0 )); then
                    if [[ "$kind" == "uid" ]]; then
                        base_host_id="$(id -u -- "$user_name" 2>/dev/null || true)"
                    else
                        base_host_id="$(id -g -- "$user_name" 2>/dev/null || true)"
                    fi
                    [[ "$base_host_id" =~ ^[0-9]+$ ]] || die "failed to resolve host $kind for $user_name"
                    printf '%s\n' "$base_host_id"
                    return 0
                fi
                if (( cid > count )); then
                    die "container $kind $cid exceeds sub$kind range ($count) for $user_name"
                fi
                printf '%s\n' "$(( start + cid - 1 ))"
                return 0
            fi
        done < "$map_file"
    fi
    printf '%s\n' "$cid"
}

HOST_UID="$(map_id uid "$CONTAINER_UID" "$SUBUID_FILE" "$DOCKER_USER")"
HOST_GID="$(map_id gid "$CONTAINER_GID" "$SUBGID_FILE" "$DOCKER_USER")"

find -P "$REAL_TARGET" -xdev \
    \( -path "$REAL_TARGET/pgdata" \
       -o -path "$REAL_TARGET/tls" \
       -o -path "$REAL_TARGET/.msm/postgres-data" \
       -o -path "$REAL_TARGET/lost+found" \) -prune \
    -o \( ! -uid "$HOST_UID" -o ! -gid "$HOST_GID" \) -exec chown -h "$HOST_UID:$HOST_GID" {} +

find -P "$REAL_TARGET" -xdev \
    \( -path "$REAL_TARGET/pgdata" \
       -o -path "$REAL_TARGET/tls" \
       -o -path "$REAL_TARGET/.msm/postgres-data" \
       -o -path "$REAL_TARGET/lost+found" \) -prune \
    -o -type d -perm -2000 -exec chmod g-s {} +

ACTUAL_UID="$(stat -c '%u' -- "$REAL_TARGET")"
ACTUAL_GID="$(stat -c '%g' -- "$REAL_TARGET")"
if [[ "$ACTUAL_UID" != "$HOST_UID" || "$ACTUAL_GID" != "$HOST_GID" ]]; then
    die "post-align check failed for $SERVER_KEY: got $ACTUAL_UID:$ACTUAL_GID, expected $HOST_UID:$HOST_GID"
fi

printf 'ok %s %s:%s\n' "$SERVER_KEY" "$HOST_UID" "$HOST_GID"
CHOWNEOF
    chown root:root /usr/local/sbin/msm-server-chown
    chmod 755 /usr/local/sbin/msm-server-chown

    # Caddy-Wrapper (Root-Gate für Caddyfile-Konfigurationen)
    cat > /usr/local/sbin/msm-caddy <<'CADDYEOF'
#!/bin/sh
# MSM Caddy wrapper — thin, root-owned privilege gate for Caddy vhost management.
set -eu
STAGING_DIR="/opt/msm/caddy-staging"
CADDY_CONF_DIR="/etc/caddy/conf.d"
CADDYFILE="/etc/caddy/Caddyfile"
CADDY_LOG_DIR="/var/log/caddy"
if [ $# -eq 0 ]; then
    printf 'msm-caddy: refused disallowed invocation (no args)\n' >&2
    exit 1
fi
ACTION="${1:-}"
validate_server_id() {
    sid="${1:-}"
    case "$sid" in
        ''|*[!0-9]*)
            printf 'msm-caddy: invalid server_id: %s\n' "$sid" >&2
            exit 1
            ;;
    esac
}
ensure_caddy_log_ownership() {
    if [ -d "$CADDY_LOG_DIR" ] && id caddy >/dev/null 2>&1; then
        chown -R caddy:caddy "$CADDY_LOG_DIR" 2>/dev/null || true
    fi
}
validate_caddyfile() {
    ensure_caddy_log_ownership
    rc=0
    if id caddy >/dev/null 2>&1 && command -v su >/dev/null 2>&1; then
        su -s /bin/sh caddy -c "caddy validate --config '$CADDYFILE' --adapter caddyfile" 2>&1 || rc=$?
    else
        caddy validate --config "$CADDYFILE" --adapter caddyfile 2>&1 || rc=$?
    fi
    ensure_caddy_log_ownership
    return "$rc"
}
case "$ACTION" in
    apply)
        if [ $# -ne 2 ]; then
            printf 'msm-caddy: usage: msm-caddy apply <server_id>\n' >&2
            exit 1
        fi
        SERVER_ID="$2"
        validate_server_id "$SERVER_ID"
        SOURCE_FILE="${STAGING_DIR}/app_${SERVER_ID}.conf"
        TARGET_FILE="${CADDY_CONF_DIR}/app_${SERVER_ID}.conf"
        TMP_FILE="${CADDY_CONF_DIR}/.app_${SERVER_ID}.conf.tmp"
        if [ ! -f "$SOURCE_FILE" ]; then
            printf 'msm-caddy: staging file not found: %s\n' "$SOURCE_FILE" >&2
            exit 1
        fi
        mkdir -p "$CADDY_CONF_DIR"
        cp "$SOURCE_FILE" "$TMP_FILE"
        chmod 0640 "$TMP_FILE"
        if getent group caddy >/dev/null 2>&1; then
            chown root:caddy "$TMP_FILE"
        else
            chown root:root "$TMP_FILE"
        fi
        mv -f "$TMP_FILE" "$TARGET_FILE"
        if [ -f "$CADDYFILE" ] && command -v caddy >/dev/null 2>&1; then
            VAL_OUTPUT=""
            if ! VAL_OUTPUT=$(validate_caddyfile); then
                printf 'msm-caddy: caddy validate failed for server %s: %s\n' "$SERVER_ID" "$VAL_OUTPUT" >&2
                rm -f "$TARGET_FILE"
                exit 1
            fi
        fi
        if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet caddy 2>/dev/null; then
            systemctl reload caddy
        elif command -v caddy >/dev/null 2>&1; then
            caddy reload --config "$CADDYFILE" --adapter caddyfile 2>/dev/null || true
        fi
        exit 0
        ;;
    remove)
        if [ $# -ne 2 ]; then
            printf 'msm-caddy: usage: msm-caddy remove <server_id>\n' >&2
            exit 1
        fi
        SERVER_ID="$2"
        validate_server_id "$SERVER_ID"
        rm -f "${CADDY_CONF_DIR}/app_${SERVER_ID}.conf"
        rm -f "${STAGING_DIR}/app_${SERVER_ID}.conf"
        if [ -f "$CADDYFILE" ] && command -v caddy >/dev/null 2>&1; then
            validate_caddyfile >/dev/null 2>&1 || true
        fi
        if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet caddy 2>/dev/null; then
            systemctl reload caddy 2>/dev/null || true
        elif command -v caddy >/dev/null 2>&1; then
            caddy reload --config "$CADDYFILE" --adapter caddyfile 2>/dev/null || true
        fi
        exit 0
        ;;
    apply-status)
        if [ $# -ne 2 ]; then
            printf 'msm-caddy: usage: msm-caddy apply-status <page_id>\n' >&2
            exit 1
        fi
        PAGE_ID="$2"
        validate_server_id "$PAGE_ID"
        SOURCE_FILE="${STAGING_DIR}/status_${PAGE_ID}.conf"
        TARGET_FILE="${CADDY_CONF_DIR}/status_${PAGE_ID}.conf"
        TMP_FILE="${CADDY_CONF_DIR}/.status_${PAGE_ID}.conf.tmp"
        if [ ! -f "$SOURCE_FILE" ]; then
            printf 'msm-caddy: staging file not found: %s\n' "$SOURCE_FILE" >&2
            exit 1
        fi
        mkdir -p "$CADDY_CONF_DIR"
        cp "$SOURCE_FILE" "$TMP_FILE"
        chmod 0640 "$TMP_FILE"
        if getent group caddy >/dev/null 2>&1; then
            chown root:caddy "$TMP_FILE"
        else
            chown root:root "$TMP_FILE"
        fi
        mv -f "$TMP_FILE" "$TARGET_FILE"
        if [ -f "$CADDYFILE" ] && command -v caddy >/dev/null 2>&1; then
            VAL_OUTPUT=""
            if ! VAL_OUTPUT=$(validate_caddyfile); then
                printf 'msm-caddy: caddy validate failed for status page %s: %s\n' "$PAGE_ID" "$VAL_OUTPUT" >&2
                rm -f "$TARGET_FILE"
                exit 1
            fi
        fi
        if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet caddy 2>/dev/null; then
            systemctl reload caddy
        elif command -v caddy >/dev/null 2>&1; then
            caddy reload --config "$CADDYFILE" --adapter caddyfile 2>/dev/null || true
        fi
        exit 0
        ;;
    remove-status)
        if [ $# -ne 2 ]; then
            printf 'msm-caddy: usage: msm-caddy remove-status <page_id>\n' >&2
            exit 1
        fi
        PAGE_ID="$2"
        validate_server_id "$PAGE_ID"
        rm -f "${CADDY_CONF_DIR}/status_${PAGE_ID}.conf"
        rm -f "${STAGING_DIR}/status_${PAGE_ID}.conf"
        if [ -f "$CADDYFILE" ] && command -v caddy >/dev/null 2>&1; then
            validate_caddyfile >/dev/null 2>&1 || true
        fi
        if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet caddy 2>/dev/null; then
            systemctl reload caddy 2>/dev/null || true
        elif command -v caddy >/dev/null 2>&1; then
            caddy reload --config "$CADDYFILE" --adapter caddyfile 2>/dev/null || true
        fi
        exit 0
        ;;
    reload)
        if [ -f "$CADDYFILE" ] && command -v caddy >/dev/null 2>&1; then
            VAL_OUTPUT=""
            if ! VAL_OUTPUT=$(validate_caddyfile); then
                printf 'msm-caddy: caddy validate failed during reload: %s\n' "$VAL_OUTPUT" >&2
                exit 1
            fi
        fi
        if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet caddy 2>/dev/null; then
            systemctl reload caddy
        elif command -v caddy >/dev/null 2>&1; then
            caddy reload --config "$CADDYFILE" --adapter caddyfile
        fi
        exit 0
        ;;
    *)
        printf 'msm-caddy: refused disallowed invocation: %s\n' "$*" >&2
        exit 1
        ;;
esac
CADDYEOF
    chown root:root /usr/local/sbin/msm-caddy
    chmod 755 /usr/local/sbin/msm-caddy
    mkdir -p /opt/msm/caddy-staging
    chown msm:msm /opt/msm/caddy-staging 2>/dev/null || true

    # Policy direkt als root (nur Firewall- und Caddy-Gates, kein Container-systemctl)
    cat > /etc/sudoers.d/msm-panel <<'SUDOEOF'
# MSM Panel — Firewall (UFW/iptables) & Caddy wrapper
# Deployed via root heredoc (never from msm-writable tree at update time).

Defaults:msm !authenticate

# UFW (exact; delete tightened)
msm ALL=(root) NOPASSWD: /usr/sbin/ufw --version
msm ALL=(root) NOPASSWD: /usr/sbin/ufw allow [0-9]*/[a-z]* comment *
msm ALL=(root) NOPASSWD: /usr/sbin/ufw delete allow [0-9]*/[a-z]*
msm ALL=(root) NOPASSWD: /usr/sbin/ufw status
msm ALL=(root) NOPASSWD: /usr/sbin/ufw status numbered

# iptables ONLY via vetted wrapper
msm ALL=(root) NOPASSWD: /usr/local/sbin/msm-iptables
msm ALL=(root) NOPASSWD: /usr/local/sbin/msm-caddy
msm ALL=(root) NOPASSWD: /opt/msm/update.sh
msm ALL=(root) NOPASSWD: /usr/bin/systemctl start --no-block msm-panel-update.service
msm ALL=(root) NOPASSWD: /bin/systemctl start --no-block msm-panel-update.service
SUDOEOF
    chmod 440 /etc/sudoers.d/msm-panel

    cat > /etc/sudoers.d/msm-agent <<'AGENTSUDOEOF'
# MSM Agent — Firewall & Disk Quota Privilege Boundary
Defaults:msm-agent !authenticate

msm-agent ALL=(root) NOPASSWD: /usr/local/sbin/msm-iptables
msm-agent ALL=(root) NOPASSWD: /usr/local/sbin/msm-quota
msm-agent ALL=(root) NOPASSWD: /usr/local/sbin/msm-server-chown
msm-agent ALL=(root) NOPASSWD: /usr/local/sbin/msm-agent-firewall *
msm-agent ALL=(root) NOPASSWD: /usr/bin/systemctl restart msm-agent.service, /bin/systemctl restart msm-agent.service
AGENTSUDOEOF
    chmod 440 /etc/sudoers.d/msm-agent

    # Validierung des Caddy-Root-Helfers
    sudo -u msm sudo -n /usr/local/sbin/msm-caddy reload >/dev/null 2>&1 || true

    # Bestehende Serververzeichnisse mit ungemapptem Root-Owner generisch auf ihre gemappte Sub-UID/GID abgleichen.
    if [[ -x /usr/local/sbin/msm-server-chown && -d /opt/msm/servers && -r /etc/subuid ]]; then
        SUBUID_START=""
        SUBUID_COUNT=""
        while IFS=: read -r entry_user start count _rest; do
            if [[ "$entry_user" == "msm-docker" && "$start" =~ ^[0-9]+$ && "$count" =~ ^[0-9]+$ ]]; then
                SUBUID_START="$start"
                SUBUID_COUNT="$count"
                break
            fi
        done < /etc/subuid
        if [[ -n "$SUBUID_START" && -n "$SUBUID_COUNT" ]]; then
            SUBUID_END=$(( SUBUID_START + SUBUID_COUNT - 1 ))
            for srv_dir in /opt/msm/servers/*; do
                [[ -d "$srv_dir" && ! -L "$srv_dir" ]] || continue
                srv_name="$(basename -- "$srv_dir")"
                case "$srv_name" in
                    _ai_projects|msm-pending-create|lost+found) continue ;;
                esac
                root_uid="$(stat -c '%u' -- "$srv_dir" 2>/dev/null || continue)"
                # Bereits im Rootless-Sub-UID-Bereich -> nichts nötig.
                if (( root_uid >= SUBUID_START && root_uid <= SUBUID_END )); then
                    continue
                fi
                detected_pair="$(
                    find "$srv_dir" -mindepth 1 -maxdepth 1 -xdev -not -type l \
                        -printf '%u:%g\n' 2>/dev/null \
                    | awk -v s="$SUBUID_START" -v e="$SUBUID_END" -F: '$1 >= s && $1 <= e && $2 >= s && $2 <= e { print $1":"$2 }' \
                    | sort | uniq -c | sort -rn | head -n 1 | awk '{print $2}' || true
                )"
                if [[ -n "$detected_pair" ]]; then
                    d_huid="${detected_pair%%:*}"
                    d_hgid="${detected_pair##*:}"
                    d_cuid=$(( d_huid - SUBUID_START + 1 ))
                    d_cgid=$(( d_hgid - SUBUID_START + 1 ))
                    if /usr/local/sbin/msm-server-chown align "$srv_name" "$d_cuid" "$d_cgid"; then
                        ok "Server-Owner für $srv_name generisch auf Container-UID $d_cuid:$d_cgid ($d_huid:$d_hgid) korrigiert"
                    else
                        warn "Server-Owner für $srv_name konnte nicht automatisch korrigiert werden"
                    fi
                fi
            done
        fi
    fi

    ok "sudoers aktualisiert (direkt als root + Wrapper, ohne Container-systemctl)"
fi


# ── Backups-Verzeichnis sicherstellen ──
mkdir -p /opt/msm/backups
chown msm:msm /opt/msm/backups 2>/dev/null || true

# ── Tresor-Cloud-Verzeichnis sicherstellen ──
install -d -o msm -g msm -m 700 /opt/msm/vault-blobs 2>/dev/null || true

# ── Backend aktualisieren ──
if $NEED_BACKEND || [[ ! -x "$MSM_DIR/backend/venv/bin/python" ]]; then
    log "Aktualisiere Python-Abhängigkeiten..."
    prepare_app_venv "$MSM_DIR/backend" "Python-Backend" false
    ok "Backend Dependencies aktualisiert"
else
    log "Backend unverändert — überspringe venv/pip-Sync."
fi

# Lokales Embeddingmodell fuer die KI-Gedaechtnissuche (~470 MB).
# Bewusst hier und nicht zur Laufzeit: das Panel laedt im Betrieb niemals
# Gewichte aus dem Internet nach. Ein Fehlschlag bricht das Update nicht ab —
# ohne Modell laeuft die Suche ohne Vektoren weiter.
log "Stelle KI-Embeddingmodell bereit (einmalig, ~470 MB)..."
su - msm -c "
    cd $MSM_DIR/backend
    source venv/bin/activate
    python3 scripts/fetch_embedding_model.py
" 2>&1 | tee -a "$LOG_FILE" || warn "Embeddingmodell nicht verfuegbar - KI-Gedaechtnis laeuft ohne Vektoren."

if ! command -v gs &>/dev/null || ! command -v java &>/dev/null || ! command -v unzip &>/dev/null; then
    apt-get install -y -qq ghostscript default-jre-headless unzip icc-profiles-free 2>/dev/null || true
fi

log "Stelle E-Rechnungs-Toolchain bereit (KoSIT-Validator & veraPDF)..."
su - msm -c "
    cd $MSM_DIR/backend
    source venv/bin/activate
    python3 scripts/fetch_einvoice_toolchain.py
" 2>&1 | tee -a "$LOG_FILE" || warn "E-Rechnungs-Toolchain nicht verfuegbar - PDF/A-3-Validierung deaktiviert."


# ── 3-User-Privilegientrennung & Kernel/Systemd/DB-Härten sicherstellen ──
if ! command -v setfacl &>/dev/null || ! command -v quota &>/dev/null; then
    apt-get install -y -qq acl quota e2fsprogs 2>/dev/null || true
fi
if ! id "$MSM_AGENT_USER" &>/dev/null; then
    useradd -r -m -s /usr/sbin/nologin -d /var/lib/msm-agent "$MSM_AGENT_USER"
fi
if ! id "$MSM_DOCKER_USER" &>/dev/null; then
    useradd -r -m -s /bin/bash -d "$MSM_DOCKER_HOME" "$MSM_DOCKER_USER"
fi
if ! getent group "$MSM_SERVERS_GROUP" &>/dev/null; then
    groupadd -r "$MSM_SERVERS_GROUP"
fi
usermod -aG "$MSM_SERVERS_GROUP" "$MSM_AGENT_USER" 2>/dev/null || true
usermod -aG "$MSM_SERVERS_GROUP" "$MSM_DOCKER_USER" 2>/dev/null || true
install -d -o "$MSM_AGENT_USER" -g "$MSM_AGENT_USER" -m 750 /var/lib/msm-agent/guardian 2>/dev/null || true
install -d -o "$MSM_DOCKER_USER" -g "$MSM_DOCKER_USER" -m 750 "$MSM_DOCKER_HOME" 2>/dev/null || true

# PG max_connections & RAM-skaliertes Tuning sicherstellen
PG_CONF_DIR=$(find /etc/postgresql -name "conf.d" -type d 2>/dev/null | head -1)
if [[ -n "$PG_CONF_DIR" ]]; then
    _pg_conf_updated=0
    if [[ ! -f "${PG_CONF_DIR}/99-msm.conf" ]] || ! grep -q "msm-pg-tuning-v1" "${PG_CONF_DIR}/99-msm.conf" 2>/dev/null; then
        _pg_mem_kb=$(awk '/^MemTotal:/ {print $2; exit}' /proc/meminfo 2>/dev/null || echo 0)
        _pg_mem_mb=$(( ${_pg_mem_kb:-0} / 1024 ))
        _pg_shared_mb=$(( _pg_mem_mb * 15 / 100 ))
        (( _pg_shared_mb < 256 )) && _pg_shared_mb=256
        (( _pg_shared_mb > 2048 )) && _pg_shared_mb=2048
        _pg_eff_cache_mb=$(( _pg_mem_mb * 50 / 100 ))
        (( _pg_eff_cache_mb < 512 )) && _pg_eff_cache_mb=512
        (( _pg_eff_cache_mb > 6144 )) && _pg_eff_cache_mb=6144
        if (( _pg_mem_mb >= 8192 )); then
            _pg_work_mem="16MB"
            _pg_maint_mem="256MB"
        else
            _pg_work_mem="8MB"
            _pg_maint_mem="128MB"
        fi
        cat > "${PG_CONF_DIR}/99-msm.conf" <<PGCONF
# msm-pg-tuning-v1: Multi-Worker HA + SSD/NVMe- & RAM-skalierte Defaults
max_connections = 250
shared_buffers = ${_pg_shared_mb}MB
effective_cache_size = ${_pg_eff_cache_mb}MB
work_mem = ${_pg_work_mem}
maintenance_work_mem = ${_pg_maint_mem}
random_page_cost = 1.1
effective_io_concurrency = 200
checkpoint_completion_target = 0.9
wal_buffers = 16MB
log_min_duration_statement = 200
idle_in_transaction_session_timeout = '60s'
PGCONF
        _pg_conf_updated=1
    fi
    chown postgres:postgres "${PG_CONF_DIR}/99-msm.conf" 2>/dev/null || true
    chmod 0644 "${PG_CONF_DIR}/99-msm.conf" 2>/dev/null || true
    if [[ "$_pg_conf_updated" -eq 1 ]]; then
        systemctl reload-or-restart postgresql 2>/dev/null || true
    fi
fi

# Kernel Hardening sysctl
if [[ -d /etc/sysctl.d ]]; then
    cat > /etc/sysctl.d/99-msm-hardening.conf <<'SYSCTLEOF'
fs.protected_symlinks = 1
fs.protected_hardlinks = 1
fs.protected_fifos = 2
fs.protected_regular = 2
fs.suid_dumpable = 0
kernel.kptr_restrict = 2
kernel.dmesg_restrict = 1
kernel.unprivileged_bpf_disabled = 1
net.ipv4.conf.all.rp_filter = 1
net.ipv4.conf.default.rp_filter = 1
SYSCTLEOF
    sysctl --system >/dev/null 2>&1 || true
fi

# Hilfsfunktion: laufende MSM-Server-Container vor einem unvermeidbaren Docker-Neustart sichern
_write_docker_restart_snapshot() {
    local docker_user="$1"
    local docker_uid="$2"
    local out_file="$MSM_DIR/backend/.update-restart-servers.json"
    local tmp_file="${out_file}.tmp"
    mkdir -p "$MSM_DIR/backend" 2>/dev/null || return 0
    su -s /bin/bash "$docker_user" -c \
        "DOCKER_HOST=unix:///run/user/${docker_uid}/docker.sock docker ps --filter 'name=msm-srv-' --format '{{.Names}}'" 2>/dev/null \
    | python3 -c '
import json, re, sys
from datetime import datetime, timezone
ids = []
for line in sys.stdin:
    m = re.match(r"^msm-srv-(\d+)$", line.strip())
    if m:
        ids.append(int(m.group(1)))
ids = sorted(set(ids))
if ids:
    print(json.dumps({"server_ids": ids, "created_at": datetime.now(timezone.utc).isoformat()}))
' > "$tmp_file" 2>/dev/null || true
    if [[ -s "$tmp_file" ]]; then
        chown "$MSM_USER:$MSM_USER" "$tmp_file" 2>/dev/null || true
        chmod 0600 "$tmp_file" 2>/dev/null || true
        mv -f "$tmp_file" "$out_file"
        log "Laufende Server vor Docker-Neustart vorgemerkt: $(cat "$out_file")"
    else
        rm -f "$tmp_file"
    fi
}

# Rootless Docker Migration nach $MSM_DOCKER_USER (falls bisher unter $MSM_USER)
DOCKER_HOST_ACTIVE="unix:///run/user/$(id -u "$MSM_DOCKER_USER")/docker.sock"
DOCKER_RESTART_NEEDED=false
if [[ -d "$MSM_DIR/msm-agent" ]]; then
    for f in /etc/subuid /etc/subgid; do
        if ! grep -qE "^${MSM_DOCKER_USER}:" "$f" 2>/dev/null; then
            START_ID=$(awk -F: 'BEGIN{m=99999} NF>=3{e=$2+$3-1; if(e>m)m=e} END{print m+1}' "$f" 2>/dev/null || echo 100000)
            echo "${MSM_DOCKER_USER}:${START_ID}:65536" >> "$f"
        fi
    done
    if [[ -f "$MSM_DIR/backend/scripts/install-gvisor-runtime.sh" ]]; then
        log "Pruefe gVisor (runsc) fuer isolierte Code-Mode-Sandboxes..."
        set +e
        bash "$MSM_DIR/backend/scripts/install-gvisor-runtime.sh" "$MSM_DOCKER_USER"
        GVISOR_RC=$?
        set -e
        if [[ "$GVISOR_RC" -eq 10 ]]; then
            DOCKER_RESTART_NEEDED=true
        fi
    fi
    MSM_DOCKER_UID=$(id -u "$MSM_DOCKER_USER")
    if [[ -d "$MSM_DIR/.local/share/docker" ]] && [[ ! -d "$MSM_DOCKER_HOME/.local/share/docker" ]]; then
        log "Migriere Rootless Docker nach $MSM_DOCKER_USER..."
        MSM_UID_OLD=$(id -u "$MSM_USER" 2>/dev/null || echo 0)
        _write_docker_restart_snapshot "$MSM_USER" "$MSM_UID_OLD"
        DOCKER_RESTART_NEEDED=true
        systemctl stop msm-searxng msm-wetter msm-livekit msm-agent 2>/dev/null || true
        su -s /bin/bash "$MSM_USER" -c "export XDG_RUNTIME_DIR=/run/user/${MSM_UID_OLD}; systemctl --user stop docker.service" 2>/dev/null || true
        mkdir -p "$MSM_DOCKER_HOME/.local/share"
        mv "$MSM_DIR/.local/share/docker" "$MSM_DOCKER_HOME/.local/share/docker"
        chown -R "$MSM_DOCKER_USER:$MSM_DOCKER_USER" "$MSM_DOCKER_HOME"
    fi
    if $SYSTEMD_AVAILABLE && command -v dockerd-rootless-setuptool.sh &>/dev/null; then
        modprobe br_netfilter 2>/dev/null || true
        if [[ ! -f /etc/modules-load.d/msm-docker.conf ]] || ! grep -qxF 'br_netfilter' /etc/modules-load.d/msm-docker.conf 2>/dev/null; then
            printf 'br_netfilter\n' > /etc/modules-load.d/msm-docker.conf
            chmod 0644 /etc/modules-load.d/msm-docker.conf 2>/dev/null || true
        fi
        mkdir -p /etc/systemd/system/user@.service.d "/etc/systemd/system/user@${MSM_DOCKER_UID}.service.d"
        SYSTEMD_ROOT_RELOAD_NEEDED=false
        TMP_DELEGATE_CONF=$(mktemp /tmp/msm-delegate-conf.XXXXXX)
        printf '[Service]\nDelegate=cpu cpuset io memory pids\n' > "$TMP_DELEGATE_CONF"
        if [[ ! -f /etc/systemd/system/user@.service.d/delegate.conf ]] || ! cmp -s "$TMP_DELEGATE_CONF" /etc/systemd/system/user@.service.d/delegate.conf; then
            cp "$TMP_DELEGATE_CONF" /etc/systemd/system/user@.service.d/delegate.conf
            chmod 0644 /etc/systemd/system/user@.service.d/delegate.conf 2>/dev/null || true
            SYSTEMD_ROOT_RELOAD_NEEDED=true
        fi
        rm -f "$TMP_DELEGATE_CONF"
        # Keep user@UID.service in its default user-UID.slice so runc can detect OwnerUID from /proc/self/cgroup
        TMP_WORKLOADS_CONF=$(mktemp /tmp/msm-workloads-conf.XXXXXX)
        printf '[Service]\nOOMScoreAdjust=500\n' > "$TMP_WORKLOADS_CONF"
        if [[ ! -f "/etc/systemd/system/user@${MSM_DOCKER_UID}.service.d/msm-workloads.conf" ]] || ! cmp -s "$TMP_WORKLOADS_CONF" "/etc/systemd/system/user@${MSM_DOCKER_UID}.service.d/msm-workloads.conf"; then
            cp "$TMP_WORKLOADS_CONF" "/etc/systemd/system/user@${MSM_DOCKER_UID}.service.d/msm-workloads.conf"
            chmod 0644 "/etc/systemd/system/user@${MSM_DOCKER_UID}.service.d/msm-workloads.conf" 2>/dev/null || true
            SYSTEMD_ROOT_RELOAD_NEEDED=true
        fi
        rm -f "$TMP_WORKLOADS_CONF"
        if $SYSTEMD_ROOT_RELOAD_NEEDED; then
            systemctl daemon-reload
        fi
        loginctl enable-linger "$MSM_DOCKER_USER" 2>/dev/null || true
        if systemctl show -p ControlGroup --value "user@${MSM_DOCKER_UID}.service" 2>/dev/null | grep -q "msm-workloads.slice"; then
            _write_docker_restart_snapshot "$MSM_DOCKER_USER" "$MSM_DOCKER_UID"
            DOCKER_RESTART_NEEDED=true
            systemctl restart "user@${MSM_DOCKER_UID}.service" 2>/dev/null || true
        else
            systemctl start "user@${MSM_DOCKER_UID}.service" 2>/dev/null || true
        fi
        install -d -o "$MSM_DOCKER_USER" -g "$MSM_DOCKER_USER" -m 710 "/run/user/${MSM_DOCKER_UID}" 2>/dev/null || true
        if [[ ! -f "${MSM_DOCKER_HOME}/.config/systemd/user/docker.service" ]]; then
            su -s /bin/bash "$MSM_DOCKER_USER" -c "export XDG_RUNTIME_DIR=/run/user/${MSM_DOCKER_UID}; dockerd-rootless-setuptool.sh install" 2>/dev/null || true
            DOCKER_RESTART_NEEDED=true
        fi
        install -d -o "$MSM_DOCKER_USER" -g "$MSM_DOCKER_USER" -m 700 "${MSM_DOCKER_HOME}/.config/docker"
        DAEMON_JSON="${MSM_DOCKER_HOME}/.config/docker/daemon.json"
        TMP_DAEMON_JSON=$(mktemp /tmp/msm-daemon-json.XXXXXX)
        if [[ ! -f "$DAEMON_JSON" ]]; then
            cat > "$TMP_DAEMON_JSON" <<'EOF'
{
  "icc": false,
  "no-new-privileges": true,
  "userland-proxy": false,
  "exec-opts": ["native.cgroupdriver=systemd"],
  "log-driver": "json-file",
  "log-opts": {
    "max-size": "20m",
    "max-file": "3"
  }
}
EOF
        else
            python3 - "$DAEMON_JSON" "$TMP_DAEMON_JSON" <<'PYEOF'
import json, shutil, sys
src_path, dst_path = sys.argv[1], sys.argv[2]
try:
    with open(src_path, "r", encoding="utf-8") as fh:
        cfg = json.load(fh)
    if isinstance(cfg, dict):
        opts = [o for o in cfg.get("exec-opts", []) if not str(o).startswith("native.cgroupdriver=")]
        opts.append("native.cgroupdriver=systemd")
        if cfg.get("exec-opts") == opts:
            shutil.copyfile(src_path, dst_path)
        else:
            cfg["exec-opts"] = opts
            with open(dst_path, "w", encoding="utf-8") as fh:
                json.dump(cfg, fh, indent=2)
                fh.write("\n")
    else:
        shutil.copyfile(src_path, dst_path)
except Exception:
    shutil.copyfile(src_path, dst_path)
PYEOF
        fi
        if [[ -s "$TMP_DAEMON_JSON" ]] && { [[ ! -f "$DAEMON_JSON" ]] || ! cmp -s "$TMP_DAEMON_JSON" "$DAEMON_JSON"; }; then
            cp "$TMP_DAEMON_JSON" "$DAEMON_JSON"
            chown "$MSM_DOCKER_USER:$MSM_DOCKER_USER" "$DAEMON_JSON"
            chmod 0644 "$DAEMON_JSON" 2>/dev/null || true
            DOCKER_RESTART_NEEDED=true
        fi
        rm -f "$TMP_DAEMON_JSON"

        if ! command -v slirp4netns &>/dev/null; then
            log "Installiere slirp4netns für UDP Source-IP Erhalt..."
            apt-get install -y -qq slirp4netns 2>/dev/null || true
        fi
        MSM_OVERRIDE_CONF="${MSM_DOCKER_HOME}/.config/systemd/user/docker.service.d/override.conf"
        TMP_OVERRIDE_CONF=$(mktemp /tmp/msm-docker-override.XXXXXX)
        cat > "$TMP_OVERRIDE_CONF" <<EOF
[Service]
Environment="DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/${MSM_DOCKER_UID}/bus"
Environment="DOCKERD_ROOTLESS_ROOTLESSKIT_PORT_DRIVER=slirp4netns"
Environment="DOCKERD_ROOTLESS_ROOTLESSKIT_DISABLE_HOST_LOOPBACK=true"
EOF
        DOCKER_OVERRIDE_CHANGED=false
        if [[ ! -f "$MSM_OVERRIDE_CONF" ]] || ! cmp -s "$TMP_OVERRIDE_CONF" "$MSM_OVERRIDE_CONF"; then
            su -s /bin/bash "$MSM_DOCKER_USER" -c "mkdir -p ~/.config/systemd/user/docker.service.d" 2>/dev/null || true
            cp "$TMP_OVERRIDE_CONF" "$MSM_OVERRIDE_CONF"
            chown "$MSM_DOCKER_USER:$MSM_DOCKER_USER" "$MSM_OVERRIDE_CONF"
            chmod 0644 "$MSM_OVERRIDE_CONF" 2>/dev/null || true
            DOCKER_OVERRIDE_CHANGED=true
            DOCKER_RESTART_NEEDED=true
        fi
        rm -f "$TMP_OVERRIDE_CONF"

        if ! su -s /bin/bash "$MSM_DOCKER_USER" -c "export XDG_RUNTIME_DIR=/run/user/${MSM_DOCKER_UID} DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/${MSM_DOCKER_UID}/bus; systemctl --user is-active --quiet docker.service" 2>/dev/null; then
            DOCKER_RESTART_NEEDED=true
        fi

        if $DOCKER_RESTART_NEEDED; then
            _write_docker_restart_snapshot "$MSM_DOCKER_USER" "$MSM_DOCKER_UID"
            log "Starte Rootless Docker für $MSM_DOCKER_USER aufgrund geänderter Konfiguration neu..."
            su -s /bin/bash "$MSM_DOCKER_USER" -c "export XDG_RUNTIME_DIR=/run/user/${MSM_DOCKER_UID} DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/${MSM_DOCKER_UID}/bus; systemctl --user daemon-reload && systemctl --user enable docker.service && systemctl --user restart docker.service" 2>/dev/null || true
        else
            if $DOCKER_OVERRIDE_CHANGED; then
                su -s /bin/bash "$MSM_DOCKER_USER" -c "export XDG_RUNTIME_DIR=/run/user/${MSM_DOCKER_UID} DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/${MSM_DOCKER_UID}/bus; systemctl --user daemon-reload" 2>/dev/null || true
            fi
            su -s /bin/bash "$MSM_DOCKER_USER" -c "export XDG_RUNTIME_DIR=/run/user/${MSM_DOCKER_UID} DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/${MSM_DOCKER_UID}/bus; systemctl --user is-enabled --quiet docker.service || systemctl --user enable docker.service" 2>/dev/null || true
            log "Rootless-Docker-Konfiguration unverändert – Daemon bleibt ohne Unterbrechung aktiv."
        fi
    fi
    cat > /usr/local/sbin/msm-docker-socket-acl <<ACLEOF
#!/bin/sh
set -eu
DOCKER_UID="$(id -u "$MSM_DOCKER_USER")"
AGENT_USER="$MSM_AGENT_USER"
RUNTIME_DIR="/run/user/\${DOCKER_UID}"
SOCK="\${RUNTIME_DIR}/docker.sock"
[ -d "\$RUNTIME_DIR" ] && command -v setfacl >/dev/null 2>&1 && { chmod 0710 "\$RUNTIME_DIR" || true; setfacl -m "u:\${AGENT_USER}:x" "\$RUNTIME_DIR" || true; }
[ -S "\$SOCK" ] && command -v setfacl >/dev/null 2>&1 && { chmod 0660 "\$SOCK" || true; setfacl -m "u:\${AGENT_USER}:rw" "\$SOCK" || true; }
ACLEOF
    chown root:root /usr/local/sbin/msm-docker-socket-acl
    chmod 0755 /usr/local/sbin/msm-docker-socket-acl
    /usr/local/sbin/msm-docker-socket-acl || true
    if [[ -d /opt/msm/servers ]]; then
        chown "$MSM_AGENT_USER:$MSM_SERVERS_GROUP" /opt/msm/servers
        chmod 0710 /opt/msm/servers
    fi
    if [[ -d /opt/msm/servers || -d /opt/msm/postgres ]]; then
        python3 - "$MSM_USER" "$MSM_DOCKER_USER" "$MSM_AGENT_USER" "$MSM_SERVERS_GROUP" <<'UIDMAPEOF' || true
import grp
import os
import pwd
import sys

old_user, new_user, agent_user, servers_group = sys.argv[1:5]

def read_subid(path: str, username: str):
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            parts = line.strip().split(":")
            if len(parts) == 3 and parts[0] == username:
                try:
                    return int(parts[1]), int(parts[2])
                except ValueError:
                    return None
    return None

old_subuid = read_subid("/etc/subuid", old_user)
new_subuid = read_subid("/etc/subuid", new_user)
old_subgid = read_subid("/etc/subgid", old_user)
new_subgid = read_subid("/etc/subgid", new_user)
try:
    old_host_uid = pwd.getpwnam(old_user).pw_uid
    old_host_gid = pwd.getpwnam(old_user).pw_gid
    new_host_uid = pwd.getpwnam(new_user).pw_uid
    new_host_gid = pwd.getpwnam(new_user).pw_gid
    servers_gid = grp.getgrnam(servers_group).gr_gid
except KeyError:
    sys.exit(0)

if not old_subuid or not new_subuid or old_subuid[0] == new_subuid[0]:
    sys.exit(0)

old_u0, old_uc = old_subuid
new_u0, _ = new_subuid
old_g0, old_gc = old_subgid or old_subuid
new_g0, _ = new_subgid or new_subuid

def map_uid(uid: int) -> int:
    if old_u0 <= uid < old_u0 + old_uc:
        return new_u0 + (uid - old_u0)
    if uid == old_host_uid:
        return new_host_uid
    return uid

def map_gid(gid: int, host_gid_target: int) -> int:
    if old_g0 <= gid < old_g0 + old_gc:
        return new_g0 + (gid - old_g0)
    if gid == old_host_gid:
        return host_gid_target
    return gid

def remap_tree(base: str, host_gid_target: int, include_root: bool = False) -> None:
    if not os.path.isdir(base):
        return
    for root, dirs, files in os.walk(base, followlinks=False):
        entries = ([root] if include_root and root == base else []) + [
            os.path.join(root, name) for name in dirs + files
        ]
        for p in entries:
            try:
                st = os.lstat(p)
            except OSError:
                continue
            nu = map_uid(st.st_uid)
            ng = map_gid(st.st_gid, host_gid_target)
            if nu != st.st_uid or ng != st.st_gid:
                try:
                    os.lchown(p, nu, ng)
                except OSError:
                    pass

remap_tree("/opt/msm/servers", servers_gid, include_root=False)
# Keep postgres data strictly under msm-docker subUID/subGID (no setfacl / 0700 intact).
remap_tree("/opt/msm/postgres", new_host_gid, include_root=True)
UIDMAPEOF
        if [[ -d /opt/msm/servers ]] && command -v setfacl &>/dev/null; then
            for _sd in /opt/msm/servers/*/; do
                [[ -d "$_sd" && ! -L "${_sd%/}" ]] && setfacl -R -m "u:${MSM_AGENT_USER}:rwX,u:${MSM_DOCKER_USER}:rwX,d:u:${MSM_AGENT_USER}:rwX,d:u:${MSM_DOCKER_USER}:rwX,m::rwx" "$_sd" 2>/dev/null || true
            done
        fi
    fi
fi

# ── MSM Agent aktualisieren (Monorepo, rootless Node, User $MSM_AGENT_USER) ──
if [[ -d "$MSM_DIR/msm-agent" ]]; then
    if $NEED_AGENT || [[ ! -x "$MSM_DIR/msm-agent/venv/bin/python" ]]; then
        log "Aktualisiere MSM Agent..."
        prepare_app_venv "$MSM_DIR/msm-agent" "MSM Agent" false "$MSM_AGENT_USER"
    else
        log "MSM Agent unverändert — überspringe venv/pip-Sync."
    fi
    AGENT_ENV="$MSM_DIR/msm-agent/.env"
    if [[ ! -f "$AGENT_ENV" ]]; then
        AGENT_TOKEN=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
        cat > "$AGENT_ENV" <<EOF
# Automatisch generiert. Dokumentation: $MSM_DIR/msm-agent/.env.example
MSM_AGENT_TOKEN="$AGENT_TOKEN"
MSM_AGENT_HOST="127.0.0.1"
MSM_AGENT_PORT="9000"
MSM_SERVERS_DIR="$MSM_DIR/servers"
MSM_DOCKER_HOST="$DOCKER_HOST_ACTIVE"
MSM_REQUIRE_NETWORK_ISOLATION=true
MSM_QUOTA_DRIVER="auto"
MSM_GUARDIAN_STATE_DIR="/var/lib/msm-agent/guardian"
MSM_AGENT_LOG_LEVEL="INFO"
EOF
    else
        AGENT_TOKEN=$(grep -E '^MSM_AGENT_TOKEN=' "$AGENT_ENV" | cut -d'=' -f2- | sed 's/^"//;s/"$//' || true)
        if grep -qE '^MSM_DOCKER_HOST=' "$AGENT_ENV"; then
            sed -i -E "s|^MSM_DOCKER_HOST=.*|MSM_DOCKER_HOST=\"${DOCKER_HOST_ACTIVE}\"|" "$AGENT_ENV"
        else
            printf 'MSM_DOCKER_HOST="%s"\n' "$DOCKER_HOST_ACTIVE" >> "$AGENT_ENV"
        fi
        if ! grep -qE '^MSM_REQUIRE_NETWORK_ISOLATION=' "$AGENT_ENV"; then
            printf 'MSM_REQUIRE_NETWORK_ISOLATION=true\n' >> "$AGENT_ENV"
        fi
        if ! grep -qE '^MSM_QUOTA_DRIVER=' "$AGENT_ENV"; then
            printf 'MSM_QUOTA_DRIVER="auto"\n' >> "$AGENT_ENV"
        fi
    fi
    chmod 600 "$AGENT_ENV"
    chown "$MSM_AGENT_USER:$MSM_AGENT_USER" "$AGENT_ENV"
    # Backend .env mit lokalem Agent-Token & Hardening-Flags synchronisieren
    if [[ -f "$ENV_FILE" ]]; then
        if [[ -n "${AGENT_TOKEN:-}" ]]; then
            if grep -qE '^MSM_LOCAL_AGENT_TOKEN=' "$ENV_FILE"; then
                sed -i -E "s|^MSM_LOCAL_AGENT_TOKEN=.*|MSM_LOCAL_AGENT_TOKEN=\"${AGENT_TOKEN}\"|" "$ENV_FILE"
            else
                printf 'MSM_LOCAL_AGENT_TOKEN="%s"\n' "$AGENT_TOKEN" >> "$ENV_FILE"
            fi
        fi
        for _kv in "MSM_LOCAL_AGENT_REQUIRED=true" "MSM_REQUIRE_NETWORK_ISOLATION=true" "MSM_ALLOW_LEGACY_BARE_METAL_SETUP=false" "MSM_CODING_SANDBOX_ALLOW_HOST_FALLBACK=false"; do
            _k="${_kv%%=*}"
            grep -qE "^${_k}=" "$ENV_FILE" || printf '%s\n' "$_kv" >> "$ENV_FILE"
        done
    fi
    if [[ -d "$MSM_DIR/containers/coding-sandbox" ]] && id "$MSM_DOCKER_USER" &>/dev/null; then
        _sandbox_uid_host=$(id -u "$MSM_DOCKER_USER" 2>/dev/null || echo "")
        _sandbox_ctx=$(mktemp -d /tmp/msm-coding-sandbox.XXXXXX 2>/dev/null || true)
        if [[ -n "$_sandbox_ctx" ]]; then
            cp -a "$MSM_DIR/containers/coding-sandbox/." "$_sandbox_ctx/"
            chown -R "$MSM_DOCKER_USER:$MSM_DOCKER_USER" "$_sandbox_ctx" 2>/dev/null || true
            _sandbox_build_out=$(
                su -s /bin/bash "$MSM_DOCKER_USER" -c "export HOME='${MSM_DOCKER_HOME}' XDG_RUNTIME_DIR='/run/user/${_sandbox_uid_host}' DOCKER_HOST='${DOCKER_HOST_ACTIVE}'; docker build -q -t msm-coding-sandbox:latest '$_sandbox_ctx'" 2>&1
            )
            _sandbox_rc=$?
            rm -rf "$_sandbox_ctx"
            if [[ $_sandbox_rc -eq 0 ]]; then
                ok "Coding-Sandbox-Image (msm-coding-sandbox:latest) aktualisiert."
            else
                warn "Coding-Sandbox-Image konnte beim Update nicht gebaut werden (Exit $_sandbox_rc)."
                if [[ -n "$_sandbox_build_out" ]]; then
                    printf '%s\n' "$_sandbox_build_out" | tail -n 3 | sed 's/^/  [WARN]   /'
                fi
            fi
        else
            warn "Coding-Sandbox-Image konnte beim Update nicht gebaut werden (kein Temp-Verzeichnis)."
        fi
    fi
    if [[ -d /opt/msm/servers ]]; then
        mkdir -p /opt/msm/servers/_ai_projects
        chown "$MSM_USER:$MSM_SERVERS_GROUP" /opt/msm/servers/_ai_projects 2>/dev/null || true
        chmod 2770 /opt/msm/servers/_ai_projects 2>/dev/null || true
        if command -v setfacl >/dev/null 2>&1; then
            _subuid_start=$(awk -F: -v u="$MSM_DOCKER_USER" '$1 == u {print $2; exit}' /etc/subuid 2>/dev/null || true)
            _sandbox_acl="u:${MSM_USER}:rwX,u:${MSM_AGENT_USER}:rwX,u:${MSM_DOCKER_USER}:rwX,d:u:${MSM_USER}:rwX,d:u:${MSM_AGENT_USER}:rwX,d:u:${MSM_DOCKER_USER}:rwX,m::rwx"
            if [[ "${_subuid_start:-}" =~ ^[0-9]+$ ]]; then
                _sandbox_uid=$((_subuid_start + 999))
                _sandbox_acl="${_sandbox_acl},u:${_sandbox_uid}:rwX,d:u:${_sandbox_uid}:rwX"
            fi
            setfacl -m "u:${MSM_USER}:x" /opt/msm/servers 2>/dev/null || true
            setfacl -R -m "$_sandbox_acl" /opt/msm/servers/_ai_projects 2>/dev/null || true
        fi
    fi
    for _pg_env in "$ENV_FILE" "$AGENT_ENV"; do
        if [[ -f "$_pg_env" ]] && grep -qE '^MSM_MANAGED_POSTGRES_NETWORK=["'\'']?msm-internal["'\'']?([[:space:]]*#.*)?$' "$_pg_env"; then
            sed -i -E 's|^MSM_MANAGED_POSTGRES_NETWORK=.*|MSM_MANAGED_POSTGRES_NETWORK="msm-pg-hub"|' "$_pg_env"
        fi
    done
    [[ -f "$ENV_FILE" ]] && { chown "$MSM_USER:$MSM_USER" "$ENV_FILE" || true; chmod 600 "$ENV_FILE" || true; }
    ok "MSM Agent Dependencies & 3-User Isolation aktualisiert"
fi

# ── Datenbank-Migrationen (online vor dem kurzen Neustart) ──
if $SYSTEMD_AVAILABLE && systemctl is-active --quiet msm-panel.service; then
    PANEL_WAS_ACTIVE=true
fi
if $NEED_BACKEND; then
    log "Führe geprüfte PostgreSQL-Schemamigration durch (Panel läuft währenddessen weiter)..."
    su - msm -c "
        cd $MSM_DIR/backend
        source venv/bin/activate
        python3 scripts/prepare_phase8_schema.py
    " 2>&1 | tee -a "$LOG_FILE" || err "PostgreSQL-Schemamigration fehlgeschlagen."
else
    log "Backend unverändert — überspringe Schema-Upgrade."
fi

# ── DIS Config laden/generieren ──
log "Lade/Generiere kryptografischen DIS-Config..."
if [[ -f "$ENV_FILE" ]]; then
    SECRET_KEY=$(grep -E '^MSM_SECRET_KEY=' "$ENV_FILE" | cut -d'=' -f2- | sed 's/^"//;s/"$//' || true)
    DIS_SALT=$(grep -E '^MSM_DIS_SALT=' "$ENV_FILE" | cut -d'=' -f2- | sed 's/^"//;s/"$//' || true)
    DIS_TOKEN=$(grep -E '^MSM_DIS_SIDECAR_TOKEN=' "$ENV_FILE" | cut -d'=' -f2- | sed 's/^"//;s/"$//' || true)
fi
SECRET_KEY="${SECRET_KEY:-}"
DIS_SALT="${DIS_SALT:-}"
DIS_TOKEN="${DIS_TOKEN:-}"

if [[ -z "$SECRET_KEY" ]]; then
    SECRET_KEY=$(python3 -c "import secrets; print(secrets.token_urlsafe(48))")
    echo "MSM_SECRET_KEY=\"$SECRET_KEY\"" >> "$ENV_FILE"
fi
if [[ -z "$DIS_SALT" ]]; then
    DIS_SALT=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
    echo "MSM_DIS_SALT=\"$DIS_SALT\"" >> "$ENV_FILE"
fi
if [[ -z "$DIS_TOKEN" ]]; then
    DIS_TOKEN=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
    echo "MSM_DIS_SIDECAR_TOKEN=\"$DIS_TOKEN\"" >> "$ENV_FILE"
fi
if ! grep -q '^MSM_DIS_SIDECAR_URL=' "$ENV_FILE"; then
    echo 'MSM_DIS_SIDECAR_URL="http://127.0.0.1:9100"' >> "$ENV_FILE"
fi

# LiveKit (Anrufe im Messenger). Bestandsinstallationen kennen die beiden
# Werte noch nicht; sie werden hier einmalig ergaenzt und danach nie wieder
# angefasst. Ein Wechsel wuerde laufende Gespraeche abreissen lassen.
LIVEKIT_API_KEY=$(grep -E '^MSM_LIVEKIT_API_KEY=' "$ENV_FILE" | cut -d'=' -f2- | sed 's/^"//;s/"$//' || true)
LIVEKIT_API_SECRET=$(grep -E '^MSM_LIVEKIT_API_SECRET=' "$ENV_FILE" | cut -d'=' -f2- | sed 's/^"//;s/"$//' || true)
LIVEKIT_API_KEY="${LIVEKIT_API_KEY:-}"
LIVEKIT_API_SECRET="${LIVEKIT_API_SECRET:-}"
if [[ -z "$LIVEKIT_API_KEY" ]]; then
    LIVEKIT_API_KEY="API$(python3 -c "import secrets; print(secrets.token_hex(6))")"
    echo "MSM_LIVEKIT_API_KEY=\"$LIVEKIT_API_KEY\"" >> "$ENV_FILE"
fi
if [[ -z "$LIVEKIT_API_SECRET" ]]; then
    LIVEKIT_API_SECRET=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
    echo "MSM_LIVEKIT_API_SECRET=\"$LIVEKIT_API_SECRET\"" >> "$ENV_FILE"
fi

chmod 600 "$ENV_FILE"
chown "$MSM_USER:$MSM_USER" "$ENV_FILE"

DIS_ENV_FILE="$MSM_DIR/dis-sidecar/.env"
cat > "$DIS_ENV_FILE" <<EOF
# Automatisch generiert. Dokumentation: $MSM_DIR/dis-sidecar/.env.example
MSM_SECRET_KEY="$SECRET_KEY"
MSM_DIS_SALT="$DIS_SALT"
MSM_DIS_SIDECAR_TOKEN="$DIS_TOKEN"
MSM_DIS_SIDECAR_PORT=9100
NODE_ENV=production
EOF
chmod 600 "$DIS_ENV_FILE"
chown "$MSM_USER:$MSM_USER" "$DIS_ENV_FILE"

# Dokumente-Sidecar: Token und Collab-Schluessel bleiben ueber Updates stabil.
DOCS_ENV_FILE="$MSM_DIR/docs-sidecar/.env"
DOCS_DATA_DIR="$MSM_DIR/data/docs-sidecar"
install -d -o "$MSM_USER" -g "$MSM_USER" -m 700 "$DOCS_DATA_DIR"
DOCS_TOKEN=""
DOCS_COLLAB_SECRET=""
DOCS_SIGNING_SECRET=""
if [[ -f "$DOCS_ENV_FILE" ]]; then
    DOCS_TOKEN=$(grep -E '^MSM_DOCS_SIDECAR_TOKEN=' "$DOCS_ENV_FILE" | cut -d'=' -f2- | sed 's/^"//;s/"$//' || true)
    DOCS_COLLAB_SECRET=$(grep -E '^MSM_DOCS_COLLAB_SECRET=' "$DOCS_ENV_FILE" | cut -d'=' -f2- | sed 's/^"//;s/"$//' || true)
    DOCS_SIGNING_SECRET=$(grep -E '^MSM_DOCS_SIGNING_SECRET=' "$DOCS_ENV_FILE" | cut -d'=' -f2- | sed 's/^"//;s/"$//' || true)
fi
# Fehlt die Sidecar-Datei, gilt das Token aus dem Backend weiter. Sonst
# erzeugte ein Update ein neues Paar, waehrend das Backend das alte behielte.
if [[ -z "$DOCS_TOKEN" && -f "$ENV_FILE" ]]; then
    DOCS_TOKEN=$(grep -E '^MSM_DOCS_SIDECAR_TOKEN=' "$ENV_FILE" | cut -d'=' -f2- | sed 's/^"//;s/"$//' || true)
    DOCS_COLLAB_SECRET=$(grep -E '^MSM_DOCS_COLLAB_SECRET=' "$ENV_FILE" | cut -d'=' -f2- | sed 's/^"//;s/"$//' || true)
    DOCS_SIGNING_SECRET=$(grep -E '^MSM_DOCS_SIGNING_SECRET=' "$ENV_FILE" | cut -d'=' -f2- | sed 's/^"//;s/"$//' || true)
fi
[[ -n "$DOCS_TOKEN" ]] || DOCS_TOKEN=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
[[ -n "$DOCS_COLLAB_SECRET" ]] || DOCS_COLLAB_SECRET=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
[[ -n "$DOCS_SIGNING_SECRET" ]] || DOCS_SIGNING_SECRET=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
# Dev-Compose-Geheimnisse (Befund 39): docker-compose.dev.yml verlangt echte
# Werte und kennt keine Defaults mehr (:?). Fehlende Schluessel in .env.dev
# werden einmalig ergaenzt, bestehende nie ueberschrieben. Rotation: Zeilen
# loeschen und Skript erneut laufen lassen (Backend und Sidecar teilen sich
# SIDECAR_TOKEN und COLLAB_SECRET; ein SIGNING-Wechsel entwertet alte
# Asset-URLs).
DEV_ENV_FILE="$MSM_DIR/.env.dev"
touch "$DEV_ENV_FILE"
chmod 600 "$DEV_ENV_FILE"
for DEV_KEY in MSM_DOCS_SIDECAR_TOKEN MSM_DOCS_COLLAB_SECRET MSM_DOCS_SIGNING_SECRET; do
    if ! grep -qE "^${DEV_KEY}=.+" "$DEV_ENV_FILE"; then
        DEV_WERT=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
        printf '%s="%s"\n' "$DEV_KEY" "$DEV_WERT" >> "$DEV_ENV_FILE"
    fi
done
cat > "$DOCS_ENV_FILE" <<EOF
# Automatisch generiert. Dokumentation: $MSM_DIR/docs-sidecar/.env.example
MSM_DOCS_WS_PORT=8100
MSM_DOCS_WS_ADDRESS=127.0.0.1
MSM_DOCS_HTTP_PORT=8101
MSM_DOCS_HTTP_ADDRESS=127.0.0.1
MSM_DOCS_DATA_DIR="$DOCS_DATA_DIR"
MSM_BACKEND_URL=http://127.0.0.1:8000
MSM_DOCS_SIDECAR_TOKEN="$DOCS_TOKEN"
MSM_DOCS_COLLAB_SECRET="$DOCS_COLLAB_SECRET"
MSM_DOCS_SIGNING_SECRET="$DOCS_SIGNING_SECRET"
NODE_ENV=production
EOF
chmod 600 "$DOCS_ENV_FILE"
chown "$MSM_USER:$MSM_USER" "$DOCS_ENV_FILE"

if ! grep -q '^MSM_DOCS_SIDECAR_TOKEN=' "$ENV_FILE"; then
    {
        echo "MSM_DOCS_SIDECAR_URL=\"http://127.0.0.1:8101\""
        echo "MSM_DOCS_SIDECAR_TOKEN=\"$DOCS_TOKEN\""
        echo "MSM_DOCS_COLLAB_SECRET=\"$DOCS_COLLAB_SECRET\""
        echo "MSM_DOCS_SIGNING_SECRET=\"$DOCS_SIGNING_SECRET\""
        echo "MSM_DOCS_COLLAB_PUBLIC_URL=\"${DOMAIN:+wss://$DOMAIN/api/docs/collab}\""
    } >> "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    chown "$MSM_USER:$MSM_USER" "$ENV_FILE"
elif ! grep -q '^MSM_DOCS_COLLAB_PUBLIC_URL=' "$ENV_FILE" && [[ -n "$DOMAIN" ]]; then
    echo "MSM_DOCS_COLLAB_PUBLIC_URL=\"wss://$DOMAIN/api/docs/collab\"" >> "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    chown "$MSM_USER:$MSM_USER" "$ENV_FILE"
fi

# SearXNG-Sidecar Environment (zufälliger Secret-Key für CSRF & Sessions)
if [[ -d "$MSM_DIR/searxng-sidecar" ]]; then
    SEARXNG_ENV_FILE="$MSM_DIR/searxng-sidecar/.env"
    if [[ ! -f "$SEARXNG_ENV_FILE" ]]; then
        SEARXNG_SECRET=$(openssl rand -hex 32 2>/dev/null || tr -dc 'a-f0-9' < /dev/urandom | head -c 64)
        cat > "$SEARXNG_ENV_FILE" <<EOF
# Automatisch generiert für SearXNG-Sidecar
SEARXNG_SECRET_KEY="$SEARXNG_SECRET"
SEARXNG_BASE_URL=http://127.0.0.1:8888/
EOF
        chmod 600 "$SEARXNG_ENV_FILE"
        chown "$MSM_USER:$MSM_USER" "$SEARXNG_ENV_FILE"
    fi
fi

# Wetter-Sidecar Environment (keine Secrets; Daten bleiben lokal)
if [[ -d "$MSM_DIR/wetter-sidecar" ]]; then
    WETTER_ENV_FILE="$MSM_DIR/wetter-sidecar/.env"
    if [[ ! -f "$WETTER_ENV_FILE" ]]; then
        cat > "$WETTER_ENV_FILE" <<EOF
# Automatisch generiert für das Wetter-Sidecar
MSM_WETTER_PORT=8890
MSM_WETTER_DATEN=/daten
EOF
        chmod 600 "$WETTER_ENV_FILE"
        chown "$MSM_USER:$MSM_USER" "$WETTER_ENV_FILE"
    fi
    mkdir -p "$MSM_DIR/wetter-sidecar/daten"
    chown -R "$MSM_USER:$MSM_USER" "$MSM_DIR/wetter-sidecar/daten" 2>/dev/null || true
fi

# LiveKit-Sidecar Environment. Wird bei jedem Lauf neu geschrieben, damit
# Sidecar und Backend garantiert dasselbe Schluesselpaar tragen.
if [[ -d "$MSM_DIR/livekit-sidecar" ]]; then
    LIVEKIT_ENV_FILE="$MSM_DIR/livekit-sidecar/.env"
    # Adresse fuer die Medienports, hier auf dem Host ermittelt statt per STUN
    # im Container. Begruendung in livekit-sidecar/medienadresse.py.
    LIVEKIT_NODE_IP=$(python3 "$MSM_DIR/livekit-sidecar/medienadresse.py" "$ENV_FILE" 2>/dev/null || true)
    cat > "$LIVEKIT_ENV_FILE" <<EOF
# Automatisch generiert. Dokumentation: $MSM_DIR/livekit-sidecar/.env.example
LIVEKIT_KEYS="$LIVEKIT_API_KEY: $LIVEKIT_API_SECRET"
EOF
    if [[ -n "$LIVEKIT_NODE_IP" ]]; then
        echo "NODE_IP=\"$LIVEKIT_NODE_IP\"" >> "$LIVEKIT_ENV_FILE"
    else
        warn "Anrufe: keine Adresse fuer die Medienports gefunden. Anrufe verbinden, bleiben aber stumm."
        warn "  MSM_LIVEKIT_NODE_IP=\"<oeffentliche IPv4>\" in $ENV_FILE eintragen und update.sh erneut ausfuehren."
    fi
    chmod 600 "$LIVEKIT_ENV_FILE"
    chown "$MSM_USER:$MSM_USER" "$LIVEKIT_ENV_FILE"

    # Die Caddy-Site gehoert install.sh; ein Update fasst sie nicht an. Ohne
    # diese beiden Zeilen laeuft der Sidecar aber ins Leere: der Browser kaeme
    # nicht an die Signalisierung und bekaeme nicht einmal eine Freigabefrage
    # fuer Kamera und Bildschirm. Deshalb hier nachsehen und es sagen, statt
    # eine fremde Konfiguration umzuschreiben.
    # install.sh legt die Site je nach vorhandenem Import als .caddy oder .conf ab.
    _msm_caddy_site=""
    for _kandidat in /etc/caddy/conf.d/msm.caddy /etc/caddy/conf.d/msm.conf; do
        [[ -f "$_kandidat" ]] && _msm_caddy_site="$_kandidat" && break
    done
    if [[ -n "$_msm_caddy_site" ]]; then
        if ! grep -q "handle_path /livekit/\*" "$_msm_caddy_site" 2>/dev/null; then
            warn "Caddy reicht /livekit noch nicht an den Medienserver durch — Anrufe im Messenger bleiben aus."
            warn "  In $_msm_caddy_site neben 'handle /ws/*' ergaenzen:"
            warn "      handle_path /livekit/* { reverse_proxy localhost:7880 }"
        fi
        if grep -q "camera=()" "$_msm_caddy_site" 2>/dev/null; then
            warn "Caddy setzt noch camera=() — Kamera und Bildschirmfreigabe bleiben im Browser gesperrt."
            warn "  In $_msm_caddy_site auf camera=(self), display-capture=(self) aendern."
        fi
        # Beides ohne Neustart: systemctl reload caddy genuegt.
    fi
fi

# Cache-Regeln der Oberflaeche (seit 09/2026) stehen ebenfalls in der
# Caddy-Site, die ein Update nicht anfasst. Ohne sie haelt ein Browser die
# index.html von vor diesem Update fest. Die zeigt auf Chunks, die es jetzt
# nicht mehr gibt, und Caddy beantwortete jeden fehlenden Chunk mit der
# index.html — die Oberflaeche bleibt leer, bis der Cache verfaellt.
for _kandidat in /etc/caddy/conf.d/msm.caddy /etc/caddy/conf.d/msm.conf; do
    [[ -f "$_kandidat" ]] || continue
    if ! grep -q "handle /api/docs/collab" "$_kandidat" 2>/dev/null; then
        warn "Caddy reicht /api/docs/collab noch nicht an den Dokumente-Sidecar durch — der Editor bleibt bei 'Warte auf den Dokumentserver'."
        warn "  $MSM_DIR/install.sh erneut ausfuehren (behaelt die vorhandenen Werte und schreibt die Site neu)"
        warn "  oder in $_kandidat vor 'handle /api/*' ergaenzen:"
        warn "      handle_path /api/docs/collab/* { reverse_proxy localhost:8100 }"
        warn "      handle /api/docs/collab { reverse_proxy localhost:8100 }"
    fi
    if grep -q "root \* /opt/msm/frontend/dist" "$_kandidat" 2>/dev/null \
            && ! grep -q "handle /assets/\*" "$_kandidat" 2>/dev/null; then
        warn "Caddy liefert die Oberflaeche noch ohne Cache-Regeln aus — ein Browser kann nach diesem Update eine alte, leere Seite festhalten."
        warn "  $MSM_DIR/install.sh erneut ausfuehren (behaelt die vorhandenen Werte und schreibt die Site neu)"
        warn "  oder in $_kandidat die Bloecke 'handle /assets/*' und 'handle' aus $MSM_DIR/Caddyfile.template uebernehmen."
    fi
    if ! grep -q "request_body" "$_kandidat" 2>/dev/null; then
        warn "Caddy konfiguriert noch kein request_body-Limit (max_size 128MB) — uebergrosse Anfragen erreichen ungefiltert das Backend."
        warn "  $MSM_DIR/install.sh erneut ausfuehren oder in $_kandidat 'request_body { max_size 128MB }' ergaenzen."
    fi
    # Oeffentliche Statusseiten: fehlende Bloecke ergaenzt das Update selbst.
    # Die MSM-Site wird anhand ihrer /api/- bzw. /ws/-Weiterleitung bestimmt;
    # vorhandene eigene Bloecke und Domain-Eintraege bleiben stehen. Backup
    # vorher, Validierung vor Reload, Rollback bei Fehler.
    _msm_patch_rc=0
    _msm_caddy_backup=$(python3 - "$_kandidat" <<'PYCADDY'
from pathlib import Path
import re
import shutil
import sys
import time

STATUS_RE = re.compile(r"^[ \t]*handle[ \t]+/status\*(?:[ \t{]|$)")
S_RE = re.compile(r"^[ \t]*handle[ \t]+/s/\*(?:[ \t{]|$)")
API_RE = re.compile(r"^[ \t]*handle[ \t]+/(?:api|ws)/\*")
FALLBACK_RE = re.compile(r"^[ \t]*handle[ \t]*\{[ \t]*(?:#.*)?$")


def scan_depth(line, depth):
    quote = None
    escaped = False
    for ch in line.rstrip("\r\n"):
        if quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
        elif ch in ('"', "'", "`"):
            quote = ch
        elif ch == "#":
            break
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
    return depth


p = Path(sys.argv[1])
lines = p.read_text(encoding="utf-8").splitlines(keepends=True)

depth = 0
start = None
sites = []
for idx, line in enumerate(lines):
    before = depth
    depth = scan_depth(line, depth)
    if before == 0 and start is None and not line.lstrip().startswith("#") and depth > 0:
        start = idx
    if start is not None and depth == 0:
        sites.append((start, idx))
        start = None

msm_sites = [
    (a, b)
    for a, b in sites
    if any(
        not lines[i].lstrip().startswith("#") and API_RE.match(lines[i].rstrip("\r\n"))
        for i in range(a, b + 1)
    )
]
if len(msm_sites) != 1:
    print("MSM-Site nicht eindeutig gefunden", file=sys.stderr)
    sys.exit(2)
site_start, site_end = msm_sites[0]


def has_block(pattern):
    for i in range(site_start, site_end + 1):
        if lines[i].lstrip().startswith("#"):
            continue
        if pattern.match(lines[i].rstrip("\r\n")):
            return True
    return False

missing = []
if not has_block(STATUS_RE):
    missing.append("/status*")
if not has_block(S_RE):
    missing.append("/s/*")
if not missing:
    sys.exit(0)

fallbacks = []
depth = 0
for i in range(site_start, site_end):
    before = depth
    depth = scan_depth(lines[i], depth)
    if i == site_start:
        continue
    if before == 1 and not lines[i].lstrip().startswith("#") and FALLBACK_RE.match(lines[i].rstrip("\r\n")):
        fallbacks.append(i)
if len(fallbacks) > 1:
    print("mehrere Fallback-handle-Bloecke in der MSM-Site", file=sys.stderr)
    sys.exit(2)

if fallbacks:
    insert_at = fallbacks[0]
    indent = lines[insert_at][: len(lines[insert_at]) - len(lines[insert_at].lstrip(" \t"))]
else:
    insert_at = site_end
    indent = "    "

added = []
for path in missing:
    added.extend([
        f"{indent}handle {path} {{\n",
        f"{indent}    reverse_proxy localhost:8000\n",
        f"{indent}}}\n",
        "\n",
    ])

backup = Path(f"{p}.bak.{time.strftime('%Y%m%d%H%M%S')}")
counter = 1
while backup.exists():
    backup = Path(f"{p}.bak.{time.strftime('%Y%m%d%H%M%S')}.{counter}")
    counter += 1
shutil.copy2(p, backup)
p.write_text("".join(lines[:insert_at] + added + lines[insert_at:]), encoding="utf-8")
print(backup)
sys.exit(10)
PYCADDY
    ) || _msm_patch_rc=$?
    if [[ $_msm_patch_rc -eq 10 ]]; then
        if command -v caddy >/dev/null 2>&1 \
                && caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1; then
            chown -R caddy:caddy /var/log/caddy 2>/dev/null || true
            _msm_reload_rc=0
            if $SYSTEMD_AVAILABLE && systemctl is-active --quiet caddy 2>/dev/null; then
                systemctl reload caddy >>"$LOG_FILE" 2>&1 || _msm_reload_rc=$?
            else
                caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile >>"$LOG_FILE" 2>&1 || _msm_reload_rc=$?
            fi
            if [[ $_msm_reload_rc -eq 0 ]]; then
                ok "Caddy reicht /status* und /s/* jetzt ans Backend durch (Backup: $_msm_caddy_backup)."
            else
                cp -p "$_msm_caddy_backup" "$_kandidat"
                if $SYSTEMD_AVAILABLE && systemctl is-active --quiet caddy 2>/dev/null; then
                    systemctl reload caddy >>"$LOG_FILE" 2>&1 || true
                else
                    caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile >>"$LOG_FILE" 2>&1 || true
                fi
                warn "Caddy-Reload nach Ergaenzen von /status* und /s/* fehlgeschlagen, Backup zurueckgespielt."
            fi
        else
            cp -p "$_msm_caddy_backup" "$_kandidat"
            warn "Caddy-Validierung nach Ergaenzen von /status* und /s/* fehlgeschlagen, Backup zurueckgespielt."
            warn "  $MSM_DIR/install.sh erneut ausfuehren, um die Site neu zu schreiben."
        fi
    elif [[ $_msm_patch_rc -ne 0 ]]; then
        warn "Caddy-Site $_kandidat konnte nicht eindeutig ergaenzt werden (MSM-Site oder Fallback nicht eindeutig)."
        warn "  $MSM_DIR/install.sh erneut ausfuehren oder in $_kandidat 'handle /status*' und 'handle /s/*' ergaenzen."
    fi
    if ! grep -q "output discard" "$_kandidat" 2>/dev/null; then
        warn "Caddy speichert Access-Logs auf die Platte — Statusseiten sollen ohne Besucher-IP-Log laufen."
        warn "  In $_kandidat auf Site-Ebene 'log { output discard }' ergaenzen."
    fi
    break
done

# ── DIS Sidecar Abhängigkeiten installieren ──
if $NEED_DIS || [[ ! -d "$MSM_DIR/dis-sidecar/node_modules" ]]; then
    log "Installiere DIS Sidecar-Abhängigkeiten..."
    if ! su - "$MSM_USER" -c "
        set -e
        cd $MSM_DIR/dis-sidecar
        npm ci -q --omit=dev
    " 2>&1 | tee -a "$LOG_FILE"; then
        err "DIS Sidecar npm ci fehlgeschlagen. Prüfe dis-sidecar/package.json und package-lock.json."
    fi
    ok "DIS Sidecar Abhängigkeiten installiert."
fi

# ── Dokumente-Sidecar Abhängigkeiten ──
if $NEED_DOCS || [[ ! -d "$MSM_DIR/docs-sidecar/node_modules" ]]; then
    if [[ "$(node -v | cut -d'v' -f2 | cut -d'.' -f1)" -lt 22 ]]; then
        err "Node >=22 wird fuer den Dokumente-Sidecar benoetigt (gefunden: $(node -v))."
    fi
    log "Installiere Dokumente-Sidecar-Abhaengigkeiten..."
    if ! su - "$MSM_USER" -c "
        set -e
        cd $MSM_DIR/docs-sidecar
        npm ci -q --omit=dev --install-links
    " 2>&1 | tee -a "$LOG_FILE"; then
        err "Dokumente-Sidecar npm ci fehlgeschlagen. Pruefe docs-sidecar/package.json und package-lock.json."
    fi
    ok "Dokumente-Sidecar Abhaengigkeiten installiert."
fi

# ── systemd Services registrieren ──
if $SYSTEMD_AVAILABLE; then
    log "Aktualisiere systemd Services & QoS-Slices..."
    MSM_UID=$(id -u "$MSM_USER")
    MSM_DOCKER_UID=$(id -u "$MSM_DOCKER_USER" 2>/dev/null || echo "$MSM_UID")
    MSM_DOCKER_HOST="unix:///run/user/${MSM_DOCKER_UID}/docker.sock"

    TOTAL_MEM_MB=$(awk '/MemTotal:/ {print int($2/1024)}' /proc/meminfo 2>/dev/null || echo 4096)
    RESERVE_MEM_MB=$(( TOTAL_MEM_MB * 15 / 100 ))
    if [[ "$RESERVE_MEM_MB" -lt 1536 ]]; then RESERVE_MEM_MB=1536; fi
    if [[ "$TOTAL_MEM_MB" -gt $(( RESERVE_MEM_MB + 512 )) ]]; then
        WORKLOAD_MAX_MB=$(( TOTAL_MEM_MB - RESERVE_MEM_MB ))
    else
        WORKLOAD_MAX_MB=512
    fi
    WORKLOAD_HIGH_MB=$(( WORKLOAD_MAX_MB * 92 / 100 ))

    cat > /etc/systemd/system/msm-control.slice <<EOF
[Unit]
Description=MSM Control Plane Slice (Backend, Worker, DB, Redis, Agent)

[Slice]
CPUWeight=200
MemoryMin=512M
EOF
    cat > /etc/systemd/system/msm-workloads.slice <<EOF
[Unit]
Description=MSM Tenant Workload Slice (Rootless Docker Gameserver & Apps)

[Slice]
CPUWeight=50
IOWeight=50
MemoryHigh=${WORKLOAD_HIGH_MB}M
MemoryMax=${WORKLOAD_MAX_MB}M
EOF
    mkdir -p /etc/systemd/system/postgresql.service.d /etc/systemd/system/redis-server.service.d /etc/systemd/system/msm-docs-sidecar.service.d
    printf '[Service]\nSlice=msm-control.slice\nOOMScoreAdjust=-900\n' > /etc/systemd/system/postgresql.service.d/msm-oom.conf
    printf '[Service]\nSlice=msm-control.slice\nOOMScoreAdjust=-850\n' > /etc/systemd/system/redis-server.service.d/msm-oom.conf
    printf '[Service]\nSlice=msm-control.slice\nOOMScoreAdjust=-750\n' > /etc/systemd/system/msm-docs-sidecar.service.d/msm-slice.conf

    cat > /etc/systemd/system/msm-docker-socket-acl.service <<'EOF'
[Unit]
Description=MSM Docker Socket ACL Sync

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/msm-docker-socket-acl
EOF
    cat > /etc/systemd/system/msm-docker-socket-acl.path <<PATHEOF
[Unit]
Description=Watch msm-docker Rootless Socket for ACL Sync

[Path]
PathExists=/run/user/${MSM_DOCKER_UID}/docker.sock

[Install]
WantedBy=multi-user.target
PATHEOF
    systemctl enable msm-docker-socket-acl.path >/dev/null 2>&1 || true
    systemctl start msm-docker-socket-acl.path >/dev/null 2>&1 || true

    EFFECTIVE_REDIS_URL=""
    if [[ -f "$ENV_FILE" ]]; then
        EFFECTIVE_REDIS_URL=$(grep -E '^MSM_REDIS_URL=' "$ENV_FILE" | cut -d'=' -f2- | sed 's/^"//;s/"$//' || true)
    fi
    if [[ -n "$EFFECTIVE_REDIS_URL" ]]; then
        PANEL_WORKER_MODE="api"
        CPU_CORES=$(nproc 2>/dev/null || echo 2)
        if [[ "$CPU_CORES" -lt 2 ]]; then MSM_UVICORN_WORKERS=2
        elif [[ "$CPU_CORES" -gt 4 ]]; then MSM_UVICORN_WORKERS=4
        else MSM_UVICORN_WORKERS="$CPU_CORES"
        fi
    else
        PANEL_WORKER_MODE="all"
        MSM_UVICORN_WORKERS=1
    fi
    if [[ -f "$ENV_FILE" ]]; then
        if grep -qE '^MSM_WORKER_MODE=' "$ENV_FILE"; then
            sed -i -E "s|^MSM_WORKER_MODE=.*|MSM_WORKER_MODE=\"${PANEL_WORKER_MODE}\"|" "$ENV_FILE"
        else
            printf 'MSM_WORKER_MODE="%s"\n' "$PANEL_WORKER_MODE" >> "$ENV_FILE"
        fi
    fi

    # Dokumente-Sidecar Service
    cat > /etc/systemd/system/msm-docs-sidecar.service <<EOF
[Unit]
Description=MSM Dokumente Sidecar (Hocuspocus/Yjs)
After=network.target msm-dis-sidecar.service
Wants=msm-dis-sidecar.service

[Service]
Type=simple
User=$MSM_USER
Group=$MSM_USER
WorkingDirectory=$MSM_DIR/docs-sidecar
Environment="PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
EnvironmentFile=$MSM_DIR/docs-sidecar/.env
ExecStart=/usr/bin/node --max-old-space-size=768 server.mjs
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=$MSM_DIR
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF

    # DIS Sidecar Service
    cat > /etc/systemd/system/msm-dis-sidecar.service <<EOF
[Unit]
Description=MSM DIS Sidecar (Crypto Service)
After=network.target

[Service]
Type=simple
User=$MSM_USER
Group=$MSM_USER
Slice=msm-control.slice
OOMScoreAdjust=-750
WorkingDirectory=$MSM_DIR/dis-sidecar
Environment="NODE_ENV=production"
Environment="PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
EnvironmentFile=$MSM_DIR/dis-sidecar/.env
ExecStart=/usr/bin/node $MSM_DIR/dis-sidecar/server.mjs
Restart=on-failure
RestartSec=3
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF

    # --force-recreate: scheitert der Start an einem belegten Port, laesst
    # Docker den angelegten Container liegen. Der naechste Versuch startete ihn
    # dann ohne jede Portfreigabe, und systemd meldete „Started“ (27.09.2026).
    # Frisch angelegt scheitert jeder Versuch sichtbar, bis der Port frei ist.
    # SearXNG Search Sidecar Service (isoliert unter $MSM_DOCKER_USER)
    if [[ -d "$MSM_DIR/searxng-sidecar" ]]; then
        chown -R "$MSM_DOCKER_USER:$MSM_DOCKER_USER" "$MSM_DIR/searxng-sidecar" 2>/dev/null || true
        cat > /etc/systemd/system/msm-searxng.service <<EOF
[Unit]
Description=MSM SearXNG Search Sidecar
After=network.target
Wants=network.target

[Service]
Type=simple
User=$MSM_DOCKER_USER
Group=$MSM_DOCKER_USER
Slice=msm-control.slice
WorkingDirectory=$MSM_DIR/searxng-sidecar
Environment="DOCKER_HOST=$MSM_DOCKER_HOST"
Environment="PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
ExecStart=/usr/bin/docker compose up --force-recreate
ExecStop=/usr/bin/docker compose down
Restart=on-failure
RestartSec=5
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF
    fi

    # Wetter Sidecar Service (Vorhersage über MSM, isoliert unter $MSM_DOCKER_USER)
    if [[ -d "$MSM_DIR/wetter-sidecar" ]]; then
        chown -R "$MSM_DOCKER_USER:$MSM_DOCKER_USER" "$MSM_DIR/wetter-sidecar" 2>/dev/null || true
        cat > /etc/systemd/system/msm-wetter.service <<EOF
[Unit]
Description=MSM Weather Sidecar
After=network.target
Wants=network.target

[Service]
Type=simple
User=$MSM_DOCKER_USER
Group=$MSM_DOCKER_USER
Slice=msm-control.slice
WorkingDirectory=$MSM_DIR/wetter-sidecar
Environment="DOCKER_HOST=$MSM_DOCKER_HOST"
Environment="PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
ExecStart=/usr/bin/docker compose up --force-recreate
ExecStop=/usr/bin/docker compose down
Restart=on-failure
RestartSec=5
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF
    fi

    # LiveKit Media Sidecar Service (Anrufe im Messenger, isoliert unter $MSM_DOCKER_USER)
    if [[ -d "$MSM_DIR/livekit-sidecar" ]]; then
        chown -R "$MSM_DOCKER_USER:$MSM_DOCKER_USER" "$MSM_DIR/livekit-sidecar" 2>/dev/null || true
        cat > /etc/systemd/system/msm-livekit.service <<EOF
[Unit]
Description=MSM LiveKit Media Sidecar
After=network.target
Wants=network.target

[Service]
Type=simple
User=$MSM_DOCKER_USER
Group=$MSM_DOCKER_USER
Slice=msm-control.slice
WorkingDirectory=$MSM_DIR/livekit-sidecar
Environment="DOCKER_HOST=$MSM_DOCKER_HOST"
Environment="PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
ExecStart=/usr/bin/docker compose up --force-recreate
ExecStop=/usr/bin/docker compose down
Restart=on-failure
RestartSec=5
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF
        # Bestandsinstallationen haben die beiden Medienports noch nicht offen.
        # Ohne sie kommt ein Anruf zustande und bleibt stumm.
        if command -v ufw &>/dev/null; then
            ufw allow 7881/tcp comment 'MSM LiveKit media (TCP fallback)' 2>/dev/null || true
            ufw allow 7882/udp comment 'MSM LiveKit media' 2>/dev/null || true
        fi
    fi

    # Panel Service (Multi-Worker API)
    cat > /etc/systemd/system/msm-panel.service <<EOF
[Unit]
Description=Maunting Service Manager Panel
After=network.target redis-server.service msm-dis-sidecar.service msm-docs-sidecar.service
Wants=redis-server.service msm-docs-sidecar.service
Requires=msm-dis-sidecar.service

[Service]
Type=simple
User=msm
Group=msm
Slice=msm-control.slice
OOMScoreAdjust=-800
WorkingDirectory=/opt/msm/backend
Environment="PATH=/opt/msm/backend/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
Environment="MSM_WORKER_MODE=${PANEL_WORKER_MODE}"
Environment="MSM_DRAIN_FLAG_FILE=${DRAIN_FLAG_FILE}"
ExecStart=/opt/msm/backend/venv/bin/uvicorn main:app --host 127.0.0.1 --port 8000 --workers ${MSM_UVICORN_WORKERS} --proxy-headers --forwarded-allow-ips=127.0.0.1 --timeout-graceful-shutdown 30
Restart=on-failure
RestartSec=5
TimeoutStopSec=45
StandardOutput=journal
StandardError=journal

PrivateTmp=true
ProtectSystem=strict
ProtectHome=false
ReadWritePaths=/opt/msm -/etc/ufw -/var/lib/ufw -/run/ufw -/run/ufw.lock -/run/user -/run/sudo -/etc/caddy -/run/caddy -/var/log/caddy -/run/systemd

[Install]
WantedBy=multi-user.target
EOF

    # Panel-Update aus dem Dashboard: eigener Cgroup, damit der Neustart von
    # msm-panel.service das laufende Update nicht mitbeendet.
    cat > /etc/systemd/system/msm-panel-update.service <<EOF
[Unit]
Description=MSM Panel Update (triggered by panel)
After=network.target

[Service]
Type=oneshot
User=root
ExecStart=/bin/bash $MSM_DIR/update.sh --force
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF

    # Dedizierter Hintergrund-Worker (APScheduler / Pumpen / Node Heartbeats)
    cat > /etc/systemd/system/msm-worker.service <<EOF
[Unit]
Description=Maunting Service Manager Background Worker
After=network.target postgresql.service redis-server.service msm-dis-sidecar.service msm-docs-sidecar.service
Wants=redis-server.service msm-docs-sidecar.service
Requires=msm-dis-sidecar.service

[Service]
Type=simple
User=msm
Group=msm
Slice=msm-control.slice
OOMScoreAdjust=-300
WorkingDirectory=/opt/msm/backend
Environment="PATH=/opt/msm/backend/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
Environment="MSM_WORKER_MODE=worker"
Environment="MSM_DRAIN_FLAG_FILE=${DRAIN_FLAG_FILE}"
ExecStart=/opt/msm/backend/venv/bin/python -u worker.py
Restart=on-failure
RestartSec=5
TimeoutStopSec=45
StandardOutput=journal
StandardError=journal
PrivateTmp=true
ProtectSystem=strict
ProtectHome=false
ReadWritePaths=/opt/msm -/etc/ufw -/var/lib/ufw -/run/ufw -/run/ufw.lock -/run/sudo -/etc/caddy -/run/caddy -/var/log/caddy -/run/systemd

[Install]
WantedBy=multi-user.target
EOF

    # MSM Agent (local node, isolierter User $MSM_AGENT_USER)
    if [[ -d "$MSM_DIR/msm-agent" ]]; then
        cat > /etc/systemd/system/msm-agent.service <<EOF
[Unit]
Description=MSM Agent (Node Runtime)
After=network.target msm-docker-socket-acl.service

[Service]
Type=simple
User=$MSM_AGENT_USER
Group=$MSM_AGENT_USER
Slice=msm-control.slice
OOMScoreAdjust=-500
WorkingDirectory=$MSM_DIR/msm-agent
Environment="PATH=$MSM_DIR/msm-agent/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
Environment="DOCKER_HOST=$MSM_DOCKER_HOST"
EnvironmentFile=-$MSM_DIR/msm-agent/.env
ExecStartPre=+/usr/local/sbin/msm-docker-socket-acl
ExecStart=$MSM_DIR/msm-agent/venv/bin/python main.py
Restart=on-failure
RestartSec=5
StandardOutput=journal
StandardError=journal
PrivateTmp=true
ProtectSystem=strict
ProtectHome=false
StateDirectory=msm-agent
ReadWritePaths=$MSM_DIR/msm-agent $MSM_DIR/servers -/run/user -/run/sudo -/var/lib/msm-agent -/var/lib/msm-quotas

[Install]
WantedBy=multi-user.target
EOF
    fi

    systemctl daemon-reload
    systemctl enable msm-dis-sidecar.service
    if [[ -d "$MSM_DIR/docs-sidecar" ]]; then
        systemctl enable msm-docs-sidecar.service 2>/dev/null || true
    fi
    if [[ -d "$MSM_DIR/searxng-sidecar" ]]; then
        systemctl enable msm-searxng.service 2>/dev/null || true
    fi
    if [[ -d "$MSM_DIR/wetter-sidecar" ]]; then
        systemctl enable msm-wetter.service 2>/dev/null || true
    fi
    if [[ -d "$MSM_DIR/livekit-sidecar" ]]; then
        systemctl enable msm-livekit.service 2>/dev/null || true
    fi
    systemctl enable msm-panel.service
    if [[ "$PANEL_WORKER_MODE" == "api" ]]; then
        systemctl enable msm-worker.service
    else
        systemctl disable msm-worker.service >/dev/null 2>&1 || true
        systemctl stop msm-worker.service >/dev/null 2>&1 || true
    fi
    if [[ -f /etc/systemd/system/msm-agent.service ]]; then
        systemctl enable msm-agent.service
    fi
    ok "systemd Services registriert."
fi

# ── Frontend bauen (in Staging-Ordner dist.next, laufendes dist bleibt online) ──
restore_panel_ownership
if $NEED_FRONTEND || [[ ! -f "$MSM_DIR/frontend/dist/index.html" ]]; then
    log "Baue Frontend in Staging-Verzeichnis (dist.next)..."
    rm -rf "$MSM_DIR/frontend/dist.next" 2>/dev/null || true
    if ! su - msm -c "
        set -e
        cd $MSM_DIR/frontend
        npm install -q
        npm run check
        npx tsc
        npx vite build --outDir dist.next
    " 2>&1 | tee -a "$LOG_FILE"; then
        rm -rf "$MSM_DIR/frontend/dist.next" 2>/dev/null || true
        err "Frontend-Build fehlgeschlagen. Bestehendes Frontend bleibt aktiv; Update abgebrochen."
    fi
    [[ -f "$MSM_DIR/frontend/dist.next/index.html" ]] \
        || err "Frontend-Build unvollständig (dist.next/index.html fehlt)."
    FRONTEND_STAGED=true
else
    log "Frontend unverändert — überspringe Build."
fi

# ── Panel-Service reparieren: NoNewPrivileges entfernen (blockiert sudo) ──
PANEL_UNIT="/etc/systemd/system/msm-panel.service"
if [[ -f "$PANEL_UNIT" ]] && grep -q 'NoNewPrivileges=true' "$PANEL_UNIT"; then
    log "Entferne NoNewPrivileges aus Panel-Service (inkompatibel mit sudo)..."
    sed -i '/^NoNewPrivileges=true$/d' "$PANEL_UNIT"
    if $SYSTEMD_AVAILABLE; then
        systemctl daemon-reload
    fi
    ok "Panel-Service aktualisiert"
fi

# ── Panel-Service reparieren: System-PATH erweitern, damit docker auffindbar ──
# Alte Installationen hatten ``PATH=/opt/msm/backend/venv/bin`` ohne ``/usr/bin``.
# Folge: ``shutil.which("docker")`` schlug fehl, der Console-Stream meldete
# permanent "Docker CLI nicht im PATH des Backends". Idempotenter sed-Fix.
NEW_PATH_LINE='Environment="PATH=/opt/msm/backend/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"'
if [[ -f "$PANEL_UNIT" ]] && grep -qE '^Environment="PATH=/opt/msm/backend/venv/bin"\s*$' "$PANEL_UNIT"; then
    log "Erweitere Panel-Service PATH um System-Pfade (Docker-CLI auffindbar machen)..."
    sed -i "s|^Environment=\"PATH=/opt/msm/backend/venv/bin\"\s*\$|${NEW_PATH_LINE}|" "$PANEL_UNIT"
    if $SYSTEMD_AVAILABLE; then
        systemctl daemon-reload
    fi
    ok "Panel-Service PATH erweitert"
fi

# ── Panel-Service reparieren: UFW-ReadWritePaths optional markieren und -/run/run hinzufügen ──
# Wenn UFW beim Service-Start die Lockdatei noch nicht erzeugt hat,
# scheitert das systemd-Namespacing mit ``status=226/NAMESPACE``.
# ``-``-Praefix laesst systemd fehlende Pfade still ueberspringen.
# ``-/run/user`` wird fuer die Verbindung zum Rootless Docker Socket benoetigt.
GOOD_RWP="ReadWritePaths=/opt/msm -/etc/ufw -/var/lib/ufw -/run/ufw -/run/ufw.lock -/run/user -/run/sudo -/etc/caddy -/run/caddy -/var/log/caddy -/run/systemd"
BAD_RWP_1="ReadWritePaths=/opt/msm /etc/systemd/system /run/ufw /var/lib/ufw /etc/ufw /run/ufw.lock"
BAD_RWP_2="ReadWritePaths=/opt/msm -/etc/ufw -/var/lib/ufw -/run/ufw -/run/ufw.lock"

UPDATED_RWP=false
if [[ -f "$PANEL_UNIT" ]]; then
    if grep -qF "$BAD_RWP_1" "$PANEL_UNIT"; then
        sed -i "s|${BAD_RWP_1}|${GOOD_RWP}|" "$PANEL_UNIT"
        UPDATED_RWP=true
    elif grep -qF "$BAD_RWP_2" "$PANEL_UNIT"; then
        sed -i "s|${BAD_RWP_2}|${GOOD_RWP}|" "$PANEL_UNIT"
        UPDATED_RWP=true
    else
        if ! grep -qF "-/run/user" "$PANEL_UNIT"; then
            sed -i 's|^ReadWritePaths=\(.*\)|ReadWritePaths=\1 -/run/user|' "$PANEL_UNIT"
            UPDATED_RWP=true
        fi
        if ! grep -qF "-/run/sudo" "$PANEL_UNIT"; then
            sed -i 's|^ReadWritePaths=\(.*\)|ReadWritePaths=\1 -/run/sudo|' "$PANEL_UNIT"
            UPDATED_RWP=true
        fi
        if ! grep -qF "-/etc/caddy" "$PANEL_UNIT"; then
            sed -i 's|^ReadWritePaths=\(.*\)|ReadWritePaths=\1 -/etc/caddy -/run/caddy|' "$PANEL_UNIT"
            UPDATED_RWP=true
        fi
        if ! grep -qF "-/var/log/caddy" "$PANEL_UNIT"; then
            sed -i 's|^ReadWritePaths=\(.*\)|ReadWritePaths=\1 -/var/log/caddy|' "$PANEL_UNIT"
            UPDATED_RWP=true
        fi
        if ! grep -qF "-/run/systemd" "$PANEL_UNIT"; then
            sed -i 's|^ReadWritePaths=\(.*\)|ReadWritePaths=\1 -/run/systemd|' "$PANEL_UNIT"
            UPDATED_RWP=true
        fi
    fi
fi

WORKER_UNIT="/etc/systemd/system/msm-worker.service"
if [[ -f "$WORKER_UNIT" ]]; then
    if ! grep -qF "-/var/log/caddy" "$WORKER_UNIT"; then
        sed -i 's|^ReadWritePaths=\(.*\)|ReadWritePaths=\1 -/var/log/caddy|' "$WORKER_UNIT"
        UPDATED_RWP=true
    fi
    if ! grep -qF "-/run/systemd" "$WORKER_UNIT"; then
        sed -i 's|^ReadWritePaths=\(.*\)|ReadWritePaths=\1 -/run/systemd|' "$WORKER_UNIT"
        UPDATED_RWP=true
    fi
fi

if $UPDATED_RWP; then
    log "Aktualisiere ReadWritePaths des Panel-Services (füge -/run/user hinzu)..."
    if $SYSTEMD_AVAILABLE; then
        systemctl daemon-reload
    fi
    ok "Panel-Service ReadWritePaths aktualisiert"
fi

# ── Panel-Service reparieren: ProtectHome=true deaktivieren ──
# ProtectHome=true macht /run/user fuer das Panel unsichtbar, was den Zugriff
# auf den Rootless Docker Socket blockiert. Wir aendern es auf false.
if [[ -f "$PANEL_UNIT" ]] && grep -q 'ProtectHome=true' "$PANEL_UNIT"; then
    log "Deaktiviere ProtectHome im Panel-Service (erforderlich für Zugriff auf /run/user)..."
    sed -i 's|ProtectHome=true|ProtectHome=false|' "$PANEL_UNIT"
    if $SYSTEMD_AVAILABLE; then
        systemctl daemon-reload
    fi
    ok "Panel-Service ProtectHome deaktiviert"
fi

# ── Rootless Docker Konfiguration (Legacy-Fallback ohne $MSM_DIR/msm-agent) ──
# Im Standard-Setup mit msm-agent erfolgt die idempotente Konfiguration inklusive
# daemon.json, slirp4netns-override.conf und Snapshot-geschütztem Restart oben.
if [[ ! -d "$MSM_DIR/msm-agent" ]]; then
    if ! command -v slirp4netns &>/dev/null; then
        log "Installiere slirp4netns für UDP Source-IP Erhalt..."
        apt-get install -y -qq slirp4netns 2>/dev/null || true
    fi
    TARGET_DOCKER_USER="$(id "$MSM_DOCKER_USER" &>/dev/null && echo "$MSM_DOCKER_USER" || echo "$MSM_USER")"
    TARGET_DOCKER_HOME="$(getent passwd "$TARGET_DOCKER_USER" | cut -d: -f6 || echo "$MSM_DOCKER_HOME")"
    if id "$TARGET_DOCKER_USER" &>/dev/null; then
        TARGET_DOCKER_UID=$(id -u "$TARGET_DOCKER_USER")
        MSM_OVERRIDE_CONF="${TARGET_DOCKER_HOME}/.config/systemd/user/docker.service.d/override.conf"
        TMP_OVERRIDE_CONF=$(mktemp /tmp/msm-docker-override-legacy.XXXXXX)
        cat > "$TMP_OVERRIDE_CONF" <<EOF
[Service]
Environment="DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/${TARGET_DOCKER_UID}/bus"
Environment="DOCKERD_ROOTLESS_ROOTLESSKIT_PORT_DRIVER=slirp4netns"
Environment="DOCKERD_ROOTLESS_ROOTLESSKIT_DISABLE_HOST_LOOPBACK=true"
EOF
        if [[ ! -f "$MSM_OVERRIDE_CONF" ]] || ! cmp -s "$TMP_OVERRIDE_CONF" "$MSM_OVERRIDE_CONF"; then
            log "Konfiguriere Rootless Docker für $TARGET_DOCKER_USER (slirp4netns + disable-host-loopback)..."
            su -s /bin/bash "$TARGET_DOCKER_USER" -c "mkdir -p ~/.config/systemd/user/docker.service.d" 2>/dev/null || true
            cp "$TMP_OVERRIDE_CONF" "$MSM_OVERRIDE_CONF"
            chown "$TARGET_DOCKER_USER:$TARGET_DOCKER_USER" "$MSM_OVERRIDE_CONF"
            chmod 0644 "$MSM_OVERRIDE_CONF" 2>/dev/null || true
            if $SYSTEMD_AVAILABLE; then
                _write_docker_restart_snapshot "$TARGET_DOCKER_USER" "$TARGET_DOCKER_UID"
                su -s /bin/bash "$TARGET_DOCKER_USER" -c "export XDG_RUNTIME_DIR=/run/user/${TARGET_DOCKER_UID} DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/${TARGET_DOCKER_UID}/bus; systemctl --user daemon-reload && systemctl --user restart docker.service" 2>/dev/null || true
                /usr/local/sbin/msm-docker-socket-acl 2>/dev/null || true
                ok "Rootless Docker mit slirp4netns und Loopback-Isolation neugestartet"
            fi
        fi
        rm -f "$TMP_OVERRIDE_CONF"
    fi
fi

swap_frontend_dist() {
    $FRONTEND_STAGED || return 0
    local fe_dir="$MSM_DIR/frontend"
    [[ -f "$fe_dir/dist.next/index.html" ]] || return 0
    rm -rf "$fe_dir/dist.prev"
    if [[ -e "$fe_dir/dist" ]]; then
        mv "$fe_dir/dist" "$fe_dir/dist.prev"
    fi
    if ! mv "$fe_dir/dist.next" "$fe_dir/dist"; then
        if [[ -e "$fe_dir/dist.prev" && ! -e "$fe_dir/dist" ]]; then
            mv "$fe_dir/dist.prev" "$fe_dir/dist" 2>/dev/null || true
        fi
        err "Frontend-Tausch fehlgeschlagen; vorheriges frontend/dist wiederhergestellt."
    fi
    rm -rf "$fe_dir/dist.prev"
    FRONTEND_STAGED=false
    ok "Frontend aktualisiert (staged swap)."
}

drain_backend_workloads() {
    $SKIP_DRAIN && return 0
    systemctl is-active --quiet msm-panel.service 2>/dev/null || return 0
    local timeout_sec="$MSM_UPDATE_DRAIN_TIMEOUT"
    [[ "$timeout_sec" =~ ^[0-9]+$ ]] || timeout_sec=60
    if (( timeout_sec <= 0 )); then
        return 0
    fi
    if (( timeout_sec > 780 )); then
        timeout_sec=780
    fi

    log "Aktiviere Graceful Drain (max. ${timeout_sec}s Wartezeit für laufende KI-Streams & Builds)..."
    local py_bin="$MSM_DIR/backend/venv/bin/python"
    if ! su -s /bin/bash "$MSM_USER" -c "
        cd $(printf '%q' "$MSM_DIR/backend")
        MSM_DRAIN_FLAG_FILE=$(printf '%q' "$DRAIN_FLAG_FILE") $(printf '%q' "$py_bin") -c \"from services.drain_service import enable_drain; enable_drain(reason='panel_update', ttl_seconds=$((timeout_sec + 120)))\"
    " >>"$LOG_FILE" 2>&1; then
        warn "Graceful Drain konnte nicht aktiviert werden — fahre ohne Wartezeit fort."
        return 0
    fi
    DRAIN_ENABLED_BY_UPDATER=true

    local drain_rc=0
    su -s /bin/bash "$MSM_USER" -c "
        cd $(printf '%q' "$MSM_DIR/backend")
        MSM_DRAIN_FLAG_FILE=$(printf '%q' "$DRAIN_FLAG_FILE") $(printf '%q' "$py_bin") - \"$timeout_sec\" <<'PY'
import sys, time
from database import SessionLocal
from services.drain_service import count_active_workloads

timeout = int(sys.argv[1])
deadline = time.monotonic() + timeout
while True:
    db = SessionLocal()
    try:
        c = count_active_workloads(db)
    finally:
        db.close()
    total = int(c.get('active_total') or 0)
    if total == 0:
        print('DRAIN_IDLE', flush=True)
        sys.exit(0)
    if time.monotonic() >= deadline:
        print(f\"DRAIN_TIMEOUT total={total} ai={c.get('active_ai_runs', 0)} builds={c.get('active_frontend_builds', 0)}\", flush=True)
        sys.exit(2)
    print(f\"Graceful Drain aktiv (total={total}, ai={c.get('active_ai_runs', 0)}, builds={c.get('active_frontend_builds', 0)}) — warte kurz auf Abschluss...\", flush=True)
    time.sleep(2)
PY
    " 2>>"$LOG_FILE" | while IFS= read -r _line; do
        case "$_line" in
            DRAIN_IDLE) ok "Alle laufenden KI-/Sandbox-Aufgaben abgeschlossen; starte Panel sauber neu." ;;
            DRAIN_TIMEOUT*) warn "Drain-Timeout (${timeout_sec}s) erreicht (${_line#DRAIN_TIMEOUT }) — fahre mit kontrolliertem Service-Neustart fort." ;;
            *) log "$_line" ;;
        esac
    done || drain_rc=$?
    if (( drain_rc != 0 )); then
        warn "Drain-Statusprüfung beendet (Exit ${drain_rc}) — fahre mit Service-Neustart fort."
    fi
}

# ── Service neustarten (selektiv nach geänderten Bereichen) ──
log "Prüfe und starte betroffene Services neu..."
if $SYSTEMD_AVAILABLE; then
    NEED_PANEL_CYCLE=false
    if $NEED_BACKEND || $NEED_DIS || ! systemctl is-active --quiet msm-panel.service 2>/dev/null; then
        NEED_PANEL_CYCLE=true
    fi
    if $NEED_PANEL_CYCLE; then
        drain_backend_workloads
    fi

    if $NEED_DIS || ! systemctl is-active --quiet msm-dis-sidecar.service 2>/dev/null; then
        log "Starte DIS Sidecar..."
        systemctl restart msm-dis-sidecar.service 2>/dev/null \
            || systemctl start msm-dis-sidecar.service 2>/dev/null \
            || err "DIS Sidecar konnte nicht gestartet werden."
        if ! systemctl is-active --quiet msm-dis-sidecar.service; then
            err "DIS Sidecar ist nicht aktiv. Prüfe: journalctl -u msm-dis-sidecar -n 50"
        fi
    else
        ok "DIS Sidecar unverändert — kein Neustart nötig."
    fi

    if [[ -f /etc/systemd/system/msm-docs-sidecar.service ]]; then
        if $NEED_DOCS || ! systemctl is-active --quiet msm-docs-sidecar.service 2>/dev/null; then
            log "Starte Dokumente-Sidecar..."
            systemctl restart msm-docs-sidecar.service 2>/dev/null \
                || systemctl start msm-docs-sidecar.service 2>/dev/null || true
            systemctl is-active --quiet msm-docs-sidecar.service \
                || warn "Dokumente-Sidecar ist nicht aktiv. Pruefe: journalctl -u msm-docs-sidecar -n 50"
        else
            ok "Dokumente-Sidecar unverändert — kein Neustart nötig."
        fi
    fi

    if [[ -f /etc/systemd/system/msm-searxng.service ]]; then
        if $NEED_SEARXNG || ! systemctl is-active --quiet msm-searxng.service 2>/dev/null; then
            log "Starte SearXNG Search Sidecar..."
            systemctl restart msm-searxng.service 2>/dev/null \
                || systemctl start msm-searxng.service 2>/dev/null || true
            ok "SearXNG Sidecar bereit."
        else
            ok "SearXNG Sidecar unverändert — kein Neustart nötig."
        fi
    fi

    # Wetter Sidecar starten
    if [[ -f /etc/systemd/system/msm-wetter.service ]]; then
        if $NEED_WETTER || ! systemctl is-active --quiet msm-wetter.service 2>/dev/null; then
            log "Starte Wetter Sidecar..."
            systemctl restart msm-wetter.service 2>/dev/null \
                || systemctl start msm-wetter.service 2>/dev/null || true
            _wetter_ok=false
            for _ in $(seq 1 20); do
                if curl -fsS --max-time 2 http://127.0.0.1:8890/health >/dev/null 2>&1; then
                    _wetter_ok=true
                    break
                fi
                sleep 2
            done
            if [[ "$_wetter_ok" == true ]]; then
                ok "Wetter Sidecar bereit."
            else
                warn "Wetter Sidecar antwortet nicht auf 127.0.0.1:8890. Ursache: journalctl -u msm-wetter -n 30"
            fi
        else
            ok "Wetter Sidecar unverändert — kein Neustart nötig."
        fi
    fi

    if [[ -f /etc/systemd/system/msm-livekit.service ]]; then
        if $NEED_LIVEKIT || ! systemctl is-active --quiet msm-livekit.service 2>/dev/null; then
            log "Starte LiveKit Media Sidecar..."
            systemctl restart msm-livekit.service 2>/dev/null \
                || systemctl start msm-livekit.service 2>/dev/null || true
            _livekit_ok=false
            for _ in $(seq 1 15); do
                if curl -fsS --max-time 2 http://127.0.0.1:7880 >/dev/null 2>&1; then
                    _livekit_ok=true
                    break
                fi
                sleep 1
            done
            if [[ "$_livekit_ok" == true ]]; then
                ok "LiveKit Sidecar bereit."
            else
                warn "LiveKit Sidecar antwortet nicht auf 127.0.0.1:7880. Anrufe im Messenger gehen so nicht."
                _livekit_belegt=$(ss -Hlntup '( sport = :7880 or sport = :7881 or sport = :7882 )' 2>/dev/null || true)
                if [[ -n "$_livekit_belegt" ]]; then
                    warn "  Auf seinen Ports lauscht bereits:"
                    while IFS= read -r _zeile; do warn "    $_zeile"; done <<< "$_livekit_belegt"
                    warn "  Diesen Dienst anhalten oder auf andere Ports legen, dann: systemctl restart msm-livekit"
                fi
                warn "  Ursache im Journal: journalctl -u msm-livekit -n 30"
            fi
        else
            ok "LiveKit Sidecar unverändert — kein Neustart nötig."
        fi
    fi

    # DIS Migration: Fernet -> DIS (einmalig, nur wenn Backend aktualisiert und alte Daten vorhanden)
    if $NEED_BACKEND && grep -q '^MSM_DATABASE_URL=.*postgresql' "$ENV_FILE" 2>/dev/null; then
        log "Pruefe DIS-Migration (Fernet -> DIS)..."
        su - "$MSM_USER" -c "
            cd $MSM_DIR/backend
            source venv/bin/activate
            python3 scripts/migrate_to_dis.py
        " 2>&1 | tee -a "$LOG_FILE" || err "DIS-Migration fehlgeschlagen! Migration abgebrochen."
    fi

    if [[ -f /etc/systemd/system/msm-agent.service ]]; then
        if $NEED_AGENT || ! systemctl is-active --quiet msm-agent.service 2>/dev/null; then
            systemctl restart msm-agent.service 2>/dev/null \
                || systemctl start msm-agent.service 2>/dev/null \
                || err "Lokaler MSM Agent konnte nicht gestartet werden."
            AGENT_READY=false
            for _attempt in $(seq 1 30); do
                if curl -fsS --max-time 2 http://127.0.0.1:9000/health >/dev/null 2>&1; then
                    AGENT_READY=true
                    break
                fi
                sleep 1
            done
            $AGENT_READY || err "Lokaler MSM Agent ist nicht erreichbar. Prüfe: journalctl -u msm-agent -n 50"
        else
            ok "Lokaler MSM Agent unverändert — kein Neustart nötig."
        fi
    fi

    if $NEED_PANEL_CYCLE; then
        systemctl restart msm-panel.service || err "Panel konnte nicht gestartet werden."
        if [[ -f /etc/systemd/system/msm-worker.service ]] && systemctl is-enabled --quiet msm-worker.service 2>/dev/null; then
            systemctl restart msm-worker.service \
                || systemctl start msm-worker.service \
                || err "Hintergrund-Worker (msm-worker) konnte nicht gestartet werden."
            ok "Hintergrund-Worker aktiv (msm-worker)"
        fi
        PANEL_READY=false
        for _attempt in $(seq 1 30); do
            if curl -fsS --max-time 2 http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
                PANEL_READY=true
                break
            fi
            sleep 1
        done
        $PANEL_READY || err "Panel-Healthcheck fehlgeschlagen. Prüfe: journalctl -u msm-panel -n 50"
        if $DRAIN_ENABLED_BY_UPDATER; then
            rm -f "$DRAIN_FLAG_FILE" 2>/dev/null || true
            DRAIN_ENABLED_BY_UPDATER=false
        fi
    else
        if [[ -f /etc/systemd/system/msm-worker.service ]] \
            && systemctl is-enabled --quiet msm-worker.service 2>/dev/null \
            && ! systemctl is-active --quiet msm-worker.service 2>/dev/null; then
            systemctl start msm-worker.service \
                || err "Hintergrund-Worker (msm-worker) konnte nicht gestartet werden."
            ok "Hintergrund-Worker gestartet (msm-worker)"
        fi
        ok "Backend unverändert — Panel und Worker laufen ohne Neustart weiter."
    fi

    swap_frontend_dist

    if systemctl is-active --quiet caddy 2>/dev/null; then
        systemctl reload caddy 2>/dev/null \
            || systemctl restart caddy 2>/dev/null \
            || err "Caddy konnte nicht neu geladen werden."
    else
        systemctl restart caddy 2>/dev/null \
            || err "Caddy konnte nicht neu gestartet werden."
    fi
    systemctl is-active --quiet caddy \
        || err "Caddy ist nach dem Update nicht aktiv."
else
    err "systemd ist für sichere Produktionsupdates erforderlich."
fi

# ── Version aktualisieren ──
cd "$MSM_DIR"
NEW_VERSION=$(git describe --tags --always --match "v*" 2>/dev/null || echo "$LATEST_TAG")

# ── Fertig ──
echo ""
echo -e "${GREEN}═══════════════════════════════════════════════════════════════${NC}"
echo -e "${GREEN}  Update erfolgreich!${NC}"
echo -e "${GREEN}═══════════════════════════════════════════════════════════════${NC}"
echo ""
echo -e "  ${BOLD}Version:${NC} $CURRENT_VERSION → ${GREEN}$NEW_VERSION${NC}"
echo -e "  ${BOLD}Backup:${NC}  $BACKUP_FILE"
echo -e "  ${BOLD}Log:${NC}     $LOG_FILE"
echo ""
echo -e "  ${BOLD}Wichtig:${NC}"
echo -e "    - Prüfe das Panel im Browser"
echo -e "    - Bei Problemen: Rollback via Backup"
echo ""
UPDATE_SUCCEEDED=true
write_update_status "success"

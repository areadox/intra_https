#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 areadox
# =============================================
# INTERNE HTTPS – Geräte im Firmennetz mit gültigem Zertifikat
# =============================================
#   sudo ./interne-https.sh                Verwaltung im Browser öffnen
#   sudo ./interne-https.sh --port 9999    … auf anderem Port
#   sudo ./interne-https.sh apply          config.json ohne Oberfläche anwenden
#   sudo ./interne-https.sh status         Zustand der Container
#   sudo ./interne-https.sh uninstall      Container entfernen, öffentlichen DNS-Eintrag löschen
#   sudo ./interne-https.sh uninstall --purge   … und alle Daten in /opt/interne-https
#   sudo ./interne-https.sh update         auf die neueste Version aktualisieren
#   sudo ./interne-https.sh --lang en …    Sprache wählen: de oder en (als erste Angabe)
#
# Daten und Konfiguration: /opt/interne-https (config.json)
# Installiert bei Bedarf Docker (offizielles Repository).
# =============================================

set -euo pipefail

RED='\033[0;31m'; GREEN='\033[0;32m'; BLUE='\033[0;34m'; NC='\033[0m'
info() { echo -e "${BLUE}[INFO]${NC} $1"; }
ok()   { echo -e "${GREEN}[✓]${NC} $1"; }
fail() { echo -e "${RED}[✗]${NC} $1"; exit 1; }

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"   # auch über /usr/local/bin/interne-https

# --- Sprache -------------------------------------------------------------------
# --lang de|en, sonst die Sprache der vorhandenen Einrichtung (ohne Angabe: Deutsch),
# sonst die Systemsprache. INTERNE_HTTPS_LANG gibt die Wahl an die Verwaltung weiter.
system_lang() { case "${LC_ALL:-${LC_MESSAGES:-${LANG:-}}}" in de*|DE*) echo de ;; *) echo en ;; esac; }
CONFIG="${INTERNE_HTTPS_DIR:-/opt/interne-https}/config.json"
if [[ "${1:-}" == "--lang" ]]; then
    [[ "${2:-}" == de || "${2:-}" == en ]] || fail "--lang de|en"
    export INTERNE_HTTPS_LANG="$2"
    shift 2
fi
if [[ -n "${INTERNE_HTTPS_LANG:-}" ]]; then STACK_LANG="$INTERNE_HTTPS_LANG"
elif [[ -r "$CONFIG" ]]; then
    if grep -qE '"language": *"en"' "$CONFIG"; then STACK_LANG=en; else STACK_LANG=de; fi
else STACK_LANG=$(system_lang); fi
# t "deutsch" "english" -> Text in der gewählten Sprache
t() { if [[ "$STACK_LANG" == en ]]; then printf '%s' "$2"; else printf '%s' "$1"; fi; }

help_en() {
    cat <<'EOF'
=============================================
INTERNAL HTTPS – devices in the company network with a valid certificate
=============================================
  sudo ./interne-https.sh                Open the management page in the browser
  sudo ./interne-https.sh --port 9999    … on another port
  sudo ./interne-https.sh apply          Apply config.json without the interface
  sudo ./interne-https.sh status         State of the containers
  sudo ./interne-https.sh uninstall      Remove the containers, delete the public DNS record
  sudo ./interne-https.sh uninstall --purge   … and all data in /opt/interne-https
  sudo ./interne-https.sh update         Update to the latest version
  sudo ./interne-https.sh --lang de …    Choose the language: de or en (as the first option)

Data and configuration: /opt/interne-https (config.json)
Installs Docker if needed (official repository).
=============================================
EOF
}

case "${1:-}" in
    -h|--help) if [[ "$STACK_LANG" == en ]]; then help_en; else sed -n '4,18p' "$0" | sed 's/^# \{0,1\}//'; fi; exit 0 ;;
esac

[[ $EUID -eq 0 ]] || fail "$(t "Bitte mit sudo ausführen." "Please run with sudo.")"
grep -qiE 'debian|ubuntu' /etc/os-release || fail "$(t "Nur für Debian und Ubuntu." "Only for Debian and Ubuntu.")"

# Befehl "interne-https" anlegen (auch bei Installation per git clone)
[[ -e /usr/local/bin/interne-https ]] || ln -s "$SCRIPT_DIR/interne-https.sh" /usr/local/bin/interne-https 2>/dev/null || true

# --- Aktualisieren ---------------------------------------------------------------
if [[ "${1:-}" == "update" ]]; then
    [[ -d "$SCRIPT_DIR/.git" ]] || fail "$(t "$SCRIPT_DIR ist kein git-Repository – bitte neu installieren (siehe README)." "$SCRIPT_DIR is not a git repository – please reinstall (see README).")"
    info "$(t "Neueste Version holen ..." "Getting the latest version ...")"
    git -C "$SCRIPT_DIR" pull --ff-only
    ok "$(t "Aktualisiert. Änderungen werden beim nächsten 'Speichern und anwenden' bzw. mit 'interne-https apply' wirksam." "Updated. Changes take effect with the next 'Save and apply' or with 'interne-https apply'.")"
    exit 0
fi

# --- Grundpakete ---------------------------------------------------------------
missing=()
for cmd in python3 openssl curl ip; do command -v "$cmd" >/dev/null || missing+=("$cmd"); done
if [[ ${#missing[@]} -gt 0 ]]; then
    info "$(t "Installiere: ${missing[*]}" "Installing: ${missing[*]}")"
    apt-get update -qq
    apt-get install -y -qq python3 openssl curl iproute2 ca-certificates >/dev/null
fi

# --- Docker ---------------------------------------------------------------------
if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1; then
    info "$(t "Installiere Docker aus dem offiziellen Repository ..." "Installing Docker from the official repository ...")"
    # shellcheck source=/dev/null
    . /etc/os-release
    distro="debian"; codename="${VERSION_CODENAME:-}"
    if [[ "$ID" == "ubuntu" || "${ID_LIKE:-}" == *ubuntu* ]]; then
        distro="ubuntu"; codename="${UBUNTU_CODENAME:-$codename}"
    fi
    [[ -n "$codename" ]] || fail "$(t "Distributions-Codename nicht erkannt." "Distribution codename not recognised.")"
    apt-get update -qq
    apt-get install -y -qq ca-certificates curl gnupg >/dev/null
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL "https://download.docker.com/linux/$distro/gpg" -o /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/$distro $codename stable" \
        > /etc/apt/sources.list.d/docker.list
    apt-get update -qq
    apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin >/dev/null
    systemctl enable --now docker >/dev/null 2>&1 || true
    ok "$(t "Docker installiert" "Docker installed")"
fi

# --- Start ---------------------------------------------------------------------
case "${1:-}" in
    apply|status|sync) exec python3 "$SCRIPT_DIR/app/web.py" "$1" ;;
    uninstall)    shift; exec python3 "$SCRIPT_DIR/app/web.py" uninstall "$@" ;;
    --port)       [[ "${2:-}" =~ ^[0-9]+$ ]] || fail "$(t "--port braucht eine Zahl" "--port needs a number")"
                  exec python3 "$SCRIPT_DIR/app/web.py" serve --port "$2" ;;
    "")           exec python3 "$SCRIPT_DIR/app/web.py" serve ;;
    *)            fail "$(t "Unbekannte Option: $1 (siehe --help)" "Unknown option: $1 (see --help)")" ;;
esac

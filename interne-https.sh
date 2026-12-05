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

case "${1:-}" in
    -h|--help) sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
esac

[[ $EUID -eq 0 ]] || fail "Bitte mit sudo ausführen."
grep -qiE 'debian|ubuntu' /etc/os-release || fail "Nur für Debian und Ubuntu."

# Befehl "interne-https" anlegen (auch bei Installation per git clone)
[[ -e /usr/local/bin/interne-https ]] || ln -s "$SCRIPT_DIR/interne-https.sh" /usr/local/bin/interne-https 2>/dev/null || true

# --- Aktualisieren ---------------------------------------------------------------
if [[ "${1:-}" == "update" ]]; then
    [[ -d "$SCRIPT_DIR/.git" ]] || fail "$SCRIPT_DIR ist kein git-Repository – bitte neu installieren (siehe README)."
    info "Neueste Version holen ..."
    git -C "$SCRIPT_DIR" pull --ff-only
    ok "Aktualisiert. Änderungen werden beim nächsten 'Speichern und anwenden' bzw. mit 'interne-https apply' wirksam."
    exit 0
fi

# --- Grundpakete ---------------------------------------------------------------
missing=()
for cmd in python3 openssl curl ip; do command -v "$cmd" >/dev/null || missing+=("$cmd"); done
if [[ ${#missing[@]} -gt 0 ]]; then
    info "Installiere: ${missing[*]}"
    apt-get update -qq
    apt-get install -y -qq python3 openssl curl iproute2 ca-certificates >/dev/null
fi

# --- Docker ---------------------------------------------------------------------
if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1; then
    info "Installiere Docker aus dem offiziellen Repository ..."
    # shellcheck source=/dev/null
    . /etc/os-release
    distro="debian"; codename="${VERSION_CODENAME:-}"
    if [[ "$ID" == "ubuntu" || "${ID_LIKE:-}" == *ubuntu* ]]; then
        distro="ubuntu"; codename="${UBUNTU_CODENAME:-$codename}"
    fi
    [[ -n "$codename" ]] || fail "Distributions-Codename nicht erkannt."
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
    ok "Docker installiert"
fi

# --- Start ---------------------------------------------------------------------
case "${1:-}" in
    apply|status|sync) exec python3 "$SCRIPT_DIR/app/web.py" "$1" ;;
    uninstall)    shift; exec python3 "$SCRIPT_DIR/app/web.py" uninstall "$@" ;;
    --port)       [[ "${2:-}" =~ ^[0-9]+$ ]] || fail "--port braucht eine Zahl"
                  exec python3 "$SCRIPT_DIR/app/web.py" serve --port "$2" ;;
    "")           exec python3 "$SCRIPT_DIR/app/web.py" serve ;;
    *)            fail "Unbekannte Option: $1 (siehe --help)" ;;
esac

#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 areadox
# =============================================
# INTERNE HTTPS – SCHNELLINSTALLATION
# =============================================
# Aktualisiert das System, installiert git, holt das Repository nach
# /opt/intra_https und öffnet die Verwaltung im Browser.
#
#   curl -fsSL https://raw.githubusercontent.com/areadox/intra_https/main/install.sh | sudo bash
#
# Optionen (an "bash -s --" anhängen):
#   --no-upgrade   System nicht aktualisieren / do not update the system
#   --lang de|en   Sprache (Standard: Systemsprache) / language (default: system language)
# Danach genügt zum Öffnen:   sudo interne-https
# Aktualisieren:              sudo interne-https update
# =============================================

set -euo pipefail

REPO_URL="https://github.com/areadox/intra_https.git"
DIR="/opt/intra_https"
OLD_DIR="/opt/skripte/interne-https"          # frühere Installation im Repository "Skripte"
UPGRADE=true

# --- Sprache und Optionen -------------------------------------------------------
system_lang() { case "${LC_ALL:-${LC_MESSAGES:-${LANG:-}}}" in de*|DE*) echo de ;; *) echo en ;; esac; }
STACK_LANG=$(system_lang)
LANG_SET=()
# t "deutsch" "english" -> Text in der gewählten Sprache
t() { if [[ "$STACK_LANG" == en ]]; then printf '%s' "$2"; else printf '%s' "$1"; fi; }
while [[ $# -gt 0 ]]; do
    case "$1" in
        --no-upgrade) UPGRADE=false ;;
        --lang) [[ "${2:-}" == de || "${2:-}" == en ]] || { echo "--lang de|en" >&2; exit 1; }
                STACK_LANG="$2"; LANG_SET=(--lang "$2"); shift ;;
    esac
    shift
done

BLUE='\033[0;34m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; NC='\033[0m'
info() { echo -e "${BLUE}[INFO]${NC} $1"; }
ok()   { echo -e "${GREEN}[✓]${NC} $1"; }
warn() { echo -e "${YELLOW}[⚠]${NC} $1"; }
fail() { echo -e "${RED}[✗]${NC} $1"; exit 1; }

[[ $EUID -eq 0 ]] || fail "$(t "Bitte mit sudo ausführen: curl -fsSL … | sudo bash" "Please run with sudo: curl -fsSL … | sudo bash")"
grep -qiE 'debian|ubuntu' /etc/os-release || fail "$(t "Nur für Debian und Ubuntu." "Only for Debian and Ubuntu.")"
export DEBIAN_FRONTEND=noninteractive

info "$(t "Paketlisten aktualisieren ..." "Updating package lists ...")"
apt-get update -qq
if [[ "$UPGRADE" == true ]]; then
    info "$(t "System aktualisieren (kann einige Minuten dauern) ..." "Updating the system (can take a few minutes) ...")"
    apt-get -y -qq -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold full-upgrade
    ok "$(t "System aktualisiert" "System updated")"
fi

info "$(t "git installieren ..." "Installing git ...")"
apt-get install -y -qq git ca-certificates curl >/dev/null

if [[ -d "$DIR/.git" ]]; then
    info "$(t "Repository aktualisieren ($DIR) ..." "Updating the repository ($DIR) ...")"
    git -C "$DIR" pull --ff-only
else
    info "$(t "Repository holen nach $DIR ..." "Downloading the repository to $DIR ...")"
    git clone --depth 1 "$REPO_URL" "$DIR"
fi
chmod +x "$DIR/interne-https.sh"
ln -sf "$DIR/interne-https.sh" /usr/local/bin/interne-https
ok "$(t "Installiert in $DIR (Befehl: sudo interne-https)" "Installed in $DIR (command: sudo interne-https)")"

# Umzug von /opt/skripte/interne-https: Daten in /opt/interne-https bleiben, nur der
# Pi-hole-Abgleich zeigt noch auf den alten Ort.
UNIT=/etc/systemd/system/interne-https-sync.service
if [[ -f "$UNIT" ]] && grep -q "$OLD_DIR/" "$UNIT"; then
    sed -i "s#$OLD_DIR/#$DIR/#g" "$UNIT"
    systemctl daemon-reload || true
    ok "$(t "Pi-hole-Abgleich auf $DIR umgestellt" "Pi-hole sync switched to $DIR")"
fi

[[ -f /var/run/reboot-required ]] && warn "$(t "Das System-Update braucht einen Neustart – nach der Einrichtung: sudo reboot" "The system update needs a restart – after the setup: sudo reboot")"

exec "$DIR/interne-https.sh" "${LANG_SET[@]}"

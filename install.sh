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
# Option: --no-upgrade   System nicht aktualisieren
# Danach genügt zum Öffnen:   sudo interne-https
# Aktualisieren:              sudo interne-https update
# =============================================

set -euo pipefail

REPO_URL="https://github.com/areadox/intra_https.git"
DIR="/opt/intra_https"
OLD_DIR="/opt/skripte/interne-https"          # frühere Installation im Repository "Skripte"
UPGRADE=true
[[ "${1:-}" == "--no-upgrade" ]] && UPGRADE=false

BLUE='\033[0;34m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; NC='\033[0m'
info() { echo -e "${BLUE}[INFO]${NC} $1"; }
ok()   { echo -e "${GREEN}[✓]${NC} $1"; }
warn() { echo -e "${YELLOW}[⚠]${NC} $1"; }
fail() { echo -e "${RED}[✗]${NC} $1"; exit 1; }

[[ $EUID -eq 0 ]] || fail "Bitte mit sudo ausführen: curl -fsSL … | sudo bash"
grep -qiE 'debian|ubuntu' /etc/os-release || fail "Nur für Debian und Ubuntu."
export DEBIAN_FRONTEND=noninteractive

info "Paketlisten aktualisieren ..."
apt-get update -qq
if [[ "$UPGRADE" == true ]]; then
    info "System aktualisieren (kann einige Minuten dauern) ..."
    apt-get -y -qq -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold full-upgrade
    ok "System aktualisiert"
fi

info "git installieren ..."
apt-get install -y -qq git ca-certificates curl >/dev/null

if [[ -d "$DIR/.git" ]]; then
    info "Repository aktualisieren ($DIR) ..."
    git -C "$DIR" pull --ff-only
else
    info "Repository holen nach $DIR ..."
    git clone --depth 1 "$REPO_URL" "$DIR"
fi
chmod +x "$DIR/interne-https.sh"
ln -sf "$DIR/interne-https.sh" /usr/local/bin/interne-https
ok "Installiert in $DIR (Befehl: sudo interne-https)"

# Umzug von /opt/skripte/interne-https: Daten in /opt/interne-https bleiben, nur der
# Pi-hole-Abgleich zeigt noch auf den alten Ort.
UNIT=/etc/systemd/system/interne-https-sync.service
if [[ -f "$UNIT" ]] && grep -q "$OLD_DIR/" "$UNIT"; then
    sed -i "s#$OLD_DIR/#$DIR/#g" "$UNIT"
    systemctl daemon-reload || true
    ok "Pi-hole-Abgleich auf $DIR umgestellt"
fi

[[ -f /var/run/reboot-required ]] && warn "Das System-Update braucht einen Neustart – nach der Einrichtung: sudo reboot"

exec "$DIR/interne-https.sh"

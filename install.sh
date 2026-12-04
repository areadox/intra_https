#!/bin/bash
# =============================================
# INTERNE HTTPS – SCHNELLINSTALLATION
# =============================================
# Aktualisiert das System, installiert git, holt das Repository nach
# /opt/skripte und öffnet die Verwaltung im Browser.
#
#   curl -fsSL https://raw.githubusercontent.com/areadox/Skripte/main/interne-https/install.sh | sudo bash
#
# Option: --no-upgrade   System nicht aktualisieren
# =============================================

set -euo pipefail

REPO_URL="https://github.com/areadox/Skripte.git"
DIR="/opt/skripte"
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
chmod +x "$DIR/interne-https/interne-https.sh"
ok "Dateien liegen in $DIR/interne-https"

[[ -f /var/run/reboot-required ]] && warn "Das System-Update braucht einen Neustart – nach der Einrichtung: sudo reboot"

exec "$DIR/interne-https/interne-https.sh"

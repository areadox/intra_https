#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 areadox
"""
Interne HTTPS – Verwaltung

Macht Geräte und Programme im Firmennetz (NAS, Drucker, Router, Proxmox, andere
Server …) unter https://<name>.<domain> erreichbar – mit echtem Let's-Encrypt-
Zertifikat über die DNS-API des Anbieters (kein offener Port nötig) und optional
automatischem DNS-Update, wenn sich die IP des Servers ändert.

Technik: Caddy im Docker-Container. Dieses Programm erzeugt aus config.json die
Dateien für Caddy und Docker Compose und wendet sie an.

  web.py serve  --port 8899    Weboberfläche (HTTPS, Einmal-Token) zum Verwalten
  web.py apply                 config.json anwenden (ohne Oberfläche)
  web.py status                Zustand der Container anzeigen

Sprache: INTERNE_HTTPS_LANG=de|en, sonst "language" in config.json, sonst Browser bzw. System.

Nur Python-Standardbibliothek. Läuft als root (schreibt nach /opt/interne-https
und steuert Docker).
"""

import argparse
import hmac
import ipaddress
import http.server
import json
import os
import re
import secrets
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from http import cookies
from urllib.parse import parse_qs, urlparse

DATA_DIR = os.environ.get("INTERNE_HTTPS_DIR", "/opt/interne-https")
CONFIG_FILE = os.path.join(DATA_DIR, "config.json")
HERE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------- Sprache
# Ausdrücklich gewählt: --lang bzw. Umschalter auf der Seite; sonst "" (siehe choose_language)
LANG_CHOSEN = os.environ.get("INTERNE_HTTPS_LANG", "")
LANG = "de"


def tr(de, en):
    """Text in der aktiven Sprache."""
    return en if LANG == "en" else de


def choose_language(preferred):
    """Aktive Sprache: ausdrücklich gewählt, dann die Einrichtung (ohne Angabe: Deutsch),
    sonst preferred (Sprache des Browsers bzw. des Systems)."""
    if LANG_CHOSEN in ("de", "en"):
        return LANG_CHOSEN
    if os.path.exists(CONFIG_FILE):
        return "en" if load_config().get("language") == "en" else "de"
    return "de" if (preferred or "").strip().lower().startswith("de") else "en"


def page_html():
    """Verwaltungsseite in der aktiven Sprache (englische Texte aus en.txt)."""
    with open(os.path.join(HERE, "index.html"), encoding="utf-8") as f:
        html = f.read()
    if LANG != "en":
        return html
    with open(os.path.join(HERE, "en.txt"), encoding="utf-8") as f:
        pairs = [line.rstrip("\n").split(" => ", 1) for line in f if " => " in line and not line.startswith("#")]
    pairs.sort(key=lambda p: -len(p[0]))
    regex = re.compile("|".join("(" + re.sub(r"(\\ )+", r"\\s+", re.escape(de)) + ")" for de, _ in pairs))
    return regex.sub(lambda m: pairs[m.lastindex - 1][1], html)


# ---------------------------------------------------------------- Versionen
CADDY_VERSION = "2.11.9"
DDNS_MODULE = "github.com/mholt/caddy-dynamicdns@67d107a42c0279f6e6d58a6afe646745c8b44f78"
COREDNS_VERSION = "1.14.7"
DNSCTL_SRC = os.path.join(os.path.dirname(HERE), "dnsctl")

PROVIDERS = {
    # id: (Anzeigename, Go-Modul, Zugangsdaten, Caddyfile-Konfiguration, zusätzliche tls-Zeilen)
    "cloudflare": ("Cloudflare", "github.com/caddy-dns/cloudflare@v0.2.4", ["CF_API_TOKEN"],
                   "cloudflare {env.CF_API_TOKEN}", []),
    "hetzner": ("Hetzner (Hetzner Console)", "github.com/caddy-dns/hetzner/v2@v2.0.1", ["HETZNER_API_TOKEN"],
                "hetzner {env.HETZNER_API_TOKEN}", ["propagation_delay 30s"]),
    "ionos": ("IONOS", "github.com/caddy-dns/ionos@v1.3.0", ["IONOS_API_TOKEN"],
              "ionos {env.IONOS_API_TOKEN}", []),
    "netcup": ("netcup", "github.com/caddy-dns/netcup@v1.0.0",
               ["NETCUP_CUSTOMER_NUMBER", "NETCUP_API_KEY", "NETCUP_API_PASSWORD"],
               "netcup {\n\tcustomer_number {env.NETCUP_CUSTOMER_NUMBER}\n\tapi_key {env.NETCUP_API_KEY}\n"
               "\tapi_password {env.NETCUP_API_PASSWORD}\n}",
               ["propagation_delay 600s", "propagation_timeout 900s"]),
    "desec": ("deSEC", "github.com/caddy-dns/desec@v1.1.0", ["DESEC_TOKEN"],
              "desec {\n\ttoken {env.DESEC_TOKEN}\n}", []),
    "internal": (("Eigene Zertifizierungsstelle (ohne DNS-API)", "Own certificate authority (without DNS API)"), None, [], None, []),
}

RE_DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
RE_SUB = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
RE_URL = re.compile(r"^https?://[A-Za-z0-9.\-]+(:\d{1,5})?(/[A-Za-z0-9._~%/\-]*)?$")
RE_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

DEFAULT_CONFIG = {
    "language": "",             # "de" oder "en"; leer = Deutsch
    "domain": "",
    "zone": "",
    "provider": "cloudflare",
    "credentials": {},
    "acme_email": "",
    # Wie *.<domain> aufgelöst wird:
    #   auto   – öffentlicher Eintrag beim Anbieter, automatisch auf die Server-IP gesetzt
    #   manual – öffentlicher Eintrag, selbst angelegt
    #   local  – kein öffentlicher Eintrag; eigener DNS-Server hier im Netz
    #   pihole – kein öffentlicher Eintrag; Pi-hole im Netz bekommt die Zeile automatisch
    "dns_mode": "auto",
    "pihole_url": "",
    "pihole_password": "",
    "pihole_line": "",          # zuletzt vom Tool in Pi-hole geschriebene Zeile (zum gezielten Entfernen)
    "local_ip": "",
    "upstream_dns": "",
    "interface": "",
    "start_page": True,
    "start_title": "",
    "services": [],
}


# =========================================================== Hilfsfunktionen
def default_route():
    """(IP, Netzwerkkarte) der Standardroute."""
    ip, iface = "", ""
    try:
        out = subprocess.run(["ip", "-4", "route", "get", "1.1.1.1"], capture_output=True, text=True,
                             timeout=5).stdout.split()
        if "src" in out:
            ip = out[out.index("src") + 1]
        if "dev" in out:
            iface = out[out.index("dev") + 1]
    except (OSError, subprocess.TimeoutExpired, IndexError):
        pass
    return ip, iface


def ip_is_dynamic(ip):
    try:
        out = subprocess.run(["ip", "-4", "-o", "addr", "show"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return any(f" {ip}/" in line and "dynamic" in line for line in out.splitlines())


def slugify(text):
    text = text.lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(a, b)
    return re.sub(r"[^a-z0-9-]+", "-", text).strip("-")[:63] or "dienst"


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_FILE) as f:
            stored = json.load(f)
        if "dns_mode" not in stored and "dns_auto_update" in stored:   # ältere Version
            stored["dns_mode"] = "auto" if stored["dns_auto_update"] else "manual"
        stored.pop("dns_auto_update", None)
        cfg.update(stored)
    except FileNotFoundError:
        pass
    return cfg


def save_config(cfg):
    os.makedirs(DATA_DIR, mode=0o700, exist_ok=True)
    tmp = CONFIG_FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, CONFIG_FILE)


def zone_of(cfg):
    return cfg.get("zone") or ".".join(cfg["domain"].split(".")[-2:])


def ddns_record(cfg):
    zone = zone_of(cfg)
    return "*" if cfg["domain"] == zone else "*." + cfg["domain"][: -(len(zone) + 1)]


def acme(cfg):
    return cfg["provider"] != "internal"


def dns_mode(cfg):
    mode = cfg.get("dns_mode")
    if mode not in ("auto", "manual", "local", "pihole"):
        # ältere Konfiguration: dns_auto_update true/false
        mode = "auto" if cfg.get("dns_auto_update", True) else "manual"
    if mode == "auto" and not acme(cfg):
        mode = "manual"
    return mode


def ddns(cfg):
    return dns_mode(cfg) == "auto"


def local_dns(cfg):
    return dns_mode(cfg) == "local"


def pihole_mode(cfg):
    return dns_mode(cfg) == "pihole"


def current_ip(cfg):
    """Aktuelle IP dieses Servers (Netzwerkkarte aus der Konfiguration oder Standardroute)."""
    iface = cfg.get("interface")
    if iface:
        try:
            out = subprocess.run(["ip", "-4", "-o", "addr", "show", "dev", iface], capture_output=True, text=True,
                                 timeout=5).stdout.split()
            return out[out.index("inet") + 1].split("/")[0]
        except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
            pass
    return default_route()[0]


def local_subnet():
    """Netz der Standard-Netzwerkkarte, z.B. 192.168.0.0/24."""
    ip, iface = default_route()
    try:
        out = subprocess.run(["ip", "-4", "-o", "addr", "show", "dev", iface], capture_output=True, text=True,
                             timeout=5).stdout.split()
        return str(ipaddress.ip_interface(out[out.index("inet") + 1]).network)
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return f"{ip.rsplit('.', 1)[0]}.0/24" if ip else ""


def default_gateway():
    try:
        out = subprocess.run(["ip", "-4", "route", "show", "default"], capture_output=True, text=True,
                             timeout=5).stdout.split()
        return out[out.index("via") + 1] if "via" in out else ""
    except (OSError, subprocess.TimeoutExpired, IndexError, ValueError):
        return ""


def image_name(cfg):
    if not acme(cfg):
        return f"caddy:{CADDY_VERSION}"
    return f"interne-https-caddy:{CADDY_VERSION}-{cfg['provider']}{'-ddns' if ddns(cfg) else ''}"


def service_url(cfg, s):
    return f"https://{s['subdomain']}.{cfg['domain']}"


# ============================================================== Prüfung
def validate(data, saved):
    """Prüft Formulardaten -> (fehler, neue Konfiguration)."""
    errors, cfg = {}, dict(DEFAULT_CONFIG)
    cfg["language"] = LANG
    domain = str(data.get("domain", "")).strip().lower().rstrip(".")
    cfg["domain"] = domain
    if not RE_DOMAIN.match(domain):
        errors["domain"] = tr("Domain wie intern.firma.de angeben.", "Enter a domain such as intern.company.com.")
    cfg["zone"] = str(data.get("zone", "")).strip().lower().rstrip(".")
    if domain and cfg["zone"] and not (domain == cfg["zone"] or domain.endswith("." + cfg["zone"])):
        errors["zone"] = tr("Die Domain muss in dieser Zone liegen.", "The domain must be within this zone.")

    provider = data.get("provider", "")
    if provider not in PROVIDERS:
        errors["provider"] = tr("Bitte auswählen.", "Please choose.")
        provider = "internal"
    cfg["provider"] = provider
    creds = {}
    for key in PROVIDERS[provider][2]:
        value = str((data.get("credentials") or {}).get(key, "")).strip() or (saved.get("credentials") or {}).get(key, "")
        if not value:
            errors[f"cred_{key}"] = tr("Wird benötigt.", "Required.")
        elif "'" in value or "\n" in value:
            errors[f"cred_{key}"] = tr("Ungültige Zeichen.", "Invalid characters.")
        creds[key] = value
    cfg["credentials"] = creds

    cfg["acme_email"] = str(data.get("acme_email", "")).strip()
    if cfg["acme_email"] and not RE_EMAIL.match(cfg["acme_email"]):
        errors["acme_email"] = tr("Ungültige E-Mail-Adresse.", "Invalid email address.")
    mode = data.get("dns_mode", "auto")
    if mode not in ("auto", "manual", "local", "pihole"):
        mode = "manual"
    cfg["pihole_url"] = pihole_base(str(data.get("pihole_url", "")))
    cfg["pihole_line"] = saved.get("pihole_line", "")
    cfg["pihole_password"] = str(data.get("pihole_password", "")) or str(saved.get("pihole_password", ""))
    if mode == "pihole":
        if not re.match(r"^https?://[A-Za-z0-9.\-]+(:\d{1,5})?$", cfg["pihole_url"]):
            errors["pihole_url"] = tr("Adresse des Pi-hole, z.B. http://192.168.0.10", "Address of the Pi-hole, e.g. http://192.168.0.10")
        if not cfg["pihole_password"]:
            errors["pihole_password"] = tr("Passwort bzw. App-Passwort des Pi-hole angeben.", "Enter the password or app password of the Pi-hole.")
    if mode == "auto" and provider == "internal":
        errors["dns_mode"] = tr("Automatisch geht nur mit einem DNS-Anbieter mit API.", "Automatic only works with a DNS provider that has an API.")
    cfg["dns_mode"] = mode
    cfg["local_ip"] = str(data.get("local_ip", "")).strip()
    cfg["upstream_dns"] = str(data.get("upstream_dns", "")).strip()
    apex = bool(domain) and domain == (cfg["zone"] or ".".join(domain.split(".")[-2:]))
    if mode in ("local", "pihole") and apex and "domain" not in errors:
        errors["domain"] = (tr(f"Mit internem DNS (eigener Server oder Pi-hole) bitte eine Subdomain wie intern.{domain} verwenden – sonst "
                            f"beantwortet der interne DNS auch www.{domain} und die Mail-Server mit dieser IP, "
                            "und Website und E-Mail sind im Netz nicht mehr erreichbar.", f"With internal DNS (own server or Pi-hole), please use a subdomain such as intern.{domain}. Otherwise the internal DNS also answers www.{domain} and the mail servers with this IP, and the website and email can no longer be reached from the network."))
    if mode == "local":
        try:
            if ipaddress.ip_address(cfg["local_ip"]).version != 4:
                raise ValueError
        except ValueError:
            errors["local_ip"] = tr("IPv4-Adresse dieses Servers angeben (muss fest sein).", "Enter the IPv4 address of this server (it must be fixed).")
        ups = [u for u in re.split(r"[\s,]+", cfg["upstream_dns"]) if u]
        try:
            if not ups or any(ipaddress.ip_address(u).version != 4 for u in ups):
                raise ValueError
        except ValueError:
            errors["upstream_dns"] = tr("Eine oder mehrere IPv4-Adressen, z.B. 192.168.178.1 (Router).", "One or more IPv4 addresses, e.g. 192.168.178.1 (router).")
        cfg["upstream_dns"] = " ".join(ups)
    cfg["interface"] = str(data.get("interface", "")).strip()
    cfg["start_page"] = bool(data.get("start_page"))
    cfg["start_title"] = str(data.get("start_title", "")).strip()[:80]

    services, subs = [], set()
    if cfg["start_page"]:
        subs.add("start")
    for i, e in enumerate((data.get("services") or [])[:100]):
        s = {"title": str(e.get("title", "")).strip()[:60], "url": str(e.get("url", "")).strip()}
        if not s["title"]:
            errors[f"svc_{i}_title"] = tr("Name fehlt.", "Name is missing.")
        if not RE_URL.match(s["url"]):
            errors[f"svc_{i}_url"] = (tr("Adresse wie http://192.168.1.20 oder https://192.168.1.5:8006 angeben"
                                      " (optional mit Startpfad wie /admin/, ohne ? und Leerzeichen).", "Enter an address such as http://192.168.1.20 or https://192.168.1.5:8006 (optionally with a start path such as /admin/, without ? and spaces)."))
        s["subdomain"] = slugify(str(e.get("subdomain", "")).strip() or s["title"])
        if not RE_SUB.match(s["subdomain"]):
            errors[f"svc_{i}_subdomain"] = tr("Nur Kleinbuchstaben, Ziffern und Bindestrich.", "Only lower-case letters, digits and hyphens.")
        elif s["subdomain"] in subs:
            errors[f"svc_{i}_subdomain"] = tr("Schon vergeben", "Already in use") + (tr(" (Startseite)", " (start page)") if s["subdomain"] == "start" else "") + "."
        subs.add(s["subdomain"])
        s["insecure"] = bool(e.get("insecure"))
        s["rewrite_host"] = bool(e.get("rewrite_host"))
        s["description"] = str(e.get("description", "")).strip()[:120]
        services.append(s)
    cfg["services"] = services
    return errors, cfg


# ============================================================ Dateien erzeugen
def indent_block(text, tabs):
    return text.replace("\n", "\n" + "\t" * tabs)


def split_url(url):
    """http://ip:port/admin/ -> ("http://ip:port", "/admin/"). Caddy erlaubt hinter
    reverse_proxy nur Schema, Host und Port – ein Pfad wird zum Startpfad."""
    m = re.match(r"^(https?://[^/]+)(/.*)?$", url)
    path = (m.group(2) or "") if m else ""
    return (m.group(1) if m else url), ("" if path == "/" else path)


def proxy_block(s, tabs=2):
    t = "\t" * tabs
    base, path = split_url(s["url"])
    # Startpfad: https://name.<domain>/ leitet z.B. auf /admin/ weiter (Pi-hole, manche NAS)
    out = f"{t}redir / {path}\n" if path else ""
    if not (s.get("insecure") or s.get("rewrite_host")):
        return out + f"{t}reverse_proxy {base}\n"
    out += f"{t}reverse_proxy {base} {{\n"
    if s.get("rewrite_host"):
        out += f"{t}\theader_up Host {{upstream_hostport}}\n"
    if s.get("insecure"):
        out += f"{t}\ttransport http {{\n{t}\t\ttls_insecure_skip_verify\n{t}\t}}\n"
    return out + f"{t}}}\n"


def render_caddyfile(cfg):
    d = cfg["domain"]
    sites = list(cfg["services"])
    lines = ["# Erzeugt von interne-https – Änderungen bitte über die Weboberfläche bzw. config.json", ""]
    if acme(cfg):
        name, _mod, _keys, conf, extra = PROVIDERS[cfg["provider"]]
        if cfg.get("acme_email"):
            lines += ["{", f"\temail {cfg['acme_email']}", "}", ""]
        lines += [f"*.{d} {{", "\ttls {", f"\t\tdns {indent_block(conf, 2)}", "\t\tresolvers 1.1.1.1 9.9.9.9"]
        lines += [f"\t\t{x}" for x in extra]
        lines += ["\t}", ""]
        if cfg.get("start_page"):
            lines += [f"\t@start host start.{d}", "\thandle @start {", "\t\troot * /srv/start", "\t\tfile_server", "\t}", ""]
        for s in sites:
            name_ = "s_" + s["subdomain"].replace("-", "_")
            lines += [f"\t@{name_} host {s['subdomain']}.{d}", f"\thandle @{name_} {{"]
            lines.append(proxy_block(s, 2).rstrip("\n"))
            lines += ["\t}", ""]
        lines += ["\t# unbekannte Subdomains abweisen", "\thandle {", "\t\tabort", "\t}", "}"]
    else:
        lines += ["{", "\tskip_install_trust", "}", ""]
        if cfg.get("start_page"):
            lines += [f"start.{d} {{", "\ttls internal", "\troot * /srv/start", "\tfile_server", "}", ""]
        for s in sites:
            lines += [f"{s['subdomain']}.{d} {{", "\ttls internal", proxy_block(s, 1).rstrip("\n"), "}", ""]
    return "\n".join(lines) + "\n"


def render_ddns(cfg, iface):
    _n, _m, _k, conf, _e = PROVIDERS[cfg["provider"]]
    return f"""# Erzeugt von interne-https: hält {ddns_record(cfg)}.{zone_of(cfg)} auf der IP von {iface}
{{
\tadmin off
\tdynamic_dns {{
\t\tprovider {indent_block(conf, 2)}
\t\tdomains {{
\t\t\t{zone_of(cfg)} {ddns_record(cfg)}
\t\t}}
\t\tip_source interface {iface}
\t\t# private Adressen ausdrücklich erlauben (Standard wären nur öffentliche)
\t\tinclude 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16
\t\tversions ipv4
\t\tcheck_interval 5m
\t\tttl 5m
\t}}
}}
"""


def render_dockerfile(cfg):
    mod = PROVIDERS[cfg["provider"]][1]
    extra = f" \\\n    --with {DDNS_MODULE}" if ddns(cfg) else ""
    return (f"# Caddy {CADDY_VERSION} mit DNS-Plugin für {cfg['provider']}, dazu dnsctl zum Löschen von Einträgen\n"
            f"FROM caddy:{CADDY_VERSION}-builder AS builder\n"
            f"RUN xcaddy build v{CADDY_VERSION} --with {mod}{extra}\n"
            f"COPY dnsctl /src/dnsctl\n"
            f"RUN cd /src/dnsctl && go build -trimpath -ldflags '-s -w' -o /usr/bin/dnsctl .\n\n"
            f"FROM caddy:{CADDY_VERSION}\n"
            f"COPY --from=builder /usr/bin/caddy /usr/bin/caddy\n"
            f"COPY --from=builder /usr/bin/dnsctl /usr/bin/dnsctl\n")


def render_corefile(cfg):
    ip, d = cfg["local_ip"], cfg["domain"]
    return ("# Erzeugt von interne-https: eigener DNS-Server für das Firmennetz\n"
            f"# *.{d} -> {ip}, alles andere -> {cfg['upstream_dns']}\n"
            f"{d} {{\n"
            f"\tbind {ip}\n"
            "\ttemplate IN A {\n"
            "\t\tanswer \"{{ .Name }} 60 IN A " + ip + "\"\n"
            "\t}\n"
            "\t# andere Typen (z.B. AAAA): leere Antwort statt Fehler\n"
            "\ttemplate IN ANY {\n"
            "\t\trcode NOERROR\n"
            "\t}\n"
            "\terrors\n"
            "}\n\n"
            ". {\n"
            f"\tbind {ip}\n"
            f"\tforward . {cfg['upstream_dns']}\n"
            "\tcache 300\n"
            "\terrors\n"
            "}\n")


def render_compose(cfg):
    img = image_name(cfg)
    build = "    build:\n      context: ./build\n" if acme(cfg) else ""
    out = f"""# Erzeugt von interne-https
name: interne-https

services:
  caddy:
{build}    image: {img}
    container_name: interne-https-caddy
    restart: unless-stopped
    env_file:
      - ./caddy.env
    ports:
      - "80:80"
      - "443:443"
    volumes:
      - ./conf:/etc/caddy:ro
      - ./data:/data
      - ./config:/config
      - ./start:/srv/start:ro
"""
    if local_dns(cfg):
        out += f"""
  dns:
    # eigener DNS-Server für *.{cfg['domain']} (lauscht auf {cfg['local_ip']}:53)
    image: coredns/coredns:{COREDNS_VERSION}
    container_name: interne-https-dns
    restart: unless-stopped
    network_mode: host
    command: ["-conf", "/etc/coredns/Corefile"]
    volumes:
      - ./coredns:/etc/coredns:ro
"""
    if ddns(cfg):
        out += f"""
  dyndns:
    # gleiches Image, nur DNS-Update; im Netz des Servers, um dessen IP zu lesen
{build}    image: {img}
    container_name: interne-https-dyndns
    restart: unless-stopped
    network_mode: host
    depends_on:
      - caddy
    command: ["caddy", "run", "--config", "/etc/caddy/Caddyfile.ddns", "--adapter", "caddyfile"]
    env_file:
      - ./caddy.env
    volumes:
      - ./conf:/etc/caddy:ro
      - ./ddns:/data
"""
    return out


def render_start_page(cfg):
    import html
    title = html.escape(cfg.get("start_title") or tr("Dienste im Firmennetz", "Services in the company network"))
    tiles = "\n".join(
        f'      <a class="tile" href="{html.escape(service_url(cfg, s))}" target="_blank" rel="noopener"><b>{html.escape(s["title"])}</b>'
        f'<small>{html.escape(s.get("description") or s["subdomain"] + "." + cfg["domain"])}</small></a>'
        for s in cfg["services"]) or tr("      <p>Noch keine Dienste eingetragen.</p>", "      <p>No services entered yet.</p>")
    return f"""<!doctype html>
<html lang="{LANG}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  :root {{ --bg:#f5f6f8; --card:#fff; --text:#1d2330; --muted:#5d6677; --line:#dde1e8; --accent:#2f6fde; }}
  @media (prefers-color-scheme: dark) {{ :root {{ --bg:#14171c; --card:#1d2128; --text:#e6e9ef; --muted:#9aa3b2; --line:#313743; --accent:#6a9af2; }} }}
  body {{ margin:0; background:var(--bg); color:var(--text); font:16px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif; }}
  main {{ max-width:900px; margin:0 auto; padding:32px 16px; }}
  h1 {{ font-size:1.6rem; margin:0 0 20px; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(220px,1fr)); gap:12px; }}
  .tile {{ display:block; background:var(--card); border:1px solid var(--line); border-radius:10px; padding:14px 16px; text-decoration:none; color:var(--text); }}
  .tile:hover {{ border-color:var(--accent); }}
  .tile b {{ display:block; color:var(--accent); font-size:1.05rem; }}
  .tile small {{ color:var(--muted); word-break:break-all; }}
</style></head>
<body><main>
  <h1>{title}</h1>
  <div class="grid">
{tiles}
  </div>
</main></body></html>
"""


def write_file(path, content, mode=0o644):
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as f:
        f.write(content)
    os.replace(path + ".tmp", path)


def generate(cfg):
    """Schreibt alle Dateien. Rückgabe: Pfad der vorherigen Caddyfile-Sicherung (oder None)."""
    for sub in ("conf", "data", "config", "start", "build", "ddns", "coredns"):
        os.makedirs(os.path.join(DATA_DIR, sub), exist_ok=True)
    os.chmod(DATA_DIR, 0o700)
    caddyfile = os.path.join(DATA_DIR, "conf", "Caddyfile")
    backup = None
    if os.path.exists(caddyfile):
        backup = caddyfile + ".vorher"
        shutil.copy2(caddyfile, backup)
    write_file(caddyfile, render_caddyfile(cfg))
    _ip, iface = default_route()
    iface = cfg.get("interface") or iface or "eth0"
    if ddns(cfg):
        write_file(os.path.join(DATA_DIR, "conf", "Caddyfile.ddns"), render_ddns(cfg, iface))
    if acme(cfg):
        write_file(os.path.join(DATA_DIR, "build", "Dockerfile"), render_dockerfile(cfg))
        dst = os.path.join(DATA_DIR, "build", "dnsctl")
        shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(DNSCTL_SRC, dst)
    if local_dns(cfg):
        write_file(os.path.join(DATA_DIR, "coredns", "Corefile"), render_corefile(cfg))
    env = "".join(f"{k}='{v}'\n" for k, v in cfg["credentials"].items())
    write_file(os.path.join(DATA_DIR, "caddy.env"), "# Zugangsdaten des DNS-Anbieters\n" + env, 0o600)
    write_file(os.path.join(DATA_DIR, "compose.yml"), render_compose(cfg))
    write_file(os.path.join(DATA_DIR, "start", "index.html"), render_start_page(cfg))
    return backup


# ============================================================== Pi-hole (v6)
class PiholeError(Exception):
    pass


def pihole_request(base, method, path, body=None, sid=None):
    import urllib.request
    import urllib.error
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE          # Pi-hole im eigenen Netz, meist selbstsigniert
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json", **({"X-FTL-SID": sid} if sid else {})})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx))
    try:
        with opener.open(req, timeout=20) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:200]
        if e.code == 404 and path == "/api/auth":
            raise PiholeError(tr(f"Unter {base} gibt es keine Pi-hole-v6-Schnittstelle (HTTP 404). Adresse prüfen – "
                              "Pi-hole v5 wird nicht unterstützt, dann die Zeile von Hand eintragen (siehe README).", f"There is no Pi-hole v6 interface at {base} (HTTP 404). Check the address. Pi-hole v5 is not supported; in that case enter the line by hand (see README).")) from None
        if e.code == 401 and path == "/api/auth":
            raise PiholeError(tr("Pi-hole hat die Anmeldung abgelehnt (falsches Passwort). Passwort bzw. App-Passwort "
                              "prüfen.", "Pi-hole rejected the sign-in (wrong password). Check the password or app password.")) from None
        if e.code == 429:
            raise PiholeError(tr("Pi-hole meldet zu viele Anmeldeversuche – kurz warten und erneut versuchen.", "Pi-hole reports too many sign-in attempts – wait a moment and try again.")) from None
        raise PiholeError(f"{method} {path}: HTTP {e.code} {detail}") from None
    except (urllib.error.URLError, OSError) as e:
        raise PiholeError(tr(f"Pi-hole unter {base} nicht erreichbar: {e}", f"Pi-hole at {base} cannot be reached: {e}")) from None


def pihole_base(url):
    """http://192.168.0.10/admin/ -> http://192.168.0.10 (Adresse so, wie sie im Browser steht, ist erlaubt)."""
    url = url.strip().rstrip("/")
    for suffix in ("/admin", "/api"):
        if url.lower().endswith(suffix):
            url = url[: -len(suffix)]
    return url


def pihole_names(cfg):
    """Alle Namen, die Pi-hole auflösen soll (Startseite + jeder Dienst)."""
    names = ([f"start.{cfg['domain']}"] if cfg.get("start_page") else [])
    names += [f"{sv['subdomain']}.{cfg['domain']}" for sv in cfg.get("services", [])]
    return names


def pihole_line(cfg, ip):
    """Eine Zeile im HOSTS-Format: "IP name1 name2 …" (Pi-hole: Lokale DNS-Einträge)."""
    names = pihole_names(cfg)
    return f"{ip} {' '.join(names)}" if names else ""


def pihole_update(cfg, log, ip=None, remove=False):
    """Setzt bzw. entfernt die Namen der Dienste in Pi-hole (dns.hosts = „Lokale DNS-Einträge“).

    Pi-hole erlaubt über die API keine Platzhalter-Einträge (misc.dnsmasq_lines ist gesperrt), daher
    steht jeder Name einzeln in einer gemeinsamen Zeile. Entfernt wird nur die Zeile, die dieses Tool
    selbst zuletzt geschrieben hat (cfg["pihole_line"]) – eigene Einträge bleiben unverändert.
    Rückgabe: True bei Erfolg; cfg["pihole_line"] enthält danach die aktuelle Zeile."""
    base = pihole_base(cfg["pihole_url"])
    own = cfg.get("pihole_line") or ""
    line = "" if remove else pihole_line(cfg, ip)
    try:
        auth = pihole_request(base, "POST", "/api/auth", {"password": cfg["pihole_password"]})
        session = auth.get("session") or {}
        if not session.get("valid"):
            detail = session.get("message") or (auth.get("error") or {}).get("message") or ""
            raise PiholeError(tr("Pi-hole hat die Anmeldung abgelehnt", "Pi-hole rejected the sign-in") + (f" ({detail})" if detail else "")
                              + tr(". Passwort bzw. App-Passwort prüfen – bei eingeschalteter Zwei-Faktor-Anmeldung "
                              "ein App-Passwort verwenden.", ". Check the password or app password – if two-factor sign-in is switched on, use an app password."))
        sid = session.get("sid")   # None, wenn im Pi-hole kein Passwort gesetzt ist
        try:
            current = (pihole_request(base, "GET", "/api/config/dns/hosts", sid=sid)
                       .get("config", {}).get("dns", {}).get("hosts", []))
            wanted = [x for x in current if x not in (own, line) or not x]
            if line:
                wanted.append(line)
            if wanted == current:
                log(tr("Pi-hole: Einträge sind aktuell.", "Pi-hole: entries are up to date.") if line else tr("Pi-hole: kein eigener Eintrag vorhanden.", "Pi-hole: no entry of our own present."))
            else:
                pihole_request(base, "PATCH", "/api/config", {"config": {"dns": {"hosts": wanted}}}, sid=sid)
                if line:
                    log(tr(f"Pi-hole: {len(pihole_names(cfg))} Name(n) auf {ip} gesetzt (Lokale DNS-Einträge).", f"Pi-hole: {len(pihole_names(cfg))} name(s) set to {ip} (Local DNS Records)."))
                else:
                    log(tr("Pi-hole: eigene Einträge entfernt.", "Pi-hole: our own entries removed."))
            cfg["pihole_line"] = line
            return True
        finally:
            if sid:
                try:
                    pihole_request(base, "DELETE", "/api/auth", sid=sid)
                except PiholeError:
                    pass
    except PiholeError as e:
        log(tr(f"WARNUNG: {e}", f"WARNING: {e}"))
        return False


SYNC_UNIT = "/etc/systemd/system/interne-https-sync"


def manage_sync_timer(enable, log):
    """Systemd-Timer, der die Pi-hole-Zeile alle 5 Minuten an die aktuelle IP anpasst."""
    if not shutil.which("systemctl"):
        return
    if enable:
        write_file(SYNC_UNIT + ".service",
                   "[Unit]\nDescription=interne-https: Pi-hole-Eintrag an die IP anpassen\nAfter=network-online.target\n\n"
                   "[Service]\nType=oneshot\n"
                   f"Environment=INTERNE_HTTPS_DIR={DATA_DIR}\n"
                   f"ExecStart=/usr/bin/python3 {os.path.join(HERE, 'web.py')} sync\n")
        write_file(SYNC_UNIT + ".timer",
                   "[Unit]\nDescription=interne-https: Pi-hole-Eintrag alle 5 Minuten prüfen\n\n"
                   "[Timer]\nOnBootSec=2min\nOnUnitActiveSec=5min\n\n[Install]\nWantedBy=timers.target\n")
        subprocess.run(["systemctl", "daemon-reload"], capture_output=True)
        subprocess.run(["systemctl", "enable", "--now", "interne-https-sync.timer"], capture_output=True)
        log(tr("Pi-hole-Abgleich alle 5 Minuten eingerichtet (interne-https-sync.timer).", "Pi-hole sync every 5 minutes set up (interne-https-sync.timer)."))
    elif os.path.exists(SYNC_UNIT + ".timer"):
        subprocess.run(["systemctl", "disable", "--now", "interne-https-sync.timer"], capture_output=True)
        for ext in (".timer", ".service"):
            try:
                os.unlink(SYNC_UNIT + ext)
            except FileNotFoundError:
                pass
        subprocess.run(["systemctl", "daemon-reload"], capture_output=True)


# ============================================================ Netzwerk-Übersicht
# Port -> (bevorzugtes Protokoll, typischer Dienst)
SCAN_PORTS = {
    80: ("http", ""), 443: ("https", ""), 8080: ("http", ""), 8443: ("https", ""),
    8006: ("https", "Proxmox"), 8007: ("https", "Proxmox Backup"), 8096: ("http", "Jellyfin"),
    8920: ("https", "Jellyfin"), 32400: ("http", "Plex"), 5000: ("http", "Synology"), 5001: ("https", "Synology"),
    8123: ("http", "Home Assistant"), 9443: ("https", "Portainer"), 9000: ("http", ""), 3000: ("http", ""),
    8000: ("http", ""), 8081: ("http", ""), 8090: ("http", ""), 2283: ("http", "Immich"), 8082: ("http", ""),
    8989: ("http", "Sonarr"), 7878: ("http", "Radarr"), 9091: ("http", "Transmission"), 8384: ("http", "Syncthing"),
    3001: ("http", "Uptime Kuma"), 81: ("http", ""), 8888: ("http", ""), 10000: ("https", "Webmin"),
}


# Typische Unterpfade, falls "/" keine Seite liefert
START_PATHS = ("/admin/",)


# Zusätzliche Ports nur zum Erkennen, ob ein Gerät da ist (SSH, Windows/NAS, Drucker, DNS, Apple)
ALIVE_PORTS = (22, 53, 139, 445, 515, 631, 9100, 62078, 7000)


def _port_open(ip, port, timeout=0.4, alive=None):
    """True, wenn der Port offen ist. Lehnt das Gerät ab, ist es trotzdem da -> in `alive` vermerken."""
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            if alive is not None:
                alive.add(ip)
            return True
    except ConnectionRefusedError:
        if alive is not None:
            alive.add(ip)
        return False
    except OSError:
        return False


def _neighbours():
    """IP -> MAC aus der Nachbartabelle des Kernels (Geräte, die während der Suche geantwortet haben)."""
    out = {}
    try:
        lines = subprocess.run(["ip", "-4", "neigh", "show"], capture_output=True, text=True, timeout=5).stdout.splitlines()
    except (OSError, subprocess.TimeoutExpired):
        return out
    for line in lines:
        parts = line.split()
        if "lladdr" in parts and parts[-1] not in ("FAILED", "INCOMPLETE"):
            out[parts[0]] = parts[parts.index("lladdr") + 1].lower()
    return out


def _mac_random(mac):
    """Zufällige („private“) MAC, wie sie Handys und Laptops im WLAN verwenden."""
    try:
        return bool(int(mac.split(":")[0], 16) & 0x02)
    except (ValueError, IndexError):
        return False


DEVICES_FILE = os.path.join(DATA_DIR, "devices.json")


def load_devices():
    try:
        with open(DEVICES_FILE) as f:
            d = json.load(f)
        if isinstance(d, dict):
            return {"scanned_at": d.get("scanned_at", ""), "cidr": d.get("cidr", ""),
                    "devices": d.get("devices") or [], "labels": d.get("labels") or {}}
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    return {"scanned_at": "", "cidr": "", "devices": [], "labels": {}}


def save_devices(d):
    os.makedirs(DATA_DIR, mode=0o700, exist_ok=True)
    tmp = DEVICES_FILE + ".tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(d, f, indent=2, ensure_ascii=False)
    os.replace(tmp, DEVICES_FILE)


def set_device_label(ip, label):
    ipaddress.ip_address(ip)            # ValueError bei Unsinn
    label = re.sub(r"\s+", " ", str(label)).strip()[:60]
    d = load_devices()
    if label:
        d["labels"][ip] = label
    else:
        d["labels"].pop(ip, None)
    save_devices(d)
    return d


def _page_info(url):
    """Status, Titel und Weiterleitung einer Seite (Zertifikat wird nicht geprüft)."""
    import urllib.request
    import urllib.error
    import html as htmllib

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    # ProxyHandler({}): Geräte im eigenen Netz nie über einen evtl. gesetzten Proxy ansprechen
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect,
                                         urllib.request.HTTPSHandler(context=ctx))

    def fetch(u):
        try:
            r = opener.open(urllib.request.Request(u, headers={"User-Agent": "interne-https"}), timeout=3)
            return r.read(65536), r.status, ""
        except urllib.error.HTTPError as e:   # auch 3xx landen hier (keine automatische Weiterleitung)
            return (e.read(65536) if e.fp else b""), e.code, e.headers.get("Location", "")
    try:
        body, status, loc = fetch(url)
    except Exception:  # noqa: BLE001 – kein Webserver bzw. falsches Protokoll
        return None
    if 300 <= status < 400 and loc:
        # einmal folgen, um den Seitentitel zu bekommen (nur auf demselben Gerät)
        from urllib.parse import urljoin
        target = urljoin(url + "/", loc)
        if urlparse(target).hostname == urlparse(url).hostname:
            try:
                body = fetch(target)[0]
            except Exception:  # noqa: BLE001
                pass
    m = re.search(rb"<title[^>]*>(.*?)</title>", body, re.I | re.S)
    title = htmllib.unescape(m.group(1).decode("utf-8", "replace")).strip()[:80] if m else ""
    return {"status": status, "title": re.sub(r"\s+", " ", title), "location": loc}


def scan_network(cidr):
    """Sucht im Netz nach Geräten mit Weboberfläche. Rückgabe: Liste von Funden."""
    from concurrent.futures import ThreadPoolExecutor
    try:
        net = ipaddress.ip_network(cidr, strict=False)
    except ValueError:
        raise ValueError(tr("Netz wie 192.168.0.0/24 angeben.", "Enter a network such as 192.168.0.0/24.")) from None
    if net.version != 4 or net.num_addresses > 1024 or not net.is_private:
        raise ValueError(tr("Bitte ein privates IPv4-Netz mit höchstens 1024 Adressen, z.B. 192.168.0.0/24.", "Please enter a private IPv4 network with at most 1024 addresses, e.g. 192.168.0.0/24."))
    hosts = [str(h) for h in net.hosts()]
    alive = set()
    with ThreadPoolExecutor(max_workers=256) as ex:
        checks = [(ip, port) for ip in hosts for port in SCAN_PORTS]
        open_ = [c for c, ok in zip(checks, ex.map(lambda c: _port_open(*c, alive=alive), checks)) if ok]
        # nur zum Erkennen weiterer Geräte (Ergebnis "offen" wird hier nicht gebraucht)
        list(ex.map(lambda c: _port_open(*c, alive=alive), [(ip, p) for ip in hosts if ip not in alive for p in ALIVE_PORTS]))

    def probe(c):
        ip, port = c
        proto, known = SCAN_PORTS[port]
        for scheme in (proto, "https" if proto == "http" else "http"):
            url = f"{scheme}://{ip}" + ("" if (scheme, port) in (("http", 80), ("https", 443)) else f":{port}")
            info = _page_info(url)
            if info:
                if info["status"] >= 400 or not info["title"]:
                    # z.B. Pi-hole: "/" liefert ohne passenden Namen nur 404, die Oberfläche liegt unter /admin/
                    for path in START_PATHS:
                        alt = _page_info(url + path)
                        if alt and alt["status"] < 400 and alt["title"]:
                            return {"ip": ip, "port": port, "url": url + path, "known": known, **alt}
                return {"ip": ip, "port": port, "url": url, "known": known, **info}
        return None

    def name_of(ip):
        try:
            return socket.gethostbyaddr(ip)[0]
        except OSError:
            return ""
    macs = {ip: mac for ip, mac in _neighbours().items() if ipaddress.ip_address(ip) in net}
    own, gateway = default_route()[0], default_gateway()
    present = sorted(alive | set(macs) | ({own} if own and ipaddress.ip_address(own) in net else set()),
                     key=lambda ip: tuple(int(x) for x in ip.split(".")))
    with ThreadPoolExecutor(max_workers=64) as ex:
        found = [f for f in ex.map(probe, open_) if f]
        names = dict(zip(present, ex.map(name_of, present)))
    for f in found:
        f["hostname"] = names.get(f["ip"], "")
        f["self"] = f["ip"] == own
        short = f["hostname"].split(".")[0] if f["hostname"] else ""
        f["suggest"] = f["known"] or (f["title"] if 0 < len(f["title"]) <= 30 else "") or short or tr(f"Gerät {f['ip']}", f"Device {f['ip']}")
    found.sort(key=lambda f: (tuple(int(x) for x in f["ip"].split(".")), f["port"]))

    # Geräteliste speichern (für die Tabelle „Geräte“); eigene Bezeichnungen bleiben erhalten
    devices = []
    for ip in present:
        mac = macs.get(ip, "")
        devices.append({"ip": ip, "hostname": names.get(ip, ""), "mac": mac, "mac_random": _mac_random(mac),
                        "self": ip == own, "gateway": ip == gateway,
                        "web": [{"url": f["url"], "title": f["title"], "known": f["known"], "suggest": f["suggest"]}
                                for f in found if f["ip"] == ip]})
    d = load_devices()
    d.update({"scanned_at": time.strftime("%Y-%m-%d %H:%M"), "cidr": str(net), "devices": devices})
    save_devices(d)
    return found


# ======================================================= Dienste aus dem Docker-Stack
# Höchstes bekanntes Format von dienste.json (Docker-Stack)
STACK_FORMAT = 1


def fetch_stack_services(address):
    """Liest http://<address>/dienste.json eines Docker-Stacks (Hilfeseiten-Port, Standard 8082)."""
    import urllib.request
    address = address.strip().removeprefix("http://").removeprefix("https://").rstrip("/")
    if not re.match(r"^[A-Za-z0-9.\-]+(:\d{1,5})?$", address):
        raise ValueError(tr("Adresse wie 192.168.0.30 oder 192.168.0.30:8082 angeben.", "Enter an address such as 192.168.0.30 or 192.168.0.30:8082."))
    if ":" not in address:
        address += ":8082"
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://{address}/dienste.json", timeout=10) as r:
            data = json.loads(r.read(200_000))
    except Exception as e:  # noqa: BLE001
        raise ValueError(tr(f"Liste unter http://{address}/dienste.json nicht abrufbar ({e}). Läuft der Stack mit "
                         "Hilfeseite und ohne eigene Domain?", f"The list at http://{address}/dienste.json cannot be loaded ({e}). Is the stack running with the help page and without a domain of its own?")) from None
    if not isinstance(data, dict) or not isinstance(data.get("services"), list):
        raise ValueError(tr(f"http://{address}/dienste.json ist keine Dienste-Liste eines Docker-Stacks.", f"http://{address}/dienste.json is not a list of services from a Docker stack."))
    # Schnittstelle siehe STACK-SCHNITTSTELLE.md: neuere Formate ergänzen nur Felder,
    # unbekannte Felder werden ignoriert.
    fmt = data.get("format", 1)
    note = ""
    if isinstance(fmt, int) and fmt > STACK_FORMAT:
        note = tr("Der Stack ist neuer als dieses Tool – bitte Interne HTTPS aktualisieren: sudo interne-https update", "The stack is newer than this tool – please update Internal HTTPS: sudo interne-https update")
    out = []
    for sv in data["services"][:100]:
        if isinstance(sv, dict) and sv.get("title") and RE_URL.match(str(sv.get("url", ""))):
            out.append({k: sv.get(k) for k in ("title", "url", "subdomain", "insecure", "rewrite_host", "description")})
    return {"services": out, "proxy_domain": data.get("proxy_domain", ""), "host": data.get("host", ""), "note": note}


# ================================================ Öffentlichen Eintrag löschen
def delete_public_record(cfg, log, image=None):
    """Löscht den A-Eintrag *.<domain> beim Anbieter (über dnsctl im Caddy-Image)."""
    if not acme(cfg):
        return True
    image = image or image_name(cfg)
    zone, name = zone_of(cfg), ddns_record(cfg)
    log(tr(f"Öffentlichen DNS-Eintrag {name}.{zone} beim Anbieter löschen ...", f"Deleting the public DNS record {name}.{zone} at the provider ..."))
    # Zugangsdaten über eine nur für root lesbare Datei, nicht über die Kommandozeile
    fd, env_path = tempfile.mkstemp(prefix=".dnsctl-", dir=DATA_DIR)
    with os.fdopen(fd, "w") as f:
        f.write(f"DNS_PROVIDER={cfg['provider']}\nINTERNE_HTTPS_LANG={LANG}\n")
        f.writelines(f"{k}={v}\n" for k, v in cfg["credentials"].items())
    cmd = ["docker", "run", "--rm", "--env-file", env_path, "--entrypoint", "dnsctl", image, "delete", zone, name]
    log(f"$ {' '.join(cmd)}")
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True)
    finally:
        os.unlink(env_path)
    for line in (proc.stdout + proc.stderr).splitlines():
        log(line)
    if proc.returncode != 0:
        log(tr(f"WARNUNG: Eintrag konnte nicht gelöscht werden – bitte beim Anbieter von Hand löschen ({name}.{zone}).", f"WARNING: the record could not be deleted – please delete it by hand at the provider ({name}.{zone})."))
        return False
    return True


# ================================================================ Anwenden
def run(cmd, log):
    log(f"$ {' '.join(cmd)}")
    proc = subprocess.Popen(cmd, cwd=DATA_DIR, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    for line in proc.stdout:
        log(line.rstrip("\n"))
    return proc.wait()


def apply(cfg, log=print, old=None):
    """Erzeugt die Dateien, baut/startet die Container und lädt Caddy neu. True bei Erfolg.
    old: vorherige Konfiguration – war dort das automatische DNS-Update aktiv und ist es jetzt
    nicht mehr (oder hat sich die Domain geändert), wird der alte öffentliche Eintrag gelöscht."""
    if not shutil.which("docker"):
        log(tr("FEHLER: Docker ist nicht installiert.", "ERROR: Docker is not installed."))
        return False
    log(tr("Dateien erzeugen ...", "Creating files ..."))
    backup = generate(cfg)
    compose = ["docker", "compose", "-f", os.path.join(DATA_DIR, "compose.yml")]
    if acme(cfg):
        log(tr("Caddy mit DNS-Plugin bauen (beim ersten Mal 3-10 Minuten; der Schritt 'go build' zeigt lange keine Ausgabe) ...", "Building Caddy with the DNS plugin (3-10 minutes the first time; the 'go build' step shows no output for a long time) ..."))
    if run(compose + ["up", "-d", "--build", "--remove-orphans"], log) != 0:
        log(tr("FEHLER: Container konnten nicht gestartet werden.", "ERROR: the containers could not be started."))
        return False
    log(tr("Konfiguration prüfen und neu laden ...", "Checking and reloading the configuration ..."))
    for _ in range(10):
        rc = run(compose + ["exec", "-T", "caddy", "caddy", "reload", "--config", "/etc/caddy/Caddyfile",
                            "--adapter", "caddyfile"], log)
        if rc == 0:
            break
        time.sleep(2)
    if rc != 0:
        log(tr("FEHLER: Caddy hat die neue Konfiguration abgelehnt.", "ERROR: Caddy rejected the new configuration."))
        if backup:
            shutil.copy2(backup, os.path.join(DATA_DIR, "conf", "Caddyfile"))
            run(compose + ["exec", "-T", "caddy", "caddy", "reload", "--config", "/etc/caddy/Caddyfile",
                           "--adapter", "caddyfile"], log)
            log(tr("Die vorherige Konfiguration wurde wiederhergestellt.", "The previous configuration has been restored."))
        return False
    if ddns(cfg):
        run(["docker", "restart", "interne-https-dyndns"], log)
    if local_dns(cfg):
        run(["docker", "restart", "interne-https-dns"], log)

    # Öffentlichen Eintrag aufräumen (erst jetzt: der DNS-Update-Dienst ist gestoppt)
    record = lambda c: (c["provider"], zone_of(c), ddns_record(c))  # noqa: E731
    done = set()
    if old and acme(old) and ddns(old):
        if record(old) != record(cfg) or not ddns(cfg):
            # Image mit dnsctl: das neue, falls mit DNS-Anbieter gebaut, sonst das alte
            delete_public_record(old, log, image_name(cfg) if acme(cfg) else image_name(old))
            done.add(record(old))
    if (local_dns(cfg) or pihole_mode(cfg)) and acme(cfg) and record(cfg) not in done:
        # nur internes DNS gewünscht: einen evtl. vorhandenen öffentlichen Eintrag entfernen
        delete_public_record(cfg, log)

    # Pi-hole: alte Zeile entfernen (anderer Pi-hole/Domain oder Modus gewechselt), neue setzen
    if old and pihole_mode(old) and (not pihole_mode(cfg) or old["pihole_url"] != cfg["pihole_url"]):
        pihole_update(old, log, remove=True)
        cfg["pihole_line"] = "" if old["pihole_url"] != cfg["pihole_url"] else old.get("pihole_line", "")
    if pihole_mode(cfg):
        ip = current_ip(cfg)
        if not ip:
            log(tr("WARNUNG: IP dieses Servers nicht ermittelt – Pi-hole-Eintrag nicht gesetzt.", "WARNING: the IP of this server could not be determined – Pi-hole entry not set."))
        elif not pihole_update(cfg, log, ip):
            log(tr("Der Pi-hole-Eintrag konnte nicht gesetzt werden – siehe Warnung oben.", "The Pi-hole entry could not be set – see the warning above."))
    elif old and pihole_mode(old):
        cfg["pihole_line"] = ""
    save_config(cfg)   # u.a. die zuletzt geschriebene Pi-hole-Zeile merken
    manage_sync_timer(pihole_mode(cfg), log)
    run(compose + ["ps"], log)
    log(tr("Fertig.", "Done."))
    return True


# ================================================================ Update (git)
REPO_DIR = os.path.dirname(HERE)


def git(*args, timeout=60):
    """git im Programmverzeichnis; ohne Rückfragen, auch wenn das Verzeichnis einem anderen Benutzer gehört."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    return subprocess.run(["git", "-c", f"safe.directory={REPO_DIR}", "-C", REPO_DIR, *args],
                          capture_output=True, text=True, timeout=timeout, env=env)


def version_info():
    """Installierte Version (lokal, ohne Netz)."""
    if not shutil.which("git") or not os.path.isdir(os.path.join(REPO_DIR, ".git")):
        return {"git": False}
    r = git("log", "-1", "--format=%h|%cs|%s")
    if r.returncode != 0:
        return {"git": False}
    commit, date, subject = (r.stdout.strip().split("|", 2) + ["", ""])[:3]
    branch = git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip() or "main"
    changed = git("status", "--porcelain", "--untracked-files=no").stdout.strip()
    return {"git": True, "commit": commit, "date": date, "subject": subject, "branch": branch, "local_changes": bool(changed)}


def check_update():
    """Holt den Stand von GitHub und listet neue Änderungen (ohne etwas zu ändern)."""
    v = version_info()
    if not v["git"]:
        raise ValueError(tr("Dieses Verzeichnis ist keine git-Installation – bitte wie in der Anleitung neu installieren.", "This folder is not a git installation – please reinstall as described in the instructions."))
    try:
        r = git("fetch", "--quiet", "origin", v["branch"])
    except subprocess.TimeoutExpired:
        raise ValueError(tr("GitHub antwortet nicht (Zeitüberschreitung).", "GitHub does not respond (timeout).")) from None
    if r.returncode != 0:
        raise ValueError(tr("GitHub nicht erreichbar: ", "GitHub cannot be reached: ") + (r.stderr.strip().splitlines() or [tr("unbekannter Fehler", "unknown error")])[-1])
    log = git("log", "--format=%h|%cs|%s", "HEAD..FETCH_HEAD").stdout.strip().splitlines()
    changes = [dict(zip(("commit", "date", "subject"), (x.split("|", 2) + ["", ""])[:3])) for x in log]
    return {**v, "available": len(changes), "changes": changes[:30]}


def do_update():
    """Aktualisiert auf den Stand von GitHub (nur vorwärts, lokale Änderungen bleiben unangetastet)."""
    info = check_update()
    if not info["available"]:
        return info, tr("Bereits aktuell.", "Already up to date.")
    if info["local_changes"]:
        raise ValueError(tr("Im Programmverzeichnis wurden Dateien von Hand geändert – Update abgebrochen. "
                         f"Im Terminal prüfen: git -C {REPO_DIR} status", f"Files in the program folder were changed by hand – update cancelled. Check in the terminal: git -C {REPO_DIR} status"))
    r = git("merge", "--ff-only", "FETCH_HEAD")
    if r.returncode != 0:
        raise ValueError(tr("Update nicht möglich: ", "Update not possible: ") + (r.stderr.strip().splitlines() or [tr("unbekannter Fehler", "unknown error")])[-1])
    return {**version_info(), "available": 0, "changes": []}, tr(f"Aktualisiert ({info['available']} Änderung(en)).", f"Updated ({info['available']} change(s)).")


# =================================================================== Web
class State:
    lock = threading.Lock()
    status = "idle"
    lines = []
    token = ""
    restart = False


LAST = time.time()
SHUTDOWN = threading.Event()


def public_settings():
    cfg = load_config()
    ip, iface = default_route()
    return {
        "config": {**{k: v for k, v in cfg.items() if k not in ("credentials", "pihole_password")},
                   "pihole_password_saved": bool(cfg.get("pihole_password")),
                   "credentials_saved": sorted(k for k, v in (cfg.get("credentials") or {}).items() if v)},
        "providers": [{"id": k, "title": tr(*v[0]) if isinstance(v[0], tuple) else v[0], "keys": v[2]} for k, v in PROVIDERS.items()],
        "server_ip": ip,
        "gateway": default_gateway(),
        "subnet": local_subnet(),
        "interface": iface,
        "ip_dynamic": ip_is_dynamic(ip) if ip else False,
        "installed": os.path.exists(CONFIG_FILE),
        "root_cert": os.path.exists(root_cert_path()),
        "status": State.status,
        "version": version_info(),
        "devices": load_devices(),
    }


def root_cert_path():
    return os.path.join(DATA_DIR, "data", "caddy", "pki", "authorities", "local", "root.crt")


def apply_in_background(cfg):
    def log(line):
        with State.lock:
            State.lines.append(line)
    with State.lock:
        State.status, State.lines = "running", []
    ok = False
    try:
        old = load_config() if os.path.exists(CONFIG_FILE) else None
        save_config(cfg)
        ok = apply(cfg, log, old)
    except Exception as exc:  # noqa: BLE001 – Fehler im Browser anzeigen statt abzustürzen
        log(tr(f"FEHLER: {exc}", f"ERROR: {exc}"))
    with State.lock:
        State.status = "success" if ok else "failed"


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "interne-https"
    sys_version = ""

    def log_message(self, fmt, *args):
        pass

    def send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        for k, v in {"Content-Type": ctype, "Content-Length": str(len(data)), "Cache-Control": "no-store",
                     "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                     "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                                "script-src 'self' 'unsafe-inline'; frame-ancestors 'none'",
                     **(extra or {})}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def authorized(self):
        c = cookies.SimpleCookie(self.headers.get("Cookie", ""))
        value = c["ih_token"].value if "ih_token" in c else ""
        return hmac.compare_digest(value.encode(), State.token.encode())

    def deny(self):
        time.sleep(1)
        self.send(403, tr("<!doctype html><meta charset=utf-8><p style='font-family:system-ui;margin:3rem'>"
                       "Kein Zugriff – bitte den Link mit <code>?token=…</code> aus dem Terminal öffnen.</p>", "<!doctype html><meta charset=utf-8><p style='font-family:system-ui;margin:3rem'>No access – please open the link with <code>?token=…</code> from the terminal.</p>"),
                  "text/html; charset=utf-8")

    def do_GET(self):
        global LAST, LANG, LANG_CHOSEN
        LAST = time.time()
        url = urlparse(self.path)
        if url.path == "/":
            token = parse_qs(url.query).get("token", [""])[0]
            if token:
                if hmac.compare_digest(token.encode(), State.token.encode()):
                    return self.send(303, "", extra={
                        "Location": "/", "Set-Cookie": f"ih_token={State.token}; Path=/; Secure; HttpOnly; SameSite=Strict"})
                return self.deny()
            if not self.authorized():
                return self.deny()
            wanted = parse_qs(url.query).get("lang", [""])[0]
            if wanted in ("de", "en"):
                LANG_CHOSEN = LANG = wanted
                if os.path.exists(CONFIG_FILE) and State.status != "running":
                    save_config({**load_config(), "language": wanted})
                return self.send(303, "", extra={"Location": "/"})
            LANG = choose_language(self.headers.get("Accept-Language"))
            return self.send(200, page_html(), "text/html; charset=utf-8")
        if not self.authorized():
            return self.deny()
        if url.path == "/api/info":
            return self.send(200, public_settings())
        if url.path == "/api/progress":
            start = int(parse_qs(url.query).get("from", ["0"])[0] or 0)
            with State.lock:
                return self.send(200, {"status": State.status, "lines": State.lines[start:], "next": len(State.lines)})
        if url.path == "/root.crt" and os.path.exists(root_cert_path()):
            with open(root_cert_path(), "rb") as f:
                return self.send(200, f.read(), "application/x-x509-ca-cert",
                                 {"Content-Disposition": 'attachment; filename="interne-https-root.crt"'})
        self.send(404, {"error": tr("nicht gefunden", "not found")})

    def do_POST(self):
        global LAST
        LAST = time.time()
        origin = self.headers.get("Origin")
        if not self.authorized() or (origin and urlparse(origin).netloc != self.headers.get("Host", "")):
            return self.deny()
        path = urlparse(self.path).path
        if path == "/api/shutdown":
            self.send(200, {"ok": True})
            SHUTDOWN.set()
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length > 200_000:
                raise ValueError
            data = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return self.send(400, {"error": tr("Ungültige Anfrage", "Invalid request")})
        if path == "/api/scan":
            try:
                cidr = str(data.get("cidr", "")).strip()
                started = time.time()
                found = scan_network(cidr)
                return self.send(200, {"ok": True, "found": found, "seconds": round(time.time() - started),
                                       "devices": load_devices()})
            except ValueError as e:
                return self.send(200, {"ok": False, "error": str(e)})
        if path == "/api/device-label":
            try:
                return self.send(200, {"ok": True, "devices": set_device_label(str(data.get("ip", "")), data.get("label", ""))})
            except ValueError:
                return self.send(200, {"ok": False, "error": tr("Ungültige IP-Adresse.", "Invalid IP address.")})
        if path == "/api/import-stack":
            try:
                return self.send(200, {"ok": True, **fetch_stack_services(str(data.get("address", "")))})
            except ValueError as e:
                return self.send(200, {"ok": False, "error": str(e)})
        if path == "/api/update-check":
            try:
                return self.send(200, {"ok": True, **check_update()})
            except ValueError as e:
                return self.send(200, {"ok": False, "error": str(e)})
        if path == "/api/update":
            with State.lock:
                if State.status == "running":
                    return self.send(200, {"ok": False, "error": tr("Es wird gerade angewendet – bitte danach aktualisieren.", "Settings are being applied – please update afterwards.")})
            try:
                info, msg = do_update()
            except ValueError as e:
                return self.send(200, {"ok": False, "error": str(e)})
            restart = msg.startswith(tr("Aktualisiert", "Updated"))
            self.send(200, {"ok": True, "message": msg, "restart": restart, **info})
            if restart:
                # Verwaltung mit dem neuen Programmstand neu starten (gleicher Port, gleicher Zugang)
                State.restart = True
                SHUTDOWN.set()
            return
        if path == "/api/apply":
            with State.lock:
                if State.status == "running":
                    return self.send(409, {"error": tr("Läuft bereits", "Already running")})
            errors, cfg = validate(data, load_config())
            if errors:
                return self.send(200, {"ok": False, "errors": errors})
            threading.Thread(target=apply_in_background, args=(cfg,), daemon=True).start()
            return self.send(200, {"ok": True})
        self.send(404, {"error": tr("nicht gefunden", "not found")})


def serve(port):
    # Nach einem Update übernimmt der neue Prozess den Zugang, der Browser bleibt angemeldet
    State.token = os.environ.pop("INTERNE_HTTPS_TOKEN", "") or secrets.token_urlsafe(24)
    restarted = os.environ.pop("INTERNE_HTTPS_RESTARTED", "") == "1"
    ip, _ = default_route()
    # Selbstsigniertes Zertifikat der Verwaltung. Nach einem Update übernimmt der neue Prozess
    # dasselbe Zertifikat – sonst blockiert der Browser die Seite, bis die Warnung erneut bestätigt ist.
    tmp = os.environ.pop("INTERNE_HTTPS_TLS", "")
    cert, key = os.path.join(tmp, "c.pem"), os.path.join(tmp, "k.pem")
    if not (tmp and os.path.isfile(cert) and os.path.isfile(key)):
        tmp = tempfile.mkdtemp(prefix="ih-")
        cert, key = os.path.join(tmp, "c.pem"), os.path.join(tmp, "k.pem")
    try:
        if not os.path.isfile(cert):
            san = "subjectAltName=DNS:localhost,IP:127.0.0.1" + (f",IP:{ip}" if ip else "")
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj",
                            "/CN=interne-https", "-addext", san, "-keyout", key, "-out", cert],
                           check=True, capture_output=True)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(cert, key)
        server = http.server.ThreadingHTTPServer(("0.0.0.0", port), Handler)
        server.daemon_threads = True
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise

    if restarted:
        print(tr("Verwaltung nach dem Update neu gestartet – der Link von vorhin gilt weiter.", "Management restarted after the update – the previous link is still valid."), flush=True)
    print("\n" + "=" * 74)
    print(tr(" INTERNE HTTPS – Verwaltung im Browser öffnen:\n", " INTERNAL HTTPS – open the management page in the browser:\n"))
    print(tr(f"   https://{ip or '<IP-dieses-Servers>'}:{port}/?token={State.token}\n", f"   https://{ip or '<IP-of-this-server>'}:{port}/?token={State.token}\n"))
    print(tr(" Zertifikatswarnung des Browsers bestätigen (nur diese Verwaltungsseite).", " Accept the browser's certificate warning (only for this management page)."))
    print(tr(" Beenden: im Browser auf 'Beenden' oder hier Strg+C.", " To quit: 'Quit' in the browser or Ctrl+C here."))
    print("=" * 74, flush=True)

    def watchdog():
        while not SHUTDOWN.wait(10):
            if time.time() - LAST > 3600 and State.status != "running":
                print(tr("60 Minuten keine Aktivität – Verwaltung wird beendet.", "60 minutes without activity – management is closing."), flush=True)
                break
        time.sleep(1)
        server.shutdown()

    threading.Thread(target=watchdog, daemon=True).start()
    # Terminal geschlossen oder "kill": sauber beenden (Zertifikat aufräumen)
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: SHUTDOWN.set())
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    server.server_close()
    if State.restart:
        env = {**os.environ, "INTERNE_HTTPS_TOKEN": State.token, "INTERNE_HTTPS_RESTARTED": "1", "INTERNE_HTTPS_TLS": tmp,
               "INTERNE_HTTPS_LANG": LANG}
        os.execve(sys.executable, [sys.executable, os.path.join(HERE, "web.py"), "serve", "--port", str(port)], env)
    shutil.rmtree(tmp, ignore_errors=True)
    print(tr("Verwaltung beendet.", "Management closed."), flush=True)
    return 0


def main():
    global LANG
    LANG = choose_language(os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG"))
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=8899)
    sub.add_parser("apply")
    sub.add_parser("status")
    sub.add_parser("sync", help=tr("Pi-hole-Eintrag an die aktuelle IP anpassen (für den Timer)", "adjust the Pi-hole entry to the current IP (for the timer)"))
    u = sub.add_parser("uninstall")
    u.add_argument("--purge", action="store_true", help=tr("auch /opt/interne-https (Konfiguration, Zertifikate) löschen", "also delete /opt/interne-https (configuration, certificates)"))
    args = p.parse_args()
    if args.cmd == "serve":
        return serve(args.port)
    if args.cmd == "apply":
        if not os.path.exists(CONFIG_FILE):
            print(tr(f"Keine Konfiguration gefunden ({CONFIG_FILE}). Bitte zuerst über die Weboberfläche einrichten.", f"No configuration found ({CONFIG_FILE}). Please set it up in the web interface first."))
            return 1
        current = load_config()
        errors, cfg = validate({**current, "dns_mode": dns_mode(current)}, current)
        if errors:
            print(tr("Fehler in config.json:", "Errors in config.json:"))
            for k, v in errors.items():
                print(f"  {k}: {v}")
            return 1
        save_config(cfg)
        return 0 if apply(cfg, old=current) else 1
    if args.cmd == "sync":
        cfg = load_config()
        if os.path.exists(CONFIG_FILE) and pihole_mode(cfg):
            ip = current_ip(cfg)
            ok = bool(ip) and pihole_update(cfg, print, ip)
            if ok:
                save_config(cfg)
            return 0 if ok else 1
        return 0
    if args.cmd == "uninstall":
        cfg = load_config() if os.path.exists(CONFIG_FILE) else None
        if cfg and pihole_mode(cfg):
            manage_sync_timer(False, print)
            if pihole_update(cfg, print, remove=True):
                save_config(cfg)
        compose_file = os.path.join(DATA_DIR, "compose.yml")
        if cfg and acme(cfg) and dns_mode(cfg) in ("auto", "local", "pihole"):
            # zuerst den DNS-Update-Dienst stoppen, sonst legt er den Eintrag gleich wieder an
            subprocess.call(["docker", "rm", "-f", "interne-https-dyndns"], stderr=subprocess.DEVNULL)
            delete_public_record(cfg, print)
        if os.path.exists(compose_file):
            subprocess.call(["docker", "compose", "-f", compose_file, "down", "--remove-orphans"])
        if args.purge:
            shutil.rmtree(DATA_DIR, ignore_errors=True)
            print(tr(f"{DATA_DIR} gelöscht.", f"{DATA_DIR} deleted."))
        else:
            print(tr(f"Container entfernt. Konfiguration und Zertifikate liegen weiter in {DATA_DIR} "
                  "(endgültig löschen: uninstall --purge).", f"Containers removed. The configuration and certificates are still in {DATA_DIR} (to delete them for good: uninstall --purge)."))
        return 0
    if args.cmd == "status":
        return subprocess.call(["docker", "compose", "-f", os.path.join(DATA_DIR, "compose.yml"), "ps"])
    return 1


if __name__ == "__main__":
    sys.exit(main())

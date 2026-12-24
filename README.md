# Interne HTTPS

🇩🇪 Deutsch · [🇬🇧 English](README.en.md)

Macht Geräte und Programme im Firmennetz unter **`https://name.intern.firma.de`** erreichbar, zum Beispiel:
- NAS, Drucker, Router
- **Proxmox**
- andere Server

Die Adressen bekommen ein **gültiges Let's-Encrypt-Zertifikat**, ohne Browser-Warnung, ohne offenen Port im Router und ohne feste IP. Verwaltet wird alles über eine **Weboberfläche**.

Das Projekt ist eigenständig. Es braucht nur Docker, das bei Bedarf automatisch installiert wird. Mit dem [Docker-Stack](https://github.com/areadox/Skripte) arbeitet es auf Wunsch zusammen, siehe [unten](#mit-dem-docker-stack-verbinden).

## So funktioniert es

```
Browser ──https://proxmox.intern.firma.de──▶ Caddy (dieser Server) ──▶ https://192.168.1.5:8006
                                               │
                    Zertifikat per DNS-API ◀───┘  (Let's Encrypt prüft über einen DNS-Eintrag,
                                                   nicht über eine Verbindung zum Server)
```

- **Caddy** nimmt alle Aufrufe an und leitet sie an das jeweilige Gerät weiter. Das Wildcard-Zertifikat für `*.intern.firma.de` holt es über die API deines DNS-Anbieters. Dafür muss der Server nicht aus dem Internet erreichbar sein.
- **Wie die Geräte die Namen finden**, zur Wahl:
  1. **Öffentlicher Eintrag, automatisch gepflegt:** `*.intern.firma.de → interne IP` wird beim Anbieter angelegt und alle 5 Minuten an die aktuelle IP angepasst. Keine feste IP nötig. Schaltest du das ab oder deinstallierst das Tool, wird der Eintrag wieder **gelöscht**.
  2. **Öffentlicher Eintrag, selbst angelegt.**
  3. **Nur internes DNS:** Es gibt keinen öffentlichen Eintrag. Ein kleiner DNS-Server (CoreDNS) hier beantwortet `*.intern.firma.de` mit der Server-IP und leitet alles andere an den Router weiter. Ein evtl. vorhandener öffentlicher Eintrag wird gelöscht.

  **Das HTTPS-Zertifikat funktioniert in allen drei Fällen.** Es kommt über einen kurzlebigen Prüf-Eintrag (`_acme-challenge`, TXT), den Caddy nach der Prüfung selbst wieder löscht.
- **Startseite (optional)** unter `https://start.intern.firma.de` mit Links zu allen Diensten.

## Voraussetzungen

- Debian oder Ubuntu (VM oder Proxmox-Container), 1–2 CPU, 4 GB Platz
- **RAM:** **2 GB während der Einrichtung**, weil Caddy beim ersten Anwenden mit dem DNS-Plugin kompiliert wird. Danach reichen 512 MB, Caddy selbst braucht etwa 50 MB. Im Proxmox-Container lässt sich der Speicher im laufenden Betrieb ändern.
- Eine **eigene Domain** bei einem DNS-Anbieter mit API:

  | Anbieter | Zugangsdaten |
  |---|---|
  | Cloudflare | API-Token mit „Zone → DNS → Bearbeiten“ |
  | Hetzner | API-Token aus der **Hetzner Console** (Projekt → Sicherheit → API-Tokens, Lesen & Schreiben). Die DNS-Zone muss in der Console angelegt sein. |
  | IONOS | API-Schlüssel (`präfix.geheimnis`) |
  | netcup | Kundennummer, API-Key, API-Passwort |
  | deSEC | Token |

  Ohne DNS-API, z. B. bei Strato, gibt es die Option **„Eigene Zertifizierungsstelle“**. Dann muss das Root-Zertifikat auf allen Geräten installiert werden.
- **Ports 80 und 443** müssen auf dem Server frei sein. Nicht zusammen mit dem Docker-Stack auf demselben Server betreiben, denn der bringt sein eigenes Caddy mit.

## Installation

```bash
curl -fsSL https://raw.githubusercontent.com/areadox/intra_https/main/install.sh | sudo bash
```

Der Befehl aktualisiert das System, installiert git, holt das Repository nach `/opt/intra_https`, legt den Befehl `interne-https` an und installiert Docker. Danach erscheint im Terminal ein Link zur Verwaltung, z. B. `https://192.168.1.10:8899/?token=…`. Den öffnest du im Browser und bestätigst einmal die Zertifikatswarnung, die gilt nur für die Verwaltungsseite.

Oder Schritt für Schritt:

```bash
sudo apt update && sudo apt full-upgrade -y && sudo apt install -y git
```
```bash
sudo git clone https://github.com/areadox/intra_https.git /opt/intra_https
```
```bash
sudo /opt/intra_https/interne-https.sh
```

## Einrichten (Beispiel mit Hetzner)

1. **Hetzner Console:** Projekt anlegen → *DNS* → Zone `auto-wilde.eu` anlegen. Liegt die Domain bei einem anderen Anbieter, trägst du dort die Nameserver von Hetzner ein. Vorher die vorhandenen Einträge (Website, MX) in die Hetzner-Zone übernehmen.
2. Im selben Projekt unter *Sicherheit → API-Tokens* ein Token mit **Lesen & Schreiben** erstellen.
3. In der Verwaltung (links das Menü *Übersicht · Dienste · Domain & Zertifikat · Namensauflösung · Startseite*; die *Übersicht* zeigt mit einer Checkliste, was noch fehlt):
   - **Domain & Zertifikat:** Domain `intern.auto-wilde.eu`, Anbieter Hetzner, dazu das Token
   - **Namensauflösung:** „Öffentlicher DNS-Eintrag, automatisch“, „Pi-hole im Netz“ oder „Eigener DNS-Server hier“ wählen (siehe unten)
4. Unter **Dienste** über **„+ Hinzufügen“** eintragen, z. B. Proxmox mit Adresse `https://192.168.1.5:8006` und Haken bei „Zertifikat des Geräts nicht prüfen“. Daraus wird `https://proxmox.intern.auto-wilde.eu`.
   Einfacher geht es mit **„+ Hinzufügen → Netzwerk durchsuchen“**: Das Tool sucht im eigenen Netz nach Geräten mit Weboberfläche und zeigt sie als Liste mit Gerätename, Adresse und Seitentitel. Gesucht wird unter anderem nach Proxmox, Jellyfin, Synology, Home Assistant, Plex, Portainer und auf den Ports 80, 443 und 8080. Ein Klick auf **„Hinzufügen“** legt den Eintrag fertig an, bei selbstsignierten Geräten (HTTPS) gleich mit dem passenden Haken. Bereits eingetragene Geräte sind markiert. Die Suche dauert für ein normales Heimnetz (`/24`) etwa 10–30 Sekunden.
   **Geräte erkennen:** Der Menüpunkt **📋 Geräte** liest das Netz ein und zeigt alle Geräte als Tabelle: IP, Name aus dem Router, MAC-Adresse, gefundene Weboberflächen und die Dienste, die schon darauf zeigen. Jedem Gerät kannst du eine eigene **Bezeichnung** geben, z. B. „NAS Keller“. Sie wird gespeichert und auch in der Dienste-Liste neben der Adresse angezeigt. Mit „+ Dienst“ wird eine gefundene Weboberfläche direkt als Dienst angelegt.
5. Unten rechts **„Speichern und anwenden“**. Fehlt noch etwas, springt die Verwaltung auf die betroffene Seite, im Menü steht ein roter Zähler. Beim ersten Mal wird Caddy mit dem DNS-Plugin gebaut, das dauert 3–10 Minuten, mit einem CPU-Kern auch länger. Der letzte Schritt `go build …` zeigt dabei minutenlang keine Ausgabe, das ist normal. Das Zertifikat kommt danach im Hintergrund, bei netcup kann das bis zu 15 Minuten dauern.
6. **Fritzbox und andere Router mit DNS-Rebind-Schutz:** Unter *Heimnetz → Netzwerk → Netzwerkeinstellungen → DNS-Rebind-Schutz* trägst du `intern.auto-wilde.eu` als Ausnahme ein. Sonst lösen die Namen im Netz nicht auf.

## Sprache

Die Verwaltung, die Startseite und die Meldungen im Terminal gibt es auf Deutsch und Englisch.

- Beim ersten Mal gilt die Sprache des Browsers. Umschalten kannst du oben rechts auf der Seite (**Deutsch · English**).
- Im Terminal: `sudo interne-https --lang de` oder `--lang en` (als erste Angabe). Ohne Angabe gilt die Sprache der Einrichtung, sonst die des Systems.
- Die Wahl steht in der `config.json` als `"language": "de"` oder `"en"`. Eine vorhandene Einrichtung ohne diesen Eintrag bleibt deutsch.
- Die Startseite wechselt mit dem nächsten *Speichern und anwenden*.

## Nur internes DNS (kein öffentlicher Eintrag)

Wenn `*.intern.firma.de` nicht im öffentlichen DNS stehen soll:

1. In der Verwaltung **„Nur internes DNS“** wählen. Die IP des Servers und die Router-IP als Weiterleitung sind vorausgefüllt.
2. **IP des Servers im Router fest reservieren.** Die Geräte sprechen den DNS-Server über diese IP an.
3. **Router so einstellen, dass die Geräte diesen Server als DNS bekommen.** Fritzbox:
   - *Heimnetz → Netzwerk → Netzwerkeinstellungen → IPv4-Einstellungen → „Lokaler DNS-Server“* auf die IP des Servers setzen
   - bei IPv6 unter *IPv6-Einstellungen* den Haken *„DNSv6-Server auch über Router Advertisement bekanntgeben“* entfernen, sonst fragen manche Geräte weiter die Fritzbox
   - Andere Router: DNS-Server in den DHCP-Einstellungen eintragen.
4. Die Geräte übernehmen die Einstellung bei der nächsten Verbindung, notfalls WLAN einmal aus- und wieder einschalten.

Der DNS-Rebind-Schutz der Fritzbox spielt dann keine Rolle. **Aber:** Läuft der Server nicht, funktioniert im Netz die gesamte Namensauflösung nicht mehr, auch für das Internet. Also nur auf einem zuverlässig laufenden Gerät einsetzen.

Prüfen von einem PC im Netz:

```bash
nslookup proxmox.intern.firma.de
```

Die Antwort muss die IP des Servers sein.

## Mit Pi-hole verbinden

Läuft im Netz schon ein **Pi-hole**, kann er die internen Namen gleich mit beantworten. Pi-hole bleibt dann der DNS-Server für alle Geräte, filtert weiter Werbung und kennt zusätzlich alle Adressen unter deiner internen Domain. Das gilt auch für Dienste, die du später einträgst.

### Automatisch (Pi-hole ab Version 6, empfohlen)

1. Im Pi-hole unter *Settings → Web interface / API → „Configure app password“* ein **App-Passwort** erzeugen.
2. In der Verwaltung von Interne HTTPS **„Pi-hole im Netz“** wählen und die Adresse des Pi-hole (z. B. `http://192.168.0.10`) und das App-Passwort eintragen.
3. **Speichern und anwenden.**

Das Tool trägt die Namen aller Dienste selbst als **„Lokale DNS-Einträge“** in Pi-hole ein, z. B. `start.…`, `jellyfin.…`, `proxmox.…`. Du findest sie in Pi-hole unter *Settings → Local DNS Records*.
- **Neue Dienste:** Kommen in der Verwaltung Dienste dazu, ergänzt das Tool sie beim Anwenden.
- **IP-Wechsel:** Ein Timer prüft alle 5 Minuten, ob die IP noch stimmt. Eine feste IP ist deshalb nicht nötig.
- **Entfernen:** Beim Umstellen auf eine andere Variante oder beim Deinstallieren entfernt das Tool seine Einträge wieder. Eigene Einträge in Pi-hole bleiben unberührt.
- **Router:** Der **Pi-hole** muss als DNS-Server eingetragen sein, siehe Schritt 2 unten.

> Pi-hole erlaubt über seine Schnittstelle keine Platzhalter-Einträge (`*.<Domain>`). Deshalb steht jeder Dienst einzeln drin. Wer einen Platzhalter möchte, trägt die Zeile wie unten beschrieben von Hand ein. Dann für Interne HTTPS am besten „Nur internes DNS“ wählen, damit sich beide nicht in die Quere kommen.

### Von Hand (auch Pi-hole v5)

Die Beispiele verwenden die Domain `intranet.areadox.de` und die Server-IP `192.168.0.47`. Setz deine eigenen Werte ein.

**1. In Pi-hole eine Zeile ergänzen:**

```
address=/intranet.areadox.de/192.168.0.47
```

- **Pi-hole v6:** *Settings → All settings* → oben auf **Expert** umschalten → Reiter **Miscellaneous** → Feld **`misc.dnsmasq_lines`** → Zeile eintragen → **Save & Apply**
- **Pi-hole v5:** auf dem Pi-hole per SSH:
  ```bash
  echo 'address=/intranet.areadox.de/192.168.0.47' | sudo tee /etc/dnsmasq.d/99-intranet.conf
  ```
  ```bash
  pihole restartdns
  ```

**2. Im Router** als DNS-Server die **IP des Pi-hole** eintragen, nicht die dieses Servers. Fritzbox: *Heimnetz → Netzwerk → Netzwerkeinstellungen → IPv4-Einstellungen → „Lokaler DNS-Server“*. Bei IPv6 den Haken *„DNSv6-Server auch über Router Advertisement bekanntgeben“* entfernen. War Pi-hole schon so eingerichtet, bleibt alles, wie es ist.

**3. Prüfen am PC:**

```bash
nslookup jellyfin.intranet.areadox.de
```

Oben muss die IP des Pi-hole stehen, als Antwort `192.168.0.47`.

**Gut zu wissen:**
- **Welche Variante in der Verwaltung?** Für Pi-hole passt „Nur internes DNS“, so entsteht kein öffentlicher Eintrag. Der eingebaute DNS-Server wird dann nicht mehr gebraucht, schadet aber nicht, wenn er weiterläuft.
- **Bei Ausfall:** Ist dieser Server einmal aus, funktioniert das restliche Internet im Netz über Pi-hole weiter. Nur die internen Adressen sind dann nicht erreichbar.
- **Feste IP:** Die IP dieses Servers steht fest in der Pi-hole-Zeile. Sie muss deshalb im Router fest reserviert sein. Ändert sie sich, die Zeile in Pi-hole anpassen.

## Mit dem Docker-Stack verbinden

Läuft der **Docker-Stack** aus [areadox/Skripte](https://github.com/areadox/Skripte) auf einem anderen Server, z. B. einem eigenen Proxmox-Container, kann Interne HTTPS dessen Dienste per HTTPS bereitstellen. Dann braucht der Stack keine eigene Domain und kein eigenes Zertifikat.

1. **Im Docker-Stack** (`sudo ./Docker_stack.sh --web`):
   - bei der Domain nichts eintragen
   - stattdessen **„HTTPS stellt ein anderer Server bereit“** ankreuzen
   - die Domain von Interne HTTPS eintragen (z. B. `intranet.areadox.de`), optional die IP des Interne-HTTPS-Servers
   - Hilfeseite eingeschaltet lassen

   Dadurch kennen Paperless und Vaultwarden ihre HTTPS-Adressen, und Hilfeseite, Heimdall-Kacheln und Zugangsdatenblatt zeigen die richtigen Links. AdGuard bzw. Pi-hole im Stack lösen die Domain auf den Interne-HTTPS-Server auf.
2. **In Interne HTTPS:** Unter *Dienste* auf **„+ Hinzufügen → Aus Docker-Stack übernehmen“** klicken und die IP des Stack-Servers eingeben, z. B. `192.168.0.30`. Alle Dienste werden mit den passenden Einstellungen übernommen, auch die Optionen für Zertifikat und Host-Header. Bringt der Stack Heimdall mit, wird Heimdall die Startseite unter `start.<domain>`.
3. **Speichern und anwenden.**

Kommen im Stack später Dienste dazu, klickst du in Interne HTTPS erneut auf „übernehmen“. Bereits vorhandene Dienste werden dabei übersprungen, fehlende Startpfade (z. B. `/admin/` bei Pi-hole) ergänzt.

Beide Projekte lassen sich unabhängig aktualisieren. Sie hängen nur über die Dienste-Liste `dienste.json` zusammen, deren Format in [STACK-SCHNITTSTELLE.md](STACK-SCHNITTSTELLE.md) festgelegt ist.

> Das zentrale Login (Authelia) des Stacks funktioniert in dieser Variante nicht, denn es braucht die eigene Domain im Stack.

## Aktualisieren

**In der Verwaltung:** Menüpunkt **🔄 Update**. Beim Öffnen prüft die Verwaltung im Hintergrund, ob es eine neue Version gibt. Dann erscheint im Menü „neu“ und auf der Übersicht ein Hinweis. Die Update-Seite listet die Änderungen. **„Jetzt aktualisieren“** holt sie, die Verwaltung startet neu und lädt die Seite selbst wieder. Angemeldet bleibst du dabei.

**Im Terminal:**

```bash
sudo interne-https update
```

Beide Wege holen die neueste Version. Einstellungen, Zertifikate und Container bleiben unverändert, Neuerungen werden beim nächsten *Speichern und anwenden* bzw. mit `sudo interne-https apply` wirksam.

**Umzug von der früheren Installation** unter `/opt/skripte/interne-https`: einfach die Installation oben ausführen. Die Einstellungen in `/opt/interne-https` werden übernommen, der Pi-hole-Abgleich wird umgestellt.

## Später ändern

```bash
sudo interne-https
```

Die Verwaltung öffnet sich wieder mit den gespeicherten Einstellungen. Gespeicherte Zugangsdaten bleiben erhalten, wenn das Feld leer bleibt. Nach 60 Minuten ohne Aktivität beendet sie sich selbst.

**Ohne Weboberfläche:** `/opt/interne-https/config.json` bearbeiten und anwenden:

```bash
sudo interne-https apply
```

```json
"services": [
  { "title": "Proxmox", "url": "https://192.168.1.5:8006", "subdomain": "proxmox", "insecure": true },
  { "title": "Drucker", "url": "http://192.168.1.30", "rewrite_host": true, "description": "1. OG" }
]
```

Lehnt Caddy eine neue Konfiguration ab, bleibt die vorherige aktiv.

## Deinstallieren

```bash
sudo interne-https uninstall
```

Der Befehl entfernt die Container und **löscht den öffentlichen DNS-Eintrag** `*.intern.firma.de` beim Anbieter, wenn er vom Tool angelegt wurde. Konfiguration und Zertifikate bleiben in `/opt/interne-https`. Mit `uninstall --purge` werden auch sie gelöscht.

## Hinweise

- **Einrichtung bleibt bei `go build …` stehen:** Meist läuft der Build noch, dann einfach warten. Wenn es zu lange dauert, mit `top` nachsehen, ob ein Prozess `go` oder `compile` arbeitet. Mit `dmesg | grep -i "out of memory"` siehst du, ob der Speicher ausgegangen ist. In dem Fall dem Container 2 GB RAM geben und erneut anwenden.
- **Proxmox** und andere Geräte mit selbstsigniertem Zertifikat: Haken bei *„Zertifikat des Geräts nicht prüfen“* setzen. Die Konsole (noVNC) funktioniert durch Caddy.
- **Seite lädt nicht oder leitet falsch um:** Haken bei *„Host-Header des Geräts senden“* setzen. Manche Geräte erwarten ihren eigenen Namen bzw. ihre IP.
- **Startpfad:** Liegt die Oberfläche eines Geräts in einem Unterordner, die Adresse mit Pfad eintragen, z. B. **Pi-hole** `http://192.168.0.10/admin/`. Dann leitet `https://pihole.intern.firma.de` direkt dorthin weiter. Ohne Pfad zeigt Pi-hole nur eine leere Seite, weil es `/` nur beim Namen `pi.hole` auf `/admin/` umleitet. Die Netzwerksuche erkennt das und trägt den Pfad selbst ein.
- **Datenschutz:** Der Eintrag `*.intern.firma.de → 192.168.x.x` steht im öffentlichen DNS. Von außen erreicht darüber niemand etwas. Durch das Wildcard-Zertifikat erscheinen die einzelnen Namen auch nicht in öffentlichen Zertifikatslogs.
- **Feste IP:** Ohne automatisches DNS-Update muss die IP des Servers fest sein. Reservier sie im Router für den Server.
- **Kontrolle:**
  ```bash
  sudo interne-https status
  ```
  ```bash
  sudo docker logs interne-https-caddy
  ```
  ```bash
  sudo docker logs interne-https-dyndns
  ```
- **Sichern:** Alles Wichtige liegt in `/opt/interne-https`. Die Datei `config.json` enthält das API-Token und ist nur für root lesbar.

## Unterstützen

Wenn dir das Programm hilft, freue ich mich über einen Kaffee: [ko-fi.com/areadox](https://ko-fi.com/areadox) – freiwillig und ohne Gegenleistung.

## Lizenz

Copyright (C) 2026 areadox

Interne HTTPS ist freie Software: Du darfst es unter den Bedingungen der **GNU General Public License Version 3** oder (nach deiner Wahl) jeder späteren Version weitergeben und verändern. Den vollständigen Text enthält die Datei [LICENSE](LICENSE). SPDX: `GPL-3.0-or-later`.

Das Programm wird ohne jede Gewährleistung bereitgestellt.

Fremdkomponenten werden nicht mitgeliefert, sondern beim Einrichten geladen und behalten ihre eigenen Lizenzen. Dazu gehören Caddy und caddy-dynamicdns (Apache-2.0), die caddy-dns- und libdns-Module (MIT bzw. Apache-2.0) sowie CoreDNS (Apache-2.0).

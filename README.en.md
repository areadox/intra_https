# Internal HTTPS (Interne HTTPS)

[🇩🇪 Deutsch](README.md) · 🇬🇧 English

Makes devices and programs on the company network available at **`https://name.intern.firma.de`**, for example:
- NAS, printers, routers
- **Proxmox**
- other servers

The addresses get a **valid Let's Encrypt certificate**, without a browser warning, without an open port in the router and without a static IP. Everything is managed through a **web interface**.

The project stands on its own. It only needs Docker, which is installed automatically if required. It can work together with the [Docker stack](https://github.com/areadox/Skripte) if you like, see [below](#connecting-to-the-docker-stack).

Labels of the web interface are given here with their German names, followed by a translation where needed.

## How it works

```
Browser ──https://proxmox.intern.firma.de──▶ Caddy (this server) ──▶ https://192.168.1.5:8006
                                               │
                 certificate via DNS API ◀─────┘  (Let's Encrypt checks through a DNS record,
                                                   not through a connection to the server)
```

- **Caddy** accepts all requests and forwards them to the respective device. It obtains the wildcard certificate for `*.intern.firma.de` through the API of your DNS provider. The server does not have to be reachable from the internet for this.
- **How the devices find the names**, your choice:
  1. **Public record, maintained automatically:** `*.intern.firma.de → internal IP` is created at the provider and adjusted to the current IP every 5 minutes. No static IP needed. If you turn this off or uninstall the tool, the record is **deleted** again.
  2. **Public record, created by yourself.**
  3. **Internal DNS only:** there is no public record. A small DNS server (CoreDNS) here answers `*.intern.firma.de` with the server IP and forwards everything else to the router. Any existing public record is deleted.

  **The HTTPS certificate works in all three cases.** It is obtained through a short-lived verification record (`_acme-challenge`, TXT), which Caddy deletes itself after the check.
- **Start page (optional)** at `https://start.intern.firma.de` with links to all services.

## Requirements

- Debian or Ubuntu (VM or Proxmox container), 1–2 CPUs, 4 GB disk space
- **RAM:** **2 GB during setup**, because Caddy is compiled with the DNS plugin when settings are applied for the first time. After that 512 MB is enough; Caddy itself needs about 50 MB. In a Proxmox container the memory can be changed while it is running.
- Your **own domain** at a DNS provider with an API:

  | Provider | Credentials |
  |---|---|
  | Cloudflare | API token with “Zone → DNS → Edit” |
  | Hetzner | API token from the **Hetzner Console** (project → Security → API tokens, read & write). The DNS zone must be created in the Console. |
  | IONOS | API key (`prefix.secret`) |
  | netcup | customer number, API key, API password |
  | deSEC | token |

  Without a DNS API, e.g. with Strato, there is the option **“Eigene Zertifizierungsstelle”** (own certificate authority). The root certificate must then be installed on all devices.
- **Ports 80 and 443** must be free on the server. Do not run it on the same server as the Docker stack, because that brings its own Caddy.

## Installation

```bash
curl -fsSL https://raw.githubusercontent.com/areadox/intra_https/main/install.sh | sudo bash
```

The command updates the system, installs git, fetches the repository to `/opt/intra_https`, creates the command `interne-https` and installs Docker. A link to the administration then appears in the terminal, e.g. `https://192.168.1.10:8899/?token=…`. Open it in the browser and confirm the certificate warning once; it only applies to the administration page.

Or step by step:

```bash
sudo apt update && sudo apt full-upgrade -y && sudo apt install -y git
```
```bash
sudo git clone https://github.com/areadox/intra_https.git /opt/intra_https
```
```bash
sudo /opt/intra_https/interne-https.sh
```

## Setup (example with Hetzner)

1. **Hetzner Console:** create a project → *DNS* → create the zone `auto-wilde.eu`. If the domain is with another provider, enter Hetzner's name servers there. Copy the existing records (website, MX) to the Hetzner zone first.
2. In the same project under *Security → API tokens*, create a token with **read & write**.
3. In the administration (menu on the left: *Overview · Services · Domain & certificate · Name resolution · Start page*; the *Overview* shows with a checklist what is still missing):
   - **Domain & certificate:** domain `intern.auto-wilde.eu`, provider Hetzner, plus the token
   - **Name resolution:** choose “Public DNS record, automatic”, “Pi-hole in the network” or “Own DNS server here” (see below)
4. Under **Services**, add entries via **“+ Add”**, e.g. Proxmox with the address `https://192.168.1.5:8006` and the box “Do not check the device's certificate” ticked. This becomes `https://proxmox.intern.auto-wilde.eu`.
   It is easier with **“+ Add → Search the network”**: the tool looks for devices with a web interface on your own network and shows them as a list with device name, address and page title. Among others it searches for Proxmox, Jellyfin, Synology, Home Assistant, Plex, Portainer and on ports 80, 443 and 8080. A click on **“Add”** creates the complete entry, for self-signed devices (HTTPS) with the right box already ticked. Devices that are already entered are marked. For a normal home network (`/24`) the search takes about 10–30 seconds.
   **Identifying devices:** the menu item **📋 Devices** scans the network and shows all devices as a table: IP, name from the router, MAC address, web interfaces found and the services that already point to it. You can give each device its own **label**, e.g. “NAS basement”. It is saved and also shown next to the address in the list of services. With “+ Service” a web interface that was found is created directly as a service.
5. At the bottom right, **“Save and apply”**. If something is still missing, the administration jumps to the page concerned and a red counter appears in the menu. The first time, Caddy is built with the DNS plugin; this takes 3–10 minutes, longer with one CPU core. The last step `go build …` shows no output for minutes, which is normal. The certificate then arrives in the background; with netcup this can take up to 15 minutes.
6. **Fritzbox and other routers with DNS rebind protection:** under *Heimnetz → Netzwerk → Netzwerkeinstellungen → DNS-Rebind-Schutz* (home network → network → network settings → DNS rebind protection) enter `intern.auto-wilde.eu` as an exception. Otherwise the names do not resolve on the network.

## Language

The administration, the start page and the messages in the terminal are available in German and English.

- The first time, the language of the browser is used. You can switch at the top right of the page (**Deutsch · English**).
- In the terminal: `sudo interne-https --lang en` or `--lang de` (as the first option). Without it, the language of the setup applies, or the language of the system.
- The choice is stored in `config.json` as `"language": "en"` or `"de"`. An existing setup without this entry stays German.
- The start page changes with the next *Save and apply*.

## Internal DNS only (no public record)

If `*.intern.firma.de` should not appear in public DNS:

1. Choose **“Own DNS server here”** in the administration. The server's IP and the router IP for forwarding are pre-filled.
2. **Reserve the server's IP permanently in the router.** The devices contact the DNS server via this IP.
3. **Configure the router so that the devices are given this server as DNS.** Fritzbox:
   - set *Heimnetz → Netzwerk → Netzwerkeinstellungen → IPv4-Einstellungen → “Lokaler DNS-Server”* (local DNS server) to the server's IP
   - with IPv6, remove the tick from *“DNSv6-Server auch über Router Advertisement bekanntgeben”* (also announce DNSv6 server via router advertisement) under *IPv6-Einstellungen*, otherwise some devices keep asking the Fritzbox
   - Other routers: enter the DNS server in the DHCP settings.
4. The devices adopt the setting the next time they connect; if necessary switch Wi-Fi off and on once.

The DNS rebind protection of the Fritzbox then does not matter. **But:** if the server is not running, name resolution no longer works at all on the network, including for the internet. So only use this on a device that runs reliably.

Check from a PC on the network:

```bash
nslookup proxmox.intern.firma.de
```

The answer must be the server's IP.

## Connecting to Pi-hole

If there is already a **Pi-hole** on the network, it can answer the internal names as well. Pi-hole then remains the DNS server for all devices, keeps filtering ads and additionally knows all addresses under your internal domain. This also applies to services you add later.

### Automatically (Pi-hole version 6 or later, recommended)

1. In Pi-hole under *Settings → Web interface / API → “Configure app password”* generate an **app password**.
2. In the Internal HTTPS administration choose **“Pi-hole in the network”** and enter the address of the Pi-hole (e.g. `http://192.168.0.10`) and the app password.
3. **Save and apply**.

The tool enters the names of all services itself as **“local DNS records”** in Pi-hole, e.g. `start.…`, `jellyfin.…`, `proxmox.…`. You can find them in Pi-hole under *Settings → Local DNS Records*.
- **New services:** if services are added in the administration, the tool adds them when you apply.
- **IP change:** a timer checks every 5 minutes whether the IP is still right. A static IP is therefore not necessary.
- **Removal:** when switching to another option or uninstalling, the tool removes its entries again. Your own entries in Pi-hole are not touched.
- **Router:** the **Pi-hole** must be entered as the DNS server, see step 2 below.

> Pi-hole does not allow wildcard entries (`*.<domain>`) through its interface. That is why each service is listed individually. If you want a wildcard, enter the line by hand as described below. In that case it is best to choose “Own DNS server here” for Internal HTTPS so that the two do not get in each other's way.

### By hand (also Pi-hole v5)

The examples use the domain `intranet.areadox.de` and the server IP `192.168.0.47`. Use your own values.

**1. Add a line in Pi-hole:**

```
address=/intranet.areadox.de/192.168.0.47
```

- **Pi-hole v6:** *Settings → All settings* → switch to **Expert** at the top → tab **Miscellaneous** → field **`misc.dnsmasq_lines`** → enter the line → **Save & Apply**
- **Pi-hole v5:** on the Pi-hole via SSH:
  ```bash
  echo 'address=/intranet.areadox.de/192.168.0.47' | sudo tee /etc/dnsmasq.d/99-intranet.conf
  ```
  ```bash
  pihole restartdns
  ```

**2. In the router**, enter the **IP of the Pi-hole** as the DNS server, not that of this server. Fritzbox: *Heimnetz → Netzwerk → Netzwerkeinstellungen → IPv4-Einstellungen → “Lokaler DNS-Server”*. With IPv6, remove the tick from *“DNSv6-Server auch über Router Advertisement bekanntgeben”*. If Pi-hole was already set up like this, everything stays as it is.

**3. Check on the PC:**

```bash
nslookup jellyfin.intranet.areadox.de
```

The IP of the Pi-hole must appear at the top, and `192.168.0.47` as the answer.

**Good to know:**
- **Which option in the administration?** “Own DNS server here” suits Pi-hole, as no public record is created. The built-in DNS server is then no longer needed, but does no harm if it keeps running.
- **In case of failure:** if this server is ever off, the rest of the internet keeps working on the network via Pi-hole. Only the internal addresses are then unavailable.
- **Static IP:** the IP of this server is fixed in the Pi-hole line. It must therefore be permanently reserved in the router. If it changes, adjust the line in Pi-hole.

## Connecting to the Docker stack

If the **Docker stack** from [areadox/Skripte](https://github.com/areadox/Skripte) runs on another server, e.g. its own Proxmox container, Internal HTTPS can provide its services via HTTPS. The stack then needs no domain and no certificate of its own.

1. **In the Docker stack** (`sudo ./Docker_stack.sh --web`):
   - enter nothing for the domain
   - tick **“Another server provides HTTPS”** instead
   - enter the domain of Internal HTTPS (e.g. `intranet.areadox.de`), optionally the IP of the Internal HTTPS server
   - leave the help page switched on

   This way Paperless and Vaultwarden know their HTTPS addresses, and the help page, Heimdall tiles and credentials sheet show the right links. AdGuard or Pi-hole in the stack resolve the domain to the Internal HTTPS server.
2. **In Internal HTTPS:** under *Services* click **“+ Add → Import from Docker stack”** and enter the IP of the stack server, e.g. `192.168.0.30`. All services are imported with suitable settings, including the options for certificate and host header. If the stack includes Heimdall, Heimdall becomes the start page at `start.<domain>`.
3. **Save and apply**.

If services are added to the stack later, click “Import” again in Internal HTTPS. Services that already exist are skipped, and missing start paths (e.g. `/admin/` for Pi-hole) are added.

Both projects can be updated independently. They are only connected through the service list `dienste.json`, whose format is defined in [STACK-SCHNITTSTELLE.en.md](STACK-SCHNITTSTELLE.en.md).

> The stack's central login (Authelia) does not work in this variant because it needs its own domain in the stack.

## Updating

**In the administration:** menu item **🔄 Update**. When opened, the administration checks in the background whether there is a new version. “new” then appears in the menu, and a notice on the overview. The update page lists the changes. **“Update now”** fetches them, the administration restarts and reloads the page by itself. You stay logged in.

**In the terminal:**

```bash
sudo interne-https update
```

Both ways fetch the latest version. Settings, certificates and containers remain unchanged; new features take effect the next time you use *Save and apply* or run `sudo interne-https apply`.

**Moving from the earlier installation** under `/opt/skripte/interne-https`: simply run the installation above. The settings in `/opt/interne-https` are adopted, and the Pi-hole synchronisation is converted.

## Changing it later

```bash
sudo interne-https
```

The administration opens again with the saved settings. Saved credentials are kept if the field is left empty. After 60 minutes without activity it closes by itself.

**Without the web interface:** edit `/opt/interne-https/config.json` and apply it:

```bash
sudo interne-https apply
```

```json
"services": [
  { "title": "Proxmox", "url": "https://192.168.1.5:8006", "subdomain": "proxmox", "insecure": true },
  { "title": "Printer", "url": "http://192.168.1.30", "rewrite_host": true, "description": "1st floor" }
]
```

If Caddy rejects a new configuration, the previous one stays active.

## Uninstalling

```bash
sudo interne-https uninstall
```

The command removes the containers and **deletes the public DNS record** `*.intern.firma.de` at the provider if it was created by the tool. Configuration and certificates remain in `/opt/interne-https`. With `uninstall --purge` they are deleted as well.

## Notes

- **Setup hangs at `go build …`:** usually the build is still running, so just wait. If it takes too long, use `top` to see whether a `go` or `compile` process is working. `dmesg | grep -i "out of memory"` shows whether memory ran out. In that case give the container 2 GB RAM and apply again.
- **Proxmox** and other devices with a self-signed certificate: tick *“Do not check the device's certificate”*. The console (noVNC) works through Caddy.
- **Page does not load or redirects wrongly:** tick *“Send the device's host header”*. Some devices expect their own name or IP.
- **Start path:** if a device's interface is in a subfolder, enter the address with the path, e.g. **Pi-hole** `http://192.168.0.10/admin/`. `https://pihole.intern.firma.de` then redirects straight there. Without the path Pi-hole only shows an empty page, because it redirects `/` to `/admin/` only for the name `pi.hole`. The network search detects this and enters the path itself.
- **Privacy:** the record `*.intern.firma.de → 192.168.x.x` is in public DNS. Nobody can reach anything through it from outside. Thanks to the wildcard certificate, the individual names do not appear in public certificate logs either.
- **Static IP:** without the automatic DNS update, the server's IP must be static. Reserve it for the server in the router.
- **Checking:**
  ```bash
  sudo interne-https status
  ```
  ```bash
  sudo docker logs interne-https-caddy
  ```
  ```bash
  sudo docker logs interne-https-dyndns
  ```
- **Backup:** everything important is in `/opt/interne-https`. The file `config.json` contains the API token and is only readable by root.

## Support

If the program helps you, I'd appreciate a coffee: [ko-fi.com/areadox](https://ko-fi.com/areadox) – voluntary, no strings attached.

## Licence

Copyright (C) 2026 areadox

Internal HTTPS is free software: you may redistribute and modify it under the terms of the **GNU General Public License version 3** or (at your option) any later version. The full text is in the file [LICENSE](LICENSE). SPDX: `GPL-3.0-or-later`.

The program is provided without any warranty.

Third-party components are not included but downloaded during setup, and keep their own licences. These include Caddy and caddy-dynamicdns (Apache-2.0), the caddy-dns and libdns modules (MIT or Apache-2.0) and CoreDNS (Apache-2.0).

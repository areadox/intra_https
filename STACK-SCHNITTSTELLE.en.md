# Interface to the Docker stack

[🇩🇪 Deutsch](STACK-SCHNITTSTELLE.md) · 🇬🇧 English

Interne HTTPS and the Docker stack from [areadox/Skripte](https://github.com/areadox/Skripte) are two separate
projects. They are connected by just **one** file: the list of services that the stack publishes and that
Interne HTTPS reads in with **"+ Hinzufügen → Aus Docker-Stack übernehmen"** (+ Add → Import from Docker stack). As long as both sides follow these
rules, they can be developed and updated independently.

## Location

```
http://<IP of the stack server>:8082/dienste.json
```

Port 8082 is the stack's help page port (`stack_port_help`). Interne HTTPS adds `:8082` if no port is
given. The file is only served if the stack runs **without a domain of its own** and **with the help page**.

## Format 1

```json
{
  "source": "docker-stack",
  "format": 1,
  "host": "192.168.0.30",
  "proxy_domain": "intranet.firma.de",
  "services": [
    {
      "title": "Pi-hole",
      "url": "http://192.168.0.30:8090/admin/",
      "subdomain": "pihole",
      "insecure": false,
      "rewrite_host": false,
      "description": ""
    }
  ]
}
```

| Field | Meaning |
|---|---|
| `format` | Version of the interface. If the field is missing, 1 applies. |
| `host` | IP of the stack server |
| `proxy_domain` | Domain entered in the stack under "HTTPS stellt ein anderer Server bereit" (HTTPS is provided by another server; empty = none). Interne HTTPS warns if it does not match its own domain. |
| `services[].title` | Name of the service |
| `services[].url` | Direct address on the network: `http(s)://host:port`, optionally with a **start path** (e.g. `/admin/`). Only `A–Z a–z 0–9 . _ ~ % / -` are allowed in the path. |
| `services[].subdomain` | Suggested subdomain |
| `services[].insecure` | Do not check the target certificate (self-signed) |
| `services[].rewrite_host` | Send the target's host header (the stack's Caddy pages only respond to the IP) |
| `services[].description` | Text for the start page (optional) |

A start path means: `https://<subdomain>.<domain>/` redirects to this path. Everything else is passed
through unchanged. Example Pi-hole: Pi-hole only redirects `/` to `/admin/` when called via `pi.hole`.

## Rules for further development

1. **Only add.** New fields may be added. Existing fields are neither renamed nor changed in their
   meaning. Interne HTTPS ignores unknown fields.
2. **Only increase `format` for incompatible changes.** If the stack delivers a higher format than
   Interne HTTPS knows, Interne HTTPS still takes over everything it understands and asks for an update
   (`sudo interne-https update`).
3. **No secrets.** The file can be fetched on the network without signing in and only contains addresses.
4. **Importing again is safe.** Services already entered are skipped. If a service has the same
   address without a start path, only the path is added.

Sources: stack `ansible/roles/docker_stack/templates/dienste.json.j2`, Interne HTTPS
`app/web.py` (`fetch_stack_services`, `STACK_FORMAT`) and `app/index.html` (`importStack`).

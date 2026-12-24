# Schnittstelle zum Docker-Stack

🇩🇪 Deutsch · [🇬🇧 English](STACK-SCHNITTSTELLE.en.md)

Interne HTTPS und der Docker-Stack aus [areadox/Skripte](https://github.com/areadox/Skripte) sind zwei getrennte
Projekte. Sie hängen nur über **eine** Datei zusammen: die Dienste-Liste, die der Stack veröffentlicht und die
Interne HTTPS mit **„+ Hinzufügen → Aus Docker-Stack übernehmen“** einliest. Solange beide Seiten diese Regeln
einhalten, können sie unabhängig weiterentwickelt und aktualisiert werden.

## Ort

```
http://<IP des Stack-Servers>:8082/dienste.json
```

Port 8082 ist der Hilfeseiten-Port des Stacks (`stack_port_help`). Interne HTTPS ergänzt `:8082`, wenn kein Port
angegeben ist. Die Datei wird nur ausgeliefert, wenn der Stack **ohne eigene Domain** und **mit Hilfeseite** läuft.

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

| Feld | Bedeutung |
|---|---|
| `format` | Version der Schnittstelle. Fehlt das Feld, gilt 1. |
| `host` | IP des Stack-Servers |
| `proxy_domain` | Domain, die im Stack unter „HTTPS stellt ein anderer Server bereit“ eingetragen ist (leer = keine). Interne HTTPS warnt, wenn sie nicht zur eigenen Domain passt. |
| `services[].title` | Name des Dienstes |
| `services[].url` | Direkte Adresse im Netz: `http(s)://host:port`, optional mit **Startpfad** (z. B. `/admin/`). Erlaubt sind im Pfad nur `A–Z a–z 0–9 . _ ~ % / -`. |
| `services[].subdomain` | Vorgeschlagene Subdomain |
| `services[].insecure` | Zielzertifikat nicht prüfen (selbstsigniert) |
| `services[].rewrite_host` | Host-Header des Ziels senden (Caddy-Seiten des Stacks hören nur auf die IP) |
| `services[].description` | Text für die Startseite (optional) |

Ein Startpfad bedeutet: `https://<subdomain>.<domain>/` leitet auf diesen Pfad weiter. Alles andere wird
unverändert durchgereicht. Beispiel Pi-hole: Pi-hole leitet `/` nur beim Aufruf über `pi.hole` auf `/admin/` um.

## Regeln für die Weiterentwicklung

1. **Nur ergänzen.** Neue Felder dürfen hinzukommen. Vorhandene Felder werden weder umbenannt noch in ihrer
   Bedeutung geändert. Interne HTTPS ignoriert unbekannte Felder.
2. **`format` nur bei inkompatiblen Änderungen erhöhen.** Liefert der Stack ein höheres Format, als
   Interne HTTPS kennt, übernimmt Interne HTTPS trotzdem alles, was es versteht, und bittet um ein Update
   (`sudo interne-https update`).
3. **Keine Geheimnisse.** Die Datei ist ohne Anmeldung im Netz abrufbar und enthält nur Adressen.
4. **Erneutes Übernehmen ist sicher.** Bereits eingetragene Dienste werden übersprungen. Hat ein Dienst dieselbe
   Adresse ohne Startpfad, wird nur der Pfad ergänzt.

Quellen: Stack `ansible/roles/docker_stack/templates/dienste.json.j2`, Interne HTTPS
`app/web.py` (`fetch_stack_services`, `STACK_FORMAT`) und `app/index.html` (`importStack`).

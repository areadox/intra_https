// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 areadox

// dnsctl – zeigt oder löscht A-Einträge beim DNS-Anbieter.
//
// Nutzt dieselben libdns-Bibliotheken wie die Caddy-DNS-Plugins. Wird beim
// Bau des Caddy-Images mitgebaut und von interne-https aufgerufen, um den
// öffentlichen Eintrag *.<domain> wieder zu entfernen.
//
//	DNS_PROVIDER=hetzner HETZNER_API_TOKEN=… dnsctl show   <zone> <name>
//	DNS_PROVIDER=hetzner HETZNER_API_TOKEN=… dnsctl delete <zone> <name>
//
// Beispiel: dnsctl delete auto-wilde.eu "*.intern"
package main

import (
	"context"
	"fmt"
	"os"
	"strings"
	"time"

	"github.com/libdns/cloudflare"
	"github.com/libdns/desec"
	"github.com/libdns/hetzner/v2"
	"github.com/libdns/ionos"
	"github.com/libdns/libdns"
	"github.com/libdns/netcup"
)

type provider interface {
	libdns.RecordGetter
	libdns.RecordDeleter
}

// tr wählt den Text in der Sprache der Verwaltung (INTERNE_HTTPS_LANG=de|en, Standard Deutsch).
func tr(de, en string) string {
	if os.Getenv("INTERNE_HTTPS_LANG") == "en" {
		return en
	}
	return de
}

func newProvider(name string) (provider, error) {
	env := os.Getenv
	switch name {
	case "cloudflare":
		return &cloudflare.Provider{APIToken: env("CF_API_TOKEN")}, nil
	case "hetzner":
		return &hetzner.Provider{APIToken: env("HETZNER_API_TOKEN")}, nil
	case "ionos":
		return &ionos.Provider{AuthAPIToken: env("IONOS_API_TOKEN")}, nil
	case "netcup":
		return &netcup.Provider{CustomerNumber: env("NETCUP_CUSTOMER_NUMBER"), APIKey: env("NETCUP_API_KEY"),
			APIPassword: env("NETCUP_API_PASSWORD")}, nil
	case "desec":
		return &desec.Provider{Token: env("DESEC_TOKEN")}, nil
	}
	return nil, fmt.Errorf(tr("unbekannter DNS-Anbieter %q", "unknown DNS provider %q"), name)
}

func main() {
	if len(os.Args) != 4 || (os.Args[1] != "show" && os.Args[1] != "delete") {
		fmt.Fprintln(os.Stderr, tr("Verwendung: dnsctl show|delete <zone> <name>   (Anbieter in DNS_PROVIDER)", "Usage: dnsctl show|delete <zone> <name>   (provider in DNS_PROVIDER)"))
		os.Exit(2)
	}
	cmd, zone, name := os.Args[1], strings.TrimSuffix(os.Args[2], ".")+".", os.Args[3]
	p, err := newProvider(os.Getenv("DNS_PROVIDER"))
	if err != nil {
		fmt.Fprintln(os.Stderr, "FEHLER:", err)
		os.Exit(2)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
	defer cancel()

	records, err := p.GetRecords(ctx, zone)
	if err != nil {
		fmt.Fprintln(os.Stderr, tr("FEHLER beim Lesen der Zone:", "ERROR reading the zone:"), err)
		os.Exit(1)
	}
	var match []libdns.Record
	for _, r := range records {
		rr := r.RR()
		if rr.Type == "A" && strings.EqualFold(rr.Name, name) {
			match = append(match, r)
			fmt.Printf("%s.%s A %s\n", rr.Name, strings.TrimSuffix(zone, "."), rr.Data)
		}
	}
	if len(match) == 0 {
		fmt.Printf(tr("Kein A-Eintrag %s.%s vorhanden.\n", "No A record %s.%s present.\n"), name, strings.TrimSuffix(zone, "."))
		return
	}
	if cmd == "show" {
		return
	}
	deleted, err := p.DeleteRecords(ctx, zone, match)
	if err != nil {
		fmt.Fprintln(os.Stderr, tr("FEHLER beim Löschen:", "ERROR deleting:"), err)
		os.Exit(1)
	}
	fmt.Printf(tr("%d Eintrag/Einträge gelöscht.\n", "%d record(s) deleted.\n"), len(deleted))
}

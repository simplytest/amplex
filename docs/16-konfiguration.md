# 16. Konfigurations-App (Systeme, Module, Transaktionen)

Die Konfigurations-App macht die **Konfiguration** greifbar: Systeme, die von
ihnen gehosteten Module (Programme) und die Transaktionen. Sie hat **sechs
Aufgaben** über **einer** Logik:

- **Anzeigen** – `txidl show` (CLI) und die Web-Übersicht
- **Prüfen** – `txidl validate` (Syntax + Semantik)
- **Bearbeiten** – Contracts in der Web-UI ändern und speichern
- **Deployment erzeugen** – `deployment.env`/`.json` wie `txidl deploy`
- **Stubs bereitstellen** – markierte Contracts als fertiges Client-Paket (ZIP)
- **Registry abfragen** – was *laufende* Systeme tatsächlich hosten
  (`txidl registry` und das Live-Panel in der Web-UI)

```{admonition} Contracts bleiben die einzige Quelle der Wahrheit
:class: important
Die App legt **keinen eigenen Speicher** an. Sie liest und schreibt die
`.txidl`-Dateien selbst und leitet alles daraus ab – genau wie `txidl deploy`.
Es gibt also keine zweite Konfiguration, die auseinanderlaufen könnte: Systeme,
Module und Transaktionen *sind* die Contracts.
```

## Anzeigen: `txidl show`

```bash
cd prototype
python3 -m txidl show --idl idl
```

Erwartete Ausgabe:

```text
Quellen: idl/billing.txidl, idl/inventory.txidl, idl/shipping.txidl
Status:  OK

Systeme (3)
------------------------------------------------------------
BILLING  [sysid=billing, sync=2PC, mode=call, timeout=5s]
    CreateInvoice(string orderId, decimal amount) -> Invoice
INVENTORY  [sysid=inventory, sync=2PC, mode=pseudoconversational, timeout=5s]
    ReserveStock(string orderId, string sku, int qty) -> StockReservation
    RecordMovement(string orderId, string sku, int qty) -> Movement
    ReadStock(string sku) -> StockView  [sync=NONE]
SHIPPING  [sysid=shipping, sync=2PC, mode=call, timeout=5s]
    CreateShipment(string orderId) -> Shipment

Katalog (Programm -> SYSID, 5)
------------------------------------------------------------
    CreateInvoice            -> billing
    ReserveStock             -> inventory
    RecordMovement           -> inventory
    ReadStock                -> inventory
    CreateShipment           -> shipping

Peers (3)
------------------------------------------------------------
    billing, inventory, shipping

Probleme (0)
------------------------------------------------------------
    keine
```

| Option | Bedeutung | Default |
|--------|-----------|---------|
| `--format` | `text`, `json` oder `md` (Markdown) | `text` |
| `--idl DIR` | Verzeichnis mit `.txidl` (falls keine Dateien angegeben) | `idl` |
| `files…` | optional: gezielt einzelne `.txidl`-Dateien | — |

Maschinenlesbar (JSON) bzw. als Markdown:

```bash
python3 -m txidl show --format json --idl idl | python3 -m json.tool | head -20
python3 -m txidl show --format md   --idl idl        # z. B. für ein Wiki
```

```{admonition} Exit-Code
:class: note
`show` endet mit Exit-Code `1`, wenn **Fehler** gefunden wurden – praktisch für
Skripte und CI.
```

## Prüfen: `txidl validate`

`validate` prüft **Syntax** (wie `check`) **und** Semantik – also Dinge, die ein
einzelner Contract nicht sieht:

- ein **Programmname in zwei Systemen** (nicht eindeutig auflösbar),
- ein **Programmname doppelt im selben System**,
- ein **System ohne Programme** (Warnung).

```bash
python3 -m txidl validate --idl idl
# OK – 3 Contract(e) geprüft         (Exit 0)
```

Bei einem Fehler:

```text
ERROR [idl/dup.txidl]: Programm 'Dup' ist mehreren Systemen zugeordnet: 'a' und 'b'
WARN  [idl/dup.txidl]: System 'C' hostet keine Programme
```

Exit-Code `0` = alles ok, `1` = mindestens ein Fehler.

## Bearbeiten (Web-UI)

Contracts lassen sich direkt im Browser ändern. Start der Web-UI (siehe unten):

```bash
python3 -m txidl web --idl idl
```

Im Abschnitt **Contracts**: links die vorhandene Liste anklicken, rechts den
Quelltext bearbeiten, dann **„Speichern & prüfen"**. Ein neuer Name im Feld oben
(z. B. `warehouse.txidl`) legt einen **neuen** Contract an.

Regeln:

- **Nur syntaktisch gültiger** Quelltext wird geschrieben. Bei einem
  Syntaxfehler erscheint die Zeilennummer, und die Datei bleibt unverändert –
  so kann eine halbfertige Eingabe die Konfiguration nicht zerstören.
- **Semantische** Befunde (z. B. ein Programmname in zwei Systemen) werden nach
  dem Speichern gemeldet.
- Der Dateiname ist auf `<name>.txidl` **innerhalb** des IDL-Verzeichnisses
  begrenzt (kein Ausbrechen per `../`).

Für Automatisierung ist derselbe Vorgang ein HTTP-Aufruf:

```bash
curl -X PUT http://127.0.0.1:8088/api/contract \
  -H 'Content-Type: application/json' \
  -d '{"name":"warehouse.txidl","content":"system WAREHOUSE {\n  operation PickItem(string sku) -> string\n}\n"}'
```

## Deployment erzeugen

Dasselbe wie `txidl deploy` ({doc}`08-katalog`), nur aus der App heraus. Beide
Artefakte auf einmal:

```bash
cd prototype
python3 -m txidl deploy --format all --out gen idl/*.txidl
# geschrieben: gen/deployment.env
# geschrieben: gen/deployment.json
```

In der Web-UI erledigt das der Knopf **„Deployment erzeugen (env + json)"**: er
schreibt `deployment.env` und `deployment.json` ins `--gen`-Verzeichnis
(Default `gen/`) und zeigt den Inhalt an. Enthalten die Contracts Fehler, wird
**nichts** erzeugt – ein Deployment aus kaputter IDL wäre wertlos.

## Client-Stubs bereitstellen (Portal-Download)

Ein Konsument will nur die Services **nutzen**, die er braucht – nicht die
gesamte Konfiguration. Im Abschnitt **Client-Stub herunterladen** markiert er
genau diese Contracts und klickt **„Paket herunterladen"**. Das Portal erzeugt
daraus serverseitig ein **fertiges ZIP** – auf dem Dev-Rechner muss nichts mehr
erzeugt werden:

| Datei | Inhalt |
|-------|--------|
| `<stem>_client.py` | Client-Stub je markiertem Contract (`txidl gen --kind client`) |
| `__init__.py` | Paketmarker – das ZIP ist direkt importierbar |
| `deployment.env` | Katalog, Sync-Level und Peers der Auswahl (`txidl deploy`) |
| `deployment.json` | dieselbe Ableitung als JSON |

Dasselbe als HTTP-Aufruf (ohne `names` werden alle Contracts genommen):

```bash
curl -OJ 'http://127.0.0.1:8088/api/gen?names=inventory.txidl,billing.txidl'
# -> txidl-stubs.zip
```

Enthält die Auswahl Fehler – oder einen unbekannten Contract – antwortet das
Portal mit `400` und einer Meldung; ein Paket aus kaputter IDL wird nie
ausgeliefert.

## Registry abfragen (was hostet ein System?)

Der Contract sagt (Soll), welches System welches Programm ausführen *soll*. Ein
**laufendes** System weiß (Ist), was es *tatsächlich* hostet – es antwortet auf
die Protokoll-Nachricht `REGISTRY` mit seinen Modulen und Programmen.

```{list-table} Zwei Sichten auf dieselbe Frage
:header-rows: 1

* - Sicht
  - Quelle
  - Beispiel (`inventory`)
* - **Soll**
  - Contract (`system_programs`)
  - `ReserveStock, RecordMovement, ReadStock`
* - **Ist**
  - laufendes System (`REGISTRY`)
  - `ReserveStock, RecordMovement, ReadStock`
```

Die **Differenz ist Drift** – z. B. ein System, das laut Contract ein Programm
ausführen soll, es aber (noch) nicht hostet. So wird eine veraltete oder falsch
verdrahtete `SYNC_MODULES`-Bindung (siehe {doc}`09-service-programme`) sichtbar.

```bash
cd prototype
python3 -m txidl registry --idl idl --port 8080
```

```text
Registry (Port 8080, Peers: billing, inventory, shipping)
SYSID            erwartet (Contract)      live (System)            Drift
----------------------------------------------------------------------------------------
billing          CreateInvoice            CreateInvoice            ok
inventory        ReserveStock, RecordMovement, ReadStock  ReserveStock, RecordMovement, ReadStock  ok
shipping         CreateShipment           CreateShipment           ok

Ergebnis: keine Drift
```

Ein Programm, das fehlt oder zusätzlich da ist, erscheint als `fehlt: …` /
`extra: …`; ein nicht erreichbares System als `nicht erreichbar` (kein Fehler,
sondern „keine Antwort"). Exit-Code `1` bei Drift.

| Option | Bedeutung | Default |
|--------|-----------|---------|
| `--idl DIR` | Verzeichnis mit `.txidl` (Soll-Liste) | `idl` |
| `--peers` | Komma-getrennte SYSIDs (Default: aus den Contracts) | aus IDL |
| `--port` | Port der laufenden Systeme | `8080` |
| `--timeout` | Sekunden je Abfrage | `3.0` |
| `--format` | `text` oder `json` | `text` |

```{admonition} Erreichbarkeit (gleiches Netz!)
:class: tip
Die Abfrage löst `SYSID -> http://SYSID:PORT` auf – dieselbe Konvention wie im
Deployment ({doc}`08-katalog`). Sie funktioniert daher **innerhalb** des
Compose-Netzes, z. B. so:

    docker compose -f docker-compose.biz.yml exec app python3 -m txidl registry --idl idl
```

Für die reine Protokoll-Demo (Hierarchie, `docker-compose.yml`) gibt es
zusätzlich den kleinen Steuerkanal: `python ctl.py registry <sysid>`.

## Web-UI: `txidl web`

```bash
python3 -m txidl web --idl idl --gen gen            # ohne Registry-Panel
python3 -m txidl web --idl idl --gen gen --registry # mit Live-Registry
```

```text
Konfigurations-UI: http://127.0.0.1:8088/  (IDL: idl, gen: gen)
Registry-Panel aktiv – Peers via SYSID:8080
```

Im Browser: **http://127.0.0.1:8088/**. Die Seite hat fünf Abschnitte –
**Contracts** (bearbeiten), **Übersicht** (Systeme/Katalog/Peers/Probleme),
**Deployment erzeugen**, **Client-Stub herunterladen** und **Registry (live)**.
**„Alles neu laden"** liest die Contracts frisch ein.

| Option | Bedeutung | Default |
|--------|-----------|---------|
| `--idl DIR` | Verzeichnis mit `.txidl` | `idl` |
| `--gen DIR` | Ausgabeverzeichnis fürs Deployment | `gen` |
| `--host` | Bind-Adresse | `127.0.0.1` |
| `--port` | Port | `8088` |
| `--registry` | Live-Registry-Panel aktivieren | aus |
| `--peers` | Komma-getrennte SYSIDs (Default: aus den Contracts) | aus IDL |
| `--registry-port` | Port der laufenden Systeme | `8080` |

Endpunkte:

| Endpunkt | Methode | Liefert |
|----------|---------|---------|
| `/` | `GET` | die HTML-Seite |
| `/api/overview` | `GET` | Übersicht als JSON |
| `/api/contracts` | `GET` | Liste der Contracts |
| `/api/contract?name=` | `GET` | Quelltext eines Contracts |
| `/api/contract` | `PUT` | Contract speichern (`{name, content}`) |
| `/api/deploy` | `POST` | Deployment erzeugen |
| `/api/gen?names=` | `GET` | Client-Stubs der Auswahl als ZIP-Download |
| `/api/registry` | `GET` | Live-Registry (`{"enabled": false}` ohne `--registry`) |

```{admonition} Keine zusätzlichen Abhängigkeiten
:class: note
Die Web-UI nutzt nur die Python-Standardbibliothek (`http.server`). Sie braucht
**kein** Flask/FastAPI und kein `pip install` – passend zum stdlib-only-Prototyp.
```

## Kurzreferenz

```bash
cd prototype

python3 -m txidl show     --idl idl                 # Übersicht (Text)
python3 -m txidl show     --format json --idl idl   # Übersicht (JSON)
python3 -m txidl validate --idl idl                 # Syntax + Semantik prüfen
python3 -m txidl deploy   --format all --out gen idl/*.txidl   # Deployment erzeugen
python3 -m txidl registry --idl idl --port 8080     # laufende Systeme abfragen
python3 -m txidl web      --idl idl --registry      # Web-UI mit Live-Registry
```

Zurück zur Gesamtübersicht: {doc}`index`.

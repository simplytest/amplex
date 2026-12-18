# 18. Referenz

Kompakte Übersicht zum Nachschlagen. Für Erklärungen siehe die jeweiligen
Kapitel; für das „Warum" die Spezifikationen unter `architecture/`.

## CLI: `txidl`

```bash
cd prototype
python3 -m txidl <command> [optionen] <files…>
```

### `check` – Contracts parsen

```bash
python3 -m txidl check idl/*.txidl
```

Gibt je Datei `OK`/Fehler aus; Exit ≠ 0 bei Syntaxfehler.

### `gen` – Stubs und Skelett

```bash
python3 -m txidl gen [--lang python] [--kind client|server|all] [--out DIR] [--package] <files…>
```

| Option | Bedeutung | Default |
|--------|-----------|---------|
| `--lang` | Zielsprache (nur `python`) | `python` |
| `--kind` | `client`, `server` oder `all` | `all` |
| `--out` | Ausgabeverzeichnis | `.` |
| `--package` | `__init__.py` im Zielverzeichnis anlegen | aus |

Erzeugt `<name>_client.py` und/oder `<name>_server.py` je Contract.

### `deploy` – Katalog, Sync-Level und Peers

```bash
python3 -m txidl deploy [--format env|json|all] [--out DIR] <files…>
```

| Option | Bedeutung | Default |
|--------|-----------|---------|
| `--format` | `env` (`deployment.env`), `json` (`deployment.json`) oder `all` (beide) | `env` |
| `--out` | Ausgabeverzeichnis | `.` |

### `show` – Systeme/Programme/Katalog anzeigen

```bash
python3 -m txidl show [--format text|json|md] [--idl DIR] [files…]
```

| Option | Bedeutung | Default |
|--------|-----------|---------|
| `--format` | `text`, `json` oder `md` | `text` |
| `--idl` | Verzeichnis mit `.txidl` (falls keine Dateien) | `idl` |

Exit-Code ≠ 0 bei Fehlern. Details in {doc}`16-konfiguration`.

### `validate` – Syntax + Semantik prüfen

```bash
python3 -m txidl validate [--idl DIR] [files…]
```

Prüft zusätzlich: Programmname in zwei Systemen, doppelt im selben System,
System ohne Programme. Exit-Code `0`/`1`.

### `web` – Konfigurations-Web-UI

```bash
python3 -m txidl web [--idl DIR] [--gen DIR] [--host H] [--port P] [--registry]
```

| Option | Bedeutung | Default |
|--------|-----------|---------|
| `--idl` | Verzeichnis mit `.txidl` | `idl` |
| `--gen` | Ausgabeverzeichnis fürs Deployment | `gen` |
| `--host` | Bind-Adresse | `127.0.0.1` |
| `--port` | Port | `8088` |
| `--registry` | Live-Registry-Panel aktivieren | aus |
| `--peers` | Komma-getrennte SYSIDs (Default: aus den Contracts) | aus IDL |
| `--registry-port` | Port der laufenden Systeme | `8080` |

Endpunkte: `GET /`, `GET /api/overview`, `GET /api/contracts`,
`GET /api/contract?name=`, `PUT /api/contract`, `POST /api/deploy`,
`GET /api/registry`. Details in {doc}`16-konfiguration`.

### `registry` – laufende Systeme abfragen

```bash
python3 -m txidl registry [--idl DIR] [--peers a,b] [--port P] [--timeout S] [--format text|json]
```

Fragt je SYSID `REGISTRY` ab und hält das Ergebnis (Ist) gegen den Contract
(Soll). Exit-Code `1` bei Drift oder nicht erreichbaren Systemen. Details in
{doc}`16-konfiguration`.

## Umgebungsvariablen

| Variable | Format | Ebene | Bedeutung |
|----------|--------|-------|-----------|
| `SYNC_ID` | `inventory` | — | SYSID dieses Systems (auch der Aufrufname) |
| `SYNC_CATALOG` | `Prog=sysid,…` | logisch | Programm → SYSID (aus `deploy`) |
| `SYNC_LEVELS` | `Prog=Level,…` | logisch | Sync-Level je Programm `NONE`/`CONFIRM`/`2PC` (aus `deploy`) |
| `SYNC_PEERS` | `sysid,…` | physisch | erreichbare Systeme (aus `deploy`) |
| `SYNC_PORT` | `8080` | physisch | Port für `SYSID → URL` |
| `SYNC_MODULES` | `modul:Klasse,…` | Bindung | gehostete Module eines Systems |
| `SYNC_CHILDREN` | `sysid,…` | Protokoll | Kinder (Hierarchie-Demo) |
| `SYNC_WAL` | `/tmp/wal.db` | — | Protokoll-Journal (durable) |
| `SYNC_STORE` | `/tmp/store.db` | — | Fach-Workspace (durable) |
| `SYNC_RETRY` | `0,0.5,0.5` | — | Retry-Pausen; leer = Produktions-Default |

## Runtime-API: `txruntime`

```python
from txruntime import (
    system, operation,           # Server: Dekoratoren
    TxContext,                   # pro Aufruf: tx_id + resource
    build_service_node,          # Node eines Systems bauen
    load_service,                # "modul:Klasse" -> (Modul, Klasse)
    Transaction, tx,             # Client: Aufruf/Klammer
    root_node, catalog_env, sync_levels_env, retry_schedule,
    CALL, SNAPSHOT, REGISTRY, ServiceError,
)
```

### Server-Seite

| Symbol | Zweck |
|--------|-------|
| `@system("NAME")` | markiert eine Klasse als Teil eines Systems |
| `@operation("Prog")` | markiert eine Methode als Programm (Wire-Name) |
| `TxContext.tx_id` | Transaktions-ID |
| `TxContext.resource` | der 2PC-Resource-Adapter des Systems |
| `build_service_node(sysid, specs, wal, transport, *, resource, retry_schedule=…)` | baut Node + `dispatch` eines Systems |
| `load_service("services:Inventory")` | importiert Modul + Klasse |

Signatur eines Handlers:

```python
def handler(self, ctx: TxContext, order_id: str, sku: str, qty: int) -> dict:
    ...

# oder asynchron:
async def handler(self, ctx: TxContext, order_id: str, sku: str, qty: int) -> dict:
    ...
```

Der **Resource-Adapter** muss bereitstellen:

| Methode | Zweck | Muss |
|---------|-------|------|
| `prepare(tx_id) -> bool` | prüfen + sperren; `False` → `VOTE_ABORT` | idempotent |
| `commit(tx_id)` | gestagete Änderungen anwenden | idempotent, durable |
| `rollback(tx_id)` | gestagete Änderungen verwerfen | idempotent |

### Client-Seite

| Symbol | Zweck |
|--------|-------|
| `Transaction(root, tx_id=None, *, catalog=None, sync_levels=None)` | eine Transaktion über mehrere Systeme |
| `t.link("Prog", **args)` | ein Programm aufrufen (Ort aus dem Katalog, Sync-Level aus `SYNC_LEVELS`) |
| `t.syncpoint()` | `PREPARE` → `COMMIT`/`ROLLBACK` über alle 2PC-Beteiligten |
| `t.rollback()` | Abbruch **vor** dem Syncpoint |
| `tx.begin(tx_id=None)` | Kontextmanager-Klammer (`async with`) |
| `root_node()` | Wurzel-Koordinator; liest `SYNC_ID`/`SYNC_CATALOG`/`SYNC_PEERS` |
| `catalog_env()` | `SYNC_CATALOG` → `{Programm: sysid}` |
| `sync_levels_env()` | `SYNC_LEVELS` → `{Programm: Level}` |
| `retry_schedule()` | `SYNC_RETRY` → Tupel von Pausen |

`async with tx.begin()`-Semantik: kein Fehler → `syncpoint()`; Ausnahme →
`rollback()`.

## IDL-Grammatik (Kurzform)

```text
contract   = system+ ;
system     = "system" IDENT "{" sys_body "}" ;
sys_body   = ( sync_decl | mode_decl | timeout_decl | type_decl | operation )* ;
sync_decl    = "sync" "=" ( "NONE" | "CONFIRM" | "2PC" ) ;
mode_decl    = "mode" "=" ( "call" | "pseudoconversational" ) ;
timeout_decl = "timeout" "=" DURATION ;          // z. B. 5s, 500ms, 2m
type_decl    = ( "message" | "state" ) IDENT "{" field* "}" ;
field      = TYPE IDENT ;                         // Trenner: Komma oder Zeilenumbruch
operation  = "operation" IDENT "(" params? ")" "->" results
             ( "sync" sync_value | "compensate" IDENT )* ;
sync_value = "NONE" | "CONFIRM" | "2PC" ;
params     = param ("," param)* ;
param      = TYPE IDENT ;
results    = TYPE | "(" (TYPE ("," TYPE)*)? ")" ;
TYPE  = "string"|"int"|"decimal"|"bool"|"bytes"|"timestamp"|"list<" TYPE ">"|"ref<" IDENT ">" ;
```

Details in {doc}`06-contract`.

## Wire-Envelope

Fachtrennung im Body: `type` = Verb, `args` = Parameter.

**Fachaufruf (`CALL`):**

```json
{ "type": "CALL", "tx_id": "tx-…", "operation": "ReserveStock",
  "args": {"order_id": "ORD-1", "sku": "SKU-1", "qty": 2}, "from": "CALLER",
  "sync": "2PC" }
```

Das Feld `sync` trägt den **wirksamen** Sync-Level des Programms
(`NONE`/`CONFIRM`/`2PC`); der Empfänger richtet sein Verhalten danach.

**Antwort:**

```json
{ "result": { "reservationId": "R-ORD-1" } }
{ "error": "ValueError: Bestand zu klein für SKU-1: 8 < 999" }
```

**Protokollverben (`MsgType`):** `PREPARE`, `COMMIT`, `ROLLBACK`, `STATUS`.
**Zusätzlich (außerhalb 2PC):** `CALL`, `SNAPSHOT` (Demo), `REGISTRY`
(Registrierung abfragen – Module/Programme eines Systems),
`TRIGGER`/`INSPECT`/`GC`/`BLOCK`/`UNBLOCK` (Steuerkanal, nur Tests).

## Transaktionszustände

| Zustand | Zone | Bedeutung |
|---------|------|-----------|
| `INIT` | Alpha | angelegt, nichts vorbereitet |
| `PREPARING` | Alpha | Vorbereitung läuft, Vote offen |
| `VOTE_ABORT` | Alpha | lokal zu ABORT gestimmt |
| `PREPARED` | **Beta** | COMMIT gevotet (Sperre gehalten) |
| `COMMITTED` | **Beta** | Entscheidung COMMIT liegt durable vor |
| `ABORTED` | — | Entscheidung ABORT liegt durable vor |
| `DONE` | — | abgeschlossen und geackt |

Zone Alpha = frei (Abbruch sicher). Zone Beta = gebunden (nie einseitig umkehren).

## Die sechs Invarianten

| Nr. | Name | Kurz |
|-----|------|------|
| I1 | Uniform Agreement | alle committen oder alle aborten |
| I2 | Validity | ein COMMIT war möglich (kein „falsches Ja") |
| I3 | Non-Triviality | kein Fortschritt durch Raten |
| I4 | Stability | eine Entscheidung ändert sich nie |
| I5 | Durability | eine Entscheidung übersteht Abstürze |
| I6 | Idempotency | wiederholte Anwendung ändert nichts doppelt |

## Repo-Aufbau

```text
dpl_appc/
├── architecture/        5 festgeschriebene Spezifikationen (das „Warum")
├── docs/                diese Hilfe (Sphinx)
│   ├── examples/        hello_dpl.py · read_only_dpl.py · order_demo.py · …
│   └── 01…18-*.md       die Kapitel dieser Hilfe
├── prototype/           der Prototyp – komplett stdlib-only
│   ├── syncpoint/       Protokoll-Kern: Node, WAL, Transport, Runtime
│   ├── txidl/           IDL-Generator: Parser, IR, Codegen, Deployment, App
│   ├── idl/             die .txidl-Contracts  ← Quelle der Wahrheit
│   ├── gen/             GENERIERT: Client-Stubs + deployment.env
│   ├── tests/           Test-Suite (76 Tests)
│   ├── services.py      Beispiel-Serviceprogramme + Workspace
│   ├── app.py           Beispiel-Aufrufer: eine Bestellung über 3 Systeme
│   ├── service_main.py  Container-Einstieg eines Fach-Systems
│   ├── node_main.py     Container-Einstieg (Hierarchie-Demo)
│   ├── ctl.py           Steuer-CLI (trigger/inspect/block/gc …)
│   ├── chaos.sh         Orchestrierung: Start, Demo, Fault-Injection
│   ├── docker-compose.biz.yml   Business-Demo (3 Services + App)
│   └── docker-compose.yml       Hierarchie-Demo
└── .venv/               Doku-Toolchain (Sphinx) – nur für diese Hilfe
```

## Die fünf Spezifikationen (`architecture/`)

1. **Formale 2PC-Spezifikation** – Invarianten I1–I6, Zustände, Phasen
   (Kapitel {doc}`11-grundlagen-2pc`).
2. **Hierarchisches 2PC** – Kette A→B→C, UND-Aggregation, rekursive ACK
   (Kapitel {doc}`11-grundlagen-2pc`).
3. **WAL-Datenmodell & Recovery** – durabler Zustand, Presumed Abort, GC
   (Kapitel {doc}`12-wal-recovery`).
4. **IDL & Stub-Vertrag** – Grammatik, Generierung, Katalog (Kapitel {doc}`06-contract`).
5. **Timeout- & Eskalations-Policy** – Zonen Alpha/Beta, Backoff, Eskalation
   (Kapitel {doc}`13-timeout-eskalation`).

> Von den **APPC-Erweiterungen** (`architecture/appc-erweiterungen.md`) ist die
> **Sync-Level-Durchsetzung** (`NONE`/`CONFIRM`/`2PC`, E1) umgesetzt.
> Identitäts-/Sicherheitskontext, parallele Conversations (Fan-out) und
> Session-Limits/Flow-Control sind noch **Entwurf**.

## Tests ausführen

```bash
cd prototype
python3 -m unittest discover -s tests -p 'test_*.py'
```

## Diese Hilfe bauen

```bash
python3 -m venv .venv
.venv/bin/pip install -r docs/requirements.txt
.venv/bin/sphinx-build -b html docs docs/_build/html
```

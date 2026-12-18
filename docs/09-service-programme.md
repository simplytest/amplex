# 9. Service-Programme erstellen

Ein **Service-Programm** ist das, was aufgerufen wird: eine Klasse mit Fachlogik,
die ein System hostet. Dieses Kapitel zeigt, wie man eines von Grund auf baut –
vom minimalen Beispiel bis zum transaktionalen Modul mit durablem Workspace.

## Das Modell in drei Sätzen

1. Eine Klasse wird mit `@system("NAME")` als Teil eines Systems markiert.
2. Jede aufrufbare Methode bekommt `@operation("ProgrammName")`.
3. Bei `sync = 2PC` macht die Methode ihre Facharbeit **nur über `ctx.resource`**
   und **staged** sie – angewendet wird erst bei `COMMIT`.

```{admonition} Kernsatz: stagen, nicht anwenden
:class: important
Eine transaktionale Operation **ändert nichts**. Sie *reserviert* / *sperrt* /
*merkt vor*. Ob das Vorgemerkte jemals wirksam wird, entscheidet der Syncpoint:
`COMMIT` wendet an, `ROLLBACK` verwirft. So bleibt das System bei jedem Ausgang
konsistent.
```

## Minimalbeispiel: ein System, ein Programm

Das kleinste Service-Programm (ohne Datenbank, ohne Transaktion) – wie in
`docs/examples/hello_dpl.py`:

```python
from txruntime import TxContext, operation, system


@system("GREETER")
class Greeter:
    @operation("Greet")
    def greet(self, ctx: TxContext, name: str) -> dict:
        # Nur lesend/antwortend – hier gibt es nichts zu stagen.
        return {"message": f"Hallo, {name}! (tx={ctx.tx_id})"}
```

- `@system("GREETER")` – die Klasse gehört zum System `GREETER`.
- `@operation("Greet")` – die Methode ist das Programm `Greet` (der Wire-Name).
- `ctx` – der **TxContext**: liefert `ctx.tx_id` und `ctx.resource`.

Die Signatur ist immer `(self, ctx, <parameter des Contracts…>) -> dict`.

## Transaktionales Modul: `ctx.resource`

Sobald der Contract `sync = 2PC` sagt, stagt die Operation ihre Arbeit über den
**Resource-Adapter** des Systems (`ctx.resource`). Aus `prototype/services.py`:

```python
@system("INVENTORY")
class Inventory:
    @operation("ReserveStock")
    def reserve_stock(self, ctx: TxContext, order_id: str, sku: str, qty: int) -> dict:
        # NICHT direkt abbuchen – nur vormerken:
        return ctx.resource.reserve_stock(ctx.tx_id, order_id, sku, qty)
```

Wichtig: Es gibt **keinen** `on_rollback`-Hook und **keine** handgeschriebene
Kompensation. Die Runtime ruft am Syncpoint den Resource-Adapter auf.

## Der Resource-Adapter: `prepare` / `commit` / `rollback`

Der Adapter ist die Brücke zur Fachwelt. Er muss **genau drei** Methoden
bereitstellen (und zusätzlich, nur für die Demo, `snapshot()`):

```python
def prepare(self, tx_id: str) -> bool:
    """Erneut prüfen (ausführbar?) und Sperre setzen. False -> VOTE_ABORT."""

def commit(self, tx_id: str) -> None:
    """Gestagete Änderungen atomar anwenden. Idempotent."""

def rollback(self, tx_id: str) -> None:
    """Gestagete Änderungen verwerfen. Idempotent."""
```

```{admonition} Zwei harte Anforderungen
:class: warning
- **Idempotent:** `commit`/`rollback` dürfen mehrfach aufgerufen werden und
  dürfen **nicht** von In-Memory-Zustand abhängen (sie müssen einen Neustart
  überleben – Stichwort Recovery).
- **Durabel:** Das *Stagen* muss einen Crash überstehen. Erst dann ist die
  Transaktion nach einem Absturz korrekt auflösbar.
```

Ein einfacher In-Memory-Adapter (`LocalResource`) tut für Beispiele genau das
Nötige. Der „echte" Adapter des Prototyps ist der `Workspace` – eine durable
SQLite-Instanz **je System**:

- Er hält den **festgeschriebenen** Zustand (`stock`, `invoices`, …) **und**
  einen **temporären** Workspace (`ws_op`: vorgemerkte Operationen).
- `_stage(tx_id, op, payload)` schreibt die Vormerkung durabel (`fsync`),
  **ohne** den festgeschriebenen Zustand anzurühren.
- `prepare` setzt einen `ws_prepared`-Marker (die Sperre), `commit` wendet alles
  in **einer** SQLite-Transaktion an und räumt auf, `rollback` verwirft.

```text
Staging (Phase 0)   →  ws_op                        „reservieren, nicht anwenden"
PREPARE (Phase 1)   →  ws_prepared  (Sperre)        „prüfen + sperren"
COMMIT  (Phase 2)   →  festgeschriebener Zustand    „anwenden"
ROLLBACK            →  ws_op + ws_prepared löschen  „verwerfen"
```

Den vollständigen `Workspace` findest du in
[services.py](file:///Users/alexeyziganow/Projekte/dpl_appc/prototype/services.py).

## Mehrere Module pro System

Ein `system` kann **mehrere** Klassen hosten. `INVENTORY` hat zwei:
`Inventory` (`ReserveStock`, `ReadStock`) und `InventoryLedger`
(`RecordMovement`).

```{admonition} Ein System = ein Teilnehmer, ein Vote
:class: important
Alle Module eines Systems teilen sich **denselben** Resource-Adapter (denselben
`Workspace`). Deshalb stimmt `INVENTORY` nur **einmal** ab, obwohl mehrere
Programme daran beteiligt sind. Doppelte Programmnamen im selben System sind ein
Fehler. Ein Programm mit `sync NONE` (hier `ReadStock`) zählt dabei **nicht** als
2PC-Teilnehmer.
```

## Das System starten (Node bauen)

Ein System läuft als Prozess, der einen **Node** hostet. `build_service_node`
baut ihn aus den Modul-Specs und dem Resource-Adapter:

```python
from syncpoint import InMemoryTransport, Node, Wal
from txruntime import build_service_node

transport = InMemoryTransport()

node, dispatch = build_service_node(
    "inventory",                                     # SYSID des Systems
    ["services:Inventory", "services:InventoryLedger"],  # Module des Systems
    Wal(os.path.join(tmp, "inventory-wal.db")),
    transport,
    resource=Workspace(os.path.join(tmp, "inventory-store.db")),
    retry_schedule=(0, 0, 0),
)
transport.register("inventory", dispatch)
```

- `service_specs` sind `"modul:Klasse"`-Pfade (wie `SYNC_MODULES`).
- `resource` ist der 2PC-Adapter des Systems.
- `dispatch` nimmt Fachtrenn- und Steuernachrichten an und ist beim Transport
  zu registrieren.

```{admonition} WAL und Store getrennt halten
:class: tip
Gib WAL und Fach-Store **unterschiedliche** Dateien (`…-wal.db` vs.
`…-store.db`). Sonst kollidieren Protokoll-Journal und Fachzustand.
```

Für **Container** übernimmt das `service_main.py` – es liest alles aus der
Umgebung:

| Variable | Beispiel | Bedeutung |
|----------|----------|-----------|
| `SYNC_ID` | `inventory` | SYSID des Systems |
| `SYNC_MODULES` | `services:Inventory,services:InventoryLedger` | gehostete Module |
| `SYNC_PEERS` | `billing,inventory,shipping` | erreichbare Systeme |
| `SYNC_PORT` | `8080` | Port |
| `SYNC_WAL` | `/tmp/wal.db` | Protokoll-Journal |
| `SYNC_STORE` | `/tmp/store.db` | durable Fach-Workspace |

## Vom Skelett zum fertigen Modul

Der schnellste Weg: Skelett generieren und Rümpfe füllen.

```bash
cd prototype
python3 -m txidl gen --kind server --package --out gen idl/inventory.txidl
```

Aus dem erzeugten `gen/inventory_server.py` nimmst du die Struktur und ergänzt
die Fachlogik:

```python
@system("INVENTORY")
class InventoryServer:
    @operation("ReserveStock")
    def reserve_stock(self, ctx: TxContext, order_id: str, sku: str, qty: int) -> dict:
        return ctx.resource.reserve_stock(ctx.tx_id, order_id, sku, qty)  # ← ergänzt
```

## Read-only Module

Bekannt ein Programm `sync NONE`, nimmt es **nicht** an 2PC teil: die Runtime
lässt das Stagen weg und antwortet direkt. Der Sync-Level steht am Programm im
Contract (Suffix `sync NONE`) und kann den System-Wert überschreiben:

```python
@system("INVENTORY")
class InventoryQuery:
    @operation("ReadStock")
    def read_stock(self, ctx: TxContext, sku: str) -> dict:
        return {"sku": sku, "available": _LAGER.get(sku, 0)}
```

Ein Programm mit `sync CONFIRM` quittiert durabel, rollt aber nicht zurück;
`sync 2PC` (der Default) ist der **Voll-Teilnehmer** an PREPARE/COMMIT. Details
in {doc}`14-beispiele`.

## Checkliste für ein neues Service-Programm

1. Contract: `system` + `operation` in einer `.txidl`.
2. `python3 -m txidl check idl/*.txidl`.
3. Klasse mit `@system("NAME")`, Methoden mit `@operation("Programm")`.
4. Bei `2PC`: Facharbeit über `ctx.resource` **stagen**.
5. Resource-Adapter mit `prepare`/`commit`/`rollback` bereitstellen
   (idempotent, durabel).
6. System starten: `build_service_node(...)` + `transport.register(...)`.
7. Im Container: `SYNC_ID` + `SYNC_MODULES` setzen.

Weiter: {doc}`10-aufrufen` – den Aufrufer schreiben.

# 14. Beispiele von A bis Z

Diese Seite folgt einer **Reise**: Erst werden ein paar Services
veröffentlicht, dann werden sie konsumiert – aus Sicht zweier Rollen.

```{list-table} Zwei Rollen
:header-rows: 1

* - Rolle
  - Tut
* - **Anbieter**
  - schreibt Contracts, implementiert die Service-Programme, startet und
    registriert die Systeme
* - **Konsument**
  - markiert im Portal, was er braucht, lädt den **fertigen** Stub und ruft
    darüber auf
```

Die Reise läuft **ohne** Docker, rein in-memory (die Container-Variante zeigt
{doc}`15-betrieb-docker`). Starte die Beispiele aus dem **Repo-Wurzelverzeichnis**
(`dpl_appc/`).

## Die Reise in fünf Schritten

```{list-table}
:header-rows: 1

* - #
  - Schritt
  - Rolle
  - Zeigt
* - 1
  - Contract schreiben
  - Anbieter
  - den Vertrag als Quelle der Wahrheit
* - 2
  - Service-Programm implementieren
  - Anbieter
  - `@system`/`@operation`, Facharbeit nur *stagen*
* - 3
  - Veröffentlichen & registrieren
  - Anbieter
  - Deployment (Katalog/Sync-Level/Peers) und die Live-Registrierung (`REGISTRY`)
* - 4
  - Portal: markieren & herunterladen
  - Konsument
  - **Contracts markieren → fertiges Stub-Paket (ZIP)**
* - 5
  - CLI schreiben (DPL + 2PC)
  - Konsument
  - `link(…)` über den Stub, `syncpoint()` als Klammer
```

Die Schritte 1–3 zeigt [journey_services.py](https://github.com/simplytest/amplex/blob/main/docs/examples/journey_services.py),
Schritte 4–5 zeigt [consumer_cli.py](https://github.com/simplytest/amplex/blob/main/docs/examples/consumer_cli.py).

## Schritt 1 – Contract schreiben (Anbieter)

Der Contract beschreibt **was** es gibt – nicht, wer es ausführt oder wo es
läuft. Ein System, sein Sync-Level, seine Programme:

```text
system INVENTORY {
  sync = 2PC
  operation ReserveStock(string orderId, string sku, int qty) -> StockReservation
  operation RecordMovement(string orderId, string sku, int qty) -> Movement
}
```

```bash
cd prototype
python3 -m txidl check idl/*.txidl
# idl/billing.txidl: OK – BILLING(1 Programme)
# idl/inventory.txidl: OK – INVENTORY(3 Programme)
# idl/shipping.txidl: OK – SHIPPING(1 Programme)
```

```{admonition} Ein System, mehrere Programme
:class: tip
`INVENTORY` hostet **drei** Programme (`ReserveStock`, `RecordMovement`,
`ReadStock`). Ein System ist ein *Teilnehmer* an der Transaktion – egal, wie
viele Module es hostet: ein Vote, ein gemeinsamer Rückweg.
```

## Schritt 2 – Service-Programm implementieren (Anbieter)

Die Fachlogik wird über `ctx.resource` (den duraben Fach-Workspace des Systems)
nur **gestaged** – angewendet erst bei COMMIT:

```python
@system("INVENTORY")
class Inventory:
    @operation("ReserveStock")
    def reserve_stock(self, ctx: TxContext, order_id: str, sku: str, qty: int) -> dict:
        return ctx.resource.reserve_stock(ctx.tx_id, order_id, sku, qty)
```

Die vollständige Fachlogik (inkl. `prepare`/`commit`/`rollback`) steht in
`prototype/services.py`; Details in {doc}`09-service-programme`.

## Schritt 3 – Veröffentlichen & registrieren (Anbieter)

Aus den Contracts wird das **Deployment** abgeleitet – der Katalog
(Programm → SYSID) und die Peer-Liste. Genau das erzeugt `txidl deploy` (siehe
{doc}`08-katalog`); hier ist es als Dictionary hinterlegt:

```python
CATALOG = {
    "ReserveStock": "inventory",
    "RecordMovement": "inventory",
    "ReadStock": "inventory",
    "CreateInvoice": "billing",
    "CreateShipment": "shipping",
}
```

Die Systeme werden gestartet und beim Transport **registriert**. Ein laufendes
System kann jederzeit Auskunft geben, **was** es tatsächlich hostet:

```bash
python3 docs/examples/journey_services.py
```

```text
Katalog (Programm -> SYSID, wie SYNC_CATALOG)
  ReserveStock     -> inventory
  RecordMovement   -> inventory
  ReadStock        -> inventory
  CreateInvoice    -> billing
  CreateShipment   -> shipping

Registrierung (live, REGISTRY): was hostet jedes System?
  inventory  INVENTORY  ReadStock, RecordMovement, ReserveStock
  billing    BILLING    CreateInvoice
  shipping   SHIPPING   CreateShipment
```

```{admonition} Soll und Ist
:class: note
Der **Katalog** sagt (Soll), welches System welches Programm *ausführen soll*.
Die **Registrierung** (`REGISTRY`) sagt (Ist), was ein laufendes System
*tatsächlich* hostet. Die Differenz ist **Drift** – sichtbar im Live-Panel der
Konfigurations-App ({doc}`16-konfiguration`).
```

## Schritt 4 – Portal: markieren & herunterladen (Konsument)

Jetzt wechselt die Rolle. Der Konsument will die Dienste **nutzen**, nicht ihre
gesamte Konfiguration kennen. Er startet das Portal:

```bash
cd prototype
python3 -m txidl web --idl idl --gen gen
# Konfigurations-UI: http://127.0.0.1:8088/
```

Im Abschnitt **„Client-Stub herunterladen"** **markiert** er genau die
Contracts, die er verwenden will, und klickt **„Paket herunterladen"**. Das
Portal erzeugt den Stub **serverseitig** und liefert ein **fertiges ZIP** – auf
dem Dev-Rechner muss nichts mehr generiert werden:

| Datei | Inhalt |
|-------|--------|
| `<stem>_client.py` | Client-Stub je markiertem Contract – eine Funktion pro Operation |
| `__init__.py` | Paketmarker – das Paket ist direkt importierbar |
| `deployment.env` | Katalog, Sync-Level und Peers der Auswahl (`SYNC_CATALOG`, `SYNC_LEVELS`, `SYNC_PEERS`) |
| `deployment.json` | dieselbe Ableitung als JSON |

Derselbe Download als HTTP-Aufruf:

```bash
curl -OJ 'http://127.0.0.1:8088/api/gen?names=inventory.txidl,billing.txidl'
# -> txidl-stubs.zip
```

Der Stub selbst ist denkbar dünn – er kennt **nur den Programmnamen**:

```python
async def reserve_stock(t: Transaction, order_id: str, sku: str, qty: int) -> StockReservation:
    """INVENTORY.ReserveStock: Aufruf über den Katalog (Programm -> System)."""
    return await t.link("ReserveStock", order_id=order_id, sku=sku, qty=qty)
```

```{admonition} Kein Ort im Stub
:class: important
Im Stub stehen **kein Host, kein Port, kein SYSID**. Die Orts-Auflösung
(`ReserveStock` → `inventory`) passiert zur Laufzeit über den Katalog. Das ist
die **Ort-Transparenz** von DPL: Der Aufrufer nennt ein Programm, nicht einen
Server.
```

## Schritt 5 – CLI schreiben: DPL + 2PC (Konsument)

Der Konsument schreibt mit dem heruntergeladenen Stub eine kleine CLI. Eine
Transaktion über drei Systeme, **eine** Klammer darum:

```python
from gen.inventory_client import reserve_stock, record_movement
from gen.billing_client import create_invoice
from gen.shipping_client import create_shipment
from txruntime import tx

async with tx.begin() as t:                 # die Klammer auf
    reservation = await reserve_stock(t, order_id="ORD-1", sku="SKU-1", qty=2)
    await record_movement(t, order_id="ORD-1", sku="SKU-1", qty=2)   # selbes System
    await create_invoice(t, order_id="ORD-1", amount=42.0)
    await create_shipment(t, order_id="ORD-1")
# sauberer Exit -> syncpoint() (PREPARE -> COMMIT)
# Ausnahme      -> rollback()   (nichts wird angewendet)
```

Lauffähig (in-memory statt Container):

```bash
python3 docs/examples/consumer_cli.py
```

```text
Bestand vorher: 10

== ORD-1 (COMMIT) ==
reservation: R-ORD-1 | invoice: INV-ORD-1 | shipment: SHP-ORD-1
Bestand: 8

== ORD-2 (Fachfehler -> ROLLBACK) ==
erwarteter Fachfehler: Fachregel verletzt
Bestand: 8 (unverändert)
```

**Was die zwei Aufrufarten bedeuten:**

- **DPL** ist der **Anruf**: `reserve_stock(…)` → `t.link("ReserveStock", …)`.
  Nur der Programmname; das Zielsystem kommt aus dem Katalog.
- **2PC** ist die **Klammer**: `syncpoint()` (bzw. `rollback()`). Sie entscheidet
  über *alle* beteiligten Systeme gemeinsam.

```{admonition} Der Merksatz
:class: tip
**APPC ist der Draht, DPL ist der Anruf, 2PC ist die Klammer darum.**
In diesem Produkt ist der „Draht" HTTP/JSON; DPL und 2PC sind das Eigentliche.
```

---

## Schnelle Beispiele

Die folgenden drei Beispiele liegen unter `docs/examples/` und laufen **ohne**
Docker, rein in-memory. Sie sind die kürzeste Form jedes Gedankens. Hinzu kommt
`app.py` in `prototype/` als Docker-Äquivalent.

```{list-table} Die Beispiele
:header-rows: 1

* - Datei
  - Zeigt
  - Neu darin
* - `hello_dpl.py`
  - ein System, ein Programm, ein Syncpoint
  - der kleinste Ende-zu-Ende-Aufruf
* - `read_only_dpl.py`
  - ein lesender Aufruf **ohne** Syncpoint
  - `sync NONE`
* - `order_demo.py`
  - **eine** Transaktion über **drei** Systeme
  - Staging, COMMIT/ROLLBACK/ServiceError
* - `app.py` (in `prototype/`)
  - dasselbe verteilt über Container
  - Docker (siehe {doc}`15-betrieb-docker`)
```

### Beispiel A – Hallo DPL

Das kleinstmögliche Ende-zu-Ende-Beispiel. Ein System `GREETER` hostet ein
Programm `Greet`.

```bash
python3 docs/examples/hello_dpl.py
```

```text
Antwort: Hallo, Welt! (tx=tx-b7155113)
Entscheidung: COMMIT
```

Der Kern in drei Teilen:

**1. Das Service-Programm**

```python
@system("GREETER")
class Greeter:
    @operation("Greet")
    def greet(self, ctx: TxContext, name: str) -> dict:
        return {"message": f"Hallo, {name}! (tx={ctx.tx_id})"}
```

**2. Das System starten** (Node bauen + beim Transport registrieren)

```python
_node, dispatch = build_service_node(
    "greeter", ["__main__:Greeter"],
    Wal(os.path.join(tmp, "greeter.db")),
    transport, resource=LocalResource(), retry_schedule=(0, 0, 0),
)
transport.register("greeter", dispatch)
```

**3. Aufrufen**

```python
t = Transaction(root, catalog={"Greet": "greeter"})
result = await t.link("Greet", name="Welt")     # Programm + Argument
decision = await t.syncpoint()                  # PREPARE -> COMMIT
```

```{admonition} Was man hier lernt
:class: tip
Der Aufrufer nennt **nur** `Greet`. Der Katalog (`{"Greet": "greeter"}`) löst
ihn zum System `greeter` auf. Der Syncpoint läuft darunter als `PREPARE` →
`COMMIT` – unsichtbar für die Anwendung.
```

Eine **JSON-Variante** desselben Aufbaus zeigt {doc}`10-aufrufen` (Web-Endpoint).

### Beispiel B – Read-only (ohne Syncpoint)

Ein Web-Endpoint möchte etwas nur **lesen**. Kein `PREPARE`, kein `COMMIT`, kein
Staging.

```bash
python3 docs/examples/read_only_dpl.py
```

```text
Antwort (read-only): {'sku': 'SKU-1', 'available': 10}
```

```python
@system("INVENTORY")
class InventoryQuery:
    @operation("ReadStock")
    def read_stock(self, ctx: TxContext, sku: str) -> dict:
        return {"sku": sku, "available": _LAGER.get(sku, 0)}

# ...

t = Transaction(
    root,
    catalog={"ReadStock": "inventory"},
    sync_levels={"ReadStock": "NONE"},   # kein 2PC-Teilnehmer
)
result = await t.link("ReadStock", sku="SKU-1")   # nur der CALL
# KEIN syncpoint(): nichts zu committen
```

```{admonition} Was man hier lernt
:class: tip
`sync NONE` und `sync 2PC` nutzen **denselben** Draht (`CALL`). Der Unterschied
ist allein der Syncpoint: `NONE` tritt gar nicht erst bei, `2PC` ist
Voll-Teilnehmer, `CONFIRM` quittiert durabel ohne Rückroll. Lesende Programme
stagen nichts – sie antworten direkt.
```

### Beispiel C – Bestellung über drei Systeme

Das umfangreichste In-Memory-Beispiel: **eine** Transaktion über **drei** Systeme
mit drei Ausgängen. Dieselbe Logik wie `prototype/app.py`.

```bash
python3 docs/examples/order_demo.py
```

```text
Bestand vorher: 10

== ORD-1 (COMMIT) ==
reservation: R-ORD-1 | invoice: INV-ORD-1 | shipment: SHP-ORD-1
Bestand: 8

== ORD-2 (Fachfehler -> ROLLBACK) ==
erwarteter Fachfehler: Fachregel verletzt
Bestand: 8 (unverändert)

== ORD-3 (zu wenig Bestand -> ServiceError) ==
erwarteter Servicefehler: ValueError: Bestand zu klein für SKU-1: 8 < 999
Bestand: 8 (unverändert)
```

**Der Aufbau:** drei Systeme, wobei `inventory` **zwei** Module hostet:

```python
MODULES = {
    "inventory": ["services:Inventory", "services:InventoryLedger"],
    "billing":   ["services:Billing"],
    "shipping":  ["services:Shipping"],
}
CATALOG = {
    "ReserveStock": "inventory",
    "RecordMovement": "inventory",     # zwei 2PC-Programme, EIN System
    "CreateInvoice": "billing",
    "CreateShipment": "shipping",
}
```

**Die drei Ausgänge und was sie zeigen:**

| Fall | Auslöser | Ergebnis |
|------|----------|----------|
| ORD-1 | sauberer Durchlauf | `COMMIT` → Bestand 10 → 8 |
| ORD-2 | Fachregel verletzt **vor** dem Syncpoint | `ROLLBACK` → Bestand unverändert |
| ORD-3 | zu wenig Bestand schon beim Aufruf | `ServiceError` → nichts passiert |

```{admonition} Der wichtigste Punkt
:class: important
In allen drei Fällen bleibt der Bestand **konsistent**: entweder sinkt er (10→8)
oder er bleibt. Es gibt **keinen** halben Zustand – kein „Lager schon reduziert,
Rechnung fehlt". Genau das ist der Zweck der Transaktionsklammer.
```

### Die Beispiele selbst anschauen

Alle sind kompakt und kommentiert – lies sie als Ganzes:

- [journey_services.py](https://github.com/simplytest/amplex/blob/main/docs/examples/journey_services.py) – die drei Systeme veröffentlichen
- [consumer_cli.py](https://github.com/simplytest/amplex/blob/main/docs/examples/consumer_cli.py) – die CLI mit Stub (DPL + 2PC)
- [hello_dpl.py](https://github.com/simplytest/amplex/blob/main/docs/examples/hello_dpl.py)
- [read_only_dpl.py](https://github.com/simplytest/amplex/blob/main/docs/examples/read_only_dpl.py)
- [order_demo.py](https://github.com/simplytest/amplex/blob/main/docs/examples/order_demo.py)

Alle machen denselben Trick importierbar:

```python
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "prototype"))
```

– deshalb muss man sie aus dem **Repo-Wurzelverzeichnis** starten.

Weiter: {doc}`15-betrieb-docker` – dasselbe über echte Container.

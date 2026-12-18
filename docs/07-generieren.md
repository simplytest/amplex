# 7. Generieren: Stubs, Skelett, Deployment

Aus dem Contract erzeugt das CLI-Werkzeug `txidl` alles, was man sonst von Hand
schreiben müsste. Es gibt genau **drei** Unterbefehle:

```bash
python3 -m txidl check  <files>     # nur parsen (Syntaxprüfung)
python3 -m txidl gen    <files>     # Client-Stub und/oder Server-Skelett
python3 -m txidl deploy <files>     # Katalog + Peer-Liste (Deployment)
```

Wir schauen uns `gen` und `deploy` genau an.

## `gen` – Stubs und Skelett

```bash
python3 -m txidl gen --kind client --package --out gen idl/*.txidl
```

| Option | Bedeutung | Default |
|--------|-----------|---------|
| `--lang` | Zielsprache (aktuell nur `python`) | `python` |
| `--kind` | `client` \| `server` \| `all` | `all` |
| `--out` | Ausgabeverzeichnis | `.` |
| `--package` | markiert `--out` als Python-Paket (schreibt `__init__.py`) | aus |

Aus jeder `foo.txidl` entstehen `foo_client.py` (Client-Stub) und/oder
`foo_server.py` (Server-Skelett).

### Der Client-Stub

Der Stub ist eine **ortsunabhängige** Aufruf-Funktion je Operation – plus ein
`TypedDict` je Vertragstyp:

```python
class StockReservation(TypedDict):
    orderId: str
    sku: str
    quantity: int
    reservationId: str


async def reserve_stock(t: Transaction, order_id: str, sku: str, qty: int) -> StockReservation:
    """INVENTORY.ReserveStock: Aufruf über den Katalog (Programm -> System)."""
    return await t.link("ReserveStock", order_id=order_id, sku=sku, qty=qty)
```

Zwei Binding-Regeln (Python):

1. **Operations- und Parameternamen** werden in `snake_case` gebunden
   (`ReserveStock` → `reserve_stock`, `orderId` → `order_id`) – und genauso auf
   den Draht gelegt.
2. **Felder von `message`/`state`** bleiben **verbatim** (`orderId`, nicht
   `order_id`) – sie sind die Wire-Schema-Namen des Ergebnis-Payloads.

```{admonition} Der Stub kennt keinen Ort
:class: important
Kein Host, kein Port, kein SYSID – nur `t.link("ReserveStock", …)`. *Welches*
System das Programm ausführt, entscheidet der Katalog zur Laufzeit (Kapitel
{doc}`08-katalog`). Dieselbe Anwendung läuft dadurch lokal oder verteilt, ohne
Änderung.
```

### Das Server-Skelett

```bash
python3 -m txidl gen --kind server --out gen idl/billing.txidl
```

Aus `billing.txidl` wird `gen/billing_server.py`:

```python
# AUTO-GENERATED – nicht editieren. Erzeugt von `txidl`.
# Binding: Python (Server-Skeleton). Fachlogik in den Rümpfen ergänzen.
from __future__ import annotations

from txruntime import TxContext, operation, system


@system("BILLING")
class BillingServer:
    """Skeleton für System BILLING (sync=2PC, mode=call, timeout=5s). …"""

    @operation("CreateInvoice")
    def create_invoice(self, ctx: TxContext, order_id: str, amount: float) -> dict:
        raise NotImplementedError("CreateInvoice")
```

Das Skelett gibt dir die **Struktur** (`@system`/`@operation`, richtige
Signaturen). Die **Fachlogik** füllst du in die Rümpfe ein – siehe
{doc}`09-service-programme`.

```{admonition} Warum wird der Server nicht voll generiert?
:class: note
„Welche Klasse ein Programm implementiert" ist eine **Implementierungsfrage**,
kein Teil des Vertrags. Der Generator liefert daher nur das Gerüst; den Rest
schreibst du. Das ist bewusst so (IDL-Vertrag §5.2).
```

### `--package`

Setzt man `--package`, wird im `--out`-Verzeichnis ein `__init__.py` abgelegt,
damit der Ordner als Python-Paket importierbar ist (`from gen.billing_client
import create_invoice`).

## `deploy` – der Katalog

`deploy` fasst **alle** übergebenen Contracts zu **einem** Deployment zusammen
(Union über alle Systeme) und leitet daraus ab:

- den **Katalog** (Programm → SYSID),
- die **Sync-Level** je Programm (`NONE`, `CONFIRM`, `2PC`),
- die **Programme je System** (was hostet ein System), und
- die **Peer-Liste** (alle SYSIDs).

```bash
python3 -m txidl deploy --format json --out gen idl/*.txidl
cat gen/deployment.json
```

```json
{
  "catalog": {
    "CreateInvoice": "billing",
    "ReserveStock": "inventory",
    "RecordMovement": "inventory",
    "ReadStock": "inventory",
    "CreateShipment": "shipping"
  },
  "sync_levels": {
    "CreateInvoice": "2PC",
    "ReserveStock": "2PC",
    "RecordMovement": "2PC",
    "ReadStock": "NONE",
    "CreateShipment": "2PC"
  },
  "systems": {
    "billing": ["CreateInvoice"],
    "inventory": ["ReserveStock", "RecordMovement", "ReadStock"],
    "shipping": ["CreateShipment"]
  },
  "peers": ["billing", "inventory", "shipping"]
}
```

Als Umgebungsvariablen (`--format env`, der Default):

```bash
SYNC_CATALOG=CreateInvoice=billing,ReserveStock=inventory,RecordMovement=inventory,ReadStock=inventory,CreateShipment=shipping
SYNC_LEVELS=CreateInvoice=2PC,ReserveStock=2PC,RecordMovement=2PC,ReadStock=NONE,CreateShipment=2PC
SYNC_PEERS=billing,inventory,shipping
```

```{admonition} Deployment ist deterministisch
:class: note
Die Reihenfolge ist stabil (nach SYSID, dann Contract-Reihenfolge). Die
generierten Artefakte ändern sich also nicht, nur weil du die Dateien in anderer
Reihenfolge übergibst.
```

## Was `deploy` **nicht** erzeugt – und warum

`SYNC_MODULES` (welche **Klasse** ein Programm implementiert) steht **nicht** in
der generierten Deployment-Datei. Das ist Absicht:

```{admonition} Vertragsableitung ≠ Bindung
:class: warning
- **Vertrag** (aus der IDL): Katalog, Sync-Level, Programme je System, Peers.
- **Bindung** (Handarbeit): welche Python-Klasse ein Programm implementiert
  (`SYNC_MODULES`). Das ist Implementierung, kein Vertrag.
```

Den vollständigen Bauplan bekommst du so:

```text
.txidl  ──check──▶  Syntax ok
        ──gen──▶    gen/<name>_client.py  +  gen/<name>_server.py
        ──deploy──▶ gen/deployment.env | deployment.json  (Katalog + Sync-Level + Peers)
```

## Die Pipeline im Bild

```mermaid
flowchart LR
    A[".txidl<br/>Contract"] --> P["Parser (txidl)"]
    P --> IR["IR<br/>(sprachneutral)"]
    IR --> GC["Client-Stub"]
    IR --> GS["Server-Skelett"]
    IR --> DP["Deployment<br/>Katalog + Sync-Level + Peers"]
```

## Kommandos zum Kopieren

```bash
cd prototype

# 1. prüfen
python3 -m txidl check idl/*.txidl

# 2. Aufrufer-Seite generieren (Paket `gen`)
python3 -m txidl gen --kind client --package --out gen idl/*.txidl

# 3. (optional) Server-Skelett zum Weiterbauen
python3 -m txidl gen --kind server --package --out gen idl/*.txidl

# 4. Deployment ableiten
python3 -m txidl deploy --format env --out gen idl/*.txidl
```

Weiter: {doc}`08-katalog` – wie der Katalog zur Laufzeit benutzt wird.

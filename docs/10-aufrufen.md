# 10. Aufrufen: den Aufrufer schreiben

Jetzt die andere Seite: die **Anwendung**, die Programme aufruft. Sie ist der
**Wurzel-Koordinator** der Transaktion und sendet nur – sie braucht keinen
eigenen Server. Dieses Kapitel zeigt jede Form des Aufrufs, vom kleinsten bis
zum Web-Endpoint.

## Die kleinste Form

```python
import asyncio
from txruntime import Transaction, root_node

async def main():
    root = root_node()                      # Wurzel-Koordinator (liest die Umwelt)
    t = Transaction(root, catalog={"Greet": "greeter"})
    result = await t.link("Greet", name="Welt")   # Programm + Argumente
    decision = await t.syncpoint()               # PREPARE -> COMMIT/ROLLBACK
    print(result, decision)

asyncio.run(main())
```

- `link("Greet", name="Welt")` – der einzige Aufruf, den du brauchst.
  **Kein** Host, **kein** Port, **kein** SYSID – nur der **Programmname** und die
  Parameter. Der Katalog löst den Namen zum System auf.
- `syncpoint()` – entscheidet über **alle** beteiligten Systeme.

## Die Transaktionsklammer: `async with`

Für echte Anwendungen ist der Kontextmanager bequemer – er verbindet die
Klammer mit der Fehlerbehandlung:

```python
from txruntime import tx

async def place_order(order_id, sku, qty, amount):
    async with tx.begin() as t:                       # Klammer auf
        await t.link("ReserveStock", order_id=order_id, sku=sku, qty=qty)
        await t.link("CreateInvoice", order_id=order_id, amount=amount)
        await t.link("CreateShipment", order_id=order_id)
    # sauberer Ausstieg                                 # Klammer zu -> COMMIT
```

Die Semantik von `async with tx.begin()`:

| Ausstieg | Was passiert |
|----------|--------------|
| **kein** Fehler | `syncpoint()` → `PREPARE` → `COMMIT` |
| **Ausnahme** | `rollback()` → alles Vorgemerkte wird verworfen |

```{admonition} Eine Klammer, ein Syncpoint
:class: note
`async with tx.begin()` öffnet die Transaktionsklammer. Der saubere Ausstieg löst
`syncpoint()` aus (`PREPARE` → `COMMIT`); eine Ausnahme löst `rollback()` aus –
und alle vorgemerkten Änderungen werden über **alle** beteiligten Systeme
verworfen.
```

## Read-only: ohne Syncpoint

Muss nichts geschrieben werden, lässt man den Syncpoint einfach weg. Der Aufruf
ist dann ein reiner Request/Response:

```python
from txruntime import Transaction, root_node

t = Transaction(
    root_node(),
    catalog={"ReadStock": "inventory"},
    sync_levels={"ReadStock": "NONE"},   # kein 2PC-Teilnehmer
)
result = await t.link("ReadStock", sku="SKU-1")
print(result)         # {'sku': 'SKU-1', 'available': 10}
# KEIN syncpoint() – es gibt nichts zu committen.
```

Das ist der Unterschied zwischen `sync NONE` (Lesen) und `sync 2PC` (Schreiben):
derselbe Draht (`CALL`), nur ohne Syncpoint – und `NONE` tritt gar nicht erst
als 2PC-Teilnehmer bei.

## Generierte Stubs statt roher Namen

Statt `t.link("ReserveStock", …)` nimmst du den **generierten** Stub – typisiert
und mit sprechenden Parameternamen:

```python
from gen.inventory_client import reserve_stock, record_movement
from gen.billing_client import create_invoice
from gen.shipping_client import create_shipment
from txruntime import tx

async def place_order(order_id, sku, qty, amount):
    async with tx.begin() as t:
        reservation = await reserve_stock(t, order_id, sku, qty)
        await record_movement(t, order_id, sku, qty)
        invoice = await create_invoice(t, order_id, amount)
        shipment = await create_shipment(t, order_id)
    return reservation, invoice, shipment
```

Der Stub ruft intern genau `t.link("ReserveStock", …)` auf – nichts Magisches,
nur Bequemlichkeit und Typprüfung.

## Aufruf über Programmnamen: Regeln

- Der Programmname muss **exakt** dem `operation`-Namen im Contract entsprechen
  (Groß-/Kleinschreibung!).
- Die Argumentnamen entsprechen den Contract-Parametern (im Stub `snake_case`,
  auf dem Draht wie im Contract gebunden).
- Das Ergebnis ist der `result`-Payload (typischerweise ein Dict).
- Ist der Programmname dem Katalog unbekannt: `ServiceError: kein System für
  Programm '…' bekannt`.

## Fehlerbehandlung

Es gibt drei Sorten von Fehlern:

| Fehler | Wo | Wirkung |
|--------|----|---------|
| `ServiceError` | beim `link` | Fachfehler im Service → die Operation hat **nichts** getan |
| eigene Ausnahme | im `async with` | sauberer Abbruch → `ROLLBACK` über alle |
| Transportfehler | unter der Haube | wird retryt/eskaliert (siehe Timeout-Policy) |

```python
from txruntime import ServiceError, tx

async with tx.begin() as t:
    res = await t.link("ReserveStock", order_id="ORD-9", sku="SKU-1", qty=999)
# -> ServiceError: ValueError: Bestand zu klein für SKU-1: …
# Die Transaktion ist damit abgebrochen; nichts wurde angewendet.
```

## Web-Endpoint: eine read-only Funktion aufrufen

Ein häufiger Fall: Ein HTTP-Endpoint soll eine **lesende** Funktion aus einem
anderen Programm aufrufen. Parameter gehen als `args` in den `CALL`-Envelope;
die Antwort ist der `result`-Payload.

```python
# Beispiel mit FastAPI – jedes Web-Framework funktioniert analog.
from fastapi import FastAPI, HTTPException
from txruntime import ServiceError, Transaction, root_node

app = FastAPI()

@app.get("/stock/{sku}")
async def stock(sku: str):
    # Read-only: nur link(), kein syncpoint()
    t = Transaction(
        root_node(),
        catalog={"ReadStock": "inventory"},
        sync_levels={"ReadStock": "NONE"},
    )
    try:
        result = await t.link("ReadStock", sku=sku)
    except ServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return result          # {'sku': 'SKU-1', 'available': 10}
```

```{admonition} Parametertausch & Payload
:class: important
- **Parameter** werden als benannte `args` übergeben: `link("ReadStock",
  sku=sku)` → auf dem Draht `{"operation":"ReadStock","args":{"sku":"SKU-1"}}`.
- **Ergebnis** ist `{"result": …}`; der Stub/`link` gibt direkt den Inhalt
  zurück.
- **Lesend** heißt: **kein** `syncpoint()`. Für einen schreibenden Endpoint
  nimmst du `async with tx.begin() as t:` und rufst am Ende `syncpoint()` (bzw.
  verlässt den Block sauber).
```

Mehr Detail zum Envelope in {doc}`18-referenz`.

## Alles zusammen: die Bestell-Demo

Das vollständige Beispiel liegt in `docs/examples/order_demo.py` – eine
Transaktion über drei Systeme, in-memory ausführbar:

```bash
python3 docs/examples/order_demo.py
```

```text
Bestand vorher: 10
== ORD-1 (COMMIT) ==            → Bestand: 8
== ORD-2 (Fachfehler -> ROLLBACK) ==   → Bestand: 8 (unverändert)
== ORD-3 (zu wenig Bestand -> ServiceError) == → Bestand: 8 (unverändert)
```

Im Docker-Verbund ist es `prototype/app.py` – derselbe Code, nur gegen echte
Container (siehe {doc}`15-betrieb-docker`).

```{admonition} Der Aufrufer kennt keine Topologie
:class: tip
`place_order` weiß **nicht**, dass es drei Systeme sind, noch wo sie liegen. Es
ruft drei Programmnamen auf. Läuft alles auf einem Rechner oder verteilt über
drei Container – der Anwendungscode bleibt identisch.
```

Weiter: {doc}`14-beispiele` mit allen Beispielen im Detail.

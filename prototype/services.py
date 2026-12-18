"""Die 'User'-Fachlogik: drei Systeme, ein System mit zwei Modulen.

Der frühere Demo-Zustand (Modul-Globals + `ctx.on_rollback`) ist einem echten
**Fachadapter** gewichen: Ein `Workspace` je System hält den festgeschriebenen
Zustand *und* einen **duraben, temporären Workspace** (SQLite). Die Facharbeit
wird dort nur *gestaged* – **nicht angewendet** –, bis die Runtime per COMMIT
entscheidet (Spec §5, Phase 0: „reservieren/sperren, **nicht** anwenden").

Der Workspace ist zugleich der 2PC-**Resource-Adapter** des Systems:

- `prepare(tx_id)`  – prüft die Ausführbarkeit erneut und setzt die Sperre
                      (durable `ws_prepared`-Marker); `False` -> `VOTE_ABORT`.
- `commit(tx_id)`   – wendet die gestageten Änderungen **atomar** an (ein fsync).
- `rollback(tx_id)` – verwirft die gestageten Änderungen.

`commit`/`rollback` sind idempotent und hängen nicht von In-Memory-Zustand ab –
sie funktionieren damit auch nach einem Neustart (Recovery). `INVENTORY` hostet
zwei Module (`Inventory` + `InventoryLedger`): sie teilen sich **denselben**
Workspace – ein Teilnehmer, ein Vote, ein gemeinsamer Rückweg.

Hinweis: Jedes System läuft in einem eigenen Container, d. h. jede Datei-Instanz
hat ihren eigenen Workspace. `snapshot()` liefert deshalb nur den *lokalen*
Zustand des jeweiligen Systems.
"""
from __future__ import annotations

import json
import sqlite3
import time

from txruntime import TxContext, operation, system

# --- Schema: festgeschriebener Zustand + temporärer Workspace -------------
_SCHEMA = """
CREATE TABLE IF NOT EXISTS stock (
  sku TEXT PRIMARY KEY,
  qty INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS invoices (
  invoice_id TEXT PRIMARY KEY, amount REAL, status TEXT
);
CREATE TABLE IF NOT EXISTS shipments (
  shipment_id TEXT PRIMARY KEY, carrier TEXT, status TEXT
);
CREATE TABLE IF NOT EXISTS movements (
  movement_id TEXT PRIMARY KEY, order_id TEXT, sku TEXT, qty INTEGER, kind TEXT
);

-- temporärer Workspace: gestagete, noch NICHT angewendete Operationen
CREATE TABLE IF NOT EXISTS ws_op (
  tx_id TEXT NOT NULL, seq INTEGER NOT NULL, op TEXT NOT NULL, args TEXT NOT NULL,
  PRIMARY KEY (tx_id, seq)
);
-- PREPARE-Marker (reserviert/gesperrt): überlebt einen Neustart
CREATE TABLE IF NOT EXISTS ws_prepared (
  tx_id TEXT PRIMARY KEY, prepared_at REAL NOT NULL
);
"""

_SEED = (("SKU-1", 10), ("SKU-2", 1))


class Workspace:
    """Durabler Fach-Workspace eines Systems – zugleich 2PC-Resource-Adapter.

    Eine Instanz pro System (`SYNC_STORE`, Default `/tmp/store.db`). Alle Module
    des Systems teilen sie sich, damit sie gemeinsam einmal abstimmen.
    """

    def __init__(self, path: str) -> None:
        self._db = sqlite3.connect(path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")  # fsync bei jedem Commit
        self._db.executescript(_SCHEMA)
        self._db.commit()
        if self._db.execute("SELECT COUNT(*) FROM stock").fetchone()[0] == 0:
            self._db.executemany("INSERT INTO stock(sku, qty) VALUES(?,?)", _SEED)
            self._db.commit()

    # ===================== Staging (Phase 0): nur vormerken ===============
    def reserve_stock(self, tx_id: str, order_id: str, sku: str, qty: int) -> dict:
        available = self._available(sku, tx_id)
        if available < qty:
            raise ValueError(f"Bestand zu klein für {sku}: {available} < {qty}")
        self._stage(tx_id, "ReserveStock",
                    {"orderId": order_id, "sku": sku, "qty": qty})
        return {"orderId": order_id, "sku": sku, "quantity": qty,
                "reservationId": f"R-{order_id}"}

    def record_movement(self, tx_id: str, order_id: str, sku: str, qty: int) -> dict:
        movement = {"movementId": f"MOV-{order_id}", "orderId": order_id,
                    "sku": sku, "qty": qty, "type": "OUT"}
        self._stage(tx_id, "RecordMovement", movement)
        return movement

    def create_invoice(self, tx_id: str, order_id: str, amount: float) -> dict:
        invoice = {"invoiceId": f"INV-{order_id}", "amount": amount, "status": "OPEN"}
        self._stage(tx_id, "CreateInvoice", invoice)
        return invoice

    def create_shipment(self, tx_id: str, order_id: str) -> dict:
        shipment = {"shipmentId": f"SHP-{order_id}", "carrier": "DHL", "status": "READY"}
        self._stage(tx_id, "CreateShipment", shipment)
        return shipment

    def read_stock(self, sku: str) -> dict:
        """Nur lesend (`sync NONE` im Contract): freien Bestand ansehen.

        Kein Staging, keine Wirkung – der Aufruf ist **kein** 2PC-Teilnehmer.
        """
        return {"sku": sku, "available": self._available(sku, "")}

    def _stage(self, tx_id: str, op: str, payload: dict) -> None:
        """Operation durabel vormerken – der festgeschriebene Zustand bleibt unberührt."""
        seq = self._db.execute(
            "SELECT COALESCE(MAX(seq), 0) + 1 FROM ws_op WHERE tx_id=?", (tx_id,)
        ).fetchone()[0]
        self._db.execute(
            "INSERT INTO ws_op(tx_id, seq, op, args) VALUES(?,?,?,?)",
            (tx_id, seq, op, json.dumps(payload)),
        )
        self._db.commit()  # fsync: die Vormerkung übersteht einen Crash

    def _available(self, sku: str, tx_id: str) -> int:
        """Frei verfügbar: festgeschrieben minus fremde (gesperrte) und eigene Reservierungen."""
        row = self._db.execute("SELECT qty FROM stock WHERE sku=?", (sku,)).fetchone()
        available = row[0] if row else 0
        rows = self._db.execute(
            "SELECT o.tx_id, o.args, p.tx_id IS NOT NULL "  # 1 = bereits gesperrt
            "FROM ws_op o LEFT JOIN ws_prepared p ON o.tx_id = p.tx_id "
            "WHERE o.op = 'ReserveStock'"
        ).fetchall()
        for tx, args, locked in rows:
            payload = json.loads(args)
            if payload["sku"] != sku:
                continue
            if tx == tx_id:
                available -= payload["qty"]          # eigene Vormerkung
            elif locked:
                available -= payload["qty"]          # fremde Sperre
        return available

    # ===================== 2PC-Resource-Adapter ==========================
    def prepare(self, tx_id: str) -> bool:
        """Ausführbarkeit erneut prüfen und Sperre setzen (Spec §5, Phase 1)."""
        rows = self._db.execute(
            "SELECT op, args FROM ws_op WHERE tx_id=? ORDER BY seq", (tx_id,)
        ).fetchall()
        for op, args in rows:
            if op == "ReserveStock":
                payload = json.loads(args)
                if self._available(payload["sku"], tx_id) < 0:
                    return False  # nicht mehr ausführbar -> VOTE_ABORT
        self._db.execute(
            "INSERT OR REPLACE INTO ws_prepared(tx_id, prepared_at) VALUES(?,?)",
            (tx_id, time.time()),
        )
        self._db.commit()
        return True

    def commit(self, tx_id: str) -> None:
        """Gestagete Änderungen anwenden und Workspace räumen – atomar und idempotent."""
        with self._db:  # eine Transaktion: anwenden + räumen, ein fsync
            rows = self._db.execute(
                "SELECT op, args FROM ws_op WHERE tx_id=? ORDER BY seq", (tx_id,)
            ).fetchall()
            for op, args in rows:
                self._apply(op, json.loads(args))
            self._db.execute("DELETE FROM ws_op WHERE tx_id=?", (tx_id,))
            self._db.execute("DELETE FROM ws_prepared WHERE tx_id=?", (tx_id,))

    def rollback(self, tx_id: str) -> None:
        """Gestagete Änderungen verwerfen und Sperre freigeben – idempotent."""
        with self._db:
            self._db.execute("DELETE FROM ws_op WHERE tx_id=?", (tx_id,))
            self._db.execute("DELETE FROM ws_prepared WHERE tx_id=?", (tx_id,))

    def _apply(self, op: str, payload: dict) -> None:
        if op == "ReserveStock":
            self._db.execute("UPDATE stock SET qty = qty - ? WHERE sku = ?",
                             (payload["qty"], payload["sku"]))
        elif op == "RecordMovement":
            self._db.execute(
                "INSERT OR REPLACE INTO movements"
                "(movement_id, order_id, sku, qty, kind) VALUES(?,?,?,?,?)",
                (payload["movementId"], payload["orderId"], payload["sku"],
                 payload["qty"], payload["type"]),
            )
        elif op == "CreateInvoice":
            self._db.execute(
                "INSERT OR REPLACE INTO invoices(invoice_id, amount, status) VALUES(?,?,?)",
                (payload["invoiceId"], payload["amount"], payload["status"]),
            )
        elif op == "CreateShipment":
            self._db.execute(
                "INSERT OR REPLACE INTO shipments(shipment_id, carrier, status) VALUES(?,?,?)",
                (payload["shipmentId"], payload["carrier"], payload["status"]),
            )
        else:
            raise ValueError(f"unbekannte Operation im Workspace: {op}")

    # ===================== Demo-Sicht ====================================
    def snapshot(self) -> dict:
        """Nur Demo: den *festgeschriebenen* Zustand des Systems ansehen."""
        return {
            "stock": {sku: qty for sku, qty in
                      self._db.execute("SELECT sku, qty FROM stock")},
            "invoices": {i: {"invoiceId": i, "amount": a, "status": s} for i, a, s in
                         self._db.execute("SELECT invoice_id, amount, status FROM invoices")},
            "shipments": {s: {"shipmentId": s, "carrier": c, "status": st} for s, c, st in
                          self._db.execute("SELECT shipment_id, carrier, status FROM shipments")},
            "movements": {m: {"orderId": o, "sku": sku, "qty": q, "type": k}
                          for m, o, sku, q, k in self._db.execute(
                              "SELECT movement_id, order_id, sku, qty, kind FROM movements")},
        }


@system("INVENTORY")
class Inventory:
    """Ware reservieren – tentativ: erst COMMIT schreibt den Bestand fort."""

    @operation("ReserveStock")
    def reserve_stock(self, ctx: TxContext, order_id: str, sku: str, qty: int) -> dict:
        return ctx.resource.reserve_stock(ctx.tx_id, order_id, sku, qty)

    @operation("ReadStock")
    def read_stock(self, ctx: TxContext, sku: str) -> dict:
        """Nur lesend (`sync NONE`): keine Fachwirkung – kein 2PC-Teilnehmer."""
        return ctx.resource.read_stock(sku)


@system("INVENTORY")
class InventoryLedger:
    """Zweites Modul **desselben** Systems: protokolliert die Warenbewegung."""

    @operation("RecordMovement")
    def record_movement(self, ctx: TxContext, order_id: str, sku: str, qty: int) -> dict:
        return ctx.resource.record_movement(ctx.tx_id, order_id, sku, qty)


@system("BILLING")
class Billing:
    @operation("CreateInvoice")
    def create_invoice(self, ctx: TxContext, order_id: str, amount: float) -> dict:
        return ctx.resource.create_invoice(ctx.tx_id, order_id, amount)


@system("SHIPPING")
class Shipping:
    @operation("CreateShipment")
    def create_shipment(self, ctx: TxContext, order_id: str) -> dict:
        return ctx.resource.create_shipment(ctx.tx_id, order_id)

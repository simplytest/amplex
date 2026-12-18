"""Bestell-Demo in-memory – EINE Transaktion über DREI Systeme (ohne Docker).

Dieselbe Anwendung wie `prototype/app.py`, aber vollständig im Speicher: die drei
Fach-Systeme aus `prototype/services.py` werden gestartet, die Bestellung läuft
über den generierten Aufrufweg (`link`), und man sieht drei Ausgänge:

  1. ORD-1: sauberer Durchlauf            -> COMMIT (Bestand sinkt)
  2. ORD-2: Fachregel verletzt            -> ROLLBACK (nichts passiert)
  3. ORD-3: zu wenig Bestand              -> ServiceError (nichts passiert)

Ausführen:  python3 docs/examples/order_demo.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "prototype"))

from services import Workspace  # noqa: E402
from syncpoint import InMemoryTransport, Node, Wal  # noqa: E402
from txruntime import ServiceError, Transaction, build_service_node  # noqa: E402

# Ein System hostet mehrere Module -> ein Teilnehmer, ein Vote.
MODULES = {
    "inventory": ["services:Inventory", "services:InventoryLedger"],
    "billing": ["services:Billing"],
    "shipping": ["services:Shipping"],
}
CATALOG = {
    "ReserveStock": "inventory",
    "RecordMovement": "inventory",
    "CreateInvoice": "billing",
    "CreateShipment": "shipping",
}


async def place_order(root: Node, order_id: str, sku: str, qty: int, amount: float,
                      *, force_fail: bool = False):
    t = Transaction(root, catalog=CATALOG)
    reservation = await t.link("ReserveStock", order_id=order_id, sku=sku, qty=qty)
    await t.link("RecordMovement", order_id=order_id, sku=sku, qty=qty)   # selbes System
    invoice = await t.link("CreateInvoice", order_id=order_id, amount=amount)
    shipment = await t.link("CreateShipment", order_id=order_id)
    if force_fail:                       # -> Rollback über alle Systeme
        await t.rollback()
        raise RuntimeError("Fachregel verletzt")
    await t.syncpoint()                  # PREPARE -> COMMIT über alle drei
    return reservation, invoice, shipment


async def main() -> None:
    tmp = tempfile.mkdtemp(prefix="order-demo-")
    transport = InMemoryTransport()
    stores: dict[str, Workspace] = {}

    for sysid, specs in MODULES.items():
        store = Workspace(os.path.join(tmp, f"{sysid}-store.db"))
        stores[sysid] = store
        _node, dispatch = build_service_node(
            sysid, specs, Wal(os.path.join(tmp, f"{sysid}-wal.db")),
            transport, resource=store, retry_schedule=(0, 0, 0),
        )
        transport.register(sysid, dispatch)

    root = Node("CALLER", Wal(os.path.join(tmp, "caller.db")), transport,
                retry_schedule=(0, 0, 0))

    def stock() -> int:
        return stores["inventory"].snapshot()["stock"]["SKU-1"]

    print("Bestand vorher:", stock())

    print("\n== ORD-1 (COMMIT) ==")
    res, inv, ship = await place_order(root, "ORD-1", "SKU-1", 2, 42.0)
    print("reservation:", res["reservationId"], "| invoice:", inv["invoiceId"],
          "| shipment:", ship["shipmentId"])
    print("Bestand:", stock())

    print("\n== ORD-2 (Fachfehler -> ROLLBACK) ==")
    try:
        await place_order(root, "ORD-2", "SKU-1", 2, 42.0, force_fail=True)
    except RuntimeError as exc:
        print("erwarteter Fachfehler:", exc)
    print("Bestand:", stock(), "(unverändert)")

    print("\n== ORD-3 (zu wenig Bestand -> ServiceError) ==")
    try:
        await place_order(root, "ORD-3", "SKU-1", 999, 42.0)
    except ServiceError as exc:
        print("erwarteter Servicefehler:", exc)
    print("Bestand:", stock(), "(unverändert)")

    print("\n== Zustand inventory ==")
    print(json.dumps(stores["inventory"].snapshot(), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())

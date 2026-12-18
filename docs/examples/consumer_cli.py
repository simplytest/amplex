"""A-Z-Reise, Konsumentenseite: eine kleine CLI, die den Stub nutzt (Schritte 4–5).

Der Entwickler hat im Portal seine Contracts **markiert** und das **fertige
Paket** heruntergeladen (Client-Stubs + `deployment.env`). Hier nutzt er genau
diesen Stub – ohne Host, Port oder SYSID zu kennen:

- **DPL** – der Aufruf über den Katalog: `reserve_stock(…)` → `t.link("ReserveStock", …)`
- **2PC** – die Klammer darum: `t.syncpoint()` (PREPARE → COMMIT) bzw. `t.rollback()`

Die Services laufen in diesem Beispiel in-memory statt als Container
(`journey_services.py`). Ausführen:

    python3 docs/examples/consumer_cli.py
"""
from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "prototype"))
sys.path.insert(0, os.path.dirname(__file__))

from journey_services import CATALOG, start  # noqa: E402
from gen.billing_client import create_invoice  # noqa: E402  (heruntergeladener Stub)
from gen.inventory_client import record_movement, reserve_stock  # noqa: E402
from gen.shipping_client import create_shipment  # noqa: E402
from txruntime import Transaction  # noqa: E402


async def place_order(root, order_id: str, sku: str, qty: int, amount: float):
    """EINE Transaktion über drei Systeme – aufgerufen über den Stub."""
    t = Transaction(root, catalog=CATALOG)
    reservation = await reserve_stock(t, order_id=order_id, sku=sku, qty=qty)
    await record_movement(t, order_id=order_id, sku=sku, qty=qty)   # selbes System
    invoice = await create_invoice(t, order_id=order_id, amount=amount)
    shipment = await create_shipment(t, order_id=order_id)
    await t.syncpoint()                # 2PC: PREPARE -> COMMIT über alle drei
    return reservation, invoice, shipment


async def main() -> None:
    deployment = start()
    stock = deployment.stores["inventory"]

    print("Bestand vorher:", stock.snapshot()["stock"]["SKU-1"])

    print("\n== ORD-1 (COMMIT) ==")
    res, inv, ship = await place_order(deployment.root, "ORD-1", "SKU-1", 2, 42.0)
    print("reservation:", res["reservationId"], "| invoice:", inv["invoiceId"],
          "| shipment:", ship["shipmentId"])
    print("Bestand:", stock.snapshot()["stock"]["SKU-1"])

    print("\n== ORD-2 (Fachfehler -> ROLLBACK) ==")
    t = Transaction(deployment.root, catalog=CATALOG)
    try:
        await reserve_stock(t, order_id="ORD-2", sku="SKU-1", qty=2)
        await create_invoice(t, order_id="ORD-2", amount=42.0)
        raise RuntimeError("Fachregel verletzt")   # z. B. Kreditprüfung schlägt fehl
    except RuntimeError as exc:
        await t.rollback()                          # nichts wird angewendet
        print("erwarteter Fachfehler:", exc)
    print("Bestand:", stock.snapshot()["stock"]["SKU-1"], "(unverändert)")


if __name__ == "__main__":
    asyncio.run(main())

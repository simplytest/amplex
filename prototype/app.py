"""Der Aufrufer: EINE Transaktion über drei Docker-Systeme.

Zeigt die komplette Anwendungssicht – kein SYSID, kein Routing, keine Topologie,
kein PREPARE/COMMIT. Der Aufrufer nennt nur Programmnamen; die Ort-Auflösung
steckt im Katalog. Der `async with`-Block ist die Transaktionsklammer: sauberer
Ausstieg = COMMIT, Ausnahme = ROLLBACK.

Die Stubs sind **generiert** aus den `.txidl`-Contracts (Package `gen`, beim
Image-Build durch `txidl` erzeugt) – nicht von Hand geschrieben. Der Aufrufcode
hier ist damit frei von jedem Ortsbezug (IDL-Vertrag §5.1, Z1).

Ausführen (im Compose-Netz):  docker compose -f docker-compose.biz.yml run --rm app
"""
from __future__ import annotations

import asyncio
import json

from gen.billing_client import create_invoice
from gen.inventory_client import record_movement, reserve_stock
from gen.shipping_client import create_shipment
from txruntime import SNAPSHOT, ServiceError, root_node, tx

SERVICES = ("inventory", "billing", "shipping")


# --- Anwendungslogik -----------------------------------------------------
async def place_order(order_id: str, sku: str, qty: int, amount: float, *, force_fail=False):
    async with tx.begin() as t:                       # <- eine Transaktion
        reservation = await reserve_stock(t, order_id, sku, qty)
        await record_movement(t, order_id, sku, qty)  # dasselbe System INVENTORY
        invoice = await create_invoice(t, order_id, amount)
        shipment = await create_shipment(t, order_id)
        if force_fail:                               # -> Rollback über alle Systeme
            raise RuntimeError("Fachregel verletzt")
    return reservation, invoice, shipment


async def snapshot() -> dict:
    """Nur Demo: Zustand aller Services einsehen."""
    root = root_node()
    return {
        sysid: (await root.transport.send(sysid, {"type": SNAPSHOT}))["state"]
        for sysid in SERVICES
    }


async def _demo() -> None:
    print("== Zustand VOR jeder Bestellung ==")
    print(json.dumps(await snapshot(), indent=2, ensure_ascii=False))

    print("\n== Bestellung ORD-1 (COMMIT) ==")
    res, inv, ship = await place_order("ORD-1", "SKU-1", 2, 42.0)
    print("reservation:", res, "| invoice:", inv["invoiceId"], "| shipment:", ship["shipmentId"])
    print(json.dumps(await snapshot(), indent=2, ensure_ascii=False))

    print("\n== Bestellung ORD-2 (Fachfehler -> ROLLBACK) ==")
    try:
        await place_order("ORD-2", "SKU-1", 2, 42.0, force_fail=True)
    except RuntimeError as exc:
        print("erwarteter Fachfehler:", exc)
    print(json.dumps(await snapshot(), indent=2, ensure_ascii=False))

    print("\n== Bestellung ORD-3 (zu wenig Bestand -> ServiceError, nichts passiert) ==")
    try:
        await place_order("ORD-3", "SKU-1", 999, 42.0)
    except ServiceError as exc:
        print("erwarteter Servicefehler:", exc)
    print(json.dumps(await snapshot(), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(_demo())

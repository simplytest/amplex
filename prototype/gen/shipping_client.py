# AUTO-GENERATED – nicht editieren. Erzeugt von `txidl`.
# Binding: Python (Client-Stub). Quelle: siehe Kopfzeile der .txidl.
from __future__ import annotations

from typing import TypedDict

from txruntime import Transaction


class Shipment(TypedDict):
    shipmentId: str
    carrier: str
    status: str


async def create_shipment(t: Transaction, order_id: str) -> Shipment:
    """SHIPPING.CreateShipment: Aufruf über den Katalog (Programm -> System)."""
    return await t.link("CreateShipment", order_id=order_id)

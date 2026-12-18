# AUTO-GENERATED – nicht editieren. Erzeugt von `txidl`.
# Binding: Python (Client-Stub). Quelle: siehe Kopfzeile der .txidl.
from __future__ import annotations

from typing import TypedDict

from txruntime import Transaction


class StockReservation(TypedDict):
    orderId: str
    sku: str
    quantity: int
    reservationId: str


class Movement(TypedDict):
    movementId: str
    sku: str
    quantity: int
    type: str


class StockView(TypedDict):
    sku: str
    available: int


async def reserve_stock(t: Transaction, order_id: str, sku: str, qty: int) -> StockReservation:
    """INVENTORY.ReserveStock: Aufruf über den Katalog (Programm -> System)."""
    return await t.link("ReserveStock", order_id=order_id, sku=sku, qty=qty)


async def record_movement(t: Transaction, order_id: str, sku: str, qty: int) -> Movement:
    """INVENTORY.RecordMovement: Aufruf über den Katalog (Programm -> System)."""
    return await t.link("RecordMovement", order_id=order_id, sku=sku, qty=qty)


async def read_stock(t: Transaction, sku: str) -> StockView:
    """INVENTORY.ReadStock: Aufruf über den Katalog (Programm -> System)."""
    return await t.link("ReadStock", sku=sku)

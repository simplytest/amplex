# AUTO-GENERATED – nicht editieren. Erzeugt von `txidl`.
# Binding: Python (Client-Stub). Quelle: siehe Kopfzeile der .txidl.
from __future__ import annotations

from typing import TypedDict

from txruntime import Transaction


class Invoice(TypedDict):
    invoiceId: str
    amount: float
    status: str


async def create_invoice(t: Transaction, order_id: str, amount: float) -> Invoice:
    """BILLING.CreateInvoice: Aufruf über den Katalog (Programm -> System)."""
    return await t.link("CreateInvoice", order_id=order_id, amount=amount)

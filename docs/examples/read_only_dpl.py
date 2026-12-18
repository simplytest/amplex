"""Read-only DPL – eine Fernabfrage OHNE Transaktionsklammer.

Ein Web-Endpoint möchte etwas nur *lesen*: kein `PREPARE`, kein `COMMIT`,
kein Staging. Der Aufruf ist ein reiner Request/Response über denselben
`CALL`-Draht. Genau das unterscheidet `sync NONE` von `sync 2PC`.

Ausführen:  python3 docs/examples/read_only_dpl.py
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "prototype"))

from syncpoint import InMemoryTransport, LocalResource, Node, Wal  # noqa: E402
from txruntime import Transaction, TxContext, build_service_node, operation, system  # noqa: E402

_LAGER = {"SKU-1": 10, "SKU-2": 1}  # festgeschriebener Zustand des Ziel-Systems


@system("INVENTORY")
class InventoryQuery:
    """Read-only-Modul: liest nur, staged nichts."""

    @operation("ReadStock")
    def read_stock(self, ctx: TxContext, sku: str) -> dict:
        return {"sku": sku, "available": _LAGER.get(sku, 0)}


async def main() -> None:
    tmp = tempfile.mkdtemp(prefix="read-only-")
    transport = InMemoryTransport()
    _node, dispatch = build_service_node(
        "inventory", ["__main__:InventoryQuery"],
        Wal(os.path.join(tmp, "inventory.db")),
        transport, resource=LocalResource(), retry_schedule=(0, 0, 0),
    )
    transport.register("inventory", dispatch)

    root = Node("WEB-EDGE", Wal(os.path.join(tmp, "edge.db")), transport,
                retry_schedule=(0, 0, 0))
    t = Transaction(
        root,
        catalog={"ReadStock": "inventory"},
        sync_levels={"ReadStock": "NONE"},   # kein 2PC-Teilnehmer
    )

    # Nur der CALL – danach KEIN syncpoint(): es gibt nichts zu committen.
    result = await t.link("ReadStock", sku="SKU-1")
    print("Antwort (read-only):", result)


if __name__ == "__main__":
    asyncio.run(main())

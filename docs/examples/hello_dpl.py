"""Hallo-DPL – das kleinstmögliche Ende-zu-Ende-Beispiel (ohne Docker).

Ein System (`GREETER`) hostet ein Programm (`Greet`). Der Aufrufer nennt nur den
Programmnamen; ein Katalog löst `Greet -> greeter` auf. Danach wird gesynct –
die Runtime macht darunter PREPARE/COMMIT.

Ausführen:  python3 docs/examples/hello_dpl.py
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile

# Den Prototyp importierbar machen (der Aufrufer steht außerhalb von `prototype/`).
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "prototype"))

from syncpoint import InMemoryTransport, LocalResource, Node, Wal  # noqa: E402
from txruntime import Transaction, TxContext, build_service_node, operation, system  # noqa: E402


# --- Das Service-Programm (das, was man aufruft) --------------------------
@system("GREETER")
class Greeter:
    """Ein System mit genau einem Programm."""

    @operation("Greet")
    def greet(self, ctx: TxContext, name: str) -> dict:
        # Bei einer schreibenden Operation würde man hier über ctx.resource
        # *stagen*; für eine reine Begrüßung genügt der Rückgabewert.
        return {"message": f"Hallo, {name}! (tx={ctx.tx_id})"}


async def main() -> None:
    tmp = tempfile.mkdtemp(prefix="hello-dpl-")
    transport = InMemoryTransport()

    # 1) Das System "greeter" starten (Signal-System, ein Programm).
    _node, dispatch = build_service_node(
        "greeter", ["__main__:Greeter"],
        Wal(os.path.join(tmp, "greeter.db")),
        transport, resource=LocalResource(), retry_schedule=(0, 0, 0),
    )
    transport.register("greeter", dispatch)

    # 2) Den Aufrufer bauen – Wurzel-Koordinator, kennt nur den Katalog.
    root = Node("CALLER", Wal(os.path.join(tmp, "caller.db")), transport,
                retry_schedule=(0, 0, 0))

    # 3) Aufrufen: Programmname + Argumente. Kein Host, kein Port, kein SYSID.
    t = Transaction(root, catalog={"Greet": "greeter"})
    result = await t.link("Greet", name="Welt")
    decision = await t.syncpoint()          # PREPARE -> COMMIT (Runtime)

    print("Antwort:", result["message"])
    print("Entscheidung:", decision)


if __name__ == "__main__":
    asyncio.run(main())

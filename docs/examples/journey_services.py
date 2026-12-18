"""A-Z-Reise, Anbieterseite: drei Services veröffentlichen (Schritte 1–3).

In echt startet jedes System als eigener Container (siehe Kapitel „Betrieb mit
Docker"); hier laufen alle drei in **einem** Prozess über einen
In-Memory-Transport, damit das Beispiel ohne Docker läuft.

Als Modul (für `consumer_cli.py`):

    from journey_services import start
    deployment = start()          # -> Deployment(root, transport, stores)

Ausführen als Skript (zeigt Katalog + Live-Registrierung):

    python3 docs/examples/journey_services.py
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from dataclasses import dataclass

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "prototype"))

from services import Workspace  # noqa: E402
from syncpoint import InMemoryTransport, Node, Wal  # noqa: E402
from txruntime import REGISTRY, build_service_node  # noqa: E402

# Registrierung: welches System hostet welche Module. `inventory` hostet zwei
# Module – EIN Teilnehmer, EIN Vote (siehe Kapitel „Service-Programme").
MODULES = {
    "inventory": ["services:Inventory", "services:InventoryLedger"],
    "billing": ["services:Billing"],
    "shipping": ["services:Shipping"],
}

# Der Katalog: Programm -> SYSID. Genau das, was `txidl deploy` erzeugt
# (`SYNC_CATALOG`). Der Aufrufer kennt nur den Programmnamen.
CATALOG = {
    "ReserveStock": "inventory",
    "RecordMovement": "inventory",
    "ReadStock": "inventory",
    "CreateInvoice": "billing",
    "CreateShipment": "shipping",
}


@dataclass
class Deployment:
    """Die laufenden Systeme: Wurzel-Knoten, Transport und Fach-Zustände."""

    root: Node
    transport: InMemoryTransport
    stores: dict[str, Workspace]


def start(tmp: str | None = None) -> Deployment:
    """Die drei Systeme starten und beim Transport registrieren."""
    tmp = tmp or tempfile.mkdtemp(prefix="journey-")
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
    return Deployment(root=root, transport=transport, stores=stores)


async def registry(deployment: Deployment) -> list[dict]:
    """Ist-Sicht: was hostet jedes **laufende** System? (Protokoll `REGISTRY`)"""
    report = []
    for sysid in MODULES:
        report.append(await deployment.transport.send(sysid, {"type": REGISTRY}))
    return report


async def main() -> None:
    deployment = start()

    print("Katalog (Programm -> SYSID, wie SYNC_CATALOG)")
    for program, sysid in CATALOG.items():
        print(f"  {program:<16} -> {sysid}")

    print("\nRegistrierung (live, REGISTRY): was hostet jedes System?")
    for entry in await registry(deployment):
        print(f"  {entry['sysid']:<10} {entry['system']:<10} {', '.join(entry['programs'])}")


if __name__ == "__main__":
    asyncio.run(main())

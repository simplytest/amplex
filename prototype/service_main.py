"""Container-Einstieg eines Fach-Systems: hostet ein oder mehrere Module + Node.

Umgebung:
- `SYNC_ID`      SYSID des Systems (auch der Compose-Service-Name)
- `SYNC_MODULES` Komma-getrennte `"modul:Klasse"`-Liste, z. B. `services:Inventory,services:InventoryLedger`
- `SYNC_PEERS`   Komma-getrennte SYSIDs (nur logisch – keine URLs)
- `SYNC_PORT`    Port (Default 8080)
- `SYNC_WAL`     WAL-Pfad (Default /tmp/wal.db)
- `SYNC_STORE`   Fach-Workspace (Default /tmp/store.db) – arbeitet tentativ bis COMMIT
"""
from __future__ import annotations

import asyncio
import os
import signal

from syncpoint import HttpTransport, Wal
from services import Workspace
from txruntime import build_service_node, retry_schedule


async def amain() -> None:
    sysid = os.environ["SYNC_ID"]
    port = int(os.environ.get("SYNC_PORT", "8080"))
    wal_path = os.environ.get("SYNC_WAL", "/tmp/wal.db")
    store_path = os.environ.get("SYNC_STORE", "/tmp/store.db")
    os.makedirs(os.path.dirname(wal_path) or ".", exist_ok=True)
    os.makedirs(os.path.dirname(store_path) or ".", exist_ok=True)

    directory = {
        p.strip(): f"http://{p.strip()}:{port}"
        for p in os.environ.get("SYNC_PEERS", "").split(",")
        if p.strip()
    }
    transport = HttpTransport(directory)
    modules = [s.strip() for s in os.environ["SYNC_MODULES"].split(",") if s.strip()]
    node, dispatch = build_service_node(
        sysid, modules, Wal(wal_path), transport,
        resource=Workspace(store_path),
        retry_schedule=retry_schedule(),
    )
    transport.register(sysid, dispatch)
    await transport.start(host="0.0.0.0", port=port, announce=sysid)
    print(
        f"[{sysid}] System mit Modulen {modules} auf {transport.url}",
        flush=True,
    )

    await node.recover()  # Neustart: offene Transaktionen auflösen

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await stop.wait()
    await transport.close()


if __name__ == "__main__":
    asyncio.run(amain())

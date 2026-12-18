"""Prozess-Host eines syncpoint-Knotens – Container-Einstieg (OrbStack/Compose).

Verpackt den **unveränderten** Protokoll-Kern (Node/HttpTransport/Wal) in einen
echten Prozess:

- WAL auf einem Volume (`SYNC_WAL`), damit ein Neustart echtes Crash-Recovery ist.
- Bind auf `0.0.0.0`, annonciert aber den eigenen DNS-Namen (Compose-Service).
- `SYSID -> URL` ausschließlich aus der Umgebung (`SYNC_PEERS`) – Location
  Transparency bleibt: kein Knoten kennt die Topologie, nur seine Nachbarn.
- Beim Start `recover()`, bei SIGTERM sauber herunterfahren.

Dazu ein kleiner **Steuerkanal** (`TRIGGER`/`INSPECT`/`GC`/`REGISTRY`) für den
Treiber – klar getrennt vom 2PC-Protokoll.
"""
from __future__ import annotations

import asyncio
import os
import signal

from syncpoint import HttpTransport, LocalResource, Node, Wal
from syncpoint.runtime import DEFAULT_RETRY


def _split(env_name: str) -> list[str]:
    raw = os.environ.get(env_name, "")
    return [item.strip() for item in raw.split(",") if item.strip()]


def _retry_schedule() -> tuple[float, ...]:
    """Retry-Pausen für die Testumgebung (`SYNC_RETRY`, Komma-getrennt).

    Ohne Override gilt die Produktions-Kaskade (1,2,5,10,30,60 s). Für Tests
    setzt Compose kurze Werte, damit unerreichbare Kinder schnell als
    'keine Antwort' erkannt werden statt ~108 s zu blockieren.
    """
    raw = os.environ.get("SYNC_RETRY", "").strip()
    return tuple(float(x) for x in raw.split(",") if x.strip()) if raw else DEFAULT_RETRY


def build_directory(port: int) -> dict[str, str]:
    """Nur SYSIDs aus der Umgebung -> URLs, per Compose-DNS aufgelöst."""
    return {sysid: f"http://{sysid}:{port}" for sysid in _split("SYNC_PEERS")}


async def amain() -> None:
    sysid = os.environ["SYNC_ID"]
    port = int(os.environ.get("SYNC_PORT", "8080"))
    wal_path = os.environ.get("SYNC_WAL", "/data/wal.db")
    os.makedirs(os.path.dirname(wal_path) or ".", exist_ok=True)
    children = _split("SYNC_CHILDREN")

    directory = build_directory(port)
    transport = HttpTransport(directory)
    node = Node(
        sysid,
        Wal(wal_path),
        transport,
        LocalResource(),
        children=children,
        retry_schedule=_retry_schedule(),
    )

    async def host_handle(msg: dict) -> dict:
        kind = msg["type"]
        # --- Steuerkanal (Treiber), nicht Teil des Protokolls ---
        if kind == "TRIGGER":
            decision = await node.run_transaction(msg["tx_id"], msg.get("children") or None)
            return {"decision": decision}
        if kind == "INSPECT":
            return {
                "state": node.wal.get(msg["tx_id"]),
                "parent": node.wal.parent_of(msg["tx_id"]),
                "children": node.wal.children(msg["tx_id"]),
            }
        if kind == "GC":
            return {"removed": node.wal.gc(float(msg.get("retention", 0.0)))}
        if kind == "BLOCK":
            # Fault-Injection: ausgehende Nachrichten an `target` unterbinden,
            # optional nur einen Typ -> erzwingt echtes In-doubt über Prozesse.
            transport.block(msg["target"], msg.get("msg_type"))
            return {"blocked": True}
        if kind == "UNBLOCK":
            transport.unblock_all()
            return {"unblocked": True}
        if kind == "REGISTRY":
            # Registrierung: was dieser Knoten kennt (Kinder/Peers) – live abfragbar.
            return {"sysid": sysid, "children": children, "peers": sorted(directory)}
        # --- Alles andere ist Protokoll ---
        return await node.handle(msg)

    transport.register(sysid, host_handle)
    await transport.start(host="0.0.0.0", port=port, announce=sysid)
    print(
        f"[{sysid}] listening auf {transport.url} | "
        f"children={children} | peers={sorted(directory)}",
        flush=True,
    )

    await node.recover()  # Neustart: offene Transaktionen beider Rollen auflösen
    print(f"[{sysid}] recovery abgeschlossen", flush=True)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await stop.wait()
    await transport.close()
    print(f"[{sysid}] gestoppt", flush=True)


if __name__ == "__main__":
    asyncio.run(amain())

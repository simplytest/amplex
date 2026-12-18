"""Dünne DX-Schicht über dem syncpoint-Kern.

Anwendungscode sieht nur noch:

- Server-Seite: `@system` / `@operation` für die Fachlogik; die Facharbeit wird
  über `ctx.resource` (den duraben Fach-Workspace des Systems) nur *gestaged* –
  angewendet erst bei COMMIT.
- Client-Seite: `async with tx.begin() as t:` und `t.link("Programm", ...)`.

Der Aufrufer nennt **nur den Programmnamen** – kein SYSID, kein Routing, keine
Topologie. Ein Katalog (`SYNC_CATALOG`, Deployment-Definition) löst Programm ->
SYSID auf; PREPARE/COMMIT/ROLLBACK bleiben darunter vollständig verborgen. Ein
zweiter Deployment-Wert (`SYNC_LEVELS`, E1) sagt je Programm, ob es ein
**Voll-Teilnehmer** (`2PC`), eine **Sync-Bar** (`CONFIRM`) oder reiner
Lese-/Nebenwirkungsaufruf (`NONE`) ist. Ein SYSID ist ein *System*, das mehrere
Module hosten kann. Diese Schicht ersetzt die im IDL-Vertrag beschriebenen
generierten Stubs – hier von Hand, in identischer Form.
"""
from __future__ import annotations

import importlib
import inspect
import os
import tempfile
import uuid
from typing import Any, Callable, Optional, Sequence

from syncpoint import HttpTransport, Node, Wal
from syncpoint.runtime import DEFAULT_RETRY

# Zusätzliche Wire-Verben – bewusst außerhalb des 2PC-Protokolls (Node.handle).
CALL = "CALL"          # Fachaustausch: eine Operation ausführen
SNAPSHOT = "SNAPSHOT"  # nur Demo: Servicezustand ansehen
REGISTRY = "REGISTRY"  # Registrierung abfragen: was hostet dieses System?


class ServiceError(Exception):
    """Fachlicher Fehler im Service (kein Transportfehler) – bricht die Transaktion ab."""


# ======================= Server-Seite: Dekoratoren =======================
def system(name: str) -> Callable[[type], type]:
    """Markiert eine Klasse als Fach-System (logischer Name, z. B. `INVENTORY`)."""
    def deco(cls: type) -> type:
        cls.__tx_system__ = name  # type: ignore[attr-defined]
        return cls
    return deco


def operation(name: Optional[str] = None) -> Callable[[Callable], Callable]:
    """Markiert eine Methode als Operation; Name ist der Wire-Name (IDL)."""
    def deco(fn: Callable) -> Callable:
        fn.__tx_operation__ = name or fn.__name__  # type: ignore[attr-defined]
        return fn
    return deco


def _collect_operations(instance: Any) -> dict[str, Callable]:
    ops: dict[str, Callable] = {}
    for attr in dir(type(instance)):
        fn = getattr(type(instance), attr, None)
        op_name = getattr(fn, "__tx_operation__", None)
        if op_name:
            ops[op_name] = getattr(instance, attr)
    return ops


class TxContext:
    """Pro Fachaufruf: die Tx-ID und der Resource-Adapter des Ziel-Systems.

    Der Handler macht seine Facharbeit ausschließlich über `self.resource`
    (typisch `ctx.resource.reserve_stock(ctx.tx_id, …)`). Der Adapter hält den
    temporären Workspace; Anwendung/Rücknahme steuert allein die Runtime.
    """

    def __init__(self, tx_id: str, resource: Any) -> None:
        self.tx_id = tx_id
        self.resource = resource


def load_service(spec: str) -> tuple[Any, type]:
    """`"services:Inventory"` -> (Modul, Klasse)."""
    mod_name, _, cls_name = spec.partition(":")
    module = importlib.import_module(mod_name)
    return module, getattr(module, cls_name)


def build_service_node(
    sysid: str,
    service_specs: Sequence[str],
    wal: Wal,
    transport: Any,
    *,
    resource: Any,
    retry_schedule: tuple[float, ...] = DEFAULT_RETRY,
) -> tuple[Node, Callable[[dict], Any]]:
    """Baut den Node **eines Systems** aus einem oder mehreren Modulen.

    Ein SYSID ist ein System (Region), das mehrere Module hosten kann. Alle Module
    teilen sich **einen** `resource`-Adapter (den duraben Fach-Workspace) – ein
    Teilnehmer, ein Vote. Der Adapter stellt die 2PC-Hooks
    (`prepare`/`commit`/`rollback`) und die Demo-Sicht `snapshot()` bereit. Die
    Operationen aller Module landen in *einem* Namensraum; doppelte
    Programmnamen im selben System sind ein Fehler.

    Der Rückgabewert `dispatch` ist beim Transport zu registrieren: er nimmt die
    Fach- und Steuernachrichten an und reicht alles andere an den Node weiter.
    """
    if isinstance(service_specs, str):  # einzelner Spec ist erlaubt
        service_specs = [service_specs]
    node = Node(
        sysid, wal, transport, resource, children=(),
        retry_schedule=retry_schedule,
    )
    ops: dict[str, Callable] = {}
    system_names: list[str] = []
    for spec in service_specs:
        _module, cls = load_service(spec)
        sys_name = getattr(cls, "__tx_system__", None)
        if sys_name and sys_name not in system_names:
            system_names.append(sys_name)
        for name, fn in _collect_operations(cls()).items():
            if name in ops:
                raise ValueError(f"Programmname {name!r} doppelt im System {sysid!r}")
            ops[name] = fn

    async def dispatch(msg: dict) -> dict:
        kind = msg["type"]
        if kind == CALL:
            return await _run_operation(msg, ops, resource)
        if kind == SNAPSHOT:
            snapshot = getattr(resource, "snapshot", None)
            return {"state": snapshot() if snapshot else {}}
        if kind == REGISTRY:
            # Registrierung: was dieses System tatsächlich hostet (Module/Programme).
            return {
                "sysid": sysid,
                "system": system_names[0] if system_names else None,
                "modules": list(service_specs),
                "programs": sorted(ops),
            }
        return await node.handle(msg)

    return node, dispatch


async def _run_operation(msg: dict, ops: dict[str, Callable], resource: Any) -> dict:
    tx_id = msg["tx_id"]
    op = msg["operation"]
    if op not in ops:
        return {"error": f"unbekannte Operation: {op}"}
    ctx = TxContext(tx_id, resource)
    try:
        result = ops[op](ctx, **msg.get("args", {}))
        if inspect.isawaitable(result):
            result = await result
        if msg.get("sync") == "CONFIRM":
            # Sync-Bar (APPC CONFIRM, E1): durabel verantworten und quittieren –
            # **ohne** Teilnahme an PREPARE/COMMIT und ohne Rückroll-Pfad.
            resource.commit(tx_id)
    except Exception as exc:  # Fachmentfehler sauber als Fehler zurückgeben
        return {"error": f"{type(exc).__name__}: {exc}"}
    return {"result": result}


# ======================= Client-Seite: tx.begin() =======================
class Transaction:
    """Client-Sicht: eine Transaktion über mehrere Systeme (Wurzel-Koordinator).

    Der Aufrufer nennt **nur den Programmnamen** (`link`). Der Katalog löst
    Programm -> SYSID auf – die Ort-Auflösung bleibt außerhalb der Anwendung
    (analog zu CICS' Resource-Definition `REMOTESYSTEM`).
    """

    def __init__(
        self,
        root: Node,
        tx_id: Optional[str] = None,
        *,
        catalog: Optional[dict[str, str]] = None,
        sync_levels: Optional[dict[str, str]] = None,
    ) -> None:
        self._root = root
        self.tx_id = tx_id or f"tx-{uuid.uuid4().hex[:8]}"
        self._catalog = dict(catalog) if catalog is not None else catalog_env()
        self._sync_levels = (
            dict(sync_levels) if sync_levels is not None else sync_levels_env()
        )
        self.children: list[str] = []

    async def link(self, program: str, **args: Any) -> Any:
        """Ein Programm aufrufen – das Ziel-System kommt aus dem Katalog."""
        sysid = self._catalog.get(program)
        if sysid is None:
            raise ServiceError(f"kein System für Programm {program!r} bekannt")
        # Sync-Level je Programm (E1); fehlt eine Angabe, ist das Ziel Voll-Teilnehmer.
        level = self._sync_levels.get(program, "2PC")
        return await self._dispatch(sysid, program, args, level)

    async def _dispatch(
        self, sysid: str, operation_name: str, args: dict, sync: str = "2PC"
    ) -> Any:
        """Eager (vor dem Syncpoint) an ein System senden.

        Nur `2PC`-Ziele werden **Voll-Teilnehmer** (E1):
        - `2PC`     -> als Child merken -> PREPARE/COMMIT/ROLLBACK am Syncpoint.
        - `NONE`    -> **kein** Child; reiner Lese-/Nebenwirkungsaufruf ohne
                       Syncpoint (der Handler darf nicht stagen).
        - `CONFIRM` -> **kein** Child; das Ziel quittiert durabel (Sync-Bar) und
                       wird **nicht** zurückgerollt.
        """
        reply = await self._root.transport.send(
            sysid,
            {
                "type": CALL,
                "tx_id": self.tx_id,
                "operation": operation_name,
                "args": args,
                "from": self._root.sysid,
                "sync": sync,
            },
        )
        if sync == "2PC" and sysid not in self.children:
            self.children.append(sysid)
        if "error" in reply:
            raise ServiceError(reply["error"])
        return reply["result"]

    async def syncpoint(self) -> str:
        """PREPARE -> COMMIT/ROLLBACK über alle beteiligten Systeme."""
        return await self._root.run_transaction(self.tx_id, self.children)

    async def rollback(self) -> None:
        """Abbruch vor dem Syncpoint: tentative Facharbeit zurücknehmen."""
        for child in self.children:
            try:
                await self._root.transport.send(
                    child,
                    {"type": "ROLLBACK", "tx_id": self.tx_id, "from": self._root.sysid},
                )
            except Exception:  # bereits weg/nie erreicht -> Presumed Abort
                pass


def catalog_env() -> dict[str, str]:
    """Programm -> SYSID aus `SYNC_CATALOG` (Deployment-Definition).

    Format: `Programm=sysid,Programm2=sysid2,...` – die „Resource-Definition",
    die festhält, welches System welches Programm (welche Operation) ausführt.
    """
    entries: dict[str, str] = {}
    for item in os.environ.get("SYNC_CATALOG", "").split(","):
        program, _, sysid = item.strip().partition("=")
        if program.strip() and sysid.strip():
            entries[program.strip()] = sysid.strip()
    return entries


def sync_levels_env() -> dict[str, str]:
    """Programm -> Sync-Level aus `SYNC_LEVELS` (Deployment-Definition, E1).

    Format: `Programm=NONE,Programm2=2PC,...` – analog zu `SYNC_CATALOG`. Fehlt
    ein Programm, gilt `2PC` (Voll-Teilnehmer, abwärtskompatibel).
    """
    entries: dict[str, str] = {}
    for item in os.environ.get("SYNC_LEVELS", "").split(","):
        program, _, level = item.strip().partition("=")
        if program.strip() and level.strip():
            entries[program.strip()] = level.strip()
    return entries


def retry_schedule() -> tuple[float, ...]:
    """Retry-Pausen aus `SYNC_RETRY` (Komma-getrennt); leer = Produktions-Default."""
    raw = os.environ.get("SYNC_RETRY", "").strip()
    return tuple(float(x) for x in raw.split(",") if x.strip()) if raw else DEFAULT_RETRY


def _directory() -> dict[str, str]:
    peers = os.environ.get("SYNC_PEERS", "")
    port = os.environ.get("SYNC_PORT", "8080")
    return {p.strip(): f"http://{p.strip()}:{port}" for p in peers.split(",") if p.strip()}


_ROOT: Optional[Node] = None


def root_node() -> Node:
    """Der Aufrufer ist Wurzel-Koordinator – sendet nur, braucht keinen Server."""
    global _ROOT
    if _ROOT is None:
        transport = HttpTransport(_directory())
        wal_path = os.path.join(tempfile.gettempdir(), "caller.db")
        _ROOT = Node(
            os.environ.get("SYNC_ID", "CALLER"),
            Wal(wal_path),
            transport,
            retry_schedule=retry_schedule(),
        )
    return _ROOT


class _Scope:
    """`async with`-Klammer: Ausnahme -> Rollback, sauberer Exit -> Syncpoint."""

    def __init__(self, tx_id: Optional[str]) -> None:
        self._tx_id = tx_id
        self.transaction: Optional[Transaction] = None

    async def __aenter__(self) -> Transaction:
        self.transaction = Transaction(root_node(), self._tx_id)
        return self.transaction

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        assert self.transaction is not None
        if exc_type is None:
            await self.transaction.syncpoint()
        else:
            await self.transaction.rollback()
        return False


class _Entry:
    """Einstiegspunkt `tx`."""

    def begin(self, *, tx_id: Optional[str] = None) -> _Scope:
        return _Scope(tx_id)


tx = _Entry()

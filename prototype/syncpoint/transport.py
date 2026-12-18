"""Transport-Abstraktion. In-Memory für Tests; HTTP-Bindung später austauschbar."""
from __future__ import annotations

from typing import Awaitable, Callable, Optional

Handler = Callable[[dict], Awaitable[dict]]


class NodeUnreachable(Exception):
    """Transportfehler. Bedeutet NUR 'keine Antwort' - nie eine Entscheidung."""


class InMemoryTransport:
    """Verdrahtet Knoten per SYSID. Fault-Injection über `down`/`block`."""

    def __init__(self) -> None:
        self._handlers: dict[str, Handler] = {}
        self.down: set[str] = set()
        self.blocked: set[tuple[str, Optional[str]]] = set()
        self.delivered: list[tuple[str, str]] = []  # (to, msg-type)

    def register(self, sysid: str, handler: Handler) -> None:
        self._handlers[sysid] = handler

    def block(self, sysid: str, msg_type: Optional[str] = None) -> None:
        """Blockiert alle oder gezielt einen Nachrichtentyp an `sysid`."""
        self.blocked.add((sysid, msg_type))

    def unblock_all(self) -> None:
        self.blocked.clear()
        self.down.clear()

    async def send(self, to: str, msg: dict) -> dict:
        if (
            to not in self._handlers
            or to in self.down
            or (to, msg["type"]) in self.blocked
            or (to, None) in self.blocked
        ):
            raise NodeUnreachable(to)
        self.delivered.append((to, msg["type"]))
        return await self._handlers[to](msg)

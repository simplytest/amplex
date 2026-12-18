"""Dieselben Kernfälle wie test_atomicity – aber über **echtes HTTP** (stdlib).

Beweist, dass die Protokoll-Korrektheit nicht an den In-Memory-Transport gebunden
ist: die Node-/Runtime-Schicht bleibt unverändert, nur `HttpTransport` ersetzt
`InMemoryTransport`. Jeder Knoten ist ein eigener Netzwerk-Endpoint (eigener
Port); aufgelöst wird ausschließlich über SYSIDs.

Ausführen (aus `prototype/`):  python3 -m unittest tests.test_http_transport -v
"""
from __future__ import annotations

import os
import tempfile
import unittest

from syncpoint import HttpTransport, Node, TxState, Wal


async def _instant(_delay: float) -> None:
    return None


class HttpTransportTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="syncpoint-http-")
        self.directory: dict[str, str] = {}  # geteilt: SYSID -> URL
        self.transports: dict[str, HttpTransport] = {}
        self.nodes: dict[str, Node] = {}

    async def asyncTearDown(self) -> None:
        for transport in self.transports.values():
            await transport.close()

    def _add(self, sysid: str, *, children=(), resource=None) -> None:
        transport = HttpTransport(self.directory)
        self.transports[sysid] = transport
        self.nodes[sysid] = Node(
            sysid,
            Wal(os.path.join(self.tmp, f"{sysid}.db")),
            transport,
            resource,
            children=children,
            retry_schedule=(0, 0, 0),
            sleeper=_instant,
        )

    async def _start_all(self) -> None:
        for transport in self.transports.values():
            await transport.start()

    async def test_happy_path_over_http(self) -> None:
        self._add("A")
        self._add("B")
        self._add("C")
        await self._start_all()

        decision = await self.nodes["A"].run_transaction("tx1", ["B", "C"])

        self.assertEqual(decision, "COMMIT")
        self.assertEqual(self.nodes["B"].resource.committed, ["tx1"])
        self.assertEqual(self.nodes["C"].resource.committed, ["tx1"])

    async def test_hierarchical_chain_over_http(self) -> None:
        """A kennt nur B, B nur C – über echte Sockets, per SYSID aufgelöst."""
        self._add("A", children=["B"])
        self._add("B", children=["C"])
        self._add("C")
        await self._start_all()

        a = self.nodes["A"]
        decision = await a.run_transaction("tx1")

        self.assertEqual(decision, "COMMIT")
        self.assertEqual(self.nodes["C"].resource.committed, ["tx1"])
        self.assertEqual(a.wal.children("tx1"), ["B"])  # A weiß nichts von C
        self.assertEqual(self.nodes["B"].wal.children("tx1"), ["C"])

    async def test_unreachable_participant_aborts_globally(self) -> None:
        """C offline -> 'keine Antwort' -> ABORT-Vote -> globaler Abbruch."""
        self._add("A")
        self._add("B")
        self._add("C")
        await self._start_all()
        await self.transports["C"].close()  # C ist tot: Port geschlossen

        decision = await self.nodes["A"].run_transaction("tx1", ["B", "C"])

        self.assertEqual(decision, "ABORT")
        self.assertEqual(self.nodes["B"].resource.committed, [])
        self.assertIn("tx1", self.nodes["B"].resource.rolled_back)

    async def test_in_doubt_over_http_recovers(self) -> None:
        """A entscheidet COMMIT, C erreicht es nicht -> C bleibt Zone Beta.
        Neustart A + unfreier Kanal -> idempotentes Nachziehen über HTTP."""
        self._add("A")
        self._add("B")
        self._add("C")
        await self._start_all()

        self.transports["A"].block("C", "COMMIT")
        await self.nodes["A"].run_transaction("tx1", ["B", "C"])

        c = self.nodes["C"]
        self.assertEqual(c.wal.get("tx1")["state"], TxState.PREPARED.value)  # Zone Beta
        self.assertEqual(c.resource.committed, [])

        # Neustart A (neuer Node, derselbe Transport/Endpoint), Kanal frei.
        self.transports["A"].unblock_all()
        a2 = Node(
            "A",
            Wal(os.path.join(self.tmp, "A.db")),
            self.transports["A"],
            retry_schedule=(0, 0, 0),
            sleeper=_instant,
        )
        await a2.recover()

        self.assertEqual(c.resource.committed, ["tx1"])  # nie abgebrochen
        self.assertEqual(a2.wal.get("tx1")["state"], TxState.DONE.value)


if __name__ == "__main__":
    unittest.main()

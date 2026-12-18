"""Korrektheitstests für das syncpoint-Skelett.

Zeigt die Kernfälle: Happy Path, globaler Abort, In-doubt-Recovery (I1-Beweis),
Presumed Abort – und die **hierarchische Kette** (A -> B -> C) mit Location
Transparency und nested In-doubt-Recovery.

Ausführen (aus `prototype/`):  python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import os
import tempfile
import unittest

from syncpoint import InMemoryTransport, LocalResource, Node, Role, TxState, Vote, Wal


async def _instant(_delay: float) -> None:
    """Sleeper ohne echte Wartezeit -> Retries/Backoff laufen sofort."""
    return None


def _node(
    sysid: str,
    path: str,
    transport: InMemoryTransport,
    resource=None,
    *,
    children=(),
) -> Node:
    return Node(
        sysid,
        Wal(path),
        transport,
        resource,
        children=children,
        retry_schedule=(0, 0, 0),
        sleeper=_instant,
    )


class SyncpointTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="syncpoint-")
        self.transport = InMemoryTransport()
        self.a_db = os.path.join(self.tmp, "A.db")
        self.b_db = os.path.join(self.tmp, "B.db")
        self.c_db = os.path.join(self.tmp, "C.db")

    async def test_happy_path_commits_all(self) -> None:
        a = _node("A", self.a_db, self.transport)
        b = _node("B", self.b_db, self.transport)
        c = _node("C", self.c_db, self.transport)

        decision = await a.run_transaction("tx1", ["B", "C"])

        self.assertEqual(decision, "COMMIT")
        self.assertEqual(b.resource.committed, ["tx1"])
        self.assertEqual(c.resource.committed, ["tx1"])
        self.assertEqual(a.wal.get("tx1")["state"], TxState.DONE.value)

    async def test_one_abort_vote_aborts_everyone(self) -> None:
        a = _node("A", self.a_db, self.transport)
        b = _node("B", self.b_db, self.transport)
        c = _node("C", self.c_db, self.transport, LocalResource(fail_prepare=True))

        decision = await a.run_transaction("tx1", ["B", "C"])

        self.assertEqual(decision, "ABORT")
        self.assertEqual(b.resource.committed, [])
        self.assertEqual(c.resource.committed, [])
        self.assertIn("tx1", b.resource.rolled_back)
        self.assertIn("tx1", c.resource.rolled_back)

    async def test_in_doubt_recovery_preserves_atomicity(self) -> None:
        """Koordinator entscheidet COMMIT, C ist unerreichbar -> nach Neustart
        wird die Entscheidung idempotent nachgezogen. Am Ende: beide committen (I1)."""
        a = _node("A", self.a_db, self.transport)
        b = _node("B", self.b_db, self.transport)
        c = _node("C", self.c_db, self.transport)

        # C erreicht das PREPARE, aber nicht das COMMIT -> bleibt in-doubt.
        self.transport.block("C", "COMMIT")
        await a.run_transaction("tx1", ["B", "C"])

        self.assertEqual(b.resource.committed, ["tx1"])
        self.assertEqual(c.resource.committed, [])
        self.assertEqual(c.wal.get("tx1")["state"], TxState.PREPARED.value)  # Zone Beta
        self.assertEqual(a.wal.get("tx1")["decision"], "COMMIT")
        self.assertNotEqual(a.wal.get("tx1")["state"], TxState.DONE.value)

        # Kein einseitiger Abbruch in Zone Beta: C bleibt PREPARED stehen.
        self.assertEqual(c.wal.get("tx1")["state"], TxState.PREPARED.value)

        # "Neustart" des Koordinators -> Enforcement nachziehen.
        self.transport.unblock_all()
        a2 = _node("A", self.a_db, self.transport)
        await a2.recover()

        self.assertEqual(a2.wal.get("tx1")["state"], TxState.DONE.value)
        self.assertEqual(c.resource.committed, ["tx1"])  # nie abgebrochen

    async def test_participant_recovers_by_asking_coordinator(self) -> None:
        """Der in-doubt-Teilnehmer fragt den Koordinator nach der Entscheidung."""
        a = _node("A", self.a_db, self.transport)
        _node("B", self.b_db, self.transport)
        _node("C", self.c_db, self.transport)

        self.transport.block("C", "COMMIT")
        await a.run_transaction("tx1", ["B", "C"])
        self.assertEqual(a.wal.get("tx1")["decision"], "COMMIT")

        self.transport.unblock_all()
        c2 = _node("C", self.c_db, self.transport)  # Neustart des Teilnehmers
        await c2.recover()

        self.assertEqual(c2.resource.committed, ["tx1"])
        self.assertEqual(c2.wal.get("tx1")["state"], TxState.DONE.value)

    async def test_in_doubt_participant_holds_lock_when_parent_unreachable(self) -> None:
        """I1-Beweis (Befund): Ein PREPARED-Teilnehmer (Zone Beta) darf bei
        *unerreichbarem* Parent NICHT abbrechen. Er bleibt in-doubt, hält die
        Sperre und eskaliert nur (Spec §6.2: kein 'einfach freigeben'-Pfad)."""
        a = _node("A", self.a_db, self.transport, children=["C"])
        c = _node("C", self.c_db, self.transport)

        # A entscheidet COMMIT, C erreicht die Entscheidung nicht -> C bleibt PREPARED.
        self.transport.block("C", "COMMIT")
        await a.run_transaction("tx1")
        self.assertEqual(c.wal.get("tx1")["state"], TxState.PREPARED.value)
        self.assertIsNone(c.wal.get("tx1")["decision"])

        # Jetzt ist zusätzlich der Parent A unerreichbar -> C muss in-doubt bleiben.
        self.transport.block("A")
        c2 = _node("C", self.c_db, self.transport)  # Neustart des Teilnehmers
        await c2.recover()

        self.assertEqual(c2.wal.get("tx1")["state"], TxState.PREPARED.value)  # NICHT abgebrochen
        self.assertIsNone(c2.wal.get("tx1")["decision"])
        self.assertEqual(c2.resource.committed, [])   # nie angewendet
        self.assertEqual(c2.resource.rolled_back, [])  # nie einseitig umgekehrt (Sperre bleibt)
        self.assertTrue(c2.wal.get("tx1")["attention"])  # eskaliert (sichtbar)
        self.assertIn("tx1", [a_["tx_id"] for a_ in c2.wal.alerts()])

    async def test_presumed_abort_when_coordinator_crashed_before_decision(self) -> None:
        """Koordinator stirbt in PREPARING (nie entschieden) -> globaler Abort."""
        a = _node("A", self.a_db, self.transport)
        b = _node("B", self.b_db, self.transport)
        c = _node("C", self.c_db, self.transport)

        # A legt die Transaktion an, sendet PREPARE, stirbt dann.
        a.wal.begin_local("tx1", Role.COORDINATOR, children=["B", "C"])
        a.wal.set_state("tx1", TxState.PREPARING)
        for child in ("B", "C"):
            reply = await self.transport.send(
                child, {"type": "PREPARE", "tx_id": "tx1", "from": "A"}
            )
            self.assertEqual(reply["vote"], Vote.COMMIT.value)

        # Neustart A: keine Entscheidung im WAL -> Presumed Abort.
        a2 = _node("A", self.a_db, self.transport)
        await a2.recover()

        self.assertEqual(a2.wal.get("tx1")["decision"], "ABORT")
        self.assertEqual(b.resource.committed, [])
        self.assertEqual(c.resource.committed, [])
        self.assertIn("tx1", b.resource.rolled_back)
        self.assertIn("tx1", c.resource.rolled_back)

    async def test_gc_blocked_until_all_acked(self) -> None:
        """GC darf bei fehlendem ACK nicht löschen (sonst Presumed-Abort-Falle)."""
        a = _node("A", self.a_db, self.transport)
        _node("B", self.b_db, self.transport)
        _node("C", self.c_db, self.transport)

        self.transport.block("C", "COMMIT")
        await a.run_transaction("tx1", ["B", "C"])
        await a.recover()  # C weiterhin blockiert -> nicht DONE
        self.assertEqual(a.wal.gc(retention_s=0), 0)  # offener Rest -> nicht löschen
        self.assertIsNotNone(a.wal.get("tx1"))

        self.transport.unblock_all()
        await a.recover()  # jetzt ACK -> DONE
        self.assertEqual(a.wal.gc(retention_s=0), 1)
        self.assertIsNone(a.wal.get("tx1"))

    # ============ Hierarchische Kette (A -> B -> C) ============
    async def test_hierarchical_chain_commits_whole_subtree(self) -> None:
        """A kennt nur B, B kennt nur C. Trotzdem committen alle drei (UND-Aggregation)."""
        a = _node("A", self.a_db, self.transport, children=["B"])
        b = _node("B", self.b_db, self.transport, children=["C"])
        c = _node("C", self.c_db, self.transport)  # Blatt

        decision = await a.run_transaction("tx1")

        self.assertEqual(decision, "COMMIT")
        self.assertEqual(a.wal.get("tx1")["state"], TxState.DONE.value)
        self.assertEqual(b.resource.committed, ["tx1"])
        self.assertEqual(c.resource.committed, ["tx1"])
        self.assertEqual(b.wal.get("tx1")["state"], TxState.DONE.value)
        self.assertEqual(c.wal.get("tx1")["state"], TxState.DONE.value)

    async def test_location_transparency_does_not_leak(self) -> None:
        """Jeder Knoten kennt nur seinen nächsten Nachbarn – nicht die ganze Kette."""
        a = _node("A", self.a_db, self.transport, children=["B"])
        b = _node("B", self.b_db, self.transport, children=["C"])
        c = _node("C", self.c_db, self.transport)

        await a.run_transaction("tx1")

        # A sieht nur B, B nur C – kein Knoten kennt die ganze Topologie.
        self.assertEqual(a.wal.children("tx1"), ["B"])
        self.assertEqual(b.wal.children("tx1"), ["C"])
        self.assertNotIn("C", a.wal.children("tx1"))  # A weiß nichts von C
        # Parent-Kette: Wurzel ohne Parent, B hängt an A, C an B.
        self.assertIsNone(a.wal.parent_of("tx1"))
        self.assertEqual(b.wal.parent_of("tx1"), "A")
        self.assertEqual(c.wal.parent_of("tx1"), "B")

    async def test_hierarchical_abort_propagates_through_chain(self) -> None:
        """Stimmt das Blatt C mit ABORT, zieht der Abbruch die ganze Kette hoch."""
        a = _node("A", self.a_db, self.transport, children=["B"])
        b = _node("B", self.b_db, self.transport, children=["C"])
        c = _node(
            "C", self.c_db, self.transport, LocalResource(fail_prepare=True)
        )

        decision = await a.run_transaction("tx1")

        self.assertEqual(decision, "ABORT")
        self.assertEqual(b.resource.committed, [])
        self.assertEqual(c.resource.committed, [])
        self.assertIn("tx1", b.resource.rolled_back)
        self.assertIn("tx1", c.resource.rolled_back)

    async def test_nested_in_doubt_recovery(self) -> None:
        """Der harte Fall: der mittlere Knoten B fragt nach oben (A) UND setzt nach
        unten (C) durch – in einem Recovery-Lauf. Am Ende ist die ganze Kette einig."""
        a = _node("A", self.a_db, self.transport, children=["B"])
        b = _node("B", self.b_db, self.transport, children=["C"])
        c = _node("C", self.c_db, self.transport)

        # A entscheidet COMMIT, aber B erfährt es nicht -> B und C bleiben in-doubt.
        self.transport.block("B", "COMMIT")
        await a.run_transaction("tx1")

        self.assertEqual(a.wal.get("tx1")["decision"], "COMMIT")
        self.assertNotEqual(a.wal.get("tx1")["state"], TxState.DONE.value)
        self.assertEqual(b.wal.get("tx1")["state"], TxState.PREPARED.value)  # Zone Beta
        self.assertEqual(c.wal.get("tx1")["state"], TxState.PREPARED.value)  # Zone Beta
        self.assertEqual(c.resource.committed, [])  # noch nichts angewendet

        # Neustart des mittleren Knotens B: fragt nach oben, setzt nach unten durch.
        self.transport.unblock_all()
        b2 = _node("B", self.b_db, self.transport, children=["C"])
        await b2.recover()

        self.assertEqual(b2.wal.get("tx1")["state"], TxState.DONE.value)
        self.assertEqual(b2.resource.committed, ["tx1"])
        self.assertEqual(c.resource.committed, ["tx1"])  # Subtree fertig

        # Erst jetzt kann A den ACK von B nachziehen und selbst abschließen.
        a2 = _node("A", self.a_db, self.transport, children=["B"])
        await a2.recover()
        self.assertEqual(a2.wal.get("tx1")["state"], TxState.DONE.value)


if __name__ == "__main__":
    unittest.main()

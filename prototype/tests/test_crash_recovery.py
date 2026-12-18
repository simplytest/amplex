"""Crash-Recovery mit Fault-Injection auf dem **durabilen** Workspace-Pfad.

Die reinen Syncpoint-Tests (`test_atomicity.py`) beweisen die Protokoll-Invarianten
an einem In-Memory-Resource. Hier wird derselbe Recovery-Pfad **an den echten,
durabilen Fach-Workspace** (`services.Workspace`, SQLite+fsync) gebunden und mit
echten Crashes/Partitionen konfrontiert:

- Crash des Teilnehmers zwischen `PREPARE` (gestaged + gesperrt) und `COMMIT`:
  nach Neustart holt `recover()` die Entscheidung ein und wendet sie **genau
  einmal** an (I5 + I6 über eine echte Datenbank hinweg).
- Crash des Koordinators nach der Entscheidung, vor vollständigem Enforce:
  `recover()` setzt die Entscheidung idempotent durch.
- Crash *während* der Vorbereitung (Zone Alpha): sicherer Abbruch, **kein**
  Teil-Effekt und **keine** verwaiste Sperre.

Ausführen (aus `prototype/`):  python3 -m unittest tests.test_crash_recovery -v
"""
from __future__ import annotations

import os
import tempfile
import unittest

from services import Workspace
from syncpoint import InMemoryTransport, Node, Role, TxState, Wal
from txruntime import Transaction, build_service_node

SPECS = {
    "inventory": ["services:Inventory", "services:InventoryLedger"],
    "billing": ["services:Billing"],
    "shipping": ["services:Shipping"],
}
CATALOG = {
    "ReserveStock": "inventory",
    "RecordMovement": "inventory",
    "CreateInvoice": "billing",
    "CreateShipment": "shipping",
}


class CrashRecoveryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="crash-")
        self.transport = InMemoryTransport()
        self.stores: dict[str, Workspace] = {}
        self.nodes: dict[str, Node] = {}
        for sysid in SPECS:
            self._start(sysid)
        self.root = self._start_root()

    # -- "Prozess starten" (aus denselben DB-Dateien -> echter Neustart) ----
    def _start(self, sysid: str) -> Node:
        store = Workspace(os.path.join(self.tmp, f"{sysid}-store.db"))
        node, dispatch = build_service_node(
            sysid, SPECS[sysid],
            Wal(os.path.join(self.tmp, f"{sysid}.db")),
            self.transport, resource=store, retry_schedule=(0, 0, 0),
        )
        self.stores[sysid], self.nodes[sysid] = store, node
        self.transport.register(sysid, dispatch)
        return node

    def _start_root(self) -> Node:
        node = Node(
            "CALLER", Wal(os.path.join(self.tmp, "caller.db")), self.transport,
            retry_schedule=(0, 0, 0),
        )
        self.transport.register("CALLER", node.handle)
        return node

    def _stock(self, sku: str = "SKU-1") -> int:
        return self.stores["inventory"].snapshot()["stock"][sku]

    # ---- Crash des Teilnehmers zwischen Vote und Decision ---------------
    async def test_participant_crash_between_vote_and_decision_applies_once(self) -> None:
        t = Transaction(self.root, "t1", catalog=CATALOG)
        await t.link("ReserveStock", order_id="ORD-1", sku="SKU-1", qty=2)
        await t.link("RecordMovement", order_id="ORD-1", sku="SKU-1", qty=2)

        # Decision erreicht `inventory` nicht -> der Teilnehmer bleibt in-doubt.
        self.transport.block("inventory", "COMMIT")
        self.assertEqual(await t.syncpoint(), "COMMIT")

        # Gestaged + gesperrt, aber NICHT angewendet (Spec §5, Phase 0).
        self.assertEqual(self._stock(), 10)
        self.assertEqual(self.stores["inventory"].snapshot()["movements"], {})

        # Crash + Neustart des Teilnehmers aus denselben DB-Dateien.
        self.transport.unblock_all()
        node = self._start("inventory")
        await node.recover()

        self.assertEqual(self._stock(), 8)  # genau einmal angewendet
        self.assertIn("MOV-ORD-1", self.stores["inventory"].snapshot()["movements"])

        # Ein zweiter Recovery-Lauf darf nichts doppelt anwenden (I6).
        await node.recover()
        self.assertEqual(self._stock(), 8)

    # ---- Crash des Koordinators nach der Entscheidung -------------------
    async def test_coordinator_crash_after_decision_re_enforces(self) -> None:
        t = Transaction(self.root, "t2", catalog=CATALOG)
        await t.link("ReserveStock", order_id="ORD-2", sku="SKU-1", qty=3)
        await t.link("CreateShipment", order_id="ORD-2")

        self.transport.block("shipping", "COMMIT")
        self.assertEqual(await t.syncpoint(), "COMMIT")  # Entscheidung steht

        # Koordinator: Entscheidung durable, aber noch nicht DONE; shipping in-doubt.
        self.assertEqual(self.root.wal.get("t2")["decision"], "COMMIT")
        self.assertNotEqual(self.root.wal.get("t2")["state"], TxState.DONE.value)
        self.assertEqual(self.stores["shipping"].snapshot()["shipments"], {})

        # "Neustart" des Koordinators -> Enforce wird idempotent nachgezogen.
        self.transport.unblock_all()
        root2 = self._start_root()
        await root2.recover()

        self.assertIn("SHP-ORD-2", self.stores["shipping"].snapshot()["shipments"])
        self.assertEqual(root2.wal.get("t2")["state"], TxState.DONE.value)
        self.assertEqual(self._stock(), 7)  # auch inventory genau einmal

    # ---- Crash während der Vorbereitung (Zone Alpha) --------------------
    async def test_crash_during_prepare_aborts_without_partial_effect(self) -> None:
        # Phase 0: Facharbeit gestaged (durabel), dann Crash VOR Abschluss des PREPARE.
        self.stores["inventory"].reserve_stock("t3", "ORD-3", "SKU-1", 2)
        node = self.nodes["inventory"]
        node.wal.begin_local("t3", Role.PARTICIPANT, parent_sysid="CALLER")
        node.wal.set_state("t3", TxState.PREPARING)  # Zone Alpha

        node2 = self._start("inventory")
        await node2.recover()

        # Zone Alpha: Abbruch ist immer sicher -> gestagete Arbeit verworfen,
        # kein Teil-Effekt, keine verwaiste Sperre.
        self.assertEqual(self._stock(), 10)
        self.assertEqual(self.stores["inventory"].snapshot()["movements"], {})
        self.assertEqual(node2.wal.get("t3")["decision"], "ABORT")

    # ---- Partition in Phase 0: kein Teil-Effekt -------------------------
    async def test_partition_before_prepare_leaves_no_side_effects(self) -> None:
        t = Transaction(self.root, "t4", catalog=CATALOG)
        await t.link("ReserveStock", order_id="ORD-4", sku="SKU-1", qty=2)

        # Partition beim zweiten Aufruf -> Fachaufruf scheitert (Phase 0, Zone Alpha).
        self.transport.block("billing")
        with self.assertRaises(Exception):
            await t.link("CreateInvoice", order_id="ORD-4", amount=1.0)
        await t.rollback()

        # Nichts angewendet: der festgeschriebene Zustand ist unberührt.
        self.assertEqual(self._stock(), 10)
        self.assertEqual(self.stores["billing"].snapshot()["invoices"], {})


if __name__ == "__main__":
    unittest.main()

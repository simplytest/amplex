"""DX-Test: `@system`/`@operation` + `tx.begin()` über den In-Memory-Transport.

Beweist COMMIT- und ROLLBACK-Wirkung der Fachlogik, ohne Docker – reine
Verdrahtung von `build_service_node` mit `Transaction`. Belegt außerdem: der
Aufrufer nennt nur Programmnamen (der Katalog löst auf), und mehrere Module eines
Systems sind **ein** Teilnehmer (ein Vote). Die Fachlogik arbeitet über den
duraben `Workspace` (Resource-Adapter); Assertions prüfen dessen *festgeschriebenen*
Zustand (`snapshot()`).
"""
from __future__ import annotations

import os
import tempfile
import unittest

from services import Workspace
from syncpoint import InMemoryTransport, Node, Wal
from txruntime import ServiceError, Transaction, build_service_node

# Ein System (`inventory`) hostet zwei Module; `billing`/`shipping` je eines.
SPECS = {
    "inventory": ["services:Inventory", "services:InventoryLedger"],
    "billing": ["services:Billing"],
    "shipping": ["services:Shipping"],
}

# Resource-Definition: Programm -> ausführendes System (wie `SYNC_CATALOG`).
CATALOG = {
    "ReserveStock": "inventory",
    "RecordMovement": "inventory",
    "ReadStock": "inventory",
    "CreateInvoice": "billing",
    "CreateShipment": "shipping",
}


class BusinessDxTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="biz-")
        self.transport = InMemoryTransport()
        self.stores: dict[str, Workspace] = {}
        for sysid, specs in SPECS.items():
            store = Workspace(os.path.join(self.tmp, f"{sysid}-store.db"))
            self.stores[sysid] = store
            _node, dispatch = build_service_node(
                sysid, specs,
                Wal(os.path.join(self.tmp, f"{sysid}.db")),
                self.transport, resource=store, retry_schedule=(0, 0, 0),
            )
            self.transport.register(sysid, dispatch)  # Fach-Dispatch statt handle
        self.root = Node(
            "CALLER", Wal(os.path.join(self.tmp, "caller.db")), self.transport,
            retry_schedule=(0, 0, 0),
        )

    def _stock(self, sku: str = "SKU-1") -> int:
        """Festgeschriebener Bestand – nur `inventory` führt Lagerbestand."""
        return self.stores["inventory"].snapshot()["stock"][sku]

    async def _order(self, tx_id: str, order_id: str, qty: int, *, fail: bool = False) -> str:
        t = Transaction(self.root, tx_id, catalog=CATALOG)
        await t.link("ReserveStock", order_id=order_id, sku="SKU-1", qty=qty)
        await t.link("RecordMovement", order_id=order_id, sku="SKU-1", qty=qty)
        await t.link("CreateInvoice", order_id=order_id, amount=42.0)
        await t.link("CreateShipment", order_id=order_id)
        if fail:
            await t.rollback()
            return "ROLLBACK"
        return await t.syncpoint()

    async def test_commit_applies_all_business_effects(self) -> None:
        decision = await self._order("t1", "ORD-1", 2)

        self.assertEqual(decision, "COMMIT")
        inv = self.stores["inventory"].snapshot()
        self.assertEqual(inv["stock"]["SKU-1"], 8)
        self.assertIn("MOV-ORD-1", inv["movements"])
        self.assertIn("INV-ORD-1", self.stores["billing"].snapshot()["invoices"])
        self.assertIn("SHP-ORD-1", self.stores["shipping"].snapshot()["shipments"])

    async def test_rollback_undoes_all_business_effects(self) -> None:
        decision = await self._order("t2", "ORD-2", 2, fail=True)

        self.assertEqual(decision, "ROLLBACK")
        self.assertEqual(self._stock(), 10)  # Bestand unverändert
        self.assertEqual(self.stores["inventory"].snapshot()["movements"], {})
        self.assertEqual(self.stores["billing"].snapshot()["invoices"], {})
        self.assertEqual(self.stores["shipping"].snapshot()["shipments"], {})

    async def test_business_error_propagates_without_side_effects(self) -> None:
        t = Transaction(self.root, "t3", catalog=CATALOG)

        with self.assertRaises(ServiceError):
            await t.link("ReserveStock", order_id="ORD-3", sku="SKU-1", qty=999)

        self.assertEqual(self._stock(), 10)

    async def test_two_modules_of_one_system_form_one_participant(self) -> None:
        """`inventory` hostet zwei Module – im 2PC aber nur EIN Teilnehmer."""
        t = Transaction(self.root, "t4", catalog=CATALOG)

        await t.link("ReserveStock", order_id="ORD-4", sku="SKU-1", qty=2)
        await t.link("RecordMovement", order_id="ORD-4", sku="SKU-1", qty=2)

        self.assertEqual(t.children, ["inventory"])   # ein SYSID, ein Vote
        self.assertEqual(await t.syncpoint(), "COMMIT")
        inv = self.stores["inventory"].snapshot()
        self.assertEqual(inv["stock"]["SKU-1"], 8)
        self.assertIn("MOV-ORD-4", inv["movements"])

    async def test_unknown_program_is_rejected_by_catalog(self) -> None:
        t = Transaction(self.root, "t5", catalog=CATALOG)

        with self.assertRaises(ServiceError):
            await t.link("DoesNotExist", order_id="ORD-5")

    async def test_none_sync_level_is_no_participant(self) -> None:
        """E1: `sync NONE` -> kein Child, kein PREPARE/ROLLBACK – nur lesend."""
        t = Transaction(self.root, "t6", catalog=CATALOG,
                        sync_levels={"ReadStock": "NONE"})

        result = await t.link("ReadStock", sku="SKU-1")

        self.assertEqual(result, {"sku": "SKU-1", "available": 10})
        self.assertEqual(t.children, [])     # inventory ist NICHT Teilnehmer
        self.assertEqual(self._stock(), 10)  # keine Wirkung

    async def test_confirm_sync_level_is_durable_but_not_rolled_back(self) -> None:
        """E1: `sync CONFIRM` -> durabel quittiert, kein 2PC-Teilnehmer, kein Rückroll."""
        t = Transaction(self.root, "t7", catalog=CATALOG,
                        sync_levels={"CreateInvoice": "CONFIRM"})

        await t.link("CreateInvoice", order_id="ORD-7", amount=42.0)

        self.assertEqual(t.children, [])   # billing ist NICHT 2PC-Teilnehmer
        self.assertIn("INV-ORD-7", self.stores["billing"].snapshot()["invoices"])
        await t.rollback()                 # Abbruch der übrigen Tx …
        self.assertIn("INV-ORD-7", self.stores["billing"].snapshot()["invoices"])  # … bleibt

    async def test_2pc_sync_level_is_full_participant(self) -> None:
        """E1: `2PC` (Default) -> Voll-Teilnehmer wie bisher."""
        t = Transaction(self.root, "t8", catalog=CATALOG,
                        sync_levels={"ReserveStock": "2PC"})

        await t.link("ReserveStock", order_id="ORD-8", sku="SKU-1", qty=2)

        self.assertEqual(t.children, ["inventory"])
        self.assertEqual(await t.syncpoint(), "COMMIT")
        self.assertEqual(self._stock(), 8)


if __name__ == "__main__":
    unittest.main()

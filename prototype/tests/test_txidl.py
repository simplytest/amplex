"""Tests für den `txidl`-Generator: `.txidl` -> IR -> Python-Stub.

Beweist (a) das Parsen des Contracts, (b) Location-Transparency im erzeugten
Stub (Z1: kein Host, kein Port, kein SYSID) und (c) den ersten echten DPL-Test:
**generierte** Client-Stubs rufen über den Katalog entfernte Programme auf –
mit propagiertem Transaktionskontext, sodass COMMIT/ROLLBACK über alle Systeme
wirken.
"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType

from services import Workspace
from syncpoint import InMemoryTransport, Node, Wal
from txidl import (
    Contract,
    ParseError,
    catalog,
    generate_client,
    generate_server,
    parse,
    peers,
    python_type,
    render_env,
    render_json,
    sync_levels,
    system_programs,
)
from txruntime import Transaction, build_service_node

IDL_DIR = Path(__file__).resolve().parent.parent / "idl"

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


def _read(name: str) -> str:
    return (IDL_DIR / name).read_text(encoding="utf-8")


def _deployment_contract() -> Contract:
    """Alle Beispiel-Contracts zu EINEM Deployment zusammenführen."""
    systems = [
        system
        for idl in sorted(IDL_DIR.glob("*.txidl"))
        for system in parse(idl.read_text(encoding="utf-8")).systems
    ]
    return Contract(systems)


def _load_module(name: str, source: str) -> ModuleType:
    """Generierten Quelltext als importierbares Modul laden (ohne sys.path)."""
    tmp = tempfile.mkdtemp(prefix="txidl-")
    path = Path(tmp) / f"{name}.py"
    path.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class ParserTest(unittest.TestCase):
    def test_parse_inventory_contract(self) -> None:
        contract = parse(_read("inventory.txidl"))

        self.assertEqual([s.name for s in contract.systems], ["INVENTORY"])
        inventory = contract.systems[0]
        self.assertEqual(inventory.sync, "2PC")
        self.assertEqual(inventory.mode, "pseudoconversational")
        self.assertEqual(inventory.timeout, "5s")

        ops = {op.name: op for op in inventory.operations}
        self.assertEqual(set(ops), {"ReserveStock", "RecordMovement", "ReadStock"})
        reserve = ops["ReserveStock"]
        self.assertEqual(
            [(p.type, p.name) for p in reserve.params],
            [("string", "orderId"), ("string", "sku"), ("int", "qty")],
        )
        self.assertEqual(reserve.results, ["StockReservation"])
        # E1: op-genauer Sync-Level. ReadStock überschreibt, die anderen erben.
        self.assertIsNone(reserve.sync)
        self.assertEqual(ops["ReadStock"].sync, "NONE")

        stock = next(t for t in inventory.types if t.name == "StockReservation")
        self.assertEqual(stock.kind, "state")
        self.assertEqual(
            [(f.type, f.name) for f in stock.fields],
            [("string", "orderId"), ("string", "sku"),
             ("int", "quantity"), ("string", "reservationId")],
        )

    def test_all_contracts_map_programs_to_systems(self) -> None:
        program_to_system: dict[str, str] = {}
        for idl in sorted(IDL_DIR.glob("*.txidl")):
            for system in parse(idl.read_text(encoding="utf-8")).systems:
                for op in system.operations:
                    program_to_system[op.name] = system.name

        self.assertEqual(program_to_system, {
            "ReserveStock": "INVENTORY",
            "RecordMovement": "INVENTORY",
            "ReadStock": "INVENTORY",
            "CreateInvoice": "BILLING",
            "CreateShipment": "SHIPPING",
        })

    def test_syntax_error_reports_line(self) -> None:
        with self.assertRaises(ParseError):
            parse("system X { sync = 2PC\n")  # schließende Klammer fehlt

    def test_python_type_mapping(self) -> None:
        self.assertEqual(python_type("string"), "str")
        self.assertEqual(python_type("decimal"), "float")
        self.assertEqual(python_type("list<int>"), "list[int]")
        self.assertEqual(python_type("ref<Invoice>"), "Invoice")
        self.assertEqual(python_type("StockReservation"), "StockReservation")

    def test_operation_sync_suffix_overrides_or_inherits(self) -> None:
        contract = parse(
            "system S {\n"
            "  sync = 2PC\n"
            "  operation A() -> ()\n"
            "  operation B() -> () sync NONE\n"
            "  operation C() -> () sync CONFIRM compensate Undo\n"
            "}\n"
        )

        ops = {op.name: op for op in contract.systems[0].operations}
        self.assertIsNone(ops["A"].sync)              # erbt den System-Wert
        self.assertEqual(ops["B"].sync, "NONE")
        self.assertEqual(ops["C"].sync, "CONFIRM")
        self.assertEqual(ops["C"].compensate, "Undo")


class CodegenTest(unittest.TestCase):
    def test_client_stub_is_location_transparent(self) -> None:
        src = generate_client(parse(_read("inventory.txidl")))

        self.assertNotIn("://", src)          # keine URL
        self.assertNotIn("http", src.lower())
        self.assertNotIn("sysid", src.lower())  # kein System im Stub
        self.assertIn(
            'await t.link("ReserveStock", order_id=order_id, sku=sku, qty=qty)',
            src,
        )

    def test_client_stub_declares_typed_messages(self) -> None:
        src = generate_client(parse(_read("inventory.txidl")))

        self.assertIn("class StockReservation(TypedDict):", src)
        self.assertIn("    reservationId: str", src)

    def test_server_skeleton_marks_systems_and_operations(self) -> None:
        src = generate_server(parse(_read("inventory.txidl")))

        self.assertIn('@system("INVENTORY")', src)
        self.assertIn("class InventoryServer:", src)
        self.assertIn('@operation("ReserveStock")', src)
        self.assertIn('raise NotImplementedError("ReserveStock")', src)


class GeneratedStubE2ETest(unittest.IsolatedAsyncioTestCase):
    """Der erste echte DPL-Test mit **generierten** Stubs statt Handarbeit."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="idl-e2e-")
        self.transport = InMemoryTransport()
        self.stores: dict[str, Workspace] = {}
        for sysid, specs in SPECS.items():
            store = Workspace(str(Path(self.tmp) / f"{sysid}-store.db"))
            self.stores[sysid] = store
            _node, dispatch = build_service_node(
                sysid, specs,
                Wal(str(Path(self.tmp) / f"{sysid}.db")),
                self.transport, resource=store, retry_schedule=(0, 0, 0),
            )
            self.transport.register(sysid, dispatch)
        self.root = Node(
            "CALLER", Wal(str(Path(self.tmp) / "caller.db")), self.transport,
            retry_schedule=(0, 0, 0),
        )
        # Stubs aus den Contracts generieren und laden – je System ein Modul.
        self.stubs = {
            stem: _load_module(f"gen_{stem}",
                               generate_client(parse(_read(f"{stem}.txidl"))))
            for stem in ("inventory", "billing", "shipping")
        }

    async def test_generated_stubs_commit_all_systems(self) -> None:
        t = Transaction(self.root, "e1", catalog=CATALOG)

        await self.stubs["inventory"].reserve_stock(t, order_id="ORD-1", sku="SKU-1", qty=2)
        await self.stubs["inventory"].record_movement(t, order_id="ORD-1", sku="SKU-1", qty=2)
        await self.stubs["billing"].create_invoice(t, order_id="ORD-1", amount=42.0)
        await self.stubs["shipping"].create_shipment(t, order_id="ORD-1")
        decision = await t.syncpoint()

        self.assertEqual(decision, "COMMIT")
        self.assertEqual(t.children, ["inventory", "billing", "shipping"])
        inv = self.stores["inventory"].snapshot()
        self.assertEqual(inv["stock"]["SKU-1"], 8)
        self.assertIn("MOV-ORD-1", inv["movements"])
        self.assertIn("INV-ORD-1", self.stores["billing"].snapshot()["invoices"])
        self.assertIn("SHP-ORD-1", self.stores["shipping"].snapshot()["shipments"])

    async def test_generated_stubs_rollback_propagates_context(self) -> None:
        t = Transaction(self.root, "e2", catalog=CATALOG)

        await self.stubs["inventory"].reserve_stock(t, order_id="ORD-2", sku="SKU-1", qty=2)
        await self.stubs["inventory"].record_movement(t, order_id="ORD-2", sku="SKU-1", qty=2)
        await self.stubs["billing"].create_invoice(t, order_id="ORD-2", amount=42.0)
        await self.stubs["shipping"].create_shipment(t, order_id="ORD-2")
        await t.rollback()

        self.assertEqual(self.stores["inventory"].snapshot()["stock"]["SKU-1"], 10)  # nichts wirksam
        self.assertEqual(self.stores["inventory"].snapshot()["movements"], {})
        self.assertEqual(self.stores["billing"].snapshot()["invoices"], {})
        self.assertEqual(self.stores["shipping"].snapshot()["shipments"], {})


class DeploymentTest(unittest.TestCase):
    """Katalog/Deployment wird aus der IDL abgeleitet – nicht handgepflegt."""

    def test_catalog_equals_hand_written_deployment(self) -> None:
        """Die generierte Resource-Definition == die bisherige Handverdrahtung."""
        self.assertEqual(catalog(_deployment_contract()), CATALOG)

    def test_system_programs_group_by_system(self) -> None:
        programs = system_programs(_deployment_contract())

        self.assertEqual(programs["inventory"], ["ReserveStock", "RecordMovement", "ReadStock"])
        self.assertEqual(programs["billing"], ["CreateInvoice"])
        self.assertEqual(programs["shipping"], ["CreateShipment"])

    def test_peers_are_sorted_and_deduplicated(self) -> None:
        """Drei Systeme – obwohl `inventory` zwei Programme hostet, nur EIN Peer."""
        self.assertEqual(peers(_deployment_contract()), ["billing", "inventory", "shipping"])

    def test_env_render_is_ready_for_the_app_container(self) -> None:
        env = render_env(_deployment_contract())

        self.assertIn(
            "SYNC_CATALOG=CreateInvoice=billing,ReserveStock=inventory,"
            "RecordMovement=inventory,ReadStock=inventory,CreateShipment=shipping\n",
            env,
        )
        # E1: op-genauer Sync-Level (ReadStock überschreibt das System-2PC).
        self.assertIn(
            "SYNC_LEVELS=CreateInvoice=2PC,ReserveStock=2PC,"
            "RecordMovement=2PC,ReadStock=NONE,CreateShipment=2PC\n",
            env,
        )
        self.assertIn("SYNC_PEERS=billing,inventory,shipping\n", env)

    def test_json_render_structure(self) -> None:
        data = json.loads(render_json(_deployment_contract()))

        self.assertEqual(data["catalog"], CATALOG)
        self.assertEqual(data["peers"], ["billing", "inventory", "shipping"])
        self.assertEqual(data["systems"]["inventory"], ["ReserveStock", "RecordMovement", "ReadStock"])
        self.assertEqual(data["sync_levels"]["ReadStock"], "NONE")
        self.assertEqual(data["sync_levels"]["ReserveStock"], "2PC")

    def test_sync_levels_take_operation_override(self) -> None:
        """E1: op-genaues `sync` überschreibt den System-Wert, sonst gilt er."""
        contract = parse(
            "system S {\n  sync = 2PC\n"
            "  operation A() -> ()\n"
            "  operation B() -> () sync NONE\n}\n"
        )

        self.assertEqual(sync_levels(contract), {"A": "2PC", "B": "NONE"})

    def test_duplicate_program_across_systems_is_rejected(self) -> None:
        contract = parse(
            "system A { operation Op() -> () }\n"
            "system B { operation Op() -> () }\n"
        )

        with self.assertRaises(ParseError):
            catalog(contract)


if __name__ == "__main__":
    unittest.main()

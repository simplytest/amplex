"""Tests für die Konfigurations-App: Bearbeiten, Deployment erzeugen, Registry.

Beweist (a) die Contract-Bearbeitung samt Schutz vor Path-Traversal und kaputter
Syntax, (b) das Erzeugen des Deployments aus der App und (c) die **Registrierung**
– ein laufendes System antwortet auf `REGISTRY` und wird gegen den Contract
gehalten (Drift).
"""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from services import Workspace
from syncpoint import HttpTransport, InMemoryTransport, Wal
from txidl import registry, workspace
from txidl.inspect import overview
from txruntime import REGISTRY, build_service_node

IDL_DIR = Path(__file__).resolve().parent.parent / "idl"

_VALID = (
    "system WAREHOUSE {\n"
    "  sync = 2PC\n"
    "  operation PickItem(string sku) -> string\n"
    "}\n"
)


class WorkspaceEditTest(unittest.TestCase):
    """Bearbeiten: Contracts laden/schreiben."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="cfg-edit-"))

    def test_list_and_read_sample_contracts(self) -> None:
        names = [c["name"] for c in workspace.list_contracts(str(IDL_DIR))]

        self.assertEqual(names, ["billing.txidl", "inventory.txidl", "shipping.txidl"])
        data = workspace.read_contract(str(IDL_DIR), "inventory.txidl")
        self.assertTrue(data["exists"])
        self.assertIn("system INVENTORY", data["content"])

    def test_read_missing_contract_is_empty(self) -> None:
        data = workspace.read_contract(str(self.tmp), "new.txidl")

        self.assertFalse(data["exists"])
        self.assertEqual(data["content"], "")

    def test_write_valid_contract_creates_file(self) -> None:
        result = workspace.write_contract(str(self.tmp), "warehouse.txidl", _VALID)

        self.assertTrue(result["written"])
        self.assertTrue(result["ok"])
        self.assertEqual(result["problems"], [])
        self.assertTrue((self.tmp / "warehouse.txidl").is_file())

    def test_write_invalid_syntax_is_refused(self) -> None:
        result = workspace.write_contract(str(self.tmp), "broken.txidl", "system X { sync=2PC\n")

        self.assertFalse(result["written"])
        self.assertIn("Zeile", result["error"])
        self.assertFalse((self.tmp / "broken.txidl").exists())  # nichts geschrieben

    def test_path_traversal_is_rejected(self) -> None:
        for bad in ("../evil.txidl", "/etc/passwd.txidl", "sub/dir.txidl", "noext"):
            with self.assertRaises(ValueError):
                workspace.safe_path(str(self.tmp), bad)


class DeploymentFromAppTest(unittest.TestCase):
    """Deployment erzeugen – wie `txidl deploy`, nur aus der App."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="cfg-dep-"))
        self.idl = self.tmp / "idl"
        self.idl.mkdir()
        (self.idl / "warehouse.txidl").write_text(_VALID, encoding="utf-8")

    def test_write_deployment_creates_env_and_json(self) -> None:
        result = workspace.write_deployment(str(self.idl), str(self.tmp / "gen"))

        self.assertTrue(result["written"])
        self.assertEqual(result["catalog"], {"PickItem": "warehouse"})
        self.assertEqual(result["peers"], ["warehouse"])
        env = (self.tmp / "gen" / "deployment.env").read_text(encoding="utf-8")
        self.assertIn("SYNC_CATALOG=PickItem=warehouse\n", env)
        data = json.loads((self.tmp / "gen" / "deployment.json").read_text(encoding="utf-8"))
        self.assertEqual(data["systems"], {"warehouse": ["PickItem"]})

    def test_broken_contract_blocks_deployment(self) -> None:
        (self.idl / "broken.txidl").write_text("system X { sync=2PC\n", encoding="utf-8")

        result = workspace.write_deployment(str(self.idl), str(self.tmp / "gen"))

        self.assertFalse(result["written"])
        self.assertFalse((self.tmp / "gen" / "deployment.env").exists())


class RegistryMergeTest(unittest.TestCase):
    """Soll (Contract) gegen Ist (laufendes System) halten."""

    def test_expected_programs_from_overview(self) -> None:
        data = overview([str(IDL_DIR / "inventory.txidl"), str(IDL_DIR / "billing.txidl")])

        expected = registry.expected_programs(data)
        self.assertEqual(expected["inventory"], ["ReserveStock", "RecordMovement", "ReadStock"])
        self.assertEqual(expected["billing"], ["CreateInvoice"])

    def test_merge_reports_missing_and_extra(self) -> None:
        expected = {"inventory": ["ReserveStock", "RecordMovement"]}
        live = {"inventory": {"reachable": True, "registry": {"programs": ["ReserveStock", "Ghost"]}}}

        row = registry.merge(expected, live)["inventory"]
        self.assertEqual(row["missing"], ["RecordMovement"])
        self.assertEqual(row["extra"], ["Ghost"])

    def test_merge_unreachable_is_no_answer(self) -> None:
        rows = registry.merge(
            {"inventory": ["ReserveStock"]},
            {"inventory": {"reachable": False, "error": "boom"}},
        )

        self.assertFalse(rows["inventory"]["reachable"])
        self.assertIsNone(rows["inventory"]["live"])
        self.assertEqual(rows["inventory"]["missing"], ["ReserveStock"])

    def test_report_ok_when_live_matches_contract(self) -> None:
        data = {"systems_programs": {"inventory": ["ReserveStock"]}}
        live = {"inventory": {"reachable": True, "registry": {"programs": ["ReserveStock"]}}}

        report = registry.report(data, ["inventory"], 8080, live=live)
        self.assertTrue(report["ok"])
        self.assertEqual(report["drift"], [])


class RegistryVerbTest(unittest.IsolatedAsyncioTestCase):
    """Ein System registriert, was es hostet – und antwortet auf die Abfrage."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="cfg-verb-"))

    async def test_service_node_answers_registry(self) -> None:
        _node, dispatch = build_service_node(
            "inventory",
            ["services:Inventory", "services:InventoryLedger"],
            Wal(str(self.tmp / "wal.db")),
            InMemoryTransport(),
            resource=Workspace(str(self.tmp / "store.db")),
            retry_schedule=(0, 0, 0),
        )

        answer = await dispatch({"type": REGISTRY})

        self.assertEqual(answer["sysid"], "inventory")
        self.assertEqual(answer["system"], "INVENTORY")
        self.assertEqual(answer["modules"],
                         ["services:Inventory", "services:InventoryLedger"])
        self.assertEqual(answer["programs"], ["ReadStock", "RecordMovement", "ReserveStock"])


class RegistryLiveHttpTest(unittest.IsolatedAsyncioTestCase):
    """`registry.query_one` gegen einen wirklich laufenden Knoten (HTTP)."""

    async def test_query_one_against_live_node(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="cfg-live-"))
        transport = HttpTransport({})
        _node, dispatch = build_service_node(
            "billing", ["services:Billing"], Wal(str(tmp / "wal.db")), transport,
            resource=Workspace(str(tmp / "store.db")), retry_schedule=(0, 0, 0),
        )
        transport.register("billing", dispatch)
        url = await transport.start(host="127.0.0.1", port=0)
        try:
            loop = asyncio.get_running_loop()
            probe = await loop.run_in_executor(
                None, lambda: registry.query_one(url, timeout=2.0)
            )
        finally:
            await transport.close()

        self.assertTrue(probe["reachable"])
        self.assertEqual(probe["registry"]["sysid"], "billing")
        self.assertEqual(probe["registry"]["programs"], ["CreateInvoice"])


if __name__ == "__main__":
    unittest.main()

"""Tests für den duraben Fach-Workspace als 2PC-Resource-Adapter.

Beweist die Spec-Kerntrennung (Spec §5, Phase 0 und §3.2): Fachaustausch wird nur
*gestaged* (reservieren/sperren, **nicht** anwenden); PREPARE prüft die
Ausführbarkeit erneut und setzt die durabile Sperre (`ws_prepared`); erst COMMIT
wendet atomar an; ROLLBACK verwirft. Belegt außerdem Idempotenz
(Recovery-sicher), dass eine gesetzte Sperre einen Neustart übersteht und dass
sie konkurrierende Teilnehmer blockiert.
"""
from __future__ import annotations

import os
import tempfile
import unittest

from services import Workspace


class WorkspaceStagingTest(unittest.TestCase):
    """Gestagete Arbeit bleibt unsichtbar, bis COMMIT (oder wird verworfen)."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="ws-")
        self.path = os.path.join(self.tmp, "store.db")
        self.ws = Workspace(self.path)

    def test_seed_is_written_once(self) -> None:
        self.assertEqual(self.ws.snapshot()["stock"], {"SKU-1": 10, "SKU-2": 1})
        reopened = Workspace(self.path)  # zweites Öffnen darf nicht neu seeden
        self.assertEqual(reopened.snapshot()["stock"], {"SKU-1": 10, "SKU-2": 1})

    def test_staging_does_not_apply(self) -> None:
        self.ws.reserve_stock("t1", "ORD-1", "SKU-1", 2)
        self.ws.record_movement("t1", "ORD-1", "SKU-1", 2)

        snap = self.ws.snapshot()  # festgeschriebener Zustand bleibt unberührt
        self.assertEqual(snap["stock"]["SKU-1"], 10)
        self.assertEqual(snap["movements"], {})

    def test_staging_survives_restart(self) -> None:
        self.ws.reserve_stock("t1", "ORD-1", "SKU-1", 2)

        restarted = Workspace(self.path)  # Neustart: Vormerkung ist durabel
        restarted.commit("t1")

        self.assertEqual(restarted.snapshot()["stock"]["SKU-1"], 8)

    def test_prepare_does_not_apply(self) -> None:
        self.ws.reserve_stock("t1", "ORD-1", "SKU-1", 2)

        self.assertTrue(self.ws.prepare("t1"))
        # reserviert/gesperrt, aber NICHT angewendet (Spec §3.2)
        self.assertEqual(self.ws.snapshot()["stock"]["SKU-1"], 10)

    def test_commit_applies_all_staged_ops(self) -> None:
        self.ws.reserve_stock("t1", "ORD-1", "SKU-1", 2)
        self.ws.record_movement("t1", "ORD-1", "SKU-1", 2)
        self.assertTrue(self.ws.prepare("t1"))

        self.ws.commit("t1")

        snap = self.ws.snapshot()
        self.assertEqual(snap["stock"]["SKU-1"], 8)
        self.assertIn("MOV-ORD-1", snap["movements"])

    def test_rollback_discards_staged_ops(self) -> None:
        self.ws.reserve_stock("t1", "ORD-1", "SKU-1", 2)
        self.assertTrue(self.ws.prepare("t1"))

        self.ws.rollback("t1")

        snap = self.ws.snapshot()
        self.assertEqual(snap["stock"]["SKU-1"], 10)
        self.assertEqual(snap["movements"], {})

    def test_commit_is_idempotent(self) -> None:
        self.ws.reserve_stock("t1", "ORD-1", "SKU-1", 2)
        self.ws.prepare("t1")

        self.ws.commit("t1")
        self.ws.commit("t1")  # Wiederholung (Recovery) darf nicht doppelt abbuchen

        self.assertEqual(self.ws.snapshot()["stock"]["SKU-1"], 8)

    def test_rollback_is_idempotent_and_does_not_undo_committed(self) -> None:
        self.ws.reserve_stock("t1", "ORD-1", "SKU-1", 2)
        self.ws.prepare("t1")
        self.ws.commit("t1")

        self.ws.rollback("t1")  # bereits angewendet -> darf nichts rückgängig machen
        self.ws.rollback("t1")

        self.assertEqual(self.ws.snapshot()["stock"]["SKU-1"], 8)


class WorkspaceLockTest(unittest.TestCase):
    """PREPARE setzt eine durabile Sperre; sie blockiert Konkurrenten."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="wslock-")
        self.path = os.path.join(self.tmp, "store.db")
        self.ws = Workspace(self.path)

    def test_foreign_staging_stays_invisible_until_locked(self) -> None:
        # Ohne PREPARE ist eine fremde Vormerkung noch nicht sichtbar.
        self.ws.reserve_stock("t1", "ORD-1", "SKU-2", 1)
        self.ws.reserve_stock("t2", "ORD-2", "SKU-2", 1)  # erlaubt: t1 nicht gesperrt
        self.assertTrue(self.ws.prepare("t1"))   # t1 reserviert SKU-2 dauerhaft
        self.assertFalse(self.ws.prepare("t2"))  # t2: Bestand jetzt verplant -> ABORT

    def test_lock_survives_restart(self) -> None:
        self.ws.reserve_stock("t1", "ORD-1", "SKU-2", 1)
        self.assertTrue(self.ws.prepare("t1"))

        restarted = Workspace(self.path)  # Neustart: die Sperre ist durabel
        with self.assertRaises(ValueError):
            restarted.reserve_stock("t2", "ORD-2", "SKU-2", 1)

    def test_rollback_releases_lock(self) -> None:
        self.ws.reserve_stock("t1", "ORD-1", "SKU-1", 8)
        self.ws.reserve_stock("t2", "ORD-2", "SKU-1", 8)
        self.assertTrue(self.ws.prepare("t1"))
        self.assertFalse(self.ws.prepare("t2"))  # 8 + 8 > 10 -> Konflikt

        self.ws.rollback("t1")                   # Sperre freigegeben
        self.assertTrue(self.ws.prepare("t2"))   # jetzt ausführbar


if __name__ == "__main__":
    unittest.main()

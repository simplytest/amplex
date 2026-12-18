"""Beweist die Timeout- & Eskalations-Policy (`timeout-eskalations-policy.md`).

Der Leitsatz lautet: **Ein Timeout ist niemals eine Entscheidung.** Diese Tests
prüfen die verbindliche Reaktionstabelle (§5), den Backoff mit Jitter (§6) und
die Eskalationsleiter (§7) – deterministisch, ohne echte Wartezeit.

Ausführen (aus `prototype/`):  python3 -m unittest tests.test_timeout_policy -v
"""
from __future__ import annotations

import os
import tempfile
import unittest

from syncpoint import InMemoryTransport, LocalResource, Node, Role, TxState, Vote, Wal


def _recording_sleeper(sink: list[float]):
    async def _sleep(delay: float) -> None:
        sink.append(delay)

    return _sleep


async def _instant(_delay: float) -> None:
    return None


class TimeoutPolicyTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="timeout-")
        self.transport = InMemoryTransport()

    def _node(
        self,
        sysid: str,
        *,
        children=(),
        resource=None,
        retry=(1, 2, 5, 10, 30, 60),
        sleeper=_instant,
        jitter: float = 0.2,
    ) -> Node:
        return Node(
            sysid,
            Wal(os.path.join(self.tmp, f"{sysid}.db")),
            self.transport,
            resource,
            children=children,
            retry_schedule=retry,
            sleeper=sleeper,
            jitter=jitter,
        )

    # ---- §5 Zone Alpha: Abbruch ist immer sicher ------------------------
    async def test_zone_alpha_root_aborts_when_child_unreachable(self) -> None:
        """Root, Votes unvollständig, Kind dauerhaft unerreichbar -> ABORT (§5)."""
        a = self._node("A", children=["B"])  # B ist nirgends registriert

        decision = await a.run_transaction("tx1")

        self.assertEqual(decision, "ABORT")
        self.assertEqual(a.wal.get("tx1")["decision"], "ABORT")

    async def test_zone_alpha_participant_votes_abort_when_own_child_unreachable(self) -> None:
        """PREPARE offen, eigenes Kind unerreichbar -> VOTE_ABORT, kein Commit (§5)."""
        b = self._node("B", children=["C"])  # C fehlt -> nie eine Antwort

        reply = await b.handle({"type": "PREPARE", "tx_id": "tx1", "from": "A"})

        self.assertEqual(reply["vote"], Vote.ABORT.value)
        self.assertEqual(b.wal.get("tx1")["state"], TxState.VOTE_ABORT.value)  # Zone Alpha

    # ---- §5 Zone Beta: nie einseitig umkehren ---------------------------
    async def test_zone_beta_participant_never_reverses_on_timeout(self) -> None:
        """Teilnehmer hat COMMIT gevotet, Decision bleibt aus -> in-doubt, Sperre hält (§5)."""
        a = self._node("A", children=["C"])
        c = self._node("C", resource=LocalResource())

        self.transport.block("C", "COMMIT")  # Decision erreicht C nie
        await a.run_transaction("tx1")

        self.assertEqual(c.wal.get("tx1")["state"], TxState.PREPARED.value)  # Zone Beta
        self.assertIsNone(c.wal.get("tx1")["decision"])
        # Beim Neustart + unerreichbarem Parent darf C NICHT abbrechen.
        self.transport.block("A")
        c2 = self._node("C", resource=LocalResource())
        await c2.recover()
        self.assertEqual(c2.wal.get("tx1")["state"], TxState.PREPARED.value)
        self.assertEqual(c2.resource.rolled_back, [])  # nie umgekehrt

    async def test_zone_beta_commit_holder_only_retries_until_ack(self) -> None:
        """Root hat COMMITTED geschrieben, Kind ohne ACK -> Decision bleibt COMMIT (§5)."""
        a = self._node("A", children=["C"])
        c = self._node("C", resource=LocalResource())

        self.transport.block("C", "COMMIT")
        decision = await a.run_transaction("tx1")

        self.assertEqual(decision, "COMMIT")                       # nie umgekehrt
        self.assertEqual(a.wal.get("tx1")["decision"], "COMMIT")   # Point of No Return steht
        self.assertEqual(c.resource.committed, [])                 # noch nicht angewendet

    # ---- §7 Eskalationsleiter: nur sichtbar machen -----------------------
    async def test_escalation_flags_attention_without_deciding(self) -> None:
        """Fehlendes ACK macht die Tx sichtbar (NEEDS_ATTENTION), kippt aber nichts (§7)."""
        a = self._node("A", children=["C"])
        self._node("C", resource=LocalResource())

        self.transport.block("C", "COMMIT")
        await a.run_transaction("tx1")

        cur = a.wal.get("tx1")
        self.assertTrue(cur["attention"])                 # Stufe 3: NEEDS_ATTENTION
        self.assertEqual(cur["decision"], "COMMIT")       # Entscheidung unangetastet
        self.assertIn("C", a.wal.pending_children("tx1"))  # offenes Kind bleibt sichtbar
        self.assertEqual([al["tx_id"] for al in a.wal.alerts()], ["tx1"])

    # ---- §6 Backoff-Policy: feste Kaskade + Jitter -----------------------
    async def test_backoff_follows_configured_schedule(self) -> None:
        """Ohne Jitter werden exakt die Backoff-Stufen abgewartet (§6)."""
        delays: list[float] = []
        a = self._node("A", children=["B"], retry=(1, 2, 4), sleeper=_recording_sleeper(delays), jitter=0.0)

        await a.run_transaction("tx1")  # B unerreichbar -> alle Retries laufen

        # Backoff greift zweimal: erst beim PREPARE (Vote-Phase), dann beim
        # Durchsetzen der ABORT-Entscheidung. 0. Versuch jeweils sofort.
        self.assertEqual(delays, [1, 2, 4, 1, 2, 4])

    async def test_jitter_stays_within_plus_minus_20_percent(self) -> None:
        """Jitter streut, bleibt aber im ±20 %-Fenster (§6)."""
        a = self._node("A", jitter=0.2)

        values = [a._jitter(10.0) for _ in range(200)]

        self.assertTrue(all(8.0 <= v <= 12.0 for v in values))
        self.assertGreater(len(set(values)), 1)  # tatsächlich gestreut, nicht konstant

    # ---- §5 Recovery: in-doubt ist kein Abbruch --------------------------
    async def test_presumed_abort_when_parent_has_no_entry(self) -> None:
        """Kennt der Parent die Tx nicht (Presumed Abort), darf der Teilnehmer verwerfen (§6.3)."""
        # Teilnehmer hat PREPARED durable, aber der Parent kennt die Tx nicht (mehr).
        self._node("A")  # erreichbarer Parent ohne Eintrag -> STATUS(decision=None)
        c = self._node("C", resource=LocalResource())
        c.wal.begin_local("tx1", Role.PARTICIPANT, parent_sysid="A")
        c.wal.set_state("tx1", TxState.PREPARED)

        await c.recover()

        self.assertEqual(c.wal.get("tx1")["decision"], "ABORT")
        self.assertIn("tx1", c.resource.rolled_back)


if __name__ == "__main__":
    unittest.main()

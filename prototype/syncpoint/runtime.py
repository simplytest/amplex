"""Runtime-Knoten: gleichzeitig Teilnehmer (nach oben) und Koordinator (nach unten).

Implementiert Basis-Spec (2PC-Safety, fsync vor Versand), Hierarchie-Spec
(UND-Aggregation, 'unbekanntes Kind = kein Commit') sowie die Timeout-Policy
(Zone Alpha/Beta: kein einseitiger Abbruch in Zone Beta, Backoff mit Jitter,
Eskalation als reine Sichtbarkeit).

Kern der Hierarchie: ein Knoten kennt **nur seine unmittelbaren Nachbarn** –
nach oben seinen Parent (aus dem PREPARE), nach unten seine `children`
(lokaler Vertrag). Die Wurzel ist der einzige Entscheider; jeder andere Knoten
leitet die Entscheidung nach unten weiter und ackt erst, wenn sein ganzer
Teilbaum fertig ist.

Der **Timeout ist nie eine Entscheidung** (Timeout-Policy §1): Er löst Retry,
Backoff oder Eskalation aus – ein `ABORT` ist ausschließlich in Zone Alpha
zulässig (noch kein `COMMIT`-Vote, noch keine Entscheidung).
"""
from __future__ import annotations

import asyncio
import logging
import random
from typing import Callable, Iterable, Optional, Sequence

from .model import ZONE_BETA, MsgType, Role, TxState, Vote
from .transport import InMemoryTransport, NodeUnreachable
from .wal import Wal

log = logging.getLogger("syncpoint")

DEFAULT_RETRY: tuple[float, ...] = (1, 2, 5, 10, 30, 60)


class LocalResource:
    """Stellvertreter für den Fachadapter (prepare/commit/rollback + Undo).

    `commit`/`rollback` sind idempotent und hängen nicht von In-Memory-Zustand ab
    -> funktionieren damit auch nach einem Neustart (Recovery).
    """

    def __init__(self, fail_prepare: bool = False) -> None:
        self.fail_prepare = fail_prepare
        self.committed: list[str] = []
        self.rolled_back: list[str] = []
        self.prepared: set[str] = set()

    def prepare(self, tx_id: str) -> bool:
        if self.fail_prepare:
            return False
        self.prepared.add(tx_id)
        return True

    def commit(self, tx_id: str) -> None:
        self.prepared.discard(tx_id)
        if tx_id not in self.committed:
            self.committed.append(tx_id)

    def rollback(self, tx_id: str) -> None:
        self.prepared.discard(tx_id)
        if tx_id not in self.rolled_back:
            self.rolled_back.append(tx_id)


class Node:
    """Ein Runtime-Knoten.

    `children` ist der lokale Vertrag nach unten (die SYSIDs, an die dieser
    Knoten PREPARE/DECISION propagiert). Die Wurzel nutzt `run_transaction`,
    mittlere Knoten reagieren auf PREPARE des Parents. `recover()` bildet den
    Neustart nach einem Crash ab und deckt beide Rollen in einem Durchlauf ab.
    """

    def __init__(
        self,
        sysid: str,
        wal: Wal,
        transport: InMemoryTransport,
        resource: Optional[LocalResource] = None,
        *,
        children: Sequence[str] = (),
        retry_schedule: Sequence[float] = DEFAULT_RETRY,
        sleeper: Callable[[float], object] = asyncio.sleep,
        jitter: float = 0.2,
    ) -> None:
        self.sysid = sysid
        self.wal = wal
        self.transport = transport
        self.resource = resource or LocalResource()
        self.children = tuple(children)
        self.retry_schedule = tuple(retry_schedule)
        self._sleep = sleeper
        self._jitter_fraction = jitter
        transport.register(sysid, self.handle)

    # ================= Koordinator (nach unten) =================
    async def run_transaction(
        self, tx_id: str, children: Optional[Iterable[str]] = None
    ) -> str:
        """Nur die Wurzel: PREPARE an die Children, entscheiden, durchsetzen."""
        child_list = list(self.children if children is None else children)
        self.wal.begin_local(tx_id, Role.COORDINATOR, children=child_list)
        self.wal.set_state(tx_id, TxState.PREPARING)

        decision = await self._decide(tx_id, child_list)
        self.wal.decide(tx_id, decision)  # fsync VOR dem Versand -> I5
        self._apply_local(tx_id, decision)

        await self._enforce(tx_id, child_list, decision)
        if self.wal.all_acked(tx_id):
            self.wal.set_state(tx_id, TxState.DONE)
        return decision

    async def _decide(self, tx_id: str, children: list[str]) -> str:
        vote = await self._prepare_subtree(tx_id, children)
        return "COMMIT" if vote is Vote.COMMIT else "ABORT"

    async def _prepare_subtree(self, tx_id: str, children: list[str]) -> Vote:
        """UND-Aggregation: COMMIT nur, wenn lokal OK UND *alle* Kinder COMMIT."""
        if not self.resource.prepare(tx_id):
            return Vote.ABORT
        for child in children:
            vote = await self._ask_prepare(child, tx_id)
            self.wal.record_vote(tx_id, child, vote)
            if vote is Vote.ABORT:
                return Vote.ABORT
        return Vote.COMMIT

    async def _ask_prepare(self, child: str, tx_id: str) -> Vote:
        reply = await self._send_retry(child, {"type": MsgType.PREPARE.value, "tx_id": tx_id})
        if reply is None:
            return Vote.ABORT  # unbekanntes Kind -> kein Commit (Sicherheit)
        return Vote(reply["vote"])

    async def _enforce(self, tx_id: str, children: Iterable[str], decision: str) -> None:
        mtype = MsgType.COMMIT.value if decision == "COMMIT" else MsgType.ROLLBACK.value
        for child in children:
            reply = await self._send_retry(
                child, {"type": mtype, "tx_id": tx_id, "from": self.sysid}
            )
            if reply and reply.get("ack"):
                self.wal.mark_acked(tx_id, child)
            else:
                # Kein ACK -> Entscheidung bleibt offen: GC blockiert. Die Eskalation
                # macht das nur *sichtbar*, sie kehrt nichts um (Timeout-Policy §7).
                self.wal.flag_attention(tx_id)
                self.wal.flag_child_attention(tx_id, child)
                log.warning(
                    "NEEDS_ATTENTION: %s wartet auf ACK von %s (tx=%s, %s)",
                    self.sysid, child, tx_id, decision,
                )

    def _zone_beta(self, tx_id: str) -> bool:
        """Zone Beta: COMMIT gevotet oder Entscheidung erhalten -> nie einseitig umkehren."""
        cur = self.wal.get(tx_id)
        return cur is not None and TxState(cur["state"]) in ZONE_BETA

    def _apply_local(self, tx_id: str, decision: str) -> None:
        if decision == "COMMIT":
            self.resource.commit(tx_id)
        else:
            self.resource.rollback(tx_id)

    async def _send_retry(self, to: str, msg: dict) -> Optional[dict]:
        msg = {**msg, "from": self.sysid}
        for delay in (0, *self.retry_schedule):
            if delay:
                await self._sleep(self._jitter(delay))
            try:
                return await self.transport.send(to, msg)
            except NodeUnreachable:
                continue
        return None

    def _jitter(self, delay: float) -> float:
        """±`jitter`-Streuung gegen synchronisierte Retry-Stürme (Policy §6)."""
        if not self._jitter_fraction:
            return delay
        return delay * (1 + random.uniform(-self._jitter_fraction, self._jitter_fraction))

    # ================= Teilnehmer (nach oben) =================
    async def handle(self, msg: dict) -> dict:
        """Transport-Einstieg: verteilt Protokollnachrichten auf die Handler."""
        mtype = msg["type"]
        if mtype == MsgType.PREPARE.value:
            return await self._on_prepare(msg)
        if mtype == MsgType.COMMIT.value:
            return await self._on_commit(msg["tx_id"])
        if mtype == MsgType.ROLLBACK.value:
            return await self._on_rollback(msg["tx_id"])
        if mtype == MsgType.STATUS.value:
            return self._on_status(msg["tx_id"])
        raise ValueError(f"unbekannter Nachrichtentyp: {mtype}")

    async def _on_prepare(self, msg: dict) -> dict:
        tx_id = msg["tx_id"]
        cur = self.wal.get(tx_id)
        if cur is not None:  # idempotent: dieselbe Antwort wiederholen
            if cur["decision"] == "ABORT" or cur["state"] == TxState.VOTE_ABORT.value:
                return {"vote": Vote.ABORT.value}
            return {"vote": Vote.COMMIT.value}

        # Parent aus der Nachricht; Children aus dem lokalen Vertrag (kein Leak nach oben).
        self.wal.begin_local(
            tx_id, Role.PARTICIPANT, parent_sysid=msg.get("from"), children=self.children
        )
        # Durable (Zone Alpha) VOR dem Sperren/Reservieren: stürzt der Knoten
        # zwischen Lock und Vote ab, ist die Tx als offene PREPARING-Tx
        # wiederherstellbar -> kein verwaister Lock (WAL-Spec §4).
        self.wal.set_state(tx_id, TxState.PREPARING)
        vote = await self._prepare_subtree(tx_id, list(self.children))
        if vote is Vote.ABORT:
            self.wal.set_state(tx_id, TxState.VOTE_ABORT)  # Zone Alpha
            return {"vote": Vote.ABORT.value}
        self.wal.set_state(tx_id, TxState.PREPARED)  # Zone Beta betreten
        return {"vote": Vote.COMMIT.value}

    async def _on_commit(self, tx_id: str) -> dict:
        cur = self.wal.get(tx_id)
        if cur is not None and cur["state"] == TxState.DONE.value:
            return {"ack": True}
        if cur is not None and (
            cur["decision"] == "ABORT" or cur["state"] == TxState.VOTE_ABORT.value
        ):
            raise AssertionError("I1-Bruch: COMMIT nach eigenem ABORT-Vote/erhaltener ABORT-Entscheidung")
        self.wal.decide(tx_id, "COMMIT")  # idempotent bei gleicher Entscheidung (I4/I6)
        self._apply_local(tx_id, "COMMIT")
        # Entscheidung nach unten durchsetzen, BEVOR nach oben geackt wird.
        await self._enforce(tx_id, self.wal.pending_children(tx_id), "COMMIT")
        if not self.wal.all_acked(tx_id):
            return {"ack": False}  # Teilbaum noch offen -> Parent fragt erneut
        self.wal.set_state(tx_id, TxState.DONE)
        return {"ack": True}

    async def _on_rollback(self, tx_id: str) -> dict:
        cur = self.wal.get(tx_id)
        if cur is not None and cur["state"] == TxState.DONE.value:
            return {"ack": True}
        if cur is not None and cur["decision"] == "COMMIT":
            raise AssertionError("I1-Bruch: ROLLBACK nach erhaltener COMMIT-Entscheidung")
        self.wal.decide(tx_id, "ABORT")  # idempotent bei gleicher Entscheidung (I4/I6)
        self._apply_local(tx_id, "ABORT")
        await self._enforce(tx_id, self.wal.pending_children(tx_id), "ABORT")
        if not self.wal.all_acked(tx_id):
            return {"ack": False}
        self.wal.set_state(tx_id, TxState.DONE)
        return {"ack": True}

    def _on_status(self, tx_id: str) -> dict:
        cur = self.wal.get(tx_id)
        if cur is None:
            return {"state": None, "decision": None}  # unbekannt -> Presumed Abort
        return {"state": cur["state"], "decision": cur["decision"]}

    # ================= Recovery =================
    async def recover(self) -> None:
        """Neustart: eine rollenübergreifende Sicht über beide Rollen.

        Reihenfolge pro Transaktion:
          1. Entscheidung beschaffen – entweder liegt sie schon vor (Koordinator),
             oder sie wird oben erfragt (in-doubt-Teilnehmer), oder sie wird
             per Presumed Abort gesetzt (Wurzel, die vor der Entscheidung starb).
          2. Lokale Wirkung anwenden (idempotent).
          3. Entscheidung nach unten durchsetzen und erst bei vollständigem
             Teilbaum abschließen (DONE).
        """
        for tx in self.wal.unfinished():
            tx_id, state, decision = tx["tx_id"], tx["state"], tx["decision"]

            if decision is None:
                parent = self.wal.parent_of(tx_id)
                if parent is None:
                    decision = "ABORT"  # Wurzel, die vor der Entscheidung starb
                elif state == TxState.PREPARED.value:
                    # In-doubt-Teilnehmer (Zone Beta): Entscheidung oben erfragen.
                    # Ist der Parent *unerreichbar*, bleibt die Tx in-doubt: die
                    # Sperre wird gehalten und nur eskaliert. Es gibt keinen
                    # 'einfach freigeben'-Pfad (das bräche I1, Spec §6.2).
                    reply = await self._send_retry(
                        parent, {"type": MsgType.STATUS.value, "tx_id": tx_id}
                    )
                    if reply is None:
                        self.wal.flag_attention(tx_id)
                        log.warning(
                            "NEEDS_ATTENTION: %s in-doubt, Parent %s unerreichbar (tx=%s)",
                            self.sysid, parent, tx_id,
                        )
                        continue  # Sperre halten, keine Entscheidung, kein DONE
                    decision = reply.get("decision")
                    if decision is None:
                        decision = "ABORT"  # Parent kennt die Tx nicht -> Presumed Abort
                else:
                    decision = "ABORT"  # noch Zone Alpha -> sicher abbrechen
            self.wal.decide(tx_id, decision)

            self._apply_local(tx_id, decision)
            await self._enforce(tx_id, self.wal.pending_children(tx_id), decision)
            if self.wal.all_acked(tx_id):
                self.wal.set_state(tx_id, TxState.DONE)

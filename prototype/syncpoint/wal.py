"""Durables Write-Ahead-Log auf SQLite (WAL-Spec §2/§3).

`synchronous=FULL` erzwingt einen fsync bei jedem Commit -> Invariante I5
(Entscheidung überlebt jeden Crash, *bevor* sie versendet wird).
"""
from __future__ import annotations

import sqlite3
import time
from typing import Iterable, Optional

from .model import Role, TxState, Vote

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tx (
  tx_id        TEXT PRIMARY KEY,
  role         TEXT NOT NULL,
  parent_sysid TEXT,
  state        TEXT NOT NULL,
  decision     TEXT,
  attention    INTEGER NOT NULL DEFAULT 0,
  created_at   REAL NOT NULL,
  decided_at   REAL,
  done_at      REAL
);
CREATE TABLE IF NOT EXISTS part (
  tx_id     TEXT NOT NULL,
  sysid     TEXT NOT NULL,
  vote      TEXT,
  acked     INTEGER NOT NULL DEFAULT 0,
  attention INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (tx_id, sysid)
);
"""


class Wal:
    """Eine Instanz pro Knoten. Jede Schreibmethode committet (=fsync)."""

    def __init__(self, path: str) -> None:
        self._db = sqlite3.connect(path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.executescript(_SCHEMA)
        self._migrate()
        self._db.commit()

    def _migrate(self) -> None:
        """Ältere WAL-Dateien (Volume!) um die `attention`-Spalte ergänzen."""
        for table in ("tx", "part"):
            cols = {row[1] for row in self._db.execute(f"PRAGMA table_info({table})")}
            if "attention" not in cols:
                self._db.execute(
                    f"ALTER TABLE {table} ADD COLUMN attention INTEGER NOT NULL DEFAULT 0"
                )

    # -- interne Schreibhilfe: jede Operation ist ein fsync ----------------
    def _exec(self, sql: str, args: tuple = ()) -> None:
        self._db.execute(sql, args)
        self._db.commit()

    # -- Aufbau -----------------------------------------------------------
    def begin_local(
        self,
        tx_id: str,
        role: Role,
        parent_sysid: Optional[str] = None,
        children: Iterable[str] = (),
    ) -> None:
        self._exec(
            "INSERT OR IGNORE INTO tx"
            "(tx_id, role, parent_sysid, state, created_at) VALUES(?,?,?,?,?)",
            (tx_id, role.value, parent_sysid, TxState.INIT.value, time.time()),
        )
        for child in children:
            self._exec(
                "INSERT OR IGNORE INTO part(tx_id, sysid, acked) VALUES(?,?,0)",
                (tx_id, child),
            )

    # -- Zustandsübergänge -------------------------------------------------
    def set_state(self, tx_id: str, state: TxState) -> None:
        done_at = time.time() if state is TxState.DONE else None
        if done_at is None:
            self._exec("UPDATE tx SET state=? WHERE tx_id=?", (state.value, tx_id))
        else:
            self._exec(
                "UPDATE tx SET state=?, done_at=? WHERE tx_id=?",
                (state.value, done_at, tx_id),
            )

    def decide(self, tx_id: str, decision: str) -> None:
        """Schreibt die Entscheidung atomar durable (der Point of No Return).

        I4 (Stability): Eine einmal gefällte Entscheidung ist unwiderruflich. Ein
        erneutes Setzen *derselben* Entscheidung ist idempotent (I6); ein Versuch,
        sie zu *kippen*, ist ein Protokollbruch und wird hart abgelehnt.
        """
        row = self._db.execute(
            "SELECT decision FROM tx WHERE tx_id=?", (tx_id,)
        ).fetchone()
        current = row[0] if row else None
        if current == decision:
            return  # idempotente Wiederholung
        if current is not None:
            raise AssertionError(
                f"I4-Bruch: Entscheidung für {tx_id!r} war {current!r}, "
                f"jetzt {decision!r}"
            )
        state = TxState.COMMITTED if decision == "COMMIT" else TxState.ABORTED
        self._exec(
            "UPDATE tx SET decision=?, state=?, decided_at=? WHERE tx_id=?",
            (decision, state.value, time.time(), tx_id),
        )

    def record_vote(self, tx_id: str, sysid: str, vote: Vote) -> None:
        self._exec(
            "UPDATE part SET vote=? WHERE tx_id=? AND sysid=?",
            (vote.value, tx_id, sysid),
        )

    def mark_acked(self, tx_id: str, sysid: str) -> None:
        self._exec("UPDATE part SET acked=1 WHERE tx_id=? AND sysid=?", (tx_id, sysid))

    # -- Eskalation (Timeout-Policy §7): nur sichtbar machen, nie entscheiden
    def flag_attention(self, tx_id: str) -> None:
        """Markiert diese Tx als `NEEDS_ATTENTION` (in-doubt / Enforce steckt)."""
        self._exec("UPDATE tx SET attention=1 WHERE tx_id=?", (tx_id,))

    def flag_child_attention(self, tx_id: str, sysid: str) -> None:
        """Markiert ein einzelnes Kind, das die Entscheidung nicht quittiert."""
        self._exec(
            "UPDATE part SET attention=1 WHERE tx_id=? AND sysid=?", (tx_id, sysid)
        )

    def alerts(self) -> list[dict]:
        """Control-Plane-Sicht: Tx-IDs mit `NEEDS_ATTENTION` und offene Kinder."""
        rows = self._db.execute(
            "SELECT tx_id, state, decision FROM tx WHERE attention=1"
        ).fetchall()
        return [
            {"tx_id": t, "state": s, "decision": d, "pending": self.pending_children(t)}
            for t, s, d in rows
        ]

    # -- Lesen -------------------------------------------------------------
    def get(self, tx_id: str) -> Optional[dict]:
        row = self._db.execute(
            "SELECT state, decision, attention FROM tx WHERE tx_id=?", (tx_id,)
        ).fetchone()
        if row is None:
            return None
        return {"state": row[0], "decision": row[1], "attention": bool(row[2])}

    def all_acked(self, tx_id: str) -> bool:
        row = self._db.execute(
            "SELECT COUNT(*) FROM part WHERE tx_id=? AND acked=0", (tx_id,)
        ).fetchone()
        return row[0] == 0

    def pending_children(self, tx_id: str) -> list[str]:
        rows = self._db.execute(
            "SELECT sysid FROM part WHERE tx_id=? AND acked=0", (tx_id,)
        ).fetchall()
        return [r[0] for r in rows]

    def children(self, tx_id: str) -> list[str]:
        """Alle direkten Kinder (unabhängig vom ACK-Stand) -> Transparenz-Beweis."""
        rows = self._db.execute(
            "SELECT sysid FROM part WHERE tx_id=?", (tx_id,)
        ).fetchall()
        return [r[0] for r in rows]

    # -- Recovery-Sichten --------------------------------------------------
    def unfinished(self) -> list[dict]:
        """Alle nicht abgeschlossenen Transaktionen dieses Knotens (beide Rollen)."""
        rows = self._db.execute(
            "SELECT tx_id, state, decision FROM tx WHERE state NOT IN (?,?)",
            (TxState.INIT.value, TxState.DONE.value),
        ).fetchall()
        return [{"tx_id": t, "state": s, "decision": d} for t, s, d in rows]

    def parent_of(self, tx_id: str) -> Optional[str]:
        row = self._db.execute(
            "SELECT parent_sysid FROM tx WHERE tx_id=?", (tx_id,)
        ).fetchone()
        return row[0] if row else None

    # -- Garbage Collection (WAL-Spec §6): nur bei allen ACKs --------------
    def gc(self, retention_s: float) -> int:
        cutoff = time.time() - retention_s
        rows = self._db.execute(
            "SELECT tx_id FROM tx WHERE state=? AND done_at IS NOT NULL AND done_at < ?",
            (TxState.DONE.value, cutoff),
        ).fetchall()
        removed = 0
        for (tx_id,) in rows:
            if self.all_acked(tx_id):  # sonst steht die presumed-abort-Falle offen
                self._exec("DELETE FROM part WHERE tx_id=?", (tx_id,))
                self._exec("DELETE FROM tx WHERE tx_id=?", (tx_id,))
                removed += 1
        return removed

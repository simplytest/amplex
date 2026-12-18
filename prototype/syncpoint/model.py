"""Domänenmodell: Rollen, Zustände, Votes (Basis-Spec §4, Timeout-Policy §4)."""
from __future__ import annotations

from enum import Enum


class Role(str, Enum):
    COORDINATOR = "coordinator"
    PARTICIPANT = "participant"


class TxState(str, Enum):
    """Zustände nach Basis-Spec. Zone-Grenze: alles >= PREPARED ist Zone Beta."""

    INIT = "INIT"              # angelegt, nichts vorbereitet (Zone Alpha)
    PREPARING = "PREPARING"    # Koordinator/Teilnehmer: Vorbereitung läuft, Vote offen (Zone Alpha)
    VOTE_ABORT = "VOTE_ABORT"  # Teilnehmer: lokal abgestimmt zu aborten (Zone Alpha)
    PREPARED = "PREPARED"      # Teilnehmer: COMMIT gevotet -> **Zone Beta**
    COMMITTED = "COMMITTED"    # Entscheidung COMMIT liegt durable vor
    ABORTED = "ABORTED"        # Entscheidung ABORT liegt durable vor
    DONE = "DONE"              # abgeschlossen und (falls nötig) geackt


# Zone Beta: ab hier ist jede einseitige Umkehr ein I1-Bruch.
ZONE_BETA = frozenset({TxState.PREPARED, TxState.COMMITTED})


class Vote(str, Enum):
    COMMIT = "VOTE_COMMIT"
    ABORT = "VOTE_ABORT"


class MsgType(str, Enum):
    PREPARE = "PREPARE"
    COMMIT = "COMMIT"
    ROLLBACK = "ROLLBACK"
    STATUS = "STATUS"

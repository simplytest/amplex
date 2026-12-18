"""Sprachneutrales IR der `txidl`-IDL.

Zwischenprodukt der Pipeline `.txidl -> Parser -> IR -> Generator` (IDL-Vertrag
§2). Das IR kennt **keine** Zielsprache und **keine** Netzwerk-/Ortsdetails – es
beschreibt ausschließlich den Vertrag (Systeme, Typen, Operationen).
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Field:
    """Feld einer `message`/`state`-Deklaration."""

    type: str
    name: str


@dataclass(frozen=True)
class Param:
    """Eingabeparameter einer Operation."""

    type: str
    name: str


@dataclass
class TypeDecl:
    """Vertragstyp: `message` (Nutzdaten) oder `state` (Conversation-State, Z2)."""

    kind: str  # "message" | "state"
    name: str
    fields: list[Field] = field(default_factory=list)


@dataclass
class Operation:
    """Ein Programm/Aufrufpunkt: Name, Parameter, Ergebnisse, optionale Kompensation.

    `sync` erlaubt einen **op-genauen** Sync-Level (E1) und überschreibt dann den
    System-Wert; `None` bedeutet, den System-Wert zu erben (abwärtskompatibel).
    """

    name: str
    params: list[Param] = field(default_factory=list)
    results: list[str] = field(default_factory=list)
    compensate: str | None = None
    sync: str | None = None  # NONE | CONFIRM | 2PC – None = System-Wert erben


@dataclass
class System:
    """Eine Region, die **mehrere** Programme/Module hostet (dreistufige Kette)."""

    name: str
    sync: str = "NONE"  # NONE | CONFIRM | 2PC
    mode: str = "call"  # call | pseudoconversational
    timeout: str | None = None  # z. B. "5s"
    types: list[TypeDecl] = field(default_factory=list)
    operations: list[Operation] = field(default_factory=list)


@dataclass
class Contract:
    """Der Inhalt einer `.txidl`-Datei: ein oder mehrere Systeme."""

    systems: list[System] = field(default_factory=list)

"""Deployment-Ableitung aus dem IDL-Contract.

Die Ort-Auflösung (Programm -> System) und die Systemliste sind reine
Contract-Ableitungen und werden deshalb **generiert** statt handgepflegt – die
`.txidl` bleibt die einzige Quelle der Wahrheit.

Abgrenzung: Der Katalog (`SYNC_CATALOG`), die Sync-Level (`SYNC_LEVELS`), die
Programme je System und die Peer-Liste (`SYNC_PEERS`) sind Vertragsableitungen.
`SYNC_MODULES` gehört **nicht** hierher – welche Klasse ein Programm
implementiert, ist eine Bindungs-/Implementierungsfrage, nicht Teil des Contracts.

Konvention: Der **SYSID eines Systems ist sein Name in Kleinschreibung**
(`INVENTORY` -> `inventory`); er ist die Deployment-Adresse (Compose-Service-Name).
"""
from __future__ import annotations

import json

from .ir import Contract
from .parser import ParseError

_HEADER = "# AUTO-GENERATED – nicht editieren. Erzeugt von `txidl`.\n"


def sysid(system_name: str) -> str:
    """Deployment-Konvention: SYSID = Systemname in Kleinschreibung."""
    return system_name.lower()


def catalog(contract: Contract) -> dict[str, str]:
    """Programm -> SYSID über alle Systeme (die „Resource-Definition").

    Deterministische Reihenfolge (nach SYSID, dann Contract-Reihenfolge), damit
    generierte Deployment-Artefakte unabhängig von der Datei-Reihenfolge sind.
    """
    result: dict[str, str] = {}
    for system in sorted(contract.systems, key=lambda s: sysid(s.name)):
        sid = sysid(system.name)
        for op in system.operations:
            if result.get(op.name, sid) != sid:
                raise ParseError(
                    f"Programm {op.name!r} ist mehreren Systemen zugeordnet: "
                    f"{result[op.name]!r} und {sid!r}"
                )
            result[op.name] = sid
    return result


def system_programs(contract: Contract) -> dict[str, list[str]]:
    """SYSID -> die von ihm gehosteten Programme (ein System, viele Module)."""
    return {
        sysid(s.name): [op.name for op in s.operations]
        for s in sorted(contract.systems, key=lambda s: sysid(s.name))
    }


def peers(contract: Contract) -> list[str]:
    """Alle SYSIDs, stabil sortiert (für `SYNC_PEERS`)."""
    return sorted({sysid(s.name) for s in contract.systems})


def sync_levels(contract: Contract) -> dict[str, str]:
    """Programm -> **wirksamer** Sync-Level (`NONE` | `CONFIRM` | `2PC`, E1).

    Eine Operation mit eigenem `sync`-Suffix überschreibt den System-Wert; ohne
    Suffix erbt sie ihn. Deterministische Reihenfolge wie `catalog`.
    """
    return {
        op.name: (op.sync or system.sync)
        for system in sorted(contract.systems, key=lambda s: sysid(s.name))
        for op in system.operations
    }


def render_env(contract: Contract) -> str:
    """Deployment als Env-Fragment – direkt nutzbar als Container-Umgebung."""
    cat = ",".join(f"{program}={sid}" for program, sid in catalog(contract).items())
    levels = ",".join(f"{program}={lvl}" for program, lvl in sync_levels(contract).items())
    return (
        f"{_HEADER}SYNC_CATALOG={cat}\n"
        f"SYNC_LEVELS={levels}\n"
        f"SYNC_PEERS={','.join(peers(contract))}\n"
    )


def render_json(contract: Contract) -> str:
    """Deployment als JSON – Katalog, Sync-Level, Programme je System, Peer-Liste."""
    return json.dumps(
        {
            "catalog": catalog(contract),
            "sync_levels": sync_levels(contract),
            "systems": system_programs(contract),
            "peers": peers(contract),
        },
        indent=2,
        ensure_ascii=False,
    ) + "\n"

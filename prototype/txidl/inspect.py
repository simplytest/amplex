"""Konfigurations-App – Anzeigen & Prüfen der Systeme, Module und Transaktionen.

Reine Ableitung aus den `.txidl`-Contracts (keine eigene Quelle der Wahrheit):
- **anzeigen** (`overview`): Systeme mit Sync-Level/Mode/Timeout, die von ihnen
  gehosteten Programme (Module), die Vertragstypen, der Katalog
  (Programm -> SYSID) und die Peer-Liste.
- **prüfen** (`validate`): Syntax *und* Semantik – u. a. ein Programmname in
  zwei Systemen, doppelte Programmnamen im selben System, leere Systeme.

Die Web-UI (`web.py`) nutzt dieselbe Funktion – eine Logik, zwei Oberflächen.
"""
from __future__ import annotations

from pathlib import Path

from .deploy import catalog, peers, sysid, system_programs
from .ir import Contract, Operation, System
from .parser import ParseError, parse_file


def merge_paths(paths: list[str]) -> Contract:
    """Mehrere Contracts zu einem Deployment zusammenführen (ein Deployment)."""
    systems = [s for path in paths for s in parse_file(path).systems]
    return Contract(systems)


def _operation(op: Operation, default_sync: str) -> dict:
    return {
        "name": op.name,
        "params": [{"type": p.type, "name": p.name} for p in op.params],
        "results": list(op.results),
        "compensate": op.compensate,
        # Wirksamer Sync-Level (E1): op-genau, sonst System-Wert.
        "sync": op.sync or default_sync,
    }


def _system(system: System) -> dict:
    return {
        "name": system.name,
        "sysid": sysid(system.name),
        "sync": system.sync,
        "mode": system.mode,
        "timeout": system.timeout,
        "types": [
            {
                "kind": t.kind,
                "name": t.name,
                "fields": [{"type": f.type, "name": f.name} for f in t.fields],
            }
            for t in system.types
        ],
        "programs": [_operation(op, system.sync) for op in system.operations],
    }


def validate_paths(paths: list[str]) -> dict:
    """Syntax- und Semantikprüfung. Liefert `{"ok": bool, "problems": [...]}`.

    Probleme sind Tupel `(severity, file, message)` mit `severity` `"error"` oder
    `"warn"`. Der Aufrufer entscheidet über Exit-Code/Anzeige.
    """
    problems: list[tuple[str, str, str]] = []
    contracts: list[tuple[str, Contract]] = []

    for path in paths:
        try:
            contracts.append((path, parse_file(path)))
        except ParseError as exc:
            problems.append(("error", path, str(exc)))

    # Programmname -> (sysid, datei) über alle Contracts: Eindeutigkeit global.
    seen: dict[str, str] = {}
    for path, contract in contracts:
        for system in contract.systems:
            sid = sysid(system.name)
            if not system.operations:
                problems.append(("warn", path, f"System {system.name!r} hostet keine Programme"))
            local: set[str] = set()
            for op in system.operations:
                if op.name in local:
                    problems.append(
                        ("error", path, f"Programm {op.name!r} doppelt im System {system.name!r}")
                    )
                local.add(op.name)
                if op.name in seen and seen[op.name] != sid:
                    problems.append(
                        ("error", path,
                         f"Programm {op.name!r} ist mehreren Systemen zugeordnet: "
                         f"{seen[op.name]!r} und {sid!r}")
                    )
                seen[op.name] = sid

    ok = not any(sev == "error" for sev, _f, _m in problems)
    return {"ok": ok, "problems": [{"severity": s, "file": f, "message": m} for s, f, m in problems]}


def overview(paths: list[str]) -> dict:
    """Vollständige Übersicht: Systeme, Katalog, Peers, Probleme (JSON-fähig)."""
    check = validate_paths(paths)
    systems: list[dict] = []
    cat: dict[str, str] = {}
    program_map: dict[str, list[str]] = {}
    peer_list: list[str] = []
    try:
        contract = merge_paths(paths)
        systems = [_system(s) for s in sorted(contract.systems, key=lambda s: sysid(s.name))]
        cat = catalog(contract)
        program_map = system_programs(contract)
        peer_list = peers(contract)
    except ParseError as exc:  # z. B. Programmname in zwei Systemen
        check["problems"].append({"severity": "error", "file": "", "message": str(exc)})
        check["ok"] = False
    problems: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    for prob in check["problems"]:  # Duplikate (aus validate + catalog) entfernen
        key = (prob["severity"], prob["file"], prob["message"])
        if key not in seen:
            seen.add(key)
            problems.append(prob)
    return {
        "sources": list(paths),
        "ok": check["ok"],
        "problems": problems,
        "systems": systems,
        "catalog": cat,
        "systems_programs": program_map,
        "peers": peer_list,
    }


# ===================== Textdarstellung (CLI) =============================
def _fmt_params(params: list[dict]) -> str:
    return ", ".join(f"{p['type']} {p['name']}" for p in params)


def _fmt_results(results: list[str]) -> str:
    if not results:
        return "()"
    if len(results) == 1:
        return results[0]
    return "(" + ", ".join(results) + ")"


def render_text(data: dict) -> str:
    """Lesbare Textübersicht für die Konsole."""
    out: list[str] = []
    out.append(f"Quellen: {', '.join(data['sources']) or '(keine)'}")
    out.append(f"Status:  {'OK' if data['ok'] else 'FEHLER'}")
    out.append("")

    out.append(f"Systeme ({len(data['systems'])})")
    out.append("-" * 60)
    for s in data["systems"]:
        head = f"{s['name']}  [sysid={s['sysid']}, sync={s['sync']}, mode={s['mode']}"
        head += f", timeout={s['timeout']}]" if s["timeout"] else "]"
        out.append(head)
        for p in s["programs"]:
            line = f"    {p['name']}({_fmt_params(p['params'])}) -> {_fmt_results(p['results'])}"
            if p["compensate"]:
                line += f" compensate {p['compensate']}"
            if p["sync"] != s["sync"]:  # op-genauer Sync-Level (E1)
                line += f"  [sync={p['sync']}]"
            out.append(line)
        if not s["programs"]:
            out.append("    (keine Programme)")
    out.append("")

    out.append(f"Katalog (Programm -> SYSID, {len(data['catalog'])})")
    out.append("-" * 60)
    for program, sid in data["catalog"].items():
        out.append(f"    {program:24s} -> {sid}")
    out.append("")

    out.append(f"Peers ({len(data['peers'])})")
    out.append("-" * 60)
    out.append("    " + ", ".join(data["peers"]))
    out.append("")

    out.append(f"Probleme ({len(data['problems'])})")
    out.append("-" * 60)
    if not data["problems"]:
        out.append("    keine")
    for prob in data["problems"]:
        loc = f" [{prob['file']}]" if prob["file"] else ""
        out.append(f"    {prob['severity'].upper()}{loc}: {prob['message']}")
    return "\n".join(out)


def render_markdown(data: dict) -> str:
    """Übersicht als Markdown (z. B. zum Einfügen in ein Wiki)."""
    out: list[str] = [f"# Übersicht ({'OK' if data['ok'] else 'FEHLER'})", ""]
    out.append("## Systeme")
    out.append("")
    for s in data["systems"]:
        meta = f"sync={s['sync']}, mode={s['mode']}"
        if s["timeout"]:
            meta += f", timeout={s['timeout']}"
        out.append(f"### {s['name']} (`{s['sysid']}`) – {meta}")
        out.append("")
        out.append("| Programm | Parameter | Ergebnis |")
        out.append("|----------|-----------|----------|")
        for p in s["programs"]:
            name = p["name"]
            if p["sync"] != s["sync"]:  # op-genauer Sync-Level (E1)
                name += f" *(sync={p['sync']})*"
            out.append(f"| {name} | {_fmt_params(p['params']) or '—'} | {_fmt_results(p['results'])} |")
        out.append("")
    out.append("## Katalog")
    out.append("")
    out.append("| Programm | SYSID |")
    out.append("|----------|-------|")
    for program, sid in data["catalog"].items():
        out.append(f"| {program} | {sid} |")
    out.append("")
    out.append(f"## Peers")
    out.append("")
    out.append(", ".join(f"`{p}`" for p in data["peers"]) or "—")
    out.append("")
    return "\n".join(out)


def default_idl_files(directory: str = "idl") -> list[str]:
    """Alle `.txidl`-Dateien eines Verzeichnisses, stabil sortiert."""
    return sorted(str(p) for p in Path(directory).glob("*.txidl"))

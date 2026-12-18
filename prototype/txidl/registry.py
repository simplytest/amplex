"""Live-Registrierung: was hostet ein laufendes System – und stimmt das mit dem
Contract überein?

Zwei Sichten auf dieselbe Frage „welches System führt welches Programm aus":

- **Soll (Vertrag):** die Ableitung aus den `.txidl`-Contracts
  (`system_programs`).
- **Ist (Laufzeit):** ein laufendes System antwortet auf die Protokoll-Nachricht
  `REGISTRY` mit seinen tatsächlich geladenen Modulen und Programmen.

Die Differenz ist **Drift** – z. B. ein SYSID, der laut Contract ein Programm
ausführen soll, es aber (noch) nicht hostet. So wird eine veraltete oder falsch
verdrahtete `SYNC_MODULES`-Bindung sichtbar.

Transportfehler heißen hier – wie überall – **keine Antwort**, niemals eine
Entscheidung: ein nicht erreichbares System wird als solches ausgewiesen, nicht
als „hostet nichts".
"""
from __future__ import annotations

import json
import urllib.request
from typing import Iterable, Optional

PROBE = {"type": "REGISTRY"}


def expected_programs(overview: dict) -> dict[str, list[str]]:
    """Soll-Programme je SYSID aus der Contract-Übersicht (`system_programs`)."""
    return {sid: list(progs) for sid, progs in overview.get("systems_programs", {}).items()}


def query_one(url: str, *, timeout: float = 3.0) -> dict:
    """Ein laufendes System fragen: `{"reachable", "registry"|"error"}`."""
    request = urllib.request.Request(
        url,
        data=json.dumps(PROBE).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return {"reachable": True, "registry": json.loads(response.read())}
    except Exception as exc:  # noqa: BLE001 – jede Störung == nicht erreichbar
        return {"reachable": False, "error": f"{type(exc).__name__}: {exc}"}


def query_all(peers: Iterable[str], port: int, *, timeout: float = 3.0) -> dict[str, dict]:
    """Alle Peers abfragen (SYSID -> URL über `SYSID:{port}`)."""
    return {sysid: query_one(f"http://{sysid}:{port}", timeout=timeout) for sysid in peers}


def merge(expected: dict[str, list[str]], live: dict[str, dict]) -> dict[str, dict]:
    """Soll und Ist je SYSID zusammenführen und Drift ausweisen."""
    rows: dict[str, dict] = {}
    for sysid in sorted(set(expected) | set(live)):
        want = list(expected.get(sysid, []))
        probe = live.get(sysid)
        if probe is not None and probe.get("reachable"):
            registry = probe.get("registry") or {}
            got = list(registry.get("programs", []))
            rows[sysid] = {
                "expected": want,
                "reachable": True,
                "live": got,
                "system": registry.get("system"),
                "modules": list(registry.get("modules", [])),
                "missing": sorted(set(want) - set(got)),
                "extra": sorted(set(got) - set(want)),
                "error": "",
            }
        else:
            rows[sysid] = {
                "expected": want,
                "reachable": False,
                "live": None,
                "missing": want,
                "extra": [],
                "error": (probe or {}).get("error", "nicht abgefragt"),
            }
    return rows


def report(
    overview: dict,
    peers: Iterable[str],
    port: int,
    *,
    timeout: float = 3.0,
    live: Optional[dict[str, dict]] = None,
) -> dict:
    """Vollständiger Registry-Bericht: live abfragen und gegen den Contract halten."""
    peer_list = list(peers)
    probes = live if live is not None else query_all(peer_list, port, timeout=timeout)
    rows = merge(expected_programs(overview), probes)
    drift = sorted(
        sysid
        for sysid, row in rows.items()
        if row["missing"] or row["extra"] or not row["reachable"]
    )
    return {"port": port, "peers": peer_list, "systems": rows, "drift": drift, "ok": not drift}


def render_text(report: dict) -> str:
    """Registry-Bericht als lesbare Tabelle für die Konsole."""
    out: list[str] = [
        f"Registry (Port {report['port']}, Peers: {', '.join(report['peers']) or '(keine)'})",
        f"{'SYSID':16s} {'erwartet (Contract)':24s} {'live (System)':24s} Drift",
        "-" * 88,
    ]
    for sysid, row in report["systems"].items():
        exp = ", ".join(row["expected"]) or "—"
        if not row["reachable"]:
            live, drift = "(nicht erreichbar)", "nicht erreichbar"
        else:
            live = ", ".join(row["live"]) or "—"
            parts = []
            if row["missing"]:
                parts.append("fehlt: " + ",".join(row["missing"]))
            if row["extra"]:
                parts.append("extra: " + ",".join(row["extra"]))
            drift = " ".join(parts) or "ok"
        out.append(f"{sysid:16s} {exp:24s} {live:24s} {drift}")
    out.append("")
    out.append("Ergebnis: " + ("keine Drift" if report["ok"] else "Drift: " + ", ".join(report["drift"])))
    return "\n".join(out)

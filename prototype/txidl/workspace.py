"""Bearbeiten und Erzeugen aus der Konfigurations-App.

Die App hält weiterhin **keinen eigenen Speicher** – die `.txidl`-Contracts sind
die einzige Quelle der Wahrheit. Sie darf sie nun aber selbst lesen und
schreiben:

- **Bearbeiten:** Contract-Quelltext laden und speichern. Gespeichert wird nur
  syntaktisch gültiger Quelltext – kaputte Syntax würde das ganze Deployment
  unbrauchbar machen. Semantische Befunde (z. B. ein Programmname in zwei
  Systemen) werden nach dem Schreiben gemeldet.
- **Deployment erzeugen:** dieselbe Ableitung wie `txidl deploy`
  (`SYNC_CATALOG`/`SYNC_PEERS`), nur aus der App heraus.

Sicherheit: Contract-Namen sind auf `<name>.txidl` **innerhalb** des
IDL-Verzeichnisses beschränkt (`resolve()` muss dort bleiben) – kein Ausbrechen
per `../` oder absoluten Pfaden.
"""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path
from typing import Iterable, Sequence

from .codegen import generate_client
from .deploy import catalog, peers, render_env, render_json
from .inspect import merge_paths, validate_paths
from .parser import ParseError, parse, parse_file

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*\.txidl$")


def _idl_files(idl_dir: str) -> list[str]:
    """Alle `.txidl` eines Verzeichnisses, stabil sortiert."""
    return sorted(str(p) for p in Path(idl_dir).glob("*.txidl"))


def safe_path(idl_dir: str, name: str) -> Path:
    """`<name>.txidl` innerhalb von `idl_dir` – sonst `ValueError`.

    Verhindert Path-Traversal: nur ein schlichter Name (Ziffer/Buchstabe, dann
    `-`/`_`) ist erlaubt und der aufgelöste Pfad muss direkt im IDL-Verzeichnis
    liegen.
    """
    if not _NAME_RE.match(name):
        raise ValueError(f"ungültiger Contract-Name: {name!r} (erwartet <name>.txidl)")
    root = Path(idl_dir).resolve()
    path = (root / name).resolve()
    if path.parent != root:
        raise ValueError(f"Pfad verlässt das IDL-Verzeichnis: {name!r}")
    return path


def list_contracts(idl_dir: str) -> list[dict]:
    """Die vorhandenen Contracts (Name, Pfad, Größe)."""
    return [
        {"name": p.name, "path": str(p), "bytes": p.stat().st_size}
        for p in sorted(Path(idl_dir).glob("*.txidl"))
    ]


def read_contract(idl_dir: str, name: str) -> dict:
    """Quelltext eines Contracts (leer, falls er noch nicht existiert)."""
    path = safe_path(idl_dir, name)
    exists = path.is_file()
    return {
        "name": name,
        "path": str(path),
        "exists": exists,
        "content": path.read_text(encoding="utf-8") if exists else "",
    }


def write_contract(idl_dir: str, name: str, content: str) -> dict:
    """Contract speichern. Nur syntaktisch gültiger Quelltext wird geschrieben."""
    path = safe_path(idl_dir, name)
    try:
        parse(content)
    except ParseError as exc:
        return {"written": False, "name": name, "error": str(exc)}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    check = validate_paths(_idl_files(idl_dir))
    return {
        "written": True,
        "name": name,
        "path": str(path),
        "ok": check["ok"],
        "problems": check["problems"],
    }


def write_deployment(idl_dir: str, gen_dir: str, *, formats: Iterable[str] = ("env", "json")) -> dict:
    """Deployment-Artefakte erzeugen – wie `txidl deploy`, nur aus der App.

    Verweigert die Erzeugung, solange die Contracts Fehler enthalten – ein
    Deployment aus kaputter IDL wäre wertlos.
    """
    files = _idl_files(idl_dir)
    check = validate_paths(files)
    if not check["ok"]:
        return {"written": False, "problems": check["problems"]}
    contract = merge_paths(files)  # Deployment = Union über alle Contracts
    out = Path(gen_dir)
    out.mkdir(parents=True, exist_ok=True)
    wanted = set(formats)
    written: dict[str, dict] = {}
    if "env" in wanted:
        text = render_env(contract)
        target = out / "deployment.env"
        target.write_text(text, encoding="utf-8")
        written["env"] = {"path": str(target), "content": text}
    if "json" in wanted:
        text = render_json(contract)
        target = out / "deployment.json"
        target.write_text(text, encoding="utf-8")
        written["json"] = {"path": str(target), "content": text}
    return {
        "written": True,
        "files": written,
        "catalog": catalog(contract),
        "peers": peers(contract),
    }


def build_client_bundle(idl_dir: str, names: Sequence[str]) -> tuple[bytes, str]:
    """Fertiges Client-Paket (ZIP) für die ausgewählten Contracts.

    Erzeugt serverseitig dasselbe, was `txidl gen --kind client --package` plus
    `txidl deploy` lokal erzeugen würden: je Contract einen `<stem>_client.py`-
    Stub, dazu `__init__.py` (Paketmarker) und `deployment.env`/`deployment.json`
    (Katalog/Peers). Der Aufrufer lädt das Ergebnis nur noch herunter.

    Liefert `(zip_bytes, dateiname)`. Wirft `ValueError`, wenn nichts ausgewählt
    ist oder die Contracts Fehler enthalten – ein Paket aus kaputter IDL wäre
    wertlos.
    """
    if not names:
        raise ValueError("keine Contracts ausgewählt")
    files = [str(safe_path(idl_dir, name)) for name in names]
    missing = [name for name, path in zip(names, files) if not Path(path).is_file()]
    if missing:
        raise ValueError(f"unbekannter Contract: {', '.join(missing)}")
    check = validate_paths(files)
    if not check["ok"]:
        detail = "; ".join(p["message"] for p in check["problems"])
        raise ValueError(f"Contracts fehlerhaft: {detail}")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "__init__.py",
            '"""Generierte Bindings (`txidl`). Nicht von Hand editieren."""\n',
        )
        for path, name in zip(files, names):
            zf.writestr(f"{Path(name).stem}_client.py", generate_client(parse_file(path)))
        contract = merge_paths(files)  # Deployment = Union der Auswahl
        zf.writestr("deployment.env", render_env(contract))
        zf.writestr("deployment.json", render_json(contract))
    return buffer.getvalue(), "txidl-stubs.zip"

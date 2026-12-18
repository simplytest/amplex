"""CLI des IDL-Generators.

    python -m txidl check    idl/inventory.txidl
    python -m txidl gen      --kind all --out gen/ idl/inventory.txidl idl/billing.txidl
    python -m txidl deploy   --format env --out gen/ idl/*.txidl
    python -m txidl show     idl/*.txidl              # Systeme/Katalog anzeigen
    python -m txidl validate idl/*.txidl              # Syntax + Semantik prüfen
    python -m txidl web      --idl idl                # Konfigurations-Web-UI
    python -m txidl registry --idl idl                # laufende Systeme abfragen
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import registry as registry_mod
from .codegen import generate_client, generate_server
from .deploy import render_env, render_json
from .inspect import (
    default_idl_files,
    overview,
    render_markdown,
    render_text,
    validate_paths,
)
from .ir import Contract
from .parser import ParseError, parse_file
from .web import serve


def _merge(paths: list[str]) -> Contract:
    """Mehrere Contracts zu einem zusammenführen (ein Deployment, viele Dateien)."""
    systems = [s for path in paths for s in parse_file(path).systems]
    return Contract(systems)


def _cmd_check(args: argparse.Namespace) -> int:
    ok = True
    for path in args.files:
        try:
            contract = parse_file(path)
        except ParseError as exc:
            print(f"{path}: {exc}", file=sys.stderr)
            ok = False
            continue
        summary = ", ".join(f"{s.name}({len(s.operations)} Programme)" for s in contract.systems)
        print(f"{path}: OK – {summary}")
    return 0 if ok else 1


def _cmd_gen(args: argparse.Namespace) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.package:  # Zielverzeichnis als importierbares Python-Paket markieren
        (out / "__init__.py").write_text(
            '"""Generierte Bindings (`txidl`). Nicht von Hand editieren."""\n',
            encoding="utf-8",
        )
    for path in args.files:
        contract = parse_file(path)
        stem = Path(path).stem
        if args.kind in ("client", "all"):
            target = out / f"{stem}_client.py"
            target.write_text(generate_client(contract), encoding="utf-8")
            print(f"geschrieben: {target}")
        if args.kind in ("server", "all"):
            target = out / f"{stem}_server.py"
            target.write_text(generate_server(contract), encoding="utf-8")
            print(f"geschrieben: {target}")
    return 0


def _cmd_deploy(args: argparse.Namespace) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    contract = _merge(args.files)  # Deployment = Union über alle Contracts
    formats = ("env", "json") if args.format == "all" else (args.format,)
    for fmt in formats:
        if fmt == "env":
            target = out / "deployment.env"
            target.write_text(render_env(contract), encoding="utf-8")
        else:
            target = out / "deployment.json"
            target.write_text(render_json(contract), encoding="utf-8")
        print(f"geschrieben: {target}")
    return 0


def _resolve_files(args: argparse.Namespace) -> list[str]:
    """Explizite Dateien, sonst alle `.txidl` im `--idl`-Verzeichnis."""
    return list(args.files) if args.files else default_idl_files(args.idl)


def _cmd_show(args: argparse.Namespace) -> int:
    data = overview(_resolve_files(args))
    if args.format == "json":
        print(json.dumps(data, indent=2, ensure_ascii=False))
    elif args.format == "md":
        print(render_markdown(data))
    else:
        print(render_text(data))
    return 0 if data["ok"] else 1


def _cmd_validate(args: argparse.Namespace) -> int:
    files = _resolve_files(args)
    result = validate_paths(files)
    for prob in result["problems"]:
        loc = f" [{prob['file']}]" if prob["file"] else ""
        print(f"{prob['severity'].upper()}{loc}: {prob['message']}")
    if result["ok"]:
        print(f"OK – {len(files)} Contract(e) geprüft")
        return 0
    return 1


def _cmd_web(args: argparse.Namespace) -> int:
    serve(
        args.idl,
        gen_dir=args.gen,
        host=args.host,
        port=args.port,
        registry=args.registry,
        peers=args.peers.split(",") if args.peers else None,
        registry_port=args.registry_port,
    )
    return 0


def _cmd_registry(args: argparse.Namespace) -> int:
    data = overview(_resolve_files(args))
    peers = args.peers.split(",") if args.peers else data["peers"]
    report = registry_mod.report(data, peers, args.port, timeout=args.timeout)
    if args.format == "json":
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(registry_mod.render_text(report))
    return 0 if report["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="txidl", description="IDL-Generator (Contract-First)")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("gen", help="Client-Stub / Server-Skeleton generieren")
    gen.add_argument("--lang", default="python", choices=["python"], help="Zielsprache (Binding)")
    gen.add_argument("--kind", default="all", choices=["client", "server", "all"])
    gen.add_argument("--out", default=".", help="Ausgabeverzeichnis")
    gen.add_argument("--package", action="store_true",
                     help="Zielverzeichnis als Python-Paket markieren (__init__.py)")
    gen.add_argument("files", nargs="+", help="eine oder mehrere .txidl-Dateien")
    gen.set_defaults(func=_cmd_gen)

    deploy = sub.add_parser("deploy", help="Katalog/Peers aus Contracts ableiten")
    deploy.add_argument("--format", default="env", choices=["env", "json", "all"])
    deploy.add_argument("--out", default=".", help="Ausgabeverzeichnis")
    deploy.add_argument("files", nargs="+", help="eine oder mehrere .txidl-Dateien")
    deploy.set_defaults(func=_cmd_deploy)

    chk = sub.add_parser("check", help="Contracts nur parsen (Syntaxprüfung)")
    chk.add_argument("files", nargs="+", help="eine oder mehrere .txidl-Dateien")
    chk.set_defaults(func=_cmd_check)

    show = sub.add_parser("show", help="Systeme/Programme/Katalog anzeigen")
    show.add_argument("--format", default="text", choices=["text", "json", "md"])
    show.add_argument("--idl", default="idl", help="Verzeichnis mit .txidl (falls keine Dateien)")
    show.add_argument("files", nargs="*", help="optional: eine oder mehrere .txidl-Dateien")
    show.set_defaults(func=_cmd_show)

    val = sub.add_parser("validate", help="Contracts prüfen (Syntax + Semantik)")
    val.add_argument("--idl", default="idl", help="Verzeichnis mit .txidl (falls keine Dateien)")
    val.add_argument("files", nargs="*", help="optional: eine oder mehrere .txidl-Dateien")
    val.set_defaults(func=_cmd_validate)

    web = sub.add_parser("web", help="Konfigurations-Web-UI starten")
    web.add_argument("--idl", default="idl", help="Verzeichnis mit .txidl")
    web.add_argument("--gen", default="gen", help="Ausgabeverzeichnis für Deployment")
    web.add_argument("--host", default="127.0.0.1")
    web.add_argument("--port", type=int, default=8088)
    web.add_argument("--registry", action="store_true",
                     help="Live-Registry-Panel aktivieren (fragt laufende Systeme ab)")
    web.add_argument("--peers", default="", help="Komma-getrennte SYSIDs (Default: aus den Contracts)")
    web.add_argument("--registry-port", type=int, default=8080,
                     help="Port der laufenden Systeme für die Registry-Abfrage")
    web.set_defaults(func=_cmd_web)

    reg = sub.add_parser("registry", help="laufende Systeme abfragen (was hosten sie?)")
    reg.add_argument("--format", default="text", choices=["text", "json"])
    reg.add_argument("--idl", default="idl", help="Verzeichnis mit .txidl (falls keine Dateien)")
    reg.add_argument("--port", type=int, default=8080, help="Port der laufenden Systeme")
    reg.add_argument("--peers", default="", help="Komma-getrennte SYSIDs (Default: aus den Contracts)")
    reg.add_argument("--timeout", type=float, default=3.0, help="Sekunden je Abfrage")
    reg.add_argument("files", nargs="*", help="optional: eine oder mehrere .txidl-Dateien")
    reg.set_defaults(func=_cmd_registry)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

"""`txidl` – Parser und Code-Generator für den IDL-Vertrag (Contract-First).

Pipeline: `.txidl` -> `parse` -> IR -> `generate_client`/`generate_server`
(Sprach-Bindings, `architecture/idl-stub-vertrag.md` §2) bzw. `deploy`-Helfer
für die Deployment-Definition (Katalog, Sync-Level, Peers).
"""
from .codegen import generate_client, generate_server, python_type
from .deploy import (
    catalog,
    peers,
    render_env,
    render_json,
    sync_levels,
    sysid,
    system_programs,
)
from .ir import Contract, Field, Operation, Param, System, TypeDecl
from .parser import ParseError, parse, parse_file

__all__ = [
    "Contract",
    "Field",
    "Operation",
    "Param",
    "System",
    "TypeDecl",
    "ParseError",
    "parse",
    "parse_file",
    "generate_client",
    "generate_server",
    "python_type",
    "sysid",
    "catalog",
    "sync_levels",
    "system_programs",
    "peers",
    "render_env",
    "render_json",
]

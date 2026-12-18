"""Generator: IR -> Zielcode.

Aktuell das **Python-Binding** (Client-Stub + Server-Skeleton). Der Stub nutzt
das lokale Runtime-SDK `txruntime`; anders als beim späteren generierten SDK
wird `t.link("Programm", ...)` aufgerufen – **ohne** Host, Port oder SYSID
(IDL-Vertrag §5.1, Z1).

Binding-Regeln (Python):
- Operations-Parameter werden in `snake_case` gebunden und unter diesem Namen
  auch auf den Draht gelegt (`orderId` -> `order_id`).
- Felder von `message`/`state` bleiben **verbatim** (sie sind die Wire-Schema-
  Namen des Ergebnis-Payloads und werden als `TypedDict` ausgegeben).
"""
from __future__ import annotations

from .ir import Contract, Operation, System

_HEADER = "# AUTO-GENERATED – nicht editieren. Erzeugt von `txidl`.\n"

_PY_TYPES = {
    "string": "str",
    "int": "int",
    "decimal": "float",
    "bool": "bool",
    "bytes": "bytes",
    "timestamp": "str",
}


def python_type(type_str: str) -> str:
    """IDL-Typ -> Python-Annotation (rekursiv für `list<…>`/`ref<…>`)."""
    base, sep, rest = type_str.partition("<")
    if sep:
        inner = rest[:-1]  # schließendes '>' abschneiden
        if base == "list":
            return f"list[{python_type(inner)}]"
        if base == "ref":
            return python_type(inner)
    return _PY_TYPES.get(base, base)  # benannte Typen -> ihr TypedDict-Name


def _snake(name: str) -> str:
    """`ReserveStock` -> `reserve_stock`."""
    out: list[str] = []
    for i, ch in enumerate(name):
        if ch.isupper() and i > 0 and not name[i - 1].isupper():
            out.append("_")
        out.append(ch.lower())
    return "".join(out)


def _pascal(name: str) -> str:
    """`INVENTORY` -> `Inventory`."""
    return "".join(part.capitalize() for part in name.split("_") if part)


def _return_annotation(op: Operation) -> str:
    if not op.results:
        return "None"
    if len(op.results) == 1:
        return python_type(op.results[0])
    return "tuple[" + ", ".join(python_type(r) for r in op.results) + "]"


def _client_fn(system: System, op: Operation) -> str:
    params = ["t: Transaction"] + [f"{_snake(p.name)}: {python_type(p.type)}" for p in op.params]
    kwargs = ", ".join(f"{_snake(p.name)}={_snake(p.name)}" for p in op.params)
    call = f'await t.link("{op.name}"' + (f", {kwargs}" if kwargs else "") + ")"
    return (
        f"async def {_snake(op.name)}({', '.join(params)}) -> {_return_annotation(op)}:\n"
        f'    """{system.name}.{op.name}: Aufruf über den Katalog (Programm -> System)."""\n'
        f"    return {call}\n"
    )


def generate_client(contract: Contract) -> str:
    """Client-Stub (Python): eine Funktion je Operation + `TypedDict` je Vertragstyp."""
    lines = [
        _HEADER,
        "# Binding: Python (Client-Stub). Quelle: siehe Kopfzeile der .txidl.\n",
        "from __future__ import annotations\n",
        "\n",
        "from typing import TypedDict\n",
        "\n",
        "from txruntime import Transaction\n",
    ]
    for system in contract.systems:
        for decl in system.types:
            lines.append("\n\n")
            lines.append(f"class {decl.name}(TypedDict):\n")
            if not decl.fields:
                lines.append("    pass\n")
            for fld in decl.fields:
                lines.append(f"    {fld.name}: {python_type(fld.type)}\n")
    for system in contract.systems:
        for op in system.operations:
            lines.append("\n\n")
            lines.append(_client_fn(system, op))
    return "".join(lines)


def generate_server(contract: Contract) -> str:
    """Server-Skeleton (Python): `@system`/`@operation`, Rümpfe als `NotImplementedError`.

    Die 2PC-Hooks (`prepare`/`commit`/`rollback`) stellt der Fach-Workspace als
    Resource-Adapter bereit; die Fachlogik stagt ihre Arbeit über `ctx.resource`
    – angewendet erst bei COMMIT (siehe `txruntime.TxContext`).
    """
    lines = [
        _HEADER,
        "# Binding: Python (Server-Skeleton). Fachlogik in den Rümpfen ergänzen.\n",
        "from __future__ import annotations\n",
        "\n",
        "from txruntime import TxContext, operation, system\n",
    ]
    for system in contract.systems:
        desc = f"Skeleton für System {system.name} (sync={system.sync}, mode={system.mode}"
        if system.timeout:
            desc += f", timeout={system.timeout}"
        desc += "). Facharbeit über ctx.resource stagen (angewendet erst bei COMMIT)."
        lines.append("\n\n")
        lines.append(f'@system("{system.name}")\n')
        lines.append(f"class {_pascal(system.name)}Server:\n")
        lines.append(f'    """{desc}"""\n')
        if not system.operations:
            lines.append("    pass\n")
        for op in system.operations:
            params = ["self", "ctx: TxContext"] + [
                f"{_snake(p.name)}: {python_type(p.type)}" for p in op.params
            ]
            lines.append("\n")
            lines.append(f'    @operation("{op.name}")\n')
            lines.append(f"    def {_snake(op.name)}({', '.join(params)}) -> dict:\n")
            lines.append(f'        raise NotImplementedError("{op.name}")\n')
    return "".join(lines)

"""Parser für die `txidl`-IDL -> sprachneutrales IR.

Reine stdlib, keine externen Abhängigkeiten. Setzt die EBNF aus
`architecture/idl-stub-vertrag.md` §3 um. Zwei bewusste Abweichungen zur
dort skizzierten Grammatik, die das Beispiel §4 verlangt:

- Das Ergebnis einer Operation ist entweder **ein** Typ (`-> StockReservation`)
  oder eine eingeklammerte Liste (`-> (A, B)`).
- Felder in `message`/`state` dürfen mit Komma **oder** Zeilenumbruch getrennt
  sein.
- Eine Operation darf einen op-genauen Sync-Level tragen
  (`operation ReadStock(string sku) -> StockView sync NONE`, E1); fehlt er,
  erbt sie den System-Wert.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .ir import Contract, Field, Operation, Param, System, TypeDecl


class ParseError(Exception):
    """Syntaxfehler in einem `.txidl`-Contract (mit Zeilennummer)."""


@dataclass(frozen=True)
class _Token:
    kind: str  # "ident" | "number" | "symbol" | "eof"
    value: str
    line: int


_SYMBOLS = set("{}()<>,=")


def _tokenize(text: str) -> list[_Token]:
    tokens: list[_Token] = []
    i, line, n = 0, 1, len(text)
    while i < n:
        ch = text[i]
        if ch == "\n":
            line += 1
            i += 1
        elif ch in " \t\r":
            i += 1
        elif (ch == "/" and i + 1 < n and text[i + 1] == "/") or ch == "#":
            while i < n and text[i] != "\n":
                i += 1
        elif ch == "-" and i + 1 < n and text[i + 1] == ">":
            tokens.append(_Token("symbol", "->", line))
            i += 2
        elif ch in _SYMBOLS:
            tokens.append(_Token("symbol", ch, line))
            i += 1
        elif ch.isdigit():
            j = i
            while j < n and text[j].isdigit():
                j += 1
            tokens.append(_Token("number", text[i:j], line))
            i = j
        elif ch.isalpha() or ch == "_":
            j = i
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            tokens.append(_Token("ident", text[i:j], line))
            i = j
        else:
            raise ParseError(f"Zeile {line}: unerwartetes Zeichen {ch!r}")
    tokens.append(_Token("eof", "", line))
    return tokens


class _Parser:
    def __init__(self, tokens: list[_Token]) -> None:
        self._tokens = tokens
        self._pos = 0

    # -- Tokenzugriff -----------------------------------------------------
    def _peek(self) -> _Token:
        return self._tokens[self._pos]

    def _advance(self) -> _Token:
        tok = self._tokens[self._pos]
        self._pos += 1
        return tok

    def _at_symbol(self, value: str) -> bool:
        tok = self._peek()
        return tok.kind == "symbol" and tok.value == value

    def _expect_symbol(self, value: str) -> None:
        tok = self._peek()
        if not self._at_symbol(value):
            raise ParseError(f"Zeile {tok.line}: erwartet {value!r}, gefunden {tok.value!r}")
        self._advance()

    def _expect_ident(self, value: str | None = None) -> str:
        tok = self._peek()
        if tok.kind != "ident" or (value is not None and tok.value != value):
            expected = value or "Bezeichner"
            raise ParseError(f"Zeile {tok.line}: erwartet {expected!r}, gefunden {tok.value!r}")
        return self._advance().value

    # -- Grammatik --------------------------------------------------------
    def parse(self) -> Contract:
        systems: list[System] = []
        while self._peek().kind != "eof":
            systems.append(self._parse_system())
        if not systems:
            raise ParseError("leerer Contract: mindestens ein 'system' erwartet")
        return Contract(systems)

    def _parse_system(self) -> System:
        self._expect_ident("system")
        system = System(self._expect_ident())
        self._expect_symbol("{")
        while not self._at_symbol("}"):
            kw = self._peek()
            if kw.kind != "ident":
                raise ParseError(f"Zeile {kw.line}: erwartet Deklaration, gefunden {kw.value!r}")
            if kw.value == "sync":
                self._advance()
                self._expect_symbol("=")
                system.sync = self._parse_sync_value()
            elif kw.value == "mode":
                self._advance()
                self._expect_symbol("=")
                system.mode = self._expect_ident()
            elif kw.value == "timeout":
                self._advance()
                self._expect_symbol("=")
                number = self._advance()
                if number.kind != "number":
                    raise ParseError(f"Zeile {number.line}: erwartet Zahl, gefunden {number.value!r}")
                system.timeout = f"{number.value}{self._expect_ident()}"
            elif kw.value in ("message", "state"):
                system.types.append(self._parse_type_decl())
            elif kw.value == "operation":
                system.operations.append(self._parse_operation())
            else:
                raise ParseError(f"Zeile {kw.line}: unbekannte Deklaration {kw.value!r}")
        self._expect_symbol("}")
        return system

    def _parse_type_decl(self) -> TypeDecl:
        kind = self._advance().value
        name = self._expect_ident()
        self._expect_symbol("{")
        fields: list[Field] = []
        while not self._at_symbol("}"):
            ftype = self._parse_type()
            fields.append(Field(ftype, self._expect_ident()))
            if self._at_symbol(","):
                self._advance()
        self._expect_symbol("}")
        return TypeDecl(kind, name, fields)

    def _parse_type(self) -> str:
        base = self._expect_ident()
        if self._at_symbol("<"):
            self._advance()
            inner = self._parse_type()
            self._expect_symbol(">")
            return f"{base}<{inner}>"
        return base

    def _parse_sync_value(self) -> str:
        """`NONE` | `CONFIRM` | `2PC` – nur `2PC` beginnt mit einer Ziffer."""
        tok = self._peek()
        if tok.kind == "number":
            number = self._advance()
            return f"{number.value}{self._expect_ident()}"
        return self._expect_ident()

    def _parse_operation(self) -> Operation:
        self._expect_ident("operation")
        name = self._expect_ident()
        self._expect_symbol("(")
        params = self._parse_params()
        self._expect_symbol(")")
        self._expect_symbol("->")
        results = self._parse_results()
        op = Operation(name, params, results)
        # Optionale Suffixe, in beliebiger Reihenfolge:
        #   `sync <NONE|CONFIRM|2PC>`   – op-genauer Sync-Level (E1)
        #   `compensate <IDENT>`        – Kompensationsprogramm
        while self._peek().kind == "ident" and self._peek().value in ("sync", "compensate"):
            keyword = self._advance().value
            if keyword == "sync":
                op.sync = self._parse_sync_value()
            else:
                op.compensate = self._expect_ident()
        return op

    def _parse_params(self) -> list[Param]:
        params: list[Param] = []
        if self._at_symbol(")"):
            return params
        while True:
            ptype = self._parse_type()
            params.append(Param(ptype, self._expect_ident()))
            if self._at_symbol(","):
                self._advance()
                continue
            return params

    def _parse_results(self) -> list[str]:
        if self._at_symbol("("):
            self._advance()
            results: list[str] = []
            if not self._at_symbol(")"):
                while True:
                    results.append(self._parse_type())
                    if self._at_symbol(","):
                        self._advance()
                        continue
                    break
            self._expect_symbol(")")
            return results
        return [self._parse_type()]


def parse(text: str) -> Contract:
    """IDL-Text -> IR."""
    return _Parser(_tokenize(text)).parse()


def parse_file(path: str | Path) -> Contract:
    """`.txidl`-Datei -> IR."""
    return parse(Path(path).read_text(encoding="utf-8"))

# Amplex

[![Docs](https://github.com/simplytest/amplex/actions/workflows/docs.yml/badge.svg)](https://github.com/simplytest/amplex/actions/workflows/docs.yml)

**Amplex** ist ein schlanker Python-Prototyp für **Distributed Program Link
(DPL)** – „ein Programm auf einem **entfernten** System aufrufen" – mit einer
**optionalen 2PC-Klammer** („alles oder nichts"). Contract-First über `.txidl`,
Ort-Transparenz über einen Katalog.

Der Name kommt von lat. *amplecti* – **umarmen**: die Klammer, die mehrere
Programme über Systeme hinweg zu einer Einheit umfasst.

## Was es zeigt

- **Contract-First:** eine `.txidl`-Datei je System ist die einzige Wahrheit;
  daraus entstehen typsichere Client-Stubs **und** der Katalog.
- **Ort-Transparenz:** `link("ReserveStock", …)` kennt kein Host/Port – der
  Katalog löst Programm → System → URL auf.
- **2PC mit Hierarchie:** Wurzel-Koordinator, UND-Aggregation, Presumed Abort und
  In-doubt-Recovery über ein durables WAL (SQLite, `synchronous=FULL`).
- **Sync-Level je Operation:** `sync NONE` (kein Syncpoint) · `CONFIRM` (durabel
  quittieren, kein Rückroll) · `2PC` (Voll-Teilnehmer).
- **Docker-Demo:** dieselbe Bestellung verteilt über Container (OrbStack/Docker
  Compose).

## Schnellstart

Voraussetzung: **Python 3.13** – der Prototyp ist **stdlib-only** (keine
Abhängigkeiten).

```bash
cd prototype

# 1) Tests (schnellster Nachweis, dass alles läuft)
python3 -m unittest discover -s tests -p 'test_*.py'
# Ran 76 tests ... OK

# 2) Contracts prüfen, Client-Stubs und Katalog erzeugen
python3 -m txidl check idl/*.txidl
python3 -m txidl gen --kind client --package --out gen idl/*.txidl
python3 -m txidl deploy --format env --out gen idl/*.txidl

# 3) Zurück ins Repo-Wurzelverzeichnis – erster Aufruf (ohne Docker)
cd ..
python3 docs/examples/hello_dpl.py
```

Die vollständige Schritt-für-Schritt-Anleitung steht in Kapitel 5 der Hilfe
(„Schnellstart").

## Verteilt über Container (Docker/OrbStack)

```bash
cd prototype
./chaos.sh biz-up     # drei Fach-Services (inventory, billing, shipping) + Aufrufer
./chaos.sh biz-demo   # eine Bestellung ausführen
./chaos.sh biz-ps     # Status
./chaos.sh biz-down
```

Der Katalog wird dabei **nicht** handgepflegt: `chaos.sh` erzeugt `SYNC_CATALOG`,
`SYNC_LEVELS` und `SYNC_PEERS` vor jedem Lauf frisch aus der IDL.

## Dokumentation

Die vollständige Hilfe (Sphinx, Kapitel 1–18) liegt unter [`docs/`](docs/) und ist
online:

**https://simplytest.github.io/amplex/**

Lokal bauen:

```bash
python3 -m venv .venv
.venv/bin/pip install -r docs/requirements.txt
.venv/bin/sphinx-build -b html docs docs/_build/html -W
```

## Projektstruktur

| Pfad | Inhalt |
|------|--------|
| `prototype/syncpoint/` | 2PC-Kern: WAL, Runtime, Transporte |
| `prototype/txidl/` | IDL-Toolchain: Parser, IR, Codegen, Deployment, Web-UI |
| `prototype/idl/*.txidl` | Contracts (`billing`, `inventory`, `shipping`) |
| `prototype/*.py` | Einstiegspunkte (`node_main`, `service_main`, `app`, `services`, `ctl`) |
| `prototype/tests/` | Test-Suite (76 Tests) |
| `docs/` | Sphinx-Hilfe (Kapitel 1–18) + `examples/` |
| `architecture/` | Formale Spezifikationen (2PC, WAL, IDL-Vertrag, APPC-Erweiterungen) |

## Status

- Der **2PC-Kern**, das **DPL-Modell** und die **IDL-Toolchain** sind implementiert
  und durch 76 Tests abgesichert.
- Von den APPC-Erweiterungen (siehe
  [`architecture/appc-erweiterungen.md`](architecture/appc-erweiterungen.md)) ist
  **E1 (Sync-Level je Operation) umgesetzt**; E2–E4 (Sicherheits-/Identitätskontext,
  parallele Conversations, Flow-Control) sind Entwurf.

## Lizenz

Noch nicht festgelegt.

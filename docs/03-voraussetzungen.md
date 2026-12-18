# 3. Voraussetzungen & Installation

## Was du brauchst

- **Python 3.13** (der Prototyp nutzt ausschließlich die Standardbibliothek –
  kein `pip install` für den Prototyp selbst!).
- Optional **Docker + OrbStack** für die verteilte Demo (mehrere Container).
- **Sphinx**, nur um *diese Hilfe* zu bauen (eigenes `venv`, siehe unten).

Prüfe Python und pip:

```bash
python3 --version        # erwartet: Python 3.13.x
python3 -m pip --version
```

## Den Prototyp starten (ohne Docker)

Der Prototyp ist stdlib-only. Wechsle in das Verzeichnis und lasse die Tests
laufen – das ist der schnellste Weg zu sehen, dass alles funktioniert:

```bash
cd prototype
python3 -m unittest discover -s tests -p 'test_*.py'
```

Erwartete Ausgabe (Auszug): `Ran 58 tests ... OK`.

```{admonition} Warum stdlib-only?
:class: note
Der Prototyp soll ohne Abhängigkeiten laufen und leicht lesbar bleiben. Der
IDL-Generator (`txidl`) ist ebenfalls reines Python – keine externen Pakete.
```

## Diese Hilfe (Sphinx) bauen

Die Doku-Toolchain liegt in einem **separaten** `venv` (sie ist *nicht* Teil des
Prototyps):

```bash
# aus dem Repo-Wurzelverzeichnis
python3 -m venv .venv
.venv/bin/pip install -r docs/requirements.txt

# HTML bauen
cd docs
make html            # -> docs/_build/html/index.html
open _build/html/index.html
```

Oder direkt:

```bash
.venv/bin/sphinx-build -b html docs docs/_build/html
```

## Verzeichnis-Merksatz

Zwei Wurzeln sind wichtig:

- `prototype/` – hier läuft alles (Tests, Generator, Demo). `cd prototype` ist
  der Ausgangspunkt für **alle** Kommandos der nächsten Kapitel.
- `docs/` – nur diese Hilfe.

```{admonition} Alle Kommandos ab jetzt aus `prototype/`
:class: tip
Wenn nicht anders vermerkt, gelten alle `python3 -m …`-Befehle **im Verzeichnis
`prototype/`**. Nur die Beispielskripte liegen unter `docs/examples/`.
```

## Docker/OrbStack (für Kapitel 11)

Nur nötig, wenn du die echte Verteilung über mehrere Container sehen willst:

```bash
docker --version         # oder: orb version
docker compose version
```

Weiter mit {doc}`04-glossar` (Nachschlagewerk) oder direkt zu {doc}`05-schnellstart`.

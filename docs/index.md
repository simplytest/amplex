# Amplex – Hilfe

*Der Name kommt von lat. „amplecti" – **umarmen**: die Klammer, die mehrere
Programme über Systeme hinweg zu einer Einheit umfasst. Dahinter steckt das
**Distributed-Program-Link**-Modell (DPL) mit einer optionalen 2PC-Klammer.*

Willkommen. Diese Hilfe bringt dich **von null** zu einem laufenden Aufruf:
eine Anwendung ruft ein Programm auf einem **anderen** System auf – mit oder
ohne gemeinsamer Transaktion – und du verstehst jeden Schritt.

Du brauchst **kein Vorwissen** über verteilte Aufrufe, 2PC oder das Projekt. Wir
fangen bei „was ist das überhaupt" an und arbeiten uns Schritt für Schritt bis
zum Betrieb mit Docker vor. Jeder Befehl ist zum Kopieren gedacht.

## Warum?

Über mehrere Systeme hinweg **atomar** zu arbeiten – entweder klappt alles oder
nichts – ist mit Microservices überraschend schwer. Dieses Projekt zeigt das
**Distributed-Program-Link**-Modell (DPL: „ein Programm auf einem **entfernten**
System aufrufen") als schlanken Python-Prototyp: **Contract-First** (`.txidl`),
**Ort-Transparenz** über einen Katalog und eine **optionale 2PC-Klammer**. Was
das von REST/gRPC, Message Queues, Sagas und XA unterscheidet – und wann man es
*nicht* braucht – steht in {doc}`02-einfuehrung`.

**Eilig oder skeptisch?** {doc}`01-pitch` ist die Zwei-Minuten-Kurzfassung:
Problem, der neue Weg in vier Aufrufen, die häufigsten Einwände und was es
ehrlich kostet. Die formalen Grundlagen (Invarianten I1–I6, FLP-Grenze,
hierarchische Aggregation, Korrektheitsargument) fässt {doc}`11-grundlagen-2pc`
zusammen; {doc}`12-wal-recovery` erklärt den durabilen Speicher und
{doc}`13-timeout-eskalation` das Verhalten bei stummen Partnern – ganz hinten,
nur wenn du sie brauchst.

```{admonition} In 60 Sekunden
:class: tip
1. `cd prototype`
2. `python3 -m txidl check idl/*.txidl` – Contracts prüfen
3. `python3 -m txidl gen --kind client --package --out gen idl/*.txidl` – Stubs erzeugen
4. `python3 -m txidl deploy --format env --out gen idl/*.txidl` – **Katalog** erzeugen
5. `cd .. && python3 docs/examples/hello_dpl.py` – erster Aufruf (ohne Docker)

Wie das zusammenhängt, erklärt „{doc}`05-schnellstart`".
```

## Wie diese Hilfe aufgebaut ist

```{toctree}
:maxdepth: 2
:caption: Erste Schritte

01-pitch
02-einfuehrung
03-voraussetzungen
04-glossar
05-schnellstart
```

```{toctree}
:maxdepth: 2
:caption: Eine Anwendung bauen

06-contract
07-generieren
08-katalog
09-service-programme
10-aufrufen
```

```{toctree}
:maxdepth: 2
:caption: Hintergrund (optional)

11-grundlagen-2pc
12-wal-recovery
13-timeout-eskalation
```

```{toctree}
:maxdepth: 2
:caption: Praxis & Betrieb

14-beispiele
15-betrieb-docker
16-konfiguration
17-faq
18-referenz
```

## Die Idee in einem Satz

**Distributed Program Link (DPL)** heißt: ein Programm ruft ein anderes auf einem
**entfernten** System auf, **ohne dessen Ort zu kennen**. Dieses Projekt baut das
für Python nach – mit **Contract-First** (`.txidl`), **Ort-Transparenz**
(Katalog) und einer **optionalen Transaktionsklammer** (`PREPARE`/`COMMIT`).

Mehr dazu in {doc}`02-einfuehrung`.

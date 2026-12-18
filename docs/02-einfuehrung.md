# 2. Einführung: Worum geht es?

## Motivation: warum es dieses Projekt gibt

Microservices haben das **Aufrufen** leicht gemacht (HTTP/gRPC) – aber die
**Atomarität über mehrere Dienste** bleibt das Problem. Eine Bestellung betrifft
Lager, Rechnung und Versand; fällt der Versand aus, darf das Lager nicht „halb"
reduziert bleiben. In der Praxis mündet das oft in einem von drei Kompromissen:

- gar keine gemeinsame Transaktion – Fehler muss man mühsam „kompensieren",
- ein nachträglich herangezogenes Saga-/Orchestrierungs-Framework, oder
- zurück zum Monolithen, damit eine einzige Datenbank reicht.

Dieses Projekt zeigt einen vierten, **kleineren** Weg – das
**Distributed-Program-Link**-Modell (DPL): *ein Programm auf einem anderen System
aufrufen, wahlweise eingebettet in eine gemeinsame Transaktion.* Der Vertrag
steht in einer kleinen Datei (`.txidl`), der **Ort** eines Programms ist
unsichtbar (Katalog), und die **Transaktionsklammer**
(`PREPARE`/`COMMIT`/`ROLLBACK`) ist Teil des Vertrags.

## Das Problem

Stell dir vor, dein Onlineshop besteht aus mehreren kleinen Diensten:
**Lager**, **Rechnung**, **Versand**. Eine Bestellung betrifft alle drei. Wenn der
Versand fehlschlägt, darf das Lager nicht „halb" reduziert bleiben – entweder
klappt **alles** oder **nichts**.

Klassisch löst man das mit einem Aufruf-Mechanismus, der zwei Dinge kann:

1. ein **Programm auf einem anderen Rechner** aufrufen, und
2. diesen Aufruf in eine **gemeinsame Transaktion** einbetten.

Genau das ist **Distributed Program Link (DPL)** – und dieses Projekt baut es
für Python nach.

```{admonition} Name und Herkunft
:class: note
Der **Produktname Amplex** (lat. *amplecti*, „umarmen") meint die Klammer, die
mehrere Programme über Systeme hinweg umfasst. Das **Repo** heißt `dpl_appc` –
historisch lief **DPL** über **APPC** (*Advanced Program-to-Program Communication*,
IBMs LU-6.2-Protokoll), dem zollt der Arbeitsname Tribut. **APPC als Transport ist
hier nicht implementiert**: unser Transport ist schlichtes HTTP/JSON. Mehrere
APPC-Konversations- und Syncpoint-Eigenschaften sind aber bereits **analog**
vorhanden (Conversation-Bracket, Sync-Level-Deklaration, Mode/Timeout, Syncpoint
mit In-doubt und Recovery). Mehr dazu in {doc}`04-glossar`.
```

## Was dieses Projekt anders macht

Hier eine ehrliche Einordnung – **keine** dieser Techniken ist „schlecht", sie
beantworten nur unterschiedliche Fragen:

| Statt … | Der Unterschied hier |
|---------|----------------------|
| REST/HTTP + lokale DB-Transaktion | Die Transaktion reicht **über Rechnergrenzen** (2PC), nicht nur innerhalb einer Datenbank. |
| gRPC / Protobuf | Ebenfalls Contract-First und typsicher – aber **ohne** Transaktionsklammer im Vertrag. Hier ist `sync = 2PC` Teil des Contracts. |
| Message Queue (Kafka o. ä.) | Dort ist alles *eventual*; hier gibt es ein sofortiges, synchrones **COMMIT/ROLLBACK**. |
| Saga / Orchestrierung (Temporal, Camunda) | Für lange Prozesse mit Kompensation. Hier das viel kleinere Primitiv: *ein Aufruf in einer Klammer*. |
| XA / verteilte DB-Transaktionen | Atomar, aber an **Datenbanken** gebunden. Hier ist der Teilnehmer ein **Programm** mit einem eigenen Resource-Adapter. |
| Monolith (eine Datenbank) | Einfach, aber ohne Verteilung. Hier bleibt Verteilung möglich – **ohne** den Ort im Anwendungscode zu nennen. |

Zwei Dinge, die es bewusst **dem Nutzer überlässt**: die **Ort-Transparenz**
(Programm → System über den Katalog, kein Host/Port im Stub) und die
**Betriebsart** je Programm (read-only *oder* transaktional).

```{admonition} Wann es NICHT passt
:class: warning
Für einen einzelnen Dienst mit einer Datenbank brauchst du das **nicht** – eine
lokale Transaktion genügt. Langlebige, tagelange Geschäftsprozesse sind die
Domäne von Saga/Workflow-Engines. Und wo Ausfälle toleriert werden können,
bleibt eine Message Queue oft die einfachere Wahl. 2PC erkauft Atomarität mit
**Sperren** und **Verfügbarkeit** – das ist ein bewusster Tausch, kein Freifahrtschein.
```

## DPL – die Basis: ein Aufruf über Rechnergrenzen

DPL ist zuerst der **Aufruf**: ein Programm ruft ein anderes auf einem
**entfernten** System auf – ohne dessen Ort zu kennen. Das ist immer dabei.

- **Ort-Transparenz** – Der Aufrufer nennt **nur den Programmnamen**. *Wo* das
  Programm läuft, entscheidet der Katalog, nicht der Code.
- **Ein Contract als Wahrheit** – Aus einer `.txidl` entstehen Client-Stubs *und*
  der Katalog; Code und Deployment können nicht auseinanderlaufen.
- **Gleicher Code, lokal wie verteilt** – Ob der Aufruf im selben Prozess oder
  über einen Host läuft, entscheidet allein der Katalog.

## 2PC – die optionale Erweiterung: die Klammer

Auf Wunsch kommt **eine** Erweiterung dazu: `sync = 2PC` fasst mehrere Aufrufe zu
**einer** Transaktionsklammer zusammen – **alles oder nichts**, über
Rechnergrenzen hinweg. Ohne sie bleibt jeder Aufruf ein einzelner
Request/Response (`sync = NONE`).

Die Klammer ist bewusst **optional** – und sie hat einen Preis: Sperren und
Verfügbarkeit (siehe „Wann es NICHT passt" oben).

## Die dreistufige Kette: Transaktion → Programm → System

Das ist das Herzstück. Drei Begriffe, die immer wieder vorkommen:

- **Transaktion** – die Klammer um mehrere Aufrufe. Sie entscheidet am Ende:
  `COMMIT` (alles anwenden) oder `ROLLBACK` (alles verwerfen).
- **Programm** (auch *Operation*) – *was* aufgerufen wird, z. B. `ReserveStock`.
  Ein logischer Name, ohne Ort.
- **System** (SYSID) – *wo* es läuft, z. B. `inventory`. Ein System ist eine
  „Region", die **mehrere Programme** hosten kann.

```text
  Transaktion "tx-…"
    ├── ruft Programm ReserveStock  → System inventory
    ├── ruft Programm RecordMovement → System inventory   (dasselbe System!)
    ├── ruft Programm CreateInvoice  → System billing
    └── ruft Programm CreateShipment → System shipping
```

```{admonition} Wichtig: Ein System = ein Teilnehmer, ein Vote
:class: important
`inventory` hostet **zwei** Programme. Trotzdem stimmt es bei einem Syncpoint nur
**einmal** ab (ein Teilnehmer, ein Vote). Das ist der Unterschied zwischen
„Programm" und „System": viele Programme, ein System, eine Stimme.
```

## Ort-Transparenz: der Katalog

Der Anwendungscode nennt **nur den Programmnamen**. Welches System ein Programm
ausführt, steht **nicht** im Code, sondern in einer Deployment-Definition – dem
**Katalog**:

```text
ReserveStock    -> inventory
RecordMovement  -> inventory
CreateInvoice   -> billing
CreateShipment  -> shipping
```

Dieselbe Anwendung läuft dadurch unverändert auf einem Rechner oder verteilt –
es ändert sich nur der Katalog.

Es gibt **zwei getrennte Auflösungsebenen** – die verwechselt man leicht:

| Ebene | Frage | Wo |
|-------|-------|----|
| logisch | Programm → **SYSID** | **Katalog** (`SYNC_CATALOG`, aus der IDL) |
| physisch | SYSID → **URL** | Transport-Directory (`SYNC_PEERS` + `SYNC_PORT`) |

## Zwei Betriebsarten

Nicht jeder Aufruf braucht eine Transaktion. Deshalb gibt es zwei Sorten:

| `sync` | Bedeutung | Ablauf |
|--------|-----------|--------|
| `NONE` | **read-only / Nachricht** | ein Aufruf, eine Antwort. Kein PREPARE/COMMIT. |
| `2PC` | **transaktional** | Aufruf *staged* nur; `syncpoint()` wendet alles an. |

Beide nutzen denselben Draht („CALL"). Der Unterschied ist nur, ob am Ende ein
Syncpoint läuft. Read-only haben wir in {doc}`14-beispiele` als eigenes Beispiel.

## Contract-First: die `.txidl` ist die Wahrheit

Du schreibst **einmal** eine kleine Vertragsdatei (`.txidl`). Daraus werden
**generiert**:

- die **Client-Stubs** (typisierte Aufruf-Funktionen), und
- die **Deployment-Definition** (Katalog, Sync-Level + Systemliste).

Den **Server** (das Service-Programm) schreibst du selbst – der Generator liefert
dir dafür ein Skelett. Warum? „Welche Klasse ein Programm implementiert" ist eine
Implementierungsfrage, kein Teil des Vertrags.

## Aufbau des Repositorys

```text
dpl_appc/
├── architecture/        5 festgeschriebene Spezifikationen (das „Warum")
├── docs/                diese Hilfe (Sphinx)
│   └── examples/        lauffähige Beispiele (hello_dpl.py, order_demo.py, …)
├── prototype/           der Prototyp – komplett stdlib-only
│   ├── syncpoint/       Protokoll-Kern: Node, WAL, Transport, Runtime
│   ├── txidl/           IDL-Generator: Parser, IR, Codegen, Deployment, App
│   ├── idl/             die .txidl-Contracts  ← Quelle der Wahrheit
│   ├── gen/             GENERIERT: Client-Stubs + deployment.env
│   ├── tests/           Test-Suite (76 Tests)
│   ├── services.py      Beispiel-Serviceprogramme (Inventory, Billing, Shipping)
│   ├── app.py           Beispiel-Aufrufer: eine Bestellung über 3 Systeme
│   ├── service_main.py  Container-Einstieg eines Fach-Systems
│   ├── node_main.py     Container-Einstieg (Hierarchie-Demo)
│   ├── ctl.py           Steuer-CLI (trigger/inspect/block/gc …)
│   ├── chaos.sh         Orchestrierung: Start, Demo, Fault-Injection
│   ├── docker-compose.biz.yml   Business-Demo (3 Services + App)
│   └── docker-compose.yml       Hierarchie-Demo
└── .venv/               Doku-Toolchain (Sphinx) – nur für diese Hilfe
```

## Die fünf Spezifikationen

Die verbindlichen Dokumente liegen in `architecture/`:

1. **Formale 2PC-Spezifikation** – Invarianten I1–I6, Zustände, Phasen.
2. **Hierarchisches 2PC** – Kette A→B→C, UND-Aggregation, rekursive ACK.
3. **WAL-Datenmodell & Recovery** – durabler Zustand, Presumed Abort, GC.
4. **IDL & Stub-Vertrag** – Grammatik, Generierung, Katalog.
5. **Timeout- & Eskalations-Policy** – Zonen Alpha/Beta, Backoff, Eskalation.

Als **Entwurf** (noch nicht festgeschrieben) liegt zudem
`architecture/appc-erweiterungen.md` bereit: welche APPC-Eigenschaften sich als
Erweiterung lohnen.

Für den Alltag reicht diese Hilfe; die Specs erklären das *Warum* im Detail.
Wer die **formalen Grundlagen** (Systemmodell, Invarianten I1–I6, FLP-Grenze,
hierarchische UND-Aggregation, Korrektheitsargumentation) vertiefen möchte, findet
sie in {doc}`11-grundlagen-2pc` – ganz hinten, als optionaler Hintergrund. Für den
Einstieg reicht es, zu wissen: **es gibt sechs Invarianten, und der Prototyp hält
sie ein.**

Weiter geht's mit {doc}`03-voraussetzungen` – was du zum Mitmachen brauchst.

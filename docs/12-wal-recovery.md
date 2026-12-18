# 12. WAL & Recovery: warum nichts verloren geht

Dieses Kapitel ist der **Speicher** im Hintergrund. Es erklärt, *wie* eine
einmal getroffene Entscheidung einen Absturz überlebt und was nach einem
Neustart automatisch passiert. Ohne diesen Speicher wären die Invarianten
**I4** (Stability) und **I5** (Durability) aus {doc}`11-grundlagen-2pc` nur
Absichtserklärungen.

Du brauchst das **nicht**, um einen Aufruf zum Laufen zu bringen – dafür reicht
{doc}`05-schnellstart`. Lies dieses Kapitel, wenn du verstehen willst, *warum*
eine Entscheidung durch einen Crash hindurch hält und wie das System sich selbst
repariert. Die vollständige Spezifikation steht in `architecture/` (Übersicht in
{doc}`18-referenz`).

```{admonition} Kernidee in einem Satz
:class: important
Das **Write-Ahead-Log (WAL)** ist der einzige Grund, warum die Safety-Garantien
gelten: **Erst schreiben und fsyncen, dann senden.** Eine Steuernachricht
(`PREPARE`, `COMMIT`, `ROLLBACK`) verlässt den Knoten **nie**, bevor der
zugehörige Zustand dauerhaft auf Platte steht (I5).
```

## Der Speicher: SQLite im WAL-Modus

- **SQLite im WAL-Modus** mit `PRAGMA journal_mode = WAL` und
  `PRAGMA synchronous = FULL`.
- `FULL` erzwingt ein **`fsync` der WAL bei jedem Commit** – genau das macht den
  **Point of No Return** durability-sicher.
- Die Datei liegt auf einem **benannten Docker-Volume** (Dev) bzw. einem festen
  Pfad (Prod), damit sie Container-Neustarts überlebt.

```{admonition} Warum nicht Redis?
:class: note
Redis-AOF fsynct standardmäßig nur **sekündlich** – damit ist es **nicht**
durability-sicher. Redis bleibt dem **pseudoconversational State** vorbehalten
(getrennter Store, getrennte Verantwortung).
```

## Das Schema: drei Tabellen

Koordinator- und Teilnehmer-Sicht liegen in **einer** Datenbank:

```sql
-- 1) Entscheidungs-/Zustandslog aus Sicht des lokalen Knotens
CREATE TABLE tx_log (
    tx_id        TEXT PRIMARY KEY,       -- z. B. UUIDv7
    role         TEXT NOT NULL,          -- 'COORD' | 'PART'  (lokal dominante Rolle)
    state        TEXT NOT NULL,          -- PREPARING|PREPARED|COMMITTED|ABORTED|ENFORCING|DONE
    parent_sys   TEXT,                   -- beim Teilnehmer: wer ist mein Parent?
    created_at   INTEGER NOT NULL,       -- epoch ms
    decided_at   INTEGER,                -- gesetzt bei COMMITTED/ABORTED
    done_at      INTEGER                 -- gesetzt bei DONE
);

-- 2) Bekannte Teilnehmer (nur Sicht des Koordinators)
CREATE TABLE tx_participants (
    tx_id           TEXT NOT NULL,
    participant_sys TEXT NOT NULL,       -- SYSID des Childs
    vote            TEXT,                -- NULL | 'COMMIT' | 'ABORT' | 'READ_ONLY'
    ack             INTEGER NOT NULL DEFAULT 0,
    attempts        INTEGER NOT NULL DEFAULT 0,
    last_attempt_at INTEGER,
    PRIMARY KEY (tx_id, participant_sys)
);

-- 3) Kein generisches Undo-Log: das Rückgängigmachen liegt im Fach-Adapter
--    (siehe Hinweis unten) – das WAL hält nur Zustand und Votes.

CREATE INDEX idx_tx_log_state ON tx_log(state);
```

```{admonition} Rollen-Hinweis
:class: tip
Ein Knoten kann zu *einer* Transaktion sowohl `COORD` (nach unten) als auch
`PART` (nach oben) sein – genau die inneren Knoten des Baums aus
{doc}`11-grundlagen-2pc`. `tx_log.role` hält die **lokal dominante** Rolle; die
Tabelle `tx_participants` existiert nur, wenn der Knoten auch Koordinator ist.
```

```{admonition} Hinweis zur Umsetzung (Prototyp)
:class: note
Der Code (`prototype/syncpoint/wal.py`) verwendet die Tabellennamen `tx` und
`part` (statt `tx_log`/`tx_participants`) sowie die Spalten `parent_sysid`,
`decision` und `attention`; der Vote steht in `part.acked`. Ein **generisches**
Undo-Log gibt es nicht – das Rückgängigmachen (Undo) implementiert der
**Fach-Adapter** (`prototype/services.py`, idempotentes `rollback()`), nicht das
WAL. Das WAL hält nur den Transaktionszustand und die Teilnehmer-Votes.
```

## Die Write-Ahead-Regel

Die zentrale Regel, konkret als Ablauf:

```mermaid
flowchart TD
    A["Entscheidung steht im Speicher"] --> B["BEGIN; UPDATE tx_log SET state=…; COMMIT (fsync)"]
    B --> C{"fsync erfolgreich?"}
    C -- nein --> D["Abbruch, kein Netzsende"]
    C -- ja --> E["Erst JETZT Nachricht senden"]
```

**Verboten:** eine Steuernachricht senden, bevor der zugehörige WAL-Eintrag
gefsynct ist. Jeder Verstoß bricht **I5**.

| Ereignis | Vor dem Senden zu schreiben |
|----------|------------------------------|
| `PREPARE` an Children | `tx_log.state = PREPARING` (Koordinator) |
| `VOTE_*` nach oben | `tx_log.state = PREPARED` (Teilnehmer, inkl. Sperre) |
| Decision (`COMMIT`/`ROLLBACK`) an Children | `tx_log.state = COMMITTED` / `ABORTED` + `decided_at` |
| `ACK` nach oben | `tx_log.state = DONE` + `done_at` (Teilnehmer) |
| Übergang „alles ACKed" | `tx_log.state = DONE` (Koordinator) |

## Der Recovery-Loop

Nach einem Neustart liest jeder Knoten sein WAL und bringt sich selbst wieder in
einen konsistenten Zustand – **ohne** zu raten.

### Koordinator-Recovery

```mermaid
flowchart TD
    S["Start: scan tx_log WHERE state <> 'DONE'"] --> Q{"state?"}
    Q -- PREPARING --> PA["Presumed Abort<br/>UPDATE state='ABORTED'<br/>+ ROLLBACK an Children"]
    Q -- COMMITTED --> EC["Enforce: an alle Teilnehmer<br/>ohne ack=1 erneut COMMIT senden"]
    Q -- ABORTED --> EA["Enforce: an alle Teilnehmer<br/>ohne ack=1 erneut ROLLBACK senden"]
    PA --> GC["nach allen ACK: state='DONE'"]
    EC --> GC
    EA --> GC
```

### Teilnehmer-Recovery

```mermaid
flowchart TD
    S["Start: scan tx_log WHERE role='PART'<br/>AND state='PREPARED'"] --> A["GET status(tx_id) beim Parent"]
    A --> Q{"Antwort?"}
    Q -- COMMITTED --> AC["lokale Änderungen anwenden<br/>Sperre frei, state='DONE', ACK"]
    Q -- ABORTED --> AR["Undo anwenden<br/>Sperre frei, state='DONE', ACK"]
    Q -- unbekannt --> PD["Presumed Abort<br/>Undo anwenden, Sperre frei"]
    Q -- unerreichbar --> WI["in-doubt bleiben<br/>Retry mit Backoff (Sperre bleibt!)"]
```

```{admonition} Erreichbar oder nicht – das ist der Unterschied
:class: warning
Ein **unerreichbarer** Parent heißt *nicht* „abgebrochen": Der Teilnehmer bleibt
**in-doubt** und hält seine Sperre. Erst eine **Antwort** (oder „unbekannt", dann
greift *Presumed Abort*) darf die Sperre lösen. Details zur Wartezeit und
Eskalation stehen in {doc}`13-timeout-eskalation`.
```

### Retry- und Backoff-Policy

- Intervall: **1s → 2s → 5s → 10s → 30s → 60s** (Cap).
- Nach Erreichen einer **Eskalationsgrenze** (z. B. 15 min) bleibt der Zustand,
  zusätzlich wird ein `NEEDS_ATTENTION`-Flag gesetzt → Alarm an die Control Plane.
- **Niemals** wird ein Timeout zur endgültigen Entscheidung. Ein Timeout löst nur
  **Retry** oder **Eskalation** aus – siehe {doc}`13-timeout-eskalation`.

## Recovery im Bild

Ein Koordinator stürzt **nach** der Entscheidung ab und startet neu:

```mermaid
sequenceDiagram
    autonumber
    participant K as Koordinator (Crash → Neustart)
    participant C1 as Teilnehmer 1
    participant C2 as Teilnehmer 2

    Note over K: WAL: COMMITTED (bereits gefsynct)
    Note over K: … Absturz während Enforce …
    K->>K: Neustart, scan tx_log → COMMITTED
    K->>C1: COMMIT (Retry, idempotent)
    K->>C2: COMMIT (Retry, idempotent)
    C1-->>K: ACK (bereits angewendet → nur bestätigen)
    C2-->>K: ACK
    K->>K: UPDATE state='DONE'
```

## Idempotenz: warum doppeltes Senden nichts kaputt macht

- Jede Steuernachricht trägt die `tx_id`; der Empfänger prüft `tx_log.state`:
  - bereits `DONE` → **nicht erneut anwenden**, denselben `ACK` erneut senden.
- Das Rückgängigmachen einer bereits verworfenen Transaktion wird **nicht doppelt**
  angewandt (der Fach-Adapter rollt idempotent zurück).
- Ergebnis: ein doppelt gesendeter `COMMIT` ist **wirkungsgleich** → **I6**.

Das ist der Grund, warum Retries nach einem verlorenen `ACK` gefahrlos sind.

## GC und Aufbewahrung (Safety-kritisch)

Wann darf ein abgeschlossener Eintrag gelöscht werden?

```mermaid
flowchart TD
    S["Kandidat: tx_log.state='DONE'"] --> A{"alle tx_participants.ack=1?"}
    A -- nein --> KEEP["NICHT löschen<br/>(ein in-doubt-Teilnehmer könnte fragen)"]
    A -- ja --> B{"done_at älter als Aufbewahrungsfrist?"}
    B -- nein --> KEEP2["warten"]
    B -- ja --> DEL["DELETE tx_log + tx_participants + local_undo"]
```

```{admonition} Aufbewahrungsregel (Safety-kritisch)
:class: warning
Ein `COMMITTED`-Eintrag darf **erst** gelöscht werden, wenn **alle** Teilnehmer
`ack=1` haben. Ein blindes Zeitfenster wäre ein **I1-Bruch**: Ein später
fragender in-doubt-Knoten bekäme „unbekannt → Presumed Abort", während andere
längst committet haben.
```

## Zusammenfassung

- **Erst WAL + fsync, dann senden** – das ist I5 in der Praxis.
- Nach einem Crash bringt der **Recovery-Loop** jeden Knoten zurück: Koordinator
  per *Presumed Abort* / *Enforce*, Teilnehmer per Status-Abfrage.
- **GC nur nach allen ACKs** – sonst bricht I1.
- **Idempotenz** (I6) macht Retries gefahrlos.

Die Zeit- und Abbruchseite dieses Bildes – wann gewartet, wann abgebrochen und
wann eskaliert wird – behandelt {doc}`13-timeout-eskalation`.

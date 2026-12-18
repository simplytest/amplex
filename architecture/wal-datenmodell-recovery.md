# WAL-Datenmodell & Recovery-Loop

> Status: **Festgeschrieben (v1)** – implementiert in `prototype/syncpoint/wal.py`
> (SQLite, `synchronous=FULL`, Presumed Abort, GC erst nach allen ACKs), belegt durch
> `prototype/tests/test_business_store.py` und `prototype/tests/test_crash_recovery.py`.
> Baut auf [`syncpoint-2pc-formale-spezifikation.md`](./syncpoint-2pc-formale-spezifikation.md)
> (Invarianten, Modell) und [`syncpoint-2pc-hierarchisch.md`](./syncpoint-2pc-hierarchisch.md) (Topologie) auf.
> Zweck: die **konkrete, code-nahe Persistenz** und den **Recovery-Ablauf** festlegen.

---

## 1. Zweck

Das WAL (Write-Ahead-Log) ist der **einzige Grund, warum die Safety-Garantien (I4, I5)
gelten** (§8 der Basis-Spec). Dieses Dokument legt fest:

- das **Speichermodell** (Tabellen, Felder, Indizes),
- die **Schreibreihenfolge** (was wird *vor* welchem Netzsende gefsynct),
- den **Recovery-Loop** für Koordinator und Teilnehmer,
- die **GC-/Aufbewahrungsregeln** (Safety-kritisch).

---

## 2. Speichertechnologie

- **SQLite im WAL-Modus**, `PRAGMA synchronous = FULL`, `PRAGMA journal_mode = WAL`.
  - `FULL` erzwingt ein `fsync` der WAL bei jedem Commit → durability-sicher für den
    Point of No Return.
- Datei liegt auf einem **benannten Docker-Volume** (Dev) bzw. festem Pfad (Prod),
  damit sie Container-Neustarts überlebt.
- **Warum nicht Redis:** Redis-AOF fsynct standardmäßig sekündlich → nicht
  durability-sicher. Redis bleibt dem **pseudoconversational State** vorbehalten
  (getrennter Store, getrennte Verantwortung).

---

## 3. Schema (Koordinator- und Teilnehmer-Sicht in einer DB)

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

> **Rollen-Hinweis:** Ein Knoten kann zu *einer* Tx sowohl `COORD` (nach unten) als auch
> `PART` (nach oben) sein. `tx_log.role` hält die lokal dominante Rolle; die
> Kind-Tabelle `tx_participants` existiert nur, wenn er auch Koordinator ist.

> **Hinweis zur Umsetzung (Prototyp).** `prototype/syncpoint/wal.py` verwendet die
> Tabellennamen `tx` und `part` (statt `tx_log`/`tx_participants`) sowie die
> Spalten `parent_sysid`, `decision` und `attention`; der Vote-Wert steht in
> `part.acked`. Ein **generisches** Undo-Log gibt es nicht – das Rückgängigmachen
> (Undo) implementiert der **Fach-Adapter** (`prototype/services.py`, idempotentes
> `rollback()`), nicht das WAL. Das WAL hält nur den Transaktionszustand und die
> Teilnehmer-Votes.

---

## 4. Schreibreihenfolge (Write-Ahead-Regel)

Die zentrale Regel aus §2.4 der Basis-Spec, konkret:

```mermaid
flowchart TD
    A["Entscheidung steht im Speicher"] --> B["BEGIN; UPDATE tx_log SET state=...; COMMIT (fsync)"]
    B --> C{"fsync erfolgreich?"}
    C -- nein --> D["Abbruch, kein Netzsende"]
    C -- ja --> E["Erst JETZT Nachricht senden"]
```

**Verboten:** eine Steuernachricht (`PREPARE`, `COMMIT`, `ROLLBACK`) senden, bevor der
zugehörige WAL-Eintrag gefsynct ist. Jeder Verstoß bricht I5.

| Ereignis | Vor dem Senden zu schreiben |
|----------|------------------------------|
| `PREPARE` an Children | `tx_log.state = PREPARING` (Koordinator) |
| `VOTE_*` nach oben | `tx_log.state = PREPARED` (Teilnehmer, inkl. Lock) |
| Decision (`COMMIT`/`ROLLBACK`) an Children | `tx_log.state = COMMITTED` / `ABORTED` + `decided_at` |
| `ACK` nach oben | `tx_log.state = DONE` + `done_at` (Teilnehmer) |
| Übergang „alles ACKed" | `tx_log.state = DONE` (Koordinator) |

---

## 5. Recovery-Loop

### 5.1 Koordinator-Recovery (nach Neustart)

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

### 5.2 Teilnehmer-Recovery (nach Neustart)

```mermaid
flowchart TD
    S["Start: scan tx_log WHERE role='PART'<br/>AND state='PREPARED'"] --> A["GET status(tx_id) beim Parent"]
    A --> Q{"Antwort?"}
    Q -- COMMITTED --> AC["lokale Änderungen anwenden<br/>Lock frei, state='DONE', ACK"]
    Q -- ABORTED --> AR["Undo anwenden<br/>Lock frei, state='DONE', ACK"]
    Q -- unbekannt --> PD["Presumed Abort<br/>Undo anwenden, Lock frei"]
    Q -- unerreichbar --> WI["in-doubt bleiben<br/>Retry mit Backoff (Lock bleibt!)"]
```

### 5.3 Retry-/Backoff-Policy (Entwurf)

- Intervall: 1s → 2s → 5s → 30s → 60s (Cap).
- Nach Erreichen einer **Eskalationsgrenze** (z. B. 15 min): `state` bleibt, aber
  zusätzlich `NEEDS_ATTENTION`-Flag → Alarm an die Control Plane (§6.4 Basis-Spec).
- **Niemals** Timeout → endgültige Entscheidung. Timeout löst nur Retry/Eskalation aus.

---

## 6. GC und Aufbewahrung (Safety-kritisch)

```mermaid
flowchart TD
    S["Kandidat: tx_log.state='DONE'"] --> A{"alle tx_participants.ack=1?"}
    A -- nein --> KEEP["NICHT löschen<br/>(ein in-doubt-Teilnehmer könnte fragen)"]
    A -- ja --> B{"done_at älter als Aufbewahrungsfrist?"}
    B -- nein --> KEEP2["warten"]
    B -- ja --> DEL["DELETE tx_log + tx_participants + local_undo"]
```

**Regel (aus §9 Punkt 4 der Basis-Spec):**
Ein `COMMITTED`-Eintrag **darf erst** gelöscht werden, wenn **alle** Teilnehmer `ack=1`
haben. Ein blindes Zeitfenster wäre ein **I1-Bruch**: Ein später fragender
in-doubt-Knoten bekäme „unbekannt → Presumed Abort", während andere längst committed
haben.

---

## 7. Recovery-Sequenz im Bild (Koordinator-Crash nach Entscheidung)

```mermaid
sequenceDiagram
    autonumber
    participant K as Koordinator (crash → restart)
    participant C1 as Teilnehmer 1
    participant C2 as Teilnehmer 2

    Note over K: WAL: COMMITTED (bereits gefsynct)
    Note over K: ... Absturz während Enforce ...
    K->>K: Neustart, scan tx_log → COMMITTED
    K->>C1: COMMIT (Retry, idempotent)
    K->>C2: COMMIT (Retry, idempotent)
    C1-->>K: ACK (bereits angewendet → nur bestätigen)
    C2-->>K: ACK
    K->>K: UPDATE state='DONE'
```

---

## 8. Idempotenz-Umsetzung

- Jede Steuernachricht trägt `tx_id`; der Empfänger prüft `tx_log.state`:
  - bereits `DONE` → **neu anwenden vermeiden**, denselben `ACK` erneut senden.
- Der Undo-Eintrag einer bereits verworfenen Tx wird nicht doppelt angewandt
  (`local_undo` wird bei `DONE` konsumiert/gelöscht).
- Ergebnis: doppelter `COMMIT`-Versand ist **wirkungsgleich** → I6.

---

## 9. Offene Punkte

1. **Eskalationsgrenze** (5.3): exakter Schwellwert und Alarmierungskanal.
   → Eskalationsleiter und Zeitklassen definiert in
   [`timeout-eskalations-policy.md`](./timeout-eskalations-policy.md) §3/§7; konkreter
   Zahlenwert + Kanal noch offen.
2. **Undo-Format** (`undo_json`): generisch (JSON-Patch) vs. domänenspezifisch
   (je Fachadapter)? → **aufgelöst** in
   [`idl-stub-vertrag.md`](./idl-stub-vertrag.md) §7: bei `2PC` automatisch über
   `local_undo`; bei `NONE/CONFIRM` optional vertraglich deklariertes `compensate`.
3. **Snapshot/Checkpoint**: reicht WAL-Größe dauerhaft, oder braucht es kompaktierende
   Checkpoints bei hoher Last?
4. **Connection zwischen `tx_log` (SQLite) und Redis-State**: Konsistenzregel, falls
   beide beteiligt sind.

---

## 10. Referenzen

- Siehe Basis-Spec §10 (FLP, Presumed Abort) und Hierarchie-Spec §10.
- SQLite: *Write-Ahead Logging* + `synchronous`-Pragma (Durability-Semantik).

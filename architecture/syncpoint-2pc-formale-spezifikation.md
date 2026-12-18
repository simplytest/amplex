# Formale Mini-Spezifikation: Syncpoint / 2-Phasen-Commit (`dpl_appc`)

> Status: **Festgeschrieben (v1)** – implementiert im Prototyp (`prototype/syncpoint/`),
> Invarianten I1–I6 durch `prototype/tests/test_atomicity.py` belegt.
> Ziel dieses Dokuments: das mathematisch saubere Fundament für transaktionale,
> ortsunabhängige Aufrufe (DPL-/APPC-inspiriert) festschreiben, **bevor** Runtime, IDL oder Stubs entworfen werden.

---

## 1. Zweck und Geltungsbereich

Diese Spezifikation definiert das **Atomic-Commit-Protokoll** (Syncpoint) der Runtime.
Sie beschreibt:

- das System- und Fehlermodell (Annahmen),
- die Korrektheits-Invarianten,
- den Zustandsautomaten von Koordinator und Teilnehmer,
- die Recovery-Regeln (der eigentliche Härtefall),
- die Grenzen der Garantien – explizit und ehrlich.

Sie beschreibt **nicht**: Transport, Serialisierung, IDL, Stub-Generierung, Admin-UI.

---

## 2. Systemmodell (Annahmen)

Ohne diese Annahmen ist „korrekt" bedeutungslos. Alle Garantien in Abschnitt 8 gelten
**nur** unter dem hier definierten Modell.

### 2.1 Prozessmodell
- Endliche Menge von Knoten. Jeder Knoten besitzt eine **lokale, stabile Node-ID**.
- Pro Transaktion (`Tx-ID`) existiert genau **ein Koordinator** und **n ≥ 1 Teilnehmer**.
- Koordinator und Teilnehmer sind logische Rollen; ein Knoten kann beides sein.

### 2.2 Fehlermodell
- **Crash-Recovery**: Ein Knoten kann jederzeit anhalten und später wieder anlaufen.
  Er verliert dabei **nur flüchtigen Speicher**, nicht seinen persistenten WAL.
- **Fail-Stop / Fail-Recover**, **keine byzantinischen Fehler** (keine Lügen, keine
  Bit-Korruption innerhalb der Vertrauensgrenze).
- Nachrichten können verloren gehen, dupliziert werden oder sich **verzögern**;
  sie werden **nicht verfälscht**.

### 2.3 Netzwerkmodell
- **Partialsynchronität**: Timeouts werden *irgendwann* akkurat (eventual completeness
  eines Failure Detectors). Ein vollständig asynchrones Modell genügt **nicht** (siehe 2.5).

### 2.4 Dauerhaftigkeit (Durability-Annahme)
- Jeder Zustandsübergang des Commit-Protokolls wird **vor** dem Senden der
  korrespondierenden Nachricht in den **WAL geschrieben und gefsynct**.
- Diese Annahme ist die Voraussetzung für Invariante **I5**.

### 2.5 Bekannte theoretische Grenzen (nicht umgehbar)
- **FLP (1985)**: In einem asynchronen System mit auch nur *einem* möglichen Crash ist
  deterministischer Konsens unmöglich. Atomic Commit **ist** ein Konsensproblem
  (Gray & Lamport 2004) – deshalb ist **2PC inhärent blockierend**.
- **Konsequenz**: Wir garantieren **Safety unbedingt** und **Liveness nur bedingt**.
  Wer anderes behauptet, ignoriert FLP.

---

## 3. Rollen, Zustände und Begriffe

### 3.1 Zustände des Koordinators (pro `Tx-ID`)

```mermaid
stateDiagram-v2
    [*] --> INIT
    INIT --> PREPARING: PREPARE senden
    PREPARING --> COMMITTED: alle VOTE_COMMIT (WAL+fsync)
    PREPARING --> ABORTED: ≥1 VOTE_ABORT (WAL+fsync)
    COMMITTED --> COMMITTING: COMMIT verteilen
    ABORTED --> ABORTING: ROLLBACK verteilen
    COMMITTING --> DONE: alle ACK
    ABORTING --> DONE: alle ACK
    DONE --> [*]

    note right of COMMITTED
        Point of No Return
        (WAL-gesichert)
    end note
```
- `PREPARING` / `COMMITTED` / `ABORTED` sind **persistente (WAL-gesicherte) Zustände**.
- `COMMITTING` / `ABORTING` / `DONE` sind Fortschrittszustände nach der Entscheidung.
- `COMMITTED`/`ABORTED` ist der **Point of No Return**.

### 3.2 Zustände des Teilnehmers (pro `Tx-ID`)

```mermaid
stateDiagram-v2
    [*] --> READY
    READY --> PREPARED: PREPARE (WAL+fsync, Lock)
    PREPARED --> COMMITTED: COMMIT
    PREPARED --> ABORTED: ROLLBACK
    PREPARED --> IN_DOUBT: Koordinator unerreichbar
    IN_DOUBT --> COMMITTED: Status = COMMITTED
    IN_DOUBT --> ABORTED: Status = ABORTED / unbekannt
    COMMITTED --> READY: Lock frei, ACK
    ABORTED --> READY: Lock frei, ACK

    note right of IN_DOUBT
        Sperre bleibt aktiv!
        Kein "einfach freigeben".
    end note
```
- `PREPARED` = Ressourcen reserviert, im lokalen WAL geloggt, **noch nicht angewendet**.
- `IN-DOUBT` = Teilnehmer hat PREPARED geloggt, aber noch keine Entscheidung erhalten.

### 3.3 Sync-Level (Anwendungssicht, künftig in der IDL)
| Level | Bedeutung | Protokoll |
|-------|-----------|-----------|
| `NONE` | keine Transaktionsklammer | reiner Aufruf |
| `CONFIRM` | einseitige Bestätigung einer Stufe | 1-Phasen-Variante |
| `2PC` | vollständige atomare Klammer | dieses Protokoll |

---

## 4. Invarianten (Korrektheitskriterien)

Alle gelten global über alle Knoten:

| ID | Name | Aussage |
|----|------|---------|
| **I1** | Uniform Agreement | Es kann **nie** zwei Teilnehmer mit unterschiedlicher Entscheidung geben. |
| **I2** | Validity | Voten alle `COMMIT` und treten keine Fehler auf, ist die Entscheidung `COMMIT`. |
| **I3** | Non-Triviality | Votet mindestens ein Teilnehmer `ABORT`, ist die Entscheidung `ABORT`. |
| **I4** | Stability | Eine einmal getroffene Entscheidung ist **unwiderruflich**. |
| **I5** | Durability | Die Entscheidung überlebt jeden Crash (WAL + fsync vor dem ersten Versand). |
| **I6** | Idempotency | Wiederholte Zustellung derselben Entscheidung an denselben Teilnehmer ist wirkungsgleich. |

**I5 + I6 sind zusammen** das, was das Backout über eine mehrstufige Kette
wasserdicht macht – nicht das bloße „Daten unverändert"-Beobachten.

---

## 5. Protokollablauf (Normalbetrieb)

**Phase 0 – Facharbeit (noch nicht festgeschrieben)**
1. Koordinator startet `Tx-ID`, WAL-Eintrag `INIT`.
2. Fachoperationen werden an Teilnehmer gesendet (Verb `CALL`). Jeder Teilnehmer
   arbeitet in einem **temporären Workspace** (reservieren/sperren, **nicht** anwenden).

**Phase 1 – PREPARE (Abstimmung)**
3. Koordinator schreibt WAL `PREPARING`. Erst **dann** versendet er `PREPARE` an alle.
4. Jeder Teilnehmer: prüft Ausführbarkeit, schreibt lokalen WAL-Eintrag `PREPARED`
   (mit Sperre), antwortet `VOTE_COMMIT` oder `VOTE_ABORT`.

**Phase 2 – Entscheidung und Durchsetzung**
5. Liegen **alle** `VOTE_COMMIT` vor: Koordinator schreibt **`COMMITTED` + fsync**
   (Point of No Return). Andernfalls `ABORTED`.
6. Koordinator versendet die Entscheidung (`COMMIT`/`ROLLBACK`), bis jeder Teilnehmer
   `ACK` bestätigt.
7. Teilnehmer wendet an bzw. verwirft, schreibt lokalen WAL-Status, gibt Sperre frei,
   antwortet `ACK`.
8. Koordinator schreibt `DONE` (erst jetzt darf der WAL-Eintrag nach einer
   Aufbewahrungsfrist verworfen werden; siehe 6.3).

> Eine dritte Bestätigungsrunde („ready to commit") ist **nicht** nötig und würde das
> Zwei-Generäle-Problem nur verschieben (Gray & Lamport 2004).

### 5.1 Ablauf im Normalbetrieb (Sequenzdiagramm)

```mermaid
sequenceDiagram
    autonumber
    participant App as Anwendung
    participant K as Koordinator (Runtime)
    participant P1 as Teilnehmer 1
    participant P2 as Teilnehmer 2

    App->>K: begin(Tx-ID)
    K->>K: WAL: INIT
    K->>P1: CALL Op1 (Phase 0)
    K->>P2: CALL Op2 (Phase 0)
    P1-->>K: OK (reserviert, nicht angewendet)
    P2-->>K: OK (reserviert, nicht angewendet)

    Note over K: Point of No Return folgt in Phase 2
    K->>K: WAL: PREPARING (fsync)
    par PREPARE parallel
        K->>P1: PREPARE
    and
        K->>P2: PREPARE
    end
    P1->>P1: WAL: PREPARED (Lock)
    P2->>P2: WAL: PREPARED (Lock)
    P1-->>K: VOTE_COMMIT
    P2-->>K: VOTE_COMMIT

    K->>K: WAL: COMMITTED (fsync) ◄── unumkehrbar
    par COMMIT parallel
        K->>P1: COMMIT
    and
        K->>P2: COMMIT
    end
    P1-->>K: ACK
    P2-->>K: ACK
    K->>K: WAL: DONE
    K-->>App: commit erfolgreich
```

### 5.2 Beispiel A – Überweisung (2 Teilnehmer)

Zwei Konten, ein atomarer Vorgang: **Soll und Haben müssen gemeinsam gelten.**

```mermaid
sequenceDiagram
    autonumber
    participant K as Koordinator
    participant A as Konto A (Soll)
    participant B as Konto B (Haben)

    K->>A: CALL Debit(100 EUR)
    K->>B: CALL Credit(100 EUR)
    K->>A: PREPARE
    K->>B: PREPARE
    Note right of B: B meldet VOTE_ABORT<br/>(Konto gesperrt)
    B-->>K: VOTE_ABORT
    A-->>K: VOTE_COMMIT
    K->>K: WAL: ABORTED (fsync)
    K->>A: ROLLBACK
    K->>B: ROLLBACK
    A-->>K: ACK (100 EUR bleiben)
    B-->>K: ACK
```

Ergebnis: **Kein Geld verlässt Konto A** – obwohl A bereits bereit war. Genau das
verhindert klassisches REST ohne Transaktionsklammer.

### 5.3 Beispiel B – Bestellung (3 Teilnehmer, gemischte Votes)

Bestellung reserviert **Lager**, erstellt **Rechnung** und **Versandauftrag**.

| Teilnehmer | PREPARE-Ergebnis | Vote |
|-----------|------------------|------|
| `INVENTORY` | Ware reservierbar | COMMIT |
| `BILLING` | Kreditlimit ok | COMMIT |
| `SHIPPING` | keine freie Kapazität | **ABORT** |

Durch die UND-Aggregation entscheidet der Koordinator **ABORT** → alle drei rollen
ihre Reservierungen zurück. Es bleibt **kein** halb angelegter Vorgang stehen.

---

## 6. Recovery (der harte Fall)

### 6.1 Koordinator-Recovery
- **Crash in `PREPARING`** (noch kein `COMMITTED`/`ABORTED` im WAL): Entscheidung steht
  noch nicht fest → **Presumed Abort** (siehe 6.3).
- **Crash nach `COMMITTED`/`ABORTED`, vor vollständigem Versand**: Beim Neustart liest
  der Koordinator die Entscheidung aus dem WAL und **wiederholt sie idempotent**
  (Backoff: 1s, 2s, 5s, 30s …) bis alle `ACK` vorliegen.

### 6.2 Teilnehmer-Recovery (in-doubt)
- Teilnehmer mit WAL-Status `PREPARED`, aber ohne Entscheidung, fragt beim Neustart
  aktiv den Koordinator: `GET /tx/control/status/{txId}`.
- Antwort des Koordinators: `COMMITTED` → anwenden; `ABORTED` → verwerfen;
  **kein Eintrag** → Presumed Abort (6.3).
- **Regel**: Solange keine Entscheidung bekannt ist, bleibt die Sperre aktiv.
  Es gibt keinen „einfach freigeben"-Pfad (das würde I1 brechen).

### 6.3 Presumed Abort (Optimierung, Standardverhalten)
- Findet der Koordinator zu einer angefragten `Tx-ID` **keinen Eintrag** (mehr),
  gilt sie **per Definition als `ABORTED`**.
- Nutzen: abgebrochene Transaktionen müssen **nicht** dauerhaft im WAL verweilen;
  erst `DONE`-Einträge dürfen nach Aufbewahrungsfrist verworfen werden.
- Symmetrisch denkbar: *Presumed Commit* (teurer im Recovery, hier **nicht** gewählt).

### 6.4 Eskalation (Liveness-Lücke, ehrlich benannt)
- Überschreitet eine `Tx-ID` die Retry-/Timeout-Grenze, wechselt sie in
  **`IN-DOUBT / NEEDS_ATTENTION`** und erzeugt einen Alarm.
- Ein Operator (Control Plane) sieht den Fortschritt pro Teilnehmer
  (z. B. `DEPOT=DONE, CASH=PENDING`) und löst im Notfall manuell auf.
- **Das ist kein Bug, sondern die bewusste Konsequenz aus FLP.**

---

## 7. Idempotenz-Regeln

- **Schlüssel**: alle Steuer-Nachrichten sind strikt an die `Tx-ID` gebunden.
- **Koordinator**: dieselbe Entscheidung darf **beliebig oft** gesendet werden.
- **Teilnehmer**: erhält die Entscheidung erneut, obwohl `Tx-ID` bereits
  `COMMITTED`/`ABORTED` → **keine erneute Wirkung**, es wird lediglich derselbe
  `ACK` zurückgegeben.
- **Verlust-Theorie**: Ein verloren gegangenes `ACK` ist dadurch niemals ein Problem –
  der erneute `COMMIT`-Versand ist per Definition unschädlich.

---

## 8. Korrektheitsargumentation

### 8.1 Safety (unbedingt)
**Lemma 1 (Durability):** Vor dem ersten Versand der Entscheidung steht sie gefsynct
im WAL → jeder Neustart liest exakt dieselbe Entscheidung. *(aus 2.4, I5)*

**Lemma 2 (Eindeutigkeit):** Pro `Tx-ID` schreibt der Koordinator genau **einen**
`COMMITTED`- oder `ABORTED`-Eintrag. Alle Folge-Nachrichten werden ausschließlich aus
diesem Eintrag abgeleitet.

**Satz (I1–I4):** Angenommen zwei Teilnehmer `p ≠ q` entscheiden verschieden. Dann
müsste der Koordinator `COMMIT` an `p` und `ROLLBACK` an `q` gesendet haben. Nach
Lemma 2 unmöglich. Widerspruch → I1. I2/I3 folgen direkt aus der Voteregeln in Phase 2;
I4 aus der Einmaligkeit des WAL-Eintrags. ∎

### 8.2 Liveness (nur bedingt – die ehrliche Grenze)
**Satz (Terminierung):** Unter Partialsynchronität (2.3) und der Annahme, dass der
Koordinator **nicht dauerhaft** ausfällt und jeder erreichbare Teilnehmer irgendwann
antwortet, terminiert jede Transaktion.

**Satz (Grenze/FLP):** Fällt der Koordinator dauerhaft nach `COMMITTED` aus und ist
kein Teilnehmer mehr erreichbar, kann **keine** nicht-mehrheitliche Partei die
Entscheidung erfahren → `IN-DOUBT` und Blockade. Nur ein Mehrheitsverfahren
(z. B. Paxos Commit, 2f+1) wäre nicht-blockierend – zu höheren Kosten. ∎

**Konsequenz:** Dieses Design wählt **Safety vor Non-Blocking-Liveness** und macht die
Lücke über WAL, idempotente Retries und Admin-Eskalation (6.4) **beherrschbar statt versteckt**.

---

## 9. Offene Design-Entscheidungen (noch zu klären)

1. **Mehrheitsbasiert oder blockierend?** Aktuell blockierend + Presumed Abort. Reicht das
   für die Ziel-Domäne, oder braucht ein Teil-Use-Case Non-Blocking (Paxos Commit)?
2. **Failure Detector**: Timeout-Politik und wer „tot" erklärt (lokal vs. zentral).
   → **abgeschlossen**, siehe [`timeout-eskalations-policy.md`](./timeout-eskalations-policy.md) (beratender Detektor, keine autoritative Todeserklärung).
3. **WAL-Technologie**: SQLite + fsync, append-only-Logfile, oder Redis mit AOF?
   (Docker-Volume-Bindung für Recovery zwingend.)
   → **abgeschlossen**, siehe [`wal-datenmodell-recovery.md`](./wal-datenmodell-recovery.md) §2 (SQLite, `synchronous=FULL`).
4. **Aufbewahrungsfrist** für `DONE`-Einträge (Presumed-Abort-Fenster).
   → **Regel abgeschlossen** (GC erst nach allen ACKs), siehe [`wal-datenmodell-recovery.md`](./wal-datenmodell-recovery.md) §6; konkreter Fristwert noch offen.
5. **Koordinator-Wahl**: Wo lebt der Koordinator – aufrufende Runtime (fließend) oder
   dedizierter Tx-Manager?
6. **Nested / Multi-Participant-Ketten** (wie deine 4-Knoten-Kette): Ist der Koordinator
   über alle Hops derselbe (flacher 2PC) oder gibt es Unter-Koordinatoren (hierarchisch)?
   → **abgeschlossen: hierarchisch**, siehe [`syncpoint-2pc-hierarchisch.md`](./syncpoint-2pc-hierarchisch.md).

---

## 10. Referenzen

- M. Fischer, N. Lynch, M. Paterson: *Impossibility of Distributed Consensus with One
  Faulty Process* (FLP), 1985.
- J. Gray, L. Lamport: *Consensus on Transaction Commit*, ACM TODS 2006.
- C. Mohan, B. Lindsay, R. Obermarck: *Transaction Management in the R* Distributed
  Database Management System* – Presumed Abort, 1986.
- D. Skeen: *Nonblocking Commit Protocols* (3PC), 1981.

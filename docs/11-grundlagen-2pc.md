# 11. Grundlagen: warum 2PC korrekt ist

Dieses Kapitel ist das **Warum** im Hintergrund. Es sammelt die formalen
Grundlagen des Syncpoints: das Systemmodell, die sechs Invarianten, die
hierarchische Aggregation, die Recovery-Regeln und die eigentliche
Korrektheitsargumentation.

Du brauchst das **nicht**, um einen Aufruf zum Laufen zu bringen – dafür reicht
{doc}`05-schnellstart`. Lies dieses Kapitel, wenn du verstehen willst, *warum*
das Protokoll unter Abstürzen und Verbindungsabbrüchen hält, und wo seine
**bewussten Grenzen** liegen. Die vollständigen Spezifikationen stehen in
`architecture/` (Übersicht in {doc}`18-referenz`).

```{admonition} Kernidee in einem Satz
:class: important
**Atomarer Commit ist ein Konsensproblem** (Gray & Lamport): mehrere Knoten
müssen sich auf *eine* Entscheidung einigen – `COMMIT` oder `ROLLBACK` – selbst
wenn dabei einzelne Knoten ausfallen. 2PC löst das ohne Mehrheitswahl und ist
deshalb **inhärent blockierend**. Wir wählen **Safety vor Non-Blocking-Liveness**
und machen die Lücke beherrschbar statt heimlich.
```

## Das Systemmodell – die Annahmen

Ohne Annahmen ist „korrekt" bedeutungslos. Alle Garantien dieses Kapitels gelten
**nur** unter dem folgenden Modell.

Prozessmodell
: Eine endliche Menge von Knoten, jeder mit einer stabilen Node-ID. Pro
  Transaktion (`Tx-ID`) gibt es genau **einen Koordinator** und **n ≥ 1
  Teilnehmer**. Koordinator und Teilnehmer sind **Rollen** – ein Knoten kann
  beides zugleich sein (genau das passiert bei den inneren Knoten des Baums).

Fehlermodell
: **Crash-Recovery** – ein Knoten kann jederzeit anhalten und neu starten; er
  verliert nur den flüchtigen Speicher, **nicht** sein persistentes WAL.
  **Fail-Stop/Fail-Recover**, **keine byzantinischen Fehler** (keine Lügen, keine
  Bit-Korruption innerhalb der Vertrauensgrenze). Nachrichten dürfen verloren
  gehen, dupliziert werden oder sich verzögern – aber **nicht verfälscht** werden.

Netzwerkmodell
: **Partialsynchronität**: Timeouts werden *irgendwann* akkurat (eventual
  completeness eines Failure Detectors). Ein rein asynchrones Modell genügt
  **nicht** – siehe die FLP-Grenze weiter unten.

Dauerhaftigkeit
: Jeder Zustandsübergang des Commit-Protokolls wird **vor** dem Versand der
  zugehörigen Nachricht in den **WAL geschrieben und gefsynct**. Das ist die
  Voraussetzung für Invariante **I5**.

## Die sechs Invarianten (I1–I6)

Das sind die „Gesetze" des Protokolls. Sie gelten **global über alle Knoten**.

| ID | Name | Aussage |
|----|------|---------|
| **I1** | Uniform Agreement | Es kann **nie** zwei Teilnehmer mit unterschiedlicher Entscheidung geben. |
| **I2** | Validity | Voten alle `COMMIT` und treten keine Fehler auf, ist die Entscheidung `COMMIT`. |
| **I3** | Non-Triviality | Votet mindestens ein Teilnehmer `ABORT`, ist die Entscheidung `ABORT`. |
| **I4** | Stability | Eine einmal getroffene Entscheidung ist **unwiderruflich**. |
| **I5** | Durability | Die Entscheidung überlebt jeden Crash (WAL + fsync **vor** dem ersten Versand). |
| **I6** | Idempotency | Wiederholte Zustellung derselben Entscheidung an denselben Teilnehmer ist wirkungsgleich. |

```{admonition} Warum I5 *und* I6 zusammen zählen
:class: note
Erst die Kombination macht das Backout über eine mehrstufige Kette wasserdicht:
**I5** sorgt dafür, dass die Entscheidung nicht verloren geht, **I6** dafür, dass
ein wiederholtes `COMMIT`/`ROLLBACK` nach einem verlorenen `ACK` nichts doppelt
bewirkt. Kein Schaden durch doppelte Zustellung – deshalb sind Retries gefahrlos.
```

## Zustandsautomaten

Ein Knoten durchläuft pro `Tx-ID` eine feste Zustandsfolge. Jeder persistente
Übergang wird zuerst in den **WAL** geschrieben.

### Koordinator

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

`PREPARING` / `COMMITTED` / `ABORTED` sind **persistente** Zustände (im WAL).
`COMMITTED`/`ABORTED` ist der **Point of No Return**: ab hier steht die
Entscheidung unwiderruflich fest (I4) und wird nur noch durchgesetzt.

### Teilnehmer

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

`PREPARED` heißt: Ressourcen sind **reserviert** und im WAL geloggt, aber noch
**nicht angewendet**. `IN-DOUBT` heißt: der Teilnehmer hat `PREPARED` geloggt,
kennt die Entscheidung aber **noch nicht**. Solange wird **geraten nicht** und
**nichts freigegeben** – die Sperre bleibt aktiv. Ein „einfach freigeben" gäbe es
nicht; es würde I1 brechen.

## Der Ablauf in zwei Phasen

**Phase 0 – Facharbeit:** Der Koordinator startet die `Tx-ID` (WAL: `INIT`) und
schickt die Fachaufrufe. Jeder Teilnehmer arbeitet in einem **temporären
Workspace**: reservieren/sperren, **nicht** anwenden.

**Phase 1 – PREPARE (Abstimmung):** Der Koordinator schreibt WAL `PREPARING` und
versendet *erst dann* `PREPARE`. Jeder Teilnehmer prüft, loggt `PREPARED` (mit
Sperre) und antwortet `VOTE_COMMIT` oder `VOTE_ABORT`.

**Phase 2 – Entscheidung und Durchsetzung:** Liegen **alle** `VOTE_COMMIT` vor,
schreibt der Koordinator `COMMITTED` + fsync (Point of No Return), sonst
`ABORTED`. Danach verteilt er die Entscheidung, bis jeder Teilnehmer mit `ACK`
bestätigt; dann WAL `DONE`.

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

```{admonition} Eine dritte Runde hilft nicht
:class: tip
Ein zusätzlicher „ready to commit"-Schritt (wie bei 3PC) würde das
Zwei-Generäle-Problem nur **verschieben**, nicht lösen (Gray & Lamport). Deshalb
kommt hier bewusst nur die Zwei-Phasen-Form vor.
```

## Hierarchisch: Koordination über den Baum

Bei **flachem** 2PC müsste der Ursprung **alle** Teilnehmer kennen und direkt
erreichen – das verletzt die **Ort-Transparenz**. Deshalb kennt jeder Knoten nur
seinen **nächsten Nachbarn**: nach oben seinen *Parent*, nach unten seine
*Children*. Die Transaktion bildet einen **Baum**; jeder Knoten ist gleichzeitig
**Teilnehmer** (gegenüber dem Parent) und **Koordinator** (gegenüber den
Children):

```mermaid
graph TD
    R["Root / Initiator<br/><i>einziger Entscheider</i>"]
    A["Node A<br/>Coord+Participant"]
    B["Node B<br/>Coord+Participant"]
    L1["Leaf 1<br/>Worker"]
    L2["Leaf 2<br/>Worker"]
    L3["Leaf 3<br/>Worker"]

    R -->|PREPARE ↓ / DECISION ↓| A
    R -->|PREPARE ↓ / DECISION ↓| B
    A -->|PREPARE ↓ / DECISION ↓| L1
    A -->|PREPARE ↓ / DECISION ↓| L2
    B -->|PREPARE ↓ / DECISION ↓| L3

    L1 -.->|VOTE ↑ / ACK ↑| A
    L2 -.->|VOTE ↑ / ACK ↑| A
    L3 -.->|VOTE ↑ / ACK ↑| B
    A -.->|VOTE ↑ / ACK ↑| R
    B -.->|VOTE ↑ / ACK ↑| R

    classDef root fill:#2d5,stroke:#161,color:#000;
    classDef mid fill:#e8e8e8,stroke:#666,color:#000;
    classDef leaf fill:#fff,stroke:#666,color:#000;
    class R root;
    class A,B mid;
    class L1,L2,L3 leaf;
```

Legende: **durchgezogen = abwärts** (`PREPARE`, Entscheidung), **gestrichelt =
aufwärts** (`VOTE`, `ACK`). Nur die **Wurzel** entscheidet; alle anderen geben die
Entscheidung unverändert weiter.

### Die UND-Aggregationsregel

Der Kern der Korrektheit: Ein Knoten `v` votet genau dann `COMMIT`, wenn **alle**
seine Children `COMMIT` voten **und** die lokale Vorbereitung gelingt:

```text
vote(v) = COMMIT  <=>  (fuer alle Children c: vote(c) = COMMIT)  UND  localPrepare(v) = OK
```

Ein einziger `ABORT` tief unten kippt über diese UND-Verknüpfung die **gesamte**
Wurzelentscheidung – alle Knoten rollen uniform zurück.

```mermaid
sequenceDiagram
    autonumber
    participant Root as Root
    participant A as Node A
    participant L1 as Leaf 1
    participant L2 as Leaf 2

    Root->>A: PREPARE
    A->>L1: PREPARE
    A->>L2: PREPARE
    L1-->>A: VOTE_COMMIT
    L2-->>A: VOTE_ABORT (z. B. Kapazität fehlt)
    Note right of A: Aggregation: ABORT<br/>A darf NIE COMMIT voten
    A-->>Root: VOTE_ABORT
    Root->>Root: WAL: ABORTED (fsync)
    Root->>A: ROLLBACK
    A->>L1: ROLLBACK
    A->>L2: ROLLBACK
    L1-->>A: ACK (Reservierung verworfen)
    A-->>Root: ACK
```

### Knoten-Zustände im Baum

Zusätzlich zur Teilnehmer-Rolle führt ein innerer Knoten eine **Koordinator-Rolle
gegenüber seinen Children** (Zustände `C_IDLE → C_PREPARING → C_VOTED →
C_DECIDED → C_ENFORCING → C_DONE`). Die Kopplung ist strikt: **`C_DECIDED` darf
erst eintreten, wenn die eigene Teilnehmer-Rolle `P_VOTED` ist und alle
Children-Votes vorliegen.** Blätter haben keine Children – bei ihnen entfällt die
Koordinator-Maschine; sie sind reine Worker (`P_PREPARED → P_VOTED → P_DONE`).

## Wiederherstellung und Presumed Abort

Recovery ist der Härtefall – hier entscheidet sich, ob die Invarianten halten.

- **Koordinator-Crash vor der Entscheidung** (`PREPARING`, noch kein
  `COMMITTED`/`ABORTED`): Die Entscheidung steht noch nicht fest → **Presumed
  Abort**.
- **Koordinator-Crash nach der Entscheidung**, vor vollständigem Versand: Beim
  Neustart liest er die Entscheidung aus dem WAL und **wiederholt sie idempotent**
  (Backoff: 1s, 2s, 5s, 30s …) bis alle `ACK` da sind.
- **Teilnehmer in-doubt**: Beim Neustart fragt er den Koordinator nach dem Status
  (`GET /tx/control/status/{txId}`). Antwort `COMMITTED` → anwenden, `ABORTED` →
  verwerfen, **kein Eintrag** → Presumed Abort. **Bis dahin bleibt die Sperre.**
  Im Baum reicht der Knoten die Anfrage rekursiv nach oben bis zur Wurzel, wo die
  Entscheidung liegt.

Presumed Abort
: Findet der Koordinator zu einer angefragten `Tx-ID` **keinen Eintrag** (mehr),
  gilt sie **per Definition als `ABORTED`**. Nutzen: abgebrochene Transaktionen
  müssen nicht dauerhaft im WAL verweilen. Die symmetrische Variante *Presumed
  Commit* ist im Recovery teurer und hier **nicht** gewählt.

```{admonition} Aufbewahrungsregel (Safety-kritisch)
:class: warning
Ein `COMMITTED`-Eintrag darf **erst** verworfen werden, wenn **alle** ACKs
vorliegen. Sonst könnte ein später in-doubt-Knoten „unbekannt → abort" hören,
während andere schon committet haben → **I1-Bruch**. Kein blindes Zeitfenster.
```

Eskalation
: Überschreitet eine `Tx-ID` die Timeout-Grenze, wechselt sie in
  `IN-DOUBT / NEEDS_ATTENTION` und erzeugt einen Alarm. Ein Operator sieht den
  Fortschritt pro Teilnehmer und löst notfalls manuell auf. **Das ist kein Bug,
  sondern die bewusste Konsequenz aus FLP** (siehe {doc}`15-betrieb-docker`).

## Warum es korrekt ist (Beweisskizze)

### Safety – unbedingt garantiert

**Lemma 1 (Durability):** Vor dem ersten Versand der Entscheidung steht sie
gefsynct im WAL → jeder Neustart liest exakt dieselbe Entscheidung. *(aus der
Durability-Annahme, I5)*

**Lemma 2 (Eindeutigkeit):** Pro `Tx-ID` schreibt der Koordinator genau **einen**
`COMMITTED`- oder `ABORTED`-Eintrag. Alle Folge-Nachrichten werden ausschließlich
aus diesem Eintrag abgeleitet.

**Satz (I1–I4):** Angenommen zwei Teilnehmer `p ≠ q` entscheiden verschieden.
Dann müsste der Koordinator `COMMIT` an `p` und `ROLLBACK` an `q` gesendet haben.
Nach Lemma 2 unmöglich → Widerspruch, also I1. I2/I3 folgen direkt aus den
Voteregeln der Phase 2; I4 aus der Einmaligkeit des WAL-Eintrags. ∎

### Liveness – nur bedingt (die ehrliche Grenze)

**Satz (Terminierung):** Unter Partialsynchronität und der Annahme, dass der
Koordinator **nicht dauerhaft** ausfällt und jeder erreichbare Teilnehmer
irgendwann antwortet, terminiert jede Transaktion.

**Satz (Grenze / FLP):** In einem asynchronen System mit auch nur *einem*
möglichen Crash ist deterministischer Konsens unmöglich (FLP 1985). Fällt der
Koordinator dauerhaft nach `COMMITTED` aus und ist kein Teilnehmer mehr
erreichbar, kann **keine** nicht-mehrheitliche Partei die Entscheidung erfahren →
`IN-DOUBT` und Blockade. Nur ein Mehrheitsverfahren (z. B. Paxos Commit, `2f+1`)
wäre nicht-blockierend – zu höheren Kosten. ∎

**Konsequenz:** Dieses Design wählt **Safety vor Non-Blocking-Liveness** und macht
die Lücke über WAL, idempotente Retries und Admin-Eskalation **beherrschbar statt
versteckt**.

### Korrektheit über den Baum

**Lemma A (Eindeutiger Entscheider):** Nur die Wurzel schreibt
`COMMITTED`/`ABORTED`.

**Lemma B (Entscheidungs-Invarianz):** Für jeden Nicht-Wurzel-Knoten `v` gilt
`decision(v) = decision(parent(v))` – jeder Knoten leitet die **unveränderte**
Entscheidung seines Parents weiter (Beweis per Induktion über die Baumtiefe). ∎

**Satz (Uniform Agreement, I1):** Angenommen zwei Knoten `p ≠ q` entscheiden
verschieden. Nach Lemma B entscheiden beide wie die Wurzel; nach Lemma A gibt es
nur **eine** Wurzelentscheidung → Widerspruch. Also teilen alle Knoten dieselbe
Entscheidung. ∎

**I2/I3** folgen aus der UND-Aggregation (COMMIT nur bei ausschließlich positiven
Votes über den ganzen Teilbaum), **I4** aus der Einmaligkeit des Wurzel-WAL-
Eintrags, **I5** aus lokalem fsync je Knoten, **I6** aus der Tx-ID-Bindung aller
weitergeleiteten Nachrichten.

## Referenzen

- M. Fischer, N. Lynch, M. Paterson: *Impossibility of Distributed Consensus with
  One Faulty Process* (FLP), 1985.
- J. Gray, L. Lamport: *Consensus on Transaction Commit*, ACM TODS 2006.
- C. Mohan, B. Lindsay, R. Obermarck: *Transaction Management in the R\*
  Distributed Database Management System* – Presumed Abort, 1986.
- D. Skeen: *Nonblocking Commit Protocols* (3PC), 1981.
- E. Moss: *Nested Transactions: An Approach to Reliable Distributed Computing*,
  1981.

Damit ist der Hintergrund abgeschlossen. Zurück zum praktischen Weg geht es mit
{doc}`03-voraussetzungen` – oder direkt zu den Beispielen in {doc}`14-beispiele`.

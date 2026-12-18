# Hierarchischer (nested) 2PC – Koordination über den Baum

> Status: **Festgeschrieben (v1)** – implementiert in `prototype/syncpoint/runtime.py`
> (`children`-Vertrag, UND-Aggregation, rekursive ACK), belegt durch
> `prototype/tests/test_atomicity.py` (Kette A→B→C). Baut auf
> [`syncpoint-2pc-formale-spezifikation.md`](./syncpoint-2pc-formale-spezifikation.md) auf (dort Invarianten I1–I6, Modell §2).
> Zweck: die **Koordinations-Topologie** festlegen – die tragende Architekturentscheidung (§9, Punkt 6).

---

## 1. Warum hierarchisch – und nicht optional

Bei **flachem** 2PC müsste der Ursprung **alle** Blatt-Teilnehmer kennen und direkt erreichen.
Das verletzt das Kernziel: **Location Transparency**. Sobald der Ursprung die ganze
Topologie kennen muss, ist die Transparenz leck.

Daraus folgt zwingend: **jeder Knoten kennt nur seinen nächsten Nachbarn** (seinen
`SYSID`) – nach oben seinen Parent, nach unten seine Children. Genau das tat CICS/DPL,
und genau das ist die 4-Knoten-Kette (OS/2 → HH → ES → DÜ → zurück).

---

## 2. Topologiemodell

- Die Transaktion bildet einen **Baum** mit der Wurzel = Initiator.
- **Jeder Knoten hat zwei logische Rollen gleichzeitig:**
  - **Teilnehmer** gegenüber seinem **Parent** (stimmt ab, gehorcht der Entscheidung).
  - **Koordinator** gegenüber seinen **Children** (fragt ab, verkündet die Entscheidung).
- Zusätzlich kann ein Knoten **lokale Facharbeit** leisten (Worker). Auch die Wurzel und
  innere Knoten können Worker sein.
- Nur die **Wurzel** fällt am Ende die Entscheidung. Alle anderen leiten sie weiter.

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

Legende: **durchgezogen = abwärts** (PREPARE, DECISION), **gestrichelt = aufwärts** (VOTE, ACK).

---

## 3. Zustandsautomat eines Knotens (pro `Tx-ID`)

Ein Knoten führt pro Transaktion **zwei** Zustandsmaschinen.

**Rolle „Teilnehmer" (nach oben, gegenüber dem Parent):**

```mermaid
stateDiagram-v2
    [*] --> P_READY
    P_READY --> P_PREPARED: PREPARE von Parent<br/>(WAL + Lock)
    P_PREPARED --> P_VOTED: alle Children-Votes = COMMIT<br/>UND lokale Vorbereitung OK
    P_PREPARED --> P_INDOUBT: Parent unerreichbar
    P_INDOUBT --> P_RESOLVED: Status-Antwort erhalten
    P_VOTED --> P_DONE: Decision erhalten + ACK
    P_RESOLVED --> P_DONE: anwenden / verwerfen
    P_DONE --> [*]
```

**Rolle „Koordinator" (nach unten, gegenüber den Children):**

```mermaid
stateDiagram-v2
    [*] --> C_IDLE
    C_IDLE --> C_PREPARING: PREPARE an Children
    C_PREPARING --> C_VOTED: alle Children-Votes eingesammelt
    C_VOTED --> C_DECIDED: Decision von Parent
    C_DECIDED --> C_ENFORCING: Decision an Children
    C_ENFORCING --> C_DONE: alle Children-ACK
    C_DONE --> [*]
```

Invariante Kopplung: **`C_DECIDED` darf erst eintreten, wenn `P_VOTED` und alle
Children-Votes vorliegen.** Der Knoten entscheidet nie selbst – er gibt nur weiter.

> Blätter haben keine Children → die Koordinator-Maschine entfällt; sie sind reine
> Worker mit `P_PREPARED → P_VOTED → P_DONE`.

---

## 4. Protokollablauf

### Phase 1a – PREPARE (abwärts)
1. Wurzel will committen → WAL `C_PREPARING`, sendet `PREPARE` an alle Children.
2. Jeder Knoten empfängt `PREPARE` von seinem Parent und **propagiert** `PREPARE`
   an *seine* Children (rekursiv bis zu den Blättern).

### Phase 1b – VOTE (aufwärts, mit Aggregation)
3. Blätter: lokale Arbeit reservieren, WAL `prepared`, Lock setzen → `VOTE_COMMIT`
   oder `VOTE_ABORT` an den Parent.
4. **Aggregationsregel (der Kern der Korrektheit):**
   ```
   vote(v) = COMMIT  ⟺  (∀ child c: vote(c) = COMMIT)  ∧  localPrepare(v) = OK
   ```
   Erst wenn **alle** Children `COMMIT` voten *und* die lokale Vorbereitung gelingt,
   votet `v` selbst `COMMIT`. Andernfalls `ABORT`.
5. Der Vote steigt rekursiv nach oben bis zur Wurzel.

### Phase 2a – DECISION (an der Wurzel, Point of No Return)
6. Wurzel sammelt ihren Gesamt-Vote. Bei `COMMIT`: WAL **`COMMITTED` + fsync**
   (unwiderruflich). Sonst `ABORTED`.

### Phase 2b – ENFORCE (abwärts) und ACK (aufwärts)
7. Wurzel sendet die Entscheidung an ihre Children.
8. Jeder Knoten: **leitet dieselbe Entscheidung** an seine Children weiter, wartet auf
   deren `ACK`, wendet anschließend seine **lokale** Arbeit an (bzw. verwerfen),
   gibt Lock frei, `ACK` nach oben.
9. Erst wenn die Wurzel alle `ACK` hat, wird sie `DONE`.

> Wichtig: Der Knoten entscheidet **nicht**. Er gibt ausschließlich die von oben
> empfangene Entscheidung weiter. Das ist es, was I1 über den ganzen Baum hält.

### 4.1 Die Kaskade im Sequenzdiagramm (3 Ebenen, Happy Path)

```mermaid
sequenceDiagram
    autonumber
    participant Root as Root
    participant A as Node A
    participant L1 as Leaf 1
    participant L2 as Leaf 2

    Note over Root,L2: Phase 1a – PREPARE abwärts
    Root->>A: PREPARE
    A->>L1: PREPARE
    A->>L2: PREPARE

    Note over Root,L2: Phase 1b – VOTE aufwärts (Aggregation)
    L1-->>A: VOTE_COMMIT
    L2-->>A: VOTE_COMMIT
    A-->>Root: VOTE_COMMIT (alle Children OK ∧ lokal OK)

    Note over Root: Phase 2a – Decision (PoNR, WAL+fsync)
    Root->>Root: WAL: COMMITTED
    Root->>A: COMMIT

    Note over Root,L2: Phase 2b – ENFORCE abwärts + ACK aufwärts
    A->>L1: COMMIT
    A->>L2: COMMIT
    L1-->>A: ACK
    L2-->>A: ACK
    A->>A: lokale Arbeit anwenden
    A-->>Root: ACK
```

### 4.2 Fehlerbeispiel – ein Blatt kippt den ganzen Baum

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

**Kernaussage:** Ein einziger `ABORT` tief unten kippt über die UND-Aggregation die
gesamte Wurzelentscheidung. Alle Knoten rollen uniform zurück.

---

## 5. Korrektheitsargumentation über den Baum

**Lemma A (Eindeutiger Entscheider):** Nur die Wurzel schreibt `COMMITTED`/`ABORTED`.
*(aus §4.6)*

**Lemma B (Entscheidungs-Invarianz):** Für jeden Nicht-Wurzel-Knoten `v` gilt
`decision(v) = decision(parent(v))`. Beweis per Induktion über die Baumtiefe: jeder
Knoten leitet die *unveränderte* Entscheidung seines Parents weiter (§4.8). ∎

**Satz (Uniform Agreement, I1):** Angenommen zwei Knoten `p ≠ q` entscheiden
verschieden. Nach Lemma B entscheiden beide wie die Wurzel; nach Lemma A gibt es nur
*eine* Wurzelentscheidung. Widerspruch. → Alle Knoten teilen dieselbe Entscheidung. ∎

**I2/I3** folgen aus der UND-Aggregation: `COMMIT` nur bei ausschließlich positiven
Votes über den ganzen Teilbaum; ein einziger `ABORT` im Baum kippt über die
Aggregation die gesamte Wurzelentscheidung.

**I4** aus der Einmaligkeit des Wurzel-WAL-Eintrags; **I5** aus lokalem fsync je
Knoten; **I6** aus der Tx-ID-Bindung aller weitergeleiteten Nachrichten.

---

## 6. Fehlerfälle und Recovery

### 6.1 Kind beim Prepare unerreichbar
- Ein Parent darf **niemals** `COMMIT` voten, solange der Ausgang eines Childs unbekannt ist.
- Regel: **Unbekanntes Kind = kein Commit.** Der Parent votet `ABORT`.
- Trade-off: Das kann eine eigentlich committbare Transaktion **vorzeitig abbrechen**
  (Liveness-/Verfügbarkeitsverlust). Gegenmaßnahme: großzügige Timeouts + Eskalation
  an die Control Plane, **bevor** endgültig `ABORT` gewählt wird.
- **Sicherheit bleibt gewahrt**: Alle Knoten abbrechen uniform (I1).

### 6.2 Knoten crasht im `P_PREPARED` (in-doubt)
- Beim Neustart liest der Knoten seinen WAL: kein Decision-Eintrag → er fragt seinen
  **Parent** nach dem Status von `Tx-ID`.
- Der Parent reicht die Anfrage **rekursiv nach oben** bis zur Wurzel, wo die
  Entscheidung liegt.
- Die Entscheidung fließt **nach unten** zurück → Knoten wendet an / verwirft.
- Bis dahin bleibt der Lock aktiv (kein „einfach freigeben").

```mermaid
sequenceDiagram
    autonumber
    participant Root as Root
    participant A as Node A
    participant L1 as Leaf 1 (crasht)

    Note over L1: Crash nach PREPARE, Decision unbekannt
    L1->>L1: Neustart, WAL: PREPARED (kein Decision)
    L1->>A: GET status(Tx-ID)
    A->>Root: GET status(Tx-ID) (rekursiv nach oben)
    Root-->>A: COMMITTED (aus Wurzel-WAL)
    A-->>L1: COMMITTED
    Note over L1: anwenden, Lock frei, ACK
```

> Solange keine Antwort vorliegt, hält der Knoten den Lock. Erst der Status von oben
> löst ihn – niemals ein lokaler Timeout.

### 6.3 Knoten crasht als Coordinator (hat Children)
- Der Knoten muss beim Neustart **beide Richtungen** rekonziliieren:
  - **nach oben**: eigenen Participant-Status (6.2),
  - **nach unten**: seine Children sind ihm gegenüber in-doubt → sie fragen ihn,
    er beantwortet aus dem Ergebnis von oben (oder leitet weiter nach oben).

### 6.4 Wurzel crasht
- **Vor `COMMITTED`**: Presumed Abort (kein Entscheidungs-Eintrag → globaler Abort).
- **Nach `COMMITTED`**: Wurzel liest die Entscheidung aus ihrem WAL und treibt die
  ENFORCE-Kaskade erneut (idempotent) bis alle ACKs vorliegen.
- Fällt die Wurzel dauerhaft aus → **Eskalation an die Control Plane** (die bewusste
  Liveness-Lücke, §6.4 der Basis-Spec).

### 6.5 Presumed Abort im Baum
- Findet die **Wurzel** zu einer angefragten `Tx-ID` keinen Eintrag → global `ABORTED`.
- **Aufbewahrungsregel (Safety-kritisch, aus §9 Punkt 4 der Basis-Spec):** Ein
  `COMMITTED`-Eintrag darf **erst** verworfen werden, wenn die Wurzel **alle** ACKs
  erhalten hat. Kein blindes Zeitfenster – sonst könnte ein später in-doubt-Knoten
  „unbekannt → abort" hören, während andere committed haben → I1-Bruch.

---

## 7. Sperren und Laufzeit

- Ein Knoten setzt seinen Lock beim Verarbeiten von `PREPARE` (Phase 1a).
- Lock-Haltedauer = Rest der Prepare-Ausbreitung + Vote-Aufstieg + Wurzelentscheidung
  + Enforce-Abstieg. **Tiefer gelegene Knoten halten länger.**
- Konsequenz: Bäume tief halten Änderungen lang offen. Für breite, flache Bäume ist die
  Haltedauer kürzer. → Topologie-Design ist auch ein Laufzeit-Parameter.

---

## 8. Beispiel: deine 4-Knoten-Kette

Die Kette ist ein **entarteter Baum** (jeder Knoten genau ein Child). Die Wurzel
(`OS/2`) tritt am Ende als **Worker** erneut auf – technisch eine kürzeste Pfadform des
Modells, kein Sonderfall.

```mermaid
graph LR
    R["OS/2<br/>Root (TOR)"] -->|SYSID = HH| HH["HH – MVS/XA<br/>Coord + Participant"]
    HH -->|SYSID = ES| ES["ES – MVS<br/>Coord + Participant"]
    ES -->|SYSID = DU| DU["DÜ – MVS<br/>Coord + Participant"]
    DU -->|SYSID = LOCAL| W["OS/2<br/>Leaf / Worker"]

    classDef root fill:#2d5,stroke:#161,color:#000;
    class R root;
```

- Jeder Hop ist eine reine SYSID-Definition (`PROGRAM → REMOTESYSTEM`), **kein Code**.

**Happy Path:**

```mermaid
sequenceDiagram
    autonumber
    participant OS2 as OS/2 (Root)
    participant HH as HH
    participant ES as ES
    participant DU as DÜ

    Note over OS2,DU: PREPARE abwärts
    OS2->>HH: PREPARE
    HH->>ES: PREPARE
    ES->>DU: PREPARE
    Note over OS2,DU: VOTE aufwärts (aggregiert)
    DU-->>ES: VOTE_COMMIT
    ES-->>HH: VOTE_COMMIT
    HH-->>OS2: VOTE_COMMIT
    Note over OS2: WAL: COMMITTED (PoNR)
    Note over OS2,DU: DECISION abwärts + ACK aufwärts
    OS2->>HH: COMMIT
    HH->>ES: COMMIT
    ES->>DU: COMMIT
    DU-->>ES: ACK
    ES-->>HH: ACK
    HH-->>OS2: ACK
```

**Dein Test damals – „Kappen mitten in der Kommunikation" (vor der Wurzelentscheidung):**

```mermaid
sequenceDiagram
    autonumber
    participant OS2 as OS/2 (Root)
    participant HH as HH
    participant ES as ES
    participant DU as DÜ

    OS2->>HH: PREPARE
    HH->>ES: PREPARE
    ES->>DU: PREPARE
    DU-->>ES: VOTE_COMMIT
    ES-->>HH: VOTE_COMMIT
    HH--xOS2: VOTE_COMMIT (Verbindung gekappt!)
    Note over OS2: Wurzel hat NIE "COMMITTED" geschrieben
    Note over OS2,DU: ⇒ globaler Abort, nichts wird gehärtet
```

Ergebnis: **Kein `COMMITTED` im Wurzel-WAL** → alle Knoten verwerfen ihre
Reservierungen → VSAM bleibt unberührt. Genau das hast du damals gesehen – mit dem
Unterschied, dass hier sichtbar ist, *warum* es unberührt blieb (§6 der Basis-Spec).

---

## 9. Offene Punkte dieses Entwurfs

1. **Vorzeitiger Abort vs. Blockieren** bei unerreichbarem Kind (6.1): Wie aggressiv
   darf ein Parent `ABORT` voten, bevor eskaliert wird? (Timeout-Politik, Punkt 2 der Basis-Spec.)
2. **Topologie-Form**: tief vs. breit – fixiert durch die SYSID-Definitionen, aber wer
   „entdeckt" die Children (statisch deklarativ vs. dynamisch)?
3. **Rekursionslimit der Recovery-Anfrage** (6.2): Depth-Limit + Fallback auf Control Plane?
4. **Subtree-Pruning**: Kann ein Teilbaum ohne lokale Änderung (read-only) aus der
   Phase 2 ausgenommen werden? (Optimierung, analog „read-only-Vote" bei XA.)

### 9.1 Illustrationsbeispiel – Read-only-Pruning

Ein Teilbaum, der nur liest (keine Reservierung), muss in Phase 2 nicht angefasst werden.

```mermaid
sequenceDiagram
    autonumber
    participant Root as Root
    participant A as Node A
    participant R as Subtree R (read-only)
    participant W as Subtree W (schreibt)

    Root->>A: PREPARE
    A->>R: PREPARE
    A->>W: PREPARE
    R-->>A: VOTE_READ_ONLY (kein Lock, nichts zu tun)
    W-->>A: VOTE_COMMIT
    A-->>Root: VOTE_COMMIT
    Root->>A: COMMIT
    Note over A,R: R wird NICHT kontaktiert (Pruning)
    A->>W: COMMIT
    W-->>A: ACK
    A-->>Root: ACK
```

**Nutzen:** kürzere Lock-Zeiten, weniger Nachrichten – **ohne** Änderung an der
Korrektheit (ein Read-only-Knoten kann per Definition keinen Konflikt verursachen).

### 9.2 Illustrationsbeispiel – In-doubt am mittleren Knoten

Ein **innerer** Knoten (nicht Wurzel, nicht Blatt) hängt fest – er muss beide Rollen
auflösen:

```mermaid
sequenceDiagram
    autonumber
    participant Root as Root
    participant A as Node A (in-doubt)
    participant L as Leaf

    Note over A: Crash zwischen PREPARE und Decision
    A->>A: Neustart, WAL: PREPARED
    Note over A,L: Rolle nach oben klären
    A->>Root: GET status(Tx-ID)
    Root-->>A: COMMITTED
    Note over A,L: Rolle nach unten durchsetzen
    A->>L: COMMIT
    L-->>A: ACK
    A-->>Root: ACK
```

**Kernaussage:** Ein innerer Knoten ist gleichzeitig „Fragender nach oben" und
„Antwortender nach unten" – die Recovery muss beide Richtungen konsistent auflösen.

---

## 10. Referenzen

- E. Moss: *Nested Transactions: An Approach to Reliable Distributed Computing*, 1981.
- J. Gray, L. Lamport: *Consensus on Transaction Commit*, ACM TODS 2006.
- Siehe Basis-Spec §10 (FLP, Presumed Abort, 3PC).

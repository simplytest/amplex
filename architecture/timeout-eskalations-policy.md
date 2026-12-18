# Timeout- & Eskalations-Policy

> Status: **Festgeschrieben (v1)** – implementiert in `prototype/syncpoint/runtime.py`
> (Zonen Alpha/Beta, Backoff mit Jitter, `NEEDS_ATTENTION`), belegt durch
> `prototype/tests/test_timeout_policy.py`.
> Schließt die offenen Punkte: Basis-Spec **§9.2** (Failure Detector) und
> WAL-Spec **§9.1** (Eskalationsgrenze).
> Baut auf [`syncpoint-2pc-formale-spezifikation.md`](./syncpoint-2pc-formale-spezifikation.md)
> (Invarianten I1–I6) und [`wal-datenmodell-recovery.md`](./wal-datenmodell-recovery.md) (Retry-Loop) auf.

---

## 1. Das oberste Prinzip

> **Ein Timeout ist niemals eine Entscheidung.**

Ein Timeout heißt ausschließlich: *„Ich weiß es gerade nicht."* Er löst aus:
**Retry**, **Backoff**, **Ambiguity-Resolution** oder **Eskalation** – aber **nie**
unmittelbar `COMMIT` oder `ROLLBACK`. Jede Regel in diesem Dokument dient dazu, dieses
Prinzip im gesamten verteilten System durchzuhalten, denn jeder Verstoß ist ein
potenzieller I1-Bruch.

---

## 2. Der Failure Detector (beratend, nie autoritativ)

- **Modell:** Partialsynchronität – ein Timeout wird *irgendwann* akkurat, aber ein
  ausgebliebener Heartbeat beweist keinen Ausfall.
- **Konsequenz:** Der Detektor liefert nur einen **Verdachtsgrad**, kein Urteil:
  `HEALTHY` → `SUSPECT` → `SUSPECT_HIGH` → `NEEDS_ATTENTION`.
- **Verbot:** Kein Knoten wird je für „tot" erklärt, sodass daraus eine Entscheidung
  abgeleitet wird. „Tot" ist immer nur ein Hinweis für **Retry-Verhalten** und **Alarme**.

```mermaid
stateDiagram-v2
    [*] --> HEALTHY
    HEALTHY --> SUSPECT: 1–2 Retries ohne Antwort
    SUSPECT --> SUSPECT_HIGH: Backoff erschöpft
    SUSPECT_HIGH --> NEEDS_ATTENTION: Eskalationsschwelle erreicht
    SUSPECT --> HEALTHY: Antwort eingetroffen
    SUSPECT_HIGH --> HEALTHY: Antwort eingetroffen
    NEEDS_ATTENTION --> HEALTHY: Antwort eingetroffen
    note right of NEEDS_ATTENTION
        NUR Alarme + Operator-Sicht.
        KEINE automatische Entscheidung.
    end note
```

---

## 3. Zeitklassen

Es gibt nicht „den" Timeout – sondern klar getrennte Zeitbegriffe:

| Klasse | Gilt für | Zweck | Beispielwert |
|--------|----------|-------|--------------|
| **Fach-Timeout** | gesamte Transaktion (Anwendungs-SLA) | Abbruch *vor* Entscheidung, wenn fachlich sinnlos | 30 s |
| **Transport-Timeout** | eine einzelne Nachricht | einzelnes Retry auslösen | 3 s |
| **Prepare-Timeout** | warten auf `VOTE_*` | Vote-Phase begrenzen | 5 s |
| **Decision-Retry-Timeout** | Koordinator → Teilnehmer | Backoff nach Entscheidung | 1→60 s |
| **In-doubt-Warnschwelle** | Teilnehmer in `PREPARED` | Alarm auslösen | 15 min |
| **GC-/Aufbewahrungsfrist** | `DONE`-Einträge | gecacht bis alle ACKs + Frist | 1 h |

**Fach-Timeout ist das einzige, das eine Transaktion *gewollt* beendet** – und auch nur
in Zone Alpha (§4), also *vor* jeder Entscheidung.

---

## 4. Die zwei Zonen (der Kern der Sicherheit)

Die Reaktion auf einen Timeout hängt **nicht** von der verstrichenen Zeit ab, sondern
vom **Zustand** des Knotens:

- **Zone Alpha – freiheitlich:** Noch *keine* Entscheidung, noch *kein* `COMMIT`-Vote
  abgegeben. Hier ist ein Abbruch **immer sicher**: `ABORT` ist der monotone Default
  (ein `ABORT` irgendwo kippt über die UND-Aggregation den ganzen Baum).
- **Zone Beta – gebunden:** Der Knoten hat `COMMIT` gevotet **oder** eine
  `COMMITTED`-Entscheidung erhalten. Hier ist **jede** einseitige Umkehr ein I1-Bruch.
  Es gilt ausschließlich: **retry + eskalieren**.

```mermaid
flowchart TD
    T["Timeout tritt auf"] --> Z{"In welchem Zustand?"}
    Z -- "Phase 0 / PREPARE offen / Root vor Decision" --> A["ZONE ALPHA<br/>ABORT erlaubt<br/>(nach Retries)"]
    Z -- "selbst COMMIT gevotet<br/>oder COMMITTED erhalten" --> B["ZONE BETA<br/>NUR Retry + Eskalation<br/>NIE umkehren"]
    A --> A2["WAL: ABORTED (fsync)<br/>ROLLBACK verteilen"]
    B --> B2["in-doubt / Enforce weiter<br/>Backoff, Alarm"]
```

---

## 5. Reaktion je Phase (verbindliche Tabelle)

| Situation | Zone | Reaktion bei Timeout |
|-----------|------|----------------------|
| Phase 0: Fachaufruf ohne Antwort | Alpha | lokal abbrechen, nichts vorgemerkt |
| PREPARE gesendet, warte auf Children-Votes | Alpha | Retry; nach Ausschöpfen **`VOTE_ABORT`** |
| Root: Votes noch nicht vollständig | Alpha | Retry; Fach-Timeout → `ABORTED` |
| Teilnehmer hat `COMMIT` gevotet, warte auf Decision | **Beta** | **in-doubt**, Status-Abfrage mit Backoff, **nie** abort |
| Teilnehmer hat `COMMITTED` erhalten, Enforce läuft | **Beta** | nur Retry bis `ACK`, **nie** umkehren |
| Root hat `COMMITTED` geschrieben | **Beta** | Enforce-Retry + Alarm, **nie** umkehren |
| Kind beim Prepare dauerhaft unerreichbar (Parent-Sicht) | Alpha | `VOTE_ABORT` (Hierarchie-Spec §6.1) → globaler Abort |

> **Der Unterschied zu naivem REST:** Ein HTTP-Client würde nach Timeout einfach
> „fehlgeschlagen" annehmen und weitermachen. Wir dürfen das **nur in Zone Alpha**.

---

## 6. Backoff-Policy

- **Deterministische Basis:** `1s → 2s → 5s → 10s → 30s → 60s` (Cap).
- **Jitter:** ±20 %, um synchronisierte Retry-Stürme („Thundering Herd") zu vermeiden.
- **Retry-Ziel**:
  - Participant → Parent: `GET /tx/control/status/{txId}`.
  - Coordinator → Children: erneutes Senden der **idempotenten** Decision (I6).
- **Abbruch der Retries:** erst bei Operator-Auflösung (Eskalation), niemals automatisch
  in Zone Beta.

```mermaid
sequenceDiagram
    autonumber
    participant P as Teilnehmer (in-doubt)
    participant K as Koordinator

    Note over P: hat COMMIT gevotet, Decision ausgeblieben
    P->>K: GET status(txId)
    K--xP: (Timeout)
    P->>P: backoff 1s (+jitter)
    P->>K: GET status(txId)
    K--xP: (Timeout)
    P->>P: backoff 2s (+jitter)
    P->>K: GET status(txId)
    K-->>P: COMMITTED
    Note over P: anwenden, Lock frei, ACK
```

---

## 7. Eskalationsleiter

| Stufe | Auslöser | Wirkung |
|-------|----------|---------|
| 1. Retry | erster Timeout | automatisch, unsichtbar |
| 2. Warnung | Backoff erschöpft | Log/Metrik `SUSPECT_HIGH` |
| 3. `NEEDS_ATTENTION` | In-doubt-Warnschwelle erreicht | Eintrag in Control Plane, Alarm |
| 4. Operator | manuell | Sicht auf „wer hat was" (z. B. `CASH=PENDING`) |
| 5. Manuelle Auflösung | Operator-Entscheid | **letzte Instanz**, nur bei totalem Ausfall |

```mermaid
graph LR
    R1["1 Retry"] --> R2["2 Warnung"]
    R2 --> R3["3 NEEDS_ATTENTION<br/>(Alarm)"]
    R3 --> R4["4 Operator-Sicht"]
    R4 --> R5["5 Manuelle Auflösung"]
    classDef auto fill:#e8f5e9,stroke:#2e7d32,color:#000;
    classDef manual fill:#fff3e0,stroke:#e65100,color:#000;
    class R1,R2 auto;
    class R3,R4,R5 manual;
```

**Wichtig:** Die Eskalation ändert **nie** die Entscheidung – sie macht einen
feststehenden Zustand nur **sichtbar** und im Notfall **auflösbar**.

---

## 8. Pacing & Backpressure (Bezug zu „Modes")

Die Zeitklassen gelten pro Nachricht; **Laststeuerung** ist ein eigener Regelkreis
(LU-6.2-„Mode"): pro `SYSID` deklarierbar sind `max_concurrent`, Pacing-Rate und
Warteschlangen-Limit. Ein überschrittenes Limit blockiert **vor** dem Senden (kein
Timeout), es erzeugt auch **keine** neue Fehlerklasse – sauber getrennt von §5.

---

## 9. Konfigurierbarkeit

- **Pro SYSID** (in der Routing-Tabelle): Transport-/Prepare-/Decision-Timeouts,
  `max_concurrent`, Pacing.
- **Pro Operation/System** (in der IDL): `timeout = …` (Contract-Feld), überschreibt
  den SYSID-Default für fachliche Aufrufe.
- **Global:** Backoff-Cap, In-doubt-Warnschwelle, GC-Frist.

---

## 10. Offene Punkte

1. **Fach-Timeout-Semantik:** Darf der Aufrufer einen eigenen SLA-Timeout setzen, der
   `ABORT` in Zone Alpha auslöst – und wie wird das dem Nutzer klar kommuniziert?
2. **Adaptive Timeouts:** feste Werte vs. lernend aus historischer Latenz pro SYSID?
3. **Alarmkanal** für `NEEDS_ATTENTION` (Control-Plane-Push, Log, Mail/n8n?).
4. **Wiederaufnahme nach Operator-Auflösung:** Wie wird eine manuell entschiedene
   Transaktion sauber wieder in den Enforce-Pfad eingespeist?

---

## 11. Referenzen

- Siehe Basis-Spec §10, Hierarchie-Spec §10, WAL-Spec §10, IDL-Spec §9.
- Chandra & Toueg: *Unreliable Failure Detectors for Reliable Distributed Systems*, 1996.

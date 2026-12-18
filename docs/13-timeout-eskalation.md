# 13. Timeout & Eskalation: wenn keiner mehr antwortet

Dieses Kapitel ist die **Zeit** im Hintergrund. Es beantwortet die heikelste
Frage verteilter Systeme: *Was tut man, wenn ein Partner einfach nicht
antwortet?* Die kurze Antwort: **nichts Endgültiges.** Ein Timeout ist immer nur
„ich weiß es gerade nicht" – und löst **Retry**, **Backoff** oder **Eskalation**
aus, **nie** eine einseitige Entscheidung.

Du brauchst das **nicht**, um einen Aufruf zum Laufen zu bringen – dafür reicht
{doc}`05-schnellstart`. Lies dieses Kapitel, wenn du verstehen willst, wie das
System mit langsamen oder stummen Teilnehmern umgeht, ohne die Invarianten
(insbesondere **I1**) zu brechen. Die vollständige Spezifikation steht in
`architecture/` (Übersicht in {doc}`18-referenz`).

```{admonition} Kernidee in einem Satz
:class: important
**Ein Timeout ist niemals eine Entscheidung.** Er heißt ausschließlich „ich weiß
es gerade nicht" und löst **Retry**, **Backoff**, **Ambiguity-Resolution** oder
**Eskalation** aus – aber **nie** unmittelbar `COMMIT` oder `ROLLBACK`. Jeder
Verstoß ist ein potenzieller **I1-Bruch**.
```

## Der Failure Detector: beratend, nie autoritativ

- **Modell:** Partialsynchronität – ein Timeout wird *irgendwann* akkurat, aber
  ein ausgebliebener Heartbeat **beweist keinen** Ausfall.
- **Konsequenz:** Der Detektor liefert nur einen **Verdachtsgrad**, kein Urteil:
  `HEALTHY` → `SUSPECT` → `SUSPECT_HIGH` → `NEEDS_ATTENTION`.
- **Verbot:** Kein Knoten wird je für „tot" erklärt, sodass daraus eine
  Entscheidung abgeleitet wird. „Tot" ist immer nur ein Hinweis für
  **Retry-Verhalten** und **Alarme**.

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

## Es gibt nicht „den" Timeout

Statt eines einzigen Zeitlimits gibt es klar getrennte **Zeitklassen**:

| Klasse | Gilt für | Zweck | Beispielwert |
|--------|----------|-------|--------------|
| **Fach-Timeout** | gesamte Transaktion (Anwendungs-SLA) | Abbruch *vor* Entscheidung, wenn fachlich sinnlos | 30 s |
| **Transport-Timeout** | eine einzelne Nachricht | einzelnes Retry auslösen | 3 s |
| **Prepare-Timeout** | warten auf `VOTE_*` | Vote-Phase begrenzen | 5 s |
| **Decision-Retry-Timeout** | Koordinator → Teilnehmer | Backoff nach Entscheidung | 1→60 s |
| **In-doubt-Warnschwelle** | Teilnehmer in `PREPARED` | Alarm auslösen | 15 min |
| **GC-/Aufbewahrungsfrist** | `DONE`-Einträge | gecacht bis alle ACKs + Frist | 1 h |

Nur das **Fach-Timeout** beendet eine Transaktion *gewollt* – und auch nur in
**Zone Alpha** (siehe unten), also *vor* jeder Entscheidung.

## Die zwei Zonen: der Kern der Sicherheit

Die Reaktion auf einen Timeout hängt **nicht** von der verstrichenen Zeit ab,
sondern vom **Zustand** des Knotens:

- **Zone Alpha – freiheitlich:** Noch *keine* Entscheidung, noch *kein*
  `COMMIT`-Vote abgegeben. Hier ist ein Abbruch **immer sicher**: `ABORT` ist der
  monotone Default (ein `ABORT` irgendwo kippt über die UND-Aggregation den
  ganzen Baum).
- **Zone Beta – gebunden:** Der Knoten hat `COMMIT` gevotet **oder** eine
  `COMMITTED`-Entscheidung erhalten. Hier ist **jede** einseitige Umkehr ein
  I1-Bruch. Es gilt ausschließlich: **Retry + eskalieren**.

```mermaid
flowchart TD
    T["Timeout tritt auf"] --> Z{"In welchem Zustand?"}
    Z -- "Phase 0 / PREPARE offen / Root vor Decision" --> A["ZONE ALPHA<br/>ABORT erlaubt<br/>(nach Retries)"]
    Z -- "selbst COMMIT gevotet<br/>oder COMMITTED erhalten" --> B["ZONE BETA<br/>NUR Retry + Eskalation<br/>NIE umkehren"]
    A --> A2["WAL: ABORTED (fsync)<br/>ROLLBACK verteilen"]
    B --> B2["in-doubt / Enforce weiter<br/>Backoff, Alarm"]
```

## Reaktion je Phase

| Situation | Zone | Reaktion bei Timeout |
|-----------|------|----------------------|
| Phase 0: Fachaufruf ohne Antwort | Alpha | lokal abbrechen, nichts vorgemerkt |
| `PREPARE` gesendet, warte auf Children-Votes | Alpha | Retry; nach Ausschöpfen **`VOTE_ABORT`** |
| Root: Votes noch nicht vollständig | Alpha | Retry; Fach-Timeout → `ABORTED` |
| Teilnehmer hat `COMMIT` gevotet, warte auf Decision | **Beta** | **in-doubt**, Status-Abfrage mit Backoff, **nie** abort |
| Teilnehmer hat `COMMITTED` erhalten, Enforce läuft | **Beta** | nur Retry bis `ACK`, **nie** umkehren |
| Root hat `COMMITTED` geschrieben | **Beta** | Enforce-Retry + Alarm, **nie** umkehren |
| Kind beim Prepare dauerhaft unerreichbar (Parent-Sicht) | Alpha | `VOTE_ABORT` → globaler Abort |

```{admonition} Der Unterschied zu naivem REST
:class: note
Ein HTTP-Client würde nach einem Timeout einfach „fehlgeschlagen" annehmen und
weitermachen. Das dürfen wir **nur in Zone Alpha**. In Zone Beta gibt es kein
„weitermachen" – es gibt nur **retry + eskalieren**.
```

## Backoff-Policy

- **Deterministische Basis:** `1s → 2s → 5s → 10s → 30s → 60s` (Cap).
- **Jitter:** ±20 %, um synchronisierte Retry-Stürme („Thundering Herd") zu
  vermeiden.
- **Retry-Ziel:**
  - Teilnehmer → Parent: `GET /tx/control/status/{txId}`.
  - Koordinator → Children: erneutes Senden der **idempotenten** Decision (I6).
- **Abbruch der Retries:** erst durch Operator-Auflösung (Eskalation), **niemals**
  automatisch in Zone Beta.

```mermaid
sequenceDiagram
    autonumber
    participant P as Teilnehmer (in-doubt)
    participant K as Koordinator

    Note over P: hat COMMIT gevotet, Decision ausgeblieben
    P->>K: GET status(txId)
    K--xP: (Timeout)
    P->>P: Backoff 1s (+Jitter)
    P->>K: GET status(txId)
    K--xP: (Timeout)
    P->>P: Backoff 2s (+Jitter)
    P->>K: GET status(txId)
    K-->>P: COMMITTED
    Note over P: anwenden, Sperre frei, ACK
```

## Die Eskalationsleiter

Wenn Warten nicht mehr hilft, wird der feststehende Zustand **sichtbar** – aber
**nie** umgedeutet:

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

```{admonition} Eskalation ändert nie die Entscheidung
:class: warning
Die Eskalation macht einen **feststehenden** Zustand nur **sichtbar** und im
Notfall **auflösbar**. Sie ist kein Freibrief, eine getroffene Entscheidung doch
noch umzudrehen – das wäre der I1-Bruch, den dieses ganze Kapitel verhindern soll.
```

## Laststeuerung ist etwas anderes

Die Zeitklassen gelten **pro Nachricht**. **Laststeuerung** ist ein eigener
Regelkreis: Pro System (`SYSID`) lassen sich `max_concurrent`, eine Pacing-Rate
und ein Warteschlangen-Limit deklarieren. Ein überschrittenes Limit blockiert
**vor** dem Senden – das erzeugt **keinen** Timeout und **keine** neue
Fehlerklasse.

## Konfigurierbarkeit

- **Pro System** (Routing-Tabelle): Transport-/Prepare-/Decision-Timeouts,
  `max_concurrent`, Pacing.
- **Pro Operation/System** (in der IDL): `timeout = …` überschreibt den
  System-Default für fachliche Aufrufe.
- **Global:** Backoff-Cap, In-doubt-Warnschwelle, GC-Frist.

## Zusammenfassung

- **Timeout ist niemals eine Entscheidung** – nur Retry/Backoff/Eskalation.
- **Zone Alpha** (vor jeder Entscheidung): Abbruch ist sicher.
- **Zone Beta** (`COMMIT` gevotet oder `COMMITTED` erhalten): **nur retry +
  eskalieren**, nie umkehren.
- Der **Failure Detector** ist beratend, nie autoritativ.
- Die **Eskalationsleiter** macht Zustände sichtbar und auflösbar, **ohne** sie zu
  ändern.

Den durabilen Unterbau, auf dem all das aufsetzt, beschreibt {doc}`12-wal-recovery`.

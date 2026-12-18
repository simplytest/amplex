# 4. Glossar

Nachschlagewerk. Spring hierher zurück, wenn dir ein Begriff begegnet.

## Grundbegriffe

Transaktion
: Die Klammer um mehrere Aufrufe. Am Ende wird **einmal** global entschieden:
  `COMMIT` (alles anwenden) oder `ROLLBACK` (alles verwerfen). Trägt eine ID,
  z. B. `tx-1a2b3c4d`.

Programm (Operation)
: *Was* aufgerufen wird – ein logischer Name wie `ReserveStock`. Enthält **keinen**
  Ort. Wird auch als *Modul* bezeichnet, wenn es um das Stück Code geht.

System (SYSID)
: *Wo* Programme laufen – eine „Region" wie `inventory`, die **mehrere** Programme
  hosten kann. Der SYSID ist zugleich die Deployment-Adresse (Container-/DNS-Name).

Modul
: Eine Klasse, die ein oder mehrere Programme implementiert (`@system`/`@operation`).
  Mehrere Module können zu **einem** System gehören.

Aufrufer (Caller / Root)
: Die Anwendung, die Programme aufruft. Sie ist **Wurzel-Koordinator** der
  Transaktion und sendet nur – sie braucht keinen eigenen Server.

Teilnehmer (Participant)
: Ein System, das an einer Transaktion mitwirkt (etwas „staged" und/oder
  abstimmt). Pro **System** gibt es genau **einen** Teilnehmer und **eine** Stimme.

## Ort, Katalog, Draht

Katalog
: Deployment-Definition **Programm → SYSID** (`SYNC_CATALOG`). Aus der IDL
  generiert. Die Ressourcen-Definition des Systems.

Peer
: Ein bekanntes System (SYSID) aus der Sicht des Transports (`SYNC_PEERS`).

Transport-Directory
: Abbildung **SYSID → URL** (`http://<sysid>:<port>`). Die *physische* Auflösung.

Envelope
: Die JSON-Nachricht auf dem Draht, z. B. `{"type":"CALL","tx_id":…,"operation":…,
  "args":{…},"from":…}`. Fachtrennung: `type` = Verb, `args` = Parameter,
  Antwort = `{"result": …}` oder `{"error": …}`.

CALL
: Das Draht-Verb für einen Fachaufruf. Trägt `operation` (Programm) und `args`.

## Transaktion & Protokoll

Syncpoint
: Der Moment, in dem entschieden wird. `tx.syncpoint()` startet `PREPARE`, danach
  `COMMIT` oder `ROLLBACK`.

2PC (Zwei-Phasen-Commit)
: Das Protokoll hinter dem Syncpoint. **Phase 1 `PREPARE`:** jeder Teilnehmer
  prüft und stimmt ab (`COMMIT`/`ABORT`). **Phase 2:** die Entscheidung wird
  durchgesetzt.

PREPARE / COMMIT / ROLLBACK
: Die drei Kontrollschritte: vorbereiten/prüfen · anwenden · verwerfen.

Vote (Stimme)
: Das Ergebnis eines `PREPARE` bei einem Teilnehmer: `COMMIT` oder `ABORT`.
  **UND-Verknüpfung:** nur wenn *alle* `COMMIT` stimmen, wird global committet.

ACK
: Quittung. Ein Teilnehmer bestätigt nach Anwendung, dass er fertig ist. Ein
  Koordinator räumt erst auf, wenn **alle** ACKs da sind.

Staging (Phase 0)
: Facharbeit **vormerken/sperren, aber nicht anwenden**. Die eigentliche Wirkung
  passiert erst beim `COMMIT`. Das ist der Kern der Transaktionssicherheit.

Resource-Adapter
: Die Schnittstelle eines Systems zur Fachwelt, mit `prepare`/`commit`/`rollback`.
  Im Prototyp ist das der `Workspace`.

Workspace
: Durable SQLite-Instanz je System: hält den *festgeschriebenen* Zustand **und**
  den *temporären* (gestageten) Workspace. Ein System, eine Workspace-Instanz.

Festgeschriebener Zustand vs. temporärer Workspace
: Der *festgeschriebene* Zustand ist das, was „wirklich" da ist. Der *temporäre*
  Workspace sammelt gestagete Operationen, bis COMMIT sie anwendet.

## Robustheit

WAL (Write-Ahead-Log)
: Durables Protokoll-Journal (`sqlite`, `synchronous=FULL`). Hält fest, welche
  Entscheidung gefallen ist – übersteht einen Absturz.

In-Doubt
: Zustand „ich habe gevotet, kenne aber die Entscheidung (noch) nicht". Es wird
  **nicht** geraten und **nichts** freigegeben – nur nachgefragt/eskaliert.

Zone Alpha
: „Noch frei": es gibt weder lokalen COMMIT-Vote noch Entscheidung. Ein Abbruch
  ist hier **immer** sicher.

Zone Beta
: „Gebunden": es gibt einen COMMIT-Vote oder eine Entscheidung. Hier wird **nie**
  einseitig umgekehrt – nur wiederholt und eskaliert.

Presumed Abort
: Grundregel der Recovery: **kein WAL-Eintrag = ABORTED**. Wer nichts von der
  Transaktion weiß, darf sie verwerfen.

Eskalation / NEEDS_ATTENTION
: Wenn ein ACK ausbleibt, wird die Transaktion sichtbar markiert (Alarm) – ohne
  die Entscheidung zu ändern.

## Vertrag & Code

Contract (`.txidl`)
: Die Vertragsdatei – **einzige Quelle der Wahrheit** für die Schnittstelle.

Client-Stub
: Vom Generator erzeugte, typisierte Aufruffunktion (`await reserve_stock(t, …)`).
  Kennt **keinen** Ort – nur den Programmnamen.

Server-Skeleton
: Vom Generator erzeugtes Gerüst der Fachklasse (`@system`/`@operation`). Die
  Fachlogik fügst **du** in die Rümpfe ein.

Deployment
: Die aus dem Contract abgeleitete Betriebsdefinition: Katalog, Programme je
  System und Peer-Liste.

## Die sechs Invarianten (Kurzfassung)

I1–I6 (aus der formalen Spezifikation) – die „Gesetze" des Protokolls:

- **I1 Uniform Agreement:** Alle committen oder alle aborten.
- **I2 Validity:** Ein COMMIT war möglich (kein „falsches Ja").
- **I3 Non-Triviality:** Kein Fortschritt durch bloßes Raten.
- **I4 Stability:** Eine einmal getroffene Entscheidung ändert sich nie.
- **I5 Durability:** Eine Entscheidung übersteht Abstürze.
- **I6 Idempotency:** Wiederholte Anwendung ändert nichts doppelt.

Ausführlich – mit Systemmodell, FLP-Grenze, hierarchischer Aggregation und
Korrektheitsargument – in {doc}`11-grundlagen-2pc`.

## Name: „Amplex" und der Repo-Name „dpl_appc"

Der **Produktname Amplex** (lat. *amplecti*, „umarmen") meint die Klammer, die
mehrere Programme über Systeme hinweg zu einer Einheit umfasst (2PC). Der
**Repo-/Arbeitsname** `dpl_appc` erinnert an den historischen Stack „DPL über
APPC". Drei Ebenen – implementiert sind die oberen zwei; die unterste gibt es, aber
als HTTP/JSON, nicht als APPC:

APPC
: *Advanced Program-to-Program Communication* – IBMs Protokoll für
  Programm-zu-Programm-Kommunikation (SNA, **LU 6.2**): zwei Programme bauen eine
  **Conversation** auf und tauschen Daten aus. Die **Transportschicht** –
  historisch der Draht unter DPL. Als Transport in `dpl_appc` **nicht**
  implementiert (unser Transport ist HTTP/JSON). Mehrere APPC-Eigenschaften sind
  jedoch **analog** vorhanden – u. a. Conversation-Bracket (`tx.begin()`),
  Sync-Level-Deklaration (`sync = NONE/CONFIRM/2PC`, system- oder op-genau),
  Mode/Timeout und Syncpoint
  mit In-doubt/Recovery. Welche APPC-Eigenschaften darüber hinaus einen Mehrwert
  hätten, skizziert der Entwurf `architecture/appc-erweiterungen.md`.

DPL
: *Distributed Program Link* – der **Aufruf** eines Programms auf einem
  entfernten System, ohne dessen Ort zu kennen (die mittlere Ebene; siehe oben
  Programme, Ort, Katalog).

2PC
: Die **Klammer** um mehrere Aufrufe (die oberste Ebene; siehe *2PC
  (Zwei-Phasen-Commit)* oben).

Kurz: **APPC ist der Draht, DPL ist der Anruf, 2PC ist die Klammer darum.**

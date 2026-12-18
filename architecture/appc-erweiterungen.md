# APPC-Eigenschaften als Erweiterungen

> Status: **E1 umgesetzt** (Sync-Level je Operation ist in der Runtime
> durchgesetzt); **E2–E4 Entwurf**. Baut auf
> [`syncpoint-2pc-formale-spezifikation.md`](./syncpoint-2pc-formale-spezifikation.md),
> [`syncpoint-2pc-hierarchisch.md`](./syncpoint-2pc-hierarchisch.md) und
> [`idl-stub-vertrag.md`](./idl-stub-vertrag.md) auf.
> Zweck: festhalten, **welche Eigenschaften von APPC (LU 6.2 / CPI-C)** für die
> heutige Kurzschreibweise *„APPC ist der Draht, DPL der Anruf, 2PC die Klammer"*
> einen echten Mehrwert bringen – und welche bewusst außen vor bleiben.

---

## 1. Rahmen

`dpl_appc` implementiert heute die zwei oberen Ebenen des historischen Stacks
(DPL = der Anruf, 2PC = die Klammer). Der Transport ist **HTTP/JSON**
([`HttpTransport`](../prototype/syncpoint/http_transport.py)) – APPC selbst ist
nicht implementiert. Ein Teil der APPC-Ideen steckt aber schon drin, nur anders
benannt:

| APPC-Begriff | Heutiges Analogon | Ort |
|---|---|---|
| Conversation-Bracket (Begin/End Bracket) | `async with tx.begin()` | [`txruntime.py`](../prototype/txruntime.py) |
| Sync-Level *deklarieren* | `sync = NONE/CONFIRM/2PC` | [`idl/inventory.txidl`](../prototype/idl/inventory.txidl) |
| Mode / Timeout | `mode = pseudoconversational`, `timeout = 5s` | IDL |
| Partner-LU / `REMOTESYSTEM` | SYSID + `SYNC_CATALOG` | [`txruntime.py`](../prototype/txruntime.py) |
| Syncpoint + In-doubt / Presumed Abort | `Node.recover()` | [`runtime.py`](../prototype/syncpoint/runtime.py) |
| Halbduplex-Turn | HTTP request/response | per Konstruktion |

**Kernaussage:** Einiges ist vorhanden, aber **nicht wirksam** (E1), anderes fehlt
wirklich (E2–E4). Die folgenden vier Erweiterungen sind nach Nutzen/Reibung
sortiert.

---

## 2. E1 – Sync-Level pro Operation **durchsetzen** (höchster Hebel)

**APPC-Bezug.** CPI-C/LU 6.2 kennt je Conversation einen Sync-Level:
`NONE` (kein Syncpoint), `CONFIRM` (Empfänger bestätigt Verantwortungsübernahme),
`SYNCLEVEL = 2` (volles Zwei-Phasen-Commit). Nur Level 2 nimmt am 2PC teil.

**Zustand vor E1** (inzwischen umgesetzt). Der Wert wurde zwar geparst
([`parser.py`](../prototype/txidl/parser.py), [`ir.py`](../prototype/txidl/ir.py))
und in `inspect`/Portal angezeigt – die Runtime las ihn aber **nie**:
`link`/`_dispatch` registrierte **immer** ein Child (jedes Ziel als
Voll-Teilnehmer), `Node._prepare_subtree` fragte **immer** PREPARE. Die Doku in
[`09-service-programme.md`](../docs/09-service-programme.md)
(„`sync = NONE` lässt das Stagen sein") war damit noch nicht eingelöst.

**Umgesetzt (E1).** Parser/IR, die `SYNC_LEVELS`-Ableitung in
[`deploy.py`](../prototype/txidl/deploy.py) und die Durchsetzung in
[`txruntime.py`](../prototype/txruntime.py) (`link`/`_dispatch`) sowie in
[`services.py`](../prototype/services.py) (CONFIRM-Sofort-Commit) sind aktiv –
belegt durch `prototype/tests/test_txidl.py` und
`prototype/tests/test_business_dx.py`.

**Vorgeschlagenes Modell.**

1. **Sync-Level pro Operation** (nicht nur pro System) – **entschieden (O2)**:
   optionales Suffix `operation GetStock(...) -> Stock sync NONE`; fehlt es, erbt
   die Operation den System-Wert (abwärtskompatibel zur heutigen Deklaration).
2. **Deployment-Ableitung:** `txidl deploy` schreibt zusätzlich
   `SYNC_LEVELS=ReserveStock=2PC,GetStock=NONE,…` analog zu `SYNC_CATALOG`.
3. **Runtime:**
   - `NONE`  → **kein** Child, **kein** PREPARE, **kein** Rollback. Der Aufruf ist
     zustandslos/pur (idempotent, keine Fachwirkung) – fire-and-forget oder lesend.
   - `2PC`   → wie heute: Voll-Teilnehmer.
   - `CONFIRM` → **entschieden (O1)** = Sync-Bar innerhalb der Conversation. Das
     Ziel nimmt durabel Verantwortung und quittiert; es nimmt **nicht** an
     PREPARE/COMMIT teil und wird **nicht** zurückgerollt. Der Aufrufer erhält eine
     gesicherte Zwischenmarke („bis hierher durable", klassische APPC-CONFIRM-Semantik).
     **Caveat:** CONFIRM-Arme sind damit **nicht** atomar mit dem Rest – bei einem
     späteren `ABORT` bleiben sie stehen. Nur einsetzen, wo das fachlich gewollt ist
     (Checkpointing innerhalb einer langen Conversation).

**Berührungspunkte.**
`idl/*.txidl` · `txidl/parser.py` · `txidl/ir.py` · `txidl/deploy.py` ·
`txruntime.py` (`link`/`_dispatch`) · `syncpoint/runtime.py`
(`_prepare_subtree`, `_enforce`) · `services.py` (Staging nur bei Bedarf).

**Testidee.** Contract mit `sync NONE`-Operation; Assertion, dass im WAL der
Wurzel kein Child auftaucht und der Zustand des Ziels unverändert bleibt.

---

## 3. E2 – Identitäts-/Sicherheitskontext

**APPC-Bezug.** `ALLOCATE` trägt eine **User-ID/Passwort** (Conversation-Security);
ein bereits authentifizierter Kontext wird als **Security-Token** an nachgelagerte
Programme weitergereicht. Das *Profil* entscheidet über die Zugriffsrechte.

**Heutiger Zustand.** Jede Nachricht trägt nur `from` = SYSID
([`_dispatch`](../prototype/txruntime.py)). Kein Aufrufer, kein Recht, kein Audit.

**Vorgeschlagenes Modell.**

1. `Transaction` erhält einen **Principal** (`SYNC_PRINCIPAL` oder Parameter);
   jede Fachaustausch-Nachricht trägt ihn mit.
2. Der Service sieht ihn als `ctx.principal`; eine policy-Hook entscheidet
   (Freigabe/Ablehnung) – analog zum APPC-Profil.
3. Propagation über Sprünge hinweg (Kette A→B→C) als Security-Token.

**Berührungspunkte.** `txruntime.py` (`Transaction`, `TxContext`, `_dispatch`) ·
Message-Schema in `syncpoint/` · `services.py` (Autorisierung) · optional
`SYNC_SECRET` für Token-Echtheit.

**Entschieden (O3).** **Signierter Token** – HMAC über ein gemeinsames
`SYNC_SECRET`. Sicherer als das reine „vertrautes Netz"-Modell von APPC/CICS, das
die Identität nur *behauptet*: der Token weist sie auch in nicht vollständig
vertrauenswürdigen Netzen nach und **bindet Kontext** (Principal, Ziel-SYSID als
Audience, optional `tx_id` gegen Replay). Preis: das Secret muss verteilt und
rotiert werden.

---

## 4. E3 – Parallele Conversations (Fan-out)

**APPC-Bezug.** Eine LU 6.2 kann **mehrere Conversations gleichzeitig** führen;
ein Programm spricht parallel mit mehreren Partnern.

**Heutiger Zustand.** `link()` ist sequenziell (`await`), PREPARE läuft in einer
`for`-Schleife ([`_prepare_subtree`](../prototype/syncpoint/runtime.py)). Bei *n*
Systemen summiert sich die Latenz.

**Vorgeschlagenes Modell.** Unabhängige Ziele **nebenläufig** ansprechen
(`asyncio.gather`) – bei gleichem UND-Ergebnis:

- PREPARE/Decision im `_prepare_subtree` und `_enforce` parallelisieren
  (Reihenfolge innerhalb *eines* Systems bleibt gewahrt – ein System = ein Child).
- Clientseitige `link()`-Aufrufe optional parallel, wenn die Fachlogik unabhängig ist.

**Berührungspunkte.** `syncpoint/runtime.py` (`_prepare_subtree`, `_enforce`) ·
`txruntime.py`. Semantisch **orthogonal** zum Protokoll – reiner Latenzgewinn.

**Risiko.** Mehr Nebenläufigkeit ↔ mehr Last → verzahnt mit E4.

---

## 5. E4 – Session-Limits / Flow-Control (Modes)

**APPC-Bezug.** Ein **Mode/Logmode** beschreibt Sitzungsmerkmale: maximale
Sitzungen, **Pacing**, Contention Winner/Loser, Class of Service. Das schützt
einen Partner vor Überlast.

**Heutiger Zustand.** Es gibt Jitter-Retry
([`_send_retry`](../prototype/syncpoint/runtime.py)), aber **keine** Grenze für
gleichzeitige Nachrichten pro Ziel – ein fan-in-Sturm kann ein System fluten.

**Vorgeschlagenes Modell.**

1. **Pro-Ziel-Nebenläufigkeitsgrenze** (Semaphore) **in der Runtime**, um den
   Versandpfad (`_send_retry`) gelegt – **entschieden (O4)**: pro Ziel, nicht pro
   Verbindung (HTTP-Verbindungen sind kurzlebig; sinnvolle Einheit ist „wie viele
   offene Nachrichten an dieses System"). Konfigurierbar über `SYNC_PEER_LIMIT`
   (Default je Ziel).
2. Optional **Class of Service** je SYSID (Priorität) – später.

**Berührungspunkte.** `syncpoint/runtime.py` (`_send_retry`) ·
`txruntime.py` (`_directory`) · Config-Doku
([`16-konfiguration.md`](../docs/16-konfiguration.md)).

---

## 6. Vorgeschlagene Reihenfolge & offene Entscheidungen

**Reihenfolge.** E1 → E3 → E4 → E2. Begründung: E1 ist in sich geschlossen und
macht eine bereits vorhandene Deklaration ehrlich; E3/E4 sind reine Runtime-/Transport-
Themen; E2 ist querschnittlich (Message-Schema + Policy) und profitiert davon, wenn
alle Aufrufpfade vorher stehen.

**Entscheidungen:**

| Nr. | Frage | Stand |
|-----|-------|-------|
| O1 | **CONFIRM-Semantik** (E1) | **entschieden** → Variante (b): Sync-Bar, keine Rollback-Pflicht (Abschnitt 2) |
| O2 | **Sync-Level-Granularität** (E1) | **entschieden** → pro Operation, System-Wert als Default (Abschnitt 2) |
| O3 | **Vertrauensmodell Identität** (E2) | **entschieden** → signierter Token, HMAC über `SYNC_SECRET` (Abschnitt 3) |
| O4 | **Limit-Ort** (E4) | **entschieden** → in der Runtime, pro Ziel (`SYNC_PEER_LIMIT`) (Abschnitt 5) |
| O5 | **Dokumentation** | **erledigt** → FAQ/Glossar/Einführung/Referenz auf „APPC als Transport nicht implementiert, Eigenschaften teils analog vorhanden" umgestellt |

---

## 7. Bewusst außen vor (wäre Überbau)

| APPC-Eigenschaft | Warum nicht (jetzt) |
|---|---|
| Basic- vs. Mapped-Conversations (record-orientiert) | JSON deckt den Datenaustausch ab. |
| ATI (Automatic Transaction Initiation / Trigger) | Eigener Architektur-Eingriff (Queue/Trigger-Modell), nicht „mal eben". |
| Resync-on-Session | HTTP ist zustandslos; abgedeckt durch `Node.recover()`. |
| Halbduplex-Turn-Modell | HTTP ist je Request von Natur aus halbduplex. |

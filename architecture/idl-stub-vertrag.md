# IDL & Stub-Vertrag (`txidl`)

> Status: **Festgeschrieben (v1)** – implementiert in `prototype/txidl/` (Parser, IR,
> Codegen, Deployment), belegt durch `prototype/tests/test_txidl.py`.
> Baut auf [`syncpoint-2pc-formale-spezifikation.md`](./syncpoint-2pc-formale-spezifikation.md),
> [`syncpoint-2pc-hierarchisch.md`](./syncpoint-2pc-hierarchisch.md) und
> [`wal-datenmodell-recovery.md`](./wal-datenmodell-recovery.md) auf.
> Zweck: den **Contract-First-Vertrag** zwischen Anwendung, generiertem Stub und Runtime festlegen.

---

## 1. Zweck und Designziele

Die IDL (`txidl`) ist die **einzige Quelle der Wahrheit** für die Schnittstelle. Aus ihr
generiert ein CLI-Tool je Zielsprache (a) den **Client-Stub** und (b) das
**Server-Skeleton**. Ziele:

| Nr. | Ziel | Konsequenz |
|-----|------|------------|
| Z1 | **Location Transparency** | Kein Stub enthält URLs, Ports oder SYSIDs – nur den logischen **Programmnamen**; ein Katalog löst Programm → SYSID auf. |
| Z2 | **Typisierter Conversation-State** | `state` ist ein Vertragstyp, nicht eine freie Blob-„COMMAREA". |
| Z3 | **Transaktionslevel im Vertrag** | `sync = 2PC` bindet die Operation an die Runtime: der Code *staged* nur, die Runtime treibt `PREPARE`/`COMMIT`/`ROLLBACK` gegen den **Resource-Adapter** des Systems (kein handgeschriebener `OnRollback`-Hook, vgl. `prototype/services.py`). |
| Z4 | **Sprachneutral** | Ein Generator, viele Bindings (TS, Python, C#, Go, Java …). |
| Z5 | **Compile-Time-Sicherheit** | Falsche Verwendung scheitert beim Bauen, nicht zur Laufzeit. |

---

## 2. Generierungs-Pipeline

```mermaid
flowchart LR
    A[".txidl<br/>Contract"] --> B["Parser"]
    B --> C["IR<br/>(sprachneutral)"]
    C --> D1["Generator: TypeScript"]
    C --> D2["Generator: C#"]
    C --> D3["Generator: Python"]
    D1 --> E1["client.gen.ts<br/>+ types.gen.ts"]
    D2 --> E2["ServerSkeleton.gen.cs<br/>+ hooks"]
    D3 --> E3["client.gen.py"]
    E1 --> R["Runtime-SDK<br/>(conv.link / syncpoint / rollback)"]
    E2 --> R
    E3 --> R
```

**Wichtig:** Stub und Skeleton enthalten **keine** Netzwerk-Details. Sie rufen
ausschließlich das **lokale Runtime-SDK** (Unix-Socket / Named Pipe / localhost).

---

## 3. Grammatik (EBNF)

```ebnf
contract   = system+ ;
system     = "system" IDENT "{" sys_body "}" ;
sys_body   = ( sync_decl | mode_decl | timeout_decl | type_decl | operation )* ;

sync_decl    = "sync" "=" ( "NONE" | "CONFIRM" | "2PC" ) ;
mode_decl    = "mode" "=" ( "call" | "pseudoconversational" ) ;
timeout_decl = "timeout" "=" DURATION ;

type_decl    = ( "message" | "state" ) IDENT "{" field* "}" ;
field        = TYPE IDENT ;

operation    = "operation" IDENT "(" params? ")" "->" results
               ( "sync" sync_value | "compensate" IDENT )* ;
results      = TYPE | "(" (TYPE ("," TYPE)*)? ")" ;
sync_value   = "NONE" | "CONFIRM" | "2PC" ;
params       = param ("," param)* ;
param        = TYPE IDENT ;

TYPE   = "string" | "int" | "decimal" | "bool" | "bytes" | "timestamp"
       | "list<" TYPE ">" | "ref<" IDENT ">" ;
IDENT  = letter (letter | digit | "_")* ;
DURATION = digits ("ms" | "s" | "m") ;
```

> `sync` ist ein **optionaler** op-genauer Sync-Level (siehe
> [`appc-erweiterungen.md`](./appc-erweiterungen.md) §2): fehlt er, erbt die
> Operation den System-Wert (`sync_decl`). `2PC` macht das Ziel zum
> Voll-Teilnehmer, `CONFIRM` zu einer Sync-Bar (durabel, kein Rückroll), `NONE`
> zu einem reinen Lese-/Nebenwirkungsaufruf ohne Syncpoint.
> `compensate` ist optional und nur für `sync = NONE|CONFIRM` relevant – bei
> `2PC` übernimmt die Runtime das Backout, es gibt nichts zu kompensieren (§7).

---

## 4. Beispiel-Contract (Bestellung, 3 Systeme)

```txidl
// inventory.txidl
system INVENTORY {
  sync = 2PC
  mode = pseudoconversational
  timeout = 5s

  state StockReservation {
    string orderId
    string sku
    int quantity
    string reservationId
  }
  message Movement { string movementId, string sku, int quantity, string type }

  // Ein System hostet mehrere Programme/Module:
  operation ReserveStock(string orderId, string sku, int qty)
      -> StockReservation
  operation RecordMovement(string orderId, string sku, int qty) -> Movement
}

// billing.txidl
system BILLING {
  sync = 2PC
  timeout = 5s

  message Invoice { string invoiceId, decimal amount, string status }
  operation CreateInvoice(string orderId, decimal amount) -> Invoice
}

// shipping.txidl
system SHIPPING {
  sync = 2PC
  timeout = 5s

  message Shipment { string shipmentId, string carrier, string status }
  operation CreateShipment(string orderId) -> Shipment
}
```

Diese drei Contracts beschreiben die **Blätter** eines Baums (siehe Hierarchie-Spec §2).
Der Aufrufer komponiert sie zu einer Transaktion – **ohne** die Topologie zu kennen.

Ein `system` ist eine **Region**, die **mehrere Programme/Module** hosten kann
(`INVENTORY` → `ReserveStock` + `RecordMovement`). Der Code nennt nur den
**Programmnamen**; welches System ihn ausführt, steht in der Deployment-Definition
(**Katalog**, §5.4) – die dreistufige Kette „Transaktion → Programm → System" wie bei CICS.

---

## 5. Was der Generator erzeugt

### 5.1 Client-Stub (TypeScript, Auszug)

```ts
// AUTO-GENERATED – nicht editieren. Quelle: inventory.txidl
import { conv } from "@dpl/runtime-sdk";

export type StockReservation = {
  orderId: string; sku: string; quantity: number; reservationId: string;
};

// Kein Host, kein Port, kein SYSID – nur der logische Programmname.
export async function reserveStock(
  tx: conv.Transaction,
  orderId: string, sku: string, qty: number
): Promise<StockReservation> {
  return tx.link<StockReservation>("ReserveStock",
    { orderId, sku, qty });          // Katalog löst Programm -> SYSID auf
}
```

**Beobachtung:** Der Stub kennt weder HTTP noch Ort noch SYSID – er nennt nur den
*logischen Programmnamen*; die Auflösung Programm → SYSID macht der Katalog (Z1).

### 5.2 Server-Skeleton (C#, Auszug)

```csharp
// AUTO-GENERATED – nicht editieren. Quelle: inventory.txidl
public interface IInventory : ITxParticipant   // Marker: von der Runtime treibbar
{
    Task<StockReservation> ReserveStock(string orderId, string sku, int qty);
    // KEINE transaktionalen Hooks: PREPARE/COMMIT/ROLLBACK treibt die Runtime
    // gegen den Resource-Adapter des Systems (vgl. Workspace in prototype/services.py).
}
```

**Beobachtung:** Bei `sync = 2PC` implementiert der Entwickler **nur** die Fachoperation –
und diese *staged* lediglich (reservieren/sperren, **nicht** anwenden; Basis-Spec §5, Phase 0).
Backout und Anwendung steuert allein die Runtime über den **Resource-Adapter** des Systems.
Explizite `OnRollback`-Hooks entfallen: Der frühere, fehleranfällige Callback-Ansatz wurde im
Prototyp durch den durabilen `Workspace` ersetzt (siehe `prototype/services.py`).

### 5.3 Aufrufer-Komposition (eine Transaktion über drei Systeme)

```ts
const tx = await conv.begin();
try {
  const res  = await inventory.reserveStock(tx, orderId, sku, qty);
  const inv  = await billing.createInvoice(tx, orderId, total);
  const ship = await shipping.createShipment(tx, orderId);
  await tx.syncpoint();          // PREPARE → COMMIT über alle drei (Runtime)
} catch (e) {
  await tx.rollback();
}
```

Der Anwendungscode sieht **keinen** Unterschied zwischen lokal und remote.

### 5.4 Katalog (Resource-Definition)

Die Ort-Auflösung gehört **nicht** in den Code, sondern in die Deployment-Definition –
analog zu CICS' Programm-Definition mit `REMOTESYSTEM = SYSID`:

```text
Programm        -> System (SYSID)
ReserveStock    -> inventory
RecordMovement  -> inventory      # zwei Programme, EIN System
CreateInvoice   -> billing
CreateShipment  -> shipping
```

Der Katalog ist die „CSD" des Prototyps (`SYNC_CATALOG`, Deployment-Definition).
Dieselbe Anwendung läuft unverändert lokal oder verteilt – nur der Katalog
unterscheidet sich. **Zwei Auflösungsebenen bleiben getrennt:**

| Ebene | Was | Wo |
|-------|-----|----|
| logisch | Programm → SYSID | Katalog (Resource-Definition) |
| physisch | SYSID → Route/URL | Transport-Directory |

---

## 6. IDL → Wire-Envelope (Mapping)

Der Stub verpackt Aufrufe/Kontrollnachrichten in den Envelope (Basis-Spec §5):

| IDL-Element | Wire-Feld |
|-------------|-----------|
| `system NAME` | `X-Target-Sysid: NAME` (aus dem Katalog, nicht aus dem Stub) |
| `operation Op(...)` | Verb `CALL`, Body = serialisierte Params |
| `sync = 2PC` | `X-Sync-Level: 2PC` |
| Pseudoconversational-State | `X-Conv-State` (bzw. `X-Conv-Id` bei Redis-Haltung) |
| `tx.syncpoint()` | Steuerverb `PREPARE`, dann `COMMIT`/`ROLLBACK` |
| `timeout = 5s` | `X-Timeout-Ms: 5000` |

```mermaid
sequenceDiagram
    autonumber
    participant App as Anwendung
    participant Stub as Generierter Stub
    participant RT as Runtime-SDK
    participant Net as Transport (lokal/remote)

    App->>Stub: inventory.reserveStock(tx, ...)
    Stub->>Stub: Params serialisieren (typisiert)
    Stub->>RT: link(Op, body, txCtx)
    RT->>RT: Katalog: Op -> SYSID
    RT->>Net: Envelope + Body
    Net-->>RT: Response
    RT-->>Stub: typisiertes Ergebnis
    Stub-->>App: StockReservation
```

---

## 7. Bezug zum Undo-Format (offener Punkt aus WAL-Spec §9.2)

- **`sync = 2PC`:** Kein `compensate` nötig – die Runtime stagt die Facharbeit und
  verwirft sie bei Bedarf über den **Resource-Adapter** des Systems
  (`prototype/services.py`: `prepare`/`commit`/`rollback`). Kein generisches Undo-JSON,
  keine handgeschriebene Kompensation.
- **`sync = NONE|CONFIRM`:** Wenn echte Kompensation gewünscht ist, deklariert der
  Contract optional `compensate CompensateOp`, und der Generator erzeugt einen
  **typisierten** Kompensations-Aufruf statt generischem JSON-Patch. Damit ist das
  Undo-Format **nicht mehr generisch, sondern vertraglich** – sauberer und prüfbar.

---

## 8. Offene Punkte

1. **Versions-/Kompatibilitätsregeln**: Wie werden Contract-Änderungen erkannt
   (Hash im Stub, wie bei Skript-Metadaten)? Backward/Forward-Compat?
2. **Generischer vs. domänenspezifischer Undo** (§7): Wann reicht JSON-Patch?
3. **Sprach-Priorität**: Welche Bindings zuerst (naheliegend: TS für Electron,
   Python für FastAPI, C# für den Test-Ballast)?
4. **Pseudoconversational-State-Ort**: Token im Envelope (zusammen mit dem Aufruf) vs.
   serverseitig in Redis (Separater Store, WAL-Spec §2)?
5. **Codegen-Zielsprachen-Set**: Bleibt es bei einem Generator, oder je Sprache ein
   Template-Repo?

---

## 9. Referenzen

- Siehe Basis-Spec §10, Hierarchie-Spec §10, WAL-Spec §10.
- Vergleich: gRPC/Protobuf (Contract-First), aber ohne Sync-Level; die Orts-Auflösung
  (Programm → SYSID) steckt im Katalog statt im Aufruf.

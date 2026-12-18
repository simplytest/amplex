# 6. Den Contract schreiben (`.txidl`)

Der Contract ist die **einzige Quelle der Wahrheit**. Alles andere — Stubs,
Katalog, Peer-Liste — wird daraus **generiert**. Wenn der Contract stimmt, stimmt
der Rest. Dieses Kapitel zeigt, wie du ihn schreibst.

## Was ein Contract beschreibt

Ein `system`-Block beschreibt **eine Region** und alles, was sie kann:

```txidl
system SHIPPING {
  sync = 2PC
  timeout = 5s

  message Shipment { string shipmentId, string carrier, string status }
  operation CreateShipment(string orderId) -> Shipment
}
```

| Zeile | Bedeutung |
|-------|-----------|
| `system SHIPPING { … }` | eine Region namens `SHIPPING` |
| `sync = 2PC` | transaktional (Alternativen: `NONE`, `CONFIRM`) |
| `timeout = 5s` | Zeitbudget je Aufruf (optional) |
| `message Shipment { … }` | ein Vertragstyp (Nutzdaten) |
| `operation CreateShipment(…) -> Shipment` | ein Programm, das man aufrufen kann |

## Die Bausteine im Einzelnen

### `system` – die Region

Ein `system` ist **nicht** ein Programm, sondern ein **Container** für mehrere
Programme (eine Region, die beliebig viele Programme hostet). Der `SYSID` ist
sein Name in Kleinschreibung: `INVENTORY` → `inventory`.

```{admonition} Ein System = ein Teilnehmer, ein Vote
:class: important
Ein System hostet beliebig viele Programme, stimmt bei einem Syncpoint aber nur
**einmal** ab. Deshalb ist die Gruppierung über `system` wichtig: Sie legt fest,
was gemeinsam abstimmt.
```

### `sync` – die Betriebsart

```txidl
sync = NONE        // read-only / Nachricht: ein Aufruf, eine Antwort
sync = CONFIRM     // wie NONE, aber mit Bestätigung
sync = 2PC         // transaktional: PREPARE/COMMIT/ROLLBACK
```

- **`NONE`** – kein Syncpoint, keine Änderung, nur Lesen/Antworten.
- **`CONFIRM`** – durabel quittieren, aber **nicht** zurückrollen (Sync-Bar).
- **`2PC`** – die Operation *staged* nur; `syncpoint()` wendet sie an.

`sync` steht auf **System**-Ebene und ist der Default für alle seine Programme.
Einzelne Operationen können ihn mit dem Suffix `sync …` **überschreiben**
(siehe unten). Der *wirksame* Level landet als `SYNC_LEVELS` im Deployment.

Siehe auch {doc}`02-einfuehrung` („Zwei Betriebsarten") und das Beispiel in
{doc}`14-beispiele`.

### `mode` – der Aufrufstil (optional)

```txidl
mode = call
mode = pseudoconversational
```

`call` ist der Normalfall (ein Aufruf, eine Antwort in einem Zug).
`pseudoconversational` hält den **Gesprächszustand** über mehrere Aufrufe
(`state`). Für den Einstieg reicht `call` bzw. ganz weglassen.

### `timeout` – das Zeitbudget (optional)

```txidl
timeout = 5s
```

Erlaubt sind `ms`, `s`, `m` (`500ms`, `5s`, `2m`). Der Wert landet als
`X-Timeout-Ms` im Envelope (siehe {doc}`18-referenz`).

### `message` und `state` – die Typen

```txidl
message Invoice  { string invoiceId, decimal amount, string status }
state   StockReservation { string orderId, string sku, int quantity }
```

- **`message`** – reine Nutzdaten (Aufruf-Argument oder Ergebnis).
- **`state`** – typisierter **Gesprächszustand** zwischen mehreren Aufrufen
  (statt einer ungetypten Parameterübergabe).

Felder dürfen mit **Komma** `,` **oder** mit **Zeilenumbruch** getrennt werden –
beide Schreibweisen sind erlaubt:

```txidl
message Movement {
  string movementId
  string sku
  int quantity
  string type
}
```

### `operation` – das Programm

```txidl
operation ReserveStock(string orderId, string sku, int qty) -> StockReservation
```

- Die **Parameter** stehen in Klammern (`Typ Name`, mit Komma getrennt).
- Nach `->` steht das **Ergebnis**: ein Typ **oder** eine eingeklammerte Liste
  `(A, B)`.
- Ohne Ergebnis: `operation Ping() -> ()`.

Nach dem Namen **muss** ein Programmname (PascalCase empfohlen) stehen; dieser
Name ist der **Wire-Name** und der Schlüssel im Katalog.

Nach dem Ergebnis dürfen **optionale Suffixe** stehen – in beliebiger
Reihenfolge:

```txidl
operation ReadStock(string sku) -> StockView sync NONE
operation Buchen(string orderId) -> Invoice compensate Storno
operation Senden(string id) -> Receipt sync CONFIRM compensate Zuruecknehmen
```

- `sync NONE | CONFIRM | 2PC` – überschreibt den System-Level für **dieses**
  Programm (Default: der Wert aus dem `system`-Block).
- `compensate <Name>` – der Kompensations-Aufruf bei `NONE`/`CONFIRM`
  (siehe unten).

### Die Datentypen

| IDL-Typ | Python-Annotation | Hinweis |
|---------|-------------------|---------|
| `string` | `str` | |
| `int` | `int` | |
| `decimal` | `float` | |
| `bool` | `bool` | |
| `bytes` | `bytes` | |
| `timestamp` | `str` | ISO-Zeitstempel als String |
| `list<T>` | `list[T]` | Liste von `T` |
| `ref<Name>` | `Name` | Verweis auf einen Vertragstyp |

Beispiel mit Liste:

```txidl
message Bestellzeilen { list<string> skus, int anzahl }
```

### `compensate` – echte Kompensation (nur `NONE`/`CONFIRM`)

```txidl
system RECHNUNG {
  sync = CONFIRM
  operation Buchen(string orderId) -> Invoice compensate Storno
  operation Storno(string orderId) -> ()
}
```

Bei `2PC` ist `compensate` **nicht** nötig: Dort übernimmt die Runtime das
Backout über den Resource-Adapter des Systems (siehe {doc}`09-service-programme`).

## Kommentare

```txidl
// Zeilenkommentar (zwei Schrägstriche)
# auch mit Raute
```

## Regeln und Konventionen

- Eine Datei kann **mehrere** `system`-Blöcke enthalten.
- **Ein Programmname darf nur in genau einem System** vorkommen. Sonst ist er
  nicht eindeutig auflösbar – `deploy` bricht mit einem klaren Fehler ab.
- Bezeichner: Buchstabe, dann Buchstaben/Ziffern/`_`.
- Konvention: Systemname **GROSS**, Programmname **PascalCase**, Parameternamen
  **camelCase** (werden automatisch zu `snake_case` gebunden, siehe
  {doc}`07-generieren`).

## Ein vollständiges Beispiel: der Bestell-Contract

Die drei Contracts des Projekts liegen in `prototype/idl/`. Hier `inventory` –
ein System mit **drei** Programmen, eines davon op-genau `sync NONE`:

```txidl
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
  message StockView { string sku, int available }

  operation ReserveStock(string orderId, string sku, int qty) -> StockReservation
  operation RecordMovement(string orderId, string sku, int qty) -> Movement
  operation ReadStock(string sku) -> StockView sync NONE
}
```

## Prüfen und generieren

Nach jeder Änderung:

```bash
cd prototype
python3 -m txidl check idl/*.txidl        # Syntax
python3 -m txidl gen  --kind client --package --out gen idl/*.txidl
python3 -m txidl deploy --format env --out gen idl/*.txidl
```

```{admonition} Häufige Contract-Fehler
:class: warning
- **Semikolon statt nichts:** Es gibt **kein** `;`. Deklarationen enden mit
  Zeilenumbruch.
- **`->` vergessen:** Jede `operation` braucht `-> Ergebnis` (ggf. `-> ()`).
- **Programmname doppelt:** in zwei Systemen → `deploy` schlägt fehl.
- **Typ unbekannt:** Nur die Typen aus der Tabelle sind erlaubt; benannte Typen
  müssen als `message`/`state` deklariert sein.
```

Weiter: {doc}`07-generieren` – was `gen` und `deploy` genau erzeugen.

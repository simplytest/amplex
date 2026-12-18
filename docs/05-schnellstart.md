# 5. Schnellstart – von null zum ersten Aufruf

Dieses Kapitel ist für den **allerersten** Kontakt. Wir tun so, als hättest du
noch nie etwas mit dem Projekt gemacht. Am Ende hast du (a) den Katalog erzeugt
und (b) einen echten Programmaufruf über ein anderes System gesehen.

Wir gehen **Schritt für Schritt** vor – jeder Befehl ist zum Kopieren.

```{admonition} Das Ziel in einem Bild
:class: tip
Eine **Anwendung** ruft ein **Programm** auf, das auf einem **anderen System**
liegt. Die Anwendung kennt nur den Programmnamen – *wo* es läuft, sagt der
**Katalog**. Danach optional: ein Syncpoint (`PREPARE` → `COMMIT`).
```

## Vorher: merken, wo wir sind

Alles spielt sich im Verzeichnis `prototype/` ab. Öffne ein Terminal im
Repo-Wurzelverzeichnis (`dpl_appc/`) und wechsle hinein:

```bash
cd prototype
pwd          # .../dpl_appc/prototype
python3 --version    # Python 3.13.x
```

```{admonition} Es gibt nichts zu installieren
:class: note
Der Prototyp ist **stdlib-only**. Kein `pip install`, kein `requirements.txt`
für den Prototyp. Nur diese Doku braucht Sphinx (siehe
{doc}`03-voraussetzungen`).
```

## Schritt 1 – Die Contracts anschauen

Die **einzige Quelle der Wahrheit** sind die `.txidl`-Dateien. Schau dir die
kleinste an:

```bash
cat idl/shipping.txidl
```

```txidl
// shipping.txidl – Beispiel-Contract (§4 des IDL-Vertrags).
system SHIPPING {
  sync = 2PC
  timeout = 5s

  message Shipment { string shipmentId, string carrier, string status }
  operation CreateShipment(string orderId) -> Shipment
}
```

In Worten: Es gibt ein System `SHIPPING`, das **ein** Programm `CreateShipment`
hostet. Der Aufruf bekommt einen `orderId` und liefert ein `Shipment` zurück.
`sync = 2PC` heißt: der Aufruf ist transaktional.

## Schritt 2 – Contracts prüfen (`check`)

Bevor irgendetwas generiert wird, prüfen wir die Syntax:

```bash
python3 -m txidl check idl/*.txidl
```

Erwartete Ausgabe:

```text
idl/billing.txidl: OK – BILLING(1 Programme)
idl/inventory.txidl: OK – INVENTORY(3 Programme)
idl/shipping.txidl: OK – SHIPPING(1 Programme)
```

`check` parst nur. Es schreibt nichts. Bei einem Tippfehler bekommst du eine
Zeile + Spalte und einen Exit-Code ≠ 0.

## Schritt 3 – Client-Stubs generieren (`gen`)

Die Aufrufer-Seite schreiben wir **nicht von Hand**. Wir lassen sie generieren:

```bash
python3 -m txidl gen --kind client --package --out gen idl/*.txidl
```

Erwartete Ausgabe:

```text
geschrieben: gen/billing_client.py
geschrieben: gen/inventory_client.py
geschrieben: gen/shipping_client.py
```

Ergebnis: In `gen/` liegen typisierte Aufruf-Funktionen. Ein Blick hinein:

```bash
cat gen/inventory_client.py
```

```python
class StockReservation(TypedDict):
    orderId: str
    sku: str
    quantity: int
    reservationId: str


async def reserve_stock(t: Transaction, order_id: str, sku: str, qty: int) -> StockReservation:
    """INVENTORY.ReserveStock: Aufruf über den Katalog (Programm -> System)."""
    return await t.link("ReserveStock", order_id=order_id, sku=sku, qty=qty)
```

```{admonition} Beachte: kein Ort im Stub
:class: important
Der Stub ruft `t.link("ReserveStock", …)` auf – **kein** Host, **kein** Port,
**kein** SYSID. *Welches* System `ReserveStock` ausführt, weiß der Stub nicht.
Das steht im Katalog (Schritt 4).
```

## Schritt 4 – Den Katalog erzeugen (`deploy`) — hier kommt der Katalog her

Das ist die Antwort auf „**wie komme ich an den Katalog?**": Du schreibst ihn
nicht selbst, du **leitest** ihn aus den Contracts ab:

```bash
python3 -m txidl deploy --format env --out gen idl/*.txidl
```

Erwartete Ausgabe:

```text
geschrieben: gen/deployment.env
```

Der Inhalt von `gen/deployment.env`:

```bash
# AUTO-GENERATED – nicht editieren. Erzeugt von `txidl`.
SYNC_CATALOG=CreateInvoice=billing,ReserveStock=inventory,RecordMovement=inventory,ReadStock=inventory,CreateShipment=shipping
SYNC_LEVELS=CreateInvoice=2PC,ReserveStock=2PC,RecordMovement=2PC,ReadStock=NONE,CreateShipment=2PC
SYNC_PEERS=billing,inventory,shipping
```

Das sind die drei Zeilen, die alles zusammenhalten:

- `SYNC_CATALOG` – der **Katalog**: Programm `→` System (SYSID).
- `SYNC_LEVELS` – der **Sync-Level** je Programm (`NONE`, `CONFIRM`, `2PC`).
- `SYNC_PEERS` – die Liste **aller** Systeme (für den Transport).

```{admonition} Zwei Ebenen – nicht verwechseln
:class: warning
- **Katalog** (`SYNC_CATALOG`): logisch, Programm → **SYSID**.
- **Transport-Directory**: physisch, SYSID → **URL** (`http://<sysid>:<port>`),
  gebildet aus `SYNC_PEERS` + `SYNC_PORT`.
```

Du kannst den Katalog auch als JSON ausgeben lassen (schöner zum Lesen und zum
Abfragen – mehr dazu in {doc}`08-katalog`):

```bash
python3 -m txidl deploy --format json --out gen idl/*.txidl
cat gen/deployment.json
```

## Schritt 5 – Der erste Aufruf (ohne Docker)

Jetzt der Moment der Wahrheit. Ein minimales Ende-zu-Ende-Beispiel liegt bereit.
Wechsle zurück ins **Repo-Wurzelverzeichnis** und starte es:

```bash
cd ..                     # zurück nach dpl_appc/
python3 docs/examples/hello_dpl.py
```

Erwartete Ausgabe:

```text
Antwort: Hallo, Welt! (tx=tx-b7155113)
Entscheidung: COMMIT
```

```{admonition} Was ist gerade passiert?
:class: important
1. Ein System `greeter` wurde gestartet – es hostet das Programm `Greet`.
2. Der Aufrufer nannte **nur** `Greet`; der Katalog löste es zu `greeter` auf.
3. Der Aufruf lief über den Draht.
4. `syncpoint()` startete `PREPARE` → `COMMIT`; die Antwort war `COMMIT`.
```

Die `tx=…`-ID ist die Transaktionskennung. Sie ist bei jedem Lauf anders.

## Schritt 6 – Eine echte Transaktion über drei Systeme

Nun das größere Beispiel – **eine** Transaktion über **drei** Systeme, mit drei
Ausgängen (COMMIT, ROLLBACK, Servicefehler):

```bash
python3 docs/examples/order_demo.py
```

Erwartete Ausgabe (gekürzt):

```text
Bestand vorher: 10

== ORD-1 (COMMIT) ==
reservation: R-ORD-1 | invoice: INV-ORD-1 | shipment: SHP-ORD-1
Bestand: 8

== ORD-2 (Fachfehler -> ROLLBACK) ==
erwarteter Fachfehler: Fachregel verletzt
Bestand: 8 (unverändert)

== ORD-3 (zu wenig Bestand -> ServiceError) ==
erwarteter Servicefehler: ValueError: Bestand zu klein für SKU-1: 8 < 999
Bestand: 8 (unverändert)
```

Lies das genau:

- **ORD-1** läuft sauber → `COMMIT` → der Bestand sinkt von 10 auf 8.
- **ORD-2** wirft vor dem Syncpoint einen Fehler → `ROLLBACK` → **nichts** ändert
  sich (der Bestand bleibt 8).
- **ORD-3** scheitert schon beim Aufruf (`ServiceError`) → **nichts** passiert.

Genau das ist der Sinn einer Transaktionsklammer: entweder alles oder nichts.

## Geschafft – die Landkarte

Du hast jetzt den kompletten Weg einmal durchlaufen:

```text
.idl/*.txidl  ──check──▶  (Syntax ok)
      │
      ├──gen──▶  gen/*_client.py   (Aufruf-Funktionen, ortsfrei)
      │
      └──deploy──▶  gen/deployment.env   (Katalog + Sync-Level + Peers)
```

## Wo es weitergeht

| Du willst … | Kapitel |
|-------------|---------|
| verstehen, **warum** das so gebaut ist | {doc}`02-einfuehrung` |
| einen Begriff nachschlagen | {doc}`04-glossar` |
| einen **eigenen Contract** schreiben | {doc}`06-contract` |
| verstehen, was `gen` genau erzeugt | {doc}`07-generieren` |
| den **Katalog** im Detail | {doc}`08-katalog` |
| ein **eigenes Service-Programm** schreiben | {doc}`09-service-programme` |
| einen **eigenen Aufrufer** schreiben | {doc}`10-aufrufen` |
| alle Beispiele erklärt sehen | {doc}`14-beispiele` |
| das Ganze mit **Docker** verteilt betreiben | {doc}`15-betrieb-docker` |

## Wenn etwas nicht klappt

```{admonition} Häufige Fehler beim ersten Versuch
:class: warning
- **`No module named 'txruntime'`** → du bist nicht in `prototype/`. `cd prototype`.
- **`No module named 'txidl'`** → dito; die Befehle `python3 -m txidl …` laufen
  **aus** `prototype/`.
- **`kein System für Programm 'X' bekannt`** → der Katalog kennt `X` nicht. Ist
  der Programmname im Contract? Ist `SYNC_CATALOG` gesetzt?
- **Beispiel startet nicht** → die Beispielskripte liegen unter `docs/examples/`
  und müssen aus dem **Repo-Wurzelverzeichnis** gestartet werden (sie setzen den
  Pfad selbst), z. B. `python3 docs/examples/hello_dpl.py`.
```

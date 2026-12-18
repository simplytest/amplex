# 1. Der kurze Pitch: warum sich das lohnt

Diese Seite ist die **Kurzfassung für Entscheider und Skeptiker**. In zwei Minuten:
worum es geht, wie der neue Weg in wenigen Zeilen aussieht, was er **statt**
der üblichen Bastelei kann – und was er ehrlich kostet. Die Details kommen
danach ({doc}`02-einfuehrung`).

```{admonition} Die Idee in einem Satz
:class: important
**DPL** (*Distributed Program Link*) ist die **Basis**: ein Programm ruft ein
anderes auf einem **entfernten** System auf – **ohne** zu wissen, wo es läuft.

**2PC** ist die **optionale Erweiterung**: mehrere solcher Aufrufe in **einer**
Transaktion – „alles oder nichts".
```

## Das Problem, das dich hierher bringt

Deine Bestellung betrifft **Lager**, **Rechnung** und **Versand** – drei Dienste,
drei Datenbanken. Fällt der Versand aus, darf das Lager nicht „halb" reduziert
bleiben. Es muss **alles** klappen oder **nichts**.

Heute endet das meist in einem von drei Kompromissen:

- **Selbst kompensieren** – jeder Schritt braucht ein händisches Gegenstück,
  verschachtelt, fehleranfällig.
- **Ein Saga-/Workflow-Framework** nachziehen – mächtig, aber ein großer Hammer
  für „drei Aufrufe in einer Klammer".
- **Zurück zum Monolithen** – nur, damit eine einzige Datenbank reicht.

## Der neue Weg in vier Aufrufen

Statt Kompensation von Hand: **aufrufen, dann einmal entscheiden**.

```python
t = Transaction(root, catalog=CATALOG)
await t.link("ReserveStock",  order_id="ORD-1", sku="SKU-1", qty=2)
await t.link("CreateInvoice", order_id="ORD-1", amount=42.0)
await t.link("CreateShipment",order_id="ORD-1")
await t.syncpoint()      # PREPARE -> COMMIT über alle Systeme – oder gar nichts
```

Kein Ort, kein Host/Port, keine Topologie im Code – welches System
`ReserveStock` ausführt, löst der **Katalog** auf: das ist reines **DPL**.

Die letzte Zeile, `syncpoint()`, ist die **2PC-Erweiterung**: sie macht aus den
drei Aufrufen **eine** Klammer („alles oder nichts"). Brauchst du sie nicht,
steht im Contract `sync = NONE` – dann bleibt jeder Aufruf für sich.

## Dieselbe Bestellung: alt vs. neu

**Ohne** gemeinsame Transaktion musst du jeden Schritt selbst zurückdrehen:

```python
# Alt: Kompensation von Hand – jeder Zweig braucht ein Gegenstück
res = stock.reserve(order, sku, qty)                 # HTTP
try:
    inv = billing.create_invoice(order, amount)      # HTTP
    try:
        ship = shipping.create_shipment(order)       # HTTP
    except Exception:
        billing.cancel_invoice(inv)                  # manuell zurück
        stock.release(res)                           # manuell zurück
        raise
except Exception:
    stock.release(res)                               # manuell zurück
    raise
```

```python
# Neu: DPL-Aufrufe – eine 2PC-Klammer entscheidet
t = Transaction(root, catalog=CATALOG)
res  = await t.link("ReserveStock",  order_id=order, sku=sku, qty=qty)
inv  = await t.link("CreateInvoice", order_id=order, amount=amount)
ship = await t.link("CreateShipment",order_id=order)
await t.syncpoint()                                  # COMMIT – oder nichts
```

Der Unterschied: Im alten Weg steckt die **Korrektheit im Anwendungscode** (und
bricht, sobald jemand einen Zweig vergisst). Im neuen Weg steht sie im
**Vertrag** und wird **einmal** an einer Stelle entschieden. Genau diesen
Gegensatz führt {doc}`14-beispiele` live vor (`order_demo.py`, drei Ausgänge:
COMMIT / ROLLBACK / ServiceError).

## Die fünf häufigsten Einwände

| Einwand | Antwort |
|---------|---------|
| „Sieht kompliziert aus." | Kompliziert ist das *Erklärte* (2PC, Invarianten), nicht das *Schreiben*: **eine** Vertragsdatei (`.txidl`) plus die vier Aufrufe oben. Die Theorie steht in {doc}`11-grundlagen-2pc` – ganz hinten, optional. |
| „Brauche ich das überhaupt?" | Für **einen** Dienst mit einer Datenbank: nein, eine lokale Transaktion genügt. Lesende Aufrufe: nein (`sync = NONE`). Nur wo mehrere Systeme **atomar** zusammengehören. |
| „2PC blockiert und senkt die Verfügbarkeit." | Stimmt, und zwar **bewusst**. Ein Knoten in „In-doubt" hält seine Sperre, statt zu raten – das ist der Preis für Korrektheit. |
| „Saga / Eventual Consistency reicht doch." | Oft ja – für lange, tagelange Prozesse. Hier geht es um das kleinere Primitiv: **ein synchroner Aufruf in einer Klammer**, sofortiges `COMMIT`/`ROLLBACK`. |
| „Neues, unerprobtes Protokoll." | Das Muster ist seit Jahrzehnten in Großrechnern erprobt und hier formal festgeschrieben: sechs Invarianten, Korrektheitsargument, WAL, Tests ({doc}`18-referenz`). Kein selbst erfundener Draht. |

## Was es ehrlich kostet

| Du gibst | Du bekommst |
|----------|-------------|
| **Eine Vertragsdatei** pflegen (`.txidl` – die einzige Wahrheit) | Generierte, typsichere Client-Stubs *und* Katalog – keine Drift zwischen Doku und Code. |
| **Den Service selbst schreiben** inkl. `prepare`/`commit`/`rollback` | Staging und Recovery kommen vom Rahmen; die Fachlogik bleibt deine. |
| **Katalog & Peers deployen** (Programm → System → URL) | Ort-Transparenz: derselbe Code läuft lokal wie verteilt. |
| **Sperren & In-doubt im Betrieb verstehen** | „Alles oder nichts" über Rechnergrenzen – ohne selbst gebaute Kompensation. |
| **Bewusster Verzicht auf immer-Verfügbarkeit** | Safety vor Liveness: es gibt **nie** einen halben Zustand. |

```{admonition} Die kurze Entscheidungshilfe
:class: tip
- **Ein Dienst, eine Datenbank?** → lokale Transaktion. Dieses Projekt *nicht* nötig.
- **Lesen / Nachricht?** → `sync = NONE`, kein Syncpoint.
- **Mehrere Systeme, atomar, synchron?** → genau hierfür ist die Klammer da.
- **Langer, tagelanger Geschäftsprozess?** → Saga/Workflow-Engine.
```

## Der Rest der Hilfe

Genug der Vorrede – der **schnellste Weg zum laufenden Aufruf** ist
{doc}`05-schnellstart`. Die Begriffe, der Vertrag und die Ursachen stehen in
{doc}`02-einfuehrung`; das erste Ende-zu-Ende-Beispiel in {doc}`14-beispiele`.

Weiter geht's mit {doc}`02-einfuehrung`.

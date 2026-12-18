# 8. Der Katalog und die Registrierung

Der Katalog ist die Antwort auf die Frage: *„Ich rufe `ReserveStock` auf – welches
System führt das aus?"* Er ist eine kleine Tabelle, die **aus den Contracts
generiert** wird. Dieses Kapitel zeigt, wie du sie bekommst, benutzt und abfragst.

## Wo der Katalog herkommt

Du schreibst ihn **nicht** von Hand. Du leitest ihn ab:

```bash
cd prototype
python3 -m txidl deploy --format env --out gen idl/*.txidl
```

Ergebnis `gen/deployment.env`:

```bash
SYNC_CATALOG=CreateInvoice=billing,ReserveStock=inventory,RecordMovement=inventory,ReadStock=inventory,CreateShipment=shipping
SYNC_LEVELS=CreateInvoice=2PC,ReserveStock=2PC,RecordMovement=2PC,ReadStock=NONE,CreateShipment=2PC
SYNC_PEERS=billing,inventory,shipping
```

```{admonition} Die eine Regel
:class: important
Der **Programmname** ist der einzige Schlüssel. Er kommt in **genau einem**
System vor; dann ist die Auflösung eindeutig. `deploy` bricht ab, wenn ein Name
in zwei Systemen deklariert ist.
```

## Die Umgebungsvariablen

| Variable | Format | Zweck | Frage, die sie beantwortet |
|----------|--------|-------|----------------------------|
| `SYNC_CATALOG` | `Programm=sysid,…` | **logisch** | *Welches System* führt ein Programm aus? |
| `SYNC_LEVELS` | `Programm=Level,…` | **logisch** | Wie *verbindlich* ist ein Programm (`NONE`/`CONFIRM`/`2PC`)? |
| `SYNC_PEERS` | `sysid,sysid,…` | **physisch** | *Welche Systeme* gibt es, die ich erreichen kann? |
| `SYNC_PORT` | `8080` | **physisch** | Auf welchem Port? (Default 8080) |

Daraus bildet der Transport sein **Directory**: `sysid → http://sysid:port`.

```{admonition} Zwei Ebenen – immer getrennt halten
:class: warning
- **logisch**: Programm → SYSID ⇒ **Katalog** (`SYNC_CATALOG`)
- **physisch**: SYSID → URL ⇒ **Transport-Directory** (`SYNC_PEERS` + `SYNC_PORT`)

Die Anwendung sieht nur die logische Ebene. Über die physische Ebene (Hosts,
Ports) muss sie **nichts** wissen.
```

## So benutzt die Runtime den Katalog

Aufrufer-Seite: entweder der Katalog **aus der Umgebung** (Empfehlung für
Container) …

```python
from txruntime import tx           # liest SYNC_CATALOG/SYNC_PEERS aus der Umgebung

async with tx.begin() as t:
    res = await t.link("ReserveStock", order_id="ORD-1", sku="SKU-1", qty=2)
```

… oder **explizit** übergeben (praktisch in Tests und Beispielen):

```python
from txruntime import Transaction

t = Transaction(root, catalog={"ReserveStock": "inventory"})
res = await t.link("ReserveStock", order_id="ORD-1", sku="SKU-1", qty=2)
```

Beides ist identisch: `link("ReserveStock", …)` schlägt den Programmnamen im
Katalog nach und schickt den Aufruf an das gefundene SYSID. Ist der Name
**unbekannt**, gibt es einen klaren Fehler:

```text
ServiceError: kein System für Programm 'ReserveStock' bekannt
```

Die Funktion `catalog_env()` liest `SYNC_CATALOG` und parst sie in ein Dict:

```python
from txruntime import catalog_env
catalog_env()   # {'CreateInvoice': 'billing', 'ReserveStock': 'inventory', …}
```

## Registrierung: was ein System hostet – und wie man es abfragt

Neben dem Katalog (Programm → System) gibt es die **umgekehrte** Frage: *„Was
hostet ein bestimmtes System?"* Das ist die **Registrierung** – statisch abgeleitet
aus der IDL. Sie steht im `systems`-Abschnitt des JSON-Deployments:

```bash
python3 -m txidl deploy --format json --out gen idl/*.txidl
```

```json
"systems": {
    "billing": ["CreateInvoice"],
    "inventory": ["ReserveStock", "RecordMovement", "ReadStock"],
    "shipping": ["CreateShipment"]
}
```

Frage: *„Welche Programme hostet `inventory`?"*

```bash
python3 -m txidl deploy --format json --out gen idl/*.txidl >/dev/null
python3 - <<'PY'
import json, pathlib
d = json.loads(pathlib.Path("gen/deployment.json").read_text())
for sysid, progs in d["systems"].items():
    print(f"{sysid:10s} hostet: {', '.join(progs)}")
PY
```

```text
billing    hostet: CreateInvoice
inventory  hostet: ReserveStock, RecordMovement, ReadStock
shipping   hostet: CreateShipment
```

```{admonition} Bequemer abfragen
:class: tip
Statt selbst `deployment.json` zu parsen, nutzt du die Konfigurations-App:
`python3 -m txidl show --idl idl` (Tabelle) oder `python3 -m txidl web --idl idl`
(Web-UI). Beides liest die Contracts frisch und zeigt Systeme, Katalog und Peers –
siehe {doc}`16-konfiguration`.

Das oben ist die **Soll**-Sicht (aus dem Contract). Was ein **laufendes** System
tatsächlich hostet (Ist), fragst du live ab: `python3 -m txidl registry --idl idl`
– das schickt jedem System `REGISTRY` und zeigt die Differenz (Drift). Siehe
{doc}`16-konfiguration`.
```

```{admonition} Zwei Registrierungen – nicht verwechseln
:class: important
- **Vertrags-Registrierung (generiert):** „System X hostet Programm Y".
  Quelle: IDL → `txidl deploy`. **Statisch**, aus dem Contract abgeleitet.
- **Bindungs-Registrierung (Handarbeit):** „Programm Y ist in Klasse Z
  implementiert". Quelle: `SYNC_MODULES` je Container. **Laufzeit**, Sache des
  Servers.
```

Beim **Start eines Containers** bekommt das System seine Bindungs-Registrierung
über `SYNC_MODULES`:

```bash
SYNC_ID=inventory
SYNC_MODULES="services:Inventory,services:InventoryLedger"   # zwei Module, ein System
```

Mehr dazu in {doc}`09-service-programme`.

## Der Ablauf zur Laufzeit

```mermaid
sequenceDiagram
    autonumber
    participant App as Anwendung
    participant RT as Runtime (link)
    participant CAT as Katalog (SYNC_CATALOG)
    participant NET as Transport (SYNC_PEERS + SYNC_PORT)

    App->>RT: link("ReserveStock", …)
    RT->>CAT: ReserveStock -> ?
    CAT-->>RT: "inventory"
    RT->>NET: CALL an http://inventory:8080
    NET-->>RT: {"result": …}
    RT-->>App: StockReservation
```

## Kurzreferenz

```bash
# Katalog als Env (für Container):
python3 -m txidl deploy --format env  --out gen idl/*.txidl

# Katalog + Systemregistrierung als JSON (zum Lesen/Abfragen):
python3 -m txidl deploy --format json --out gen idl/*.txidl
```

| Du willst … | Siehe |
|-------------|-------|
| einen eigenen Aufrufer schreiben | {doc}`10-aufrufen` |
| verstehen, wo `SYNC_MODULES` hin gehört | {doc}`09-service-programme` |
| den verteilten Betrieb | {doc}`15-betrieb-docker` |

# 15. Betrieb mit Docker

Bisher lief alles in-memory. Jetzt dasselbe über **echte Container**. Es gibt
zwei Umgebungen, beide über `prototype/chaos.sh` gesteuert:

| Umgebung | Datei | Zweck |
|----------|-------|-------|
| **Business-Demo** | `docker-compose.biz.yml` | drei Fach-Services + Aufrufer, eine Bestellung |
| **Hierarchie-Demo** | `docker-compose.yml` | Kette `node-a → node-b → node-c` für Protokoll/Recovery |

Voraussetzung: Docker oder OrbStack läuft.

```bash
docker --version
docker compose version
```

## Die Business-Demo (drei Services + Aufrufer)

Das ist das Docker-Pendant zu {doc}`14-beispiele`. Start:

```bash
cd prototype
./chaos.sh biz-up
```

Was hier passiert – und das ist der interessante Teil:

```bash
# chaos.sh: biz()  (sinngemäß)
python3 -m txidl deploy --format env --out gen idl/*.txidl >/dev/null
set -a; . ./gen/deployment.env; set +a
docker compose -f docker-compose.biz.yml "$@"
```

```{admonition} Der Katalog wird nicht handgepflegt
:class: important
Vor jedem `docker compose`-Aufruf wird das Deployment **frisch aus der IDL
erzeugt** und in die Umgebung exportiert. Deshalb stehen `SYNC_CATALOG`,
`SYNC_LEVELS` und `SYNC_PEERS` in `docker-compose.biz.yml` **nicht** als Literale
– sie kommen aus `txidl deploy` (siehe {doc}`08-katalog`).
```

Die Umgebung sind vier Container:

```text
inventory   SYNC_MODULES="services:Inventory,services:InventoryLedger"
billing     SYNC_MODULES="services:Billing"
shipping    SYNC_MODULES="services:Shipping"
app         SYNC_ID=CALLER  (nur Aufrufer, kein Server)
```

Die Demo ausführen – die App läuft **einmal** und zeigt drei Ausgänge:

```bash
./chaos.sh biz-demo
```

Erwartet (wie in {doc}`14-beispiele`): ORD-1 `COMMIT` (Bestand sinkt), ORD-2
`ROLLBACK`, ORD-3 `ServiceError` – der Bestand bleibt in allen Fällen konsistent.

```{admonition} Image-Build generiert die Stubs
:class: note
Im [Dockerfile](https://github.com/simplytest/amplex/blob/main/prototype/Dockerfile)
werden die Client-Stubs **beim Bauen** erzeugt:

`RUN python -m txidl gen --kind client --package --out gen idl/*.txidl`

Damit importiert `app.py` das Paket `gen` – Contract-First bis in den Container.
```

| Befehl | Wirkung |
|--------|---------|
| `./chaos.sh biz-up` | Deployment erzeugen, Services + App bauen/starten |
| `./chaos.sh biz-ps` | Status der Business-Umgebung |
| `./chaos.sh biz-demo` | frische Images, dann die App genau einmal |
| `./chaos.sh biz-down` | Business-Umgebung beenden |

## Die Hierarchie-Demo (Kette A → B → C)

Hier wird **nicht** eine Bestellung ausgeführt, sondern das **Protokoll** selbst
beobachtet: eine Transaktion, die sich von `node-a` über `node-b` nach `node-c`
fortsetzt (`A` kennt nur `B`, `B` nur `C`).

```bash
cd prototype
./chaos.sh up                 # bauen + starten
./chaos.sh ps                 # Status
./chaos.sh logs node-b        # Logs folgen
```

Eine Transaktion **zünden** (A → B → C propagiert):

```bash
./chaos.sh trigger node-a tx1
```

Den **WAL-Zustand** ansehen (Zustand, Parent, Children):

```bash
./chaos.sh inspect node-a tx1
./chaos.sh inspect node-b tx1
./chaos.sh inspect node-c tx1
```

Aufräumen (Garbage Collection abgeschlossener Einträge):

```bash
./chaos.sh gc node-a
```

## Fault-Injection – der eigentliche Test

Das ist der Grund für diese Umgebung: Abstürze und Partitionen **provozieren** und
prüfen, dass die Invarianten halten.

| Befehl | Was er tut |
|--------|------------|
| `./chaos.sh block <from> <to> [TYPE]` | Nachrichten `from → to` unterbinden (echtes In-doubt) |
| `./chaos.sh unblock <node>` | Blockade aufheben |
| `./chaos.sh kill <node>` | `SIGKILL` → harter Crash |
| `./chaos.sh stop <node>` | `SIGTERM` → sauber herunterfahren |
| `./chaos.sh start <node>` | Neustart → Recovery läuft |
| `./chaos.sh restart <node>` | Container neu starten |
| `./chaos.sh pause <node>` / `unpause` | Prozess anhalten/fortsetzen |
| `./chaos.sh partition <node>` | aus dem Netz trennen |
| `./chaos.sh heal <node>` | wieder ins Netz (mit DNS-Alias) |

**Beispiel: In-doubt erzeugen und auflösen.** Wir verhindern, dass `node-b` die
`COMMIT`-Nachricht von `node-a` bekommt:

```bash
./chaos.sh block node-a node-b COMMIT     # B bleibt in-doubt (Zone Beta)
./chaos.sh trigger node-a tx1             # A committet, B erfährt es nicht
./chaos.sh inspect node-b tx1             # B: PREPARED, Decision noch None
./chaos.sh unblock node-a                 # Nachricht kommt nach
./chaos.sh inspect node-b tx1             # B: Decision = COMMIT, angewendet
```

```{admonition} Was man hier sieht
:class: important
Ein hängender Teilnehmer in Zone Beta wird **nie** einseitig umgekehrt – er
hält die Sperre, wiederholt und eskaliert (`NEEDS_ATTENTION`). Genau das
verhindert Inkonsistenz. Details in der Timeout-Policy-Spec (siehe
{doc}`18-referenz`).
```

**Beispiel: Crash-Recovery.** Harter Absturz und Neustart:

```bash
./chaos.sh kill node-c
./chaos.sh start node-c        # recover() löst offene Transaktionen auf
./chaos.sh inspect node-c tx1
```

## Die vollständige Kommandoübersicht

```text
  Umgebung
    ./chaos.sh up                    bauen + starten
    ./chaos.sh down                  stoppen (Volumes bleiben erhalten)
    ./chaos.sh ps                    Status
    ./chaos.sh logs [node]           Logs folgen

  Business-Demo (3 Fach-Services + Aufrufer)
    ./chaos.sh biz-up                Services + App bauen/starten
    ./chaos.sh biz-demo              eine Transaktion über 3 Services
    ./chaos.sh biz-ps                Status der Business-Umgebung
    ./chaos.sh biz-down              Business-Umgebung beenden

  Zünden / Beobachten
    ./chaos.sh trigger <node> [tx]   Transaktion starten (A->B->C propagiert)
    ./chaos.sh inspect <node> [tx]   WAL-Zustand + Parent/Children ansehen
    ./chaos.sh gc <node>             Garbage Collection

  Fault-Injection
    ./chaos.sh block <from> <to> [TYPE]   Nachrichten from->to unterbinden
    ./chaos.sh unblock <node>             Blockade aufheben
    ./chaos.sh kill <node>                SIGKILL -> harter Crash
    ./chaos.sh stop <node>                SIGTERM -> sauber herunterfahren
    ./chaos.sh start <node>               Neustart -> Recovery
    ./chaos.sh partition <node>           Netz trennen
    ./chaos.sh heal <node>                Netz + DNS-Alias zurück
```

Umgebung aufräumen (inkl. Volumes): `./chaos.sh down` und im Notfall
`docker compose down -v`.

Weiter: {doc}`17-faq` – die häufigsten Fragen.

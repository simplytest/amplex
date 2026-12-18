# 17. FAQ – häufig gestellte Fragen

## Grundlagen

**Was heißt DPL?**
**Distributed Program Link**: ein Programm ruft ein anderes auf einem
**entfernten** System auf, ohne dessen Ort zu kennen – wahlweise in einer
gemeinsamen Transaktion. Details in {doc}`02-einfuehrung`.

**Steht „appc" im Repo-Namen für etwas?**
Ja, historisch: **APPC** (*Advanced Program-to-Program Communication*, IBM
LU 6.2) war der **Transport**, über den DPL ursprünglich lief. Unser Transport ist
heute **HTTP/JSON** – APPC als Transport ist **nicht** implementiert, der Name ist
eine Hommage. Einige APPC-Konversations- und Syncpoint-Eigenschaften sind aber
bereits **analog** vorhanden (Conversation-Bracket, Sync-Level-Deklaration,
Mode/Timeout, In-doubt/Recovery); welche weiteren sich lohnen, steht als Entwurf in
`architecture/appc-erweiterungen.md`.
Kurz: *APPC ist der Draht, DPL der Anruf, 2PC die Klammer.* Mehr in
{doc}`04-glossar`.

**Was ist der Unterschied zwischen „Programm" und „System"?**
Ein **Programm** (Operation) ist *was* aufgerufen wird, z. B. `ReserveStock`.
Ein **System** (SYSID) ist *wo* es läuft, z. B. `inventory` – und ein System
hostet **mehrere** Programme. Bei einem Syncpoint stimmt ein System nur **einmal**
ab (ein Teilnehmer, ein Vote).

**Muss ich den Server selbst schreiben?**
Ja. Der Generator liefert nur das **Skelett** (`@system`/`@operation` mit
Signaturen). Die **Fachlogik** füllst du ein – „welche Klasse ein Programm
implementiert" ist Implementierung, kein Vertrag. Siehe {doc}`09-service-programme`.

## Contract & Katalog

**Wie komme ich an den Katalog?**
Du schreibst ihn nicht – du **generierst** ihn:

```bash
cd prototype
python3 -m txidl deploy --format env --out gen idl/*.txidl
# -> gen/deployment.env  mit SYNC_CATALOG=…, SYNC_LEVELS=… und SYNC_PEERS=…
```

Details in {doc}`08-katalog`.

**Kann ich abfragen, was ein System hostet?**
Ja, statisch aus der IDL:

```bash
python3 -m txidl deploy --format json --out gen idl/*.txidl
# -> gen/deployment.json  mit  "systems": { "inventory": ["ReserveStock", …] }
```

**Warum erzeugt `deploy` kein `SYNC_MODULES`?**
Weil das die **Bindung** ist („welche Klasse implementiert das Programm"), nicht
der Vertrag. Die IDL kennt nur Programmnamen. `SYNC_MODULES` pflegst du pro
Container selbst.

**Ein Programmname kommt in zwei Contracts vor – was passiert?**
`deploy` bricht mit einem klaren Fehler ab. Der Name muss eindeutig sein, sonst
ist die Auflösung Programm → System nicht möglich.

## Aufrufe & Transaktionen

**Was ist der Unterschied zwischen `sync NONE`, `sync CONFIRM` und `sync 2PC`?**
`NONE` = lesend/Nachricht: ein `CALL`, eine Antwort, **kein** Syncpoint und
**kein** 2PC-Vote. `CONFIRM` = Sync-Bar: durabel quittieren, aber nicht
zurückrollen. `2PC` = transaktional: der Aufruf *staged* nur; `syncpoint()` wendet
an. Alle drei nutzen denselben Draht. Der Level steht am Programm im Contract
(Default: der System-Wert).

**Warum wird gestaged und nicht sofort angewendet?**
Damit „alles oder nichts" gilt. Die Operation merkt nur vor (`ws_op`), der
Syncpoint entscheidet, ob angewendet (`COMMIT`) oder verworfen (`ROLLBACK`) wird.
Siehe {doc}`09-service-programme`.

**Wie rufe ich eine read-only-Funktion aus einem Web-Endpoint auf?**
Mit `link()` **ohne** `syncpoint()`. Beispiel in {doc}`10-aufrufen`.

**Was passiert, wenn ein Teilnehmer nicht antwortet?**
Er gerät in **In-doubt** (Zone Beta): Er hält die Sperre, rät **nicht**, und
eskaliert notfalls (`NEEDS_ATTENTION`). Ein Timeout ist **nie** eine
Entscheidung. Das provoziert man in {doc}`15-betrieb-docker`.

**Kann eine Transaktion über zwei Programme im selben System laufen?**
Ja – wie `ReserveStock` + `RecordMovement` im selben `INVENTORY`. Sie teilen sich
einen Resource-Adapter und stimmen gemeinsam (einmal) ab.

## Werkzeuge & Betrieb

**Muss ich Docker benutzen?**
Nein. Alle Beispiele laufen in-memory ohne Docker ({doc}`14-beispiele`). Docker
braucht man nur für die echte Verteilung und die Fault-Injection
({doc}`15-betrieb-docker`).

**Warum kein `pip install`?**
Der Prototyp ist **stdlib-only** und soll ohne Abhängigkeiten laufen. Nur die
Sphinx-Doku liegt in einem eigenen `venv` ({doc}`03-voraussetzungen`).

**Wie teste ich?**
```bash
cd prototype
python3 -m unittest discover -s tests -p 'test_*.py'    # 76 Tests
```

**Wie füge ich ein neues System hinzu?** (Kurzrezept)
1. Contract schreiben: `system NEU { sync = 2PC operation Tu(...) -> Ergebnis }`.
2. `python3 -m txidl check idl/*.txidl`.
3. Klasse mit `@system("NEU")` + `@operation("Tu")`; über `ctx.resource` stagen.
4. Resource-Adapter mit `prepare`/`commit`/`rollback` bereitstellen.
5. `python3 -m txidl gen …` und `deploy …` neu laufen lassen.
6. Container mit `SYNC_ID` + `SYNC_MODULES` ergänzen (Katalog/Peers kommen
   automatisch aus dem Deployment).

**Worin unterscheidet sich das von gRPC/Protobuf?**
Auch dort ist der Contract die Wahrheit. Der Unterschied: hier gibt es ein
**Transaktionslevel im Vertrag** (`sync = 2PC`) und **Ort-Transparenz** – der
Stub nennt keinen Host/Port/SYSID; ein Katalog löst Programm → System auf.

**Wo finde ich die Details / das „Warum"?**
In den fünf festgeschriebenen Spezifikationen unter `architecture/` – Übersicht in
{doc}`18-referenz`.

Weiter: {doc}`18-referenz` – die kompakte Referenz.

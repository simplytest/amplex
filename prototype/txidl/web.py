"""Web-UI der Konfigurations-App – **stdlib-only** (`http.server`).

Vier Aufgaben über **einer** Logik (dieselben Funktionen nutzt die CLI):

- **Anzeigen** – `overview()`: Systeme, Programme (Module), Katalog, Peers, Probleme.
- **Bearbeiten** – `workspace.py`: Contract laden/speichern (nur gültige Syntax).
- **Deployment erzeugen** – `workspace.write_deployment()`: `deployment.env`/`.json`.
- **Registry abfragen** – `registry.py`: was ein *laufendes* System tatsächlich hostet,
  gegen den Contract gehalten (Drift).

Starten (aus `prototype/`):

    python3 -m txidl web                      # 127.0.0.1:8088, liest ./idl, schreibt ./gen
    python3 -m txidl web --registry           # zusätzlich Live-Registry-Panel
    python3 -m txidl web --idl idl --gen gen --port 9000

Endpunkte:
- `GET  /`                     – die HTML-Seite
- `GET  /api/overview`         – Übersicht als JSON
- `GET  /api/contracts`        – Liste der Contracts
- `GET  /api/contract?name=`   – Quelltext eines Contracts
- `PUT  /api/contract`         – Contract speichern (`{name, content}`)
- `POST /api/deploy`           – Deployment erzeugen
- `GET  /api/gen?names=`       – Client-Stubs der Auswahl als ZIP-Download
- `GET  /api/registry`         – Live-Registry (nur mit `--registry`)
"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional, Sequence
from urllib.parse import parse_qs, urlparse

from . import registry as registry_mod
from . import workspace
from .inspect import default_idl_files, overview

_PAGE = """<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>dpl_appc – Konfiguration</title>
<style>
  :root { color-scheme: light dark; }
  body { font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
         margin: 0; padding: 1.5rem; line-height: 1.5; max-width: 1100px; }
  h1 { font-size: 1.3rem; margin: 0 0 .25rem; }
  h2 { font-size: 1.05rem; margin: 1.6rem 0 .5rem; border-bottom: 1px solid #8884;
       padding-bottom: .2rem; }
  .sub { opacity: .7; margin-bottom: 1rem; }
  .pill { display: inline-block; padding: .1rem .5rem; border-radius: 999px;
          font-size: .8rem; background: #2e7d32; color: #fff; }
  .pill.err { background: #c62828; }
  .pill.gray { background: #666; }
  table { border-collapse: collapse; width: 100%; margin: .3rem 0 1rem; }
  th, td { text-align: left; padding: .3rem .6rem; border-bottom: 1px solid #8884;
           vertical-align: top; }
  th { font-weight: 600; opacity: .8; }
  .sys { border: 1px solid #8884; border-radius: 8px; padding: .6rem .8rem; margin: .6rem 0; }
  .sys h3 { margin: 0 0 .2rem; font-size: 1rem; }
  .meta { opacity: .7; font-size: .85rem; }
  .warn { color: #e6a700; }
  .error { color: #e53935; }
  .ok { color: #2e7d32; }
  .empty { opacity: .6; }
  button { font: inherit; padding: .35rem .8rem; border-radius: 6px;
           border: 1px solid #8888; background: transparent; cursor: pointer; }
  button.primary { border-color: #2e7d32; color: #2e7d32; }
  input, textarea { font: inherit; background: #8881; border: 1px solid #8886;
                    border-radius: 6px; padding: .35rem .5rem; color: inherit; }
  textarea { width: 100%; min-height: 18rem; white-space: pre; tab-size: 4; }
  code { background: #8882; padding: 0 .25rem; border-radius: 4px; }
  pre { background: #8881; border: 1px solid #8884; border-radius: 6px;
        padding: .6rem; overflow: auto; }
  .row { display: flex; gap: .5rem; align-items: center; flex-wrap: wrap; margin: .4rem 0; }
  .clist button { display: block; width: 100%; text-align: left; margin: 0 0 .25rem; }
</style>
</head>
<body>
  <h1>dpl_appc – Konfiguration</h1>
  <div class="sub">Systeme · Module · Transaktionen – Contracts ansehen, bearbeiten,
    Deployment erzeugen, laufende Registry abfragen.</div>
  <button id="reload">Alles neu laden</button>
  <span id="status"></span>

  <h2>Contracts</h2>
  <div class="row">
    <div class="clist" id="clist" style="min-width:14rem"></div>
    <div style="flex:1">
      <div class="row">
        <input id="cname" placeholder="inventory.txidl" size="28">
        <button id="cnew">Neuer Contract</button>
        <button class="primary" id="csave">Speichern &amp; prüfen</button>
      </div>
      <textarea id="csrc" spellcheck="false"
        placeholder="system X { sync = 2PC / operation Op() -> () }"></textarea>
      <div id="cmsg" class="meta"></div>
    </div>
  </div>

  <h2>Übersicht</h2>
  <div id="app"></div>

  <h2>Deployment erzeugen</h2>
  <div class="row">
    <button class="primary" id="deploy">Deployment erzeugen (env + json)</button>
    <span class="meta">schreibt <code>deployment.env</code> und <code>deployment.json</code> ins
      <code>gen/</code>-Verzeichnis</span>
  </div>
  <div id="deploy-out"></div>

  <h2>Client-Stub herunterladen</h2>
  <div class="sub">Verträge markieren, die du nutzen willst &ndash; das Portal erzeugt daraus
    ein fertiges Python-Paket (Client-Stubs + <code>deployment.env</code>) zum Download.</div>
  <div class="row">
    <button id="genall">Alle markieren</button>
    <button id="gennone">Keine</button>
    <button class="primary" id="gen">Paket herunterladen</button>
    <span class="meta" id="gen-msg"></span>
  </div>
  <div id="genlist" class="row"></div>

  <h2>Registry (live)</h2>
  <div id="registry"></div>

<script>
const el = id => document.getElementById(id);
const ESC = {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'};
function esc(s) { return String(s).replace(/[&<>"]/g, c => ESC[c]); }
function fmtParams(ps) { return ps.length ? ps.map(p => esc(p.type) + ' ' + esc(p.name)).join(', ') : '&mdash;'; }
function fmtResults(rs) { return !rs.length ? '()' : (rs.length === 1 ? esc(rs[0]) : '(' + rs.map(esc).join(', ') + ')'); }
async function jget(url) { const r = await fetch(url, {cache: 'no-store'}); return await r.json(); }
function problems(ps) {
  if (!ps || !ps.length) return '<div class="ok">keine Probleme</div>';
  let h = '<table><tr><th>Schwere</th><th>Datei</th><th>Meldung</th></tr>';
  for (const p of ps) h += '<tr><td class="' + (p.severity === 'error' ? 'error' : 'warn') + '">' +
    esc(p.severity) + '</td><td>' + esc(p.file || '') + '</td><td>' + esc(p.message) + '</td></tr>';
  return h + '</table>';
}

function renderOverview(data) {
  el('status').innerHTML = '&nbsp;<span class="pill ' + (data.ok ? '' : 'err') + '">' +
    (data.ok ? 'OK' : 'FEHLER') + '</span> <span class="meta">Quellen: ' +
    esc(data.sources.join(', ') || '(keine)') + '</span>';
  let h = '<h3 style="font-size:.95rem;margin:.6rem 0 .2rem">Systeme (' + data.systems.length + ')</h3>';
  if (!data.systems.length) h += '<div class="empty">keine</div>';
  for (const s of data.systems) {
    const meta = 'sysid=' + esc(s.sysid) + ' · sync=' + esc(s.sync) + ' · mode=' + esc(s.mode) +
                 (s.timeout ? ' · timeout=' + esc(s.timeout) : '');
    h += '<div class="sys"><h3>' + esc(s.name) + '</h3><div class="meta">' + meta + '</div>';
    if (!s.programs.length) h += '<div class="empty">keine Programme</div>';
    else {
      h += '<table><tr><th>Programm</th><th>Parameter</th><th>Ergebnis</th></tr>';
      for (const p of s.programs)
        h += '<tr><td>' + esc(p.name) + '</td><td>' + fmtParams(p.params) + '</td><td>' +
             fmtResults(p.results) + (p.compensate ? ' <span class="meta">compensate ' + esc(p.compensate) + '</span>' : '') +
             '</td></tr>';
      h += '</table>';
    }
    if (s.types.length) h += '<div class="meta">Typen: ' + s.types.map(t => esc(t.kind) + ' ' + esc(t.name)).join(', ') + '</div>';
    h += '</div>';
  }
  const cat = Object.entries(data.catalog);
  h += '<h3 style="font-size:.95rem;margin:1rem 0 .2rem">Katalog (Programm &rarr; SYSID, ' + cat.length + ')</h3>';
  if (!cat.length) h += '<div class="empty">leer</div>';
  else {
    h += '<table><tr><th>Programm</th><th>SYSID</th></tr>';
    for (const [p, sid] of cat) h += '<tr><td>' + esc(p) + '</td><td>' + esc(sid) + '</td></tr>';
    h += '</table>';
  }
  h += '<h3 style="font-size:.95rem;margin:1rem 0 .2rem">Peers (' + data.peers.length + ')</h3>';
  h += '<div>' + (data.peers.length ? data.peers.map(esc).join(', ') : '<span class="empty">keine</span>') + '</div>';
  h += '<h3 style="font-size:.95rem;margin:1rem 0 .2rem">Probleme (' + data.problems.length + ')</h3>';
  h += problems(data.problems);
  el('app').innerHTML = h;
}

async function loadOverview() {
  try { renderOverview(await jget('api/overview')); }
  catch (e) { el('status').innerHTML = '<span class="error">Fehler: ' + esc(e) + '</span>'; }
}

function renderContractList(names) {
  el('clist').innerHTML = names.length
    ? names.map(n => '<button data-name="' + esc(n) + '">' + esc(n) + '</button>').join('')
    : '<div class="empty">keine Contracts</div>';
  el('clist').querySelectorAll('button').forEach(b =>
    b.addEventListener('click', () => openContract(b.dataset.name)));
}

async function loadContracts() {
  const d = await jget('api/contracts');
  renderContractList(d.contracts.map(c => c.name));
}

async function openContract(name) {
  const d = await jget('api/contract?name=' + encodeURIComponent(name));
  el('cname').value = d.name;
  el('csrc').value = d.content;
  el('cmsg').textContent = d.exists ? ('geladen: ' + d.path) : 'neuer Contract';
}

async function saveContract() {
  const name = el('cname').value.trim();
  const content = el('csrc').value;
  el('cmsg').innerHTML = '<span class="meta">speichere …</span>';
  const r = await fetch('api/contract', {
    method: 'PUT', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({name, content}),
  });
  const d = await r.json();
  if (!d.written) { el('cmsg').innerHTML = '<span class="error">nicht gespeichert: ' + esc(d.error || 'Fehler') + '</span>'; return; }
  el('cmsg').innerHTML = '<span class="ok">gespeichert:</span> ' + esc(d.path) +
    ' <span class="meta">(' + (d.ok ? 'OK' : 'mit Problemen') + ')</span>' + problems(d.problems);
  await loadContracts();
  await loadOverview();
}

async function deploy() {
  el('deploy-out').innerHTML = '<span class="meta">erzeuge …</span>';
  const r = await fetch('api/deploy', {method: 'POST'});
  const d = await r.json();
  if (!d.written) { el('deploy-out').innerHTML = '<div class="error">nicht erzeugt</div>' + problems(d.problems); return; }
  let h = '<div class="ok">erzeugt:</div><table><tr><th>Datei</th><th>Pfad</th></tr>';
  for (const [fmt, f] of Object.entries(d.files)) h += '<tr><td>' + esc(fmt) + '</td><td>' + esc(f.path) + '</td></tr>';
  h += '</table>';
  for (const [fmt, f] of Object.entries(d.files)) h += '<pre>' + esc(f.content) + '</pre>';
  el('deploy-out').innerHTML = h;
}

async function loadGenList() {
  const d = await jget('api/contracts');
  el('genlist').innerHTML = d.contracts.length
    ? d.contracts.map(c => '<label class="meta"><input type="checkbox" class="genpick" value="' +
        esc(c.name) + '" checked> ' + esc(c.name) + '</label>').join('')
    : '<span class="empty">keine Contracts</span>';
}
function genPicked() {
  return Array.from(document.querySelectorAll('.genpick:checked')).map(c => c.value);
}
function genAll(state) {
  document.querySelectorAll('.genpick').forEach(c => { c.checked = state; });
}
async function downloadBundle() {
  const names = genPicked();
  if (!names.length) { el('gen-msg').innerHTML = '<span class="error">nichts markiert</span>'; return; }
  el('gen-msg').innerHTML = '<span class="meta">erzeuge Paket …</span>';
  const r = await fetch('api/gen?names=' + encodeURIComponent(names.join(',')));
  if (!r.ok) {
    const d = await r.json().catch(() => ({error: r.statusText}));
    el('gen-msg').innerHTML = '<span class="error">' + esc(d.error || 'Fehler') + '</span>';
    return;
  }
  const blob = await r.blob();
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'txidl-stubs.zip';
  document.body.appendChild(a); a.click(); a.remove();
  URL.revokeObjectURL(a.href);
  el('gen-msg').innerHTML = '<span class="ok">' + names.length + ' Contract(s) &ndash; Download gestartet</span>';
}

function renderRegistry(d) {
  if (d.enabled === false) {
    el('registry').innerHTML = '<div class="empty">deaktiviert – mit <code>--registry</code> starten</div>';
    return;
  }
  let h = '<div class="row"><button class="primary" id="regload">Live abfragen</button>' +
    '<span class="meta">Port ' + esc(d.port) + ' · Peers: ' + esc(d.peers.join(', ') || '(keine)') + '</span></div>';
  h += '<div class="row"><span class="pill ' + (d.ok ? '' : 'err') + '">' +
    (d.ok ? 'keine Drift' : 'Drift: ' + d.drift.join(', ')) + '</span></div>';
  h += '<table><tr><th>SYSID</th><th>erwartet (Contract)</th><th>live (System)</th><th>Drift</th></tr>';
  for (const [sid, row] of Object.entries(d.systems)) {
    const drift = !row.reachable ? '<span class="error">nicht erreichbar</span>'
      : ((row.missing.length ? '<span class="error">fehlt: ' + esc(row.missing.join(',')) + '</span> ' : '') +
         (row.extra.length ? '<span class="warn">extra: ' + esc(row.extra.join(',')) + '</span>' : '') ||
         '<span class="ok">ok</span>');
    h += '<tr><td>' + esc(sid) + '</td><td>' + esc(row.expected.join(', ') || '—') + '</td><td>' +
      (row.live === null ? '<span class="meta">—</span>' : esc(row.live.join(', ') || '—')) +
      '</td><td>' + drift + '</td></tr>';
  }
  h += '</table>';
  el('registry').innerHTML = h;
  el('regload').addEventListener('click', loadRegistry);
}

async function loadRegistry() {
  el('registry').innerHTML = '<span class="meta">frage laufende Systeme ab …</span>';
  try { renderRegistry(await jget('api/registry')); }
  catch (e) { el('registry').innerHTML = '<span class="error">Fehler: ' + esc(e) + '</span>'; }
}

el('reload').addEventListener('click', () => { loadContracts(); loadOverview(); loadGenList(); loadRegistry(); });
el('cnew').addEventListener('click', () => { el('cname').value = ''; el('csrc').value = ''; el('cmsg').textContent = 'neuer Contract'; });
el('csave').addEventListener('click', saveContract);
el('deploy').addEventListener('click', deploy);
el('genall').addEventListener('click', () => genAll(true));
el('gennone').addEventListener('click', () => genAll(false));
el('gen').addEventListener('click', downloadBundle);
loadContracts();
loadOverview();
loadGenList();
loadRegistry();
</script>
</body>
</html>
"""


def _make_handler(config: dict) -> type[BaseHTTPRequestHandler]:
    """Handler, der bei jedem Request die Contracts frisch einliest."""
    idl_dir: str = config["idl_dir"]
    gen_dir: str = config["gen_dir"]
    registry_on: bool = config["registry"]
    port: int = config["registry_port"]
    peers: Optional[Sequence[str]] = config["peers"]

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: dict) -> None:
            body = json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8")
            self._send(status, body, "application/json; charset=utf-8")

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if not length:
                return {}
            try:
                return json.loads(self.rfile.read(length))
            except ValueError:
                return {}

        def _paths(self) -> list[str]:
            return default_idl_files(idl_dir)

        def do_GET(self) -> None:  # noqa: N802 (http.server-Konvention)
            url = urlparse(self.path)
            route = url.path.rstrip("/") or "/"
            query = parse_qs(url.query)
            if route == "/":
                self._send(200, _PAGE.encode("utf-8"), "text/html; charset=utf-8")
            elif route == "/api/overview":
                self._json(200, overview(self._paths()))
            elif route == "/api/contracts":
                self._json(200, {"contracts": workspace.list_contracts(idl_dir)})
            elif route == "/api/contract":
                name = (query.get("name") or [""])[0]
                if not name:
                    self._json(400, {"error": "Parameter 'name' fehlt"})
                    return
                try:
                    self._json(200, workspace.read_contract(idl_dir, name))
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
            elif route == "/api/registry":
                self._registry()
            elif route == "/api/gen":
                self._gen(query)
            else:
                self._send(404, b"not found", "text/plain; charset=utf-8")

        def do_PUT(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            if url.path.rstrip("/") != "/api/contract":
                self._send(404, b"not found", "text/plain; charset=utf-8")
                return
            payload = self._body()
            name = str(payload.get("name") or "").strip()
            content = payload.get("content")
            if not name or not isinstance(content, str):
                self._json(400, {"error": "name und content erforderlich"})
                return
            try:
                self._json(200, workspace.write_contract(idl_dir, name, content))
            except ValueError as exc:
                self._json(400, {"error": str(exc)})

        def do_POST(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            route = url.path.rstrip("/")
            if route == "/api/deploy":
                try:
                    self._json(200, workspace.write_deployment(idl_dir, gen_dir))
                except Exception as exc:  # noqa: BLE001 – z. B. ParseError beim Merge
                    self._json(400, {"written": False, "error": f"{type(exc).__name__}: {exc}"})
            else:
                self._send(404, b"not found", "text/plain; charset=utf-8")

        def _gen(self, query: dict) -> None:
            """Client-Stubs der markierten Contracts als ZIP – fertig zum Download.

            Ohne `names` werden alle Contracts genommen. Der Download enthält je
            Contract ein `<stem>_client.py`, dazu `__init__.py` und die
            Deployment-Dateien – auf dem Dev-Rechner muss nichts mehr erzeugt
            werden.
            """
            raw = (query.get("names") or [""])[0]
            names = [n for n in raw.split(",") if n]
            if not names:
                names = [c["name"] for c in workspace.list_contracts(idl_dir)]
            try:
                data, filename = workspace.build_client_bundle(idl_dir, names)
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _registry(self) -> None:
            data = overview(self._paths())
            if not registry_on:
                self._json(200, {"enabled": False})
                return
            peer_list = list(peers) if peers else data["peers"]
            try:
                self._json(200, registry_mod.report(data, peer_list, port))
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"enabled": True, "error": f"{type(exc).__name__}: {exc}"})

        def log_message(self, fmt: str, *args) -> None:  # ruhiger als der Default
            pass

    return Handler


def serve(
    idl_dir: str = "idl",
    *,
    gen_dir: str = "gen",
    host: str = "127.0.0.1",
    port: int = 8088,
    registry: bool = False,
    peers: Optional[Sequence[str]] = None,
    registry_port: int = 8080,
) -> None:
    """Startet die Web-UI (blockiert, bis der Prozess beendet wird)."""
    config = {
        "idl_dir": idl_dir,
        "gen_dir": gen_dir,
        "registry": registry,
        "peers": list(peers) if peers else None,
        "registry_port": registry_port,
    }
    httpd = ThreadingHTTPServer((host, port), _make_handler(config))
    print(f"Konfigurations-UI: http://{host}:{port}/  (IDL: {idl_dir}, gen: {gen_dir})")
    if registry:
        print(f"Registry-Panel aktiv – Peers via SYSID:{registry_port}")
    print("Beenden mit Ctrl-C")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()

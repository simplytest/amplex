#!/usr/bin/env bash
# Steuerung der Multi-Knoten-Testumgebung: Start, Zündung, Fault-Injection.
set -euo pipefail
cd "$(dirname "$0")"

NET=syncnet
cid() { docker compose ps -q "$1"; }

# Business-Umgebung: Deployment (SYNC_CATALOG/SYNC_PEERS) aus der IDL erzeugen
# und exportieren, dann docker compose darauf anwenden. So sind die Werte in
# docker-compose.biz.yml nicht handgepflegt, sondern aus den `.txidl` abgeleitet.
biz() {
  python3 -m txidl deploy --format env --out gen idl/*.txidl >/dev/null
  set -a; . ./gen/deployment.env; set +a
  docker compose -f docker-compose.biz.yml "$@"
}

cmd="${1:-}"
shift || true

case "$cmd" in
  up)      docker compose up -d --build ;;
  down)    docker compose down ;;            # Volumes bleiben erhalten
  build)   docker compose build ;;
  ps)      docker compose ps ;;
  logs)    docker compose logs -f --tail=100 ${1:-} ;;

  trigger) node="${1:?node name required}"; docker compose exec -T "$node" python ctl.py trigger "$node" "${2:-tx1}" ;;
  inspect) node="${1:?node name required}"; docker compose exec -T "$node" python ctl.py inspect "$node" "${2:-tx1}" ;;
  gc)      node="${1:?node name required}"; docker compose exec -T "$node" python ctl.py gc "$node" ;;

  # Deterministische In-doubt-Injektion: `from` blockiert ausgehende Nachrichten
  # an `to` (optional nur `--msg-type COMMIT`) -> Teilnehmer bleibt in Zone Beta.
  block)   from="${1:?from node}"; to="${2:?to node}"; typ="${3:-}"
           docker compose exec -T "$from" python ctl.py block "$from" --target "$to" ${typ:+--msg-type "$typ"} ;;
  unblock) node="${1:?node name required}"; docker compose exec -T "$node" python ctl.py unblock "$node" ;;

  kill)      docker compose kill "${1:?node name required}" ;;    # SIGKILL -> harter Crash
  stop)      docker compose stop "${1:?node name required}" ;;    # SIGTERM -> sauber
  start)     docker compose up -d "${1:?node name required}" ;;   # Neustart -> Recovery
  restart)   docker compose restart "${1:?node name required}" ;;

  pause)     docker compose pause "${1:?node name required}" ;;
  unpause)   docker compose unpause "${1:?node name required}" ;;

  partition) docker network disconnect "$NET" "$(cid "${1:?node name required}")" ;;  # Netz trennen
  heal)      node="${1:?node name required}"
             docker network connect --alias "$node" "$NET" "$(cid "$node")" ;;  # Netz + DNS-Alias zurück

  # --- Business-Demo: 3 Fach-Systeme + Aufrufer (eigene Umgebung) ---
  biz-up)    biz build
             biz up -d inventory billing shipping ;;
  biz-down)  biz down ;;
  biz-ps)    biz ps ;;
  biz-demo)  # frische Images + Servicezustand, dann App genau einmal
             biz build
             biz up -d --force-recreate inventory billing shipping >/dev/null
             biz run --rm app ;;

  *)
    cat <<'EOF'
syncpoint Testumgebung (OrbStack / Docker Compose)

  Umgebung
    ./chaos.sh up                    bauen + starten
    ./chaos.sh down                  stoppen (Volumes bleiben erhalten)
    ./chaos.sh ps                    Status
    ./chaos.sh logs [node]           Logs folgen

  Business-Demo (3 Fach-Services + Aufrufer)
    ./chaos.sh biz-up                Services + App bauen/starten
    ./chaos.sh biz-demo              App ausführen: eine Transaktion über 3 Services
    ./chaos.sh biz-ps                Status der Business-Umgebung
    ./chaos.sh biz-down              Business-Umgebung beenden

  Zünden / Beobachten
    ./chaos.sh trigger <node> [tx]   Transaktion starten (A->B->C propagiert)
    ./chaos.sh inspect <node> [tx]   WAL-Zustand + Parent/Children ansehen
    ./chaos.sh gc <node>             Garbage Collection

  Fault-Injection (der eigentliche Test)
    ./chaos.sh block <from> <to> [TYPE] Nachrichten from->to unterbinden (In-doubt)
    ./chaos.sh unblock <node>        Blockade aufheben
    ./chaos.sh kill <node>           SIGKILL  -> harter Crash, dann `start` -> Recovery
    ./chaos.sh stop <node>           SIGTERM  -> sauber herunterfahren
    ./chaos.sh start <node>          Neustart (liest Volume, ruft recover())
    ./chaos.sh restart <node>        stop + start
    ./chaos.sh pause <node>          Prozess einfrieren (später Antworter)
    ./chaos.sh unpause <node>        auftauen
    ./chaos.sh partition <node>      Netz trennen (echte Partition)
    ./chaos.sh heal <node>           Netz wieder verbinden
EOF
    ;;
esac

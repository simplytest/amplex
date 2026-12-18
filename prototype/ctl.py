"""Treiber/CLI: spricht mit dem Steuerkanal eines Knotens über HTTP.

Läuft *innerhalb* des Compose-Netzes (z. B. `docker compose exec node-a python
ctl.py ...`), sodass SYSIDs per DNS auflösbar sind.
"""
from __future__ import annotations

import argparse
import json
import os
import urllib.request


def _post(url: str, payload: dict) -> dict:
    data = json.dumps(payload).encode()
    request = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read())


def main() -> None:
    parser = argparse.ArgumentParser(description="syncpoint-Steuerkanal")
    parser.add_argument("cmd", choices=["trigger", "inspect", "gc", "block", "unblock", "registry"])
    parser.add_argument("sysid", help="Zielknoten (SYSID)")
    parser.add_argument("tx_id", nargs="?", default="tx1")
    parser.add_argument("--children", default="", help="Komma-getrennt; leer = lokaler Vertrag")
    parser.add_argument("--retention", type=float, default=0.0)
    parser.add_argument("--target", default="", help="Zielknoten der Blockade (SYSID)")
    parser.add_argument("--msg-type", default="", help="optional nur dieser Nachrichtentyp")
    args = parser.parse_args()

    url = f"http://{args.sysid}:{os.environ.get('SYNC_PORT', '8080')}"
    if args.cmd == "trigger":
        payload: dict = {"type": "TRIGGER", "tx_id": args.tx_id}
        if args.children:
            payload["children"] = args.children.split(",")
    elif args.cmd == "inspect":
        payload = {"type": "INSPECT", "tx_id": args.tx_id}
    elif args.cmd == "block":
        payload = {"type": "BLOCK", "target": args.target}
        if args.msg_type:
            payload["msg_type"] = args.msg_type
    elif args.cmd == "unblock":
        payload = {"type": "UNBLOCK"}
    elif args.cmd == "registry":
        payload = {"type": "REGISTRY"}
    else:
        payload = {"type": "GC", "retention": args.retention}

    print(json.dumps(_post(url, payload), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

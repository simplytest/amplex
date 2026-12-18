"""HTTP/1.1-Bindung des Transports – **stdlib-only** (`asyncio` + `json`).

Ersetzt `InMemoryTransport` durch echte Sockets, ohne die Node-/Protokollschicht
zu ändern: dieselbe Schnittstelle (`register`/`send`, `NodeUnreachable`).

Location Transparency bleibt gewahrt: der Node kennt weiterhin **nur SYSIDs**.
Die Auflösung `SYSID -> URL` passiert ausschließlich hier über das geteilte
`directory` (analog zu DPLs `REMOTESYSTEM`). Jede Instanz hostet genau **einen**
Endpoint – ihren eigenen Port – und trägt ihn selbst ins Directory ein.

Fehlerbedeutung bleibt scharf: **jede** Störung (Verbindung, Timeout, HTTP != 200,
kaputtes JSON) wird zu `NodeUnreachable` – also „keine Antwort", **nie** eine
Entscheidung. Damit greifen Retry/Presumed-Abort der Runtime unverändert.
"""
from __future__ import annotations

import asyncio
import json
from typing import Optional

from .transport import Handler, NodeUnreachable


class HttpTransport:
    def __init__(self, directory: dict[str, str], *, timeout: float = 5.0) -> None:
        self.directory = directory  # geteilt: SYSID -> URL
        self.timeout = timeout
        self.down: set[str] = set()
        self.blocked: set[tuple[str, Optional[str]]] = set()
        self.delivered: list[tuple[str, str]] = []
        self.url: Optional[str] = None
        self._handler: Optional[Handler] = None
        self._sysid: Optional[str] = None
        self._server: Optional[asyncio.AbstractServer] = None

    # -- Server-Lebenszyklus ----------------------------------------------
    def register(self, sysid: str, handler: Handler) -> None:
        self._sysid, self._handler = sysid, handler

    async def start(
        self, host: str = "127.0.0.1", port: int = 0, *, announce: Optional[str] = None
    ) -> str:
        """Bindet den eigenen Endpoint und annonciert ihn im Directory.

        `announce` ist der Name, unter dem **andere** diesen Knoten erreichen
        (z.B. der Compose-Service-Name) – unabhängig von der Bind-Adresse
        (`0.0.0.0` in Containern ist keine routbare Adresse).
        """
        self._server = await asyncio.start_server(self._serve, host, port)
        bound_port = self._server.sockets[0].getsockname()[1]
        advertised = announce or host
        self.url = f"http://{advertised}:{bound_port}/{self._sysid}"
        self.directory[self._sysid] = self.url
        return self.url

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    # -- Fault-Injection (gleiche Oberfläche wie InMemoryTransport) -------
    def block(self, sysid: str, msg_type: Optional[str] = None) -> None:
        """Blockiert alle oder gezielt einen Nachrichtentyp an `sysid`."""
        self.blocked.add((sysid, msg_type))

    def unblock_all(self) -> None:
        self.blocked.clear()
        self.down.clear()

    # -- Client -----------------------------------------------------------
    async def send(self, to: str, msg: dict) -> dict:
        if (
            to in self.down
            or (to, msg["type"]) in self.blocked
            or (to, None) in self.blocked
        ):
            raise NodeUnreachable(to)
        url = self.directory.get(to)
        if url is None:  # unbekanntes Ziel -> kein Commit (Sicherheit)
            raise NodeUnreachable(to)
        self.delivered.append((to, msg["type"]))
        try:
            return await asyncio.wait_for(self._request(url, msg), self.timeout)
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, ValueError) as exc:
            raise NodeUnreachable(to) from exc

    async def _request(self, url: str, msg: dict) -> dict:
        host, port, path = _split(url)
        reader, writer = await asyncio.open_connection(host, port)
        try:
            body = json.dumps(msg).encode()
            head = (
                f"POST {path} HTTP/1.1\r\n"
                f"Host: {host}:{port}\r\n"
                "Content-Type: application/json\r\n"
                f"Content-Length: {len(body)}\r\n"
                "Connection: close\r\n\r\n"
            ).encode()
            writer.write(head + body)
            await writer.drain()
            status, payload = await _read_response(reader)
            if status != 200:
                raise OSError(f"HTTP {status}")
            return json.loads(payload)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

    # -- Server -----------------------------------------------------------
    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            body = await _read_request(reader)
            reply = await self._handler(json.loads(body))
            await _write_response(writer, 200, json.dumps(reply).encode())
        except Exception:
            await _write_response(writer, 500, b"{}")
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass


# -- Minimaler HTTP/1.1-Codec (beide Seiten sind unsere eigenen) -----------
def _split(url: str) -> tuple[str, int, str]:
    rest = url[len("http://") :]
    host_port, _, path = rest.partition("/")
    host, _, port = host_port.partition(":")
    return host, int(port), "/" + path


async def _read_head(reader: asyncio.StreamReader) -> tuple[bytes, bytes]:
    """Liest Kopf bis CRLFCRLF; gibt (Kopfzeilen, schon gelesener Body-Rest)."""
    blob = b""
    while b"\r\n\r\n" not in blob:
        chunk = await reader.read(1024)
        if not chunk:
            raise asyncio.IncompleteReadError(blob, None)
        blob += chunk
    head, _, rest = blob.partition(b"\r\n\r\n")
    return head, rest


def _content_length(head: bytes) -> int:
    for line in head.split(b"\r\n")[1:]:
        name, _, value = line.partition(b":")
        if name.strip().lower() == b"content-length":
            return int(value.strip())
    return 0


async def _read_body(reader: asyncio.StreamReader, rest: bytes, length: int) -> bytes:
    body = rest
    while len(body) < length:
        chunk = await reader.read(length - len(body))
        if not chunk:
            raise asyncio.IncompleteReadError(body, length)
        body += chunk
    return body[:length]


async def _read_request(reader: asyncio.StreamReader) -> bytes:
    head, rest = await _read_head(reader)
    return await _read_body(reader, rest, _content_length(head))


async def _read_response(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    head, rest = await _read_head(reader)
    status = int(head.split(b"\r\n", 1)[0].split(b" ")[1])
    return status, await _read_body(reader, rest, _content_length(head))


async def _write_response(writer: asyncio.StreamWriter, status: int, body: bytes) -> None:
    reason = "OK" if status == 200 else "Error"
    head = (
        f"HTTP/1.1 {status} {reason}\r\n"
        "Content-Type: application/json\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
    ).encode()
    writer.write(head + body)
    await writer.drain()

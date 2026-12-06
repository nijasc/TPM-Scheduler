"""A deliberately small HTTP/1.1 server for the dashboard (stdlib asyncio only).

It is strict rather than complete: one request per connection, GET and POST
only, bounded sizes and timeouts everywhere, and anything unusual is refused.
The dashboard is meant to sit behind Cloudflare Tunnel (or on localhost);
this server never tries to be a general-purpose web server.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import urllib.parse
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Tuple, Union

MAX_REQUEST_LINE = 8192
MAX_HEADERS = 80
MAX_HEADER_BYTES = 32 * 1024
MAX_BODY = 256 * 1024
READ_TIMEOUT = 15.0
MAX_CONNECTIONS = 96
# ... of which one address that is not this machine may hold this many (behind the tunnel
# every connection comes from this machine, and Cloudflare stands in front of them).
MAX_PER_PEER = 16
LOOPBACK = ("127.0.0.1", "::1", "::ffff:127.0.0.1")
# How long an answer may take to leave once its request is dealt with. A visitor that asks and
# then does not read would otherwise keep the socket, and with it an open file, for as long as
# it likes, without being counted any more.
LINGER = 10.0
# Half a year of "HTTPS only" for an address that was reached over HTTPS once.
HSTS = ("Strict-Transport-Security", "max-age=15552000")

_REQUEST_LINE = re.compile(rb"^(GET|POST|HEAD) (/[^\s]*) HTTP/1\.[01]$")
_HEADER_NAME = re.compile(rb"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")

_REASONS = {
    200: "OK", 204: "No Content", 301: "Moved Permanently", 302: "Found", 304: "Not Modified", 400: "Bad Request",
    401: "Unauthorized", 403: "Forbidden", 404: "Not Found", 405: "Method Not Allowed",
    408: "Request Timeout", 409: "Conflict", 413: "Payload Too Large", 415: "Unsupported Media Type",
    429: "Too Many Requests", 431: "Request Header Fields Too Large",
    500: "Internal Server Error", 501: "Not Implemented", 502: "Bad Gateway", 503: "Service Unavailable",
}


class Request:
    def __init__(self, method: str, path: str, query: Dict[str, str], headers: Dict[str, str],
                 body: bytes, peer: str):
        self.method = method
        self.path = path
        self.query = query
        self.headers = headers
        self.body = body
        self.peer = peer

    def json(self) -> Any:
        """Parsed JSON body; raises ValueError when it is not a JSON object, or holds what no
        answer could hold: NaN and Infinity (a browser refuses to read them back), or text that
        is no text (half of a character, which cannot be written to a file or a console)."""
        try:
            data = json.loads(self.body.decode("utf-8"), parse_constant=_no_constant)
            if not isinstance(data, dict):
                raise ValueError("expected a JSON object")
            json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")        # also refuses 1e999, which is read as Infinity
        except RecursionError:
            raise ValueError("nested too deeply") from None
        return data

    def cookie(self, name: str) -> str:
        for part in self.headers.get("cookie", "").split(";"):
            key, _, value = part.strip().partition("=")
            if key == name:
                return value
        return ""


def _no_constant(name: str) -> Any:
    raise ValueError("%s is not a number" % name)


def _finite(value: Any) -> Any:
    """``value`` with every number that JSON cannot say (NaN, Infinity) replaced by null."""
    if isinstance(value, float):
        return value if value == value and value not in (float("inf"), float("-inf")) else None
    if isinstance(value, dict):
        return {key: _finite(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(item) for item in value]
    return value


class Response:
    def __init__(self, status: int = 200, body: Union[bytes, str] = b"",
                 content_type: str = "text/plain; charset=utf-8",
                 headers: Optional[List[Tuple[str, str]]] = None):
        self.status = status
        self.body = body.encode("utf-8") if isinstance(body, str) else body
        self.content_type = content_type
        self.headers = list(headers or [])

    @classmethod
    def json(cls, data: Any, status: int = 200,
             headers: Optional[List[Tuple[str, str]]] = None) -> "Response":
        try:
            text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        except ValueError:
            # A number that is none got into an answer. A browser cannot read "NaN": the whole
            # page would stop working over one figure. It reads null.
            text = json.dumps(_finite(data), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        return cls(status, text, "application/json; charset=utf-8", headers)


class EventStream:
    """A long-lived text/event-stream response fed by an async generator."""

    def __init__(self, events: AsyncIterator[Tuple[str, Any]]):
        self.events = events


Handler = Callable[[Request], Awaitable[Union[Response, EventStream]]]


class BadRequest(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


async def _read_request(reader: asyncio.StreamReader, peer: str) -> Request:
    try:
        line = await reader.readline()
    except (ValueError, asyncio.LimitOverrunError):
        raise BadRequest(431, "request line too long") from None
    if not line:
        raise ConnectionError("closed")
    if len(line) > MAX_REQUEST_LINE or not line.endswith(b"\n"):
        raise BadRequest(431, "request line too long")
    match = _REQUEST_LINE.match(line.rstrip(b"\r\n"))
    if not match:
        raise BadRequest(400, "malformed request line")
    method = match.group(1).decode("ascii")
    target = match.group(2).decode("ascii", "replace")

    headers: Dict[str, str] = {}
    total = 0
    for _ in range(MAX_HEADERS + 1):
        try:
            line = await reader.readline()
        except (ValueError, asyncio.LimitOverrunError):
            raise BadRequest(431, "header too long") from None
        total += len(line)
        if total > MAX_HEADER_BYTES or not line.endswith(b"\n"):
            raise BadRequest(431, "headers too large")
        line = line.rstrip(b"\r\n")
        if not line:
            break
        if line[:1] in (b" ", b"\t"):
            raise BadRequest(400, "folded headers are not supported")
        name, sep, value = line.partition(b":")
        if not sep or not _HEADER_NAME.match(name):
            raise BadRequest(400, "malformed header")
        key = name.decode("ascii").lower()
        text = value.strip().decode("latin-1")
        if key in headers:
            if key in ("content-length", "host", "transfer-encoding"):
                raise BadRequest(400, "duplicate %s header" % key)
            text = headers[key] + ("; " if key == "cookie" else ", ") + text
        headers[key] = text
    else:
        raise BadRequest(431, "too many headers")

    if "transfer-encoding" in headers:
        raise BadRequest(501, "chunked requests are not supported")
    body = b""
    length_text = headers.get("content-length", "")
    if length_text:
        # isdigit() alone also says yes to "²" and the like, which int() then refuses
        if not (length_text.isascii() and length_text.isdigit()) or len(length_text) > 9:
            raise BadRequest(400, "malformed content-length")
        length = int(length_text)
        if length > MAX_BODY:
            raise BadRequest(413, "request body too large")
        if length:
            try:
                body = await reader.readexactly(length)
            except asyncio.IncompleteReadError:
                raise BadRequest(400, "request body cut short") from None
    elif method == "POST":
        raise BadRequest(400, "POST needs a content-length")

    # "//host/path" would be read as a host and a path: one address has one spelling here
    if target.startswith("//"):
        raise BadRequest(400, "malformed path")
    try:
        split = urllib.parse.urlsplit(target)
        path = urllib.parse.unquote(split.path)
        query = {key: values[-1] for key, values in urllib.parse.parse_qs(split.query, max_num_fields=64).items()}
    except ValueError:
        raise BadRequest(400, "malformed path") from None
    if "\0" in path or ".." in path.split("/") or "\\" in path or not path.startswith("/") or path.startswith("//"):
        raise BadRequest(400, "malformed path")
    return Request(method, path, query, headers, body, peer)


def _head(status: int, headers: List[Tuple[str, str]]) -> bytes:
    lines = ["HTTP/1.1 %d %s" % (status, _REASONS.get(status, "Status"))]
    for name, value in headers:
        clean = str(value).replace("\r", " ").replace("\n", " ")
        lines.append("%s: %s" % (name, clean))
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1", "replace")


def sse_event(name: str, data: Any) -> bytes:
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return ("event: %s\ndata: %s\n\n" % (name, text)).encode("utf-8")


class Server:
    def __init__(self, handler: Handler, base_headers: List[Tuple[str, str]]):
        self.handler = handler
        self.base_headers = base_headers
        self._server: Optional[asyncio.AbstractServer] = None
        self._tasks: set = set()
        self._peers: Dict[str, int] = {}        # open connections of each address that is not this machine
        self.address: Optional[Tuple[str, int]] = None

    async def start(self, host: str, port: int) -> None:
        self._server = await asyncio.start_server(
            self._client, host=host, port=port, limit=MAX_REQUEST_LINE, reuse_address=True)
        sockets = self._server.sockets or []
        if sockets:
            name = sockets[0].getsockname()
            self.address = (name[0], name[1])

    async def stop(self) -> None:
        if self._server is None:
            return
        self._server.close()
        for task in list(self._tasks):
            task.cancel()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self._server.wait_closed(), 3)
        self._server = None
        self.address = None

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        peername = writer.get_extra_info("peername")
        peer = str(peername[0]) if isinstance(peername, tuple) and peername else ""
        counted = bool(peer) and peer not in LOOPBACK
        if task is not None:
            self._tasks.add(task)
        if counted:
            self._peers[peer] = self._peers.get(peer, 0) + 1
        try:
            if len(self._tasks) > MAX_CONNECTIONS or (counted and self._peers[peer] > MAX_PER_PEER):
                await self._send(writer, Response(503, "busy"), False)
                return
            await self._serve_one(reader, writer)
        except (ConnectionError, asyncio.CancelledError, asyncio.TimeoutError):
            pass
        except Exception:
            import logging

            logging.getLogger("nijasc_tpm.web").exception("dashboard request failed")
        finally:
            # The connection counts until its socket is gone. Closing only asks for that: what
            # was not sent yet stays until the visitor reads it. One that does not is cut off.
            try:
                with contextlib.suppress(Exception):
                    writer.close()
                    await asyncio.wait_for(writer.wait_closed(), LINGER)
            finally:
                with contextlib.suppress(Exception):
                    writer.transport.abort()
                if counted:
                    left = self._peers.get(peer, 1) - 1
                    if left > 0:
                        self._peers[peer] = left
                    else:
                        self._peers.pop(peer, None)
                if task is not None:
                    self._tasks.discard(task)

    async def _serve_one(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peername = writer.get_extra_info("peername")
        peer = str(peername[0]) if isinstance(peername, tuple) and peername else ""
        try:
            request = await asyncio.wait_for(_read_request(reader, peer), READ_TIMEOUT)
        except asyncio.TimeoutError:
            await self._send(writer, Response(408, "timeout"), False)
            return
        except BadRequest as exc:
            await self._send(writer, Response(exc.status, str(exc)), False)
            return
        try:
            result = await self.handler(request)
        except BadRequest as exc:
            result = Response.json({"error": str(exc)}, exc.status)
        except (ConnectionError, asyncio.CancelledError, asyncio.TimeoutError):
            raise
        except Exception as exc:
            # Whatever a request manages to trip over: it gets an answer, and the log gets one
            # line. (A traceback per request would let anybody push the log's history out.)
            import logging

            logging.getLogger("nijasc_tpm.web").error(
                "dashboard request failed: %s %s: %s: %s", request.method, request.path[:80], type(exc).__name__, str(exc)[:200])
            result = Response.json({"error": "That request could not be handled."}, 500)
        head_only = request.method == "HEAD"
        # The request came in over HTTPS (the tunnel says so): the browser is told to use
        # nothing else for this address from now on. Over plain HTTP a browser ignores this.
        secure = request.headers.get("x-forwarded-proto", "").strip().lower() == "https"
        if isinstance(result, EventStream):
            await self._stream(reader, writer, result, secure)
        else:
            await self._send(writer, result, head_only, secure)

    async def _send(self, writer: asyncio.StreamWriter, response: Response, head_only: bool, secure: bool = False) -> None:
        headers = [("Content-Type", response.content_type),
                   ("Content-Length", str(len(response.body))),
                   ("Connection", "close")] + self.base_headers + response.headers
        # Nothing is kept by a browser or a proxy unless the answer itself says how long:
        # an answer that forgot to say must not be the one that ends up in a shared cache.
        if not any(name.lower() == "cache-control" for name, _ in headers):
            headers.append(("Cache-Control", "no-store"))
        if secure:
            headers.append(HSTS)
        writer.write(_head(response.status, headers))
        if not head_only:
            writer.write(response.body)
        await asyncio.wait_for(writer.drain(), 30)

    async def _stream(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                      stream: EventStream, secure: bool = False) -> None:
        headers = [("Content-Type", "text/event-stream; charset=utf-8"),
                   ("Cache-Control", "no-store"), ("X-Accel-Buffering", "no"),
                   ("Connection", "close")] + self.base_headers + ([HSTS] if secure else [])
        writer.write(_head(200, headers))
        await writer.drain()

        async def watch_disconnect() -> None:
            with contextlib.suppress(Exception):
                while await reader.read(1024):
                    pass

        gone = asyncio.ensure_future(watch_disconnect())
        events = stream.events
        try:
            while not gone.done():
                step = asyncio.ensure_future(events.__anext__())
                done, _pending = await asyncio.wait({step, gone}, return_when=asyncio.FIRST_COMPLETED)
                if step not in done:
                    step.cancel()
                    with contextlib.suppress(BaseException):
                        await step
                    break
                try:
                    name, data = step.result()
                except StopAsyncIteration:
                    break
                writer.write(b": keep-alive\n\n" if name == "" else sse_event(name, data))
                if writer.transport.get_write_buffer_size() > 2 * 1024 * 1024:
                    break  # the browser is not reading; drop it
                await asyncio.wait_for(writer.drain(), 30)
        finally:
            gone.cancel()
            aclose = getattr(events, "aclose", None)
            if aclose is not None:
                with contextlib.suppress(BaseException):
                    await aclose()

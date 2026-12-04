"""The local control channel between the CLI and the running supervisor.

A Unix socket inside the bot folder, readable only by its owner. Each
connection carries one JSON request and one JSON reply per line; "attach"
then keeps the connection open and streams TPM's console.
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import socket
import stat
import struct
from pathlib import Path
from typing import Any, Dict, Iterator, Optional, Tuple

from .paths import Paths

MAX_LINE = 64 * 1024
_SUN_PATH_LIMIT = 100


class ControlError(Exception):
    pass


class NotRunning(ControlError):
    pass


@contextlib.contextmanager
def _usable_address(path: Path) -> Iterator[str]:
    """Yield an address for ``path`` that fits the 108 byte limit of Unix sockets.

    Long paths are reached through /proc/self/fd/<dir>/<name> instead.
    """
    text = str(path)
    if len(os.fsencode(text)) <= _SUN_PATH_LIMIT:
        yield text
        return
    fd = os.open(str(path.parent), os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        yield "/proc/self/fd/%d/%s" % (fd, path.name)
    finally:
        os.close(fd)


def bind(path: Path) -> socket.socket:
    """Create the listening socket (owner-only). The caller must hold the lock."""
    with contextlib.suppress(FileNotFoundError):
        if stat.S_ISSOCK(os.lstat(str(path)).st_mode):
            os.unlink(str(path))
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old_umask = os.umask(0o177)
    try:
        with _usable_address(path) as address:
            sock.bind(address)
    except BaseException:
        sock.close()
        raise
    finally:
        os.umask(old_umask)
    with contextlib.suppress(OSError):
        os.chmod(str(path), 0o600)
    sock.listen(16)
    sock.setblocking(False)
    return sock


def peer_uid(sock: socket.socket) -> Optional[int]:
    try:
        creds = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    except (OSError, AttributeError):
        return None
    _pid, uid, _gid = struct.unpack("3i", creds)
    return uid


def connect(paths: Paths, timeout: float = 5.0) -> socket.socket:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        with _usable_address(paths.socket) as address:
            sock.connect(address)
    except FileNotFoundError:
        sock.close()
        raise NotRunning("the scheduler is not running") from None
    except ConnectionRefusedError:
        sock.close()
        raise NotRunning("the scheduler is not running") from None
    except PermissionError:
        sock.close()
        raise ControlError(
            "no permission to talk to the scheduler in %s (try with sudo)" % paths.home
        ) from None
    except OSError as exc:
        sock.close()
        if exc.errno in (errno.ENOENT, errno.ECONNREFUSED, errno.ENOTDIR):
            raise NotRunning("the scheduler is not running") from None
        raise ControlError("cannot reach the scheduler: %s" % (exc.strerror or exc)) from None
    return sock


def send_line(sock: socket.socket, obj: Dict[str, Any]) -> None:
    sock.sendall(json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n")


class LineReader:
    """Reads newline-delimited JSON objects from a socket."""

    def __init__(self, sock: socket.socket):
        self.sock = sock
        self.buffer = b""
        self.closed = False

    def feed(self) -> bool:
        """Read once from the socket; False when the other side closed it."""
        try:
            chunk = self.sock.recv(65536)
        except (BlockingIOError, InterruptedError):
            return True
        except socket.timeout:
            raise
        except OSError:
            chunk = b""
        if not chunk:
            self.closed = True
            return False
        self.buffer += chunk
        if len(self.buffer) > 8 * 1024 * 1024:
            raise ControlError("the scheduler sent too much data at once")
        return True

    def pop(self) -> Optional[Dict[str, Any]]:
        """Next complete object already received, if any."""
        while b"\n" in self.buffer:
            line, self.buffer = self.buffer.split(b"\n", 1)
            if not line.strip():
                continue
            try:
                obj = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                continue
            if isinstance(obj, dict):
                return obj
        return None

    def read(self) -> Optional[Dict[str, Any]]:
        """Block until one object arrives (None when the connection ends)."""
        while True:
            obj = self.pop()
            if obj is not None:
                return obj
            if not self.feed():
                return self.pop()


def request(paths: Paths, cmd: str, timeout: float = 10.0, **args: Any) -> Dict[str, Any]:
    """Send one command and return the reply. Raises NotRunning / ControlError."""
    sock = connect(paths, timeout)
    try:
        payload = {"cmd": cmd}
        payload.update(args)
        send_line(sock, payload)
        try:
            reply = LineReader(sock).read()
        except socket.timeout:
            raise ControlError("the scheduler did not answer in time") from None
    finally:
        sock.close()
    if reply is None:
        raise ControlError("the scheduler closed the connection without answering")
    if not reply.get("ok"):
        raise ControlError(str(reply.get("error") or "the scheduler refused the request"))
    return reply


def status(paths: Paths) -> Optional[Dict[str, Any]]:
    """The supervisor's status, or None when it is not running."""
    try:
        return request(paths, "status")
    except NotRunning:
        return None


def open_attach(paths: Paths, account: Optional[str] = None) -> Tuple[socket.socket, LineReader, Dict[str, Any]]:
    """Start streaming the console (of ``account``, where there are several). Returns the
    socket, a reader and the hello reply."""
    sock = connect(paths)
    try:
        send_line(sock, {"cmd": "attach", "account": account} if account else {"cmd": "attach"})
        reader = LineReader(sock)
        hello = reader.read()
    except BaseException:
        sock.close()
        raise
    if hello is None or not hello.get("ok"):
        sock.close()
        raise ControlError(str((hello or {}).get("error") or "could not attach to the console"))
    return sock, reader, hello

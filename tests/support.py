"""Shared helpers for the test-suite: a throwaway bot folder, a fake Discord,
a fake GitHub and a supervisor that runs inside the test."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import http.server
import io
import json
import os
import shutil
import socket
import sys
import tarfile
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

os.environ["NIJASC_TPM_TEST_MODE"] = "1"
os.environ["NIJASC_TPM_ALLOW_LOCAL_WEBHOOK"] = "1"

from nijasc_tpm import accounts, control, settings as settings_mod, supervisor as sup_mod, tpmconfig  # noqa: E402
from nijasc_tpm.paths import Paths  # noqa: E402

FAKE_TPM = REPO / "tests" / "fake_tpm.py"
ENTRY = REPO / "nijasc-tpm"

FAST_SETTINGS = {
    "restart_every": "off",
    "auto_update": False,
    "check_for_updates": False,
    "network_checks": False,
    "startup_timeout": "4s",
    "stall_timeout": "off",
    "kick_restart_delay": "0.5s",
    "other_location_delay": "1.5s",
    "max_backoff": "5s",
    "stop_timeout": "2s",
}


def scratch_root() -> Path:
    """Temp files go to $NIJASC_TPM_TEST_TMP when set (kept out of /tmp on request)."""
    base = os.environ.get("NIJASC_TPM_TEST_TMP")
    if base:
        Path(base).mkdir(parents=True, exist_ok=True)
        return Path(base)
    return Path(tempfile.gettempdir())


def make_home(prefix: str = "nt") -> Path:
    return Path(tempfile.mkdtemp(prefix=prefix + "-", dir=str(scratch_root())))


def install_fake_tpm(home: Path, version: str = "0.0.1") -> Path:
    """Put the stand-in TPM where the real program would be."""
    body = FAKE_TPM.read_text().split("\n", 1)[1]
    target = home / ("TPM-%s-linux" % version)
    target.write_text("#!%s\n%s" % (sys.executable, body))
    target.chmod(0o700)
    return target


def write_scenario(home: Path, *runs: str) -> None:
    (home / "fake-scenario.txt").write_text("\n".join(runs) + "\n")


def runs(home: Path) -> List[Dict[str, Any]]:
    try:
        return [json.loads(line) for line in (home / "fake-runs.log").read_text().splitlines()]
    except OSError:
        return []


def configure(home: Path, igns: Optional[List[str]] = None, settings: Optional[Dict[str, Any]] = None,
              tpm: Optional[Dict[str, Any]] = None) -> Paths:
    paths = Paths(home)
    paths.ensure()
    config: Dict[str, Any] = {"igns": ["Notch"] if igns is None else igns, "discordID": "", "webhook": "",
                              "session": "11111111-2222-3333-4444-555555555555"}
    config.update(tpm or {})
    if igns != []:
        tpmconfig.write(paths.tpm_config, config)
    values = dict(FAST_SETTINGS)
    values.update(settings or {})
    settings_mod.save(paths.settings, values)
    return paths


def add_account(paths: Paths, name: str, *runs: str, tpm: Optional[Dict[str, Any]] = None) -> Paths:
    """One more account next to the first: its folder, modelled on the first one's config, and
    what its stand-in TPM does. Returns where it lives."""
    template = tpmconfig.read_or_empty(paths.tpm_config)
    template.update(tpm or {})
    mine = accounts.account_paths(paths, accounts.create(paths, name, template))
    write_scenario(mine.home, *(runs or ("try:%s; in:%s; chat" % (name, name),)))
    return mine


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def wait_for(predicate: Callable[[], Any], timeout: float = 10.0, what: str = "condition") -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        await asyncio.sleep(0.03)
    raise AssertionError("timed out after %.0fs waiting for %s" % (timeout, what))


def wait_blocking(predicate: Callable[[], Any], timeout: float = 15.0, what: str = "condition") -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError("timed out after %.0fs waiting for %s" % (timeout, what))


class RunningSupervisor:
    """A supervisor running inside the test's event loop."""

    def __init__(self, paths: Paths, **tunables: Any):
        self.paths = paths
        self.sup = sup_mod.Supervisor(paths, echo=False)
        self.sup.base_backoff = 0.2
        for key, value in tunables.items():
            setattr(self.sup, key, value)
        self.task: Optional["asyncio.Task[int]"] = None

    async def __aenter__(self) -> "RunningSupervisor":
        self.task = asyncio.get_running_loop().create_task(self.sup.run())
        await wait_for(lambda: self.paths.socket.exists() or self.task.done(), 10, "the control socket")
        if self.task.done():
            self.task.result()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        assert self.task is not None
        self.sup._request_shutdown("test finished")
        try:
            await asyncio.wait_for(self.task, 20)
        except asyncio.TimeoutError:
            self.task.cancel()
            raise AssertionError("the supervisor did not stop")

    async def state(self, wanted: str, timeout: float = 10.0) -> None:
        await wait_for(lambda: self.sup.state == wanted, timeout, "state %r (now %r: %s)" % (
            wanted, self.sup.state, self.sup.state_detail))

    async def starts(self, count: int, timeout: float = 15.0) -> None:
        await wait_for(lambda: self.sup.stats["starts"] >= count, timeout, "%d starts (have %d)" % (
            count, self.sup.stats["starts"]))


def cleanup(home: Path) -> None:
    shutil.rmtree(str(home), ignore_errors=True)


# ---------------------------------------------------------------------------
# fake Discord
# ---------------------------------------------------------------------------


class FakeDiscord:
    """Accepts webhook posts and edits; can be told to fail."""

    def __init__(self) -> None:
        self.requests: List[Dict[str, Any]] = []
        self.fail_next: List[Tuple[int, Dict[str, Any]]] = []
        self.missing_messages: set = set()
        self.every_message_missing = False      # every edit finds its message deleted
        self._ids = 1000
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def _reply(self, status: int, payload: Any, headers: Optional[Dict[str, str]] = None) -> None:
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(body)

            def _handle(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw) if raw else None
                except ValueError:
                    body = None
                record = {"method": method, "path": self.path, "body": body,
                          "agent": self.headers.get("User-Agent", "")}
                outer.requests.append(record)
                if outer.fail_next:
                    status, payload = outer.fail_next.pop(0)
                    record["failed"] = status
                    self._reply(status, payload)
                    return
                if method == "GET":
                    self._reply(200, {"name": "Captain Hook", "id": "1"})
                    return
                if method == "PATCH":
                    message_id = self.path.split("?")[0].rsplit("/", 1)[-1]
                    if outer.every_message_missing or message_id in outer.missing_messages:
                        self._reply(404, {"message": "Unknown Message", "code": 10008})
                        return
                    self._reply(200, {"id": message_id})
                    return
                outer._ids += 1
                record["id"] = str(outer._ids)
                self._reply(200, {"id": str(outer._ids)})

            def do_POST(self) -> None:  # noqa: N802
                self._handle("POST")

            def do_PATCH(self) -> None:  # noqa: N802
                self._handle("PATCH")

            def do_GET(self) -> None:  # noqa: N802
                self._handle("GET")

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.url = "http://127.0.0.1:%d/api/webhooks/123456789012345678/test-token_ABC" % self.port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def titles(self) -> List[str]:
        """Titles of everything delivered, in order ("edit:" marks an edited message)."""
        found = []
        for request in self.requests:
            if request.get("failed") or request["method"] == "GET" or not request.get("body"):
                continue
            embeds = request["body"].get("embeds") or [{}]
            prefix = "edit:" if request["method"] == "PATCH" else ""
            found.append(prefix + str(embeds[0].get("title")))
        return found

    def bodies(self) -> List[Dict[str, Any]]:
        return [r["body"] for r in self.requests if r.get("body") and not r.get("failed")]


# ---------------------------------------------------------------------------
# fake GitHub releases
# ---------------------------------------------------------------------------


class FakeGitHub:
    """Serves a 'latest release' document and its asset."""

    def __init__(self, asset_name: str = "TPM-rewrite-linux") -> None:
        self.asset_name = asset_name
        self.version = "1.2.3"
        self.content = ("#!%s\n" % sys.executable + FAKE_TPM.read_text().split("\n", 1)[1]).encode()
        self.digest: Optional[str] = None      # None = the real one, "" = omit, text = override
        self.size_override: Optional[int] = None
        self.truncate_to: Optional[int] = None
        self.api_status = 200
        self.api_calls = 0
        self.conditional_hits = 0
        self.downloads = 0
        self.url_override: Optional[str] = None
        # Releases published after the main one (newest first). With any here, the answer is
        # GitHub's list of releases instead of its single "latest" document.
        self.newer: List[Dict[str, Any]] = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def do_GET(self) -> None:  # noqa: N802
                if self.path.startswith("/latest"):
                    outer.api_calls += 1
                    if outer.api_status != 200:
                        self.send_response(outer.api_status)
                        self.end_headers()
                        return
                    digest = outer.digest if outer.digest is not None else \
                        "sha256:" + hashlib.sha256(outer.content).hexdigest()
                    asset = {
                        "name": outer.asset_name,
                        "size": outer.size_override if outer.size_override is not None else len(outer.content),
                        "browser_download_url": outer.url_override or
                        "http://127.0.0.1:%d/download/%s" % (outer.port, outer.asset_name),
                    }
                    if digest:
                        asset["digest"] = digest
                    main = {"tag_name": outer.version, "assets": [asset]}
                    body = json.dumps(outer.newer + [main] if outer.newer else main).encode()
                    etag = '"%s"' % hashlib.sha1(body).hexdigest()      # changes whenever the answer does
                    if self.headers.get("If-None-Match") == etag:
                        outer.conditional_hits += 1
                        self.send_response(304)
                        self.end_headers()
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("ETag", etag)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path.startswith("/download/"):
                    outer.downloads += 1
                    data = outer.content if outer.truncate_to is None else outer.content[: outer.truncate_to]
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                else:
                    self.send_response(404)
                    self.end_headers()

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.api = "http://127.0.0.1:%d/latest" % self.port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


# ---------------------------------------------------------------------------
# fake GitHub releases of nijasc-tpm itself
# ---------------------------------------------------------------------------

PROGRAM_FILES = ("nijasc-tpm", "LICENSE", "README.md", "install.sh")


def program_archive(version: Optional[str] = None, *, broken: bool = False, top: str = "nijasc-tpm-src") -> bytes:
    """The program as a release archive, optionally claiming another version."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        files = sorted(list((REPO / "nijasc_tpm").rglob("*")) + [REPO / name for name in PROGRAM_FILES])
        for path in files:
            if "__pycache__" in path.parts or not path.is_file():
                continue
            data = path.read_bytes()
            relative = str(path.relative_to(REPO))
            if version and relative == "nijasc_tpm/__init__.py":
                lines = data.decode().splitlines()
                lines = ['__version__ = "%s"' % version if line.startswith("__version__") else line for line in lines]
                data = ("\n".join(lines) + "\n").encode()
            if broken and path.name == "cli.py":
                data = b"def broken(:\n"
            info = tarfile.TarInfo("%s/%s" % (top, relative))
            info.size = len(data)
            info.mode = 0o755 if os.access(str(path), os.X_OK) else 0o644
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


class FakeReleases:
    """GitHub's list of nijasc-tpm releases, each with its downloadable archive."""

    def __init__(self) -> None:
        self.releases: List[Dict[str, Any]] = []
        self.archives: Dict[str, bytes] = {}
        self.status = 200
        self.api_calls = 0
        self.downloads = 0
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def _send(self, status: int, body: bytes, kind: str) -> None:
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                if self.path.startswith("/releases") or self.path.startswith("/latest"):
                    outer.api_calls += 1
                    if outer.status != 200:
                        self._send(outer.status, b"{}", "application/json")
                        return
                    if self.path.startswith("/latest"):
                        stable = [r for r in outer.releases if not r.get("draft") and not r.get("prerelease")]
                        if not stable:
                            self._send(404, b"{}", "application/json")
                            return
                        self._send(200, json.dumps(stable[0]).encode(), "application/json")
                    else:
                        self._send(200, json.dumps(outer.releases).encode(), "application/json")
                elif self.path.startswith("/download/"):
                    outer.downloads += 1
                    data = outer.archives.get(self.path.split("/")[2])
                    if data is None:
                        self._send(404, b"", "text/plain")
                    else:
                        self._send(200, data, "application/octet-stream")
                else:
                    self._send(404, b"", "text/plain")

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.api = "http://127.0.0.1:%d/releases" % self.port
        self.latest_api = "http://127.0.0.1:%d/latest" % self.port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def add(self, version: str, notes: str = "", *, archive: Optional[bytes] = None, asset: bool = True,
            digest: Optional[str] = None, url: Optional[str] = None, **flags: Any) -> None:
        """Publish a release (it becomes the first entry, as on GitHub)."""
        data = program_archive(version) if archive is None else archive
        self.archives[version] = data
        release: Dict[str, Any] = {
            "tag_name": "v" + version, "body": notes, "published_at": "2026-12-05T10:00:00Z",
            "html_url": "https://github.com/nijasc/TPM-Scheduler/releases/tag/v" + version,
            "draft": False, "prerelease": False, "assets": []}
        release.update(flags)
        if asset:
            entry = {"name": "nijasc-tpm.tar.gz", "size": len(data),
                     "browser_download_url": url or "http://127.0.0.1:%d/download/%s/nijasc-tpm.tar.gz" % (self.port, version)}
            checksum = "sha256:" + hashlib.sha256(data).hexdigest() if digest is None else digest
            if checksum:
                entry["digest"] = checksum
            release["assets"].append(entry)
        self.releases.insert(0, release)

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


# ---------------------------------------------------------------------------
# a stand-in for a Minecraft server (its server-list ping) and for any TCP service
# ---------------------------------------------------------------------------


class FakeMinecraft:
    """Answers the server-list ping the way a Minecraft server does."""

    def __init__(self) -> None:
        import socketserver

        self.pings = 0
        self.delay = 0.0            # seconds before the ping is echoed
        self.garbage = False        # answer the ping with something else
        outer = self

        def read_exact(sock: socket.socket, count: int) -> bytes:
            data = b""
            while len(data) < count:
                chunk = sock.recv(count - len(data))
                if not chunk:
                    raise ConnectionError("closed")
                data += chunk
            return data

        def read_packet(sock: socket.socket) -> bytes:
            length, shift = 0, 0
            while True:
                byte = read_exact(sock, 1)[0]
                length |= (byte & 0x7F) << shift
                shift += 7
                if not byte & 0x80:
                    break
            return read_exact(sock, length)

        def varint(value: int) -> bytes:
            out = bytearray()
            while True:
                byte = value & 0x7F
                value >>= 7
                out.append(byte | (0x80 if value else 0))
                if not value:
                    return bytes(out)

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                sock = self.request
                try:
                    handshake = read_packet(sock)
                    assert handshake[0] == 0 and handshake[-1] == 1, handshake      # "status" is asked for
                    assert read_packet(sock) == b"\x00"
                    status = json.dumps({"version": {"name": "fake", "protocol": 47}, "players": {"max": 1, "online": 0},
                                         "description": "x" * 300}).encode()
                    body = b"\x00" + varint(len(status)) + status
                    sock.sendall(varint(len(body)) + body)
                    ping = read_packet(sock)
                    outer.pings += 1
                    time.sleep(outer.delay)
                    answer = b"\x01nonsense" if outer.garbage else ping
                    sock.sendall(varint(len(answer)) + answer)
                except (ConnectionError, OSError, AssertionError, IndexError):
                    pass

        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.target = "127.0.0.1:%d" % self.port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class FakeTcp:
    """Accepts connections and does nothing else (what a connect-time check needs)."""

    def __init__(self) -> None:
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        self.target = "127.0.0.1:%d" % self.port

    def close(self) -> None:
        self.sock.close()


NOTES = """## [9.1.0](https://github.com/nijasc/TPM-Scheduler/compare/v9.0.0...v9.1.0) (2026-12-05)


### Features

* **dashboard:** tunnel settings in the browser ([abc1234](https://github.com/nijasc/TPM-Scheduler/commit/abc1234def))
* one-click update ([#12](https://github.com/nijasc/TPM-Scheduler/issues/12)) ([0123abc](https://github.com/x/y/commit/0123abc))


### Bug Fixes

* stop when Hypixel wants a newer `Minecraft` version
"""


@contextlib.contextmanager
def env(**values: Optional[str]):
    saved = {key: os.environ.get(key) for key in values}
    try:
        for key, value in values.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


# ---------------------------------------------------------------------------
# running the real command, with and without a terminal
# ---------------------------------------------------------------------------


def cli_env(fake_home: Path, **extra: str) -> Dict[str, str]:
    """Environment for running the real `nijasc-tpm` command in isolation."""
    keep = {key: value for key, value in os.environ.items()
            if key in ("PATH", "LANG", "LC_ALL", "TERM", "NIJASC_TPM_TEST_TMP")}
    keep.update({
        "HOME": str(fake_home), "NIJASC_TPM_TEST_MODE": "1", "NIJASC_TPM_ALLOW_LOCAL_WEBHOOK": "1",
        "NO_COLOR": "1", "LANG": "C.UTF-8", "PYTHONIOENCODING": "utf-8", "COLUMNS": "200",
    })
    keep.update(extra)
    return keep


def run_cli(args: List[str], environment: Dict[str, str], cwd: Optional[Path] = None,
            timeout: float = 90.0, stdin: Optional[str] = None) -> "subprocess.CompletedProcess[str]":
    import subprocess

    return subprocess.run(
        [sys.executable, "-I", str(ENTRY)] + args, env=environment, cwd=str(cwd) if cwd else None,
        input=stdin, stdin=None if stdin is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, timeout=timeout)


class Terminal:
    """Runs a command on a pseudo-terminal and answers its questions."""

    def __init__(self, argv: List[str], environment: Dict[str, str], cwd: Optional[Path] = None):
        import pty
        import subprocess

        self.master, slave = pty.openpty()
        self.proc = subprocess.Popen(argv, env=environment, cwd=str(cwd) if cwd else None,
                                     stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
        os.close(slave)
        os.set_blocking(self.master, False)
        self.output = ""
        self._seen = 0

    def _pump(self) -> None:
        import select

        ready, _, _ = select.select([self.master], [], [], 0.05)
        if not ready:
            return
        try:
            data = os.read(self.master, 65536)
        except OSError:
            return
        self.output += data.decode("utf-8", "replace")

    def expect(self, text: str, timeout: float = 30.0) -> None:
        """Wait until ``text`` shows up after everything matched so far."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self._pump()
            index = self.output.find(text, self._seen)
            if index >= 0:
                self._seen = index + len(text)
                return
            if self.proc.poll() is not None:
                self._pump()
                if self.output.find(text, self._seen) >= 0:
                    self._seen = self.output.find(text, self._seen) + len(text)
                    return
                break
        raise AssertionError("never saw %r. Output so far:\n%s" % (text, self.output[-3000:]))

    def send(self, text: str) -> None:
        os.write(self.master, (text + "\n").encode())

    def answer(self, question: str, reply: str, timeout: float = 30.0) -> None:
        self.expect(question, timeout)
        time.sleep(0.05)
        self.send(reply)

    def finish(self, timeout: float = 60.0) -> int:
        deadline = time.monotonic() + timeout
        while self.proc.poll() is None and time.monotonic() < deadline:
            self._pump()
        if self.proc.poll() is None:
            self.proc.kill()
            raise AssertionError("the command did not finish. Output so far:\n%s" % self.output[-3000:])
        for _ in range(5):
            self._pump()
        return self.proc.returncode

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()
        try:
            os.close(self.master)
        except OSError:
            pass


def stop_scheduler(home: Path, timeout: float = 20.0) -> None:
    """Make sure no background scheduler is left behind by a test."""
    paths = Paths(home)
    try:
        control.request(paths, "stop")
    except control.ControlError:
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if control.status(paths) is None:
                return
        except control.ControlError:
            return
        time.sleep(0.1)


def panel_data(name: str = "Notch", at: Optional[float] = None, **changes: Any) -> Dict[str, Any]:
    """What TPM writes into SavedData/panel-<name>.json (tpm/TPM-bot/Panel.js)."""
    stamp = int(time.time() if at is None else at)

    def item(slot: int, kind: str, title: str, color: str, tag: str, uuid: str = "", count: int = 1, **more: Any) -> Dict[str, Any]:
        entry: Dict[str, Any] = {"slot": slot, "kind": kind, "name": title, "color": color, "count": count,
                                 "tag": tag, "icon": tag, "uuid": uuid}
        entry.update(more)
        return entry

    data: Dict[str, Any] = {
        "v": 1, "name": name, "at": stamp, "purse": 87322384,
        "slots": {"used": 3, "max": 14, "relist": True},
        "inventory": {"at": stamp, "items": [
            item(9, "diamond_sword", "Hyperion", "6", "HYPERION", "aaaa1111-2222-3333-4444-555566667777", keep="", value=880000000),
            item(10, "paper", "Enchanted Paper", "f", "ENCHANTED_PAPER", count=16, keep="a stack (sell it by hand)", value=500),
            item(12, "golden_axe", "Treecapitator", "5", "TREECAPITATOR_AXE", "cccc1111-2222-3333-4444-555566667777", keep="", value=None,
                 priced=False),
            item(44, "nether_star", "SkyBlock Menu (Click)", "a", "SKYBLOCK_MENU", keep="the bot needs it", value=None),
        ]},
        "auctions": {"at": stamp, "items": [
            item(10, "diamond_sword", "Hyperion", "6", "HYPERION", "dddd1111-2222-3333-4444-555566667777",
                 status="active", price=1250000, bin=True, ends=stamp + 3600, buyer="",
                 paid=1000000, since=stamp - 7200, cuts=1, cut=1212500, hold=""),
            item(11, "golden_axe", "Treecapitator", "5", "TREECAPITATOR_AXE", "eeee1111-2222-3333-4444-555566667777",
                 status="sold", price=900000, bin=True, ends=None, buyer="Someone"),
            item(12, "bow", "Terminator", "6", "TERMINATOR", "ffff1111-2222-3333-4444-555566667777",
                 status="expired", price=2000000, bin=True, ends=None, buyer=""),
        ]},
        "cofl": {"at": stamp, "settings": {
            "main": {"minProfit": 500000, "minProfitPercent": 5, "finders": "Sniper, Sniper (median)",
                     "publishedAs": "GodflipperBETA", "onlyBin": True},
            "mod": {"justProfit": True, "maxItemsInInventory": 1}, "visibility": {"cost": True}, "filters": {},
            "whitelist": {"count": 1, "items": [{"tag": "HYPERION", "name": "Hyperion", "filter": {"Stars": "5"}}]},
            "blacklist": {"count": 250, "items": [{"tag": "JUNK", "name": "", "filter": {}}]},
        }},
        "note": {"at": stamp, "text": "Looked at the auction house: 3 auctions.", "ok": True},
        "cuts": {"afterHours": 24, "percent": 3, "maxCuts": 3, "allowLoss": False},
    }
    if name != "Notch":
        # Another account has other items: no two items in the game share an id. (The first
        # eight characters, which the dashboard's keys are made of, stay as they are.)
        import zlib

        tail = "%04x" % (zlib.crc32(name.encode("utf-8")) & 0xffff)
        for item in data["inventory"]["items"] + data["auctions"]["items"]:
            if item["uuid"]:
                item["uuid"] = item["uuid"][:-4] + tail
    data.update(changes)
    return data


def screen_data(name: str = "Notch", at: Optional[float] = None, **changes: Any) -> Dict[str, Any]:
    """What TPM writes into SavedData/screen-<name>.json (tpm/TPM-bot/Screen.js): the bot on
    its island with the auction house open."""
    stamp = int(time.time() if at is None else at)

    def item(slot: int, kind: str, title: str, color: str = "", tag: str = "", count: int = 1) -> Dict[str, Any]:
        return {"slot": slot, "kind": kind, "name": title, "color": color, "count": count, "tag": tag, "icon": tag}

    data: Dict[str, Any] = {
        "v": 1, "name": name, "at": stamp, "state": "", "health": 20, "food": 20, "held": 0,
        "position": {"x": 8.5, "y": 100, "z": 41.5},
        "scoreboard": {"title": "§e§lSKYBLOCK", "lines": [
            "§712/04/26 §8m184AT", "", "§fLate Winter 12th", "§78:40pm", " §7⏣ §aYour Island", "",
            "§fPurse: §687,322,384", "§fBits: §b1,000", "", "§ewww.hypixel.net"]},
        "chat": ["§b[MVP§c+§b] Someone§f: hello", "§6[Auction] §aBuyer §ebought §fHyperion §efor §61,250,000 coins §lCLICK",
                 "§6[§bTPM§6] §3Looked at the auction house: 3 auctions."],
        "bar": "§c2,345/2,345❤     §a1,050§a❈ Defense     §b1,200/1,200✎ Mana",
        "window": {"title": "Auction House", "size": 54, "items": [
            item(11, "gold_block", "Auctions Browser", "a"), item(13, "golden_horse_armor", "Manage Auctions", "a"),
            item(15, "golden_carrot", "Create Auction", "a"), item(49, "barrier", "Close", "c")]},
        "inventory": [item(9, "paper", "Enchanted Paper", "f", "ENCHANTED_PAPER", 16), item(36, "diamond_sword", "Hyperion", "6", "HYPERION"),
                      item(44, "nether_star", "SkyBlock Menu (Click)", "a", "SKYBLOCK_MENU")],
    }
    data.update(changes)
    return data


def write_screen(paths: Paths, name: str = "Notch", **changes: Any) -> Path:
    paths.saved_data.mkdir(parents=True, exist_ok=True)
    path = paths.saved_data / ("screen-%s.json" % name)
    path.write_text(json.dumps(screen_data(name, **changes)), encoding="utf-8")
    return path


def write_panel(paths: Paths, name: str = "Notch", **changes: Any) -> Path:
    paths.saved_data.mkdir(parents=True, exist_ok=True)
    path = paths.saved_data / ("panel-%s.json" % name)
    path.write_text(json.dumps(panel_data(name, **changes)), encoding="utf-8")
    return path


def cbor_encode(value: Any) -> bytes:
    """As much of CBOR as an authenticator writes: whole numbers, bytes, text, lists, maps."""
    def head(major: int, number: int) -> bytes:
        if number < 24:
            return bytes([major << 5 | number])
        for info, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
            if number < 1 << (8 * size):
                return bytes([major << 5 | info]) + number.to_bytes(size, "big")
        raise ValueError("too large")

    if isinstance(value, bool):
        return bytes([0xf5 if value else 0xf4])
    if isinstance(value, int):
        return head(0, value) if value >= 0 else head(1, -1 - value)
    if isinstance(value, bytes):
        return head(2, len(value)) + value
    if isinstance(value, str):
        return head(3, len(value.encode("utf-8"))) + value.encode("utf-8")
    if isinstance(value, list):
        return head(4, len(value)) + b"".join(cbor_encode(item) for item in value)
    if isinstance(value, dict):
        return head(5, len(value)) + b"".join(cbor_encode(key) + cbor_encode(item) for key, item in value.items())
    raise ValueError("cannot be written: %r" % (value,))


class Passkey:
    """A stand-in for the phone, computer or security key that holds a passkey: it makes a key
    pair (ES256) and signs with it the way an authenticator does. ``create`` and ``get`` take
    what the dashboard hands to the browser and return what its page then sends back."""

    def __init__(self, secret: int = 0xC9AFA9D845BA75166B5C215767B1D6934E50C3DB36E89B127B8A622B120F6721,
                 ident: bytes = b"passkey-number-one", counts: bool = False, verifies: bool = True):
        from nijasc_tpm import webauthn

        self.webauthn = webauthn
        self.secret, self.ident, self.counts, self.verifies = secret, ident, counts, verifies
        self.public = webauthn._times(secret, webauthn._G)
        self.count = 0
        self.present = True

    def sign(self, message: bytes) -> bytes:
        """An ECDSA signature over ``message``, as it is written (ASN.1)."""
        import hashlib

        w = self.webauthn
        digest = int.from_bytes(hashlib.sha256(message).digest(), "big")
        nonce = int.from_bytes(hashlib.sha256(b"nonce" + self.secret.to_bytes(32, "big") + message).digest(), "big") % (w._N - 1) + 1
        r = w._times(nonce, w._G)[0] % w._N
        s = pow(nonce, -1, w._N) * (digest + r * self.secret) % w._N

        def integer(number: int) -> bytes:
            raw = number.to_bytes((number.bit_length() + 8) // 8, "big")
            return b"\x02" + bytes([len(raw)]) + raw

        body = integer(r) + integer(s)
        return b"\x30" + bytes([len(body)]) + body

    def device(self, rp: str, made: bool = False) -> bytes:
        """What the device says about itself ("authenticator data")."""
        import hashlib

        if self.counts:
            self.count += 1
        flags = (0x01 if self.present else 0) | (0x04 if self.verifies else 0) | (0x40 if made else 0)
        data = hashlib.sha256(rp.encode()).digest() + bytes([flags]) + self.count.to_bytes(4, "big")
        if made:
            x, y = self.public
            key = cbor_encode({1: 2, 3: -7, -1: 1, -2: x.to_bytes(32, "big"), -3: y.to_bytes(32, "big")})
            data += bytes(16) + len(self.ident).to_bytes(2, "big") + self.ident + key
        return data

    @staticmethod
    def client(kind: str, challenge: str, origin: str, **more: Any) -> bytes:
        """The browser's account of what it asked for ("client data")."""
        return json.dumps(dict({"type": kind, "challenge": challenge, "origin": origin, "crossOrigin": False}, **more)).encode()

    def create(self, options: Dict[str, Any], origin: str) -> Dict[str, str]:
        public = options["publicKey"]
        made = cbor_encode({"fmt": "none", "attStmt": {}, "authData": self.device(public["rp"]["id"], made=True)})
        return {"client": self.webauthn.b64e(self.client("webauthn.create", public["challenge"], origin)),
                "attestation": self.webauthn.b64e(made)}

    def get(self, options: Dict[str, Any], origin: str) -> Dict[str, str]:
        import hashlib

        public = options["publicKey"]
        client = self.client("webauthn.get", public["challenge"], origin)
        device = self.device(public["rpId"])
        b64e = self.webauthn.b64e
        return {"id": b64e(self.ident), "client": b64e(client), "device": b64e(device),
                "signature": b64e(self.sign(device + hashlib.sha256(client).digest()))}

"""Shared helpers for the test-suite: a throwaway bot folder, a fake Discord,
a fake GitHub and a supervisor that runs inside the test."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import http.server
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

os.environ["NIJASC_TPM_TEST_MODE"] = "1"
os.environ["NIJASC_TPM_ALLOW_LOCAL_WEBHOOK"] = "1"

from nijasc_tpm import control, settings as settings_mod, supervisor as sup_mod, tpmconfig  # noqa: E402
from nijasc_tpm.paths import Paths  # noqa: E402

FAKE_TPM = REPO / "tests" / "fake_tpm.py"
ENTRY = REPO / "nijasc-tpm"

FAST_SETTINGS = {
    "restart_every": "off",
    "auto_update": False,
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
                    if message_id in outer.missing_messages:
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
                    body = json.dumps({"tag_name": outer.version, "assets": [asset]}).encode()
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

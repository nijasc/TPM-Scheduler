"""Cloudflare Tunnel for the dashboard.

The dashboard only listens on this machine. ``cloudflared`` makes it reachable
from outside by connecting *out* to Cloudflare: no open ports, and Cloudflare
provides HTTPS. Three ways to use it:

* quick  - a random https://….trycloudflare.com address, no account needed
           (it changes every time cloudflared starts)
* domain - your own hostname; authorised once in the browser
* token  - a tunnel you created in the Cloudflare dashboard (paste its token)

``cloudflared`` is downloaded from Cloudflare's GitHub releases (checksum
verified) into the bot folder and run by the supervisor.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import json
import logging
import os
import platform
import re
import signal
import time
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from . import updater
from .fsutil import atomic_write
from .paths import Paths
from .settings import Settings

log = logging.getLogger("nijasc_tpm.tunnel")

OFF, STARTING, RUNNING, ERROR = "off", "starting", "running", "error"

_QUICK_URL = re.compile(r"https://[a-z0-9][a-z0-9-]{3,80}\.trycloudflare\.com")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_TOKEN = re.compile(r"^[A-Za-z0-9_\-+/=.]{40,4000}$")
_LOGIN_URL = re.compile(r"https://dash\.cloudflare\.com/argotunnel\?\S+")


def _asset() -> str:
    machine = platform.machine().lower()
    return "cloudflared-linux-arm64" if machine in ("aarch64", "arm64") else "cloudflared-linux-amd64"


SOURCE = updater.Source("cloudflare/cloudflared", _asset(), "NIJASC_TPM_CLOUDFLARED_API")


def secrets_path(paths: Paths) -> Path:
    return paths.runtime / "web.json"


def load_secrets(paths: Paths) -> Dict[str, Any]:
    try:
        data = json.loads(secrets_path(paths).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_secrets(paths: Paths, data: Dict[str, Any]) -> None:
    paths.ensure()
    atomic_write(secrets_path(paths), json.dumps(data, indent=2), 0o600)


def update_secrets(paths: Paths, **changes: Any) -> Dict[str, Any]:
    data = load_secrets(paths)
    for key, value in changes.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    save_secrets(paths, data)
    return data


def cloudflared_dir(paths: Paths) -> Path:
    return paths.home / ".cloudflared"


def cloudflared_path(paths: Paths) -> Path:
    override = os.environ.get("NIJASC_TPM_CLOUDFLARED_BIN")
    if override and os.environ.get("NIJASC_TPM_TEST_MODE") == "1":
        return Path(override)
    return paths.runtime / "bin" / "cloudflared"


def ensure_cloudflared(paths: Paths, progress: Optional[updater.Progress] = None,
                       auto_update: bool = True) -> Path:
    """Make sure cloudflared is there (and at most a day behind the newest release)."""
    dest = cloudflared_path(paths)
    if os.environ.get("NIJASC_TPM_CLOUDFLARED_BIN") and os.environ.get("NIJASC_TPM_TEST_MODE") == "1":
        return dest
    version_file = dest.with_name("cloudflared.version")
    have = dest.is_file()
    try:
        release = updater.fetch_latest(
            paths.runtime / "cloudflared-release.json", source=SOURCE, max_age=86400)
    except updater.UpdateError:
        if have:
            return dest
        raise
    current = ""
    with contextlib.suppress(OSError):
        current = version_file.read_text(encoding="utf-8").strip()
    if have and (current == release.version or not auto_update):
        return dest
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        updater.download_to(release, dest, progress, source=SOURCE)
    except updater.UpdateError:
        if have:
            return dest
        raise
    with contextlib.suppress(OSError):
        atomic_write(version_file, release.version + "\n", 0o600)
    return dest


def child_env(paths: Paths, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    env = {
        key: value for key, value in os.environ.items()
        if not key.startswith(("NIJASC_TPM_", "WATCHDOG_", "TUNNEL_"))
        and key not in ("NOTIFY_SOCKET", "LISTEN_FDS", "LISTEN_PID")
    }
    env["HOME"] = str(paths.home)  # so ~/.cloudflared is inside the bot folder
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    if extra:
        env.update(extra)
    return env


def valid_token(token: str) -> bool:
    return bool(_TOKEN.match(token.strip()))


def render_config(tunnel_id: str, credentials: Path, hostname: str, port: int) -> str:
    """config for a tunnel on your own domain (kept out of config.yml on purpose:
    cloudflared refuses to open quick tunnels when ~/.cloudflared/config.yml exists)."""
    if not _UUID.match(tunnel_id):
        raise ValueError("invalid tunnel id")
    if not re.match(r"^[a-z0-9.-]{4,253}$", hostname):
        raise ValueError("invalid hostname")
    return (
        "# Written by nijasc-tpm. Changes are overwritten.\n"
        "tunnel: %s\n"
        "credentials-file: %s\n"
        "ingress:\n"
        "  - hostname: %s\n"
        "    service: http://127.0.0.1:%d\n"
        "  - service: http_status:404\n"
    ) % (tunnel_id, json.dumps(str(credentials)), hostname, int(port))


class Plan:
    """What should be running, derived from settings and saved secrets."""

    def __init__(self, mode: str = OFF, port: int = 0, hostname: str = "", token: str = "",
                 tunnel_id: str = "", problem: str = ""):
        self.mode = mode
        self.port = port
        self.hostname = hostname
        self.token = token
        self.tunnel_id = tunnel_id
        self.problem = problem

    def key(self) -> Tuple[Any, ...]:
        return (self.mode, self.port, self.hostname, self.token, self.tunnel_id, self.problem)


def make_plan(paths: Paths, settings: Settings) -> Plan:
    mode = str(settings["tunnel"])
    if not settings["web_enabled"] or mode == "off":
        return Plan()
    port = int(settings["web_port"])
    hostname = str(settings["tunnel_hostname"])
    secrets = load_secrets(paths)
    if mode == "quick":
        return Plan("quick", port)
    if mode == "token":
        token = str(secrets.get("tunnel_token") or "")
        if not valid_token(token):
            return Plan("token", port, hostname, problem="no tunnel token is saved; run: nijasc-tpm web tunnel")
        return Plan("token", port, hostname, token=token)
    tunnel_id = str(secrets.get("tunnel_id") or "")
    if not _UUID.match(tunnel_id) or not hostname:
        return Plan("domain", port, hostname, problem="the tunnel is not set up yet; run: nijasc-tpm web tunnel")
    if not (cloudflared_dir(paths) / (tunnel_id + ".json")).is_file():
        return Plan("domain", port, hostname,
                    problem="the tunnel's credentials file is missing; run: nijasc-tpm web tunnel")
    return Plan("domain", port, hostname, tunnel_id=tunnel_id)


class TunnelManager:
    """Keeps cloudflared running according to the settings."""

    def __init__(self, paths: Paths, get_settings: Callable[[], Settings],
                 on_url: Optional[Callable[[str], None]] = None):
        self.paths = paths
        self.get_settings = get_settings
        self.on_url = on_url
        self.state = OFF
        self.mode = OFF
        self.url = ""
        self.error = ""
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._wake = asyncio.Event()
        self._stopping = False
        self._lines: Deque[str] = collections.deque(maxlen=15)
        self._announced = ""

    def status(self) -> Dict[str, Any]:
        return {"mode": self.mode, "state": self.state, "url": self.url, "error": self.error}

    def refresh(self) -> None:
        """Settings may have changed: look again."""
        self._wake.set()

    async def stop(self) -> None:
        self._stopping = True
        self._wake.set()
        await self._kill()

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        backoff = 5.0
        while not self._stopping:
            self._wake.clear()
            plan = make_plan(self.paths, self.get_settings())
            self.mode = plan.mode
            if plan.mode == OFF:
                self._set(OFF, "", "")
                await self._wake.wait()
                continue
            if plan.problem:
                self._set(ERROR, "", plan.problem)
                await self._wake.wait()
                continue

            self._set(STARTING, "https://" + plan.hostname if plan.hostname else "", "")
            try:
                binary = await loop.run_in_executor(
                    None, ensure_cloudflared, self.paths, None,
                    bool(self.get_settings()["auto_update"]))
            except updater.UpdateError as exc:
                self._set(ERROR, "", "could not download cloudflared: %s" % exc)
                await self._sleep(min(backoff, 300.0))
                backoff = min(backoff * 2, 300.0)
                continue

            try:
                command, env = self._command(binary, plan)
            except (OSError, ValueError) as exc:
                self._set(ERROR, "", "could not prepare the tunnel: %s" % exc)
                await self._wake.wait()
                continue

            started = time.monotonic()
            self._lines.clear()
            try:
                self._proc = await asyncio.create_subprocess_exec(
                    *command, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT, env=env, cwd=str(self.paths.home),
                    start_new_session=True)
            except OSError as exc:
                self._set(ERROR, "", "could not start cloudflared: %s" % (exc.strerror or exc))
                await self._sleep(min(backoff, 300.0))
                backoff = min(backoff * 2, 300.0)
                continue
            log.info("cloudflared started (%s tunnel)", plan.mode)
            reader = loop.create_task(self._read(self._proc, plan))
            exited = asyncio.ensure_future(self._proc.wait())
            changed = False
            while not exited.done():
                woke = asyncio.ensure_future(self._wake.wait())
                await asyncio.wait({exited, woke}, return_when=asyncio.FIRST_COMPLETED)
                woke.cancel()
                if exited.done():
                    break
                self._wake.clear()
                if self._stopping or make_plan(self.paths, self.get_settings()).key() != plan.key():
                    changed = True
                    break
            if changed:
                await self._kill()
                with contextlib.suppress(Exception):
                    await exited
                reader.cancel()
                continue
            reader.cancel()
            self._proc = None
            if self._stopping:
                break
            ran = time.monotonic() - started
            if ran > 120:
                backoff = 5.0
            detail = self._lines[-1] if self._lines else "no output"
            log.warning("cloudflared stopped (code %s): %s; starting it again in %.0fs",
                        exited.result(), detail, backoff)
            self._set(ERROR, "", "cloudflared stopped: %s" % detail[:200])
            await self._sleep(backoff)
            backoff = min(backoff * 2, 300.0)
        self._set(OFF, "", "")

    def _command(self, binary: Path, plan: Plan) -> Tuple[List[str], Dict[str, str]]:
        base = [str(binary), "tunnel", "--no-autoupdate"]
        if plan.mode == "quick":
            return base + ["--url", "http://127.0.0.1:%d" % plan.port], child_env(self.paths)
        if plan.mode == "token":
            # The token goes through the environment so it never shows up in `ps`.
            return base + ["run"], child_env(self.paths, {"TUNNEL_TOKEN": plan.token})
        folder = cloudflared_dir(self.paths)
        config = folder / "nijasc-tpm.yml"
        atomic_write(config, render_config(
            plan.tunnel_id, folder / (plan.tunnel_id + ".json"), plan.hostname, plan.port), 0o600)
        return base + ["--config", str(config), "run"], child_env(self.paths)

    async def _read(self, proc: asyncio.subprocess.Process, plan: Plan) -> None:
        assert proc.stdout is not None
        while True:
            try:
                raw = await proc.stdout.readline()
            except (ValueError, asyncio.LimitOverrunError):
                continue
            if not raw:
                return
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            self._lines.append(line)
            log.debug("cloudflared: %s", line)
            if plan.mode == "quick" and not self.url:
                match = _QUICK_URL.search(line)
                if match:
                    self._set(RUNNING, match.group(0), "")
            elif "Registered tunnel connection" in line and self.state != RUNNING:
                url = self.url or ("https://" + plan.hostname if plan.hostname else "")
                self._set(RUNNING, url, "")

    def _set(self, state: str, url: str, error: str) -> None:
        self.state, self.url, self.error = state, url, error
        if state == RUNNING and url and url != self._announced:
            self._announced = url
            log.info("dashboard is reachable at %s", url)
            if self.on_url is not None:
                with contextlib.suppress(Exception):
                    self.on_url(url)

    async def _sleep(self, seconds: float) -> None:
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self._wake.wait(), seconds)

    async def _kill(self) -> None:
        proc = self._proc
        if proc is None or proc.returncode is not None:
            self._proc = None
            return
        for signum, grace in ((signal.SIGTERM, 8.0), (signal.SIGKILL, 5.0)):
            try:
                os.killpg(proc.pid, signum)
            except (ProcessLookupError, PermissionError):
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    proc.send_signal(signum)
            try:
                await asyncio.wait_for(asyncio.shield(proc.wait()), grace)
                break
            except asyncio.TimeoutError:
                continue
        self._proc = None


# -- one-time setup helpers used by `nijasc-tpm web tunnel` --------------------


def find_login_url(text: str) -> str:
    match = _LOGIN_URL.search(text)
    return match.group(0) if match else ""


def credentials_files(paths: Paths) -> List[str]:
    """Tunnel ids for which a credentials file exists."""
    try:
        names = os.listdir(str(cloudflared_dir(paths)))
    except OSError:
        return []
    return sorted(name[:-5] for name in names if name.endswith(".json") and _UUID.match(name[:-5]))


def is_uuid(text: str) -> bool:
    return bool(_UUID.match(text))

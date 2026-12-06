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
import fcntl
import json
import logging
import os
import platform
import re
import secrets as secrets_mod
import signal
import time
from pathlib import Path
from typing import Any, Callable, Deque, Dict, Iterator, List, Optional, Tuple

from . import settings as settings_mod, updater
from .fsutil import atomic_write
from .paths import Paths
from .settings import Settings

log = logging.getLogger("nijasc_tpm.tunnel")

OFF, STARTING, RUNNING, ERROR = "off", "starting", "running", "error"

_QUICK_URL = re.compile(r"https://[a-z0-9][a-z0-9-]{3,80}\.trycloudflare\.com")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
_TOKEN = re.compile(r"^[A-Za-z0-9_\-+/=.]{40,4000}\Z")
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


@contextlib.contextmanager
def _one_writer(paths: Paths) -> Iterator[None]:
    """Held while the file of secrets is read, changed and written again. Two programs change
    it: the scheduler (a passkey that was used or added, the tunnel) and the command line (a
    new password). Without this, whoever writes last puts back what the other had just taken
    out: a new password removes every passkey, and a sign-in at that very moment must not
    write the passkeys back."""
    paths.ensure()
    handle = os.open(str(secrets_path(paths)) + ".lock", os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0), 0o600)
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield
    finally:
        os.close(handle)        # closing gives the lock back


def change_secrets(paths: Paths, change: Callable[[Dict[str, Any]], Any]) -> Any:
    """Read the secrets, let ``change`` alter them and write them down, as one step that no
    other writer gets in between. Returns what ``change`` returns; if that is False, nothing
    is written (it found things otherwise than it needs them)."""
    with _one_writer(paths):
        data = load_secrets(paths)
        result = change(data)
        if result is not False:
            save_secrets(paths, data)
        return result


def update_secrets(paths: Paths, **changes: Any) -> Dict[str, Any]:
    def apply(data: Dict[str, Any]) -> Dict[str, Any]:
        for key, value in changes.items():
            if value is None:
                data.pop(key, None)
            else:
                data[key] = value
        return data

    return change_secrets(paths, apply)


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
    if not re.match(r"^[a-z0-9.-]{4,253}\Z", hostname):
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


# -- setting up a tunnel on your own domain from the dashboard -------------------


class SetupFailed(Exception):
    pass


def _last_lines(text: str, count: int = 4) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return " | ".join(lines[-count:])[:500]


def domain_ready(paths: Paths, hostname: str) -> bool:
    """True if a tunnel for exactly this hostname was already created here."""
    tunnel_id = str(load_secrets(paths).get("tunnel_id") or "")
    saved, _ = settings_mod.load(paths.settings)
    return bool(hostname) and saved["tunnel_hostname"] == hostname and is_uuid(tunnel_id) \
        and (cloudflared_dir(paths) / (tunnel_id + ".json")).is_file()


class DomainSetup:
    """Creates a tunnel on the user's own domain and reports how far it got.

    The same steps as ``nijasc-tpm web tunnel domain`` (webcli.setup_domain),
    but without a terminal: the one thing a person has to do - open Cloudflare's
    link and pick the domain - is offered as ``login_url``.
    """

    def __init__(self, paths: Paths, hostname: str, *, overwrite_dns: bool = False,
                 login_timeout: float = 900.0):
        self.paths = paths
        self.hostname = hostname
        self.overwrite_dns = overwrite_dns
        self.login_timeout = login_timeout
        self.step = "download"          # download, login, create, dns, done
        self.login_url = ""
        self.error = ""
        self.dns_exists = False
        self.finished = False
        self.ok = False
        self.deadline: Optional[float] = None
        self._proc: Optional[asyncio.subprocess.Process] = None

    def status(self) -> Dict[str, Any]:
        return {"hostname": self.hostname, "step": self.step, "login_url": self.login_url,
                "login_until": self.deadline, "error": self.error, "dns_exists": self.dns_exists,
                "finished": self.finished, "ok": self.ok}

    async def run(self) -> bool:
        try:
            await self._run()
            self.ok = True
            self.step = "done"
        except SetupFailed as exc:
            self.error = str(exc)
            log.warning("setting up the tunnel for %s failed: %s", self.hostname, exc)
        except asyncio.CancelledError:
            self.error = "cancelled"
            raise
        except Exception as exc:  # never leave the dashboard waiting for ever
            self.error = "unexpected problem: %s" % exc
            log.exception("setting up the tunnel failed")
        finally:
            self.login_url = ""
            self.deadline = None
            self.finished = True
            await self._kill()
        return self.ok

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        try:
            binary = str(await loop.run_in_executor(None, ensure_cloudflared, self.paths, None, True))
        except updater.UpdateError as exc:
            raise SetupFailed("Could not download cloudflared: %s" % exc) from None
        folder = cloudflared_dir(self.paths)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)

        cert = folder / "cert.pem"
        if not cert.exists():
            self.step = "login"
            self.deadline = time.time() + self.login_timeout
            code, out = await self._exec([binary, "tunnel", "login"], self.login_timeout, watch_login=True)
            self.login_url = ""
            self.deadline = None
            if code == 124:
                raise SetupFailed("Nobody authorised the domain in time. Start again when you are ready.")
            if code != 0 or not cert.exists():
                raise SetupFailed("Cloudflare did not authorise the domain: %s" % _last_lines(out))
            with contextlib.suppress(OSError):
                os.chmod(str(cert), 0o600)

        self.step = "create"
        old_id = str(load_secrets(self.paths).get("tunnel_id") or "")
        before = set(credentials_files(self.paths))
        name = "nijasc-tpm-" + secrets_mod.token_hex(3)
        code, out = await self._exec([binary, "tunnel", "create", name], 120)
        created = sorted(set(credentials_files(self.paths)) - before)
        if code != 0 or not created:
            raise SetupFailed("Could not create the tunnel: %s" % _last_lines(out))
        tunnel_id = created[0]
        with contextlib.suppress(OSError):
            os.chmod(str(folder / (tunnel_id + ".json")), 0o600)

        self.step = "dns"
        route = [binary, "tunnel", "route", "dns"]
        if self.overwrite_dns:
            route.append("--overwrite-dns")
        code, out = await self._exec(route + [tunnel_id, self.hostname], 120)
        if code != 0:
            await self._exec([binary, "tunnel", "delete", "-f", tunnel_id], 60)
            with contextlib.suppress(OSError):
                (folder / (tunnel_id + ".json")).unlink()
            if "already exists" in out.lower() and not self.overwrite_dns:
                self.dns_exists = True
                raise SetupFailed("%s already has a DNS record. Allow replacing it to point the name at "
                                  "this dashboard." % self.hostname)
            raise SetupFailed("Could not create the DNS record for %s: %s. Is the domain on the "
                              "Cloudflare account you authorised?" % (self.hostname, _last_lines(out)))

        if old_id and old_id != tunnel_id and is_uuid(old_id):
            await self._exec([binary, "tunnel", "delete", "-f", old_id], 60)
            with contextlib.suppress(OSError):
                (folder / (old_id + ".json")).unlink()
        update_secrets(self.paths, tunnel_id=tunnel_id, tunnel_name=name, tunnel_token=None)
        settings_mod.update(self.paths.settings, {
            "tunnel": "domain", "tunnel_hostname": self.hostname, "web_enabled": True})
        # The account-wide certificate was only needed to create the tunnel; running it
        # needs just the tunnel's own credentials file. Do not leave the big key around.
        with contextlib.suppress(OSError):
            cert.unlink()

    async def _exec(self, args: List[str], timeout: float, *, watch_login: bool = False) -> Tuple[int, str]:
        try:
            proc = await asyncio.create_subprocess_exec(
                *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT, env=child_env(self.paths), cwd=str(self.paths.home),
                start_new_session=True)
        except OSError as exc:
            raise SetupFailed("Could not start cloudflared: %s" % (exc.strerror or exc)) from None
        self._proc = proc
        lines: List[str] = []

        async def pump() -> None:
            assert proc.stdout is not None
            while True:
                try:
                    raw = await proc.stdout.readline()
                except (ValueError, asyncio.LimitOverrunError):
                    continue
                if not raw:
                    return
                text = raw.decode("utf-8", "replace").strip()
                if not text:
                    continue
                lines.append(text)
                del lines[:-40]
                if watch_login and not self.login_url:
                    self.login_url = find_login_url("\n".join(lines[-6:]))

        code = 124
        try:
            await asyncio.wait_for(asyncio.gather(pump(), proc.wait()), timeout)
            code = proc.returncode if proc.returncode is not None else 1
        except asyncio.TimeoutError:
            pass
        finally:
            await self._kill()
        return code, "\n".join(lines)

    async def _kill(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None or proc.returncode is not None:
            return
        for signum, grace in ((signal.SIGTERM, 5.0), (signal.SIGKILL, 5.0)):
            try:
                os.killpg(proc.pid, signum)
            except (ProcessLookupError, PermissionError):
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    proc.send_signal(signum)
            try:
                await asyncio.wait_for(asyncio.shield(proc.wait()), grace)
                return
            except asyncio.TimeoutError:
                continue

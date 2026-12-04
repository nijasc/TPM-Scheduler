"""The supervisor: runs TPM, watches it, restarts it, reports on it.

TPM runs as a child process on a pseudo-terminal that the supervisor owns.
That gives us three things the old screen-based approach never had:

* the real exit status the moment TPM stops,
* every line TPM prints, as it prints it,
* a way to stop exactly our TPM (and nothing else on the machine).

What TPM prints is the only way to know that a bot was kicked, needs a
Microsoft sign-in or is stuck, so the output is read line by line and turned
into events (see detectors.py).
"""

from __future__ import annotations

import asyncio
import codecs
import collections
import contextlib
import errno
import fcntl
import functools
import json
import logging
import logging.handlers
import math
import os
import pty
import re
import signal
import socket
import struct
import sys
import termios
import time
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Set, Tuple

from . import __version__, control, detectors, messages, sdnotify, tpmconfig, updater
from .durations import format_duration
from .fsutil import redact
from .notifier import Notifier, Target
from .paths import Paths
from .settings import Settings
from .settings import load as load_settings
from .stats import Stats
from .tunnel import TunnelManager, load_secrets
from .webhook import is_webhook_url

log = logging.getLogger("nijasc_tpm")

# States shown by `nijasc-tpm status`.
INIT = "starting up"
UPDATING = "downloading TPM"
STARTING = "starting"
LOGIN = "sign-in needed"
ONLINE = "online"
STOPPING = "stopping"
WAITING = "waiting"
PAUSED = "paused"
HALTED = "needs attention"
STOPPED = "stopped"

STABLE_AFTER = 600.0        # online this long = the run counts as healthy
CRASH_LOOP_AT = 5           # consecutive failures before the loud alert
BASE_BACKOFF = 5.0
SHIM = str(Path(__file__).with_name("_ptyshim.py"))
_TPM_DATED_LOG = re.compile(r"^\d{1,2}-\d{1,2}-\d{2}_\d{1,2}-\d{2}(?:am|pm)\.log$")
_INPUT_UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f]")


class RunEnd:
    """Why one run of TPM ended."""

    def __init__(self, kind: str, detail: str = "", *, kick: str = "", ign: str = ""):
        self.kind = kind
        self.detail = detail
        self.kick = kick
        self.ign = ign
        self.exit_code: Optional[int] = None
        self.signal: Optional[int] = None
        self.uptime = 0.0
        self.online_for: Optional[float] = None
        self.was_signing_in = False
        self.error = ""
        self.tail = ""

    def describe_exit(self) -> str:
        if self.signal is not None:
            try:
                name = signal.Signals(self.signal).name
            except ValueError:
                name = "signal %d" % self.signal
            return "was killed by %s" % name
        if self.exit_code == 0:
            return "exited on its own (code 0)"
        if self.exit_code in (126, 127):
            return "could not be started (code %d)" % self.exit_code
        return "exited with code %s" % self.exit_code


class AlreadyRunning(Exception):
    pass


class Supervisor:
    def __init__(self, paths: Paths, *, echo: Optional[bool] = None):
        self.paths = paths
        self.echo = sys.stdout.isatty() if echo is None else echo
        self.host = socket.gethostname()
        self.settings = Settings()
        self.setting_problems: List[str] = []
        self.tpm_config: Dict[str, Any] = {}
        self.tpm_config_error = ""

        self.state = INIT
        self.state_detail = ""
        self.state_since = time.time()
        self.started_at = time.time()
        self.stats = {"starts": 0, "planned_restarts": 0, "crashes": 0, "kicks": 0}
        self.failures = 0
        self.startup_timeouts = 0
        self.tpm_version = ""
        self.last_end: Optional[Dict[str, Any]] = None
        self.halted_reason = ""
        self.paused_until: Optional[float] = None
        self.resume_at: Optional[float] = None
        self.next_restart_at: Optional[float] = None
        self.online_since: Optional[float] = None
        self.expected: List[str] = []
        self.logged_in: List[str] = []
        self.login: Optional[Dict[str, Any]] = None

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._wake: Optional[asyncio.Event] = None
        self._notifier: Optional[Notifier] = None
        self._lock_fd: Optional[int] = None
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._master: Optional[int] = None
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._partial = ""
        self._prev_line = ""
        self._recent: Deque[str] = collections.deque(maxlen=400)
        self._tail: Deque[str] = collections.deque(maxlen=40)
        self._clients: Set[asyncio.StreamWriter] = set()
        self._console_log: Optional[logging.Logger] = None
        self.flips = Stats(paths.runtime / "stats.json")
        self._subscribers: Set["asyncio.Queue[str]"] = set()
        self._web_server: Any = None
        self._web_key: Optional[Tuple[str, int]] = None
        self.web_error = ""
        self._tunnel: Optional[TunnelManager] = None
        self._force_update = False
        self.download_percent: Optional[int] = None

        self._shutdown = False
        self._shutdown_reason = ""
        self._cmd_restart: Optional[str] = None
        self._cmd_pause: Optional[float] = None
        self._cmd_resume = False

        # Tunables (the test-suite shortens these).
        self.stable_after = STABLE_AFTER
        self.base_backoff = BASE_BACKOFF
        self.signin_min_runtime = 120.0
        self.msa_code_lifetime = float(detectors.MSA_CODE_LIFETIME)

        self._run_started = 0.0
        self._run_started_wall = 0.0
        self._last_output = 0.0
        self._startup_deadline: Optional[float] = None
        self._deferred: Optional[Tuple[float, RunEnd]] = None
        self._pending_end: Optional[RunEnd] = None
        self._last_error = ""
        self._announce = ""            # why the next "online" message is special
        self._down_since: Optional[float] = None
        self._ban_suspected = ""
        self._crash_loop_reported = False
        self._download_reported = False
        self._cofl_warned = False
        self._rotation_warned = False
        self._last_status_text = ""

    # ------------------------------------------------------------------
    # configuration
    # ------------------------------------------------------------------

    def _load_config(self) -> None:
        self.settings, problems = load_settings(self.paths.settings)
        if problems != self.setting_problems:
            for problem in problems:
                log.warning("settings: %s", problem)
        self.setting_problems = problems
        try:
            self.tpm_config = tpmconfig.read(self.paths.tpm_config)
            self.tpm_config_error = ""
        except tpmconfig.TPMConfigError as exc:
            self.tpm_config = {}
            self.tpm_config_error = str(exc)
        self.expected = tpmconfig.igns(self.tpm_config)

    def _plain_names(self) -> List[str]:
        return [name for name in self.expected if len(name) <= 16]

    def _uses_tokens(self) -> bool:
        return any(len(name) > 16 for name in self.expected)

    def _webhook_target(self) -> Optional[Target]:
        settings = self.settings
        if not settings["notifications"]:
            return None
        url = settings["webhook_url"]
        if not url:
            url = next((hook for hook in tpmconfig.webhooks(self.tpm_config) if is_webhook_url(hook)), "")
        if not url or not is_webhook_url(url):
            return None
        mention = tpmconfig.discord_id(self.tpm_config) if settings["ping_on_alert"] else ""
        return Target(url, settings["webhook_username"], settings["webhook_avatar_url"], mention)

    def _ctx(self) -> messages.Context:
        names = self.logged_in or self._plain_names()
        return messages.Context(self.host, names, self.tpm_version)

    def _secrets(self) -> Tuple[str, ...]:
        found = [tpmconfig.session(self.tpm_config)]
        found += [name for name in self.expected if len(name) > 16]
        return tuple(item for item in found if item)

    def _notify(self, message: messages.Message, **kwargs: Any) -> None:
        if self._notifier is not None:
            self._notifier.send(message, **kwargs)

    # ------------------------------------------------------------------
    # state
    # ------------------------------------------------------------------

    def _set_state(self, state: str, detail: str = "") -> None:
        if state != self.state:
            self.state_since = time.time()
            log.debug("state: %s -> %s %s", self.state, state, detail)
        self.state = state
        self.state_detail = detail
        self._publish_status()

    def _publish_status(self) -> None:
        text = self.state
        if self.state == ONLINE and self.logged_in:
            text = "online as %s" % ", ".join(self.logged_in)
        elif self.state_detail:
            text = "%s: %s" % (self.state, self.state_detail)
        if text != self._last_status_text:
            self._last_status_text = text
            sdnotify.status(text)

    def status(self) -> Dict[str, Any]:
        now = time.time()
        pid = self._proc.pid if self._proc is not None and self._proc.returncode is None else None
        target = self._webhook_target()
        return {
            "ok": True,
            "version": __version__,
            "pid": os.getpid(),
            "home": str(self.paths.home),
            "state": self.state,
            "detail": self.state_detail,
            "state_since": self.state_since,
            "started_at": self.started_at,
            "now": now,
            "tpm_pid": pid,
            "tpm_version": self.tpm_version,
            "accounts": [tpmconfig.display_name(name) for name in self.expected],
            "logged_in": list(self.logged_in),
            "online_since": self.online_since,
            "run_started": self._run_started_wall if pid else None,
            "next_restart_at": self.next_restart_at if pid else None,
            "resume_at": self.resume_at,
            "paused_until": None if self.paused_until in (None, math.inf) else self.paused_until,
            "paused": self.paused_until is not None,
            "halted_reason": self.halted_reason,
            "login": dict(self.login) if self.login else None,
            "failures": self.failures,
            "stats": dict(self.stats),
            "last_end": self.last_end,
            "notifications": target is not None,
            "discord": {"sent": self._notifier.sent, "failed": self._notifier.failed}
            if self._notifier else None,
            "problems": list(self.setting_problems)
            + ([self.tpm_config_error] if self.tpm_config_error else []),
            "restart_every": self.settings.restart_every,
            "custom_command": bool(self.settings["command"]),
            "web": {
                "enabled": bool(self.settings["web_enabled"]),
                "listening": self._web_server is not None,
                "bind": self.settings["web_bind"],
                "port": int(self.settings["web_port"]),
                "error": self.web_error,
                "password_set": bool(load_secrets(self.paths).get("password")),
            },
            "tunnel": self.tunnel_status(),
        }

    # ------------------------------------------------------------------
    # used by the dashboard and the control channel
    # ------------------------------------------------------------------

    def subscribe(self, queue: "asyncio.Queue[str]") -> None:
        self._subscribers.add(queue)

    def unsubscribe(self, queue: "asyncio.Queue[str]") -> None:
        self._subscribers.discard(queue)

    def recent_lines(self) -> List[str]:
        return list(self._recent)

    def tunnel_status(self) -> Dict[str, Any]:
        if self._tunnel is None:
            return {"mode": "off", "state": "off", "url": "", "error": ""}
        return self._tunnel.status()

    def request_restart(self, reason: str = "manual") -> None:
        self._request_restart(reason)

    def request_update(self) -> None:
        """Look for a new TPM release now and restart into it."""
        self._force_update = True
        self._request_restart("manual")

    def request_resume(self) -> None:
        self._cmd_resume = True
        self._wake_up()

    def request_pause(self, seconds: Optional[float]) -> None:
        self._cmd_pause = time.time() + seconds if seconds else math.inf
        self._wake_up()

    def reload_config(self) -> None:
        """Re-read both config files now (the dashboard and tunnel follow at once)."""
        self._load_config()
        if self._loop is not None:
            self._loop.create_task(self._apply_web())

    async def _apply_web(self) -> None:
        """Start, stop or move the dashboard so it matches the settings."""
        settings = self.settings
        wanted = (str(settings["web_bind"]), int(settings["web_port"])) if settings["web_enabled"] else None
        if wanted != self._web_key or (wanted is not None and self._web_server is None):
            if self._web_server is not None:
                await self._web_server.stop()
                self._web_server = None
                log.info("dashboard stopped")
            self._web_key = None
            self.web_error = ""
            if wanted is not None:
                from . import httpd, webapp

                server = httpd.Server(webapp.WebApp(self).handle, webapp.SECURITY_HEADERS)
                try:
                    await server.start(*wanted)
                except OSError as exc:
                    self.web_error = "cannot listen on %s:%d: %s" % (
                        wanted[0], wanted[1], exc.strerror or exc)
                    log.error("dashboard: %s", self.web_error)
                else:
                    self._web_server = server
                    self._web_key = wanted
                    log.info("dashboard listening on http://%s:%d", *wanted)
                    if wanted[0] != "127.0.0.1":
                        log.warning("the dashboard is reachable from the network without encryption; "
                                    "prefer web_bind 127.0.0.1 with a tunnel")
        if self._tunnel is not None:
            self._tunnel.refresh()

    def _on_tunnel_url(self, url: str) -> None:
        self._notify(messages.dashboard(self._ctx(), url=url,
                                        temporary=url.endswith(".trycloudflare.com")))

    # ------------------------------------------------------------------
    # entry point
    # ------------------------------------------------------------------

    async def run(self) -> int:
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        self.paths.ensure()
        self._acquire_lock()
        server = None
        watchdog = None
        tunnel_task = None
        signals: List[int] = []
        stdin_reader = False
        try:
            self._console_log = _make_console_logger(self.paths.console_log)
            self._load_config()
            self._notifier = Notifier(self._webhook_target)
            self._notifier.start()

            server_socket = control.bind(self.paths.socket)
            server = await asyncio.start_unix_server(
                self._handle_client, sock=server_socket, limit=control.MAX_LINE)

            for signum, name in ((signal.SIGTERM, "SIGTERM"), (signal.SIGINT, "Ctrl-C")):
                self._loop.add_signal_handler(signum, self._request_shutdown, name)
                signals.append(signum)
            self._loop.add_signal_handler(signal.SIGHUP, self._request_restart, "reload")
            signals.append(signal.SIGHUP)

            watchdog = self._loop.create_task(self._watchdog())
            self._tunnel = TunnelManager(self.paths, lambda: self.settings, self._on_tunnel_url)
            tunnel_task = self._loop.create_task(self._tunnel.run())
            await self._apply_web()
            if self.echo and sys.stdin is not None and sys.stdin.isatty():
                with contextlib.suppress(Exception):
                    self._loop.add_reader(sys.stdin.fileno(), self._on_stdin)
                    stdin_reader = True

            log.info("nijasc-tpm %s supervising %s", __version__, self.paths.home)
            sdnotify.ready()
            await self._main_loop()
        finally:
            sdnotify.stopping()
            # Whatever went wrong, never leave TPM running without a supervisor.
            if self._proc is not None and self._proc.returncode is None:
                self._signal_group(signal.SIGKILL)
            self._close_pty()
            self._set_state(STOPPED)
            if watchdog is not None:
                watchdog.cancel()
            if self._tunnel is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(self._tunnel.stop(), 20)
            if tunnel_task is not None:
                tunnel_task.cancel()
                with contextlib.suppress(BaseException):
                    await tunnel_task
            if self._web_server is not None:
                with contextlib.suppress(Exception):
                    await self._web_server.stop()
                self._web_server = None
            self.flips.save(force=True)
            if stdin_reader:
                with contextlib.suppress(Exception):
                    self._loop.remove_reader(sys.stdin.fileno())
            for signum in signals:
                with contextlib.suppress(Exception):
                    self._loop.remove_signal_handler(signum)
            if server is not None:
                server.close()
            for writer in list(self._clients):
                with contextlib.suppress(Exception):
                    writer.close()
            self._clients.clear()
            if server is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(server.wait_closed(), 3)
                with contextlib.suppress(OSError):
                    os.unlink(str(self.paths.socket))
            if self._notifier is not None:
                await self._notifier.close()
            _close_console_logger()
            self._release_lock()
            log.info("stopped")
        return 0

    def _acquire_lock(self) -> None:
        fd = os.open(str(self.paths.lock), os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            holder = ""
            with contextlib.suppress(OSError):
                holder = os.read(fd, 32).decode("ascii", "replace").strip()
            os.close(fd)
            raise AlreadyRunning(
                "nijasc-tpm is already running for %s%s"
                % (self.paths.home, " (process %s)" % holder if holder else "")
            ) from None
        os.ftruncate(fd, 0)
        os.write(fd, ("%d\n" % os.getpid()).encode("ascii"))
        self._lock_fd = fd

    def _release_lock(self) -> None:
        if self._lock_fd is not None:
            with contextlib.suppress(OSError):
                os.ftruncate(self._lock_fd, 0)
            with contextlib.suppress(OSError):
                os.close(self._lock_fd)
            self._lock_fd = None

    async def _watchdog(self) -> None:
        interval = sdnotify.watchdog_interval()
        if interval is None:
            return
        while True:
            sdnotify.notify("WATCHDOG=1")
            await asyncio.sleep(interval)

    # ------------------------------------------------------------------
    # commands and waiting
    # ------------------------------------------------------------------

    def _wake_up(self) -> None:
        if self._wake is not None:
            self._wake.set()

    def _request_shutdown(self, reason: str = "") -> None:
        if not self._shutdown:
            log.info("shutting down (%s)", reason or "requested")
        self._shutdown = True
        self._shutdown_reason = reason
        self._wake_up()

    def _request_restart(self, reason: str = "manual") -> None:
        self._cmd_restart = reason
        self._wake_up()

    def _pop_command(self) -> Optional[Tuple[str, Any]]:
        if self._shutdown:
            return ("shutdown", None)
        if self._cmd_pause is not None:
            value, self._cmd_pause = self._cmd_pause, None
            self._cmd_restart = None
            self._cmd_resume = False
            return ("pause", value)
        if self._cmd_resume:
            self._cmd_resume = False
            return ("resume", None)
        if self._cmd_restart is not None:
            value, self._cmd_restart = self._cmd_restart, None
            return ("restart", value)
        return None

    async def _wait(self, timeout: Optional[float]) -> None:
        assert self._wake is not None
        if timeout is not None and timeout <= 0:
            self._wake.clear()
            return
        try:
            await asyncio.wait_for(self._wake.wait(), timeout)
        except asyncio.TimeoutError:
            pass
        self._wake.clear()

    def _is_paused(self) -> bool:
        if self.paused_until is None:
            return False
        if self.paused_until != math.inf and time.time() >= self.paused_until:
            self.paused_until = None
            log.info("pause is over; starting TPM again")
            return False
        return True

    def _apply_pause(self, until: float) -> None:
        self.paused_until = until
        self.halted_reason = ""
        if until == math.inf:
            log.info("paused until resumed")
        else:
            log.info("paused for %s", format_duration(until - time.time()))
        self._notify(messages.paused(self._ctx(), until=None if until == math.inf else until))

    async def _hold(self, state: str, detail: str, until: Optional[float]) -> str:
        """Wait while idle. Returns "go", "shutdown" or "pause"."""
        self.resume_at = until if until not in (None, math.inf) else None
        self._set_state(state, detail)
        try:
            while True:
                command = self._pop_command()
                if command is not None:
                    kind, value = command
                    if kind == "shutdown":
                        return "shutdown"
                    if kind == "pause":
                        self._apply_pause(value)
                        return "pause"
                    return "go"  # resume or restart: start right away
                remaining = None if until is None or until == math.inf else until - time.time()
                if remaining is not None and remaining <= 0:
                    return "go"
                await self._wait(None if remaining is None else min(remaining, 30.0))
        finally:
            self.resume_at = None

    # ------------------------------------------------------------------
    # main loop
    # ------------------------------------------------------------------

    async def _main_loop(self) -> None:
        while not self._shutdown:
            self._load_config()
            await self._apply_web()

            if self._is_paused():
                until = self.paused_until
                detail = "until you run: nijasc-tpm resume" if until == math.inf else ""
                if await self._hold(PAUSED, detail, until) == "go":
                    self.paused_until = None
                continue

            if self.halted_reason:
                if await self._hold(HALTED, self.halted_reason, None) == "go":
                    self.halted_reason = ""
                    self.failures = 0
                    self.startup_timeouts = 0
                    self._ban_suspected = ""
                continue

            command = await self._prepare()
            if command is None:
                continue
            end = await self._run_once(command)
            await self._after_run(end)

        ran_for = time.time() - self.started_at
        self._notify(messages.stopped(
            self._ctx(), ran_for=ran_for, planned=self.stats["planned_restarts"],
            crashes=self.stats["crashes"], kicks=self.stats["kicks"]))

    def _halt(self, reason: str, detail: str = "", *, notify: bool = True) -> None:
        log.error("stopped until resumed: %s", reason)
        self.halted_reason = reason
        if notify:
            self._notify(messages.halted(self._ctx(), why=reason, detail=detail))

    async def _prepare(self) -> Optional[List[str]]:
        """Work out what to run; download or update TPM if needed."""
        custom = str(self.settings["command"]).strip()
        if custom:
            self.tpm_version = "custom command"
            return ["/bin/sh", "-c", custom]

        if self.tpm_config_error and self.paths.tpm_config.exists():
            self._halt("TPM's config.json5 cannot be read. Fix it with: nijasc-tpm config tpm",
                       self.tpm_config_error)
            return None
        if not self.expected:
            self._halt("No Minecraft account is configured yet. Run: nijasc-tpm setup", notify=False)
            return None

        assert self._loop is not None
        announced = {"shown": False, "last": -1}

        def progress(done: int, total: int) -> None:
            if self._shutdown:
                raise updater.UpdateError("cancelled because the scheduler is stopping")
            percent = int(done * 100 / total) if total else 0
            self.download_percent = percent
            if not announced["shown"]:
                announced["shown"] = True
                self._loop.call_soon_threadsafe(self._set_state, UPDATING, "")  # type: ignore[union-attr]
            if percent // 10 != announced["last"]:
                announced["last"] = percent // 10
                log.info("downloading TPM: %d%%", percent)

        try:
            force, self._force_update = self._force_update, False
            result = await self._loop.run_in_executor(None, functools.partial(
                updater.ensure_binary, self.paths.home, self.paths.release_cache,
                auto_update=bool(self.settings["auto_update"]), force=force, progress=progress))
        except updater.UpdateError as exc:
            self.download_percent = None
            if self._shutdown:
                return None
            self.failures += 1
            delay = self._backoff()
            log.error("TPM is not installed and could not be downloaded: %s", exc)
            if not self._download_reported:
                self._download_reported = True
                self._notify(messages.download_failed(self._ctx(), error=str(exc), retry_in=delay))
            await self._hold(WAITING, "download failed; trying again", time.time() + delay)
            return None
        self._download_reported = False
        self.download_percent = None
        if result.warning:
            log.warning("%s; using TPM %s", result.warning, result.version)
        if result.updated:
            log.info("TPM %s installed%s", result.version,
                     " (was %s)" % result.previous if result.previous else "")
            self.tpm_version = result.version
            if result.previous:
                self._notify(messages.updated(self._ctx(), old=result.previous, new=result.version))
        self.tpm_version = result.version
        return [str(result.path)]

    def _backoff(self) -> float:
        exponent = max(0, min(self.failures - 1, 16))
        return float(min(self.settings.max_backoff, self.base_backoff * (2 ** exponent)))

    # ------------------------------------------------------------------
    # one run of TPM
    # ------------------------------------------------------------------

    async def _run_once(self, command: List[str]) -> RunEnd:
        assert self._loop is not None
        settings = self.settings
        await self._stop_strays()
        self._clean_tpm_logs()

        self.logged_in = []
        self.login = None
        self.online_since = None
        self._deferred = None
        self._pending_end = None
        self._last_error = ""
        self._prev_line = ""
        self._partial = ""
        self._tail.clear()
        self._decoder.reset()
        self.flips.reset_run()

        rotating = tpmconfig.auto_rotate_accounts(self.tpm_config)
        if rotating and not self._rotation_warned:
            self._rotation_warned = True
            log.warning(
                "config.json5 uses autoRotate for %s. Planned restarts reset TPM's rotation "
                "timers, and login/freeze detection is switched off because resting bots look idle.",
                ", ".join(rotating))

        try:
            exit_task = await self._spawn(command)
        except OSError as exc:
            end = RunEnd("spawn-failed", "cannot start TPM: %s" % (exc.strerror or exc))
            return end

        self.stats["starts"] += 1
        started = time.monotonic()
        self._run_started = started
        self._run_started_wall = time.time()
        self._last_output = started
        restart_every = settings.restart_every
        cycle_deadline = started + restart_every if restart_every > 0 else None
        self.next_restart_at = time.time() + restart_every if restart_every > 0 else None
        startup_timeout = 0.0 if rotating else settings.startup_timeout
        self._startup_deadline = started + startup_timeout if startup_timeout > 0 else None
        stall_timeout = 0.0 if rotating else settings.stall_timeout
        self._set_state(STARTING, "TPM %s" % self.tpm_version if self.tpm_version else "")
        log.info("started TPM %s (process %d)", self.tpm_version, self._proc.pid)  # type: ignore[union-attr]

        end: Optional[RunEnd] = None
        stable_marked = False
        while end is None:
            if exit_task.done():
                self._drain_output()
                end = RunEnd("exit")
                break

            command_now = self._pop_command()
            if command_now is not None:
                kind, value = command_now
                if kind == "shutdown":
                    end = RunEnd("shutdown")
                elif kind == "pause":
                    self._apply_pause(value)
                    end = RunEnd("pause")
                elif kind == "restart":
                    end = RunEnd("manual", str(value or "manual"))
                if end is not None:
                    break

            if self._pending_end is not None:
                end, self._pending_end = self._pending_end, None
                break

            now = time.monotonic()
            if self._deferred is not None and now >= self._deferred[0]:
                end = self._deferred[1]
                end.detail = end.detail or "deferred"
                break
            if cycle_deadline is not None and now >= cycle_deadline:
                end = RunEnd("scheduled")
                break
            if (self.state in (STARTING, LOGIN) and self._startup_deadline is not None
                    and now >= self._startup_deadline):
                end = RunEnd("startup-timeout")
                break
            if self.state == ONLINE:
                if (not stable_marked and self.online_since is not None
                        and time.time() - self.online_since >= self.stable_after):
                    stable_marked = True
                    self.failures = 0
                    self._crash_loop_reported = False
                if stall_timeout > 0 and now - self._last_output >= stall_timeout:
                    quiet = self._tpm_log_quiet_for()
                    if quiet is None or quiet >= stall_timeout:
                        end = RunEnd("stalled", format_duration(now - self._last_output))
                        break
                    self._last_output = now - quiet

            deadlines = [30.0]
            if cycle_deadline is not None:
                deadlines.append(cycle_deadline - now)
            if self._deferred is not None:
                deadlines.append(self._deferred[0] - now)
            if self.state in (STARTING, LOGIN) and self._startup_deadline is not None:
                deadlines.append(self._startup_deadline - now)
            if self.state == ONLINE and stall_timeout > 0:
                deadlines.append(self._last_output + stall_timeout - now)
            await self._wait(max(0.05, min(deadlines)))

        end.was_signing_in = self.state == LOGIN
        end.uptime = time.monotonic() - started
        if self.online_since is not None:
            end.online_for = time.time() - self.online_since
        if not exit_task.done():
            self._set_state(STOPPING)
            await self._stop_child(exit_task)
            self._drain_output()
        if exit_task.done() and not exit_task.cancelled():
            code = exit_task.result()
            if code is not None and code < 0:
                end.signal = -code
            else:
                end.exit_code = code
        self._close_pty()
        end.error = self._last_error
        end.tail = "\n".join(self._tail)
        self._proc = None
        self.next_restart_at = None
        self.online_since = None
        self.logged_in = []
        self.login = None
        return end

    async def _after_run(self, end: RunEnd) -> None:
        """Decide what happens after TPM stopped: wait, alert, halt or go again."""
        settings = self.settings
        kind = end.kind
        now = time.time()
        self.last_end = {
            "kind": kind,
            "at": now,
            "detail": end.detail,
            "exit_code": end.exit_code,
            "signal": end.signal,
            "uptime": end.uptime,
        }
        if self._down_since is None or end.online_for is not None:
            self._down_since = now
        ctx = self._ctx()
        tail = redact(end.tail, self._secrets())
        error = redact(end.error, self._secrets())

        if kind in ("shutdown", "pause") or self._shutdown:
            return

        if kind in ("scheduled", "manual"):
            if kind == "scheduled":
                self.stats["planned_restarts"] += 1
                log.info("planned restart after %s", format_duration(end.uptime))
                why = "planned"
            else:
                why = "update" if end.detail == "reload" else "manual"
                log.info("restarting TPM (%s)", "settings reloaded" if why == "update" else "requested")
            self._announce = "restart"
            if kind != "scheduled" or settings["notify_scheduled_restarts"]:
                self._notify(messages.restarting(ctx, uptime=end.uptime, why=why), slot="restart")
            elif self._notifier is not None:
                self._notifier.forget("restart")
                self._announce = "quiet"
            return

        if kind == "needs-setup":
            self._halt("TPM is asking for a Minecraft name. Run: nijasc-tpm setup")
            return

        if kind == "kicked":
            # The alert was sent when the kick was seen; only the waiting is left.
            self._announce = "kick"
            if end.detail == "deferred":
                return
            delay = settings.other_location_delay if end.kick == detectors.KICK_OTHER_LOCATION \
                else settings.kick_restart_delay
            await self._hold(WAITING, "kicked; reconnecting", now + delay)
            return

        if kind == "exit" and end.was_signing_in and end.uptime >= self.signin_min_runtime:
            # The sign-in code ran out (TPM exits when that happens). Not a crash.
            log.info("the Microsoft sign-in code expired; asking for a new one")
            await self._hold(WAITING, "getting a new sign-in code", now + 3)
            return

        # Everything below is a failure: back off, and say so.
        if end.online_for is not None and end.online_for >= self.stable_after:
            self.failures = 0
            self._crash_loop_reported = False
        self.failures += 1
        delay = self._backoff()
        never_logged_in = end.online_for is None

        if self._ban_suspected and never_logged_in and kind in ("exit", "startup-timeout"):
            reason = self._ban_suspected
            self._ban_suspected = ""
            self._halt(
                "The account was kicked for what looks like a ban and could not log in again.",
                reason)
            return

        if kind == "exit":
            self.stats["crashes"] += 1
            self._announce = "crash"
            log.error("TPM %s after %s%s; restarting in %s", end.describe_exit(),
                      format_duration(end.uptime, off="0s"),
                      " (%s)" % end.error if end.error else "", format_duration(delay))
            self._notify(messages.crashed(
                ctx, how=end.describe_exit(), uptime=end.uptime, error=error, tail=tail,
                retry_in=delay, attempt=self.failures))
        elif kind == "stalled":
            self._announce = "freeze"
            delay = 0.0 if self.failures == 1 else delay
            log.error("TPM printed nothing for %s; restarting it", end.detail)
            self._notify(messages.stalled(ctx, silent_for=settings.stall_timeout))
        elif kind == "startup-timeout":
            self.startup_timeouts += 1
            self._announce = "login problem"
            waited = settings.startup_timeout
            log.error("TPM did not log in within %s; restarting in %s",
                      format_duration(waited), format_duration(delay))
            self._notify(messages.startup_timeout(
                ctx, waited=waited, retry_in=delay, attempt=self.failures, tail=tail,
                repeated=self.startup_timeouts == 3))
        else:  # spawn-failed
            self._announce = "crash"
            log.error("%s; trying again in %s", end.detail, format_duration(delay))
            self._notify(messages.crashed(
                ctx, how="could not be started", uptime=0, error=end.detail, tail="",
                retry_in=delay, attempt=self.failures))

        if self.failures >= CRASH_LOOP_AT and not self._crash_loop_reported:
            self._crash_loop_reported = True
            self._notify(messages.crash_loop(ctx, failures=self.failures,
                                             retry_every=settings.max_backoff))
        if delay > 0:
            await self._hold(WAITING, "restarting after a failure (attempt %d)" % self.failures,
                             now + delay)

    # ------------------------------------------------------------------
    # the child process and its terminal
    # ------------------------------------------------------------------

    def _child_env(self) -> Dict[str, str]:
        env = {
            key: value for key, value in os.environ.items()
            if not key.startswith(("NIJASC_TPM_", "WATCHDOG_", "PYTHON"))
            and key not in ("NOTIFY_SOCKET", "LISTEN_FDS", "LISTEN_PID", "INVOCATION_ID")
        }
        # TPM keeps the Microsoft login in $HOME/.minecraft: keep it inside the bot folder.
        env["HOME"] = str(self.paths.home)
        env["TERM"] = "xterm-256color"
        env.setdefault("LANG", "C.UTF-8")
        env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
        return env

    async def _spawn(self, command: List[str]) -> "asyncio.Future[int]":
        assert self._loop is not None
        master, slave = pty.openpty()
        try:
            with contextlib.suppress(OSError):
                fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 200, 0, 0))
            os.set_blocking(master, False)
            self._proc = await asyncio.create_subprocess_exec(
                sys.executable or "python3", "-I", SHIM, *command,
                stdin=slave, stdout=slave, stderr=slave,
                cwd=str(self.paths.home), env=self._child_env(), close_fds=True)
        except BaseException:
            os.close(master)
            os.close(slave)
            raise
        os.close(slave)
        self._master = master
        self._loop.add_reader(master, self._on_readable)
        exit_task = asyncio.ensure_future(self._proc.wait())
        exit_task.add_done_callback(lambda _future: self._wake_up())
        return exit_task

    def _close_pty(self) -> None:
        if self._master is not None:
            with contextlib.suppress(Exception):
                self._loop.remove_reader(self._master)  # type: ignore[union-attr]
            with contextlib.suppress(OSError):
                os.close(self._master)
            self._master = None

    def _signal_group(self, signum: int) -> None:
        proc = self._proc
        if proc is None or proc.returncode is not None:
            return
        try:
            os.killpg(proc.pid, signum)
        except (ProcessLookupError, PermissionError):
            # No such group (the child never became a session leader): signal it directly.
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(proc.pid, signum)

    async def _stop_child(self, exit_task: "asyncio.Future[int]") -> None:
        proc = self._proc
        if proc is None:
            return
        pgid = proc.pid
        self._signal_group(signal.SIGTERM)
        try:
            await asyncio.wait_for(asyncio.shield(exit_task), self.settings.stop_timeout)
        except asyncio.TimeoutError:
            log.warning("TPM ignored the stop request; killing it")
            self._signal_group(signal.SIGKILL)
            try:
                await asyncio.wait_for(asyncio.shield(exit_task), 10)
            except asyncio.TimeoutError:
                log.error("TPM (process %d) could not be killed", pgid)
        # Anything TPM started itself and left behind in its process group.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(pgid, signal.SIGKILL)

    def _on_readable(self) -> None:
        if self._master is None:
            return
        try:
            data = os.read(self._master, 65536)
        except (BlockingIOError, InterruptedError):
            return
        except OSError as exc:
            if exc.errno != errno.EIO:
                log.debug("reading TPM output failed: %s", exc)
            data = b""
        if not data:
            with contextlib.suppress(Exception):
                self._loop.remove_reader(self._master)  # type: ignore[union-attr]
            return
        self._feed(data)

    def _drain_output(self) -> None:
        """Collect whatever TPM printed right before it stopped."""
        if self._master is not None:
            for _ in range(256):
                try:
                    data = os.read(self._master, 65536)
                except OSError:
                    break
                if not data:
                    break
                self._feed(data)
        if self._partial:
            line, self._partial = self._partial, ""
            self._emit(line)

    def _feed(self, data: bytes) -> None:
        self._partial += self._decoder.decode(data)
        while "\n" in self._partial:
            line, self._partial = self._partial.split("\n", 1)
            self._emit(line)
        if len(self._partial) > 16384:
            line, self._partial = self._partial, ""
            self._emit(line)
        elif self._partial and not self.logged_in:
            # The name prompt has no line ending, so look at the unfinished line too.
            if detectors.clean_line(self._partial).startswith(detectors.IGN_PROMPT_TEXT):
                self._partial = ""
                self._emit(detectors.IGN_PROMPT_TEXT + "?")

    def _emit(self, raw: str) -> None:
        clean = detectors.clean_line(raw)
        if not clean:
            return
        safe = detectors.safe_for_terminal(raw)
        self._last_output = time.monotonic()
        self._recent.append(safe)
        self._tail.append(clean)
        if self._console_log is not None:
            self._console_log.info(clean)
        if self._clients:
            self._broadcast({"o": safe})
        for queue in self._subscribers:
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(safe)
        try:
            self.flips.feed(clean, self.logged_in)
        except Exception:
            log.exception("could not update the statistics")
        if self.echo:
            with contextlib.suppress(Exception):
                sys.stdout.write(safe + "\x1b[0m\n")
                sys.stdout.flush()
        try:
            self._on_line(clean)
        except Exception:
            log.exception("could not process a line of TPM output")
        self._prev_line = clean

    def write_input(self, text: str) -> bool:
        """Type a line into TPM's console."""
        if self._master is None or self._proc is None or self._proc.returncode is not None:
            return False
        text = _INPUT_UNSAFE.sub("", str(text))[:500]
        try:
            os.write(self._master, text.encode("utf-8") + b"\r")
        except OSError:
            return False
        return True

    def _on_stdin(self) -> None:
        try:
            data = os.read(sys.stdin.fileno(), 4096)
        except OSError:
            data = b""
        if not data:
            with contextlib.suppress(Exception):
                self._loop.remove_reader(sys.stdin.fileno())  # type: ignore[union-attr]
            return
        for line in data.decode("utf-8", "replace").splitlines():
            if line.strip():
                self.write_input(line)

    # ------------------------------------------------------------------
    # reacting to what TPM prints
    # ------------------------------------------------------------------

    def _believable_account(self, ign: str) -> bool:
        if not self.expected or self._uses_tokens():
            return True
        return ign in self.expected

    def _all_accounts_in(self) -> bool:
        names = self._plain_names()
        return bool(names) and not self._uses_tokens() and all(n in self.logged_in for n in names)

    def _on_line(self, line: str) -> None:
        event = detectors.detect(line)
        if event is None:
            return
        kind = event.kind

        if kind == detectors.LOGGED_IN:
            if not self._believable_account(event.ign):
                return
            if event.ign not in self.logged_in:
                self.logged_in.append(event.ign)
            self._became_online()

        elif kind == detectors.KICKED:
            if event.ign not in self.logged_in:
                return  # only an account we saw log in during this run can be kicked
            self.logged_in.remove(event.ign)
            self._on_kick(event)

        elif kind == detectors.MSA_CODE:
            # Only believed right after the library's own announcement line, and only
            # while an account is still expected to sign in.
            if self._prev_line != detectors.MSA_INTRO or self._all_accounts_in():
                return
            expires = time.time() + self.msa_code_lifetime
            self.login = {"code": event.code, "url": event.url, "expires_at": expires}
            self._startup_deadline = time.monotonic() + self.msa_code_lifetime + 60
            self._set_state(LOGIN, "enter code %s at %s" % (event.code, event.url))
            log.warning("Microsoft sign-in needed: open %s and enter the code %s",
                        event.url, event.code)
            if self._notifier is not None:
                # A replacement code edits the earlier message instead of pinging again.
                self._notify(messages.login_required(self._ctx(), code=event.code, expires_at=expires),
                             slot="login", replace=self._notifier.has("login"))

        elif kind == detectors.MSA_SIGNED_IN:
            if self.login is not None:
                self.login = None
                log.info("Microsoft sign-in completed")
                timeout = self.settings.startup_timeout
                self._startup_deadline = time.monotonic() + timeout if timeout > 0 else None
                self._set_state(STARTING, "signed in; joining Hypixel")

        elif kind == detectors.CRASH_ERROR:
            self._last_error = event.text[:500]

        elif kind == detectors.NOT_OWNED:
            self._last_error = event.text[:500]

        elif kind == detectors.IGN_PROMPT:
            if not self.logged_in and self.state in (STARTING, LOGIN):
                self._pending_end = RunEnd("needs-setup")
                self._wake_up()

        elif kind == detectors.COFL_NOT_LINKED:
            self.flips.set_cofl_linked(False)
            if not self._cofl_warned:
                self._cofl_warned = True
                log.warning("Coflnet reports that this account is not linked (free flip finder)")
                self._notify(messages.cofl_not_linked(self._ctx()))

    def _became_online(self) -> None:
        first = self.state != ONLINE
        now = time.time()
        if first:
            self.online_since = now
        self.login = None
        self.startup_timeouts = 0
        self._ban_suspected = ""
        self._last_output = time.monotonic()
        self._set_state(ONLINE)
        if not first:
            log.info("%s logged in", self.logged_in[-1])
            return
        startup = time.monotonic() - self._run_started
        log.info("online as %s after %s", ", ".join(self.logged_in), format_duration(startup, off="0s"))

        if self._notifier is None:
            return
        ctx = self._ctx()
        if self._notifier.has("login"):
            self._notify(messages.login_done(ctx), slot="login", replace=True, final=True)
        downtime = now - self._down_since if self._down_since is not None else None
        announce, self._announce = self._announce, ""
        self._down_since = None
        if announce == "quiet":
            return
        if announce == "restart":
            self._notify(messages.restarted(ctx, downtime=downtime or startup,
                                            next_restart_at=self.next_restart_at),
                         slot="restart", replace=True, final=True)
            return
        recovered = {"crash": "a crash", "kick": "a kick", "freeze": "a freeze",
                     "login problem": "a login problem"}.get(announce, "")
        self._notify(messages.online(ctx, startup=startup, next_restart_at=self.next_restart_at,
                                     recovered_from=recovered, downtime=downtime))

    def _on_kick(self, event: detectors.Event) -> None:
        settings = self.settings
        self.stats["kicks"] += 1
        reason = redact(event.text, self._secrets())
        ctx = messages.Context(self.host, [event.ign], self.tpm_version)
        if event.kick == detectors.KICK_OTHER_LOCATION:
            delay = settings.other_location_delay
            log.warning("%s was kicked: logged in from another location; staying offline for %s",
                        event.ign, format_duration(delay, off="0s"))
            self._notify(messages.other_location(ctx, ign=event.ign, wait=delay))
        elif event.kick == detectors.KICK_BANNED:
            delay = settings.kick_restart_delay
            self._ban_suspected = reason
            log.error("%s was kicked and the reason mentions a ban: %s", event.ign, reason)
            self._notify(messages.ban_suspected(ctx, ign=event.ign, reason=reason, retry_in=delay))
        else:
            delay = settings.kick_restart_delay
            log.warning("%s was kicked: %s; reconnecting in %s", event.ign, reason,
                        format_duration(delay, off="0s"))
            self._notify(messages.kicked(ctx, ign=event.ign, reason=reason, retry_in=delay))

        end = RunEnd("kicked", kick=event.kick, ign=event.ign)
        if self.logged_in:
            # Other accounts are still flipping: let them, and restart everything later.
            deadline = time.monotonic() + delay
            if self._deferred is None or deadline < self._deferred[0]:
                self._deferred = (deadline, end)
        else:
            self._pending_end = end
        self._wake_up()

    # ------------------------------------------------------------------
    # housekeeping
    # ------------------------------------------------------------------

    def _tpm_log_quiet_for(self) -> Optional[float]:
        """Seconds since TPM last wrote to its own (much chattier) log file."""
        try:
            return max(0.0, time.time() - os.stat(str(self.paths.tpm_logs / "latest.log")).st_mtime)
        except OSError:
            return None

    def _find_strays(self) -> List[int]:
        """Other copies of *our* TPM program that are still running."""
        home = os.path.realpath(str(self.paths.home))
        mine = self._proc.pid if self._proc is not None else -1
        found: List[int] = []
        try:
            entries = os.listdir("/proc")
        except OSError:
            return found
        for entry in entries:
            if not entry.isdigit() or int(entry) in (mine, os.getpid()):
                continue
            try:
                exe = os.readlink("/proc/%s/exe" % entry)
            except OSError:
                continue
            if exe.endswith(" (deleted)"):
                exe = exe[: -len(" (deleted)")]
            if os.path.dirname(exe) == home and updater.BINARY_RE.match(os.path.basename(exe)):
                found.append(int(entry))
        return found

    async def _stop_strays(self) -> None:
        strays = self._find_strays()
        if not strays:
            return
        log.warning("stopping %d leftover TPM process(es) in %s: %s", len(strays), self.paths.home,
                    ", ".join(map(str, strays)))
        for pid in strays:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGTERM)
        for _ in range(30):
            await asyncio.sleep(0.1)
            if not self._find_strays():
                return
        for pid in self._find_strays():
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGKILL)

    def _clean_tpm_logs(self) -> None:
        """TPM writes a new dated log file on every start; remove the old ones."""
        days = int(self.settings["tpm_log_retention_days"])
        if days <= 0:
            return
        cutoff = time.time() - days * 86400
        try:
            names = os.listdir(str(self.paths.tpm_logs))
        except OSError:
            return
        for name in names:
            if not _TPM_DATED_LOG.match(name):
                continue
            path = self.paths.tpm_logs / name
            with contextlib.suppress(OSError):
                info = os.lstat(str(path))
                if os.path.isfile(str(path)) and not os.path.islink(str(path)) and info.st_mtime < cutoff:
                    os.unlink(str(path))

    # ------------------------------------------------------------------
    # control channel
    # ------------------------------------------------------------------

    def _broadcast(self, obj: Dict[str, Any]) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n"
        for writer in list(self._clients):
            try:
                if writer.transport.get_write_buffer_size() > 1024 * 1024:
                    raise ConnectionError("client too slow")
                writer.write(data)
            except Exception:
                self._clients.discard(writer)
                with contextlib.suppress(Exception):
                    writer.close()

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        def reply(obj: Dict[str, Any]) -> None:
            writer.write(json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n")

        try:
            sock = writer.get_extra_info("socket")
            uid = control.peer_uid(sock) if sock is not None else None
            if uid is not None and uid not in (0, os.geteuid()):
                reply({"ok": False, "error": "not allowed"})
                return
            try:
                raw = await asyncio.wait_for(reader.readline(), 10)
                request = json.loads(raw.decode("utf-8", "replace")) if raw.strip() else None
            except (asyncio.TimeoutError, ValueError, asyncio.LimitOverrunError):
                request = None
            if not isinstance(request, dict) or not isinstance(request.get("cmd"), str):
                reply({"ok": False, "error": "malformed request"})
                return
            cmd = request["cmd"]

            if cmd == "status":
                reply(self.status())
            elif cmd == "restart":
                self._request_restart("manual")
                reply({"ok": True})
            elif cmd == "reload":
                self._request_restart("reload")
                reply({"ok": True})
            elif cmd == "pause":
                seconds = request.get("seconds")
                if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and seconds > 0:
                    self.request_pause(min(float(seconds), 365 * 86400.0))
                else:
                    self.request_pause(None)
                reply({"ok": True})
            elif cmd == "resume":
                self.request_resume()
                reply({"ok": True})
            elif cmd == "update":
                self.request_update()
                reply({"ok": True})
            elif cmd == "web-reload":
                self._load_config()
                await self._apply_web()
                reply({"ok": True, "web": self.status()["web"], "tunnel": self.tunnel_status()})
            elif cmd == "stop":
                self._request_shutdown("stop command")
                reply({"ok": True})
            elif cmd == "send":
                text = request.get("text")
                if not isinstance(text, str) or not text.strip():
                    reply({"ok": False, "error": "nothing to send"})
                elif self.write_input(text):
                    reply({"ok": True})
                else:
                    reply({"ok": False, "error": "TPM is not running right now"})
            elif cmd == "attach":
                reply({"ok": True, "state": self.state, "detail": self.state_detail})
                for line in list(self._recent):
                    reply({"o": line})
                await writer.drain()
                self._clients.add(writer)
                while True:
                    raw = await reader.readline()
                    if not raw:
                        break
                    try:
                        obj = json.loads(raw.decode("utf-8", "replace"))
                    except ValueError:
                        continue
                    if isinstance(obj, dict) and isinstance(obj.get("i"), str) and obj["i"].strip():
                        if not self.write_input(obj["i"]):
                            reply({"n": "TPM is not running right now"})
            else:
                reply({"ok": False, "error": "unknown command '%s'" % cmd[:40]})
            await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError, ValueError, asyncio.LimitOverrunError):
            pass
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("control connection failed")
        finally:
            self._clients.discard(writer)
            with contextlib.suppress(Exception):
                writer.close()


class _PrivateRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """Log files can contain chat and account names: readable by the owner only,
    whatever the umask of the process happens to be."""

    def _open(self):  # type: ignore[no-untyped-def]
        stream = super()._open()
        with contextlib.suppress(OSError, ValueError):
            os.fchmod(stream.fileno(), 0o600)
        return stream


def _close_console_logger() -> None:
    logger = logging.getLogger("nijasc_tpm.console")
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


def _make_console_logger(path: Path) -> logging.Logger:
    """TPM's console output, kept in a small rotating file."""
    logger = logging.getLogger("nijasc_tpm.console")
    logger.propagate = False
    logger.setLevel(logging.INFO)
    _close_console_logger()
    handler = _PrivateRotatingFileHandler(
        str(path), maxBytes=5 * 1024 * 1024, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s | %(message)s", "%Y-%m-%d %H:%M:%S"))
    logger.addHandler(handler)
    return logger


def setup_logging(paths: Paths, *, verbose: bool = False) -> None:
    """Scheduler log: a rotating file plus stderr (journald when run by systemd)."""
    root = logging.getLogger("nijasc_tpm")
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()
    paths.ensure()
    file_handler = _PrivateRotatingFileHandler(
        str(paths.scheduler_log), maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S"))
    root.addHandler(file_handler)

    stream = logging.StreamHandler(sys.stderr)
    if os.environ.get("JOURNAL_STREAM"):
        # journald adds its own timestamps.
        stream.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
    else:
        stream.setFormatter(_PrettyFormatter(sys.stderr.isatty()))
    root.addHandler(stream)


class _PrettyFormatter(logging.Formatter):
    _COLOURS = {"WARNING": "\x1b[33m", "ERROR": "\x1b[31m", "CRITICAL": "\x1b[31m"}

    def __init__(self, colour: bool):
        super().__init__()
        self.colour = colour and not os.environ.get("NO_COLOR")

    def format(self, record: logging.LogRecord) -> str:
        stamp = time.strftime("%H:%M:%S", time.localtime(record.created))
        text = record.getMessage()
        if record.exc_info:
            text += "\n" + self.formatException(record.exc_info)
        if not self.colour:
            return "%s [nijasc-tpm] %s" % (stamp, text)
        colour = self._COLOURS.get(record.levelname, "\x1b[36m")
        return "\x1b[2m%s\x1b[0m %s[nijasc-tpm]\x1b[0m %s" % (stamp, colour, text)


def run(paths: Paths, *, echo: Optional[bool] = None, verbose: bool = False) -> int:
    """Run the supervisor until it is told to stop."""
    os.umask(0o077)
    setup_logging(paths, verbose=verbose)
    supervisor = Supervisor(paths, echo=echo)
    try:
        return asyncio.run(supervisor.run())
    except AlreadyRunning as exc:
        log.error("%s", exc)
        return 3
    except KeyboardInterrupt:
        return 130

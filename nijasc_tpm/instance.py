"""One TPM process: started, watched, restarted and reported on.

TPM runs as a child process on a pseudo-terminal that this program owns. That
gives three things the old screen-based approach never had:

* the real exit status the moment TPM stops,
* every line TPM prints, as it prints it,
* a way to stop exactly our TPM (and nothing else on the machine).

What TPM prints is the only way to know that a bot was kicked, needs a
Microsoft sign-in or is stuck, so the output is read line by line and turned
into events (see detectors.py).

There is one Instance per account. Each has its own folder (config.json5, the
saved login, TPM's data and logs), its own TPM process, its own statistics and
its own console, and decides for itself when its TPM is restarted: what happens
to one account never touches another. What the accounts share - the settings of
nijasc-tpm, the dashboard, the tunnel, the downloaded TPM program - belongs to
the Supervisor (supervisor.py), which every Instance reaches as ``self.sup``.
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
import struct
import sys
import termios
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Deque, Dict, List, Optional, Sequence, Set, Tuple

from . import APP_NAME, accounts, detectors, flipclock, flow, licenses, liquidate, menus, messages, netstat, panel, screens, tpmconfig, updater, upkeep, worth
from .durations import format_duration
from .fsutil import atomic_write, redact
from .notifier import Notifier, Target
from .paths import Paths
from .stats import Stats
from .webhook import is_webhook_url

if TYPE_CHECKING:
    from .supervisor import Supervisor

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

CRASH_LOOP_AT = 5           # consecutive failures before the loud alert
SHIM = str(Path(__file__).with_name("_ptyshim.py"))
_TPM_DATED_LOG = re.compile(r"^\d{1,2}-\d{1,2}-\d{2}_\d{1,2}-\d{2}(?:am|pm)\.log\Z")
_INPUT_UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f]")

# What every account takes from the scheduler: its settings, and the timings the
# test-suite shortens. Read through, never copied, so a change applies to all at once.
_FROM_SCHEDULER = frozenset((
    "settings", "host", "echo", "_loop", "stable_after", "guard_every", "base_backoff", "signin_min_runtime",
    "msa_code_lifetime", "outdated_check_every", "cofl_ask_every", "cofl_ask_after", "worth_every", "clock_every",
    "shot_check_every", "shot_wait", "cofl_pace", "cofl_answer", "upkeep_tick", "upkeep_quiet", "upkeep_patience"))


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


# What the dashboard can reset on its own (Settings > Danger zone): the flips that were counted,
# the worth over time with the flipping time, the network measurements, the screenshots.
DATA_KINDS = ("stats", "worth", "network", "screens")


class Refused(Exception):
    """Something the dashboard asked for cannot be done right now; the text says why."""


class _AccountLog:
    """The scheduler's log. With several accounts every line says which one it is about."""

    def __init__(self, instance: "Instance"):
        self._instance = instance

    def _line(self, message: str) -> str:
        instance = self._instance
        if len(instance.sup.instances) < 2:
            return message
        return "%s: %s" % (instance.label.replace("%", "%%"), message)

    def debug(self, message: str, *args: Any, **kwargs: Any) -> None:
        log.debug(self._line(message), *args, **kwargs)

    def info(self, message: str, *args: Any, **kwargs: Any) -> None:
        log.info(self._line(message), *args, **kwargs)

    def warning(self, message: str, *args: Any, **kwargs: Any) -> None:
        log.warning(self._line(message), *args, **kwargs)

    def error(self, message: str, *args: Any, **kwargs: Any) -> None:
        log.error(self._line(message), *args, **kwargs)

    def exception(self, message: str, *args: Any, **kwargs: Any) -> None:
        log.exception(self._line(message), *args, **kwargs)


class Instance:
    def __init__(self, sup: "Supervisor", ident: str, paths: Paths):
        self.sup = sup
        self.id = ident
        self.paths = paths
        self.log = _AccountLog(self)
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
        # Set while TPM is stopped because Hypixel wants a newer Minecraft version
        # than TPM speaks: {"needs", "tpm", "since", "auto", "checked_at"}.
        self.outdated: Optional[Dict[str, Any]] = None
        self.paused_until: Optional[float] = None
        self.resume_at: Optional[float] = None
        self.next_restart_at: Optional[float] = None
        self.online_since: Optional[float] = None
        self.expected: List[str] = []
        self.logged_in: List[str] = []
        self.login: Optional[Dict[str, Any]] = None

        self._wake: Optional[asyncio.Event] = None
        self._notifier: Optional[Notifier] = None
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
        self._panel_cache: Optional[Tuple[float, Dict[str, Any]]] = None
        self.worth = worth.History(paths.runtime / "worth.json")
        self._worth_looks: List[Dict[str, Any]] = []        # the sums of the last three looks (see steady_worth)
        self._panel_asked: Dict[str, float] = {}
        self.net = netstat.Monitor(paths.runtime / "network.json")
        # When exactly the account was flipping (see flipclock.py), and what its TPM said
        # about that in this run: account name -> flipping. Empty: this TPM does not say.
        self.clock = flipclock.FlipClock(paths.runtime / "flipping.json")
        self._flip_said: Dict[str, bool] = {}
        # What became of the flips of the last hour (see flow.py): read off the console, kept in memory.
        self.flow = flow.Flow()
        # Pictures of what the bot sees (see screens.py): kept whenever asked, and by itself.
        self.shots = screens.Library(paths.runtime / "screens")
        self._shot_asked = -60.0
        self._new_session = ""          # a Coflnet session TPM wrote into its config after it was started
        self._upkeep_waiting: Optional[float] = None       # since when a step of the upkeep waits for a pause between flips
        self._recording_until: Optional[float] = None      # until when TPM writes down the menus it opens (menus.py)
        # Where each account is, as its screen last said: name -> (the file's stamp, when it was written, the place).
        self._where: Dict[str, Tuple[int, int, Optional[Dict[str, str]]]] = {}
        self._subscribers: Set["asyncio.Queue[str]"] = set()
        self._tasks: List["asyncio.Task[None]"] = []
        self._force_update = False

        self._stop = False              # this account is being taken away (see Supervisor.remove_instance)
        self._cmd_restart: Optional[str] = None
        self._cmd_pause: Optional[float] = None
        self._cmd_resume = False

        self._run_started = 0.0
        self._run_started_wall = 0.0
        self._last_output = 0.0
        self._startup_deadline: Optional[float] = None
        self._deferred: Optional[Tuple[float, RunEnd]] = None
        self._pending_end: Optional[RunEnd] = None
        self._last_error = ""
        self._announce = ""            # why the next "online" message is special
        # When a TPM that ran but was not well (see _run_once: it could not flip) was last
        # restarted for it. Kept across runs: that is done at most every guard_every seconds.
        self._guard_restart_at: Optional[float] = None
        self._down_since: Optional[float] = None
        self._ban_suspected = ""
        self._crash_loop_reported = False
        self._download_reported = False
        self._cofl_warned = False
        # Coflnet's sign-in, followed up by the scheduler (see _cofl_step). Times are monotonic.
        self._cofl_due: Optional[float] = None     # when Coflnet is asked next
        self._cofl_since = 0.0                     # when the link that is waited for came
        self._cofl_fast_until = 0.0                # the link was opened on the dashboard: ask often until then
        self._cofl_followups = 0                   # questions left after a sign-in or a bid
        self._cofl_bid = False                     # ... they are about a bid that was placed
        self._cofl_who = ""                        # ... and whom they are about
        # Keeping the auction house in order (upkeep.py): where each account is in its round,
        # and whether everything in the inventory is sold regularly ("Sell regularly", kept on disk).
        self.upkeep = upkeep.Rounds()
        self._upkeep_file = paths.runtime / "upkeep.json"
        self.regular_sell = self._read_regular_sell()
        # While Coflnet is asked about licences: every line TPM prints, with when (see ask_coflnet).
        self._cofl_heard: Optional[List[Tuple[float, str]]] = None
        self._rotation_warned = False
        self._last_status_text = ""

    def __getattr__(self, name: str) -> Any:
        # Only reached for what is not set on the account itself.
        if name in _FROM_SCHEDULER:
            try:
                return self.__dict__["sup"].__dict__[name]
            except KeyError:
                pass
        raise AttributeError("%s has no attribute %r" % (type(self).__name__, name))

    @property
    def _shutdown(self) -> bool:
        """True once this account's TPM is to stay down: the scheduler stops, or the
        account is being removed."""
        return self._stop or self.sup._shutdown

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    @property
    def names(self) -> List[str]:
        """The Minecraft names of this account that can be shown: who is online, else who is
        configured. A login by token has no name until it is online."""
        return list(self.logged_in) or self._plain_names()

    @property
    def label(self) -> str:
        """What this account is called in logs and lists."""
        names = self.names
        if names:
            return ", ".join(names)
        return "(token login)" if self.expected else self.id

    # ------------------------------------------------------------------
    # configuration
    # ------------------------------------------------------------------

    def load_config(self) -> None:
        """Read this account's config.json5 again."""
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

    def _line_names(self) -> List[str]:
        """The accounts whose lines TPM may print with "<account>: " in front: every one it was
        told to run, logged in right now or not. A TPM with several accounts keeps that prefix
        while one of them is away (kicked, signing in again), and what the others buy and sell
        in that time still has to be counted."""
        names = self._plain_names()
        names.extend(name for name in self.logged_in if name not in names)
        return names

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
        found = [tpmconfig.session(self.tpm_config), self._new_session]
        found += [name for name in self.expected if len(name) > 16]
        return tuple(item for item in found if item)

    def _learn_session(self) -> None:
        """A TPM that starts without a Coflnet session makes one up and writes it into its
        config. The config was read before that: look once more, so that the new session is
        kept out of the console like the old one was. Only the session is taken from the file;
        everything else stays as it was read when this TPM was started."""
        try:
            self._new_session = tpmconfig.session(tpmconfig.read(self.paths.tpm_config))
        except tpmconfig.TPMConfigError:
            pass

    def _notify(self, message: messages.Message, **kwargs: Any) -> None:
        # A node without a webhook of its own has the main post its messages (nodes.py).
        agent = getattr(self.sup, "agent", None)
        if agent is not None and agent.relay(self, message, kwargs):
            return
        if self._notifier is not None:
            self._notifier.send(message, **kwargs)

    # ------------------------------------------------------------------
    # state
    # ------------------------------------------------------------------

    def _set_state(self, state: str, detail: str = "") -> None:
        if state != self.state:
            self.state_since = time.time()
            self.log.debug("state: %s -> %s %s", self.state, state, detail)
        self.state = state
        self.state_detail = detail
        self._update_clock()
        self._publish_status()

    def _flipping_now(self) -> bool:
        """Is this account able to flip at this moment? Its TPM says so itself, one line
        whenever that changes. A TPM that does not (an older one, or another program behind
        a custom start command) is taken to flip while it is online and connected to Coflnet."""
        if self.state != ONLINE or not self.running:
            return False
        if self._flip_said:
            return any(self._flip_said.values())
        return bool(self.flips.cofl.get("connected"))

    def _update_clock(self) -> None:
        self.clock.set(self._flipping_now())

    async def _clock_loop(self) -> None:
        """While the account flips: write down every few seconds that it still does."""
        while True:
            await asyncio.sleep(self.clock_every)
            self.clock.beat()

    def _publish_status(self) -> None:
        text = self.status_text()
        if text != self._last_status_text:
            self._last_status_text = text
            self.sup._publish_status()

    def status_text(self) -> str:
        """The state in a few words, for systemd's status line."""
        if self.state == ONLINE and self.logged_in:
            return "online as %s" % ", ".join(self.logged_in)
        if self.state_detail:
            return "%s: %s" % (self.state, self.state_detail)
        return self.state

    def status(self) -> Dict[str, Any]:
        """Everything about this account that `nijasc-tpm status` and the dashboard show."""
        pid = self._proc.pid if self.running else None  # type: ignore[union-attr]
        target = self._webhook_target()
        return {
            "id": self.id,
            "label": self.label,
            "state": self.state,
            "detail": self.state_detail,
            "state_since": self.state_since,
            "started_at": self.started_at,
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
            "outdated": dict(self.outdated) if self.outdated else None,
            "login": dict(self.login) if self.login else None,
            "failures": self.failures,
            "stats": dict(self.stats),
            "last_end": self.last_end,
            "notifications": target is not None,
            "discord": {"sent": self._notifier.sent, "failed": self._notifier.failed}
            if self._notifier else None,
            "problems": [self.tpm_config_error] if self.tpm_config_error else [],
            "cofl": self.flips.cofl_view(),
            "money": self.money(),
            "cofl_settings": self.cofl_settings(),
            "flipping": self.clock.flipping,
            # the flips of the last hour: offered, blocked by the settings, bought, lost (flow.py)
            "flow": self.flow.view(),
        }

    # ------------------------------------------------------------------
    # start and end
    # ------------------------------------------------------------------

    def open(self) -> None:
        """Get ready to run: the folder, the console log, the config and the Discord queue.
        Needs the event loop."""
        self._wake = asyncio.Event()
        self.paths.ensure()
        self._console_log = _make_console_logger(self.paths.console_log, self.id)
        self.load_config()
        self._notifier = Notifier(self._webhook_target)
        self._notifier.start()

    async def run(self) -> None:
        """Look after this account's TPM until the scheduler stops or the account is removed."""
        assert self._loop is not None
        self._tasks = [self._loop.create_task(self._network_loop()), self._loop.create_task(self._worth_loop()),
                       self._loop.create_task(self._clock_loop()), self._loop.create_task(self._shots_loop()),
                       self._loop.create_task(self._cofl_loop()), self._loop.create_task(self._upkeep_loop())]
        while not self._shutdown:
            try:
                await self._main_loop()
            except asyncio.CancelledError:
                raise
            except Exception:
                # A mistake in here must not take the other accounts down with it: stop this
                # TPM, say so, and start over.
                self.log.exception("looking after TPM failed unexpectedly; starting over")
                self.kill()
                self._proc = None
                if await self._hold(WAITING, "an internal error; starting again", time.time() + 5.0) == "shutdown":
                    break

    def kill(self) -> None:
        """Whatever went wrong, never leave TPM running without somebody watching it."""
        if self.running:
            self._signal_group(signal.SIGKILL)
        self._close_pty()

    async def close(self) -> None:
        """The end of run(): stop what belongs to this account and save what it counted."""
        for task in self._tasks:
            task.cancel()
        self._tasks = []
        self.kill()
        self._set_state(STOPPED)
        self.clock.set(False)
        self.flips.save(force=True)
        self.net.save()
        for writer in list(self._clients):
            with contextlib.suppress(Exception):
                writer.close()
        self._clients.clear()
        if self._notifier is not None:
            await self._notifier.close()
        _close_console_logger(self.id)

    def request_stop(self) -> None:
        """Take this account down for good (it is being removed)."""
        self._stop = True
        self._wake_up()

    # ------------------------------------------------------------------
    # used by the dashboard and the control channel
    # ------------------------------------------------------------------

    def subscribe(self, queue: "asyncio.Queue[str]") -> None:
        self._subscribers.add(queue)

    def unsubscribe(self, queue: "asyncio.Queue[str]") -> None:
        self._subscribers.discard(queue)

    def recent_lines(self) -> List[str]:
        return list(self._recent)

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
        """Take the bot offline for ``seconds``, or until it is resumed: for None, for nothing,
        and for anything that is no length of time (a number that is none included)."""
        timed = isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and 0 < seconds < math.inf
        self._cmd_pause = time.time() + seconds if timed else math.inf
        self._wake_up()

    def network_view(self) -> Dict[str, Any]:
        """What the dashboard's Network tab shows."""
        return self.net.view(plan=str(self.flips.cofl.get("tier") or ""),
                             enabled=bool(self.settings["network_checks"]))

    async def _network_loop(self) -> None:
        """Sample the speed of the connection, the machine and TPM (see netstat.py)."""
        asked = 0.0
        while True:
            await asyncio.sleep(self.net.interval)
            enabled = bool(self.settings["network_checks"])
            pid = self._proc.pid if self.running else None  # type: ignore[union-attr]
            try:
                await self.net.sample(pid, network=enabled)
            except Exception:
                self.log.exception("could not take a network sample")
            # Coflnet's own figures: how long flips take to arrive and whether it holds
            # them back. TPM only takes plain commands while it runs a single account.
            if (enabled and self.state == ONLINE and len(self.expected) == 1
                    and self.online_since is not None
                    and time.time() - self.online_since >= self.cofl_ask_after
                    and time.monotonic() - asked >= self.cofl_ask_every):
                asked = time.monotonic()
                if self.write_input("/cofl ping"):
                    await asyncio.sleep(2.0)
                    self.write_input("/cofl delay")

    # -- purse, inventory and auctions (what TPM writes down, see panel.py) --

    def _panel_names(self) -> List[str]:
        """The accounts TPM may have written data for."""
        names = list(self._plain_names())
        names.extend(name for name in self.logged_in if name not in names)
        if self._uses_tokens() or not names:
            # With tokens a name is only known once it has logged in: take what is there.
            with contextlib.suppress(OSError):
                for path in sorted(self.paths.saved_data.glob("panel-*.json")):
                    name = path.name[len("panel-"):-len(".json")]
                    if name not in names:
                        names.append(name)
        return names[:32]

    def _panel_overview(self, fresh: bool = False) -> Dict[str, Any]:
        """Everything TPM wrote down about the accounts. Read at most every few seconds."""
        now = time.monotonic()
        if not fresh and self._panel_cache is not None and now - self._panel_cache[0] < 5.0:
            return self._panel_cache[1]
        try:
            value = panel.overview(self.paths.saved_data, self._panel_names())
        except Exception:
            self.log.exception("could not read what TPM wrote down about the accounts")
            value = panel.overview(self.paths.saved_data, [])
        self._panel_cache = (now, value)
        return value

    def money(self) -> Optional[Dict[str, Any]]:
        """Purse and worth of all accounts, for the overview."""
        return panel.money(self._panel_overview())

    def cofl_settings(self) -> Optional[Dict[str, Any]]:
        """The main flip settings Coflnet uses, for the overview."""
        return panel.cofl_brief(self._panel_overview())

    def sample_worth(self, now: Optional[float] = None) -> bool:
        """Write down what the accounts are worth (purse plus auctions), if a sample is due."""
        view = self._panel_overview(fresh=True)
        # Nobody online: nothing changed that TPM could know of. Purse or auction house not
        # read yet: the sum would be too low by exactly that.
        if not panel.loaded(view):
            return False
        return self.worth.add(view["totals"], now)

    def steady_worth(self, now: Optional[float] = None) -> bool:
        """What the loop calls every minute: write down what the accounts are worth if a sample
        is due, taking the middle one of the last three looks.

        A single look can fall into the moment in which TPM has written one half of a change
        and not the other: the coins of a sale are off the list of auctions and not in the purse
        yet. Such a look is wrong by the whole price, and written down it stays in the line of
        the worth and in every profit worked out from it. Of three looks a minute apart at most
        one is such a moment, and the middle one never is."""
        view = self._panel_overview(fresh=True)
        if not panel.loaded(view):
            self._worth_looks.clear()
            return False
        self._worth_looks.append(view["totals"])
        del self._worth_looks[:-3]
        if len(self._worth_looks) < 3:
            return False
        middle = sorted(self._worth_looks, key=lambda totals: totals["total"])[1]
        return self.worth.add(middle, now)

    async def _worth_loop(self) -> None:
        while True:
            await asyncio.sleep(self.worth_every)
            try:
                self.steady_worth()
            except Exception:
                self.log.exception("could not write down what the accounts are worth")

    def items_view(self) -> Dict[str, Any]:
        view = dict(self._panel_overview(fresh=True))
        view["running"] = self._proc is not None and self._proc.returncode is None
        view["now"] = time.time()
        return view

    def items_action(self, action: str, account: str, items: Any = None) -> str:
        """Ask TPM (through its console) to do something for the dashboard's Items tab.

        Returns what was asked for, in words. Raises Refused when it cannot be done.
        """
        view = panel.read(self.paths.saved_data, account) if account in self._panel_names() else None
        if view is None:
            raise Refused("There is no data for that account yet.")
        if self._proc is None or self._proc.returncode is not None or not view["live"]:
            raise Refused("%s is not online right now." % account)
        now = time.monotonic()
        if now - self._panel_asked.get(account, -60.0) < 3.0:
            raise Refused("One thing at a time: the last request was a moment ago.")
        if action == "refresh":
            command, done = "/nt refresh", "Looking at the auction house"
        elif action == "relist":
            if not view["totals"]["expired_count"] and view["totals"]["auctions_known"]:
                raise Refused("No expired auctions are known. Press Refresh first if that is out of date.")
            command, done = "/nt relist", "Collecting the expired auctions and listing them again"
        elif action == "collect":
            if not view["totals"]["sold_count"] and view["totals"]["auctions_known"]:
                raise Refused("No sold auctions are waiting. Press Refresh first if that is out of date.")
            command, done = "/nt collect", "Collecting the coins of the sold auctions"
        elif action == "sell":
            command = panel.sell_command(view, items)
            if command is None:
                raise Refused("None of the chosen items can be sold.")
            done = "Listing the chosen items"
        elif action == "cut":
            command = panel.cut_command(view, items)
            if command is None:
                raise Refused("That auction is not running any more. Press Refresh.")
            done = "Taking the auction back to list it cheaper"
        else:
            raise Refused("Unknown action.")
        # The account's full name in front works with one account and with several.
        if not self.write_input("%s %s" % (account, command), limit=1200):
            raise Refused("TPM is not running right now.")
        self._panel_asked[account] = now
        self._panel_cache = None
        self.log.info("dashboard: %s for %s", command.split(" ", 2)[1], account)
        return done

    # -- keeping the auction house in order (upkeep.py) -------------------------

    def _read_regular_sell(self) -> bool:
        try:
            data = json.loads(self._upkeep_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return isinstance(data, dict) and data.get("sell_inventory") is True

    def set_regular_sell(self, on: bool) -> None:
        """Switch "Sell regularly" for this account: every round, everything in its inventory
        that can be sold is listed. Kept across restarts."""
        self.regular_sell = bool(on)
        with contextlib.suppress(OSError):
            atomic_write(self._upkeep_file, json.dumps({"sell_inventory": self.regular_sell}), 0o600)
        self.log.info("selling the inventory regularly: %s", "on" if self.regular_sell else "off")

    def upkeep_step(self, now: Optional[float] = None) -> List[Tuple[str, str]]:
        """Ask each account of this TPM for the next step of its round, if one is due. Returns
        what was asked for, as (account, step)."""
        now = time.monotonic() if now is None else now
        asked: List[Tuple[str, str]] = []
        if not self.settings["upkeep"] or not self.running or self.state != ONLINE:
            return asked
        # Flips come in bursts, and a step takes the bot for a second or more: a flip that arrives
        # meanwhile has to wait, and is mostly gone by then. So no step right after a flip came;
        # it is asked at the next look instead. Not for ever, though: with flips coming all the
        # time, the step is taken once it has waited two minutes.
        if 0 <= time.time() - self.flow.offered_at < self.upkeep_quiet:
            if self._upkeep_waiting is None:
                self._upkeep_waiting = now
            if now - self._upkeep_waiting < self.upkeep_patience:
                return asked
        self._upkeep_waiting = None
        plan = self.sup.liquidation
        if plan.state == "running" and self.id in plan.accounts:
            return asked                    # it is selling out: that goes through all of this itself
        for account in self._panel_overview(fresh=True)["accounts"]:
            self.upkeep.heard(account)          # how the step before went: the bot's note says
            step = self.upkeep.step(account, self.regular_sell, now)
            if step is None or account["name"] not in self._panel_names():
                continue
            if self.write_input(self._for_account(account["name"], upkeep.COMMANDS[step]), limit=200):
                self._panel_asked[account["name"]] = time.monotonic()
                self._panel_cache = None
                self.upkeep.sent(account["name"], step, time.time())
                self.log.info("upkeep: %s", upkeep.WORDS[step])
                asked.append((account["name"], step))
        return asked

    def upkeep_troubles(self) -> List[Dict[str, Any]]:
        """The upkeep's steps that keep failing for an account of this TPM (see upkeep.Rounds)."""
        return self.upkeep.troubles(time.time()) if self.settings["upkeep"] else []

    # -- the game's menus, recorded for the checks (menus.py) -------------------

    def menus_view(self) -> Dict[str, Any]:
        """Which menus TPM has recorded, and whether it is recording right now."""
        view = menus.listing(menus.folder_of(self.paths.saved_data))
        left = max(0.0, self._recording_until - time.time()) if self._recording_until else 0.0
        view.update(recording=left > 0, seconds_left=int(left), online=self.running and self.state == ONLINE)
        return view

    def menus_record(self, on: bool) -> None:
        """Tell TPM to write down every menu it opens, or to stop. It stops by itself after
        half an hour: writing a menu down takes a moment each time one opens, and nobody
        remembers to switch such a thing off. Raises Refused when there is nobody to tell."""
        if on and (not self.running or self.state != ONLINE):
            raise Refused("%s is not online right now." % self.label)
        told = False
        for name in (self.logged_in or self._plain_names() or [""]):
            told = self.write_input(self._for_account(name, "/nt record %s" % ("on" if on else "off")), limit=200) or told
        if on and not told:
            raise Refused("TPM is not running right now.")
        self._recording_until = time.time() + menus.RECORD_FOR if on else None
        self.log.info("recording the game's menus: %s", "on" if on else "off")

    def _menus_tick(self) -> None:
        if self._recording_until is not None and time.time() >= self._recording_until:
            with contextlib.suppress(Refused):
                self.menus_record(False)
            self._recording_until = None

    async def _upkeep_loop(self) -> None:
        while True:
            await asyncio.sleep(self.upkeep_tick)
            try:
                self._menus_tick()
                self.upkeep_step()
            except Exception:
                self.log.exception("the upkeep could not take its next step")

    def liquidation_send(self, account: str, step: str) -> bool:
        """Type one step of a liquidation (liquidate.COMMANDS) into TPM's console for an
        account. False if there is nobody to type it to."""
        command = liquidate.COMMANDS.get(step)
        if command is None or not self.running or account not in self._panel_names():
            return False
        if not self.write_input(self._for_account(account, command), limit=200):
            return False
        self._panel_asked[account] = time.monotonic()
        self._panel_cache = None
        self.log.info("liquidation: %s", liquidate.WORDS[step])
        return True

    # -- pictures of what the bot sees (what TPM writes down, see screens.py) --

    def screen_now(self) -> Optional[Dict[str, Any]]:
        """What is on the screen right now, as TPM last wrote it down. None while no account
        of this bot is in the game (or its TPM is one that does not write it)."""
        for name in self._panel_names():
            shot = screens.read(self.paths.saved_data, name)
            if shot is not None and shot["live"]:
                return shot
        return None

    def locations(self, now: Optional[float] = None) -> List[Dict[str, str]]:
        """Where each account of this bot is in the game right now (see screens.location):
        its island, the hub, a lobby, limbo. Only what its scoreboard said in this run and
        within the last minute and a half is told; an account nothing is known of is left out.
        The screen is read again only when TPM wrote it anew."""
        found: List[Dict[str, str]] = []
        if not self.running:
            return found
        now = time.time() if now is None else now
        for name in self._panel_names():
            stamp = screens.written(self.paths.saved_data, name)
            if not stamp:
                continue
            known = self._where.get(name)
            if known is None or known[0] != stamp:
                shot = screens.read(self.paths.saved_data, name, now)
                known = (stamp, shot["at"] if shot else 0, screens.location(shot))
                self._where[name] = known
            _, at, place = known
            if place is not None and at >= self._run_started_wall - 1 and 0 <= now - at <= screens.FRESH:
                found.append(dict(place, name=name))
        return found

    def keep_shot(self, auto: bool) -> Optional[Dict[str, Any]]:
        """Put what is on the screen into the library. Returns how it is listed there."""
        shot = self.screen_now() if self.running else None
        return self.shots.add(shot, auto) if shot is not None else None

    async def take_shot(self) -> Dict[str, Any]:
        """A picture of this very moment, because somebody asked: TPM is told to write its
        screen down at once, and that is what is kept. Raises Refused when there is nothing
        to take a picture of."""
        before = self.screen_now() if self.running else None
        if before is None:
            if not self.running or self.state != ONLINE:
                raise Refused("%s is not online right now." % self.label)
            raise Refused("There is nothing to take a picture of yet. It needs the TPM that comes with this version "
                          "(press Update on the Overview), and the account in SkyBlock.")
        now = time.monotonic()
        if now - self._shot_asked < 2.0:
            raise Refused("One picture at a time: the last one was a moment ago.")
        self._shot_asked = now
        name = before["name"]
        stamp = screens.written(self.paths.saved_data, name)
        shot = before
        if self.write_input("%s /nt screenshot" % name):
            deadline = time.monotonic() + self.shot_wait
            while time.monotonic() < deadline:
                await asyncio.sleep(0.1)
                if screens.written(self.paths.saved_data, name) != stamp:
                    shot = screens.read(self.paths.saved_data, name) or before
                    break
        entry = self.shots.add(shot, auto=False)
        if entry is None:
            raise Refused("The picture could not be written to the disk.")
        return entry

    async def _shots_loop(self) -> None:
        """While the account is online: a picture by itself as often as the settings say."""
        last = self.shots.newest(auto=True) or 0
        while True:
            await asyncio.sleep(self.shot_check_every)
            every = self.settings.seconds("screenshot_every")
            if every <= 0 or self.state != ONLINE or time.time() - last < every:
                continue
            try:
                if self.keep_shot(auto=True) is not None:
                    last = time.time()
            except Exception:
                self.log.exception("could not keep a picture of the screen")

    # -- forgetting what was collected ----------------------------------------

    def reset_data(self, kinds: Sequence[str]) -> List[str]:
        """Forget what was collected about this account, of the kinds named (see DATA_KINDS).
        The bot goes on as it is; counting and measuring start again from this moment.
        Returns the kinds that were reset."""
        done = []
        for kind in DATA_KINDS:
            if kind not in kinds:
                continue
            if kind == "stats":
                self.flips.clear()
                self.flow.reset()
            elif kind == "worth":
                # The worth over time and the flipping time belong together: profit per hour is
                # one divided by the other. The next sample of the worth is the new start.
                self.worth.clear()
                self.clock.clear()
            elif kind == "network":
                self.net.clear()
            elif kind == "screens":
                self.shots.clear()
            done.append(kind)
        if done:
            self.log.warning("reset from the dashboard: %s", ", ".join(done))
        return done

    def request_cofl_login(self) -> bool:
        """Ask Coflnet (through TPM's console) for a fresh sign-in link."""
        return self.write_input("/cofl login")

    # -- Coflnet's sign-in, finished by itself --------------------------------
    #
    # Somebody signs in to Coflnet on its website, with the link Coflnet printed. Coflnet
    # does not always tell the bot's connection that this happened: the bot then stays on
    # the free flip finder until it asks ("/cofl verify"), which makes Coflnet look again
    # (Coflnet's SkyModCommands: VerifyCommand, ModLoginExtensions.SendLoginPrompt). So the
    # scheduler asks, for as long as a link is out. Asked once more after the sign-in,
    # Coflnet says whether it knows the Minecraft account as the owner's; if not it names a
    # small bid, which TPM places by itself (tpm/TPM-bot/Verify.js, "autoVerify"), and after
    # that bid it is asked again until it has seen it.

    async def ask_coflnet(self, command: str, account: Optional[str] = None) -> List[str]:
        """Type a licence command (licenses.command) into TPM's console for Coflnet, and hand
        back what Coflnet answers. Raises Refused when there is nobody to ask."""
        if not self.running:
            raise Refused("%s is not running right now." % self.label)
        cofl = self.flips.cofl
        if not cofl["connected"]:
            raise Refused("The bot is not connected to Coflnet right now.")
        if cofl["logins"] or cofl["linked"] is False:
            raise Refused("Sign the bot in to Coflnet first: its plans belong to a Coflnet account.")
        names = self._panel_names()
        if account is None and len(names) == 1:
            account = names[0]
        if account is None or account not in names:
            raise Refused("Say which of the accounts is to ask Coflnet.")
        if self._cofl_heard is not None:
            raise Refused("Coflnet is still answering the last question.")
        self._cofl_heard = []
        try:
            if not self.write_input(self._for_account(account, command)):
                raise Refused("%s is not running right now." % self.label)
            started = time.monotonic()
            while time.monotonic() - started < self.cofl_answer["longest"]:
                await asyncio.sleep(0.1)
                said = [stamp for stamp, line in self._cofl_heard if line.startswith(licenses.PREFIX)]
                if said and time.monotonic() - said[-1] >= self.cofl_answer["quiet"]:
                    break
            lines = licenses.answer(self._cofl_heard)
        finally:
            self._cofl_heard = None
        if not lines:
            raise Refused("Coflnet did not answer. Try again in a moment.")
        return lines

    def _for_account(self, name: str, command: str) -> str:
        """``command`` as it is typed into TPM's console. A TPM that runs one account takes it
        as it is, whatever that account is called there (one that signs in with a token has no
        name in the config). With several accounts the name goes in front, so that TPM knows
        whom it is for."""
        if len(self.expected) > 1 and panel._NAME.match(name or ""):
            return "%s %s" % (name, command)
        return command

    def cofl_link_opened(self) -> bool:
        """The sign-in link was opened on the dashboard: somebody is signing in right now, so
        Coflnet is asked often for the next minutes. False if no link is out."""
        if not self.flips.cofl["logins"]:
            return False
        now = time.monotonic()
        self._cofl_fast_until = now + self.cofl_pace["fast_for"]
        self._cofl_due = now + self.cofl_pace["fast"]
        return True

    def _cofl_follow_up(self, who: str, times: int, after: float, bid: bool) -> None:
        self._cofl_who, self._cofl_followups, self._cofl_bid = who, times, bid
        self._cofl_due = time.monotonic() + after

    def _cofl_step(self, now: Optional[float] = None) -> List[str]:
        """Ask Coflnet if it is time to. Returns what was typed into TPM's console."""
        now = time.monotonic() if now is None else now
        cofl, pace = self.flips.cofl, self.cofl_pace
        waiting = [entry["ign"] for entry in cofl["logins"]]
        if not waiting and self._cofl_followups > 0 and self._cofl_bid and cofl["verify"] is None:
            self._cofl_followups = 0            # Coflnet has seen the bid meanwhile
        if not waiting and self._cofl_followups <= 0:
            self._cofl_due = None
            return []
        if self._cofl_due is None:
            self._cofl_due = now + pace["every"]
        if now < self._cofl_due or not self.running or not cofl["connected"]:
            return []                           # not yet, or nobody there to ask: as soon as there is
        typed = []
        for name in dict.fromkeys(waiting or [self._cofl_who]):
            line = self._for_account(name, "/cofl verify")
            if line not in typed and self.write_input(line):
                typed.append(line)
        if waiting:
            if now < self._cofl_fast_until:
                gap = pace["fast"]
            else:
                gap = pace["every"] if now - self._cofl_since < pace["slow_after"] else pace["slow"]
            self._cofl_due = now + gap
        else:
            self._cofl_followups -= 1
            self._cofl_due = now + pace["again"] if self._cofl_followups > 0 else None
        return typed

    async def _cofl_loop(self) -> None:
        while True:
            await asyncio.sleep(self.cofl_pace["tick"])
            try:
                self._cofl_step()
            except Exception:
                self.log.exception("could not follow up on Coflnet's sign-in")

    # ------------------------------------------------------------------
    # commands and waiting
    # ------------------------------------------------------------------

    def _wake_up(self) -> None:
        if self._wake is not None:
            self._wake.set()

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
            self.log.info("pause is over; starting TPM again")
            return False
        return True

    def _apply_pause(self, until: float) -> None:
        self.paused_until = until
        self.halted_reason = ""
        self.outdated = None
        if until == math.inf:
            self.log.info("paused until resumed")
        else:
            self.log.info("paused for %s", format_duration(until - time.time()))
        self._notify(messages.paused(self._ctx(), until=None if until == math.inf else until))

    async def _hold(self, state: str, detail: str, until: Optional[float], *,
                    check: Optional[Callable[[], Awaitable[bool]]] = None, every: float = 0.0) -> str:
        """Wait while idle. Returns "go", "shutdown" or "pause".

        ``check`` is asked every ``every`` seconds whether the wait is over.
        """
        self.resume_at = until if until not in (None, math.inf) else None
        self._set_state(state, detail)
        next_check = time.monotonic() + every if check is not None else None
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
                timeout = None if remaining is None else min(remaining, 30.0)
                if check is not None and next_check is not None:
                    due = next_check - time.monotonic()
                    if due <= 0:
                        next_check = time.monotonic() + every
                        if await check():
                            return "go"
                        continue
                    timeout = due if timeout is None else min(timeout, due)
                await self._wait(timeout)
        finally:
            self.resume_at = None

    # ------------------------------------------------------------------
    # main loop
    # ------------------------------------------------------------------

    async def _main_loop(self) -> None:
        while not self._shutdown:
            # Every start reads the settings and this account's config again, which is how a
            # restart applies what was changed.
            self.sup.load_settings()
            self.load_config()
            await self.sup._apply_web()

            if self._is_paused():
                until = self.paused_until
                detail = "until you run: nijasc-tpm resume" if until == math.inf else ""
                if await self._hold(PAUSED, detail, until) == "go":
                    self.paused_until = None
                continue

            if self.halted_reason:
                # Too old for Hypixel: only a new TPM release helps, so keep looking for one.
                waiting_for_release = bool(self.outdated and self.outdated["auto"])
                outcome = await self._hold(
                    HALTED, self.halted_reason, None,
                    check=self._newer_tpm_released if waiting_for_release else None,
                    every=self.outdated_check_every)
                if outcome == "go":
                    self.halted_reason = ""
                    self.outdated = None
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
        self.log.error("stopped until resumed: %s", reason)
        self.halted_reason = reason
        if notify:
            self._notify(messages.halted(self._ctx(), why=reason, detail=detail))

    def _halt_outdated(self, needs: str) -> None:
        """Hypixel wants a newer Minecraft version than TPM speaks. Restarting cannot
        fix that, so stop - and start again by itself once a newer TPM is published."""
        managed = not str(self.settings["command"]).strip()
        version = self.tpm_version if managed else ""
        auto = managed and bool(self.settings["auto_update"]) and bool(version)
        self.outdated = {"needs": needs, "tpm": version, "since": time.time(), "auto": auto,
                         "checked_at": None}
        wanted = "Minecraft %s or later" % needs if needs else "a newer Minecraft version"
        reason = "Hypixel now requires %s for SkyBlock, and %s cannot connect with it." % (
            wanted, "TPM %s" % version if version else "this TPM")
        if auto:
            reason += " Waiting for a TPM update; it is installed and started automatically."
        elif managed:
            reason += " Run `%s update` once a newer TPM is out." % APP_NAME
        else:
            reason += " Update the program behind your custom start command, then resume."
        self._halt(reason, notify=False)
        self._notify(messages.outdated(self._ctx(), needs=needs, tpm_version=version, auto=auto,
                                       check_every=self.outdated_check_every))

    async def _newer_tpm_released(self) -> bool:
        """Asked regularly while stopped for being too old: is there a newer TPM now?"""
        info = self.outdated
        if not info or self._loop is None:
            return False
        try:
            release = await self._loop.run_in_executor(None, functools.partial(
                updater.latest_tpm, self.sup.paths.release_cache, force=True))
            newer = updater.version_key(release.version) > updater.version_key(str(info["tpm"]))
        except (updater.UpdateError, ValueError) as exc:
            self.log.debug("could not look for a new TPM release: %s", exc)
            return False
        finally:
            info["checked_at"] = time.time()
        if newer:
            self.log.info("TPM %s was released; trying it", release.version)
        return newer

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
            self.sup.download_percent = percent
            if not announced["shown"]:
                announced["shown"] = True
                self._loop.call_soon_threadsafe(self._set_state, UPDATING, "")  # type: ignore[union-attr]
            if percent // 10 != announced["last"]:
                announced["last"] = percent // 10
                self.log.info("downloading TPM: %d%%", percent)

        try:
            force, self._force_update = self._force_update, False
            # The program is downloaded once, into the bot folder, for all accounts; one of
            # them at a time looks whether it is there and current.
            async with self.sup._program_lock:
                result = await self._loop.run_in_executor(None, functools.partial(
                    updater.ensure_binary, self.sup.paths.home, self.sup.paths.release_cache,
                    auto_update=bool(self.settings["auto_update"]), force=force, progress=progress))
        except updater.UpdateError as exc:
            self.sup.download_percent = None
            if self._shutdown:
                return None
            self.failures += 1
            delay = self._backoff()
            self.log.error("TPM is not installed and could not be downloaded: %s", exc)
            if not self._download_reported:
                self._download_reported = True
                self._notify(messages.download_failed(self._ctx(), error=str(exc), retry_in=delay))
            await self._hold(WAITING, "download failed; trying again", time.time() + delay)
            return None
        self._download_reported = False
        self.sup.download_percent = None
        if result.warning:
            self.log.warning("%s; using TPM %s", result.warning, result.version)
        if result.updated:
            self.log.info("TPM %s installed%s", result.version,
                     " (was %s)" % result.previous if result.previous else "")
            self.tpm_version = result.version
            if result.previous:
                self._notify(messages.updated(self._ctx(), old=result.previous, new=result.version))
        self.tpm_version = result.version
        self.sup._hint_self_update(result.version)
        try:
            # TPM writes next to its own program file: every account runs its own name for it.
            program = await self._loop.run_in_executor(None, accounts.link_program, result.path, self.paths.home)
        except OSError as exc:
            self.failures += 1
            delay = self._backoff()
            self.log.error("the TPM program could not be put into %s: %s", self.paths.home, exc.strerror or exc)
            await self._hold(WAITING, "could not prepare TPM; trying again", time.time() + delay)
            return None
        return [str(program)]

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
        self.net.reset_run()
        self._cofl_due, self._cofl_followups, self._cofl_fast_until = None, 0, 0.0
        self.upkeep.reset()             # a new TPM: its accounts get a first round (bids, claims, what was left lying)
        self._recording_until = None    # ... and it records no menus unless it is told to again
        self._flip_said = {}
        self.clock.set(False)

        rotating = tpmconfig.auto_rotate_accounts(self.tpm_config)
        if rotating and not self._rotation_warned:
            self._rotation_warned = True
            self.log.warning(
                "config.json5 uses autoRotate for %s. Planned restarts reset TPM's rotation "
                "timers, and the watchdogs for a login that never completes, a freeze and a bot that "
                "does not flip are switched off because resting bots look idle.",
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
        # Online and not able to flip (not on its island, not connected to Coflnet): since when.
        # A planned restart used to end that within the hour, whatever it was; now it is
        # looked for. Not with autoRotate, where an account that rests is exactly that.
        idle_timeout = 0.0 if rotating else settings.idle_timeout
        idle_since: Optional[float] = None
        # A TPM whose memory only grows (a leak) was given a fresh start every hour, like every
        # other. Now it gets one when it holds more than the limit, and has run for as long
        # as the hour that used to be: a limit that is too low for a healthy TPM then costs
        # no more restarts than there were before.
        memory_limit = netstat.memory_limit(float(settings["memory_limit"]))
        self._set_state(STARTING, "TPM %s" % self.tpm_version if self.tpm_version else "")
        self.log.info("started TPM %s (process %d)", self.tpm_version, self._proc.pid)  # type: ignore[union-attr]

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
            if idle_timeout > 0 and self.state == ONLINE and not self._flipping_now() and not self._idle_for_a_reason():
                if idle_since is None:
                    idle_since = now
                if now >= self._guard_due(idle_since + idle_timeout):
                    end = RunEnd("idle", format_duration(now - idle_since))
                    break
            else:
                idle_since = None
            if memory_limit and now - started >= self.guard_every:
                held = netstat.process_memory(self._proc.pid) if self._proc is not None else None
                if held is not None and held > memory_limit:
                    end = RunEnd("memory", "%d:%d" % (held, memory_limit))
                    break

            deadlines = [30.0]
            if memory_limit and now - started < self.guard_every:
                deadlines.append(started + self.guard_every - now)
            if idle_since is not None:
                deadlines.append(self._guard_due(idle_since + idle_timeout) - now)
            if cycle_deadline is not None:
                deadlines.append(cycle_deadline - now)
            if self._deferred is not None:
                deadlines.append(self._deferred[0] - now)
            if self.state in (STARTING, LOGIN) and self._startup_deadline is not None:
                deadlines.append(self._startup_deadline - now)
            if self.state == ONLINE and stall_timeout > 0:
                deadlines.append(self._last_output + stall_timeout - now)
            await self._wait(max(0.05, min(deadlines)))

        self.clock.set(False)           # whatever ended the run: from this moment nobody flips
        self._flip_said = {}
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
        self.flips.end_run()            # nobody is connected to Coflnet any more (after its last words were read)
        end.error = self._last_error
        end.tail = "\n".join(self._tail)
        self._proc = None
        self.next_restart_at = None
        self.online_since = None
        self.logged_in = []
        self.login = None
        return end

    def _guard_due(self, when: float) -> float:
        """The moment (of the monotonic clock) a restart that is due at ``when`` because TPM is
        not well may happen: not sooner than guard_every after the last such restart."""
        if self._guard_restart_at is None:
            return when
        return max(when, self._guard_restart_at + self.guard_every)

    def _idle_for_a_reason(self) -> bool:
        """True if none of the accounts can flip and it is known why, and a restart would not
        change it: each of them is on hold (a liquidation; it buys nothing on purpose) or has no
        booster cookie (without one it cannot work from its island; the dashboard says so)."""
        accounts = self._panel_overview()["accounts"]
        return bool(accounts) and all(
            account["hold"] or (account["cookie"] is not None and account["cookie"]["active"] is False)
            for account in accounts)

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
                self.log.info("planned restart after %s", format_duration(end.uptime))
                why = "planned"
            else:
                why = "update" if end.detail == "reload" else "manual"
                self.log.info("restarting TPM (%s)", "settings reloaded" if why == "update" else "requested")
            self._announce = "restart"
            if kind != "scheduled" or settings["notify_scheduled_restarts"]:
                self._notify(messages.restarting(ctx, uptime=end.uptime, why=why), slot="restart")
            elif self._notifier is not None:
                self._notifier.forget("restart")
                self._announce = "quiet"
            return

        if kind == "idle":
            # It ran, and was not well. Not a failure of the start: no waiting, no count
            # towards a crash loop. How often this may happen is bounded by _guard_due.
            self._guard_restart_at = time.monotonic()
            self._announce = "not flipping"
            self.log.warning("TPM was online and could not flip for %s; restarting it", end.detail)
            self._notify(messages.not_flipping(ctx, idle_for=settings.idle_timeout, again_after=self.guard_every))
            return

        if kind == "memory":
            held, limit = (int(part) for part in end.detail.split(":"))
            self._guard_restart_at = time.monotonic()
            self._announce = "not flipping"
            self.log.warning("TPM held %d MB of memory after %s (the limit is %d MB); restarting it",
                             held // netstat.MEGABYTE, format_duration(end.uptime), limit // netstat.MEGABYTE)
            self._notify(messages.memory_high(ctx, held=held // netstat.MEGABYTE, limit=limit // netstat.MEGABYTE, uptime=end.uptime))
            return

        if kind == "needs-setup":
            self._halt("TPM is asking for a Minecraft name. Run: nijasc-tpm setup")
            return

        if kind == "outdated":
            self._halt_outdated(end.detail)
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
            self.log.info("the Microsoft sign-in code expired; asking for a new one")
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
            self.log.error("TPM %s after %s%s; restarting in %s", end.describe_exit(),
                      format_duration(end.uptime, off="0s"),
                      " (%s)" % end.error if end.error else "", format_duration(delay))
            self._notify(messages.crashed(
                ctx, how=end.describe_exit(), uptime=end.uptime, error=error, tail=tail,
                retry_in=delay, attempt=self.failures))
        elif kind == "stalled":
            self._announce = "freeze"
            delay = 0.0 if self.failures == 1 else delay
            self.log.error("TPM printed nothing for %s; restarting it", end.detail)
            self._notify(messages.stalled(ctx, silent_for=settings.stall_timeout))
        elif kind == "startup-timeout":
            self.startup_timeouts += 1
            self._announce = "login problem"
            waited = settings.startup_timeout
            self.log.error("TPM did not log in within %s; restarting in %s",
                      format_duration(waited), format_duration(delay))
            self._notify(messages.startup_timeout(
                ctx, waited=waited, retry_in=delay, attempt=self.failures, tail=tail,
                repeated=self.startup_timeouts == 3))
        else:  # spawn-failed
            self._announce = "crash"
            self.log.error("%s; trying again in %s", end.detail, format_duration(delay))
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
            self.log.warning("TPM ignored the stop request; killing it")
            self._signal_group(signal.SIGKILL)
            try:
                await asyncio.wait_for(asyncio.shield(exit_task), 10)
            except asyncio.TimeoutError:
                self.log.error("TPM (process %d) could not be killed", pgid)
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
                self.log.debug("reading TPM output failed: %s", exc)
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
        # Whatever prints it (TPM does not, a start command of one's own might): the Coflnet
        # session, a saved login and webhook tokens do not go to the console, the log or a browser.
        secrets = self._secrets()
        clean, safe = redact(clean, secrets), redact(safe, secrets)
        self._last_output = time.monotonic()
        if self.net.feed(clean) == "telemetry":
            return  # TPM's statistics line is machine data: kept out of the console
        try:
            if self.flips.feed_flip(clean):
                return  # so is the line with a flip's tag and auction
        except Exception:
            self.log.exception("could not read a flip's details")
        said = flipclock.parse(clean)
        if said is not None:
            # ... and TPM saying that it started or stopped flipping. Only believed of an
            # account that is logged in here.
            if said[0] in self.logged_in or not self.logged_in:
                self._flip_said[said[0]] = said[1]
                self._update_clock()
            return
        self._recent.append(safe)
        self._tail.append(clean)
        if self._cofl_heard is not None and len(self._cofl_heard) < 400:
            self._cofl_heard.append((time.monotonic(), clean))
        if self._console_log is not None:
            self._console_log.info(clean)
        if self._clients:
            self._broadcast({"o": safe})
        for queue in self._subscribers:
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(safe)
        try:
            names = self._line_names()
            if self.flips.feed(clean, names) == "cofl":
                self._update_clock()        # for a TPM that does not say when it flips
            self.flow.feed(clean, names)
        except Exception:
            self.log.exception("could not update the statistics")
        if self.echo:
            with contextlib.suppress(Exception):
                whose = "[%s] " % self.label if len(self.sup.instances) > 1 else ""
                sys.stdout.write(whose + safe + "\x1b[0m\n")
                sys.stdout.flush()
        try:
            self._on_line(clean)
        except Exception:
            self.log.exception("could not process a line of TPM output")
        self._prev_line = clean

    def write_input(self, text: str, limit: int = 500) -> bool:
        """Type a line into TPM's console."""
        if self._master is None or self._proc is None or self._proc.returncode is not None:
            return False
        text = _INPUT_UNSAFE.sub("", str(text))[:limit]
        try:
            os.write(self._master, text.encode("utf-8") + b"\r")
        except OSError:
            return False
        return True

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
            self._flip_said.pop(event.ign, None)
            self._update_clock()
            if event.kick == detectors.KICK_TOO_OLD:
                self._on_too_old(detectors.required_version(event.text))
            else:
                self._on_kick(event)

        elif kind == detectors.TOO_OLD:
            # Hypixel only says this to an account that is on the server, and TPM only
            # puts a name in front that is one of ours.
            if not self.logged_in or (event.ign and event.ign not in self.logged_in):
                return
            self._on_too_old(event.text)

        elif kind == detectors.MSA_CODE:
            # Only believed right after the library's own announcement line, and only
            # while an account is still expected to sign in.
            if self._prev_line != detectors.MSA_INTRO or self._all_accounts_in():
                return
            expires = time.time() + self.msa_code_lifetime
            self.login = {"code": event.code, "url": event.url, "expires_at": expires}
            self._startup_deadline = time.monotonic() + self.msa_code_lifetime + 60
            self._set_state(LOGIN, "enter code %s at %s" % (event.code, event.url))
            self.log.warning("Microsoft sign-in needed: open %s and enter the code %s",
                        event.url, event.code)
            if self._notifier is not None:
                # A replacement code edits the earlier message instead of pinging again.
                self._notify(messages.login_required(self._ctx(), code=event.code, expires_at=expires),
                             slot="login", replace=self._notifier.has("login"))

        elif kind == detectors.MSA_SIGNED_IN:
            if self.login is not None:
                self.login = None
                self.log.info("Microsoft sign-in completed")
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
                self.log.warning("Coflnet reports that this account is not linked (free flip finder)")
                self._notify(messages.cofl_not_linked(self._ctx()))

        elif kind == detectors.COFL_LOGIN_LINK:
            if self.flips.set_cofl_login(event.ign, event.url):
                # A link nobody used yet: from now on Coflnet is asked whether somebody did.
                now = time.monotonic()
                self._cofl_since = now
                first = now + self.cofl_pace["every"]
                if self._cofl_due is None or self._cofl_due > first:
                    self._cofl_due = first

        elif kind == detectors.COFL_SIGNED_IN:
            waited = any(entry["ign"] in (event.ign, "") for entry in self.flips.cofl["logins"])
            self.flips.set_cofl_signed_in(event.ign)
            if waited:
                self.log.info("%s is signed in to Coflnet", event.ign)
                # Asked once more, Coflnet says whether it knows the account as its owner's, and
                # what it wants to see if not (a small bid, which TPM places by itself).
                self._cofl_follow_up(event.ign, 1, self.cofl_pace["signed_in"], bid=False)

        elif kind == detectors.COFL_VERIFY:
            self.flips.set_cofl_verify(event.ign, event.code)

        elif kind == detectors.COFL_BID:
            # TPM placed the bid. Coflnet needs up to a minute to see it, and does not always
            # say so by itself: it is asked, twice at most.
            verify = self.flips.cofl.get("verify") or {}
            self._cofl_follow_up(str(verify.get("ign") or self._cofl_who), 2, self.cofl_pace["bid"], bid=True)

    def _on_too_old(self, needs: str) -> None:
        if self._pending_end is not None and self._pending_end.kind == "outdated":
            return  # TPM repeats the line every half minute
        self.log.error("Hypixel refuses this TPM: Minecraft %s or later is required for SkyBlock",
                  needs or "(newer)")
        self._deferred = None
        self._pending_end = RunEnd("outdated", needs)
        self._wake_up()

    def _became_online(self) -> None:
        first = self.state != ONLINE
        now = time.time()
        if first:
            self.online_since = now
            self._learn_session()
        self.login = None
        self.startup_timeouts = 0
        self._ban_suspected = ""
        self._last_output = time.monotonic()
        self._set_state(ONLINE)
        if not first:
            self.log.info("%s logged in", self.logged_in[-1])
            return
        startup = time.monotonic() - self._run_started
        self.log.info("online as %s after %s", ", ".join(self.logged_in), format_duration(startup, off="0s"))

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
                     "login problem": "a login problem", "not flipping": "a restart"}.get(announce, "")
        self._notify(messages.online(ctx, startup=startup, next_restart_at=self.next_restart_at,
                                     recovered_from=recovered, downtime=downtime))

    def _on_kick(self, event: detectors.Event) -> None:
        settings = self.settings
        self.stats["kicks"] += 1
        reason = redact(event.text, self._secrets())
        ctx = messages.Context(self.host, [event.ign], self.tpm_version)
        if event.kick == detectors.KICK_OTHER_LOCATION:
            delay = settings.other_location_delay
            self.log.warning("%s was kicked: logged in from another location; staying offline for %s",
                        event.ign, format_duration(delay, off="0s"))
            self._notify(messages.other_location(ctx, ign=event.ign, wait=delay))
        elif event.kick == detectors.KICK_BANNED:
            delay = settings.kick_restart_delay
            self._ban_suspected = reason
            self.log.error("%s was kicked and the reason mentions a ban: %s", event.ign, reason)
            self._notify(messages.ban_suspected(ctx, ign=event.ign, reason=reason, retry_in=delay))
        else:
            delay = settings.kick_restart_delay
            self.log.warning("%s was kicked: %s; reconnecting in %s", event.ign, reason,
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
        self.log.warning("stopping %d leftover TPM process(es) in %s: %s", len(strays), self.paths.home,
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
    # the console, for those who are attached to it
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


class _PrivateRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """Log files can contain chat and account names: readable by the owner only,
    whatever the umask of the process happens to be."""

    def _open(self):  # type: ignore[no-untyped-def]
        stream = super()._open()
        with contextlib.suppress(OSError, ValueError):
            os.fchmod(stream.fileno(), 0o600)
        return stream


def _console_logger_name(ident: str) -> str:
    # The first account keeps the name it always had.
    return "nijasc_tpm.console" if ident == "main" else "nijasc_tpm.console.%s" % ident


def _close_console_logger(ident: str = "main") -> None:
    logger = logging.getLogger(_console_logger_name(ident))
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


def _make_console_logger(path: Path, ident: str = "main") -> logging.Logger:
    """TPM's console output, kept in a small rotating file. One per account."""
    logger = logging.getLogger(_console_logger_name(ident))
    logger.propagate = False
    logger.setLevel(logging.INFO)
    _close_console_logger(ident)
    handler = _PrivateRotatingFileHandler(
        str(path), maxBytes=5 * 1024 * 1024, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s | %(message)s", "%Y-%m-%d %H:%M:%S"))
    logger.addHandler(handler)
    return logger

"""The supervisor: the one long-running process of nijasc-tpm.

It owns what all accounts share: the settings, the lock on the bot folder, the
control socket the command line talks to, the dashboard and its tunnel, the
downloaded TPM program and the updates of nijasc-tpm itself.

Everything about one TPM process - starting it, reading what it prints,
deciding when to restart it, its statistics - is an Instance (instance.py).
There is one per account, and they run side by side without knowing of each
other.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import fcntl
import functools
import json
import logging
import os
import signal
import socket
import sys
import time
from typing import Any, Awaitable, Dict, List, Optional, Set, Tuple

from . import APP_NAME, REPO_URL, __version__, accounts, control, detectors, liquidate, messages, netstat, panel, sdnotify
from . import nodes, selfupdate, tpmconfig, updater
from .instance import (CRASH_LOOP_AT, HALTED, INIT, LOGIN, ONLINE, PAUSED, STARTING, STOPPED, STOPPING,  # noqa: F401
                       UPDATING, WAITING, Instance, Refused, RunEnd, _PrivateRotatingFileHandler)
from .paths import Paths
from .settings import Settings
from .settings import adopt_new_defaults, load as load_settings
from .tunnel import DomainSetup, TunnelManager, load_secrets

log = logging.getLogger("nijasc_tpm")

STABLE_AFTER = 600.0        # online this long = the run counts as healthy
OUTDATED_CHECK_EVERY = 1800.0   # while TPM is too old for Hypixel: look for a new release this often
# A TPM that is running and still not well (it cannot flip, its memory grows) is restarted for
# that at most this often. An hour is how often every TPM was restarted until 2.25, whatever
# state it was in: a restart that does not cure anything is then never more frequent than that.
GUARD_EVERY = 3600.0
BASE_BACKOFF = 5.0
MAIN = accounts.MAIN        # the account that lives in the bot folder itself


class AlreadyRunning(Exception):
    pass


class Supervisor:
    def __init__(self, paths: Paths, *, echo: Optional[bool] = None):
        self.paths = paths
        self.echo = sys.stdout.isatty() if echo is None else echo
        self.host = socket.gethostname()
        self.settings = Settings()
        self.setting_problems: List[str] = []
        self._defaults_adopted = False
        self.started_at = time.time()

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._lock_fd: Optional[int] = None
        self._stopped: Optional[asyncio.Event] = None
        self._program_lock: Any = None      # one account at a time looks after the TPM program
        self._web_server: Any = None
        self._web_key: Optional[Tuple[str, int]] = None
        self.web_error = ""
        self._tunnel: Optional[TunnelManager] = None
        self._tunnel_setup: Optional[DomainSetup] = None
        self._tunnel_setup_task: Optional["asyncio.Task[None]"] = None
        # nijasc-tpm's own updates (see selfupdate.py). state: idle, running, restarting, failed.
        self.update: Dict[str, Any] = {
            "current": __version__, "latest": "", "available": False, "mode": "", "state": "idle",
            "error": "", "checked_at": None, "check_error": "", "updated": None,
            # what to run on the server when the dashboard may not install a version itself
            "command": selfupdate.UPDATE_COMMAND}
        self._update_info: Optional[selfupdate.Info] = None
        self._update_tasks: Set["asyncio.Task[None]"] = set()
        self.download_percent: Optional[int] = None
        self._last_status_text = ""

        self._shutdown = False
        self._shutdown_reason = ""

        # Tunables (the test-suite shortens these). The accounts read them from here.
        self.stable_after = STABLE_AFTER
        self.guard_every = GUARD_EVERY
        self.base_backoff = BASE_BACKOFF
        self.signin_min_runtime = 120.0
        self.msa_code_lifetime = float(detectors.MSA_CODE_LIFETIME)
        self.outdated_check_every = OUTDATED_CHECK_EVERY
        self.self_check_delay = 20.0
        self.self_check_every = float(selfupdate.CHECK_EVERY)
        self.self_update_timeout = 900.0
        self.helper_timeout = 60.0
        self.restart_grace = 120.0
        self.cofl_ask_every = netstat.ASK_COFL_EVERY
        self.cofl_ask_after = 90.0      # online this long before Coflnet is asked for its figures
        # While Coflnet waits for a sign-in, it is asked whether that happened (seconds; see
        # Instance._cofl_step): every minute at first and every ten after half an hour, every
        # quarter of a minute for a while once the link was opened on the dashboard. Then once
        # more shortly after the sign-in, and twice after TPM placed the bid Coflnet wanted.
        # An answer of Coflnet's to a licence command is over when it said nothing for "quiet"
        # seconds; it is waited for "longest".
        self.cofl_answer = {"quiet": 1.2, "longest": 8.0}
        # Selling out (liquidate.py): the plan, and how often its next steps are looked for.
        self.liquidation = liquidate.Plan(self.paths.runtime / "liquidation.json")
        self.liquidate_every = 5.0
        self.upkeep_tick = 10.0         # how often each account's upkeep looks whether a step is due (upkeep.py)
        self.upkeep_quiet = 10.0        # ... and no step this soon after Coflnet sent a flip (they come in bursts)
        self.upkeep_patience = 120.0    # ... unless the step has waited this long for a pause between flips
        self.cofl_pace = {"tick": 2.0, "every": 60.0, "slow_after": 1800.0, "slow": 600.0,
                          "fast": 15.0, "fast_for": 300.0, "signed_in": 5.0, "bid": 75.0, "again": 105.0}
        self.worth_every = 60.0         # how often to look whether a sample of the worth is due
        self.clock_every = 15.0         # how often a running flipping clock is written down
        self.shot_check_every = 20.0    # how often to look whether a picture of the screen is due
        self.shot_wait = 3.0            # how long TPM gets to write its screen down when one is asked for

        fetch_newest = False
        with contextlib.suppress(OSError):
            # Left by "update everything" before nijasc-tpm replaced itself: look for a
            # newer TPM on this first start instead of trusting what was known before.
            if paths.tpm_update_wanted.exists():
                paths.tpm_update_wanted.unlink()
                fetch_newest = True

        # The accounts, in the order they are shown: the one in the bot folder itself, then
        # those in accounts/ by name. There is always at least one, even before any is set up.
        self.instances: "collections.OrderedDict[str, Instance]" = collections.OrderedDict()
        self._instance_tasks: Dict[str, "asyncio.Task[None]"] = {}
        for ident in accounts.all_ids(paths):
            self.instances[ident] = Instance(self, ident, accounts.account_paths(paths, ident))
        for instance in self.instances.values():
            instance._force_update = fetch_newest

        # Several servers (nodes.py): what this one knows as a main, and what it does as a node.
        self.hub = nodes.Hub(self)
        self.agent = nodes.Agent(self)

    def __getattr__(self, name: str) -> Any:
        # Only reached for what the scheduler itself does not have: everything about a TPM
        # process lives in its Instance. With one account, the usual case, there is exactly
        # one, and what is asked here without naming an account is asked of that one (of the
        # first, when there are several).
        instances = self.__dict__.get("instances")
        if instances and not name.startswith("__"):
            return getattr(next(iter(instances.values())), name)
        raise AttributeError("%s has no attribute %r" % (type(self).__name__, name))

    @property
    def primary(self) -> Instance:
        """The first account: the one meant when none is named."""
        return next(iter(self.instances.values()))

    def find_instance(self, wanted: Any) -> Optional[Instance]:
        """The account that is meant: by its id or by one of its Minecraft names
        (capital letters do not matter). None when there is no such account."""
        if not isinstance(wanted, str) or not wanted.strip():
            return None
        key = wanted.strip().lower()
        for instance in self.instances.values():
            if instance.id.lower() == key:
                return instance
        for instance in self.instances.values():
            known = instance.names + instance._plain_names()
            if any(name.lower() == key for name in known):
                return instance
        return None

    # ------------------------------------------------------------------
    # configuration
    # ------------------------------------------------------------------

    def load_settings(self) -> None:
        """Read nijasc-tpm.json again (the settings every account shares)."""
        if not self._defaults_adopted:
            # once per start: an installation made by an older version takes the defaults
            # that have changed since, where it still has the old ones
            self._defaults_adopted = True
            for change in adopt_new_defaults(self.paths.settings):
                log.warning("settings: %s", change)
        self.settings, problems = load_settings(self.paths.settings)
        if problems != self.setting_problems:
            for problem in problems:
                log.warning("settings: %s", problem)
        self.setting_problems = problems

    def _load_config(self) -> None:
        self.load_settings()
        for instance in self.instances.values():
            instance.load_config()

    # ------------------------------------------------------------------
    # state
    # ------------------------------------------------------------------

    def _publish_status(self) -> None:
        """One line for systemd: what the account does, or what each of several does."""
        instances = list(self.instances.values())
        if len(instances) == 1:
            text = instances[0].status_text()
        else:
            text = "; ".join("%s: %s" % (instance.label, instance.status_text()) for instance in instances)
            if len(text) > 240:
                online = sum(1 for instance in instances if instance.state == ONLINE)
                text = "%d of %d accounts online" % (online, len(instances))
        if text != self._last_status_text:
            self._last_status_text = text
            sdnotify.status(text)

    def status(self, chosen: Optional[Instance] = None) -> Dict[str, Any]:
        """What `nijasc-tpm status` shows. One account's facts are at the top level, where
        they always were: the first one's, or those of ``chosen``. "instances" has every
        account."""
        instances = [instance.status() for instance in self.instances.values()]
        top = next((entry for entry in instances if chosen is not None and entry["id"] == chosen.id), instances[0])
        status: Dict[str, Any] = dict(top)
        status.update({
            "ok": True,
            "version": __version__,
            "pid": os.getpid(),
            "home": str(self.paths.home),
            "started_at": self.started_at,
            "now": time.time(),
            "problems": list(self.setting_problems) + list(top["problems"]),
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
            "update": dict(self.update),
            "node": self.node_status(),
            "instances": instances,
        })
        return status

    def node_status(self) -> Dict[str, Any]:
        """Whether this server is a main (and of how many nodes), a node (and of which main),
        or neither."""
        agent = self.agent.status()
        if agent["state"] != "off":
            return {"role": "node", "main": agent["main"], "name": agent["name"], "state": agent["state"],
                    "error": agent["error"], "last_ok": agent["last_ok"]}
        data = self.hub.load()
        if data["nodes"] or data["invites"]:
            online = sum(1 for entry in self.hub.view()["nodes"] if entry["online"])
            return {"role": "main", "nodes": len(data["nodes"]), "online": online, "invites": len(data["invites"])}
        return {"role": "standalone"}

    # ------------------------------------------------------------------
    # used by the dashboard and the control channel
    # ------------------------------------------------------------------

    def tunnel_status(self) -> Dict[str, Any]:
        status = {"mode": "off", "state": "off", "url": "", "error": ""} if self._tunnel is None \
            else self._tunnel.status()
        status["setup"] = self._tunnel_setup.status() if self._tunnel_setup is not None else None
        return status

    def tunnel_setup_running(self) -> bool:
        return self._tunnel_setup is not None and not self._tunnel_setup.finished

    def start_tunnel_setup(self, hostname: str, overwrite_dns: bool = False) -> None:
        """Create a tunnel on the user's own domain in the background (dashboard)."""
        if self._loop is None:
            raise Refused("The scheduler is not ready yet.")
        if self.tunnel_setup_running():
            raise Refused("A tunnel is already being set up. Cancel that first.")
        job = DomainSetup(self.paths, hostname, overwrite_dns=overwrite_dns)
        self._tunnel_setup = job

        async def runner() -> None:
            if await job.run():
                self.reload_config()

        self._tunnel_setup_task = self._loop.create_task(runner())

    async def cancel_tunnel_setup(self) -> None:
        task, self._tunnel_setup_task = self._tunnel_setup_task, None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(BaseException):
                await task
        self._tunnel_setup = None

    # -- updates of nijasc-tpm itself -----------------------------------------

    def _keep(self, coroutine: Awaitable[None]) -> None:
        """Run something in the background and stop it with the supervisor."""
        assert self._loop is not None
        task = self._loop.create_task(coroutine)  # type: ignore[arg-type]
        self._update_tasks.add(task)
        task.add_done_callback(self._update_tasks.discard)

    async def check_self_update(self, *, force: bool = False) -> None:
        """Ask GitHub (at most every half hour unless forced) for newer releases."""
        assert self._loop is not None
        self.update["mode"] = selfupdate.mode()
        try:
            info = await self._loop.run_in_executor(None, functools.partial(
                selfupdate.check, self.paths.self_release_cache, force=force))
        except selfupdate.UpdateError as exc:
            self.update["check_error"] = str(exc)
            log.debug("could not look for a new nijasc-tpm: %s", exc)
            return
        except Exception as exc:  # never worth losing the loop that looks again later
            self.update["check_error"] = "the check failed unexpectedly (%s)" % type(exc).__name__
            log.exception("could not look for a new %s", APP_NAME)
            return
        announce = info.available and info.latest != self.update["latest"]
        self._update_info = info
        self.update.update(latest=info.latest, available=info.available, checked_at=info.checked_at,
                           check_error="")
        if announce:
            log.info("%s %s is available (this is %s)", APP_NAME, info.latest, __version__)

    def update_details(self) -> Dict[str, Any]:
        """What the dashboard shows behind "What's new"."""
        info = self._update_info
        done = self.update["updated"]
        page = info.target.page if info is not None and info.target is not None else REPO_URL + "/releases"
        return {
            "status": dict(self.update),
            "pending": info.changelog() if info is not None else [],
            "recent": info.changelog(since=done["from"], upto=done["to"])
            if info is not None and done else [],
            "history": info.history() if info is not None else [],
            "page": page,
            "how_to": selfupdate.how_to(self.update["mode"])
            if self.update["mode"] in (selfupdate.MANUAL, selfupdate.CHECKOUT) else "",
        }

    def start_self_update(self) -> None:
        """Install the newest release now. The scheduler is restarted when it is in place."""
        if self._loop is None:
            raise Refused("The scheduler is not ready yet.")
        if self.update["state"] in ("running", "restarting"):
            raise Refused("An update is already running.")
        if not self.update["available"]:
            raise Refused("There is no newer version to install.")
        mode = selfupdate.mode()
        self.update["mode"] = mode
        started = time.time()
        try:
            if mode == selfupdate.HELPER:
                selfupdate.make_request(self.paths)
            elif mode == selfupdate.DIRECT:
                selfupdate.spawn(self.paths)
            else:
                raise Refused(selfupdate.how_to(mode))
        except OSError as exc:
            raise Refused("Could not start the update: %s" % (exc.strerror or exc)) from None
        log.info("updating %s to %s", APP_NAME, self.update["latest"])
        self.update.update(state="running", error="")
        self._keep(self._watch_self_update(started, mode))

    async def update_everything(self) -> Dict[str, Any]:
        """What update.sh does, asked for from the dashboard: install the newest
        nijasc-tpm if there is one, and the newest TPM.

        Returns what was started: {"scheduler": "updating" | "current" | "manual",
        "tpm": "after the restart" | "restarting" | "custom", "latest": version}.
        """
        if self.update["state"] in ("running", "restarting"):
            raise Refused("An update is already running.")
        await self.check_self_update(force=True)
        result = {"scheduler": "current", "tpm": "restarting", "latest": self.update["latest"],
                  "check_error": self.update["check_error"]}
        custom = bool(str(self.settings["command"]).strip())
        if self.update["available"]:
            if selfupdate.mode() in (selfupdate.HELPER, selfupdate.DIRECT):
                # The new version restarts the scheduler; this note makes it fetch the
                # newest TPM when it comes up, instead of at its next regular look.
                with contextlib.suppress(OSError):
                    self.paths.tpm_update_wanted.write_text("1\n", encoding="utf-8")
                self.start_self_update()
                result.update(scheduler="updating", tpm="custom" if custom else "after the restart")
                return result
            result["scheduler"] = "manual"      # no permission: the dashboard shows the command instead
        if custom:
            result["tpm"] = "custom"            # TPM is started by the user's own command
        else:
            self.request_update()
        return result

    async def _watch_self_update(self, started: float, mode: str) -> None:
        """Follow an update through the result file the updater leaves behind."""
        begun = time.monotonic()
        while time.monotonic() - begun < self.self_update_timeout:
            await asyncio.sleep(0.5)
            result = selfupdate.read_result(self.paths)
            if result is not None and result["at"] >= started - 1:
                if not result["ok"]:
                    log.error("updating %s failed: %s", APP_NAME, result["error"])
                    self.update.update(state="failed", error=result["error"] or "The update failed.")
                    return
                # The updater restarts the scheduler next; the new one takes over from
                # here. Still being alive a while later means that restart never came.
                self.update.update(state="restarting", error="")
                await asyncio.sleep(self.restart_grace)
                self.update.update(state="failed", error="Version %s is installed, but the scheduler was "
                                   "not restarted. Run on the server: %s restart --service"
                                   % (result["to"], APP_NAME))
                return
            if (mode == selfupdate.HELPER and time.monotonic() - begun >= self.helper_timeout
                    and self.paths.update_request.exists()):
                # Nobody picked the request up: the helper unit is not running.
                with contextlib.suppress(OSError):
                    self.paths.update_request.unlink()
                self.update.update(state="failed", error="The update helper did not react. "
                                   + selfupdate.how_to(selfupdate.MANUAL))
                return
        self.update.update(state="failed", error="The update did not finish. "
                           + selfupdate.how_to(selfupdate.MANUAL))

    def _hint_self_update(self, tpm_version: str) -> None:
        """TPM and nijasc-tpm are published together, under one version. A TPM that is newer
        than this program therefore means that a newer nijasc-tpm exists: look for it now
        instead of at the next regular check."""
        if self._loop is None or not self.settings["check_for_updates"]:
            return
        try:
            if updater.version_key(tpm_version) <= updater.version_key(__version__):
                return
            latest = str(self.update["latest"] or "")
            if latest and updater.version_key(latest) >= updater.version_key(tpm_version):
                return              # already known
        except ValueError:
            return                  # not one of our version numbers (a custom TPM)
        log.info("TPM %s is newer than %s %s: looking for the matching release", tpm_version, APP_NAME, __version__)
        self._keep(self.check_self_update(force=True))

    async def _self_update_loop(self) -> None:
        self.update["mode"] = selfupdate.mode()
        result = selfupdate.read_result(self.paths)
        if (result is not None and result["ok"] and result["to"] == __version__
                and time.time() - result["at"] < 7 * 86400):
            self.update["updated"] = {"from": result["from"], "to": result["to"], "at": result["at"]}
            log.info("%s was updated from %s to %s", APP_NAME, result["from"], result["to"])
        await asyncio.sleep(self.self_check_delay)
        while True:
            if self.settings["check_for_updates"]:
                await self.check_self_update()
            await asyncio.sleep(self.self_check_every)

    # -- accounts come and go while the scheduler runs --------------------------

    def add_account(self, name: str, like: Optional[Instance] = None) -> Instance:
        """Set up one more account, which logs in as ``name``, and start its TPM.

        It gets a folder, a TPM process and statistics of its own. ``like`` is the account
        whose TPM settings it starts with (not its name, and not its Coflnet session).
        """
        if self._loop is None or self._shutdown:
            raise Refused("The scheduler is not ready yet.")
        name = name.strip()
        if len(name) <= 16 and not tpmconfig.IGN_RE.match(name):
            raise Refused("'%s' is not a Minecraft name." % name[:20])
        for instance in self.instances.values():
            if any(known.lower() == name.lower() for known in instance.expected + instance.logged_in):
                raise Refused("%s is already set up." % (name if len(name) <= 16 else "That login"))
        primary = self.primary
        unreadable = bool(primary.tpm_config_error) and accounts.has_main(self.paths)
        if primary.id == MAIN and not primary.expected and not unreadable:
            raise Refused("Set up the first account before adding another.")
        try:
            ident = accounts.create(self.paths, name, like.tpm_config if like is not None else None)
        except accounts.AccountError as exc:
            raise Refused(str(exc)[0].upper() + str(exc)[1:] + ".") from None
        except OSError as exc:
            raise Refused("Could not create the account's folder: %s" % (exc.strerror or exc)) from None
        instance = Instance(self, ident, accounts.account_paths(self.paths, ident))
        self.instances[ident] = instance
        self._sort_instances()
        instance.open()
        self._launch(instance)
        log.info("added the account %s (folder %s)", instance.label, instance.paths.home)
        return instance

    # -- selling out (see liquidate.py) ---------------------------------------

    def _liquidating(self) -> List[Any]:
        """Every account that takes part, as (its instance, what TPM wrote down about it or
        None where it never did, whether its inventory is sold)."""
        found: List[Any] = []
        for ident, part in self.liquidation.accounts.items():
            instance = self.instances.get(ident)
            if instance is None or instance._stop:
                continue
            accounts_seen = instance._panel_overview(fresh=True)["accounts"]
            for account in accounts_seen or [None]:
                found.append((instance, account, part["inventory"]))
        return found

    def liquidation_step(self, now: Optional[float] = None, wall: Optional[float] = None) -> List[Tuple[str, str]]:
        """Do what is due: lift holds that are left over, ask each account that takes part for
        its next step, and see whether it is all over. Returns what was asked for, as
        (account, step)."""
        plan = self.liquidation
        now = time.monotonic() if now is None else now
        wall = time.time() if wall is None else wall
        done: List[Tuple[str, str]] = []
        # Accounts that no longer take part buy again, as soon as they are there to be told.
        for ident in list(plan.release):
            instance = self.instances.get(ident)
            if instance is None or instance._stop:
                plan.release.remove(ident)
                plan.save()
                continue
            seen = instance._panel_overview(fresh=True)["accounts"]
            live = [account for account in seen if account["live"]]
            if live and not any(account["hold"] for account in live):
                plan.release.remove(ident)
                plan.save()
                continue
            for account in live:
                last = plan.last.get(account["name"], {})
                if account["hold"] and now - last.get("release", -1e9) >= liquidate.AGAIN["release"]:
                    if instance.liquidation_send(account["name"], "release"):
                        plan.asked(account["name"], "release", now)
                        done.append((account["name"], "release"))
        if plan.state != "running":
            return done
        taking_part = self._liquidating()
        for instance, account, inventory in taking_part:
            if account is None:
                continue
            step = liquidate.next_step(account, inventory, plan.last.get(account["name"], {}), now, wall)
            if step and instance.liquidation_send(account["name"], step):
                plan.asked(account["name"], step, now)
                done.append((account["name"], step))
                if step != "refresh":
                    plan.note(account["name"], liquidate.WORDS[step], wall)
        # Over? An account TPM never wrote anything down about cannot be known to be sold out.
        known = [(account, inventory) for _instance, account, inventory in taking_part if account is not None]
        reason = liquidate.over(plan, known)
        if reason == "sold" and (len(known) != len(taking_part) or not taking_part):
            reason = ""
        if reason:
            plan.finish(reason, wall)
            purse = sum(account["purse"] or 0 for account, _inventory in known)
            log.info("liquidation finished (%s): the purses hold %s coins", reason, format(purse, ","))
            with contextlib.suppress(Exception):
                self.primary._notify(messages.liquidation_finished(self.primary._ctx(), reason, purse, plan.purse_at_start))
        return done

    async def _liquidation_loop(self) -> None:
        while True:
            await asyncio.sleep(self.liquidate_every)
            try:
                if self.liquidation.active or self.liquidation.release:
                    self.liquidation_step()
            except Exception:
                log.exception("the liquidation could not take its next step")

    def liquidation_view(self) -> Dict[str, Any]:
        """What the dashboard's Liquidate page shows: every account with what it has and what
        selling it out would raise, the plan if there is one, and what was done so far."""
        plan = self.liquidation
        rows = []
        for instance in self.instances.values():
            if instance._stop:
                continue
            part = plan.accounts.get(instance.id)
            inventory = part["inventory"] if part else True
            seen = instance._panel_overview(fresh=True)["accounts"]
            have = [liquidate.holdings(account, inventory) for account in seen]
            items = [dict(item, account=account["name"]) for account in seen for item in (account.get("inventory") or {}).get("items") or []]
            rows.append({
                "id": instance.id, "label": instance.label,
                "head": next((name for name in instance.names if tpmconfig.IGN_RE.match(name)), ""),
                "online": instance.running and any(account["live"] for account in seen),
                "known": bool(seen),
                "hold": any(account["hold"] for account in seen),
                "part": part is not None,
                "inventory": inventory,
                "purse": sum(entry["purse"] or 0 for entry in have) if any(entry["purse"] is not None for entry in have) else None,
                "auctions": sum(entry["auctions"] for entry in have),
                "auctions_count": sum(entry["listed_count"] + entry["sold_count"] + entry["expired_count"] for entry in have),
                "auctions_known": bool(have) and all(entry["auctions_known"] for entry in have),
                "bids": sum(entry["bids"] for entry in have),
                "bids_count": sum(entry["bids_count"] for entry in have),
                "bids_known": bool(have) and all(entry["bids_known"] for entry in have),
                "inventory_value": sum(entry["inventory"] for entry in have),
                "inventory_count": sum(entry["inventory_count"] for entry in have),
                "unpriced": sum(entry["unpriced"] for entry in have),
                "coming": sum(entry["coming"] for entry in have),
                "end": sum(entry["end"] for entry in have),
                "left": sum(entry["left"] for entry in have),
                "items": items[:80],
            })
        chosen = [row for row in rows if row["part"]] if plan.active else rows
        purses = [row["purse"] for row in chosen if row["purse"] is not None]
        return {
            "state": plan.state, "reason": plan.reason, "target": plan.target,
            "started": plan.started, "finished": plan.finished,
            "purse_at_start": plan.purse_at_start,
            "accounts": rows,
            "totals": {"purse": sum(purses) if purses else None, "coming": sum(row["coming"] for row in chosen),
                       "end": sum(row["end"] for row in chosen), "left": sum(row["left"] for row in chosen)},
            "events": list(reversed(plan.events))[:20],
            "releasing": len(plan.release),
        }

    def liquidation_start(self, accounts: Any, target: Any) -> None:
        """Start selling out, or change the plan that is running. Raises liquidate.NotAPlan."""
        plan = self.liquidation
        known = [ident for ident, instance in self.instances.items() if not instance._stop]
        parts, amount = liquidate.Plan.checked(accounts, target, known)
        if plan.active:
            plan.change(parts, amount)
        else:
            purses = []
            for ident in parts:
                for account in self.instances[ident]._panel_overview(fresh=True)["accounts"]:
                    if account["purse"] is not None:
                        purses.append(account["purse"])
            plan.start(parts, amount, sum(purses) if purses else None)
            log.info("liquidation started for %s%s", ", ".join(self.instances[ident].label for ident in parts),
                     " until the purses hold %s coins" % format(amount, ",") if amount else "")
        self.liquidation_step()

    def liquidation_release(self, instance: Instance) -> None:
        """Lift the hold of one account that is on hold without selling out: what is left of
        a plan that is gone, or a hold that was typed into the console. Raises liquidate.NotAPlan
        for an account that takes part in the liquidation that is going on."""
        plan = self.liquidation
        if instance.id in plan.accounts:
            raise liquidate.NotAPlan("%s is selling out. End that with Flip again on the Liquidate page." % instance.label)
        if instance.id not in plan.release:
            plan.release.append(instance.id)
            plan.save()
        self.liquidation_step()

    def liquidation_end(self) -> None:
        """End it: the accounts that took part buy again."""
        if self.liquidation.active or self.liquidation.release:
            self.liquidation.end()
            log.info("liquidation ended: the accounts buy again")
            self.liquidation_step()

    async def remove_account(self, instance: Instance) -> None:
        """Stop the account's TPM and delete everything that belongs to it: its settings,
        its saved login, its statistics. The other accounts are not touched."""
        if self.instances.get(instance.id) is not instance:
            raise Refused("That account is not there any more.")
        if instance._stop:
            raise Refused("That account is being removed already.")
        label = instance.label
        instance.request_stop()
        task = self._instance_tasks.pop(instance.id, None)
        if task is not None:
            try:
                await asyncio.wait_for(asyncio.shield(task), self.settings.stop_timeout + 20)
            except asyncio.TimeoutError:
                task.cancel()
                with contextlib.suppress(BaseException):
                    await task
            except Exception:
                pass
        with contextlib.suppress(Exception):
            await instance.close()
        del self.instances[instance.id]
        self.liquidation.forget(instance.id)
        try:
            assert self._loop is not None
            await self._loop.run_in_executor(None, accounts.remove, self.paths, instance.id)
        except (accounts.AccountError, OSError) as exc:
            log.error("the folder of %s could not be deleted: %s", label, exc)
        log.info("removed the account %s", label)
        if not self.instances:
            # None left: back to how a fresh install starts, with one place to set up.
            first = Instance(self, MAIN, self.paths)
            self.instances[MAIN] = first
            if not self._shutdown:
                first.open()
                self._launch(first)
        self._last_status_text = ""
        self._publish_status()

    def _sort_instances(self) -> None:
        """The order accounts are shown in: the same now as after the next start."""
        order = sorted(self.instances, key=lambda ident: (ident != MAIN, ident))
        for ident in order:
            self.instances.move_to_end(ident)

    # -- what is asked of every account when none is named ----------------------

    def request_restart(self, reason: str = "manual") -> None:
        for instance in self.instances.values():
            instance.request_restart(reason)

    def request_update(self) -> None:
        """Look for a new TPM release now and restart every account into it."""
        for instance in self.instances.values():
            instance.request_update()

    def request_resume(self) -> None:
        for instance in self.instances.values():
            instance.request_resume()

    def request_pause(self, seconds: Optional[float]) -> None:
        for instance in self.instances.values():
            instance.request_pause(seconds)

    def reload_config(self) -> None:
        """Re-read the config files now (the dashboard and tunnel follow at once)."""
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
        primary = self.primary
        primary._notify(messages.dashboard(primary._ctx(), url=url,
                                           temporary=url.endswith(".trycloudflare.com")))

    # ------------------------------------------------------------------
    # entry point
    # ------------------------------------------------------------------

    async def run(self) -> int:
        self._loop = asyncio.get_running_loop()
        self._stopped = asyncio.Event()
        self._program_lock = asyncio.Lock()
        self.paths.ensure()
        self._acquire_lock()
        server = None
        watchdog = None
        tunnel_task = None
        signals: List[int] = []
        stdin_reader = False
        try:
            self.load_settings()
            for instance in self.instances.values():
                instance.open()

            server_socket = control.bind(self.paths.socket)
            server = await asyncio.start_unix_server(
                self._handle_client, sock=server_socket, limit=control.MAX_LINE)

            for signum, name in ((signal.SIGTERM, "SIGTERM"), (signal.SIGINT, "Ctrl-C")):
                self._loop.add_signal_handler(signum, self._request_shutdown, name)
                signals.append(signum)
            self._loop.add_signal_handler(signal.SIGHUP, self.request_restart, "reload")
            signals.append(signal.SIGHUP)

            watchdog = self._loop.create_task(self._watchdog())
            self._tunnel = TunnelManager(self.paths, lambda: self.settings, self._on_tunnel_url)
            tunnel_task = self._loop.create_task(self._tunnel.run())
            self._keep(self._self_update_loop())
            self._keep(self._liquidation_loop())
            self._keep(self.hub.watch())
            self._keep(self.agent.run())
            await self._apply_web()
            if self.echo and sys.stdin is not None and sys.stdin.isatty():
                with contextlib.suppress(Exception):
                    self._loop.add_reader(sys.stdin.fileno(), self._on_stdin)
                    stdin_reader = True

            log.info("nijasc-tpm %s supervising %s", __version__, self.paths.home)
            sdnotify.ready()
            await self._run_instances()
        finally:
            sdnotify.stopping()
            # Whatever went wrong, never leave TPM running without a supervisor.
            for instance in self.instances.values():
                instance.kill()
            for task in list(self._instance_tasks.values()):
                task.cancel()
            for task in list(self._instance_tasks.values()):
                with contextlib.suppress(BaseException):
                    await task
            self._instance_tasks.clear()
            if watchdog is not None:
                watchdog.cancel()
            for task in list(self._update_tasks):
                task.cancel()
            with contextlib.suppress(Exception):
                await self.cancel_tunnel_setup()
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
            if stdin_reader:
                with contextlib.suppress(Exception):
                    self._loop.remove_reader(sys.stdin.fileno())
            for signum in signals:
                with contextlib.suppress(Exception):
                    self._loop.remove_signal_handler(signum)
            if server is not None:
                server.close()
            for instance in self.instances.values():
                with contextlib.suppress(Exception):
                    await instance.close()
            if server is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(server.wait_closed(), 3)
                with contextlib.suppress(OSError):
                    os.unlink(str(self.paths.socket))
            self._release_lock()
            log.info("stopped")
        return 0

    async def _run_instances(self) -> None:
        """Every account looks after its own TPM, side by side, until the scheduler stops."""
        assert self._stopped is not None
        if not self._shutdown:
            for instance in list(self.instances.values()):
                self._launch(instance)
            await self._stopped.wait()
        tasks = list(self._instance_tasks.values())
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def _launch(self, instance: Instance) -> None:
        assert self._loop is not None
        task = self._loop.create_task(instance.run())

        def finished(done: "asyncio.Task[None]") -> None:
            if not done.cancelled() and done.exception() is not None:
                log.error("the account %s is no longer looked after: %r", instance.label, done.exception())

        task.add_done_callback(finished)
        self._instance_tasks[instance.id] = task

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
    # stopping, and typing in the foreground
    # ------------------------------------------------------------------

    def _request_shutdown(self, reason: str = "") -> None:
        if not self._shutdown:
            log.info("shutting down (%s)", reason or "requested")
        self._shutdown = True
        self._shutdown_reason = reason
        if self._stopped is not None:
            self._stopped.set()
        for instance in self.instances.values():
            instance._wake_up()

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
                self.primary.write_input(line)

    # ------------------------------------------------------------------
    # control channel
    # ------------------------------------------------------------------

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        def reply(obj: Dict[str, Any]) -> None:
            writer.write(json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n")

        attached: Optional[Instance] = None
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

            # "account" names one account (by id or Minecraft name). Without it, a command is
            # for all of them - or, where only one can be meant, for the only one there is.
            named = request.get("account")
            chosen: Optional[Instance] = None
            if named is not None:
                chosen = self.find_instance(named)
                if chosen is None:
                    reply({"ok": False, "error": "there is no account '%s' (accounts: %s)" % (
                        str(named)[:40], ", ".join(instance.label for instance in self.instances.values()))})
                    return
            targets = [chosen] if chosen is not None else list(self.instances.values())
            one = chosen if chosen is not None else (targets[0] if len(targets) == 1 else None)
            which = "several accounts are set up; say which one with --account NAME (%s)" % ", ".join(
                instance.label for instance in self.instances.values())

            if cmd == "status":
                reply(self.status(chosen))
            elif cmd == "account-add":
                name, like = request.get("name"), request.get("like")
                model = self.find_instance(like) if like else None
                if not isinstance(name, str) or not name.strip():
                    reply({"ok": False, "error": "no Minecraft name was given"})
                elif like and model is None:
                    reply({"ok": False, "error": "there is no account '%s' to take the settings from" % str(like)[:40]})
                else:
                    try:
                        created = self.add_account(name, model)
                        reply({"ok": True, "id": created.id, "folder": str(created.paths.home)})
                    except Refused as exc:
                        reply({"ok": False, "error": str(exc)})
            elif cmd == "account-remove":
                if chosen is None:
                    reply({"ok": False, "error": "say which account"})
                else:
                    label = chosen.label
                    try:
                        await self.remove_account(chosen)
                        reply({"ok": True, "label": label})
                    except Refused as exc:
                        reply({"ok": False, "error": str(exc)})
            elif cmd == "restart":
                for instance in targets:
                    instance.request_restart("manual")
                reply({"ok": True})
            elif cmd == "reload":
                for instance in targets:
                    instance.request_restart("reload")
                reply({"ok": True})
            elif cmd == "pause":
                seconds = request.get("seconds")
                if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and seconds > 0:
                    wanted: Optional[float] = min(float(seconds), 365 * 86400.0)
                else:
                    wanted = None
                for instance in targets:
                    instance.request_pause(wanted)
                reply({"ok": True})
            elif cmd == "resume":
                for instance in targets:
                    instance.request_resume()
                reply({"ok": True})
            elif cmd == "update":
                for instance in targets:
                    instance.request_update()
                reply({"ok": True})
            elif cmd == "web-reload":
                self._load_config()
                await self._apply_web()
                reply({"ok": True, "web": self.status()["web"], "tunnel": self.tunnel_status()})
            elif cmd == "node-status":
                view = self.hub.view()
                view["agent"] = self.agent.status()
                reply(dict(view, ok=True))
            elif cmd == "node-invite":
                try:
                    reply(dict(self.hub.invite(request.get("name") or "", request.get("url") or ""), ok=True))
                except nodes.Refused as exc:
                    reply({"ok": False, "error": str(exc)})
            elif cmd == "node-cancel-invites":
                reply({"ok": True, "cancelled": self.hub.cancel_invites()})
            elif cmd == "node-remove":
                ident = self.hub.find(request.get("node"))
                if ident is None:
                    reply({"ok": False, "error": "there is no node '%s'" % str(request.get("node"))[:40]})
                else:
                    reply({"ok": True, "name": self.hub.remove(ident)})
            elif cmd == "stop":
                self._request_shutdown("stop command")
                reply({"ok": True})
            elif cmd == "send":
                text = request.get("text")
                if not isinstance(text, str) or not text.strip():
                    reply({"ok": False, "error": "nothing to send"})
                elif one is None:
                    reply({"ok": False, "error": which})
                elif one.write_input(text):
                    reply({"ok": True})
                else:
                    reply({"ok": False, "error": "TPM is not running right now"})
            elif cmd == "attach":
                if one is None:
                    reply({"ok": False, "error": which})
                    return
                attached = one
                reply({"ok": True, "state": one.state, "detail": one.state_detail, "account": one.label})
                for line in list(one._recent):
                    reply({"o": line})
                await writer.drain()
                one._clients.add(writer)
                while True:
                    raw = await reader.readline()
                    if not raw:
                        break
                    try:
                        obj = json.loads(raw.decode("utf-8", "replace"))
                    except ValueError:
                        continue
                    if isinstance(obj, dict) and isinstance(obj.get("i"), str) and obj["i"].strip():
                        if not one.write_input(obj["i"]):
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
            if attached is not None:
                attached._clients.discard(writer)
            with contextlib.suppress(Exception):
                writer.close()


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

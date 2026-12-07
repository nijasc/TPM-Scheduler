"""The `nijasc-tpm` command."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import platform
import pwd
import select
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import APP_NAME, MIN_PYTHON, REPO, REPO_URL, __version__
from . import accounts, control, detectors, fsutil, service, settings as settings_mod, tpmconfig, tunnel, updater
from .durations import DurationError, format_duration, parse_duration
from .paths import SERVICE_USER, SYSTEM_HOME, SYSTEM_POINTER, Paths, is_home, resolve_home, user_pointer
from .ui import UI, DownloadBar, NoInput
from .webhook import USER_AGENT

EXAMPLES = """\
usage: nijasc-tpm COMMAND [options]      (details: nijasc-tpm COMMAND --help)

commands:
  setup               guided setup (run it again any time to change things)
  status              what the bot is doing right now
  console             TPM's live console; type commands, Ctrl-C to leave
  logs [-f]           what TPM printed (add --scheduler for nijasc-tpm's own log)
  start | stop        start or stop the background service
  restart             restart TPM now (also applies changed settings)
  pause [2h] | resume take the bot offline for a while, e.g. while you play
  send TEXT           type one line into TPM's console, e.g. send /stats
  config              show settings; `config set KEY VALUE`, `config edit`, `config tpm`
  web                 the web dashboard: `web enable`, `web password`, `web tunnel`
  account             the accounts: `account add NAME`, `account remove NAME` (each is a bot of its own)
  node                several servers: `node invite` (on the main), `node join CODE`, `node remove NAME`
  update              look for a new TPM version now
  test-webhook        send a test message to Discord
  doctor              check that everything is in order
  self-update         update nijasc-tpm itself (--check only looks)
  uninstall           remove the service and the program (--purge also deletes the bot folder)

examples:
  nijasc-tpm setup
  nijasc-tpm pause 90m
  nijasc-tpm config set restart_every 6h
  nijasc-tpm web tunnel
"""

# Commands that manage system services or files outside the bot folder keep root.
_KEEP_ROOT = {"setup", "uninstall", "self-update", "post-update", "start", "stop", "doctor", "version", "help"}


class CliError(Exception):
    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=APP_NAME, description="Keeps TPM running around the clock, updated and reported on.",
        usage="%(prog)s COMMAND [options]   (see: %(prog)s help)", add_help=False)
    parser.add_argument("-h", "--help", action="store_true", dest="want_help", help=argparse.SUPPRESS)
    parser.add_argument("--home", metavar="DIR", help="bot folder (default: found automatically)")
    parser.add_argument("--account", metavar="NAME", help="which account a command is for, by its Minecraft name "
                                                          "(with several accounts; default: all of them)")
    parser.add_argument("--no-color", action="store_true", help="plain output without colours")
    parser.add_argument("--version", action="version", version="%s %s" % (APP_NAME, __version__))
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p = sub.add_parser("setup", help="guided setup")
    p.add_argument("-y", "--yes", action="store_true", help="do not ask; use defaults and the options below")
    p.add_argument("--ign", action="append", default=[], metavar="NAME", help="Minecraft account name (repeat for several: each gets a bot of its own)")
    p.add_argument("--discord-id", metavar="ID", help="your Discord user ID")
    p.add_argument("--webhook", metavar="URL", help="Discord webhook for TPM")
    p.add_argument("--alerts-webhook", metavar="URL", help="separate webhook for alerts ('off' for none)")
    p.add_argument("--restart-every", metavar="TIME", help="planned restart interval, e.g. 1h, 6h, off")
    p.add_argument("--import-config", metavar="PATH", help="existing TPM config.json5 to take over")
    p.add_argument("--run-as", metavar="USER", help="(root only) user that runs the bot")
    p.add_argument("--web", action="store_true", help="set up the web dashboard and finish the setup in the browser")
    p.add_argument("--dashboard", action="store_true", help="also enable the web dashboard")
    p.add_argument("--tunnel", choices=["off", "quick", "domain", "token"], help="how the dashboard is reachable from outside")
    p.add_argument("--tunnel-hostname", metavar="NAME", help="address for --tunnel domain/token, e.g. tpm.example.com")
    p.add_argument("--tunnel-token", metavar="TOKEN", help="token for --tunnel token")
    p.add_argument("--web-password", metavar="PASSWORD", help="dashboard password (default: generated)")
    p.add_argument("--no-service", action="store_true", help="do not install a background service")
    p.add_argument("--no-start", action="store_true", help="install but do not start")
    p.add_argument("--no-download", action="store_true", help="do not download TPM now")
    p.add_argument("--no-wait", action="store_true", help="do not wait for the first login")
    p.add_argument("--force", action="store_true", help="continue on unsupported machines")
    p.add_argument("--join", metavar="CODE", help="make this server a node of the main the join code is from "
                                                  "(implies --yes; accounts are then added on the main's dashboard)")
    p.add_argument("--node-name", metavar="NAME", help="with --join: what this node is called (default: the host name)")

    p = sub.add_parser("run", help="run in the foreground (what the service does)")
    p.add_argument("--no-echo", action="store_true", help="do not print TPM's output")
    p.add_argument("-v", "--verbose", action="store_true", help="more detail in the log")

    sub.add_parser("start", help="start the background service")
    sub.add_parser("stop", help="stop the background service")
    p = sub.add_parser("restart", help="restart TPM now")
    p.add_argument("--service", action="store_true", help="restart the whole scheduler, not just TPM")
    p = sub.add_parser("status", help="show what the bot is doing")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p = sub.add_parser("pause", help="take the bot offline")
    p.add_argument("duration", nargs="?", help="how long, e.g. 30m or 2h (default: until resumed)")
    sub.add_parser("resume", help="bring the bot back")

    p = sub.add_parser("console", aliases=["attach"], help="TPM's live console")
    p = sub.add_parser("send", help="type one line into TPM's console")
    p.add_argument("text", nargs="+")
    p = sub.add_parser("logs", help="show what TPM printed")
    p.add_argument("-f", "--follow", action="store_true", help="keep showing new lines")
    p.add_argument("-n", "--lines", type=int, default=40, metavar="N", help="how many lines (default 40)")
    p.add_argument("--scheduler", action="store_true", help="show nijasc-tpm's own log instead")

    p = sub.add_parser("config", help="show or change settings")
    p.add_argument("action", nargs="?", choices=["show", "set", "edit", "tpm", "path"], default="show")
    p.add_argument("key", nargs="?")
    p.add_argument("value", nargs="*")

    p = sub.add_parser("web", help="the web dashboard")
    p.add_argument("action", nargs="?", choices=["status", "enable", "disable", "password", "tunnel"], default="status")
    p.add_argument("mode", nargs="?", choices=["off", "quick", "domain", "token"], help="for `web tunnel`")
    p.add_argument("--port", type=int, help="port for `web enable`")
    p.add_argument("--bind", choices=["127.0.0.1", "0.0.0.0"], help="listen address for `web enable`")
    p.add_argument("--hostname", help="address for `web tunnel domain|token`")
    p.add_argument("--token", help="token for `web tunnel token`")
    p.add_argument("--generate", action="store_true", help="`web password`: create one instead of asking")
    p.add_argument("-y", "--yes", action="store_true", help="do not ask")

    p = sub.add_parser("account", help="list, add or remove accounts")
    p.add_argument("action", nargs="?", choices=["list", "add", "remove"], default="list")
    p.add_argument("name", nargs="?", help="Minecraft name of the account")
    p.add_argument("--like", metavar="NAME", help="`account add`: start with the TPM settings of this account "
                                                  "(default: the first one; 'none' for TPM's own)")
    p.add_argument("-y", "--yes", action="store_true", help="do not ask")

    p = sub.add_parser("node", help="several servers: a main and the nodes that report to it")
    p.add_argument("action", nargs="?", choices=["status", "invite", "join", "remove", "leave"], default="status")
    p.add_argument("target", nargs="?", help="the join code for `node join`, the node for `node remove`")
    p.add_argument("--name", metavar="NAME", help="`invite`/`join`: what the new node is called (default: its host name)")
    p.add_argument("--url", metavar="URL", help="`invite`: the address nodes reach this server at "
                                                "(default: the setting node_url, else the dashboard's domain)")
    p.add_argument("--cancel", action="store_true", help="`invite`: throw away the join codes that wait")
    p.add_argument("--json", action="store_true", help="`status`: machine-readable output")
    p.add_argument("-y", "--yes", action="store_true", help="do not ask")

    p = sub.add_parser("update", help="look for a new TPM version")
    sub.add_parser("test-webhook", help="send a test message to Discord")
    sub.add_parser("doctor", help="check that everything is in order")
    p = sub.add_parser("self-update", help="update nijasc-tpm itself")
    p.add_argument("--check", action="store_true", help="only say whether a newer release exists")
    p.add_argument("--ref", metavar="NAME", help="install this branch or tag instead of the newest release "
                                                 "(e.g. main; such downloads have no checksum)")
    sub.add_parser("post-update", help=argparse.SUPPRESS)
    p = sub.add_parser("uninstall", help="remove nijasc-tpm")
    p.add_argument("--purge", action="store_true", help="also delete the bot folder (config, logins, logs)")
    p.add_argument("-y", "--yes", action="store_true", help="do not ask")
    sub.add_parser("version", help="show the version")
    sub.add_parser("help", help="show this help")
    return parser


# ---------------------------------------------------------------------------
# shared helpers
# ---------------------------------------------------------------------------


def _drop_to_owner(paths: Paths) -> None:
    """Root never works inside a folder owned by someone else: become that user."""
    if os.geteuid() != 0:
        return
    owner = fsutil.owner_of(paths.home)
    if owner is None or owner[0] == 0:
        return
    fsutil.drop_privileges(owner[0], owner[1])


def _require_home(paths: Paths) -> None:
    if is_home(paths.home):
        return
    if paths.home.exists() and not os.access(str(paths.home), os.R_OK | os.X_OK):
        raise CliError("No permission to read %s. Try: sudo %s %s"
                       % (paths.home, APP_NAME, " ".join(sys.argv[1:])))
    raise CliError("nijasc-tpm is not set up yet. Run: %s setup" % APP_NAME)


def _status_or_none(paths: Paths) -> Optional[Dict[str, Any]]:
    return control.status(paths)


def _backend() -> str:
    return service.installed_backend()


def _clock(timestamp: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(timestamp))


def _named(args: argparse.Namespace) -> Dict[str, Any]:
    """What a request to the scheduler carries when --account names one."""
    name = getattr(args, "account", None)
    return {"account": name} if name else {}


def _whose(args: argparse.Namespace) -> str:
    name = getattr(args, "account", None)
    return " of %s" % name if name else ""


def _account_paths(args: argparse.Namespace, paths: Paths) -> Paths:
    """The folder of the account a command that reads files is about: the one named with
    --account, or the only one there is."""
    known = accounts.all_ids(paths)
    name = getattr(args, "account", None)
    if name:
        ident = accounts.find(paths, name)
        if ident is None:
            raise CliError("There is no account '%s'. Accounts: %s" % (name, _account_names(paths)))
        return accounts.account_paths(paths, ident)
    if len(known) > 1:
        raise CliError("Several accounts are set up. Say which one: %s --account NAME %s   (accounts: %s)"
                       % (APP_NAME, args.command, _account_names(paths)))
    return accounts.account_paths(paths, known[0])


def _account_names(paths: Paths) -> str:
    return ", ".join(", ".join(accounts.names_of(paths, ident)) or ident for ident in accounts.all_ids(paths))


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------


def cmd_setup(args: argparse.Namespace, ui: UI) -> int:
    from .wizard import Options, Wizard

    options = Options()
    options.yes = args.yes
    options.home = args.home
    options.igns = list(args.ign)
    options.discord_id = args.discord_id
    options.webhook = args.webhook
    options.alerts_webhook = args.alerts_webhook
    options.restart_every = args.restart_every
    options.import_config = args.import_config
    options.run_as = args.run_as
    options.service = not args.no_service
    options.start = not args.no_start
    options.download = not args.no_download
    options.wait = not args.no_wait
    options.force = args.force
    options.web_first = args.web
    options.dashboard = args.dashboard or args.web or bool(args.tunnel)
    options.tunnel = args.tunnel
    options.tunnel_hostname = args.tunnel_hostname
    options.tunnel_token = args.tunnel_token
    options.web_password = args.web_password
    options.join = args.join
    options.node_name = args.node_name
    if args.join:
        options.yes = True
    ui.assume_yes = options.yes
    return Wizard(options, ui).run()


def cmd_run(args: argparse.Namespace, paths: Paths, ui: UI) -> int:
    from . import supervisor

    if not paths.home.exists():
        raise CliError("%s does not exist. Run: %s setup" % (paths.home, APP_NAME))
    os.chdir(str(paths.home))
    return supervisor.run(paths, echo=False if args.no_echo else None, verbose=args.verbose)


def cmd_start(args: argparse.Namespace, paths: Paths, ui: UI) -> int:
    _require_home(paths)
    backend = _backend()
    if _status_or_none(paths) is not None:
        ui.ok("Already running")
        return 0
    if backend == service.NONE:
        owner = fsutil.owner_of(paths.home)
        uid, gid = owner if owner else (None, None)
        service.start_background(paths, uid, gid)
    else:
        service.start(backend)
    if not service.wait_until_running(paths, 30):
        raise CliError("The scheduler did not come up. Look at: %s logs --scheduler" % APP_NAME)
    ui.ok("Started")
    return 0


def cmd_stop(args: argparse.Namespace, paths: Paths, ui: UI) -> int:
    backend = _backend()
    if backend != service.NONE:
        service.stop(backend)
        ui.ok("Stopped (it starts again at boot; `%s uninstall` removes it)" % APP_NAME)
        return 0
    try:
        control.request(paths, "stop")
    except control.NotRunning:
        ui.ok("Not running")
        return 0
    for _ in range(150):
        if _status_or_none(paths) is None:
            break
        time.sleep(0.2)
    ui.ok("Stopped")
    return 0


def cmd_restart(args: argparse.Namespace, paths: Paths, ui: UI) -> int:
    _require_home(paths)
    if args.service:
        backend = _backend()
        if backend == service.NONE:
            cmd_stop(args, paths, ui)
            return cmd_start(args, paths, ui)
        service.restart(backend)
        ui.ok("The scheduler was restarted")
        return 0
    control.request(paths, "restart", **_named(args))
    ui.ok("Restarting TPM%s" % _whose(args))
    return 0


def cmd_pause(args: argparse.Namespace, paths: Paths, ui: UI) -> int:
    seconds = 0.0
    if args.duration:
        try:
            seconds = parse_duration(args.duration)
        except DurationError as exc:
            raise CliError(str(exc)) from None
    control.request(paths, "pause", seconds=seconds, **_named(args))
    if seconds:
        ui.ok("Paused for %s (until %s). Back earlier with: %s resume"
              % (format_duration(seconds), _clock(time.time() + seconds), APP_NAME))
    else:
        ui.ok("Paused until you run: %s resume" % APP_NAME)
    return 0


def cmd_resume(args: argparse.Namespace, paths: Paths, ui: UI) -> int:
    control.request(paths, "resume", **_named(args))
    ui.ok("Resuming")
    return 0


def cmd_send(args: argparse.Namespace, paths: Paths, ui: UI) -> int:
    control.request(paths, "send", text=" ".join(args.text), **_named(args))
    ui.ok("Sent. See the answer with: %s logs" % APP_NAME)
    return 0


def _state_line(ui: UI, status: Dict[str, Any]) -> str:
    state = str(status.get("state"))
    colours = {"online": "green", "sign-in needed": "yellow", "waiting": "yellow",
               "needs attention": "red", "paused": "blue"}
    dot = ui.style(ui.sym("●", "*"), colours.get(state, "cyan"))
    text = state
    names = status.get("logged_in") or []
    if state == "online" and names:
        text = "online as %s" % ", ".join(names)
    elif status.get("detail"):
        text = "%s (%s)" % (state, status["detail"])
    return "%s %s" % (dot, ui.style(text, "bold"))


def cmd_status(args: argparse.Namespace, paths: Paths, ui: UI) -> int:
    backend = _backend()
    try:
        status = control.request(paths, "status", **_named(args))
        problem = ""
    except control.NotRunning:
        status, problem = None, ""
    except control.ControlError as exc:
        if getattr(args, "account", None):
            raise CliError(str(exc)[:1].upper() + str(exc)[1:]) from None      # no such account: say that, not "not running"
        status, problem = None, str(exc)
    service_state = ""
    if backend != service.NONE:
        service_state = "%s, %s" % (service.is_active(backend), service.is_enabled(backend))

    if args.json:
        payload = {"running": status is not None, "service": backend, "service_state": service_state,
                   "home": str(paths.home), "status": status}
        if problem:
            payload["error"] = problem
        print(json.dumps(payload, indent=2))
        return 0 if status is not None else 3

    ui.blank()
    if status is None:
        ui.write("  %s %s" % (ui.style(ui.sym("●", "*"), "red"), ui.style("not running", "bold")))
        if problem:
            ui.note(problem)
        elif not is_home(paths.home):
            ui.note("Not set up yet. Run: %s setup" % APP_NAME)
        else:
            ui.note("Start it with: %s start" % APP_NAME)
        if service_state:
            ui.rows([("Service", "systemd (%s): %s" % (backend, service_state))])
        ui.blank()
        return 3

    now = float(status.get("now") or time.time())
    everybody = status.get("instances") or []
    if len(everybody) > 1 and not getattr(args, "account", None):
        # Several accounts: each in short, then what they share. One of them in full:
        # nijasc-tpm --account NAME status
        for entry in everybody:
            ui.write("  %s  %s" % (_state_line(ui, entry), ui.style(str(entry.get("label")), "bold")))
            ui.rows(_account_rows(ui, entry, now))
            ui.blank()
        ui.rows(_shared_rows(ui, status, paths, backend, service_state))
        for entry in everybody:
            for item in entry.get("problems") or []:
                ui.warn("%s: %s" % (entry.get("label"), item))
        ui.note("One account in full: %s --account NAME status" % APP_NAME)
        ui.blank()
        return 0
    ui.write("  " + _state_line(ui, status))
    rows: List[Tuple[str, str]] = []
    shown = status.get("accounts") or []
    if shown:
        rows.append(("Account" if len(shown) == 1 else "Accounts", ", ".join(shown)))
    if status.get("tpm_version"):
        pid = status.get("tpm_pid")
        rows.append(("TPM", "%s%s" % (status["tpm_version"], " (process %d)" % pid if pid else "")))
    if status.get("online_since"):
        rows.append(("Online since", "%s (%s)" % (_clock(status["online_since"]),
                                                  format_duration(now - status["online_since"], off="0s"))))
    if status.get("next_restart_at"):
        rows.append(("Planned restart", "%s (in %s)" % (_clock(status["next_restart_at"]),
                                                        format_duration(status["next_restart_at"] - now, off="now"))))
    elif status.get("tpm_pid") and not status.get("restart_every"):
        rows.append(("Planned restart", "off"))
    login = status.get("login")
    if isinstance(login, dict):
        rows.append(("Sign in", "open %s and enter %s" % (login.get("url"), ui.style(str(login.get("code")), "bold"))))
    if status.get("paused"):
        until = status.get("paused_until")
        rows.append(("Paused", "until %s" % _clock(until) if until else "until you run: %s resume" % APP_NAME))
    if status.get("halted_reason"):
        rows.append(("Needs you", ui.style(str(status["halted_reason"]), "red")))
    if status.get("resume_at"):
        rows.append(("Next start", "%s (in %s)" % (_clock(status["resume_at"]),
                                                   format_duration(status["resume_at"] - now, off="now"))))
    counts = status.get("stats") or {}
    rows.append(("Since %s" % _clock(status.get("started_at") or now),
                 "%d planned restarts, %d crashes, %d kicks" % (
                     counts.get("planned_restarts", 0), counts.get("crashes", 0), counts.get("kicks", 0))))
    last = status.get("last_end")
    if isinstance(last, dict):
        what = {"scheduled": "planned restart", "manual": "restart on request", "exit": "TPM stopped by itself",
                "kicked": "kicked from Hypixel", "stalled": "TPM froze", "idle": "restarted because it could not flip",
                "memory": "restarted because its memory grew",
                "startup-timeout": "login took too long",
                "pause": "paused", "spawn-failed": "TPM could not be started",
                "outdated": "TPM is too old for Hypixel"}.get(str(last.get("kind")), str(last.get("kind")))
        rows.append(("Last event", "%s at %s" % (what, _clock(float(last.get("at") or now)))))
    rows.append(("Alerts", "on (Discord)" if status.get("notifications") else "off (no webhook)"))
    cofl = status.get("cofl") or {}
    links = [entry.get("url") for entry in cofl.get("logins") or []
             if isinstance(entry, dict) and str(entry.get("url")).startswith(detectors.COFL_LOGIN_PREFIX)]
    if links:
        rows.append(("Coflnet", ui.style("not linked. Sign in here: %s" % links[-1], "yellow")))
    elif cofl.get("linked") is True:
        rows.append(("Coflnet", "linked%s" % (" (%s)" % cofl["tier"] if cofl.get("tier") else "")))
    elif cofl.get("linked") is False:
        rows.append(("Coflnet", ui.style("not linked. Get a link with: %s send /cofl login" % APP_NAME, "yellow")))
    web = status.get("web") or {}
    tunnel_state = status.get("tunnel") or {}
    if web.get("enabled"):
        where = tunnel_state.get("url") or "http://%s:%s" % (web.get("bind"), web.get("port"))
        rows.append(("Dashboard", "%s%s" % (where, "" if web.get("listening") else "  (not listening: %s)" % web.get("error"))))
    if backend != service.NONE:
        rows.append(("Service", "systemd (%s): %s" % (backend, service_state)))
    else:
        rows.append(("Service", "background process (no systemd)"))
    rows.append(("Bot folder", str(paths.home)))
    update = status.get("update") or {}
    if update.get("available"):
        rows.append(("Update", ui.style("%s %s is available. Install it from the dashboard or with: %s self-update"
                                        % (APP_NAME, update.get("latest"), APP_NAME), "yellow")))
    ui.rows(rows)
    for item in status.get("problems") or []:
        ui.warn(str(item))
    ui.blank()
    return 0


def _account_rows(ui: UI, entry: Dict[str, Any], now: float) -> List[Tuple[str, str]]:
    """One account in the list of several: what matters about it right now."""
    rows: List[Tuple[str, str]] = []
    if entry.get("online_since"):
        rows.append(("Online since", "%s (%s)" % (_clock(entry["online_since"]),
                                                  format_duration(now - entry["online_since"], off="0s"))))
    if entry.get("next_restart_at"):
        rows.append(("Planned restart", "%s (in %s)" % (_clock(entry["next_restart_at"]),
                                                        format_duration(entry["next_restart_at"] - now, off="now"))))
    login = entry.get("login")
    if isinstance(login, dict):
        rows.append(("Sign in", "open %s and enter %s" % (login.get("url"), ui.style(str(login.get("code")), "bold"))))
    if entry.get("paused"):
        until = entry.get("paused_until")
        rows.append(("Paused", "until %s" % _clock(until) if until else "until you run: %s resume" % APP_NAME))
    if entry.get("halted_reason"):
        rows.append(("Needs you", ui.style(str(entry["halted_reason"]), "red")))
    if entry.get("resume_at"):
        rows.append(("Next start", "%s (in %s)" % (_clock(entry["resume_at"]),
                                                   format_duration(entry["resume_at"] - now, off="now"))))
    money = entry.get("money")
    if isinstance(money, dict) and money.get("total") is not None:
        rows.append(("Worth", "%s coins (purse and auctions)" % format(int(money["total"]), ",")))
    counts = entry.get("stats") or {}
    rows.append(("So far", "%d planned restarts, %d crashes, %d kicks" % (
        counts.get("planned_restarts", 0), counts.get("crashes", 0), counts.get("kicks", 0))))
    return rows


def _shared_rows(ui: UI, status: Dict[str, Any], paths: Paths, backend: str, service_state: str) -> List[Tuple[str, str]]:
    """What all accounts share: the dashboard, the service, the bot folder, a waiting update."""
    rows: List[Tuple[str, str]] = []
    web = status.get("web") or {}
    tunnel_state = status.get("tunnel") or {}
    if web.get("enabled"):
        where = tunnel_state.get("url") or "http://%s:%s" % (web.get("bind"), web.get("port"))
        rows.append(("Dashboard", "%s%s" % (where, "" if web.get("listening") else "  (not listening: %s)" % web.get("error"))))
    if backend != service.NONE:
        rows.append(("Service", "systemd (%s): %s" % (backend, service_state)))
    else:
        rows.append(("Service", "background process (no systemd)"))
    rows.append(("Bot folder", str(paths.home)))
    update = status.get("update") or {}
    if update.get("available"):
        rows.append(("Update", ui.style("%s %s is available. Install it from the dashboard or with: %s self-update"
                                        % (APP_NAME, update.get("latest"), APP_NAME), "yellow")))
    return rows


def _tail(path: Path, count: int) -> List[str]:
    try:
        with open(str(path), "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - 256 * 1024))
            data = handle.read()
    except OSError:
        return []
    return data.decode("utf-8", "replace").splitlines()[-count:] if count > 0 else []


def cmd_logs(args: argparse.Namespace, paths: Paths, ui: UI) -> int:
    _require_home(paths)
    path = paths.scheduler_log if args.scheduler else _account_paths(args, paths).console_log
    if not path.exists():
        ui.info("Nothing logged yet (%s)." % path)
        if not args.follow:
            return 0
    for line in _tail(path, args.lines):
        print(detectors.safe_for_terminal(line))
    if not args.follow:
        return 0
    try:
        position = path.stat().st_size if path.exists() else 0
        inode = path.stat().st_ino if path.exists() else None
        while True:
            time.sleep(0.5)
            try:
                info = path.stat()
            except OSError:
                continue
            if inode != info.st_ino or info.st_size < position:
                inode, position = info.st_ino, 0  # the log was rotated
            if info.st_size > position:
                with open(str(path), "rb") as handle:
                    handle.seek(position)
                    data = handle.read()
                    position = handle.tell()
                for line in data.decode("utf-8", "replace").splitlines():
                    print(detectors.safe_for_terminal(line))
                sys.stdout.flush()
    except KeyboardInterrupt:
        print()
    return 0


def cmd_console(args: argparse.Namespace, paths: Paths, ui: UI) -> int:
    sock, reader, hello = control.open_attach(paths, getattr(args, "account", None))
    interactive = sys.stdin is not None and sys.stdin.isatty()
    ui.write(ui.style("Connected to TPM's console%s (%s). Type commands such as /stats; Ctrl-C leaves, "
                      "the bot keeps running." % (_whose(args), hello.get("state")), "dim"))
    sock.setblocking(False)
    watch = [sock] + ([sys.stdin] if interactive else [])
    try:
        while True:
            while True:
                item = reader.pop()
                if item is None:
                    break
                if "o" in item:
                    sys.stdout.write(detectors.safe_for_terminal(str(item["o"])) + "\x1b[0m\n")
                elif "n" in item:
                    ui.warn(str(item["n"]))
            sys.stdout.flush()
            ready, _, _ = select.select(watch, [], [], 1.0)
            if sock in ready and not reader.feed():
                ui.write(ui.style("The scheduler closed the connection.", "dim"))
                return 0
            if interactive and sys.stdin in ready:
                line = sys.stdin.readline()
                if not line:
                    return 0
                if line.strip():
                    sock.setblocking(True)
                    control.send_line(sock, {"i": line.rstrip("\r\n")})
                    sock.setblocking(False)
    except KeyboardInterrupt:
        print()
        ui.write(ui.style("Left the console. The bot keeps running.", "dim"))
        return 0
    finally:
        sock.close()


def _editor() -> List[str]:
    for candidate in (os.environ.get("VISUAL"), os.environ.get("EDITOR"), "nano", "vim", "vi"):
        if candidate and shutil.which(candidate.split()[0]):
            return candidate.split()
    raise CliError("No text editor found. Set one, for example: export EDITOR=nano")


def _apply_hint(paths: Paths, ui: UI) -> None:
    try:
        running = _status_or_none(paths) is not None
    except control.ControlError:
        running = False
    if not running:
        return
    if ui.assume_yes or not sys.stdin.isatty():
        ui.note("Apply it with: %s restart" % APP_NAME)
    elif ui.confirm("Restart TPM now to apply it?", True):
        control.request(paths, "restart")
        ui.ok("Restarting TPM")


def cmd_config(args: argparse.Namespace, paths: Paths, ui: UI) -> int:
    action = args.action
    if action == "path":
        print(paths.settings)
        for ident in accounts.all_ids(paths):
            print(accounts.account_paths(paths, ident).tpm_config)
        return 0
    _require_home(paths)
    if action == "show":
        current, problems = settings_mod.load(paths.settings)
        ui.heading("nijasc-tpm settings  %s" % ui.style(str(paths.settings), "dim"))
        for key, spec in settings_mod.SPECS.items():
            value = current[key]
            shown = fsutil.mask_webhook(value) if spec.kind == "webhook" and value else value
            if shown == "":
                shown = ui.style("(empty)", "dim")
            ui.write("  %s %s" % (ui.style(key.ljust(26), "cyan"), shown))
            ui.note(spec.help)
        for problem in problems:
            ui.warn(problem)
        # TPM's own settings: one file per account
        for ident in accounts.all_ids(paths):
            mine = accounts.account_paths(paths, ident)
            try:
                tpm = tpmconfig.read(mine.tpm_config)
                ui.heading("TPM settings  %s" % ui.style(str(mine.tpm_config), "dim"))
                hooks = tpmconfig.webhooks(tpm)
                ui.rows([("Account", tpmconfig.summary(tpm) or "(none)"),
                         ("Discord ID", tpmconfig.discord_id(tpm) or "(not set)"),
                         ("Webhook", fsutil.mask_webhook(hooks[0]) if hooks else "(not set)")])
                for problem in tpmconfig.problems(tpm):
                    ui.warn(problem)
            except tpmconfig.TPMConfigError as exc:
                ui.warn(str(exc))
        ui.blank()
        ui.note("Change: %s config set KEY VALUE   ·   %s config edit   ·   %s config tpm"
                % (APP_NAME, APP_NAME, APP_NAME))
        return 0
    if action == "set":
        if not args.key or not args.value:
            raise CliError("Usage: %s config set KEY VALUE   (see the keys with: %s config)"
                           % (APP_NAME, APP_NAME))
        try:
            settings_mod.update(paths.settings, {args.key: " ".join(args.value)})
        except settings_mod.SettingError as exc:
            raise CliError(str(exc)) from None
        ui.ok("Saved %s" % args.key)
        if args.key.startswith(("web_", "tunnel")):
            from . import webcli

            webcli.reload_running(paths)
        else:
            _apply_hint(paths, ui)
        return 0
    target = _account_paths(args, paths).tpm_config if action == "tpm" else paths.settings
    if action == "tpm" and not target.exists():
        raise CliError("TPM has no config yet. Run: %s setup" % APP_NAME)
    if action == "edit" and not target.exists():
        settings_mod.save(target, {})
    subprocess.call(_editor() + [str(target)])
    if action == "tpm":
        try:
            config = tpmconfig.read(target)
        except tpmconfig.TPMConfigError as exc:
            raise CliError("%s\nTPM will not start until this is fixed. Run `%s config tpm` again."
                           % (exc, APP_NAME)) from None
        for problem in tpmconfig.problems(config):
            ui.warn(problem)
    else:
        _, problems = settings_mod.load(target)
        for problem in problems:
            ui.warn(problem)
    ui.ok("Saved")
    _apply_hint(paths, ui)
    return 0


def cmd_web(args: argparse.Namespace, paths: Paths, ui: UI) -> int:
    from . import webcli

    _require_home(paths)
    ui.assume_yes = ui.assume_yes or args.yes
    action = args.action
    try:
        if action == "enable":
            if args.port is not None and not 1024 <= args.port <= 65535:
                raise CliError("--port must be between 1024 and 65535")
            webcli.enable(paths, ui, port=args.port, bind=args.bind)
            webcli.reload_running(paths)
            ui.ok("The dashboard is on")
            webcli.print_access(paths, ui)
            current, _ = settings_mod.load(paths.settings)
            if current["tunnel"] == "off":
                ui.note("Reach it from outside with: %s web tunnel" % APP_NAME)
        elif action == "disable":
            webcli.disable(paths)
            webcli.reload_running(paths)
            ui.ok("The dashboard is off")
        elif action == "password":
            shown = webcli.set_password(paths, ui, generate=True if args.generate else None)
            ui.ok("Password changed. Everyone is signed out.")
            if shown:
                webcli.show_password(ui, shown)
        elif action == "tunnel":
            mode = webcli.choose_tunnel(paths, ui, args.mode, hostname=args.hostname, token=args.token)
            if mode != "off" and not webcli.has_password(paths):
                shown = webcli.set_password(paths, ui)
                if shown:
                    webcli.show_password(ui, shown)
            reloaded = webcli.reload_running(paths)
            ui.ok("Tunnel: %s" % {"off": "off", "quick": "quick link", "domain": "your own domain",
                                  "token": "Cloudflare token"}[mode])
            if reloaded is not None and mode != "off":
                webcli.wait_for_tunnel(paths, ui)
            webcli.print_access(paths, ui)
        else:
            ui.heading("Web dashboard")
            webcli.print_access(paths, ui)
            ui.blank()
    except webcli.WebSetupError as exc:
        raise CliError(str(exc)) from None
    except settings_mod.SettingError as exc:
        raise CliError(str(exc)) from None
    return 0


def cmd_account(args: argparse.Namespace, paths: Paths, ui: UI) -> int:
    """`account`: list the accounts, add one, remove one. Each is a bot of its own."""
    _require_home(paths)
    ui.assume_yes = ui.assume_yes or args.yes
    action = args.action
    try:
        running = control.status(paths) is not None
    except control.ControlError:
        running = False

    if action == "list":
        ui.heading("Accounts")
        for ident in accounts.all_ids(paths):
            mine = accounts.account_paths(paths, ident)
            names = ", ".join(accounts.names_of(paths, ident)) or ("(a login by token)" if mine.tpm_config.exists() else "(not set up yet)")
            ui.write("  %s  %s" % (ui.style(names.ljust(18), "bold"), ui.style(str(mine.home), "dim")))
        ui.blank()
        ui.note("Add one: %s account add NAME   ·   remove one: %s account remove NAME" % (APP_NAME, APP_NAME))
        return 0

    if not args.name:
        raise CliError("Usage: %s account %s NAME" % (APP_NAME, action))

    if action == "add":
        name = args.name.strip()
        if not tpmconfig.IGN_RE.match(name):
            raise CliError("'%s' is not a Minecraft name (2 to 16 letters, digits or underscores)." % name[:20])
        if accounts.find(paths, name) is not None:
            raise CliError("%s is already set up." % name)
        if not accounts.has_main(paths) and not accounts.ids(paths):
            raise CliError("Set up the first account first: %s setup" % APP_NAME)
        like = None if (args.like or "").lower() == "none" else (args.like or accounts.all_ids(paths)[0])
        if like is not None and accounts.find(paths, like) is None:
            raise CliError("There is no account '%s' to take the settings from. Accounts: %s" % (like, _account_names(paths)))
        if running:
            reply = control.request(paths, "account-add", name=name, like=like)
            where = reply.get("folder")
        else:
            template = tpmconfig.read_or_empty(accounts.account_paths(paths, accounts.find(paths, like)).tpm_config) if like else None
            try:
                where = accounts.account_paths(paths, accounts.create(paths, name, template)).home
            except accounts.AccountError as exc:
                raise CliError(str(exc)) from None
        ui.ok("Added %s as a bot of its own (%s)" % (name, where))
        if running:
            ui.note("Its TPM is starting. It asks for a Microsoft sign-in once: see `%s status` or the dashboard." % APP_NAME)
        else:
            ui.note("It starts with the scheduler: %s start" % APP_NAME)
        return 0

    # remove
    ident = accounts.find(paths, args.name)
    if ident is None:
        raise CliError("There is no account '%s'. Accounts: %s" % (args.name, _account_names(paths)))
    label = ", ".join(accounts.names_of(paths, ident)) or ident
    ui.warn("This deletes everything that belongs to %s: its settings, its saved Microsoft login, its "
            "statistics (%s). The other accounts are not touched." % (label, accounts.account_paths(paths, ident).home
                                                                    if ident != accounts.MAIN else "in the bot folder"))
    if not ui.assume_yes and not ui.confirm("Remove %s?" % label, False):
        ui.write("Nothing was changed.")
        return 0
    if running:
        control.request(paths, "account-remove", timeout=60.0, account=ident)
    else:
        try:
            accounts.remove(paths, ident)
        except accounts.AccountError as exc:
            raise CliError(str(exc)) from None
    ui.ok("Removed %s" % label)
    return 0


def cmd_node(args: argparse.Namespace, paths: Paths, ui: UI) -> int:
    """`node`: one server as the main of others, or as a node of a main (see nodes.py)."""
    from . import nodes

    _require_home(paths)
    ui.assume_yes = ui.assume_yes or args.yes
    action = args.action

    if action == "join":
        if not args.target:
            raise CliError("Usage: %s node join CODE   (the code comes from the main: Overview > Nodes > Add a node, "
                           "or `%s node invite` there)" % (APP_NAME, APP_NAME))
        try:
            link = nodes.join(paths, args.target, args.name or "")
        except nodes.NodeError as exc:
            raise CliError("Could not join: %s." % exc) from None
        ui.ok("This server is now the node %s of %s" % (ui.style(link["name"] or link["id"], "bold"), link["url"]))
        try:
            running = control.status(paths) is not None
        except control.ControlError:
            running = False
        ui.note("It reports to the main within seconds." if running else
                "It reports to the main once the scheduler runs: %s start" % APP_NAME)
        ui.note("Add its accounts on the main's dashboard: Overview > Nodes.")
        return 0

    if action == "leave":
        if nodes.load_link(paths) is None and not nodes.link_path(paths).exists():
            raise CliError("This server is no node of any main.")
        if not ui.assume_yes and not ui.confirm("Stop reporting to the main? Its dashboard loses sight of this server.", False):
            ui.write("Nothing was changed.")
            return 0
        main = nodes.leave(paths)
        ui.ok("This server no longer reports to %s" % (main or "its main"))
        return 0

    if action == "invite":
        if args.cancel:
            reply = control.request(paths, "node-cancel-invites")
            ui.ok("Threw away %d join code%s" % (reply["cancelled"], "" if reply["cancelled"] == 1 else "s"))
            return 0
        reply = control.request(paths, "node-invite", name=args.name or "", url=args.url or "")
        ui.heading("Join code for a new node")
        ui.write("  Run this on the new server (a fresh Linux VPS is fine):")
        ui.blank()
        ui.write("  " + ui.style(reply["command"], "bold"))
        ui.blank()
        ui.note("Good once, until %s. The node reports to %s.\n"
                "On a server that has nijasc-tpm already: %s node join %s"
                % (time.strftime("%H:%M", time.localtime(reply["expires"])), reply["url"], APP_NAME, reply["code"]))
        return 0

    if action == "remove":
        if not args.target:
            raise CliError("Usage: %s node remove NAME" % APP_NAME)
        if not ui.assume_yes and not ui.confirm("Remove the node %s? It can no longer report here; its bots keep running." % args.target, False):
            ui.write("Nothing was changed.")
            return 0
        reply = control.request(paths, "node-remove", node=args.target)
        ui.ok("Removed the node %s" % reply["name"])
        ui.note("On that server, `%s node leave` forgets the main as well." % APP_NAME)
        return 0

    # status
    try:
        view = control.request(paths, "node-status")
    except control.NotRunning:
        link = nodes.load_link(paths)
        if args.json:
            print(json.dumps({"running": False, "main": link["url"] if link else ""}))
            return 0
        if link is not None:
            ui.write("This server is the node %s of %s (the scheduler is not running)." % (link.get("name") or link["id"], link["url"]))
        else:
            ui.write("The scheduler is not running.")
        return 0
    if args.json:
        print(json.dumps(view, indent=2))
        return 0
    agent = view.get("agent") or {}
    if agent.get("state", "off") != "off":
        ui.heading("This server is a node")
        ui.write("  Main:   %s" % agent["main"])
        ui.write("  Name:   %s" % (agent.get("name") or "?"))
        state = {"connected": ui.style("reporting", "green"), "connecting": "connecting…",
                 "error": ui.style("cannot reach the main", "yellow"),
                 "refused": ui.style("the main does not know this node any more", "red")}.get(agent["state"], agent["state"])
        ui.write("  State:  %s%s" % (state, " (%s)" % agent["error"] if agent.get("error") else ""))
        if agent.get("last_ok"):
            ui.write("  Last report: %s" % _clock(agent["last_ok"]))
        return 0
    if not view["nodes"] and not view["invites"]:
        ui.write("This server has no nodes and reports to no main.")
        ui.note("Make it the main of more servers: %s node invite   ·   join a main: %s node join CODE" % (APP_NAME, APP_NAME))
        if view.get("url_problem"):
            ui.note(view["url_problem"])
        return 0
    ui.heading("Nodes of this server")
    for node in view["nodes"]:
        state = ui.style("online", "green") if node["online"] else ui.style("not reporting", "yellow")
        accounts_here = ", ".join(row["label"] for row in node["instances"]) or "no accounts"
        ui.write("  %s  %s  %s  %s" % (ui.style(node["name"].ljust(16), "bold"), state, (node["host"] or "?").ljust(16), accounts_here))
    for invite in view["invites"]:
        ui.write("  %s  join code waiting until %s" % (ui.style((invite["name"] or "(any name)").ljust(16), "dim"),
                                                       time.strftime("%H:%M", time.localtime(invite["expires"]))))
    ui.blank()
    ui.note("Add one: %s node invite   ·   remove one: %s node remove NAME" % (APP_NAME, APP_NAME))
    return 0


def cmd_update(args: argparse.Namespace, paths: Paths, ui: UI) -> int:
    _require_home(paths)
    current, _ = settings_mod.load(paths.settings)
    if current["command"]:
        raise CliError("A custom start command is configured, so TPM is not managed by nijasc-tpm.")
    before = updater.newest_installed(paths.home)
    bar = DownloadBar(ui, "TPM")
    try:
        result = updater.ensure_binary(paths.home, paths.release_cache, force=True, progress=bar)
    except updater.UpdateError as exc:
        bar.done()
        raise CliError("Could not update TPM: %s" % exc) from None
    bar.done()
    if result.warning:
        ui.warn(result.warning)
    if result.updated:
        ui.ok("Downloaded TPM %s%s" % (result.version, " (was %s)" % before[0] if before else ""))
        _apply_hint(paths, ui)
    else:
        ui.ok("TPM %s is the newest version" % result.version)
    return 0


def cmd_test_webhook(args: argparse.Namespace, paths: Paths, ui: UI) -> int:
    from . import messages
    from .notifier import Target, build_payload
    from .webhook import DiscordWebhook, WebhookError, is_webhook_url

    _require_home(paths)
    current, _ = settings_mod.load(paths.settings)
    # every account may post to its own channel: the one named, else the first
    mine = _account_paths(args, paths) if getattr(args, "account", None) else accounts.account_paths(paths, accounts.all_ids(paths)[0])
    config = tpmconfig.read_or_empty(mine.tpm_config)
    url = current["webhook_url"] or next((h for h in tpmconfig.webhooks(config) if is_webhook_url(h)), "")
    if not url:
        raise CliError("No webhook is configured. Set one with: %s config set webhook_url <url>" % APP_NAME)
    names = [name for name in tpmconfig.igns(config) if len(name) <= 16]
    message = messages.test(messages.Context(platform.node(), names, ""))
    target = Target(url, current["webhook_username"], current["webhook_avatar_url"], "")
    try:
        DiscordWebhook(url).send(build_payload(message, target))
    except (WebhookError, ValueError) as exc:
        raise CliError(str(exc)) from None
    ui.ok("Sent a test message to %s" % fsutil.mask_webhook(url))
    if not current["notifications"]:
        ui.warn("Alerts are switched off (notifications = false).")
    return 0


def cmd_doctor(args: argparse.Namespace, paths: Paths, ui: UI) -> int:
    failures = 0

    def check(ok: Optional[bool], text: str, hint: str = "") -> None:
        nonlocal failures
        if ok is None:
            ui.warn(text)
        elif ok:
            ui.ok(text)
        else:
            failures += 1
            ui.fail(text)
        if hint and not ok:
            ui.note(hint)

    ui.heading("nijasc-tpm %s" % __version__)
    machine = platform.machine().lower()
    check(sys.version_info >= MIN_PYTHON, "Python %d.%d.%d" % sys.version_info[:3])
    check(platform.system() == "Linux" and machine in ("x86_64", "amd64"),
          "Platform: %s %s" % (platform.system(), machine), "TPM is only published for Linux x86_64.")
    libc = platform.libc_ver()[0]
    check(None if libc and libc != "glibc" else True, "C library: %s" % (libc or "unknown"))

    exists = is_home(paths.home)
    check(exists, "Bot folder: %s" % paths.home, "Run: %s setup" % APP_NAME)
    if not exists:
        ui.blank()
        return 1
    owner = fsutil.owner_of(paths.home)
    if owner is not None:
        check(None if owner[0] == 0 else True, "Runs as: %s" % fsutil.username_of(owner[0]),
              "Running the bot as root works but an unprivileged user is safer.")
    readable = os.access(str(paths.home), os.R_OK | os.X_OK)
    if not readable:
        check(False, "No permission to look inside the bot folder", "Run this with sudo.")
        ui.blank()
        return 1
    free = fsutil.free_space(paths.home)
    if free is not None:
        check(free > 700 * 1024 ** 2, "Free disk space: %s" % fsutil.format_bytes(free),
              "TPM alone needs about 320 MB while updating.")

    current, problems = settings_mod.load(paths.settings)
    check(not problems, "Settings: %s" % paths.settings, "; ".join(problems))
    known = accounts.all_ids(paths)
    config: Dict[str, Any] = {}
    for position, ident in enumerate(known):
        mine = accounts.account_paths(paths, ident)
        try:
            theirs = tpmconfig.read(mine.tpm_config)
            issues = tpmconfig.problems(theirs)
            check(not issues, "TPM config: account %s" % (tpmconfig.summary(theirs) or "(none)"), "; ".join(issues))
            rotating = tpmconfig.auto_rotate_accounts(theirs)
            if rotating and current.restart_every:
                check(None, "autoRotate is set for %s while planned restarts are on" % ", ".join(rotating),
                      "Every restart resets TPM's rotation timers. Consider: %s config set restart_every off" % APP_NAME)
        except tpmconfig.TPMConfigError as exc:
            theirs = {}
            check(False, "TPM config: %s" % exc, "Run: %s setup" % APP_NAME)
        if position == 0:
            config = theirs

    if current["command"]:
        check(None, "Custom start command: %s" % current["command"])
    else:
        local = updater.newest_installed(paths.home)
        check(local is not None, "TPM program: %s" % (local[0] if local else "not downloaded yet"),
              "It is downloaded when the scheduler starts, or now with: %s update" % APP_NAME)
    for ident in known:
        mine = accounts.account_paths(paths, ident)
        saved_login = any(name.endswith(".json") for name in _listdir(mine.auth_cache))
        whose = " of %s" % (", ".join(accounts.names_of(paths, ident)) or ident) if len(known) > 1 else ""
        check(None if not saved_login else True,
              "Microsoft login%s: %s" % (whose, "saved" if saved_login else "none saved yet (TPM will ask to sign in)"))

    from .webhook import is_webhook_url

    hook = current["webhook_url"] or next((h for h in tpmconfig.webhooks(config) if is_webhook_url(h)), "")
    if not current["notifications"]:
        check(None, "Discord alerts: switched off")
    else:
        check(None if not hook else True,
              "Discord alerts: %s" % (fsutil.mask_webhook(hook) if hook else "no webhook configured"))

    try:
        request = urllib.request.Request("https://api.github.com/", method="HEAD", headers={"User-Agent": USER_AGENT})
        with contextlib.suppress(urllib.error.HTTPError):
            urllib.request.urlopen(request, timeout=8).close()
        check(True, "GitHub is reachable (TPM updates)")
    except OSError as exc:
        check(None, "GitHub cannot be reached: %s" % getattr(exc, "reason", exc))

    backend = _backend()
    if backend == service.NONE:
        check(None, "Service: none installed (the bot will not start by itself after a reboot)",
              "Install one with: %s setup" % APP_NAME if service.systemd_running() else "")
    else:
        active, enabled = service.is_active(backend), service.is_enabled(backend)
        check(active == "active", "Service (%s): %s, %s" % (backend, active, enabled),
              "Start it with: %s start" % APP_NAME)
        if backend == service.USER:
            linger = service.linger_enabled(fsutil.username_of(os.getuid()))
            check(None if not linger else True,
                  "Keeps running after logout: %s" % ("yes" if linger else "no"),
                  "Run once: sudo loginctl enable-linger %s" % fsutil.username_of(os.getuid()))
    try:
        status = _status_or_none(paths)
        check(status is not None, "Scheduler: %s" % (status["state"] if status else "not running"))
        if status and current["web_enabled"]:
            web = status.get("web") or {}
            check(bool(web.get("listening")), "Dashboard: %s" % (
                "listening on %s:%s" % (web.get("bind"), web.get("port")) if web.get("listening") else web.get("error")))
            check(bool(web.get("password_set")), "Dashboard password: %s" % ("set" if web.get("password_set") else "missing"),
                  "Set one with: %s web password" % APP_NAME)
            tun = status.get("tunnel") or {}
            if tun.get("mode") != "off":
                check(tun.get("state") == "running", "Tunnel (%s): %s %s" % (tun.get("mode"), tun.get("state"), tun.get("url") or tun.get("error") or ""))
    except control.ControlError as exc:
        check(False, "Scheduler: %s" % exc)

    others = [found for found in service.find_tpm_processes(exclude_dir=paths.home)
              if not os.path.realpath(found[1]).startswith(os.path.realpath(str(accounts.folder(paths))) + os.sep)]
    check(None if others else True, "Other TPM copies running: %s" % (
        ", ".join("process %d" % pid for pid, _ in others) if others else "none"),
        "Two copies on the same account kick each other off.")
    legacy = service.legacy_install()
    if legacy:
        check(None, "The old TPM-Scheduler service is still installed",
              "Remove it with: sudo %s setup" % APP_NAME)
    ui.blank()
    if failures:
        ui.write(ui.style("  %d problem%s found." % (failures, "" if failures == 1 else "s"), "red", "bold"))
    else:
        ui.write(ui.style("  Everything important looks fine.", "green", "bold"))
    ui.blank()
    return 1 if failures else 0


def _listdir(path: Path) -> List[str]:
    try:
        return os.listdir(str(path))
    except OSError:
        return []


def _app_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def _print_changelog(ui: UI, changelog: List[Dict[str, Any]]) -> None:
    for release in changelog:
        ui.heading("%s%s" % (release["version"], "  %s" % ui.style(release["date"], "dim") if release["date"] else ""))
        for section in release["sections"]:
            ui.write("  %s" % ui.style(section["title"], "bold"))
            for item in section["items"]:
                ui.write("    %s %s" % (ui.sym("•", "-"), item))


def _install_ref(ref: str, ui: UI) -> int:
    """`self-update --ref`: install a branch or tag with the installer from that ref."""
    import re

    from . import selfupdate

    if not re.match(r"^[A-Za-z0-9._/-]{1,80}\Z", ref) or ".." in ref:
        raise CliError("Invalid branch or tag name.")
    url = "https://raw.githubusercontent.com/%s/%s/install.sh" % (REPO, ref)
    ui.info("Downloading the installer from %s" % url)
    try:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=30) as response:
            script = response.read(2_000_000)
    except OSError as exc:
        raise CliError("Could not download the installer: %s" % getattr(exc, "reason", exc)) from None
    if not script.startswith(b"#!"):
        raise CliError("The download does not look like the installer; nothing was changed.")
    # A folder of its own that nobody else can write to, and "download, whatever lies next to
    # you": the installer takes a program next to itself for the copy it was started from. In
    # /tmp itself anybody on the machine could lay one there, and this often runs as root.
    folder = tempfile.mkdtemp(prefix="nijasc-tpm-install-")
    name = os.path.join(folder, "install.sh")
    try:
        with open(name, "wb") as handle:
            handle.write(script)
        env = dict(os.environ, NIJASC_TPM_REF=ref, NIJASC_TPM_PREFIX=str(selfupdate.app_dir().parent),
                   NIJASC_TPM_PYTHON=sys.executable or "", NIJASC_TPM_FORCE_DOWNLOAD="1")
        code = subprocess.call(["bash", name, "--upgrade"], env=env)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return code


def cmd_self_update(args: argparse.Namespace, ui: UI) -> int:
    from . import selfupdate

    paths = Paths(resolve_home(args.home))
    # The dashboard asks for an update by leaving a request file (see selfupdate.py).
    requested = selfupdate.take_request(paths)
    mode = selfupdate.mode()

    def refuse(message: str) -> CliError:
        if requested:
            selfupdate.write_result(paths, ok=False, old=__version__, new="", error=message)
        return CliError(message)

    if not args.check:
        if mode == selfupdate.CHECKOUT:
            raise refuse(selfupdate.how_to(mode))
        if mode != selfupdate.DIRECT:
            raise refuse("No permission to update %s. Run: sudo %s self-update"
                         % (selfupdate.app_dir(), APP_NAME))
        if args.ref:
            return _install_ref(args.ref, ui)

    try:
        # Asked fresh every time: root never relies on a cache inside the bot folder.
        info = selfupdate.check(None, force=True)
    except selfupdate.UpdateError as exc:
        raise refuse("Could not look for a new version: %s" % exc) from None
    if not info.available:
        ui.ok("%s %s is the newest version" % (APP_NAME, __version__))
        return 0
    target = info.target
    assert target is not None
    changelog = info.changelog()
    if args.check:
        ui.info("%s %s is available (installed: %s)" % (APP_NAME, target.version, __version__))
        _print_changelog(ui, changelog)
        ui.blank()
        ui.note(selfupdate.how_to(mode) if mode in (selfupdate.CHECKOUT, selfupdate.MANUAL, selfupdate.HELPER)
                else "Install it with: %s self-update" % APP_NAME)
        return 0

    ui.info("Updating %s %s to %s" % (APP_NAME, __version__, target.version))
    app = selfupdate.app_dir()
    bar = DownloadBar(ui, "%s %s" % (APP_NAME, target.version))
    try:
        selfupdate.apply(target, progress=bar)
    except selfupdate.UpdateError as exc:
        bar.done()
        message = "The update failed, %s is still installed: %s" % (__version__, exc)
        selfupdate.write_result(paths, ok=False, old=__version__, new=target.version, error=str(exc))
        raise CliError(message) from None
    bar.done()
    # From here on the files of this running program have been replaced: only
    # code that is already loaded is used, and the rest is left to the new version.
    selfupdate.write_result(paths, ok=True, old=__version__, new=target.version)
    command = [sys.executable or "python3", "-I", str(app / "nijasc-tpm")]
    if args.home:
        command += ["--home", args.home]
    subprocess.call(command + ["post-update"], stdin=subprocess.DEVNULL)
    ui.ok("%s is now at version %s" % (APP_NAME, target.version))
    _print_changelog(ui, changelog)
    return 0


def cmd_post_update(args: argparse.Namespace, ui: UI) -> int:
    """Run by the installer right after an upgrade, with the new code: adapt the
    service files to this version and restart the scheduler if it was running."""
    paths = Paths(resolve_home(args.home))
    backend = _backend()
    if backend != service.NONE:
        try:
            if service.refresh_units(backend):
                ui.ok("Brought the systemd service up to date")
        except (service.ServiceError, OSError) as exc:
            ui.warn("Could not refresh the systemd service: %s" % exc)
        if service.is_active(backend) in ("active", "activating", "reloading"):
            ui.info("Restarting the scheduler so it runs the new version")
            service.restart(backend)
        return 0
    try:
        running = control.status(paths) is not None
    except control.ControlError:
        running = False
    if running:
        ui.info("Restarting the scheduler so it runs the new version")
        _drop_to_owner(paths)
        restart = argparse.Namespace(service=True, home=args.home)
        return cmd_restart(restart, paths, ui)
    return 0


def cmd_uninstall(args: argparse.Namespace, paths: Paths, ui: UI) -> int:
    ui.assume_yes = args.yes
    backend = _backend()
    app = _app_dir()
    home = paths.home
    have_home = is_home(home)
    installed = app.name == "app" and app.parent.name == APP_NAME
    ui.heading("Uninstall nijasc-tpm")
    plan = []
    if backend != service.NONE:
        plan.append("stop and remove the %s systemd service" % backend)
    elif have_home:
        plan.append("stop the scheduler if it is running")
    if installed:
        plan.append("remove the program (%s) and the `%s` command" % (app.parent, APP_NAME))
    if args.purge and have_home:
        plan.append("DELETE the bot folder %s (TPM config, saved logins, logs, statistics)" % home)
    elif have_home:
        plan.append("keep the bot folder %s" % home)
    for line in plan:
        ui.info(line)
    if backend == service.SYSTEM and os.geteuid() != 0:
        raise CliError("The system service needs root. Run: sudo %s uninstall" % APP_NAME)
    if not args.yes and not ui.confirm("Continue?", False if args.purge else True):
        ui.write("Nothing was changed.")
        return 0

    if backend != service.NONE:
        service.remove(backend)
        ui.ok("Removed the service")
    elif have_home:
        with contextlib.suppress(control.ControlError):
            control.request(paths, "stop")
            for _ in range(100):
                if control.status(paths) is None:
                    break
                time.sleep(0.2)

    if args.purge and have_home:
        resolved = Path(os.path.realpath(str(home)))
        forbidden = {Path("/"), Path("/root"), Path("/home"), Path("/var"), Path("/var/lib"), Path("/etc"),
                     Path("/usr"), Path("/opt"), Path(os.path.realpath(os.path.expanduser("~")))}
        if resolved in forbidden or len(resolved.parts) < 3 or not is_home(resolved):
            raise CliError("Refusing to delete %s: it does not look like a bot folder." % resolved)
        owner = fsutil.owner_of(resolved)
        if owner is not None and os.geteuid() == 0 and owner[0] != 0:
            # Delete as the owner, so nothing outside their reach can be touched via links.
            with fsutil.as_user(owner[0], owner[1]):
                for entry in os.listdir(str(resolved)):
                    target = resolved / entry
                    if target.is_dir() and not target.is_symlink():
                        shutil.rmtree(str(target), ignore_errors=True)
                    else:
                        with contextlib.suppress(OSError):
                            target.unlink()
            with contextlib.suppress(OSError):
                resolved.rmdir()
        else:
            shutil.rmtree(str(resolved), ignore_errors=True)
        ui.ok("Deleted %s" % resolved)
        if os.geteuid() == 0 and owner is not None and fsutil.username_of(owner[0]) == SERVICE_USER:
            service._run(["userdel", SERVICE_USER], 30)
            ui.ok("Removed the user '%s'" % SERVICE_USER)

    for pointer in (SYSTEM_POINTER, user_pointer()):
        with contextlib.suppress(OSError):
            pointer.unlink()
        with contextlib.suppress(OSError):
            pointer.parent.rmdir()

    if installed:
        launchers = [Path("/usr/local/bin") / APP_NAME, Path("/usr/bin") / APP_NAME,
                     Path(os.path.expanduser("~/.local/bin")) / APP_NAME]
        for launcher in launchers:
            try:
                if launcher.is_file() and str(app) in launcher.read_text(errors="replace"):
                    launcher.unlink()
            except OSError:
                pass
        shutil.rmtree(str(app.parent), ignore_errors=True)
        ui.ok("Removed the program")
    else:
        ui.info("This copy runs from %s and was left in place." % app)
    ui.blank()
    ui.write("nijasc-tpm is uninstalled.%s" % ("" if args.purge or not have_home else
                                                " Your bot folder is still at %s." % home))
    return 0


# ---------------------------------------------------------------------------


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    ui = UI(color=False if args.no_color else None)
    command = args.command
    if command in (None, "help") or args.want_help:
        if command is None and not args.want_help and not is_home(resolve_home(args.home)):
            ui.banner()
            ui.write("  Not set up yet. Start with:  %s" % ui.style("%s setup" % APP_NAME, "bold"))
            ui.blank()
            return 0
        print("%s %s - keeps TPM running around the clock, updated and reported on.\n" % (APP_NAME, __version__))
        print(EXAMPLES, end="")
        print("\noptions for every command:\n  --home DIR          bot folder (found automatically)\n"
              "  --no-color          plain output\n  --version           show the version")
        return 0
    if command == "version":
        print("%s %s (Python %d.%d, %s)" % (APP_NAME, __version__, sys.version_info[0], sys.version_info[1], _app_dir()))
        return 0
    if command == "attach":
        command = "console"
    os.umask(0o077)

    try:
        if command == "setup":
            return cmd_setup(args, ui)
        if command == "self-update":
            return cmd_self_update(args, ui)
        if command == "post-update":
            return cmd_post_update(args, ui)
        paths = Paths(resolve_home(args.home))
        if command not in _KEEP_ROOT:
            _drop_to_owner(paths)
        handlers: Dict[str, Callable[[argparse.Namespace, Paths, UI], int]] = {
            "run": cmd_run, "start": cmd_start, "stop": cmd_stop, "restart": cmd_restart,
            "status": cmd_status, "pause": cmd_pause, "resume": cmd_resume, "console": cmd_console,
            "send": cmd_send, "logs": cmd_logs, "config": cmd_config, "web": cmd_web,
            "account": cmd_account, "node": cmd_node, "update": cmd_update, "test-webhook": cmd_test_webhook, "doctor": cmd_doctor,
            "uninstall": cmd_uninstall,
        }
        return handlers[command](args, paths, ui)
    except CliError as exc:
        ui.error(str(exc))
        return exc.code
    except control.NotRunning:
        if not is_home(resolve_home(args.home)):
            ui.error("nijasc-tpm is not set up yet. Run: %s setup" % APP_NAME)
        else:
            ui.error("The scheduler is not running. Start it with: %s start" % APP_NAME)
        return 3
    except (control.ControlError, service.ServiceError, NoInput) as exc:
        ui.error(str(exc))
        return 1
    except PermissionError as exc:
        ui.error("Permission denied: %s. Try again with sudo." % (exc.filename or exc))
        return 1
    except KeyboardInterrupt:
        print()
        return 130
    except BrokenPipeError:
        return 0
    finally:
        ui.close()

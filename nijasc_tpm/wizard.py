"""`nijasc-tpm setup`: the guided setup, from nothing to a running bot.

The steps:
  1. check the machine, pick where the bot lives and who runs it
  2. the Minecraft account and TPM's own settings (config.json5)
  3. alerts and the restart schedule
  4. download TPM
  5. install and start the background service
  6. watch the first login (including the Microsoft sign-in code)

Running it again is safe: it keeps what is there and only asks what is missing.
"""

from __future__ import annotations

import contextlib
import json
import os
import platform
import grp
import pwd
import shutil
import signal
import stat as stat_mod
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, ContextManager, Dict, List, Optional, Tuple

from . import APP_NAME, accounts, control, fsutil, service, settings as settings_mod, tpmconfig, updater
from .durations import format_duration
from .paths import (SERVICE_USER, SYSTEM_HOME, SYSTEM_POINTER, Paths, resolve_home,
                    user_default_home, user_home_dir, user_pointer)
from .ui import UI, DownloadBar, NoInput, duration_clock
from .webhook import USER_AGENT, DiscordWebhook, WebhookError, validate_webhook_url

LOGIN_WAIT = 25 * 60
COFL_WAIT = 12.0            # how long to wait for Coflnet to say whether the bot is linked
COFL_LINK_WAIT = 10 * 60    # how long to wait for the owner to sign in on Coflnet's page


class SetupError(Exception):
    pass


class Options:
    def __init__(self) -> None:
        self.yes = False
        self.home: Optional[str] = None
        self.igns: List[str] = []
        self.discord_id: Optional[str] = None
        self.webhook: Optional[str] = None
        self.alerts_webhook: Optional[str] = None
        self.restart_every: Optional[str] = None
        self.import_config: Optional[str] = None
        self.run_as: Optional[str] = None
        self.service = True
        self.start = True
        self.download = True
        self.wait = True
        self.force = False
        # web dashboard
        self.web_first = False        # set up only the dashboard, finish in the browser
        self.dashboard = False        # enable the dashboard (terminal setup)
        self.tunnel: Optional[str] = None
        self.tunnel_hostname: Optional[str] = None
        self.tunnel_token: Optional[str] = None
        self.web_password: Optional[str] = None
        # several servers (nodes.py): join the main a code is from, as a node called this
        self.join: Optional[str] = None
        self.node_name: Optional[str] = None


def _test_mode() -> bool:
    return os.environ.get("NIJASC_TPM_TEST_MODE") == "1"


# -- small validators --------------------------------------------------------


def check_ign(value: str) -> str:
    value = value.strip()
    if not tpmconfig.IGN_RE.match(value):
        raise ValueError(
            "A Minecraft name is 3 to 16 letters, digits or underscores. Type just the name.")
    return value


def check_discord_id(value: str) -> str:
    value = value.strip().strip("<@!>")
    if not tpmconfig.DISCORD_ID_RE.match(value):
        raise ValueError("A Discord user ID is a number with 17 to 20 digits (not your username).")
    return value


lookup_minecraft_name = tpmconfig.lookup_minecraft_name


def _read_json_files(folder: Path, limit: int = 300) -> Dict[str, bytes]:
    """Small regular .json files directly inside ``folder`` (never follows links)."""
    found: Dict[str, bytes] = {}
    try:
        names = sorted(os.listdir(str(folder)))
    except OSError:
        return found
    for name in names[:limit]:
        if not name.endswith(".json"):
            continue
        try:
            fd = os.open(str(folder / name), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | os.O_NONBLOCK)
        except OSError:
            continue  # includes symbolic links
        try:
            info = os.fstat(fd)
            if stat_mod.S_ISREG(info.st_mode) and info.st_size <= 5_000_000:
                found[name] = os.read(fd, 5_000_001)
        except OSError:
            pass
        finally:
            os.close(fd)
    return found


def user_made_link(path: Path) -> Optional[Path]:
    """The first symbolic link on the way to ``path`` that lies in a folder which does not
    belong to root, or None. (Links root made, such as /var on some systems, are fine.)"""
    current = Path(path.anchor)
    for part in path.parts[1:]:
        candidate = current / part
        try:
            if candidate.is_symlink() and os.lstat(str(current)).st_uid != 0:
                return candidate
        except OSError:
            return None
        current = candidate
    return None


class Wizard:
    def __init__(self, options: Options, ui: UI):
        self.o = options
        self.ui = ui
        self.root = os.geteuid() == 0
        self.backend = service.NONE
        self.paths = Paths(Path("/nonexistent"))
        self.user = ""
        self.uid = os.getuid()
        self.gid = os.getgid()
        self.create_user = False
        self.legacy: Optional[Dict[str, str]] = None
        self.import_dir: Optional[Path] = None
        self.import_home: Optional[Path] = None
        self.tpm_config: Dict[str, Any] = {}
        self.legacy_settings: Dict[str, Any] = {}
        self.settings_values: Dict[str, Any] = {}
        self.web_enabled = False
        self.new_web_password: Optional[str] = None
        self.total = 7

    # ------------------------------------------------------------------

    def run(self) -> int:
        ui = self.ui
        try:
            return self._run()
        except NoInput as exc:
            ui.blank()
            ui.error("%s." % exc)
            ui.note("Run `nijasc-tpm setup` in a terminal, or pass the answers as options "
                    "(see `nijasc-tpm setup --help`).")
            return 2
        except KeyboardInterrupt:
            ui.blank()
            ui.write("Setup cancelled. Run `nijasc-tpm setup` again to continue; nothing is lost.")
            return 130
        except (SetupError, service.ServiceError) as exc:
            ui.blank()
            ui.fail(str(exc))
            return 1
        finally:
            ui.close()

    def _run(self) -> int:
        ui, o = self.ui, self.o
        ui.banner()
        ui.write("  This sets up TPM to run around the clock: download, account, alerts,")
        ui.write("  background service and the first sign-in. It takes about two minutes.")

        ui.step(1, self.total, "Checking this machine")
        self._plan()
        self._check_machine()
        self._show_plan()
        if not ui.confirm("Continue?", True):
            raise KeyboardInterrupt
        self._prepare_owner_and_home()
        self._handle_old_installs()

        if o.join:
            return self._run_join()

        web_first = o.web_first
        if not web_first and not o.yes and not o.igns and not self._already_configured():
            ui.blank()
            web_first = ui.choose("How would you like to do the rest?", [
                ("Here in the terminal", "answer a few questions now"),
                ("In the browser", "turn on the web dashboard and finish the setup there"),
            ], 0) == 1
        if web_first:
            return self._run_web_first()

        ui.step(2, self.total, "Minecraft account and TPM settings")
        self._configure_tpm()

        ui.step(3, self.total, "Alerts and restarts")
        self._configure_scheduler()

        ui.step(4, self.total, "Web dashboard")
        self.web_enabled = self._configure_web(required=False)

        ui.step(5, self.total, "Downloading TPM")
        self._download()

        ui.step(6, self.total, "Background service")
        started = self._install_service()

        ui.step(7, self.total, "First login")
        online: Optional[bool] = None
        if started and o.wait:
            online = self._watch_login()
            if online and not o.yes:
                self._link_coflnet()
        elif started:
            ui.info("Not waiting for the login (--no-wait). Check with: nijasc-tpm status")
        else:
            ui.info("TPM was not started, so there is nothing to watch yet.")

        self._finish(started, online)
        return 0 if online is not False else 1

    def _run_web_first(self) -> int:
        """Only the dashboard is set up here; everything else happens in the browser."""
        ui = self.ui
        self.total = 3
        ui.step(2, self.total, "Web dashboard")
        with self._as_owner():
            if not self.paths.settings.exists():
                values = settings_mod.Settings().to_dict()
                values.update(self.legacy_settings)
                settings_mod.save(self.paths.settings, values)
        self.web_enabled = self._configure_web(required=True)

        ui.step(3, self.total, "Background service")
        started = self._install_service()

        ui.blank()
        if started:
            self._show_dashboard_access("  The dashboard is ready. Finish the setup in your browser:")
            ui.blank()
            ui.note("There you add the Minecraft account, Discord details and the restart schedule.\n"
                    "TPM is downloaded and started from the dashboard, and the Microsoft sign-in code\n"
                    "appears there too.")
        else:
            ui.write(ui.style("  The dashboard is configured but nothing is running yet.", "yellow", "bold"))
            ui.note("Start it with: nijasc-tpm start   then look at: nijasc-tpm web")
            if self.new_web_password:
                from . import webcli

                webcli.show_password(ui, self.new_web_password)
        return 0

    def _run_join(self) -> int:
        """A node of another server (nodes.py): join the main, install the service, and leave
        everything else to the main's dashboard. With --ign, its first account is set up too."""
        from . import nodes

        ui, o = self.ui, self.o
        self.total = 4 if o.igns else 3
        ui.step(2, self.total, "Joining the main server")
        try:
            url, _ = nodes.read_code(o.join)
        except nodes.NodeError as exc:
            raise SetupError("--join: %s." % str(exc)) from None
        with self._as_owner():
            link = nodes.load_link(self.paths)
            if link is not None and link["url"] == url:
                ui.ok("This server is already the node %s of %s" % (link.get("name") or link["id"], url))
            else:
                try:
                    link = nodes.join(self.paths, o.join, o.node_name or "")
                except nodes.NodeError as exc:
                    raise SetupError("Could not join the main: %s." % exc) from None
                ui.ok("Joined %s as the node %s" % (url, ui.style(link.get("name") or link["id"], "bold")))
            if not self.paths.settings.exists():
                values = settings_mod.Settings().to_dict()
                values.update(self.legacy_settings)
                settings_mod.save(self.paths.settings, values)
        step = 3
        if o.igns:
            ui.step(step, self.total, "Minecraft account")
            self._configure_tpm()
            self._download()
            step += 1
        ui.step(step, self.total, "Background service")
        started = self._install_service()
        ui.blank()
        if started:
            ui.write(ui.style("  This server is now a node.", "green", "bold"))
            ui.note("Its accounts, consoles and sign-in codes are on the main's dashboard: Overview > Nodes.\n"
                    "%s" % ("Add its first Minecraft account there (Add account)." if not o.igns else
                            "The Microsoft sign-in code for its account appears there in a moment."))
            ui.note("Alerts go out through the main's Discord webhook unless this server has one of its own.")
        else:
            ui.write(ui.style("  Joined, but nothing is running yet.", "yellow", "bold"))
            ui.note("Start it with: nijasc-tpm start")
        return 0

    def _already_configured(self) -> bool:
        with self._as_owner():
            return bool(tpmconfig.igns(tpmconfig.read_or_empty(self.paths.tpm_config)))

    def _configure_web(self, required: bool) -> bool:
        """Turn the dashboard on (or off), set its password and choose how to reach it."""
        from . import webcli

        ui, o = self.ui, self.o
        with self._as_owner():
            current, _ = settings_mod.load(self.paths.settings)
        enabled = bool(current["web_enabled"])
        if not required:
            wanted = (o.dashboard or enabled) if o.yes else ui.confirm(
                "Turn on the web dashboard? (status, live console, account and settings; "
                "protected by a password)", True)
            if not wanted:
                if enabled:
                    with self._as_owner():
                        webcli.disable(self.paths)
                ui.info("No dashboard. Turn it on any time with: nijasc-tpm web enable")
                return False
        with self._as_owner():
            settings_mod.update(self.paths.settings, {"web_enabled": True})
            if o.web_password:
                try:
                    webcli.set_password(self.paths, ui, password=o.web_password)
                except ValueError as exc:
                    raise SetupError("--web-password: %s" % exc) from None
            elif not webcli.has_password(self.paths):
                self.new_web_password = webcli.set_password(self.paths, ui)
            try:
                mode = webcli.choose_tunnel(self.paths, ui, o.tunnel, hostname=o.tunnel_hostname,
                                            token=o.tunnel_token)
            except (webcli.WebSetupError, settings_mod.SettingError) as exc:
                ui.warn(str(exc))
                ui.note("Continuing without a tunnel. Try again later with: nijasc-tpm web tunnel")
                webcli.tunnel_off(self.paths)
                mode = "off"
        ui.ok("Dashboard: on%s" % {
            "off": " (reachable on this machine only)", "quick": ", with a quick link",
            "domain": ", on your own domain", "token": ", through your Cloudflare tunnel"}[mode])
        return True

    def _show_dashboard_access(self, headline: str) -> None:
        from . import webcli

        ui = self.ui
        with self._as_owner():
            current, _ = settings_mod.load(self.paths.settings)
        if current["tunnel"] != "off" and self._is_running():
            webcli.wait_for_tunnel(self.paths, ui)
        ui.write(ui.style(headline, "green", "bold"))
        ui.blank()
        with self._as_owner():
            webcli.print_access(self.paths, ui, password=self.new_web_password)

    def _as_owner(self) -> ContextManager[None]:
        return fsutil.as_user(self.uid, self.gid)

    # ------------------------------------------------------------------
    # step 1
    # ------------------------------------------------------------------

    def _plan(self) -> None:
        o = self.o
        existing = service.installed_backend()
        self.backend = existing if existing != service.NONE else service.choose_backend()

        if self.root:
            explicit = Path(os.path.abspath(os.path.expanduser(o.home))) if o.home else None
            env_or_saved = None if explicit else resolve_home(None)
            home = explicit or env_or_saved or SYSTEM_HOME
            owner = fsutil.owner_of(home) if home.exists() else None
            if o.run_as:
                name = o.run_as.strip()
            elif owner is not None:
                name = fsutil.username_of(owner[0])
            else:
                name = SERVICE_USER
            if not service._SAFE_NAME.match(name):
                raise SetupError("'%s' is not a usable user name" % name)
            try:
                entry = pwd.getpwnam(name)
                self.uid, self.gid = entry.pw_uid, entry.pw_gid
                if explicit is None and owner is None and name not in (SERVICE_USER, "root"):
                    home = Path(entry.pw_dir) / APP_NAME
            except KeyError:
                self.create_user = True
            self.user = name
            self.paths = Paths(home)
        else:
            if o.run_as and o.run_as != fsutil.username_of(os.getuid()):
                raise SetupError("--run-as needs root. Run the setup with sudo to use another user.")
            home = Path(os.path.abspath(os.path.expanduser(o.home))) if o.home else resolve_home(None)
            if home == SYSTEM_HOME and not os.access(str(home), os.W_OK):
                if home.exists():
                    raise SetupError(
                        "nijasc-tpm is installed system-wide in %s. Run this with sudo:  "
                        "sudo nijasc-tpm setup" % home)
                home = user_default_home()
            self.user = fsutil.username_of(os.getuid())
            self.paths = Paths(home)
        # Root setting the bot up for somebody else does not follow a link that somebody else
        # made: the folder below is handed over to that user, and a link in the user's own home
        # could point it at an empty folder of root's.
        if os.geteuid() == 0 and self.user != "root":
            planted = user_made_link(Path(os.path.abspath(str(self.paths.home))))
            if planted is not None:
                raise SetupError(
                    "%s is a link that was not made by root. The setup does not follow it as root: "
                    "name the folder it points to with --home, or remove the link." % planted)
        # Work with the real location (no symlink surprises) and refuse folders
        # that already hold something else: the bot folder is taken over completely.
        home = Path(os.path.realpath(str(self.paths.home)))
        self.paths = Paths(home)
        if any(ch.isspace() for ch in str(home)):
            raise SetupError("The bot folder cannot contain spaces: %s" % home)
        if home.exists():
            if not home.is_dir():
                raise SetupError("%s is not a folder." % home)
            from .paths import is_home

            try:
                foreign = (not is_home(home) and not (home / "config.json5").exists()
                           and any(home.iterdir()))
            except OSError:
                foreign = False
            if foreign or len(home.parts) < 3:
                raise SetupError(
                    "%s already contains other files. Choose an empty or new folder with --home."
                    % home)

    def _check_machine(self) -> None:
        ui, o = self.ui, self.o
        machine = platform.machine().lower()
        system = platform.system()
        version = "%d.%d" % sys.version_info[:2]
        if system != "Linux" or machine not in ("x86_64", "amd64"):
            message = ("TPM is only published for 64-bit Intel/AMD Linux (x86_64); this machine is "
                       "%s %s." % (system, machine))
            if not o.force:
                raise SetupError(message + " Use --force to set up anyway.")
            ui.warn(message)
        else:
            ui.ok("Linux %s, Python %s" % (machine, version))

        libc = platform.libc_ver()[0]
        if libc and libc != "glibc":
            ui.warn("This system does not use glibc (%s). TPM's program may not start here." % libc)

        if _test_mode():
            pass
        else:
            try:
                request = urllib.request.Request("https://api.github.com/", method="HEAD",
                                                 headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(request, timeout=8):
                    pass
                ui.ok("GitHub is reachable")
            except urllib.error.HTTPError:
                ui.ok("GitHub is reachable")
            except OSError as exc:
                ui.warn("GitHub cannot be reached right now (%s). TPM is downloaded from there."
                        % getattr(exc, "reason", exc))

        free = fsutil.free_space(self.paths.home)
        if free is not None:
            if free < 1024 ** 3:
                ui.warn("Only %s of disk space is free; TPM needs about 400 MB plus logs."
                        % fsutil.format_bytes(free))
            else:
                ui.ok("%s of disk space free" % fsutil.format_bytes(free))

    def _show_plan(self) -> None:
        ui = self.ui
        if self.root and self.create_user:
            who = "%s (a new user without login or admin rights)" % self.user
        elif self.root and self.uid == 0:
            who = "root (works, but an unprivileged user is safer: --run-as nijasc-tpm)"
        else:
            who = self.user
        how = {
            service.SYSTEM: "systemd service, starts at boot, sandboxed",
            service.USER: "systemd user service, starts at boot",
            service.NONE: "background process (no systemd here, so no automatic start at boot)",
        }[self.backend]
        if not self.o.service:
            how = "not installed (you chose --no-service)"
        ui.blank()
        ui.rows([("Bot folder", str(self.paths.home)), ("Runs as", who), ("Background", how)])
        ui.blank()

    def _prepare_owner_and_home(self) -> None:
        home = self.paths.home
        if self.root:
            if self.create_user:
                self._create_user(self.user, home)
                entry = pwd.getpwnam(self.user)
                self.uid, self.gid = entry.pw_uid, entry.pw_gid
                self.ui.ok("Created the user '%s'" % self.user)
            if not home.exists():
                try:
                    with self._as_owner():
                        home.mkdir(parents=True, mode=0o750)
                except PermissionError:
                    # The parent (e.g. /var/lib) belongs to root: create it there and hand it over.
                    home.mkdir(parents=True, mode=0o750)
                    os.chown(str(home), self.uid, self.gid)
            owner = fsutil.owner_of(home)
            if owner is None or owner[0] != self.uid:
                if owner is not None and self.uid != 0 and owner[0] == 0 and not any(home.iterdir()):
                    os.chown(str(home), self.uid, self.gid)
                elif self.o.run_as:
                    raise SetupError(
                        "%s belongs to %s, not to %s. Pick another folder with --home or another "
                        "user with --run-as." % (home, fsutil.username_of(owner[0]) if owner else "?",
                                                 self.user))
            with contextlib.suppress(OSError):
                os.chmod(str(home), 0o750)
            self._save_pointer(SYSTEM_POINTER, SYSTEM_HOME, public=True)
        else:
            home.mkdir(parents=True, exist_ok=True)
            with contextlib.suppress(OSError):
                os.chmod(str(home), 0o700)
            if os.environ.get("NIJASC_TPM_HOME") is None or self.o.home:
                self._save_pointer(user_pointer(), user_default_home(), public=False)
        with self._as_owner():
            self.paths.ensure()
            if not os.access(str(home), os.W_OK):
                raise SetupError("%s is not writable for %s" % (home, self.user))

    def _save_pointer(self, pointer: Path, default: Path, *, public: bool) -> None:
        """Remember a non-default bot folder so later commands find it."""
        home = self.paths.home
        try:
            if home == default:
                with contextlib.suppress(FileNotFoundError):
                    pointer.unlink()
                return
            pointer.parent.mkdir(parents=True, exist_ok=True)
            fsutil.atomic_write(pointer, str(home) + "\n", 0o644 if public else 0o600)
        except OSError as exc:
            self.ui.warn("Could not remember the bot folder (%s). Use --home %s with other commands."
                         % (exc.strerror or exc, home))

    def _create_user(self, name: str, home: Path) -> None:
        shell = next((s for s in ("/usr/sbin/nologin", "/sbin/nologin", "/bin/false")
                      if os.path.exists(s)), "/bin/false")
        if shutil.which("useradd"):
            command = ["useradd", "--system", "--user-group", "--home-dir", str(home),
                       "--no-create-home", "--shell", shell,
                       "--comment", "nijasc-tpm bot", name]
            code, out = service._run(command, 60)
        elif shutil.which("adduser"):  # BusyBox
            service._run(["addgroup", "-S", name], 60)
            code, out = service._run(
                ["adduser", "-S", "-D", "-H", "-h", str(home), "-s", shell, "-G", name, name], 60)
        else:
            raise SetupError("Cannot create the user '%s': neither useradd nor adduser exists. "
                             "Create it yourself or use --run-as with an existing user." % name)
        if code != 0:
            raise SetupError("Could not create the user '%s': %s" % (name, out))
        try:
            grp.getgrgid(pwd.getpwnam(name).pw_gid)
        except KeyError:
            raise SetupError("The user '%s' was not created correctly." % name) from None

    def _handle_old_installs(self) -> None:
        ui = self.ui
        legacy = service.legacy_install() if self.root else None
        if legacy is not None:
            ui.blank()
            ui.warn("Found the old TPM-Scheduler service%s."
                    % (" in %s" % legacy["workdir"] if legacy["workdir"] else ""))
            if ui.confirm("Bring its settings over and remove the old service?", True):
                self.legacy = legacy
                if legacy["workdir"]:
                    self.import_dir = Path(legacy["workdir"])
                if legacy.get("user_home"):
                    self.import_home = Path(legacy["user_home"])
                with contextlib.suppress(OSError, ValueError):
                    raw = json.loads((Path(legacy["workdir"]) / "config.json").read_text("utf-8"))
                    if isinstance(raw, dict):
                        self.legacy_settings = settings_mod.from_legacy(raw)
                for line in service.remove_legacy():
                    ui.ok(line[0].upper() + line[1:])
            else:
                ui.warn("Two schedulers will fight over the same account. "
                        "Remove the old one soon: sudo systemctl disable --now tpm-scheduler")

        others = service.find_tpm_processes(exclude_dir=self.paths.home)
        if others:
            ui.blank()
            ui.warn("TPM is already running outside of nijasc-tpm:")
            for pid, exe in others[:8]:
                ui.note("process %d   %s" % (pid, exe))
            ui.note("Two copies logged into the same account kick each other off.")
            if ui.confirm("Stop %s now?" % ("it" if len(others) == 1 else "them"),
                          self.legacy is not None):
                for pid, _exe in others:
                    with contextlib.suppress(ProcessLookupError, PermissionError):
                        os.kill(pid, signal.SIGTERM)
                time.sleep(2)
                for pid, _exe in service.find_tpm_processes(exclude_dir=self.paths.home):
                    with contextlib.suppress(ProcessLookupError, PermissionError):
                        os.kill(pid, signal.SIGKILL)
                ui.ok("Stopped")
            else:
                ui.warn("Left running. Stop it yourself before the bot logs in.")

    # ------------------------------------------------------------------
    # step 2
    # ------------------------------------------------------------------

    def _load_importable(self, path: Path) -> Optional[Dict[str, Any]]:
        try:
            data = tpmconfig.read(path)
        except tpmconfig.TPMConfigError:
            return None
        return data if tpmconfig.igns(data) else None

    def _find_importable(self) -> Optional[Tuple[Path, Dict[str, Any]]]:
        o = self.o
        if o.import_config:
            path = Path(os.path.abspath(os.path.expanduser(o.import_config)))
            if path.is_dir():
                path = path / "config.json5"
            try:
                data = tpmconfig.read(path)
            except tpmconfig.TPMConfigError as exc:
                raise SetupError("Cannot import %s: %s" % (path, exc)) from None
            return path, data
        candidates: List[Path] = []
        if self.import_dir is not None:
            candidates.append(self.import_dir / "config.json5")
        with contextlib.suppress(OSError):
            cwd = Path.cwd()
            if cwd != self.paths.home:
                candidates.append(cwd / "config.json5")
        for candidate in candidates:
            data = self._load_importable(candidate)
            if data is not None:
                return candidate, data
        return None

    def _ask_accounts(self) -> List[str]:
        ui = self.ui
        names: List[str] = []
        ui.note("The name of the Minecraft account the bot plays on. Capital letters matter.")
        while True:
            label = "Minecraft name" if not names else "Next Minecraft name"
            name = ui.ask(label, validate=check_ign)
            name = self._verify_name(name)
            if name and name not in names:
                names.append(name)
            if not names:
                continue
            if not ui.confirm("Add another account?", False):
                return names

    def _verify_name(self, name: str) -> str:
        """Check the name with Mojang and fix its capitalisation. '' = try again."""
        ui = self.ui
        if _test_mode():
            return name
        try:
            exact = lookup_minecraft_name(name)
        except OSError:
            return name  # cannot check right now; trust the user
        if exact is None:
            ui.warn("There is no Minecraft account called '%s'." % name)
            return name if ui.confirm("Use it anyway?", False) else ""
        if exact != name:
            ui.ok("Found it: %s (fixed the capitalisation)" % exact)
        else:
            ui.ok("Found the Minecraft account %s" % exact)
        return exact

    def _check_webhook_live(self, value: str) -> str:
        url = validate_webhook_url(value)
        if _test_mode():
            return url
        try:
            info = DiscordWebhook(url, timeout=8).info()
        except WebhookError as exc:
            if not exc.retryable:
                raise ValueError("%s Copy the webhook URL again from Discord." % exc) from None
            self.ui.warn("Could not check the webhook right now (%s); keeping it." % exc)
            return url
        name = info.get("name")
        self.ui.ok("Webhook%s is reachable" % (" '%s'" % name if isinstance(name, str) and name else ""))
        return url

    def _configure_tpm(self) -> None:
        ui, o = self.ui, self.o
        path = self.paths.tpm_config
        current: Dict[str, Any] = {}
        with self._as_owner():
            exists = path.exists()
            if exists:
                try:
                    current = tpmconfig.read(path)
                except tpmconfig.TPMConfigError as exc:
                    ui.warn(str(exc))
                    if not ui.confirm("Replace it with a fresh config? (the damaged file is kept as "
                                      "config.json5.broken)", True):
                        raise SetupError("Fix %s first, then run the setup again." % path) from None
                    os.replace(str(path), str(path) + ".broken")
        changes: Dict[str, Any] = {}

        if not tpmconfig.igns(current) and not o.igns:
            found = self._find_importable()
            if found is not None:
                source, data = found
                who = tpmconfig.summary(data) or "no account set"
                if o.import_config or ui.confirm(
                        "Found TPM settings in %s (account: %s). Use them?" % (source, who), True):
                    changes = dict(data)
                    current = dict(data)
                    self.import_dir = source.parent
                    if self.import_home is None:
                        self.import_home = user_home_dir()
                    ui.ok("Imported %s" % source)

        if o.igns:
            changes["igns"] = [check_ign(name) for name in o.igns]
        elif not tpmconfig.igns(current):
            changes["igns"] = self._ask_accounts()
        else:
            ui.ok("Account: %s" % tpmconfig.summary(current))
            if not o.yes and exists and not changes and ui.confirm("Change the account?", False):
                changes["igns"] = self._ask_accounts()
        # Every account is a bot of its own. The first one lives in the bot folder; each
        # further name gets a folder in accounts/ with the same TPM settings (see below).
        further: List[str] = []
        if "igns" in changes and len(changes["igns"]) > 1 and all(len(name) <= 16 for name in changes["igns"]):
            further = changes["igns"][1:]
            changes["igns"] = changes["igns"][:1]
        merged = dict(current)
        merged.update(changes)

        if o.discord_id is not None:
            changes["discordID"] = check_discord_id(o.discord_id) if o.discord_id else ""
        elif not tpmconfig.discord_id(merged):
            answer = ui.ask(
                "Your Discord user ID", optional=True, validate=check_discord_id,
                hint="Used by TPM and to mention you when something needs attention.\n"
                     "Get it in TPM's Discord server with /get_discord_id, or right-click your "
                     "name in Discord (Developer Mode) and choose Copy User ID.")
            if answer:
                changes["discordID"] = answer
        else:
            ui.ok("Discord user ID: %s" % tpmconfig.discord_id(merged))

        if o.webhook is not None:
            changes["webhook"] = validate_webhook_url(o.webhook) if o.webhook else ""
        elif not tpmconfig.webhooks(merged):
            answer = ui.ask(
                "Discord webhook URL for TPM", optional=True, validate=self._check_webhook_live,
                hint="Where TPM posts what it buys and sells. In Discord: channel settings > "
                     "Integrations > Webhooks > New Webhook > Copy Webhook URL.")
            if answer:
                changes["webhook"] = answer
        else:
            ui.ok("TPM webhook: %s" % fsutil.mask_webhook(tpmconfig.webhooks(merged)[0]))

        merged.update(changes)
        self.tpm_config = merged
        with self._as_owner():
            if changes or not path.exists():
                tpmconfig.update(path, changes)
            for name in further:
                if accounts.find(self.paths, name) is None:
                    ident = accounts.create(self.paths, name, merged)
                    ui.ok("%s gets a bot of its own (%s)" % (name, accounts.account_paths(self.paths, ident).home))
        for problem in tpmconfig.problems(merged):
            ui.warn(problem[0].upper() + problem[1:])
        rotating = tpmconfig.auto_rotate_accounts(merged)
        if rotating:
            ui.warn("autoRotate is set for %s. Planned restarts reset its timers, so consider "
                    "turning planned restarts off in the next step." % ", ".join(rotating))
        ui.ok("Saved %s" % path)
        ui.note("Everything else about flipping (delays, relisting, skip, …) is in this file too.\n"
                "Change it any time with: nijasc-tpm config tpm")
        self._import_saved_state()

    def _import_saved_state(self) -> None:
        """Carry over TPM's saved data and the Microsoft login from an earlier setup."""
        ui = self.ui
        if self.import_dir is not None and self.import_dir != self.paths.home:
            files = _read_json_files(self.import_dir / "SavedData")
            if files:
                self._write_files(self.paths.saved_data, files, overwrite=False)
                ui.ok("Copied TPM's saved data (%d file%s)" % (len(files), "" if len(files) == 1 else "s"))

        with self._as_owner():
            have_login = bool(_read_json_files(self.paths.auth_cache))
        if have_login:
            return
        sources: List[Path] = []
        if self.import_home is not None:
            sources.append(self.import_home / ".minecraft" / "nmp-cache")
        sources.append(user_home_dir() / ".minecraft" / "nmp-cache")
        for source in sources:
            if source == self.paths.auth_cache:
                continue
            files = _read_json_files(source)
            if not files:
                continue
            if ui.confirm("Found a saved Microsoft login in %s. Reuse it, so you may not have to "
                          "sign in again?" % source, True):
                self._write_files(self.paths.auth_cache, files, overwrite=False)
                ui.ok("Copied the saved login")
            return

    def _write_files(self, folder: Path, files: Dict[str, bytes], *, overwrite: bool) -> None:
        with self._as_owner():
            folder.mkdir(parents=True, exist_ok=True)
            with contextlib.suppress(OSError):
                os.chmod(str(folder), 0o700)
            for name, data in files.items():
                if "/" in name or name.startswith("."):
                    continue
                target = folder / name
                if target.exists() and not overwrite:
                    continue
                fsutil.atomic_write(target, data, 0o600)

    # ------------------------------------------------------------------
    # step 3
    # ------------------------------------------------------------------

    def _configure_scheduler(self) -> None:
        ui, o = self.ui, self.o
        with self._as_owner():
            first_time = not self.paths.settings.exists()
            current, problems = settings_mod.load(self.paths.settings)
        for problem in problems:
            ui.warn(problem)
        values = current.to_dict()
        if first_time:
            values.update(self.legacy_settings)

        def check_cycle(text: str) -> str:
            try:
                return settings_mod.normalize("restart_every", text)
            except settings_mod.SettingError as exc:
                raise ValueError(str(exc).split(": ", 1)[-1]) from None

        if o.restart_every is not None:
            values["restart_every"] = check_cycle(o.restart_every)
        else:
            values["restart_every"] = ui.ask(
                "Restart TPM every", default=str(values["restart_every"]), validate=check_cycle,
                hint="A planned restart keeps TPM fresh. Crashes, kicks, freezes and a bot that cannot "
                     "flip are handled separately, right when they happen.\nExamples: 6h, 12h, 1h, or off.")

        tpm_hooks = tpmconfig.webhooks(self.tpm_config)
        if o.alerts_webhook is not None:
            if o.alerts_webhook.strip().lower() in ("off", "none", "no"):
                values["notifications"] = False
            else:
                values["webhook_url"] = settings_mod.normalize("webhook_url", o.alerts_webhook)
                values["notifications"] = True
        elif o.yes:
            pass
        elif tpm_hooks:
            default = 2 if not values["notifications"] else (1 if values["webhook_url"] else 0)
            choice = ui.choose(
                "Where should alerts go? (crashes, kicks, sign-in codes, restarts)",
                [("The same Discord channel as TPM", "simplest"),
                 ("A different Discord webhook", "keeps alerts apart from flips"),
                 ("Nowhere", "no alerts")], default)
            if choice == 0:
                values["webhook_url"] = ""
                values["notifications"] = True
            elif choice == 1:
                values["webhook_url"] = ui.ask(
                    "Webhook URL for alerts", default=values["webhook_url"] or None,
                    validate=self._check_webhook_live)
                values["notifications"] = True
            else:
                values["notifications"] = False
        else:
            answer = ui.ask(
                "Discord webhook URL for alerts", optional=True,
                default=values["webhook_url"] or None, validate=self._check_webhook_live,
                hint="Crashes, kicks, sign-in codes and restarts are posted here.")
            values["webhook_url"] = answer or ""
            values["notifications"] = True

        has_target = values["notifications"] and (values["webhook_url"] or tpm_hooks)
        if has_target and tpmconfig.discord_id(self.tpm_config) and not o.yes:
            values["ping_on_alert"] = ui.confirm(
                "Mention you on Discord when something needs you (sign-in, ban, repeated crashes)?",
                bool(values["ping_on_alert"]))

        with self._as_owner():
            settings_mod.save(self.paths.settings, values)
        self.settings_values = values
        ui.ok("Saved %s" % self.paths.settings)
        if not has_target:
            ui.note("No alerts for now. Add them later with: nijasc-tpm config set webhook_url <url>")

    # ------------------------------------------------------------------
    # step 4
    # ------------------------------------------------------------------

    def _download(self) -> None:
        ui = self.ui
        if self.settings_values.get("command"):
            ui.info("A custom start command is configured; skipping the TPM download.")
            return
        if not self.o.download:
            ui.info("Skipped (--no-download). The service downloads TPM when it starts.")
            return
        bar = DownloadBar(ui, "TPM")
        try:
            with self._as_owner():
                result = updater.ensure_binary(
                    self.paths.home, self.paths.release_cache, auto_update=True, progress=bar)
        except updater.UpdateError as exc:
            bar.done()
            ui.warn("Could not download TPM: %s" % exc)
            ui.note("The service keeps trying on its own, so the setup continues.")
            return
        bar.done()
        if result.warning:
            ui.warn(result.warning[0].upper() + result.warning[1:])
        if result.updated:
            ui.ok("Downloaded and verified TPM %s" % result.version)
        else:
            ui.ok("TPM %s is already here" % result.version)

    # ------------------------------------------------------------------
    # step 5
    # ------------------------------------------------------------------

    def _install_service(self) -> bool:
        ui, o = self.ui, self.o
        paths = self.paths
        if not o.service:
            ui.info("No background service installed. Start the bot yourself with: nijasc-tpm run")
            return False

        running = self._is_running()
        if self.backend in (service.SYSTEM, service.USER):
            group = ""
            if self.backend == service.SYSTEM:
                try:
                    group = grp.getgrgid(self.gid).gr_name
                except KeyError:
                    raise SetupError("The group of '%s' could not be found." % self.user) from None
            unit = service.render_unit(
                self.backend, home=paths.home, command=service.launch_command(),
                user=self.user, group=group, systemd=service.systemd_version())
            path = service.write_unit(self.backend, unit)
            service.enable(self.backend)
            ui.ok("Installed %s (starts at boot)" % path)
            if self.backend == service.SYSTEM:
                # Lets the dashboard's "Update" button work although the bot's user
                # cannot write to the program folder.
                try:
                    service.install_update_helper(home=paths.home, command=service.launch_command())
                except service.ServiceError as exc:
                    ui.warn("The update helper could not be installed: %s" % exc)
                    ui.note("Updates then need: sudo nijasc-tpm self-update")
            if self.backend == service.USER:
                if service.enable_linger(self.user):
                    ui.ok("The service keeps running after you log out")
                else:
                    ui.warn("The service will stop when you log out. To fix that, run once:")
                    ui.note("sudo loginctl enable-linger %s" % self.user)
            if not o.start:
                ui.info("Not started (--no-start). Start it with: nijasc-tpm start")
                return False
            if running:
                service.restart(self.backend)
            else:
                service.start(self.backend)
        else:
            if not o.start:
                ui.info("Not started (--no-start). Start it with: nijasc-tpm start")
                return False
            if running:
                with contextlib.suppress(control.ControlError):
                    control.request(paths, "stop")
                for _ in range(100):
                    if not self._is_running():
                        break
                    time.sleep(0.2)
            service.start_background(paths, self.uid if self.root else None,
                                     self.gid if self.root else None)
            ui.warn("There is no systemd here, so the bot will not start by itself after a reboot.")
            ui.note("Start it again with: nijasc-tpm start   (or add that to your crontab as @reboot)")

        if not service.wait_until_running(paths, 30):
            hint = ("journalctl -u nijasc-tpm -n 30" if self.backend == service.SYSTEM
                    else "journalctl --user -u nijasc-tpm -n 30" if self.backend == service.USER
                    else "cat %s" % paths.background_log)
            raise SetupError("The scheduler did not come up. See what happened with: %s" % hint)
        ui.ok("The scheduler is running")
        return True

    def _is_running(self) -> bool:
        try:
            return control.status(self.paths) is not None
        except control.ControlError:
            return False

    # ------------------------------------------------------------------
    # step 6
    # ------------------------------------------------------------------

    def _watch_login(self) -> Optional[bool]:
        """Follow the first start. True = online, False = failed, None = stopped watching."""
        from . import supervisor as sup

        ui = self.ui
        deadline = time.monotonic() + LOGIN_WAIT
        shown_code = ""
        seen_failures = 0
        frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏" if ui.unicode else "|/-\\"
        tick = 0
        ui.note("Watching TPM start. Press Ctrl-C to stop watching; the bot keeps running.")
        try:
            while time.monotonic() < deadline:
                try:
                    status = control.status(self.paths)
                except control.ControlError as exc:
                    ui.fail(str(exc))
                    return False
                if status is None:
                    ui.fail("The scheduler stopped. See: nijasc-tpm logs --scheduler")
                    return False
                state = status.get("state")
                if state == sup.ONLINE:
                    names = ", ".join(status.get("logged_in") or []) or "TPM"
                    ui.ok("%s is logged in and flipping" % names)
                    return True
                if state == sup.HALTED:
                    ui.fail(str(status.get("halted_reason") or "TPM needs attention"))
                    return False
                login = status.get("login")
                if state == sup.LOGIN and isinstance(login, dict) and login.get("code") != shown_code:
                    shown_code = str(login.get("code"))
                    ui.blank()
                    ui.box("Sign in with Microsoft", [
                        "1. Open   %s" % login.get("url"),
                        "2. Enter  %s" % shown_code,
                        "3. Sign in with the Microsoft account that owns the Minecraft account",
                        "",
                        "You can do this on any device, e.g. your phone.",
                    ])
                    ui.blank()
                failures = int(status.get("failures") or 0)
                if failures > seen_failures:
                    seen_failures = failures
                    ui.warn("TPM stopped unexpectedly; the scheduler is starting it again.")
                    for line in self._console_tail(6):
                        ui.note(line)
                    if failures >= 3:
                        ui.fail("TPM failed %d times in a row." % failures)
                        return False
                if state == sup.LOGIN and isinstance(login, dict):
                    left = float(login.get("expires_at") or 0) - time.time()
                    text = "Waiting for you to sign in (code valid for %s)" % duration_clock(left)
                elif state == sup.UPDATING:
                    text = "Downloading TPM"
                elif state == sup.WAITING:
                    text = "Waiting to start TPM again"
                else:
                    text = "TPM is starting and logging in to Hypixel"
                tick += 1
                ui.status_line("  %s %s…" % (ui.style(frames[tick % len(frames)], "cyan"), text))
                time.sleep(0.4)
        except KeyboardInterrupt:
            ui.clear_status()
            ui.info("Stopped watching. TPM keeps running in the background.")
            return None
        ui.clear_status()
        ui.warn("TPM has not logged in yet. It keeps trying in the background.")
        return None

    def _cofl(self) -> Dict[str, Any]:
        try:
            status = control.status(self.paths)
        except control.ControlError:
            return {}
        cofl = (status or {}).get("cofl")
        return cofl if isinstance(cofl, dict) else {}

    def _link_coflnet(self) -> None:
        """After the first login: show Coflnet's sign-in link if the bot is not linked yet."""
        from . import detectors

        ui = self.ui
        frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏" if ui.unicode else "|/-\\"
        tick = 0

        def links(cofl: Dict[str, Any]) -> List[str]:
            found = []
            for entry in cofl.get("logins") or []:
                url = entry.get("url") if isinstance(entry, dict) else None
                if isinstance(url, str) and url.startswith(detectors.COFL_LOGIN_PREFIX):
                    found.append(url)
            return found

        def wait(seconds: float, text: str, done: Any) -> Dict[str, Any]:
            nonlocal tick
            deadline = time.monotonic() + seconds
            cofl = self._cofl()
            while time.monotonic() < deadline and not done(cofl):
                tick += 1
                ui.status_line("  %s %s…" % (ui.style(frames[tick % len(frames)], "cyan"), text))
                time.sleep(0.4)
                cofl = self._cofl()
            ui.clear_status()
            return cofl

        try:
            cofl = wait(1.5 if _test_mode() else COFL_WAIT, "Asking Coflnet about this account",
                        lambda c: c.get("linked") is True or links(c))
            if cofl.get("linked") is True:
                ui.ok("Coflnet is linked%s" % (" (%s)" % cofl["tier"] if cofl.get("tier") else ""))
                return
            found = links(cofl)
            if not found:
                ui.note("Coflnet has not said yet whether this bot is linked to your account.")
                ui.note("`nijasc-tpm status` and the dashboard show a sign-in link if it is not.")
                return
            ui.blank()
            ui.box("Link Coflnet (optional)", [
                "TPM gets its flips from Coflnet. Open this link and sign in with the",
                "Coflnet account that has your plan; the bot is then linked to it:", "", found[-1], "",
                "Without it TPM uses the free flip finder. Ctrl-C skips this for now."])
            ui.blank()
            cofl = wait(3.0 if _test_mode() else COFL_LINK_WAIT, "Waiting for you to sign in on Coflnet",
                        lambda c: c.get("linked") is True)
            if cofl.get("linked") is True:
                ui.ok("Coflnet is linked%s" % (" (%s)" % cofl["tier"] if cofl.get("tier") else ""))
            else:
                ui.info("Not linked yet. The link stays on the dashboard and in `nijasc-tpm status`.")
        except KeyboardInterrupt:
            ui.clear_status()
            ui.info("Skipped. The link stays on the dashboard and in `nijasc-tpm status`.")

    def _console_tail(self, count: int) -> List[str]:
        try:
            with self._as_owner():
                with open(str(self.paths.console_log), "r", encoding="utf-8", errors="replace") as handle:
                    lines = handle.readlines()[-count:]
        except OSError:
            return []
        return [line.rstrip("\n").split(" | ", 1)[-1][:160] for line in lines]

    # ------------------------------------------------------------------

    def _finish(self, started: bool, online: Optional[bool]) -> None:
        ui = self.ui
        ui.blank()
        if online:
            ui.write(ui.style("  All done. TPM is running and will keep running.", "green", "bold"))
        elif online is False:
            ui.write(ui.style("  Setup is complete, but TPM is not online yet.", "yellow", "bold"))
            ui.note("See what it says with: nijasc-tpm console    or: nijasc-tpm logs")
        elif started:
            ui.write(ui.style("  Setup is complete. TPM is starting in the background.", "green", "bold"))
        else:
            ui.write(ui.style("  Setup is complete.", "green", "bold"))
        ui.blank()
        sudo = "sudo " if self.root and os.environ.get("SUDO_USER") else ""
        ui.rows([
            ("%snijasc-tpm status" % sudo, "what the bot is doing right now"),
            ("%snijasc-tpm console" % sudo, "TPM's live console; type /stats, /ping, chat …"),
            ("%snijasc-tpm logs -f" % sudo, "follow what TPM prints"),
            ("%snijasc-tpm pause 2h" % sudo, "take the bot offline while you play yourself"),
            ("%snijasc-tpm config" % sudo, "settings (restart schedule, alerts, TPM's config)"),
            ("%snijasc-tpm help" % sudo, "everything else"),
        ])
        every = self.settings_values.get("restart_every")
        ui.blank()
        ui.note("Bot folder: %s   ·   planned restart: %s" % (
            self.paths.home, "off" if every in ("off", "0") else "every %s" % every))
        if self.web_enabled:
            ui.blank()
            self._show_dashboard_access("  Web dashboard")


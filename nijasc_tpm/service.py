"""Running the supervisor in the background and at boot.

Three ways, picked automatically:

* ``system`` - a systemd service (installed as root). TPM runs as an
  unprivileged user inside a sandbox.
* ``user``   - a systemd user service (installed without root).
* ``none``   - no systemd: a plain background process started on request.
"""

from __future__ import annotations

import contextlib
import os
import pwd
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import APP_NAME, REPO_URL
from .paths import RUNTIME_DIR_NAME, Paths, user_home_dir

SERVICE = APP_NAME
UNIT_NAME = SERVICE + ".service"
SYSTEM_UNIT = Path("/etc/systemd/system") / UNIT_NAME
# System-wide installs only: lets the dashboard ask root for an update of the
# program (see selfupdate.py). The path unit watches for a request file.
UPDATE_PATH_NAME = SERVICE + "-update.path"
UPDATE_SERVICE_NAME = SERVICE + "-update.service"
UPDATE_PATH_UNIT = SYSTEM_UNIT.with_name(UPDATE_PATH_NAME)
UPDATE_SERVICE_UNIT = SYSTEM_UNIT.with_name(UPDATE_SERVICE_NAME)
LEGACY_SERVICE = "tpm-scheduler"
LEGACY_UNIT = Path("/etc/systemd/system") / (LEGACY_SERVICE + ".service")
LEGACY_BINARY = Path("/usr/local/bin/tpm-scheduler")

SYSTEM = "system"
USER = "user"
NONE = "none"

_SAFE_PATH = re.compile(r"^/[A-Za-z0-9_./@+,:=-]*\Z")
_SAFE_NAME = re.compile(r"^[a-z_][a-z0-9_-]{0,31}\$?\Z")


class ServiceError(Exception):
    pass


def entry_script() -> Path:
    """The ``nijasc-tpm`` script that sits next to this package."""
    return Path(__file__).resolve().parent.parent / "nijasc-tpm"


def launch_command() -> List[str]:
    """How to start this tool without relying on PATH or a wrapper script."""
    return [sys.executable or "/usr/bin/python3", "-I", str(entry_script())]


def user_unit_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base and os.path.isabs(base) else user_home_dir() / ".config"
    return root / "systemd" / "user" / UNIT_NAME


def unit_path(kind: str) -> Path:
    return SYSTEM_UNIT if kind == SYSTEM else user_unit_path()


# -- systemd probing --------------------------------------------------------


def _run(args: List[str], timeout: float = 60.0) -> Tuple[int, str]:
    try:
        done = subprocess.run(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=timeout, universal_newlines=True, errors="replace")
    except FileNotFoundError:
        return 127, "%s: not found" % args[0]
    except PermissionError:
        return 126, "%s: permission denied" % args[0]
    except subprocess.TimeoutExpired:
        return 124, "%s: timed out" % " ".join(args[:3])
    except OSError as exc:
        return 1, "%s: %s" % (args[0], exc.strerror or exc)
    return done.returncode, (done.stdout or "").strip()


def systemctl(kind: str, *args: str, timeout: float = 60.0) -> Tuple[int, str]:
    command = ["systemctl"]
    if kind == USER:
        command.append("--user")
    return _run(command + list(args), timeout)


def systemd_running() -> bool:
    return os.path.isdir("/run/systemd/system") and shutil.which("systemctl") is not None


def systemd_version() -> int:
    code, out = _run(["systemctl", "--version"], 10)
    match = re.search(r"systemd (\d+)", out) if code == 0 else None
    return int(match.group(1)) if match else 0


def user_systemd_running() -> bool:
    if not systemd_running():
        return False
    code, _ = systemctl(USER, "show-environment", timeout=10)
    return code == 0


def choose_backend() -> str:
    """The best way to run in the background for whoever is installing."""
    if os.geteuid() == 0:
        return SYSTEM if systemd_running() else NONE
    return USER if user_systemd_running() else NONE


def installed_backend() -> str:
    """How an existing install is set up (``none`` if no service was installed)."""
    with contextlib.suppress(OSError):
        if SYSTEM_UNIT.is_file():
            return SYSTEM
    if os.geteuid() != 0:
        with contextlib.suppress(OSError):
            if user_unit_path().is_file():
                return USER
    return NONE


# -- unit file --------------------------------------------------------------


def _check_path(label: str, value: str) -> str:
    if not _SAFE_PATH.match(value) or "//" in value or "/../" in value + "/":
        raise ServiceError(
            "%s '%s' contains characters that cannot be used in a service file. "
            "Please use a simple path (letters, digits, . _ - /)." % (label, value))
    return value


def render_unit(kind: str, *, home: Path, command: List[str], user: str = "", group: str = "",
                systemd: int = 0) -> str:
    """Build the systemd unit. ``systemd`` is the installed version (0 = unknown)."""
    home_text = _check_path("The bot folder", str(home))
    for part in command:
        if part.startswith("/"):
            _check_path("The program path", part)
        elif not re.match(r"^[A-Za-z0-9_.@+,:=-]+\Z", part):
            raise ServiceError("unsupported character in command part '%s'" % part)
    exec_start = " ".join(command + ["run"])

    lines = [
        "# Written by `nijasc-tpm setup`. Changes here are overwritten by the next setup run.",
        "[Unit]",
        "Description=%s (keeps TPM running)" % APP_NAME,
        "Documentation=%s" % REPO_URL,
    ]
    if kind == SYSTEM:
        lines += ["After=network-online.target", "Wants=network-online.target"]
    lines += [
        "StartLimitIntervalSec=0",
        "",
        "[Service]",
        "Type=notify",
        "NotifyAccess=main",
    ]
    if kind == SYSTEM:
        if not _SAFE_NAME.match(user) or not _SAFE_NAME.match(group):
            raise ServiceError("invalid service user or group name")
        lines += ["User=%s" % user, "Group=%s" % group]
    lines += [
        "WorkingDirectory=%s" % home_text,
        "Environment=NIJASC_TPM_HOME=%s" % home_text,
        "ExecStart=%s" % exec_start,
        "ExecReload=/bin/kill -HUP $MAINPID",
        "Restart=always",
        "RestartSec=5",
        "TimeoutStartSec=90",
        "TimeoutStopSec=45",
        "WatchdogSec=180",
        "KillMode=mixed",
        "UMask=0077",
        "NoNewPrivileges=yes",
    ]
    if kind == SYSTEM:
        # A sandbox around TPM: it can only write inside its own folder.
        # (No MemoryDenyWriteExecute / SystemCallFilter: TPM is a Node.js program
        # and its JIT compiler needs writable-executable memory.)
        lines += [
            "",
            "PrivateTmp=yes",
            "ProtectSystem=strict",
            "ReadWritePaths=%s" % home_text,
        ]
        outside_homes = not any(
            home_text == base or home_text.startswith(base + "/")
            for base in ("/home", "/root", "/run/user"))
        if outside_homes:
            lines.append("ProtectHome=yes")
        lines += [
            "ProtectKernelTunables=yes",
            "ProtectKernelModules=yes",
            "ProtectControlGroups=yes",
            "RestrictRealtime=yes",
            "RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK",
            "LockPersonality=yes",
            "CapabilityBoundingSet=",
            "AmbientCapabilities=",
        ]
        # Options newer than the systemd in RHEL/AlmaLinux 8 (239) are added only
        # where they exist, so older systems do not log "unknown key" warnings.
        if systemd >= 242:
            lines += ["RestrictSUIDSGID=yes", "ProtectHostname=yes"]
        if systemd >= 244:
            lines.append("ProtectKernelLogs=yes")
        if systemd >= 245:
            lines.append("ProtectClock=yes")
    lines += [
        "",
        "[Install]",
        "WantedBy=%s" % ("multi-user.target" if kind == SYSTEM else "default.target"),
        "",
    ]
    return "\n".join(lines)


def _write_unit_file(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with contextlib.suppress(FileNotFoundError):
        tmp.unlink()
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
        os.fchmod(handle.fileno(), 0o644)
    os.replace(str(tmp), str(path))


def _read_unit(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def write_unit(kind: str, text: str) -> Path:
    path = unit_path(kind)
    _write_unit_file(path, text)
    code, out = systemctl(kind, "daemon-reload")
    if code != 0:
        raise ServiceError("systemctl daemon-reload failed: %s" % out)
    return path


# -- the update helper (system-wide installs) -----------------------------------


def render_update_units(*, home: Path, command: List[str]) -> Tuple[str, str]:
    """The path unit and the service it starts: (path unit, service unit).

    The service runs as root and installs the newest official release. What
    triggers it is the mere existence of a file in the bot folder, so the bot's
    user can ask for an update but cannot say what is installed.
    """
    home_text = _check_path("The bot folder", str(home))
    for part in command:
        if part.startswith("/"):
            _check_path("The program path", part)
        elif not re.match(r"^[A-Za-z0-9_.@+,:=-]+\Z", part):
            raise ServiceError("unsupported character in command part '%s'" % part)
    header = "# Written by `nijasc-tpm setup`. Changes here are overwritten by the next setup run."
    path_unit = "\n".join([
        header,
        "[Unit]",
        "Description=%s: update requested from the dashboard" % APP_NAME,
        "Documentation=%s" % REPO_URL,
        "",
        "[Path]",
        "PathExists=%s/%s/update-request" % (home_text, RUNTIME_DIR_NAME),
        "Unit=%s" % UPDATE_SERVICE_NAME,
        "",
        "[Install]",
        "WantedBy=multi-user.target",
        "",
    ])
    service_unit = "\n".join([
        header,
        "[Unit]",
        "Description=%s: install the newest release" % APP_NAME,
        "Documentation=%s" % REPO_URL,
        "After=network-online.target",
        "Wants=network-online.target",
        "",
        "[Service]",
        "Type=oneshot",
        "Environment=NIJASC_TPM_HOME=%s" % home_text,
        "ExecStart=%s" % " ".join(command + ["self-update"]),
        "TimeoutStartSec=900",
        "",
    ])
    return path_unit, service_unit


def update_helper_installed() -> bool:
    with contextlib.suppress(OSError):
        return UPDATE_PATH_UNIT.is_file() and UPDATE_SERVICE_UNIT.is_file()
    return False


def install_update_helper(*, home: Path, command: List[str]) -> bool:
    """Write and switch on the update helper. True if a unit file changed."""
    path_text, service_text = render_update_units(home=home, command=command)
    changed = False
    for path, text in ((UPDATE_SERVICE_UNIT, service_text), (UPDATE_PATH_UNIT, path_text)):
        if _read_unit(path) != text:
            _write_unit_file(path, text)
            changed = True
    if changed:
        code, out = systemctl(SYSTEM, "daemon-reload")
        if code != 0:
            raise ServiceError("systemctl daemon-reload failed: %s" % out)
    code, out = systemctl(SYSTEM, "enable", "--now", UPDATE_PATH_NAME)
    if code != 0:
        raise ServiceError("could not enable the update helper: %s" % out)
    if changed:
        # A path unit keeps watching the old location until it is restarted.
        systemctl(SYSTEM, "try-restart", UPDATE_PATH_NAME)
    return changed


def remove_update_helper() -> None:
    if not update_helper_installed() and not UPDATE_PATH_UNIT.exists() and not UPDATE_SERVICE_UNIT.exists():
        return
    systemctl(SYSTEM, "disable", "--now", UPDATE_PATH_NAME, timeout=60)
    for path in (UPDATE_PATH_UNIT, UPDATE_SERVICE_UNIT):
        with contextlib.suppress(OSError):
            path.unlink()
    systemctl(SYSTEM, "daemon-reload")


def unit_settings(kind: str) -> Optional[Dict[str, str]]:
    """Who and where an installed service runs, read back from its unit file."""
    text = _read_unit(unit_path(kind))
    if not text:
        return None
    found = {"home": "", "user": "", "group": ""}
    for line in text.splitlines():
        key, _, value = line.partition("=")
        value = value.strip()
        if key == "User":
            found["user"] = value
        elif key == "Group":
            found["group"] = value
        elif key == "Environment" and value.startswith("NIJASC_TPM_HOME="):
            found["home"] = value[len("NIJASC_TPM_HOME="):]
    return found if os.path.isabs(found["home"]) else None


def refresh_units(kind: str) -> bool:
    """After an update of the program: bring the installed unit files in line with it.

    A newer version may run the service a little differently or come with new
    helper units. True if anything was rewritten.
    """
    current = unit_settings(kind)
    if current is None or (kind == SYSTEM and os.geteuid() != 0):
        return False
    home = Path(current["home"])
    wanted = render_unit(kind, home=home, command=launch_command(), user=current["user"],
                         group=current["group"], systemd=systemd_version())
    changed = False
    if wanted != _read_unit(unit_path(kind)):
        write_unit(kind, wanted)
        changed = True
    if kind == SYSTEM:
        changed = install_update_helper(home=home, command=launch_command()) or changed
    return changed


def enable(kind: str) -> None:
    code, out = systemctl(kind, "enable", UNIT_NAME)
    if code != 0:
        raise ServiceError("could not enable the service: %s" % out)


def start(kind: str) -> None:
    code, out = systemctl(kind, "start", UNIT_NAME, timeout=120)
    if code != 0:
        raise ServiceError("could not start the service: %s" % (out or "systemctl failed"))


def restart(kind: str) -> None:
    code, out = systemctl(kind, "restart", UNIT_NAME, timeout=150)
    if code != 0:
        raise ServiceError("could not restart the service: %s" % (out or "systemctl failed"))


def stop(kind: str) -> None:
    code, out = systemctl(kind, "stop", UNIT_NAME, timeout=120)
    if code != 0:
        raise ServiceError("could not stop the service: %s" % (out or "systemctl failed"))


def is_active(kind: str) -> str:
    _, out = systemctl(kind, "is-active", UNIT_NAME, timeout=15)
    return out.splitlines()[0].strip() if out else "unknown"


def is_enabled(kind: str) -> str:
    _, out = systemctl(kind, "is-enabled", UNIT_NAME, timeout=15)
    return out.splitlines()[0].strip() if out else "unknown"


def remove(kind: str) -> None:
    if kind == SYSTEM:
        remove_update_helper()
    systemctl(kind, "disable", "--now", UNIT_NAME, timeout=120)
    with contextlib.suppress(FileNotFoundError):
        unit_path(kind).unlink()
    systemctl(kind, "daemon-reload")
    systemctl(kind, "reset-failed", UNIT_NAME, timeout=15)


# -- lingering (user services that survive logout) --------------------------


def linger_enabled(user: str) -> Optional[bool]:
    code, out = _run(["loginctl", "show-user", user, "--property=Linger"], 15)
    if code != 0:
        return None
    return "Linger=yes" in out


def enable_linger(user: str) -> bool:
    """Let the user's services run without an open login session."""
    if linger_enabled(user):
        return True
    _run(["loginctl", "enable-linger", user], 30)
    if linger_enabled(user):
        return True
    if shutil.which("sudo"):
        _run(["sudo", "-n", "loginctl", "enable-linger", user], 30)
    return bool(linger_enabled(user))


# -- the plain background process (no systemd) ------------------------------


def start_background(paths: Paths, uid: Optional[int] = None, gid: Optional[int] = None) -> int:
    """Start the supervisor detached from this terminal; returns its process id.

    When root starts it for another user, the process is created as that user.
    """
    from .fsutil import as_user

    as_other = os.geteuid() == 0 and uid not in (None, 0) and gid is not None
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
    if as_other:
        with as_user(uid, gid):  # type: ignore[arg-type]
            paths.ensure()
            log_fd = os.open(str(paths.background_log), flags, 0o600)
    else:
        paths.ensure()
        log_fd = os.open(str(paths.background_log), flags, 0o600)
    env = dict(os.environ)
    extra: Dict[str, object] = {}
    if as_other:
        extra = {"user": uid, "group": gid, "extra_groups": [gid]}
        with contextlib.suppress(KeyError):
            entry = pwd.getpwuid(uid)  # type: ignore[arg-type]
            env.update(HOME=entry.pw_dir, USER=entry.pw_name, LOGNAME=entry.pw_name)
    try:
        process = subprocess.Popen(
            launch_command() + ["--home", str(paths.home), "run", "--no-echo"],
            stdin=subprocess.DEVNULL, stdout=log_fd, stderr=log_fd, env=env,
            start_new_session=True, close_fds=True, cwd=str(paths.home), **extra)  # type: ignore[arg-type]
    finally:
        os.close(log_fd)
    return process.pid


def wait_until_running(paths: Paths, timeout: float = 20.0) -> bool:
    from . import control

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if control.status(paths) is not None:
                return True
        except control.ControlError:
            pass
        time.sleep(0.2)
    return False


# -- the old TPM-Scheduler 1.x install --------------------------------------


def legacy_install() -> Optional[Dict[str, str]]:
    """Details of a TPM-Scheduler 1.x service, if one is installed."""
    try:
        text = LEGACY_UNIT.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    info = {"unit": str(LEGACY_UNIT), "workdir": "", "user": "root"}
    for line in text.splitlines():
        key, _, value = line.partition("=")
        value = value.strip()
        if key.strip() == "WorkingDirectory" and os.path.isabs(value):
            info["workdir"] = value
        elif key.strip() == "User" and value:
            info["user"] = value
    home = ""
    with contextlib.suppress(KeyError):
        home = pwd.getpwnam(info["user"]).pw_dir
    info["user_home"] = home
    return info


def remove_legacy() -> List[str]:
    """Stop and remove the 1.x service. Returns what was done."""
    done: List[str] = []
    code, _ = _run(["systemctl", "disable", "--now", LEGACY_SERVICE], 120)
    if code == 0:
        done.append("stopped and disabled the %s service" % LEGACY_SERVICE)
    for path in (LEGACY_UNIT, LEGACY_BINARY):
        try:
            if path.is_file() or path.is_symlink():
                path.unlink()
                done.append("removed %s" % path)
        except OSError:
            pass
    _run(["systemctl", "daemon-reload"], 60)
    return done


def find_tpm_processes(exclude_dir: Optional[Path] = None) -> List[Tuple[int, str]]:
    """TPM programs running on this machine that we can see: (pid, program path)."""
    pattern = re.compile(r"^(?:TPM-\d+(?:\.\d+)*-linux|TPM-loader-linux|TPM-rewrite-linux)\Z")
    skip = os.path.realpath(str(exclude_dir)) if exclude_dir else None
    found: List[Tuple[int, str]] = []
    try:
        entries = os.listdir("/proc")
    except OSError:
        return found
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            exe = os.readlink("/proc/%s/exe" % entry)
        except OSError:
            continue
        if exe.endswith(" (deleted)"):
            exe = exe[: -len(" (deleted)")]
        if not pattern.match(os.path.basename(exe)):
            continue
        if skip and os.path.dirname(exe) == skip:
            continue
        found.append((int(entry), exe))
    return found

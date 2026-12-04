"""Where things live.

Everything that belongs to one bot is kept in a single "home" folder:

    <home>/config.json5        TPM's own settings (account, Discord, flipping)
    <home>/nijasc-tpm.json     this tool's settings
    <home>/TPM-<version>-linux the TPM program (downloaded and kept up to date)
    <home>/logs, SavedData     written by TPM
    <home>/.minecraft          Microsoft login cache (TPM runs with HOME=<home>)
    <home>/.nijasc-tpm         runtime files: control socket, lock, logs
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional

from . import APP_NAME

ENV_HOME = "NIJASC_TPM_HOME"
SYSTEM_HOME = Path("/var/lib") / APP_NAME
SYSTEM_POINTER = Path("/etc") / APP_NAME / "home"
SERVICE_USER = APP_NAME

SETTINGS_NAME = "nijasc-tpm.json"
TPM_CONFIG_NAME = "config.json5"
RUNTIME_DIR_NAME = ".nijasc-tpm"


def user_home_dir() -> Path:
    try:
        return Path.home()
    except (RuntimeError, KeyError):
        return Path(os.environ.get("HOME") or "/")


def user_default_home() -> Path:
    return user_home_dir() / APP_NAME


def user_pointer() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base and os.path.isabs(base) else user_home_dir() / ".config"
    return root / APP_NAME / "home"


def default_home() -> Path:
    """Home used for a brand-new install by the current user."""
    return SYSTEM_HOME if os.geteuid() == 0 else user_default_home()


def _read_pointer(path: Path) -> Optional[Path]:
    try:
        text = path.read_text(encoding="utf-8").strip().splitlines()[0].strip()
    except (OSError, IndexError, UnicodeDecodeError):
        return None
    if text and os.path.isabs(text) and "\0" not in text:
        return Path(text)
    return None


def pointer_candidates() -> List[Path]:
    if os.geteuid() == 0:
        return [SYSTEM_POINTER]
    return [user_pointer(), SYSTEM_POINTER]


def resolve_home(explicit: Optional[str] = None) -> Path:
    """Find the bot folder: --home, $NIJASC_TPM_HOME, a saved pointer, or the default."""
    if explicit:
        return Path(os.path.abspath(os.path.expanduser(explicit)))
    env = os.environ.get(ENV_HOME)
    if env:
        return Path(os.path.abspath(os.path.expanduser(env)))
    for pointer in pointer_candidates():
        target = _read_pointer(pointer)
        if target is not None:
            return target
    if os.geteuid() == 0:
        return SYSTEM_HOME
    mine = user_default_home()
    if not is_home(mine) and _exists(SYSTEM_HOME):
        return SYSTEM_HOME
    return mine


def _exists(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


def is_home(path: Path) -> bool:
    """True if ``path`` looks like a folder this tool set up."""
    try:
        return (path / SETTINGS_NAME).is_file() or (path / RUNTIME_DIR_NAME).is_dir()
    except OSError:
        return False


class Paths:
    """All file locations derived from one home folder."""

    def __init__(self, home: Path):
        self.home = Path(home)

    @property
    def settings(self) -> Path:
        return self.home / SETTINGS_NAME

    @property
    def tpm_config(self) -> Path:
        return self.home / TPM_CONFIG_NAME

    @property
    def runtime(self) -> Path:
        return self.home / RUNTIME_DIR_NAME

    @property
    def socket(self) -> Path:
        return self.runtime / "control.sock"

    @property
    def lock(self) -> Path:
        return self.runtime / "lock"

    @property
    def scheduler_log(self) -> Path:
        return self.runtime / "scheduler.log"

    @property
    def console_log(self) -> Path:
        return self.runtime / "console.log"

    @property
    def release_cache(self) -> Path:
        return self.runtime / "release.json"

    @property
    def background_log(self) -> Path:
        return self.runtime / "background.log"

    @property
    def self_release_cache(self) -> Path:
        """What GitHub last said about nijasc-tpm's own releases."""
        return self.runtime / "self-release.json"

    @property
    def update_request(self) -> Path:
        """Created by the dashboard to ask for an update of nijasc-tpm itself."""
        return self.runtime / "update-request"

    @property
    def update_result(self) -> Path:
        """How the last update of nijasc-tpm itself went."""
        return self.runtime / "update-result.json"

    @property
    def update_log(self) -> Path:
        return self.runtime / "update.log"

    @property
    def tpm_update_wanted(self) -> Path:
        """A note from the scheduler to its successor: fetch the newest TPM when you start."""
        return self.runtime / "tpm-update-wanted"

    @property
    def web_sessions(self) -> Path:
        return self.runtime / "sessions.json"

    @property
    def tpm_logs(self) -> Path:
        return self.home / "logs"

    @property
    def saved_data(self) -> Path:
        return self.home / "SavedData"

    @property
    def auth_cache(self) -> Path:
        return self.home / ".minecraft" / "nmp-cache"

    def ensure(self) -> None:
        """Create the home and runtime folders with private permissions."""
        self.home.mkdir(parents=True, exist_ok=True)
        self.runtime.mkdir(mode=0o700, exist_ok=True)
        try:
            os.chmod(self.runtime, 0o700)
        except OSError:
            pass

    def __repr__(self) -> str:
        return "Paths(%r)" % str(self.home)

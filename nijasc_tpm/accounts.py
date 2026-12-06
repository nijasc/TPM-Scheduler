"""Several accounts, each with a bot folder of its own.

The first account lives where it always did, in the bot folder itself. Every further
one gets a folder inside ``<home>/accounts/`` that is laid out the same way:

    <home>/accounts/<id>/config.json5         this account's TPM settings
    <home>/accounts/<id>/logs, SavedData      written by its TPM
    <home>/accounts/<id>/.minecraft           its saved Microsoft login
    <home>/accounts/<id>/.nijasc-tpm          its console log and statistics
    <home>/accounts/<id>/TPM-<version>-linux  the TPM program (see link_program)

Nothing is shared between two of these folders, which is the point: an account has its
own TPM process, settings, Coflnet session, login and statistics, and what happens to
one never touches another. What all accounts do share is in the bot folder: the settings
of nijasc-tpm, the dashboard and the downloaded TPM program.

The folders are the list of accounts: there is no second place that could disagree with
them. A folder counts once it has a config.json5.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import tpmconfig, updater
from .paths import RUNTIME_DIR_NAME, TPM_CONFIG_NAME, Paths

MAIN = "main"                   # the account in the bot folder itself
FOLDER = "accounts"
MAX_ACCOUNTS = 16               # every account is a TPM process of a few hundred megabytes
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}\Z")

# What a new account does not take over from the one it is modelled on: who it is, and
# what belongs to that account alone (its Coflnet session, its own rotation timers).
NOT_COPIED = ("igns", "session", "autoRotate")

# What the first account has written into the bot folder, next to everything that is shared.
_MAIN_FILES = (TPM_CONFIG_NAME, TPM_CONFIG_NAME + ".broken")
_MAIN_FOLDERS = ("logs", "SavedData", ".minecraft")
_MAIN_RUNTIME = ("stats.json", "leaderboard.json", "worth.json", "network.json", "flipping.json", "upkeep.json", "console.log", "console.log.1",
                 "console.log.2")
_MAIN_RUNTIME_FOLDERS = ("screens",)        # the pictures of what the bot saw


class AccountError(ValueError):
    """An account cannot be added or removed; the text says why."""


def folder(paths: Paths) -> Path:
    return paths.home / FOLDER


def account_paths(paths: Paths, ident: str) -> Paths:
    """Where the account keeps its files."""
    if ident == MAIN:
        return paths
    if not ID_RE.match(ident):
        raise AccountError("'%s' is not the name of an account folder" % ident[:40])
    return Paths(folder(paths) / ident)


def has_main(paths: Paths) -> bool:
    """True if the bot folder itself holds an account."""
    try:
        return paths.tpm_config.is_file()
    except OSError:
        return False


def ids(paths: Paths) -> List[str]:
    """The accounts in ``accounts/``, by name. Not the first account (see has_main)."""
    try:
        names = sorted(os.listdir(str(folder(paths))))
    except OSError:
        return []
    found = []
    for name in names:
        if name == MAIN or not ID_RE.match(name):
            continue
        base = folder(paths) / name
        try:
            if base.is_dir() and not base.is_symlink() and (base / TPM_CONFIG_NAME).is_file():
                found.append(name)
        except OSError:
            continue
    return found[:MAX_ACCOUNTS]


def all_ids(paths: Paths) -> List[str]:
    """Every account in the order it is shown: the first one, then the others by name.
    A bot folder without any account has the (still empty) first one."""
    others = ids(paths)
    if has_main(paths) or not others:
        return [MAIN] + others
    return others


def names_of(paths: Paths, ident: str) -> List[str]:
    """The Minecraft names in the account's config that can be shown (no login tokens)."""
    config = tpmconfig.read_or_empty(account_paths(paths, ident).tpm_config)
    return [name for name in tpmconfig.igns(config) if len(name) <= 16]


def find(paths: Paths, wanted: str) -> Optional[str]:
    """The account that is meant by an id or a Minecraft name (capital letters do not
    matter), or None. Works without the scheduler: it only reads the folders."""
    key = wanted.strip().lower()
    if not key:
        return None
    known = all_ids(paths)
    for ident in known:
        if ident == key:
            return ident
    for ident in known:
        if any(name.lower() == key for name in names_of(paths, ident)):
            return ident
    return None


def new_id(paths: Paths, name: str) -> str:
    """A folder name for a new account: its Minecraft name in small letters, made unique."""
    base = re.sub(r"[^a-z0-9_]", "", name.lower())[:24] if len(name) <= 16 else ""
    if not base or base == MAIN or not ID_RE.match(base):
        base = "account"
    taken = set(_folders(paths)) | {MAIN}
    if base not in taken:
        return base
    for number in range(2, 1000):
        candidate = "%s-%d" % (base, number)
        if candidate not in taken:
            return candidate
    raise AccountError("too many account folders are called '%s'" % base)


def _folders(paths: Paths) -> List[str]:
    try:
        return os.listdir(str(folder(paths)))
    except OSError:
        return []


def create(paths: Paths, name: str, template: Optional[Dict[str, Any]] = None) -> str:
    """Make the folder of a new account that logs in as ``name`` and return its id.

    ``template`` is the config of the account it is modelled on: the new one starts with
    the same TPM settings (delays, relisting, Discord), but as itself and with a Coflnet
    session of its own. Without a template TPM writes its defaults on the first start.
    """
    if len(ids(paths)) + 1 >= MAX_ACCOUNTS:
        raise AccountError("%d accounts is the most one scheduler looks after" % MAX_ACCOUNTS)
    ident = new_id(paths, name)
    base = folder(paths)
    base.mkdir(mode=0o700, exist_ok=True)
    target = Paths(base / ident)
    target.home.mkdir(mode=0o700)
    target.ensure()
    config = {key: value for key, value in (template or {}).items() if key not in NOT_COPIED}
    config["igns"] = [name]
    tpmconfig.write(target.tpm_config, config)
    return ident


def remove(paths: Paths, ident: str) -> None:
    """Delete everything that belongs to the account: its settings, its saved login, its
    statistics. What the accounts share stays. The caller has stopped its TPM."""
    if ident == MAIN:
        for name in _MAIN_FILES:
            with contextlib.suppress(OSError):
                (paths.home / name).unlink()
        for name in _MAIN_FOLDERS:
            target = paths.home / name
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(str(target), ignore_errors=True)
        for name in _MAIN_RUNTIME:
            with contextlib.suppress(OSError):
                (paths.runtime / name).unlink()
        for name in _MAIN_RUNTIME_FOLDERS:
            target = paths.runtime / name
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(str(target), ignore_errors=True)
        return
    if not ID_RE.match(ident):
        raise AccountError("'%s' is not the name of an account folder" % ident[:40])
    target = folder(paths) / ident
    # Only ever a real folder directly inside accounts/: never something a link points to.
    if target.is_symlink() or not target.is_dir() or target.parent.resolve() != folder(paths).resolve():
        raise AccountError("there is no account folder '%s'" % ident)
    shutil.rmtree(str(target))
    with contextlib.suppress(OSError):
        folder(paths).rmdir()       # the last one: leave the bot folder as it was


def link_program(program: Path, home: Path) -> Path:
    """Give an account's folder the TPM program and return where it is.

    TPM writes its logs and its data next to its own program file, wherever it is started
    from, so two accounts cannot run the same file. Every account folder therefore gets a
    hard link to the one download in the bot folder: a second name for the same file,
    which costs no disk space. Where the file system cannot link, it is copied.
    """
    target = Path(home) / program.name
    if program.parent.resolve() == Path(home).resolve():
        return program
    try:
        same = os.path.samefile(str(program), str(target))
    except OSError:
        same = False
    if not same:
        part = Path(home) / (".%s.part" % program.name)
        with contextlib.suppress(OSError):
            part.unlink()
        try:
            os.link(str(program), str(part))
        except OSError:
            shutil.copy2(str(program), str(part))
            os.chmod(str(part), 0o700)
        os.replace(str(part), str(target))
    updater.cleanup(Path(home), target)
    return target


def describe(paths: Paths, ident: str) -> Dict[str, Any]:
    """One account as the command line lists it without asking the scheduler."""
    names = names_of(paths, ident)
    return {"id": ident, "names": names, "folder": str(account_paths(paths, ident).home),
            "runtime": str(account_paths(paths, ident).home / RUNTIME_DIR_NAME)}

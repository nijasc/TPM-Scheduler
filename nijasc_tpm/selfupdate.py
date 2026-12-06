"""Updating nijasc-tpm itself.

Releases are published on GitHub (tags like v2.1.0, cut by release-please).
Every release carries the whole program as one archive, ``nijasc-tpm.tar.gz``,
and GitHub reports that file's SHA-256. An update downloads the archive,
checks it against that checksum and hands it to the installer inside it
(``install.sh --upgrade``), which swaps the program folder only after the new
version has proved that it starts.

Who may replace the program depends on how it was installed:

* ``direct``   - the running user owns the program folder (an install without
                 root, or root on the command line).
* ``helper``   - a system-wide install. The scheduler runs as an unprivileged
                 user and cannot touch the program. It only creates a request
                 file; a root-owned systemd path unit notices it and runs
                 ``nijasc-tpm self-update``. The request carries no
                 information: root always installs the newest official
                 release, so the bot's user cannot choose what gets installed.
* ``manual``   - system-wide without that helper: ``sudo nijasc-tpm self-update``.
* ``checkout`` - run from a git checkout or a plain copy: update it yourself.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import APP_NAME, REPO, REPO_URL, __version__, fsutil, updater
from .paths import Paths
from .webhook import USER_AGENT

ASSET = "nijasc-tpm.tar.gz"
ENV_API = "NIJASC_TPM_SELF_API"      # test-suite only
ENV_MODE = "NIJASC_TPM_SELF_MODE"    # test-suite only
SOURCE = updater.Source(REPO, ASSET, ENV_API)

# A new release should be on the dashboard within the half hour, not within the quarter of
# a day. The answer is kept with its ETag, so most questions are answered "not modified".
CHECK_EVERY = 30 * 60
MAX_RELEASES = 20
MAX_NOTES = 20_000

DIRECT, HELPER, MANUAL, CHECKOUT = "direct", "helper", "manual", "checkout"

UpdateError = updater.UpdateError

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}\Z")
_VERSION = re.compile(r"^\d{1,6}(?:\.\d{1,6}){0,3}\Z")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_COMMIT_REF = re.compile(r"\s*\(\s*[0-9a-f]{7,40}\s*\)")


def api_url() -> str:
    return os.environ.get(ENV_API) or (
        "https://api.github.com/repos/%s/releases?per_page=%d" % (REPO, MAX_RELEASES))


# -- what has been published --------------------------------------------------


class Published:
    """One published release of nijasc-tpm."""

    def __init__(self, version: str, notes: str = "", page: str = "", date: str = "",
                 asset: Optional[updater.Release] = None):
        self.version = version
        self.notes = notes
        self.page = page
        self.date = date
        self.asset = asset      # None = nothing verifiable to install

    def to_dict(self) -> Dict[str, Any]:
        return {"version": self.version, "notes": self.notes, "page": self.page, "date": self.date,
                "asset": self.asset.to_dict() if self.asset else None}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Published":
        version = str(data["version"])
        if not _VERSION.match(version):
            raise ValueError("unexpected version")
        asset = data.get("asset")
        return cls(version, str(data.get("notes") or "")[:MAX_NOTES], _page(str(data.get("page") or "")),
                   _date(str(data.get("date") or "")),
                   updater.Release.from_dict(asset, SOURCE) if isinstance(asset, dict) else None)


def _page(url: str) -> str:
    return url if url.startswith(REPO_URL + "/releases/") and len(url) < 300 and " " not in url \
        else REPO_URL + "/releases"


def _date(text: str) -> str:
    return text[:10] if _DATE.match(text[:10]) else ""


def is_newer(version: str, than: str) -> bool:
    try:
        return updater.version_key(version) > updater.version_key(than)
    except ValueError:
        return False


def _parse(payload: Any) -> List[Published]:
    """Everything here came from the network: keep only what is well-formed."""
    if not isinstance(payload, list):
        raise UpdateError("GitHub sent an unexpected answer")
    found: List[Published] = []
    for item in payload[: MAX_RELEASES * 2]:
        if not isinstance(item, dict) or item.get("draft") or item.get("prerelease"):
            continue
        version = str(item.get("tag_name") or "")
        version = version[1:] if version.startswith("v") else version
        if not _VERSION.match(version):
            continue
        asset = None
        for entry in item.get("assets") or []:
            if not isinstance(entry, dict) or entry.get("name") != ASSET:
                continue
            digest = str(entry.get("digest") or "")
            try:
                candidate = updater.Release(
                    version, str(entry.get("browser_download_url") or ""), int(entry.get("size") or 0),
                    digest[7:].lower() if digest.lower().startswith("sha256:") else "")
                updater._check_release(candidate, SOURCE)
            except (UpdateError, ValueError, TypeError):
                break
            # Without a checksum there is nothing to verify the download against.
            asset = candidate if candidate.sha256 else None
            break
        notes = item.get("body")
        found.append(Published(
            version, notes[:MAX_NOTES] if isinstance(notes, str) else "", _page(str(item.get("html_url") or "")),
            _date(str(item.get("published_at") or "")), asset))
    found.sort(key=lambda release: updater.version_key(release.version), reverse=True)
    return found[:MAX_RELEASES]


def _read_cache(cache: Optional[Path]) -> Dict[str, Any]:
    if cache is None:
        return {}
    try:
        data = json.loads(Path(cache).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) and data.get("api") == api_url() else {}


def _cached_releases(stored: Dict[str, Any]) -> Optional[List[Published]]:
    items = stored.get("releases")
    if not isinstance(items, list):
        return None
    try:
        return [Published.from_dict(item) for item in items]
    except (UpdateError, KeyError, TypeError, ValueError):
        return None


def _write_cache(cache: Optional[Path], releases: List[Published], etag: str) -> None:
    if cache is None:
        return
    data = {"api": api_url(), "etag": etag, "checked_at": time.time(),
            "releases": [release.to_dict() for release in releases]}
    with contextlib.suppress(OSError):
        fsutil.atomic_write(Path(cache), json.dumps(data), 0o600)


def fetch(cache: Optional[Path] = None, *, force: bool = False, max_age: float = CHECK_EVERY,
          timeout: float = 20.0) -> List[Published]:
    """Published releases, newest first. Asks GitHub at most every ``max_age`` seconds."""
    if os.environ.get("NIJASC_TPM_TEST_MODE") == "1" and not os.environ.get(ENV_API):
        raise UpdateError("looking for updates is switched off in the test-suite")
    stored = _read_cache(cache)
    known = _cached_releases(stored)
    checked_at = stored.get("checked_at")
    if (not force and known is not None and isinstance(checked_at, (int, float))
            and 0 <= time.time() - checked_at < max_age):
        return known

    headers = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    etag = stored.get("etag")
    if known is not None and isinstance(etag, str) and etag:
        headers["If-None-Match"] = etag
    request = urllib.request.Request(api_url(), headers=headers)
    try:
        with updater._OPENER.open(request, timeout=timeout) as response:
            body = response.read(5_000_000)
            new_etag = response.headers.get("ETag") or ""
    except urllib.error.HTTPError as exc:
        if exc.code == 304 and known is not None:
            exc.close()
            _write_cache(cache, known, str(etag))
            return known
        raise updater._network_error(exc) from None
    except UpdateError:
        raise
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
        raise updater._network_error(exc) from None
    try:
        releases = _parse(json.loads(body.decode("utf-8", "replace")))
    except ValueError as exc:
        raise UpdateError("GitHub sent an unexpected answer (%s)" % exc) from None
    _write_cache(cache, releases, new_etag)
    return releases


class Info:
    """The published releases seen from the version that is running."""

    def __init__(self, releases: List[Published], current: str = __version__,
                 checked_at: Optional[float] = None):
        self.current = current
        self.checked_at = time.time() if checked_at is None else checked_at
        newer = [release for release in releases if is_newer(release.version, current)]
        installable = [release for release in newer if release.asset is not None]
        self.target: Optional[Published] = installable[0] if installable else None
        # What changed between the running version and the one that would be installed.
        self.changes = [release for release in newer
                        if self.target is not None and not is_newer(release.version, self.target.version)]
        self._all = releases

    @property
    def available(self) -> bool:
        return self.target is not None

    @property
    def latest(self) -> str:
        return self.target.version if self.target else ""

    def changelog(self, since: Optional[str] = None, upto: Optional[str] = None) -> List[Dict[str, Any]]:
        """Readable release notes, newest first: by default those of the pending update,
        with ``since``/``upto`` those of versions in (since, upto]."""
        if since is None:
            chosen = self.changes
        else:
            chosen = [release for release in self._all if is_newer(release.version, since)
                      and (upto is None or not is_newer(release.version, upto))]
        return [self._entry(release) for release in chosen[:10]]

    def history(self, count: int = 5) -> List[Dict[str, Any]]:
        """The notes of the running version and the ones before it, newest first: what
        "release notes" means when there is neither a pending update nor a recent one."""
        chosen = [release for release in self._all if not is_newer(release.version, self.current)]
        return [self._entry(release) for release in chosen[:count]]

    @staticmethod
    def _entry(release: Published) -> Dict[str, Any]:
        return {"version": release.version, "date": release.date, "page": release.page,
                "sections": parse_notes(release.notes)}


def check(cache: Optional[Path] = None, *, force: bool = False, current: str = __version__) -> Info:
    return Info(fetch(cache, force=force), current)


# -- release notes ------------------------------------------------------------


def _plain(text: str) -> str:
    text = _LINK.sub(r"\1", text)
    text = _COMMIT_REF.sub("", text)
    text = text.replace("**", "").replace("`", "")
    return re.sub(r"\s+", " ", text).strip()[:300]


def parse_notes(notes: str) -> List[Dict[str, Any]]:
    """Turn release-please's Markdown into sections of plain-text entries.

    The dashboard shows these as text; nothing from the notes is ever used as
    markup or as a link.
    """
    sections: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    for raw in notes.splitlines():
        line = raw.strip()
        if not line or line.startswith("## ") or line.startswith("# "):
            continue  # blank, or the heading that repeats the version
        if line.startswith("###"):
            current = {"title": _plain(line.lstrip("#")) or "Changes", "items": []}
            sections.append(current)
            continue
        text = _plain(line[2:] if line[:2] in ("* ", "- ", "+ ") else line)
        if not text:
            continue
        if current is None:
            current = {"title": "Changes", "items": []}
            sections.append(current)
        if len(current["items"]) < 50:
            current["items"].append(text)
    return [section for section in sections if section["items"]][:12]


# -- how this copy is installed ----------------------------------------------


def app_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def mode() -> str:
    forced = os.environ.get(ENV_MODE)
    if forced and os.environ.get("NIJASC_TPM_TEST_MODE") == "1":
        return forced
    app = app_dir()
    # install.sh always puts the program into <prefix>/app.
    if app.name != "app" or (app / ".git").exists():
        return CHECKOUT
    if os.access(str(app.parent), os.W_OK):
        return DIRECT
    from . import service

    return HELPER if service.update_helper_installed() else MANUAL


# One command that brings everything up to date (update.sh in this repository). The
# dashboard shows it when it is not allowed to install a new version itself.
UPDATE_COMMAND = "curl -fsSL https://raw.githubusercontent.com/%s/main/update.sh | sudo bash" % REPO


def how_to(kind: str) -> str:
    """One sentence for people who have to update by hand."""
    if kind == CHECKOUT:
        return "This copy runs from %s. Update it there, for example with: git pull" % app_dir()
    return "Run on the server: sudo %s self-update" % APP_NAME


# -- installing a release -----------------------------------------------------


def download(release: updater.Release, folder: Path, progress: Optional[updater.Progress] = None) -> Path:
    if not release.sha256:
        raise UpdateError("GitHub reports no checksum for this release; not installing it")
    return updater.download_to(release, Path(folder) / ASSET, progress, source=SOURCE,
                               expect=updater.ARCHIVE)


def extract_installer(archive: Path, folder: Path) -> Path:
    """Take ``install.sh`` out of a (verified) release archive."""
    data = b""
    try:
        with tarfile.open(str(archive), "r:gz") as tar:
            for member in tar:
                parts = member.name.split("/")
                if len(parts) == 2 and parts[1] == "install.sh" and member.isreg() \
                        and 0 < member.size <= 2_000_000:
                    handle = tar.extractfile(member)
                    data = handle.read() if handle is not None else b""
                    break
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise UpdateError("cannot read the release archive: %s" % exc) from None
    if not data.startswith(b"#!"):
        raise UpdateError("the release archive contains no installer")
    target = Path(folder) / "install.sh"
    fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o700)
    with os.fdopen(fd, "wb") as out:
        out.write(data)
    return target


def run_installer(script: Path, archive: Path, *, echo: bool = True) -> Tuple[int, str]:
    """Run the release's own installer in upgrade mode. Returns (exit code, last lines)."""
    shell = shutil.which("bash")
    if shell is None:
        raise UpdateError("bash is needed to run the installer, and it was not found")
    env = {key: value for key, value in os.environ.items()
           if key not in ("NIJASC_TPM_REF", "NIJASC_TPM_TARBALL_URL", "NIJASC_TPM_FORCE_DOWNLOAD")}
    env.update(
        NIJASC_TPM_TARBALL_FILE=str(archive),
        NIJASC_TPM_PREFIX=str(app_dir().parent),   # update this copy, wherever it was installed
        NIJASC_TPM_PYTHON=sys.executable or "",    # keep the interpreter the service already uses
        NIJASC_TPM_NO_RESTART="1",                 # the caller restarts, after noting the result
    )
    tail: List[str] = []
    try:
        proc = subprocess.Popen([shell, str(script), "--upgrade"], env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                universal_newlines=True, errors="replace")
    except OSError as exc:
        raise UpdateError("could not start the installer: %s" % (exc.strerror or exc)) from None
    assert proc.stdout is not None
    for line in proc.stdout:
        if echo:
            sys.stdout.write(line)
            sys.stdout.flush()
        if line.strip():
            tail.append(line.strip())
            del tail[:-12]
    return proc.wait(), " | ".join(tail)[-900:]


def apply(target: Published, *, progress: Optional[updater.Progress] = None, echo: bool = True) -> None:
    """Download, verify and install one release.

    Raises UpdateError when anything goes wrong; the installed version is then
    still the old one.
    """
    if target.asset is None:
        raise UpdateError("this release has nothing verifiable to install")
    if app_dir().name != "app":
        # Whatever asked for it: only a copy that install.sh put in place is ever replaced.
        raise UpdateError("this copy was not installed by install.sh, so it is not updated in place")
    prefix = app_dir().parent
    try:
        lock = os.open(str(prefix / ".update.lock"), os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    except OSError as exc:
        raise UpdateError("cannot write to %s: %s" % (prefix, exc.strerror or exc)) from None
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise UpdateError("another update is running right now") from None
        try:
            work = Path(tempfile.mkdtemp(prefix=".update-", dir=str(prefix)))
        except OSError as exc:
            raise UpdateError("cannot write to %s: %s" % (prefix, exc.strerror or exc)) from None
        try:
            archive = download(target.asset, work, progress)
            script = extract_installer(archive, work)
            code, tail = run_installer(script, archive, echo=echo)
            if code != 0:
                raise UpdateError("the installer failed (code %d)%s" % (code, ": " + tail if tail else ""))
        finally:
            shutil.rmtree(str(work), ignore_errors=True)
    finally:
        os.close(lock)


# -- the request and result files in the bot folder ---------------------------
#
# The bot folder belongs to the bot's user. Root only ever touches these two
# files while acting as that user (fsutil.as_user), and never reads anything
# from them that decides what gets installed.


@contextlib.contextmanager
def _as_owner(paths: Paths):  # type: ignore[no-untyped-def]
    owner = fsutil.owner_of(paths.home)
    if owner is None:
        yield False
        return
    with fsutil.as_user(owner[0], owner[1]):
        yield paths.runtime.is_dir()


def make_request(paths: Paths) -> None:
    """Ask the root helper for an update (see the module description)."""
    fsutil.atomic_write(paths.update_request, "%d\n" % time.time(), 0o600)


def take_request(paths: Paths) -> bool:
    """Remove the request file; True if there was one."""
    with _as_owner(paths) as usable:
        if not usable:
            return False
        try:
            os.unlink(str(paths.update_request))
        except OSError:
            return False
        return True


def write_result(paths: Paths, *, ok: bool, old: str, new: str, error: str = "") -> None:
    data = {"ok": bool(ok), "from": old, "to": new, "at": time.time(), "error": str(error)[:1500]}
    with _as_owner(paths) as usable:
        if usable:
            with contextlib.suppress(OSError):
                fsutil.atomic_write(paths.update_result, json.dumps(data), 0o600)


def read_result(paths: Paths) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(paths.update_result.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("ok"), bool):
        return None
    old, new, at = data.get("from"), data.get("to"), data.get("at")
    if not isinstance(old, str) or not isinstance(new, str) or not _VERSION.match(old) \
            or not (_VERSION.match(new) or new == ""):
        return None
    if isinstance(at, bool) or not isinstance(at, (int, float)):
        return None
    return {"ok": data["ok"], "from": old, "to": new, "at": float(at),
            "error": str(data.get("error") or "")[:1500]}


def spawn(paths: Paths) -> None:
    """Start ``nijasc-tpm self-update`` on its own, so that it survives the restart
    of the scheduler it is about to cause (``direct`` mode only)."""
    from . import service

    command = service.launch_command() + ["--home", str(paths.home), "self-update"]
    if service.installed_backend() == service.USER and shutil.which("systemd-run"):
        # Its own transient unit: systemd would otherwise stop it together with the service.
        code, _ = service._run(
            ["systemd-run", "--user", "--collect", "--quiet", "--unit", APP_NAME + "-self-update", "--"]
            + command, 30)
        if code == 0:
            return
    env = {key: value for key, value in os.environ.items()
           if not key.startswith("WATCHDOG_")
           and key not in ("NOTIFY_SOCKET", "LISTEN_FDS", "LISTEN_PID", "INVOCATION_ID")}
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    log_fd = os.open(str(paths.update_log), flags, 0o600)
    try:
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log_fd, stderr=log_fd, env=env,
                         start_new_session=True, close_fds=True, cwd=str(paths.home))
    finally:
        os.close(log_fd)

"""Downloading TPM and keeping it up to date.

TPM is built from the tpm/ folder of this repository; every release carries it
as one self-contained Linux program (asset "TPM-rewrite-linux"). This module
finds the newest release, downloads the program next to the config, verifies it
and removes old copies. If GitHub cannot be reached, the copy already on disk
keeps being used. As long as no release here has a build, the last release of
the original (IcyHenryT/TPM-rewrite) is used instead.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import TPM_REPO, TPM_UPSTREAM_REPO
from .fsutil import atomic_write, format_bytes, free_space
from .webhook import USER_AGENT

ENV_API = "NIJASC_TPM_RELEASE_API"  # test-suite only
ENV_UPSTREAM_API = "NIJASC_TPM_UPSTREAM_API"  # test-suite only


class Source:
    """One program published on GitHub Releases."""

    def __init__(self, repo: str, asset: str, env_api: str, listing: bool = False):
        self.repo = repo
        self.asset = asset
        self.env_api = env_api
        # listing: ask for the last releases instead of the newest one, and take the newest
        # that carries the program. A release whose build failed is then skipped.
        self.listing = listing
        self.prefix = "https://github.com/%s/releases/download/" % repo

    @property
    def test_mode(self) -> bool:
        return bool(os.environ.get(self.env_api))

    @property
    def api(self) -> str:
        return os.environ.get(self.env_api) or (
            "https://api.github.com/repos/%s/releases%s" % (self.repo, "?per_page=20" if self.listing else "/latest"))


TPM = Source(TPM_REPO, "TPM-rewrite-linux", ENV_API, listing=True)
TPM_UPSTREAM = Source(TPM_UPSTREAM_REPO, "TPM-rewrite-linux", ENV_UPSTREAM_API)

BINARY_RE = re.compile(r"^TPM-(\d{1,6}(?:\.\d{1,6}){0,3})-linux\Z")
_VERSION_RE = re.compile(r"^v?(\d{1,6}(?:\.\d{1,6}){0,3})\Z")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}\Z")

MAX_SIZE = 2 * 1024 ** 3
CHECK_INTERVAL = 10 * 60
CHUNK = 256 * 1024

Progress = Callable[[int, int], None]


class UpdateError(Exception):
    pass


class NoBuild(UpdateError):
    """The place asked has nothing to download: no release yet, or one without the program."""


class Release:
    def __init__(self, version: str, url: str, size: int, sha256: str = ""):
        self.version = version
        self.url = url
        self.size = size
        self.sha256 = sha256

    def to_dict(self) -> Dict[str, Any]:
        return {"version": self.version, "url": self.url, "size": self.size, "sha256": self.sha256}

    @classmethod
    def from_dict(cls, data: Dict[str, Any], source: "Optional[Source]" = None) -> "Release":
        release = cls(str(data["version"]), str(data["url"]), int(data["size"]), str(data.get("sha256") or ""))
        _check_release(release, source or TPM)
        return release


class Result:
    def __init__(self, path: Path, version: str, *, updated: bool = False, previous: str = "",
                 warning: str = ""):
        self.path = path
        self.version = version
        self.updated = updated
        self.previous = previous
        self.warning = warning


def _any_test_mode() -> bool:
    return any(key.startswith("NIJASC_TPM_") and key.endswith("_API") for key in os.environ)


def version_key(version: str) -> Tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _check_release(release: Release, source: Source) -> None:
    """Everything here came from the network: validate before it touches the disk."""
    if not _VERSION_RE.match(release.version):
        raise UpdateError("unexpected version name %r" % release.version)
    release.version = release.version.lstrip("v")
    if not (release.url.startswith(source.prefix) or (
            source.test_mode and release.url.startswith("http://127.0.0.1:"))):
        raise UpdateError("unexpected download address")
    if not 0 < release.size <= MAX_SIZE:
        raise UpdateError("unexpected download size (%s bytes)" % release.size)
    if release.sha256 and not _SHA256_RE.match(release.sha256):
        raise UpdateError("unexpected checksum format")


class _HttpsOnlyRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        if not newurl.lower().startswith("https://") and not (
                _any_test_mode() and newurl.startswith("http://127.0.0.1:")):
            raise UpdateError("refusing to follow a redirect to a non-HTTPS address")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_HttpsOnlyRedirects)


def _network_error(exc: BaseException) -> UpdateError:
    if isinstance(exc, urllib.error.HTTPError):
        exc.close()
        if exc.code in (403, 429):
            return UpdateError("GitHub is rate limiting this server right now (HTTP %d)" % exc.code)
        if exc.code == 404:
            return NoBuild("no release has been published there yet (HTTP 404)")
        return UpdateError("GitHub answered with HTTP %d" % exc.code)
    reason = getattr(exc, "reason", exc)
    return UpdateError("cannot reach GitHub: %s" % reason)


# -- what is on disk --------------------------------------------------------


def installed(home: Path) -> List[Tuple[str, Path]]:
    """TPM programs in ``home``, oldest first."""
    found: List[Tuple[str, Path]] = []
    try:
        names = os.listdir(str(home))
    except OSError:
        return found
    for name in names:
        match = BINARY_RE.match(name)
        path = Path(home) / name
        if match and path.is_file() and not path.is_symlink():
            found.append((match.group(1), path))
    found.sort(key=lambda item: version_key(item[0]))
    return found


def newest_installed(home: Path) -> Optional[Tuple[str, Path]]:
    found = installed(home)
    return found[-1] if found else None


def _read_cache(cache: Path) -> Dict[str, Any]:
    try:
        data = json.loads(Path(cache).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def cached_release(cache: Path, source: Source = TPM) -> Optional[Release]:
    data = _read_cache(cache).get("release")
    if not isinstance(data, dict):
        return None
    try:
        return Release.from_dict(data, source)
    except (UpdateError, KeyError, TypeError, ValueError):
        return None


# -- talking to GitHub ------------------------------------------------------


def fetch_latest(cache: Path, *, force: bool = False, timeout: float = 20.0,
                 source: Source = TPM, max_age: float = CHECK_INTERVAL) -> Release:
    """Return the newest release, asking GitHub at most every ``max_age`` seconds."""
    if os.environ.get("NIJASC_TPM_TEST_MODE") == "1" and not source.test_mode:
        raise UpdateError("looking for TPM releases is switched off in the test-suite")
    stored = _read_cache(cache)
    known = cached_release(cache, source)
    if stored.get("api") != source.api:
        stored, known = {}, None
    checked_at = stored.get("checked_at")
    if (not force and known is not None and isinstance(checked_at, (int, float))
            and 0 <= time.time() - checked_at < max_age):
        return known

    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    etag = stored.get("etag")
    if known is not None and isinstance(etag, str) and etag:
        headers["If-None-Match"] = etag
    request = urllib.request.Request(source.api, headers=headers)
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            body = response.read(5_000_000)
            new_etag = response.headers.get("ETag") or ""
    except urllib.error.HTTPError as exc:
        if exc.code == 304 and known is not None:
            exc.close()
            _write_cache(cache, known, str(etag), source)
            return known
        raise _network_error(exc) from None
    except UpdateError:
        raise
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
        raise _network_error(exc) from None

    try:
        payload = json.loads(body.decode("utf-8", "replace"))
        # One release, or a list of them with the newest first. Take the newest finished
        # release that carries the program: one whose build failed has no such download.
        entries = payload if isinstance(payload, list) else [payload]
        published = [entry for entry in entries if not entry.get("draft") and not entry.get("prerelease")]
        if isinstance(payload, list) and not published:
            raise NoBuild("no release has been published there yet")
        release = None
        for entry in published:
            asset = next((a for a in entry["assets"] if a.get("name") == source.asset), None)
            if asset is None:
                continue
            digest = str(asset.get("digest") or "")
            release = Release(
                str(entry["tag_name"]),
                str(asset["browser_download_url"]),
                int(asset["size"]),
                digest[7:].lower() if digest.lower().startswith("sha256:") else "",
            )
            break
        if release is None:
            raise NoBuild("%s has no download called %s" % (
                "none of the last releases" if isinstance(payload, list) else "the newest release", source.asset))
    except UpdateError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise UpdateError("GitHub sent an unexpected answer (%s)" % exc) from None
    _check_release(release, source)
    _write_cache(cache, release, new_etag, source)
    return release


def latest_tpm(cache: Path, *, force: bool = False) -> Release:
    """The newest TPM: the build from this repository, or the original's last release
    while there is no build here."""
    try:
        return fetch_latest(cache, force=force, source=TPM)
    except NoBuild:
        if TPM.test_mode and not TPM_UPSTREAM.test_mode:
            raise  # the test-suite never talks to the real GitHub
        fallback = Path(cache).with_name("upstream-" + Path(cache).name)
        return fetch_latest(fallback, force=force, source=TPM_UPSTREAM)


def _write_cache(cache: Path, release: Release, etag: str, source: Source = TPM) -> None:
    data = {"api": source.api, "etag": etag, "checked_at": time.time(), "release": release.to_dict()}
    with contextlib.suppress(OSError):
        atomic_write(Path(cache), json.dumps(data, indent=2), 0o600)


PROGRAM = "program"     # an ELF binary or a script
ARCHIVE = "archive"     # a gzip-compressed tar file
_MAGIC = {PROGRAM: (b"\x7fELF", b"#!"), ARCHIVE: (b"\x1f\x8b",)}


def _looks_like(kind: str, head: bytes) -> bool:
    return head.startswith(_MAGIC[kind])


def download(release: Release, home: Path, progress: Optional[Progress] = None,
             timeout: float = 60.0) -> Path:
    """Download and verify one TPM release; returns the path of the finished program."""
    name = "TPM-%s-linux" % release.version.lstrip("v")
    if not BINARY_RE.match(name):
        raise UpdateError("unexpected TPM version name %r" % release.version)
    source = TPM_UPSTREAM if release.url.startswith(TPM_UPSTREAM.prefix) else TPM
    return download_to(release, Path(home) / name, progress, timeout, source)


def download_to(release: Release, dest: Path, progress: Optional[Progress] = None,
                timeout: float = 60.0, source: Source = TPM, expect: str = PROGRAM) -> Path:
    """Download a release to ``dest``: size, checksum and file type are verified first."""
    _check_release(release, source)
    if not release.sha256:
        # Nothing to check the file against: it is not downloaded at all. GitHub publishes a
        # checksum for every file uploaded to a release since 2025.
        raise UpdateError("GitHub published no checksum for this file, so it cannot be checked; not using it")
    dest = Path(dest)
    home = dest.parent
    part = home / (".%s.part" % dest.name)

    space = free_space(home)
    if space is not None and space < release.size + 64 * 1024 * 1024:
        raise UpdateError(
            "not enough free disk space in %s: %s needed, only %s free"
            % (home, format_bytes(release.size), format_bytes(space))
        )

    request = urllib.request.Request(
        release.url, headers={"User-Agent": USER_AGENT, "Accept": "application/octet-stream"})
    digest = hashlib.sha256()
    received = 0
    head = b""
    with contextlib.suppress(FileNotFoundError):
        os.unlink(str(part))
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(part), flags, 0o600)
    except OSError as exc:
        raise UpdateError("cannot write to %s: %s" % (home, exc.strerror or exc)) from None
    try:
        with os.fdopen(fd, "wb") as out:
            try:
                with _OPENER.open(request, timeout=timeout) as response:
                    while True:
                        chunk = response.read(CHUNK)
                        if not chunk:
                            break
                        received += len(chunk)
                        if received > release.size or received > MAX_SIZE:
                            raise UpdateError("the download is larger than GitHub said it would be")
                        if len(head) < 4:
                            head += chunk[: 4 - len(head)]
                        digest.update(chunk)
                        out.write(chunk)
                        if progress is not None:
                            progress(received, release.size)
            except UpdateError:
                raise
            except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
                raise _network_error(exc) from None
            out.flush()
            with contextlib.suppress(OSError):
                os.fsync(out.fileno())
        if received != release.size:
            raise UpdateError(
                "the download was cut short (%s of %s)" % (format_bytes(received), format_bytes(release.size)))
        if digest.hexdigest() != release.sha256:
            raise UpdateError("the downloaded file does not match GitHub's checksum; not using it")
        if not _looks_like(expect, head):
            raise UpdateError("the downloaded file is not %s; not using it"
                              % ("a program" if expect == PROGRAM else "an archive"))
        os.chmod(str(part), 0o700)
        os.replace(str(part), str(dest))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(str(part))
        raise
    return dest


def cleanup(home: Path, keep: Path) -> None:
    """Remove older TPM programs and leftovers of interrupted downloads."""
    try:
        names = os.listdir(str(home))
    except OSError:
        return
    for name in names:
        path = Path(home) / name
        stale_part = name.startswith(".TPM-") and name.endswith("-linux.part")
        old_binary = bool(BINARY_RE.match(name)) and path != keep
        if (stale_part or old_binary) and path.is_file() and not path.is_symlink():
            with contextlib.suppress(OSError):
                path.unlink()


def ensure_binary(home: Path, cache: Path, *, auto_update: bool = True, force: bool = False,
                  progress: Optional[Progress] = None) -> Result:
    """Make sure a TPM program is present; update it when a newer one exists."""
    local = newest_installed(home)
    if local is not None and not auto_update and not force:
        return Result(local[1], local[0])
    try:
        release = latest_tpm(cache, force=force)
    except UpdateError as exc:
        if local is None:
            raise
        return Result(local[1], local[0], warning="could not check for TPM updates: %s" % exc)
    if local is not None and version_key(local[0]) >= version_key(release.version):
        _ensure_runnable(local[1])
        return Result(local[1], local[0])
    try:
        path = download(release, home, progress)
    except UpdateError as exc:
        if local is None:
            raise
        return Result(local[1], local[0], warning="could not download TPM %s: %s" % (release.version, exc))
    cleanup(home, path)
    return Result(path, release.version, updated=True, previous=local[0] if local else "")


def _ensure_runnable(path: Path) -> None:
    with contextlib.suppress(OSError):
        mode = os.stat(str(path)).st_mode
        if not mode & 0o100:
            os.chmod(str(path), (mode & 0o777) | 0o100)

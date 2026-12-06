"""Small filesystem and privilege helpers."""

from __future__ import annotations

import contextlib
import os
import pwd
import re
import stat
from pathlib import Path
from typing import Iterator, Optional, Tuple, Union


def atomic_write(path: Path, data: Union[str, bytes], mode: int = 0o600) -> None:
    """Write ``data`` to ``path`` so readers never see a half-written file.

    The temporary file is created with O_EXCL | O_NOFOLLOW, so a planted
    symlink cannot redirect the write somewhere else.
    """
    path = Path(path)
    payload = data.encode("utf-8") if isinstance(data, str) else data
    tmp = path.with_name(".%s.%d.tmp" % (path.name, os.getpid()))
    with contextlib.suppress(FileNotFoundError):
        os.unlink(tmp)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(tmp), flags, mode)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fchmod(handle.fileno(), mode)
            with contextlib.suppress(OSError):
                os.fsync(handle.fileno())
        os.replace(str(tmp), str(path))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def owner_of(path: Path) -> Optional[Tuple[int, int]]:
    try:
        info = os.stat(str(path))
    except OSError:
        return None
    return info.st_uid, info.st_gid


def username_of(uid: int) -> str:
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def _apply_identity_env(uid: int) -> None:
    try:
        entry = pwd.getpwuid(uid)
    except KeyError:
        return
    os.environ["HOME"] = entry.pw_dir
    os.environ["USER"] = entry.pw_name
    os.environ["LOGNAME"] = entry.pw_name


def drop_privileges(uid: int, gid: int) -> None:
    """Permanently become ``uid``/``gid``. A no-op unless running as root."""
    if os.geteuid() != 0 or uid == 0:
        return
    try:
        os.initgroups(pwd.getpwuid(uid).pw_name, gid)
    except KeyError:
        os.setgroups([gid])
    os.setgid(gid)
    os.setuid(uid)
    if os.getuid() != uid or os.geteuid() != uid:
        raise PermissionError("could not drop privileges to uid %d" % uid)
    _apply_identity_env(uid)


@contextlib.contextmanager
def as_user(uid: int, gid: int) -> Iterator[None]:
    """Temporarily act as ``uid``/``gid`` for file operations.

    Root uses this whenever it touches a folder owned by an unprivileged user,
    so a symlink planted in that folder can never trick root into writing
    somewhere the user could not write themselves.
    """
    if os.geteuid() != 0 or uid == 0:
        yield
        return
    saved_groups = os.getgroups()
    saved_env = {key: os.environ.get(key) for key in ("HOME", "USER", "LOGNAME")}
    os.setgroups([gid])
    os.setegid(gid)
    os.seteuid(uid)
    _apply_identity_env(uid)
    try:
        yield
    finally:
        os.seteuid(0)
        os.setegid(0)
        os.setgroups(saved_groups)
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


_WEBHOOK_RE = re.compile(
    r"(https?://[^\s/\"'`<>]*/api(?:/v\d+)?/webhooks/)(\d+)/([A-Za-z0-9._\-]+)", re.IGNORECASE
)


def mask_webhook(url: str) -> str:
    """Show enough of a webhook URL to recognise it without revealing the token."""
    if not url:
        return ""
    match = _WEBHOOK_RE.search(url)
    if not match:
        return "(set)"
    host = match.group(1).split("//", 1)[1].split("/", 1)[0]
    ident = match.group(2)
    return "%s/…/%s…/••••" % (host, ident[:6])


def redact(text: str, secrets: Tuple[str, ...] = ()) -> str:
    """Remove webhook tokens and other known secrets from text before it leaves the machine."""
    text = _WEBHOOK_RE.sub(lambda m: m.group(1) + m.group(2) + "/[hidden]", text)
    for secret in secrets:
        if secret and len(secret) >= 8:
            text = text.replace(secret, "[hidden]")
    return text


def free_space(path: Path) -> Optional[int]:
    probe = Path(path)
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        stats = os.statvfs(str(probe))
    except OSError:
        return None
    return stats.f_bavail * stats.f_frsize


def format_bytes(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(size) < 1024 or unit == "TB":
            return "%d %s" % (size, unit) if unit == "B" else "%.1f %s" % (size, unit)
        size /= 1024.0
    return "%.1f TB" % size


def read_regular(path: Union[str, Path], limit: int) -> Optional[bytes]:
    """What is in ``path``, if it is an ordinary file of at most ``limit`` bytes; None otherwise.

    For files another program writes (TPM's, which is somebody else's code). A link is not
    followed, a pipe is not waited for and a device is not read: asking a file for its size
    and then reading all of it trusts the size, and something that is no file has none.
    """
    try:
        handle = os.open(str(path), os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0))
    except OSError:
        return None
    try:
        info = os.fstat(handle)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            return None
        chunks = []
        size = 0
        while size <= limit:
            chunk = os.read(handle, min(1 << 16, limit + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        return b"".join(chunks) if size <= limit else None
    except OSError:
        return None
    finally:
        os.close(handle)

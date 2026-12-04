"""Minimal systemd notification support (sd_notify), stdlib only.

When started by systemd with Type=notify this tells it when the supervisor is
ready, what it is doing (shown by ``systemctl status``) and that it is still
alive (WatchdogSec). Outside systemd every call is a harmless no-op.
"""

from __future__ import annotations

import os
import socket
from typing import Optional


def notify(message: str) -> bool:
    address = os.environ.get("NOTIFY_SOCKET")
    if not address:
        return False
    try:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM | socket.SOCK_CLOEXEC)
    except OSError:
        return False
    try:
        if address[0] == "@":
            sock.sendto(message.encode("utf-8"), "\0" + address[1:])
        else:
            from pathlib import Path

            from .control import _usable_address

            with _usable_address(Path(address)) as usable:
                sock.sendto(message.encode("utf-8"), usable)
        return True
    except OSError:
        return False
    finally:
        sock.close()


def ready() -> bool:
    return notify("READY=1")


def stopping() -> bool:
    return notify("STOPPING=1")


def status(text: str) -> bool:
    return notify("STATUS=" + text.replace("\n", " ")[:200])


def watchdog_interval() -> Optional[float]:
    """Seconds between keep-alive pings systemd expects from us, if any."""
    raw = os.environ.get("WATCHDOG_USEC")
    if not raw:
        return None
    pid = os.environ.get("WATCHDOG_PID")
    if pid and pid != str(os.getpid()):
        return None
    try:
        usec = int(raw)
    except ValueError:
        return None
    if usec <= 0:
        return None
    return max(1.0, usec / 1_000_000 / 3)

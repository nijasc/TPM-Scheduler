"""How fast is everything between a flip and a purchase?

Four things decide how quickly the bot buys:

* connection - the network between this machine and Hypixel
* server     - how fast Hypixel's own server ticks (TPS; 20 is full speed)
* client     - this machine: how busy it is, and how promptly TPM gets to run
* coflnet    - how quickly Coflnet hands flips to this account

Some of it is measured here, from outside: a Minecraft server-list ping to
Hypixel, a TLS connection to Coflnet, the load of the machine and the CPU time
TPM uses. The rest is read from what TPM and Coflnet print: TPM's ``Stats``
line (TPS and timer lag), its purchase times, and Coflnet's answers to
``/cofl ping`` and ``/cofl delay``.

``assess`` turns a few minutes of samples into a verdict on which of the four
is holding the bot back. Its thresholds are rules of thumb, not physics.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import json
import os
import re
import ssl
import struct
import time
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Sequence, Tuple

from .fsutil import atomic_write

HYPIXEL = ("mc.hypixel.net", 25565)
COFLNET = ("sky.coflnet.com", 443)
ENV_HYPIXEL = "NIJASC_TPM_PING_TARGET"      # test-suite only: host:port of a stand-in
ENV_COFLNET = "NIJASC_TPM_COFL_TARGET"      # test-suite only: host:port, plain TCP

INTERVAL = 30.0             # seconds between samples
RECENT = 240                # samples kept at full detail (2 hours)
BUCKET = 300                # older history is kept as 5-minute averages ...
BUCKETS = 576               # ... for 48 hours
WINDOW = 600.0              # the verdict looks at the last 10 minutes
ASK_COFL_EVERY = 600.0      # how often Coflnet is asked for its own figures

GOOD, FAIR, SLOW, UNKNOWN = "good", "fair", "slow", "unknown"
AREAS = ("connection", "server", "client", "coflnet")

# Lines TPM and Coflnet print. Anchored like everything in detectors.py: chat from
# other players starts with the sender's name and cannot produce them.
_RE_STATS = re.compile(r"^\[TPM\] Stats ([A-Za-z0-9_]{1,16}) tps=(\?|\d{1,2}(?:\.\d{1,3})?) lag=(\d{1,6})\Z")
_RE_BUY = re.compile(r"^\[TPM\] Auction bought in (\d{1,6})ms\Z")
_RE_COFL_PING = re.compile(r"^\[Coflnet\]:?.*The time to receive flips is estimated to be (\d{1,6}(?:\.\d{1,3})?)ms")
_RE_COFL_DELAY = re.compile(r"^\[Coflnet\]:?.*You are currently delayed by (\d{1,4}(?:\.\d{1,3})?)s")
_COFL_NO_DELAY = "You are currently not delayed at all"

FIELDS = ("hypixel", "cofl", "load", "cpu", "mem", "tps", "lag", "buy", "cofl_ping", "cofl_delay")
MEGABYTE = 1024 * 1024


class NetError(Exception):
    pass


# -- measuring ----------------------------------------------------------------


def _varint(value: int) -> bytes:
    out = bytearray()
    value &= 0xFFFFFFFF
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _packet(body: bytes) -> bytes:
    return _varint(len(body)) + body


async def _read_packet(reader: asyncio.StreamReader, limit: int = 2_000_000) -> bytes:
    length = 0
    for shift in range(0, 35, 7):
        byte = (await reader.readexactly(1))[0]
        length |= (byte & 0x7F) << shift
        if not byte & 0x80:
            break
    else:
        raise NetError("malformed answer")
    if not 0 < length <= limit:
        raise NetError("malformed answer")
    return await reader.readexactly(length)


async def minecraft_ping(host: str, port: int = 25565, timeout: float = 6.0) -> float:
    """Round trip to a Minecraft server in milliseconds.

    This is the "server list ping" every Minecraft client sends for its server
    list: ask for the status, then send a ping packet and time its echo.
    """
    async def run() -> float:
        reader, writer = await asyncio.open_connection(host, port)
        try:
            handshake = b"\x00" + _varint(47) + _varint(len(host)) + host.encode("ascii", "replace") \
                + struct.pack(">H", port) + _varint(1)
            writer.write(_packet(handshake) + _packet(b"\x00"))
            await writer.drain()
            await _read_packet(reader)                       # the status; only the timing matters here
            payload = struct.pack(">q", int(time.time() * 1000))
            started = time.perf_counter()
            writer.write(_packet(b"\x01" + payload))
            await writer.drain()
            answer = await _read_packet(reader, 64)
            elapsed = (time.perf_counter() - started) * 1000.0
            if answer != b"\x01" + payload:
                raise NetError("unexpected answer")
            return elapsed
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    try:
        return await asyncio.wait_for(run(), timeout)
    except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, NetError) as exc:
        raise NetError(str(exc) or type(exc).__name__) from None


async def connect_time(host: str, port: int, *, tls: bool = True, timeout: float = 6.0) -> float:
    """Milliseconds to open a connection (including the TLS handshake)."""
    context = ssl.create_default_context() if tls else None
    started = time.perf_counter()
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port, ssl=context, server_hostname=host if tls else None), timeout)
    except (OSError, asyncio.TimeoutError, ssl.SSLError) as exc:
        raise NetError(str(exc) or type(exc).__name__) from None
    elapsed = (time.perf_counter() - started) * 1000.0
    writer.close()
    with contextlib.suppress(Exception):
        await asyncio.wait_for(writer.wait_closed(), 2)
    return elapsed


def _target(env: str, default: Tuple[str, int]) -> Optional[Tuple[str, int, bool]]:
    """(host, port, real) of what to measure; None = do not measure (tests without a stand-in)."""
    if os.environ.get("NIJASC_TPM_TEST_MODE") == "1":
        text = os.environ.get(env, "")
        host, _, port = text.rpartition(":")
        if not host or not port.isdigit():
            return None
        return host, int(port), False
    return default[0], default[1], True


def process_cpu_seconds(pid: int) -> Optional[float]:
    """CPU time a process has used so far, in seconds."""
    try:
        with open("/proc/%d/stat" % pid, "rb") as handle:
            fields = handle.read().rsplit(b") ", 1)[1].split()
        return (int(fields[11]) + int(fields[12])) / float(os.sysconf("SC_CLK_TCK"))
    except (OSError, IndexError, ValueError):
        return None


def process_memory(pid: int) -> Optional[int]:
    """The memory a process holds at this moment (what of it is really in the machine's
    memory, its "resident set"), in bytes. None where that cannot be read."""
    try:
        with open("/proc/%d/statm" % pid, "rb") as handle:
            return int(handle.read().split()[1]) * int(os.sysconf("SC_PAGE_SIZE"))
    except (OSError, IndexError, ValueError):
        return None


def machine_memory() -> Optional[int]:
    """How much memory this machine has, in bytes. None where it does not say."""
    try:
        total = int(os.sysconf("SC_PHYS_PAGES")) * int(os.sysconf("SC_PAGE_SIZE"))
    except (OSError, ValueError, AttributeError):
        return None
    return total if total > 0 else None


def memory_limit(megabytes: float) -> int:
    """The memory a TPM may hold before it is restarted, in bytes: what the setting says, and
    never more than half of what the machine has (on a small server the kernel would end
    TPM, or something else, long before a limit that suits a large one). 0: no limit."""
    if megabytes <= 0:
        return 0
    limit = int(megabytes * MEGABYTE)
    machine = machine_memory()
    return min(limit, machine // 2) if machine else limit


def load_per_core() -> Optional[float]:
    try:
        return os.getloadavg()[0] / float(os.cpu_count() or 1)
    except (OSError, AttributeError):
        return None


# -- judging ------------------------------------------------------------------


def _median(values: Sequence[float]) -> Optional[float]:
    ordered = sorted(values)
    if not ordered:
        return None
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2.0


def _level(value: Optional[float], fair: float, slow: float) -> str:
    if value is None:
        return UNKNOWN
    return SLOW if value >= slow else FAIR if value >= fair else GOOD


def _worst(levels: Sequence[str]) -> str:
    for level in (SLOW, FAIR, GOOD):
        if level in levels:
            return level
    return UNKNOWN


def _ms(value: float) -> str:
    return "%d ms" % round(value)


def assess(samples: Sequence[Dict[str, Any]], *, plan: str = "", failures: int = 0) -> Dict[str, Any]:
    """Which of the four areas is holding the bot back, judged from recent samples.

    ``failures`` is how many of those samples could not reach Hypixel at all.
    Returns {"areas": {name: {status, value, text}}, "bottleneck": name or None, "summary": text}.
    """
    def med(key: str) -> Optional[float]:
        return _median([float(s[key]) for s in samples if s.get(key) is not None])

    areas: Dict[str, Dict[str, Any]] = {}
    cost: Dict[str, float] = {}

    ping = med("hypixel")
    checks = len(samples)
    if ping is None:
        status = SLOW if checks and failures >= max(2, checks // 2) else UNKNOWN
        areas["connection"] = {
            "status": status, "value": "",
            "text": "Hypixel could not be reached from this machine." if status == SLOW
            else "Not measured yet."}
        cost["connection"] = 1000.0 if status == SLOW else 0.0
    else:
        status = _level(ping, 70, 140)
        lost = failures >= max(2, checks // 4)
        if lost and status == GOOD:
            status = FAIR
        text = {GOOD: "A short way to Hypixel.", FAIR: "A noticeable way to Hypixel. Every click travels it twice.",
                SLOW: "The connection to Hypixel is slow. A server closer to Hypixel (US East) would buy faster."}[status]
        if lost:
            text += " %d of the last %d checks did not get through." % (failures, checks)
        areas["connection"] = {"status": status, "value": _ms(ping), "text": text}
        cost["connection"] = 2 * ping

    tps = med("tps")
    if tps is None:
        areas["server"] = {"status": UNKNOWN, "value": "",
                           "text": "TPM reports the server's speed once it is online (TPM 2.1 and newer)."}
        cost["server"] = 0.0
    else:
        status = SLOW if tps < 18.0 else FAIR if tps < 19.5 else GOOD
        text = {GOOD: "Hypixel's server runs at full speed.", FAIR: "Hypixel's server is a little behind.",
                SLOW: "Hypixel's server is lagging. Nothing on your side can change that; it passes."}[status]
        areas["server"] = {"status": status, "value": "%.1f TPS" % tps, "text": text}
        cost["server"] = max(0.0, 1000.0 / max(tps, 1.0) - 50.0) * 2

    load, cpu, lag, mem = med("load"), med("cpu"), med("lag"), med("mem")
    levels = [_level(load, 0.8, 1.2), _level(cpu, 70, 95), _level(lag, 15, 50)]
    status = _worst(levels)
    parts = []
    if lag is not None:
        parts.append("TPM's timers run %s late" % _ms(lag))
    if cpu is not None:
        parts.append("TPM uses %d%% of a CPU core" % round(cpu))
    if mem is not None:
        parts.append("%d MB of memory" % round(mem))
    if load is not None:
        parts.append("load %.2f per core" % load)
    text = {GOOD: "This machine keeps up easily.", FAIR: "This machine is fairly busy.",
            SLOW: "This machine is too busy: TPM has to wait for the CPU.", UNKNOWN: "Not measured yet."}[status]
    areas["client"] = {"status": status, "value": _ms(lag) if lag is not None else
                       ("%d%% CPU" % round(cpu) if cpu is not None else ""),
                       "text": text + (" (%s)" % ", ".join(parts) if parts else "")}
    cost["client"] = (lag or 0.0) + (200.0 if _level(load, 0.8, 1.2) == SLOW else 0.0)

    delay, cofl_ping, cofl = med("cofl_delay"), med("cofl_ping"), med("cofl")
    free = plan.strip().lower() == "free"
    levels = [_level(delay, 0.05, 1.0), _level(cofl_ping if cofl_ping is not None else cofl, 80, 200)]
    if free:
        levels.append(SLOW)
    status = _worst(levels)
    shown = cofl_ping if cofl_ping is not None else cofl
    if free:
        text = "This account uses Coflnet's free flip finder, which gets flips later than the paid plans."
    elif delay is not None and delay >= 0.05:
        text = "Coflnet holds this account's flips back by %.1f s." % delay
    elif status == SLOW:
        text = "Flips take long to arrive from Coflnet."
    elif status == UNKNOWN:
        text = "Not measured yet."
    else:
        text = "Flips arrive from Coflnet quickly." if status == GOOD else "Flips take a moment to arrive from Coflnet."
    if cofl_ping is None and cofl is not None and not free:
        text += " (Measured: the connection to Coflnet. Coflnet's own figure appears when TPM is online.)"
    areas["coflnet"] = {"status": status, "value": _ms(shown) if shown is not None else "", "text": text}
    cost["coflnet"] = (delay or 0.0) * 1000.0 + (shown or 0.0) + (3000.0 if free else 0.0)

    order = {SLOW: 2, FAIR: 1, GOOD: 0, UNKNOWN: -1}
    worst = max(AREAS, key=lambda name: (order[areas[name]["status"]], cost[name]))
    names = {"connection": "the connection to Hypixel", "server": "Hypixel's server",
             "client": "this machine", "coflnet": "Coflnet"}
    level = areas[worst]["status"]
    if level in (SLOW, FAIR):
        bottleneck: Optional[str] = worst
        summary = "%s is what slows the bot down %s." % (
            names[worst][0].upper() + names[worst][1:], "most" if level == SLOW else "most, though not by much")
    elif all(area["status"] == UNKNOWN for area in areas.values()):
        bottleneck, summary = None, "Nothing has been measured yet."
    else:
        bottleneck, summary = None, "Nothing is holding the bot back right now."
    return {"areas": areas, "bottleneck": bottleneck, "summary": summary}


# -- collecting ---------------------------------------------------------------


class Monitor:
    """Takes a sample every INTERVAL seconds and remembers them."""

    def __init__(self, path: Optional[Path] = None, interval: float = INTERVAL):
        self.path = path
        self.interval = interval
        self.recent: Deque[Dict[str, Any]] = collections.deque(maxlen=RECENT)
        self.buckets: Deque[Dict[str, Any]] = collections.deque(maxlen=BUCKETS)
        self.errors = {"hypixel": "", "cofl": ""}
        self._pending: Dict[str, List[float]] = {"tps": [], "lag": [], "buy": []}
        self._cofl_ping: Optional[float] = None
        self._cofl_delay: Optional[float] = None
        self._cpu: Optional[Tuple[int, float, float]] = None      # pid, cpu seconds, when
        self._bucket: List[Dict[str, Any]] = []
        self._saved_at = 0.0
        self._load()

    # -- what TPM and Coflnet print ---------------------------------------

    def feed(self, line: str) -> str:
        """Look at one cleaned console line. Returns "telemetry" for TPM's own
        statistics line (which is machine data and not shown), else ""."""
        if line.startswith("[TPM] "):
            match = _RE_STATS.match(line)
            if match:
                if match.group(2) != "?":
                    self._pending["tps"].append(min(20.0, float(match.group(2))))
                self._pending["lag"].append(float(match.group(3)))
                return "telemetry"
            match = _RE_BUY.match(line)
            if match:
                self._pending["buy"].append(float(match.group(1)))
        elif line.startswith("[Coflnet]"):
            match = _RE_COFL_PING.match(line)
            if match:
                self._cofl_ping = float(match.group(1))
                return ""
            match = _RE_COFL_DELAY.match(line)
            if match:
                self._cofl_delay = float(match.group(1))
            elif _COFL_NO_DELAY in line:
                self._cofl_delay = 0.0
        return ""

    def clear(self) -> None:
        """Forget what was measured."""
        self.recent.clear()
        self.buckets.clear()
        self._bucket = []
        self.errors = {"hypixel": "", "cofl": ""}
        self.save()

    def reset_run(self) -> None:
        """TPM was restarted: what Coflnet said about the old connection no longer holds."""
        self._cofl_ping = None
        self._cofl_delay = None
        self._pending = {"tps": [], "lag": [], "buy": []}
        self._cpu = None

    # -- one sample -------------------------------------------------------

    async def sample(self, pid: Optional[int] = None, *, network: bool = True) -> Dict[str, Any]:
        """Take one sample. ``pid`` is TPM's process while it runs; ``network=False``
        skips the checks that contact Hypixel and Coflnet."""
        entry: Dict[str, Any] = {"t": time.time()}
        for key in FIELDS:
            entry[key] = None

        async def probe(key: str, env: str, default: Tuple[str, int], minecraft: bool) -> None:
            target = _target(env, default)
            if target is None:
                return
            host, port, real = target
            try:
                if minecraft:
                    entry[key] = round(await minecraft_ping(host, port), 1)
                else:
                    entry[key] = round(await connect_time(host, port, tls=real), 1)
                self.errors[key] = ""
            except NetError as exc:
                self.errors[key] = str(exc)[:200]

        if network:
            await asyncio.gather(probe("hypixel", ENV_HYPIXEL, HYPIXEL, True),
                                 probe("cofl", ENV_COFLNET, COFLNET, False))

        load = load_per_core()
        entry["load"] = round(load, 3) if load is not None else None
        now = time.monotonic()
        used = process_cpu_seconds(pid) if pid else None
        if pid and used is not None:
            if self._cpu is not None and self._cpu[0] == pid and now > self._cpu[2]:
                entry["cpu"] = round(max(0.0, used - self._cpu[1]) / (now - self._cpu[2]) * 100.0, 1)
            self._cpu = (pid, used, now)
        else:
            self._cpu = None
        held = process_memory(pid) if pid else None
        if held is not None:
            entry["mem"] = round(held / MEGABYTE, 1)

        pending, self._pending = self._pending, {"tps": [], "lag": [], "buy": []}
        if pending["tps"]:
            entry["tps"] = round(min(pending["tps"]), 2)          # the slowest account's server
        if pending["lag"]:
            entry["lag"] = round(max(pending["lag"]), 1)
        buy = _median(pending["buy"])
        if buy is not None:
            entry["buy"] = round(buy, 1)
        if pid:
            entry["cofl_ping"] = self._cofl_ping
            entry["cofl_delay"] = self._cofl_delay

        self.recent.append(entry)
        self._bucket.append(entry)
        if entry["t"] - self._bucket[0]["t"] >= BUCKET:
            self._close_bucket()
        return entry

    def _close_bucket(self) -> None:
        samples, self._bucket = self._bucket, []
        if not samples:
            return
        merged: Dict[str, Any] = {"t": samples[len(samples) // 2]["t"]}
        for key in FIELDS:
            values = [float(s[key]) for s in samples if s.get(key) is not None]
            merged[key] = round(sum(values) / len(values), 2) if values else None
        self.buckets.append(merged)
        self.save()

    # -- keeping history across restarts ----------------------------------

    def _load(self) -> None:
        if self.path is None:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        items = data.get("buckets") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return
        oldest = time.time() - BUCKET * BUCKETS
        for item in items[-BUCKETS:]:
            if not isinstance(item, dict):
                continue
            stamp = item.get("t")
            if isinstance(stamp, bool) or not isinstance(stamp, (int, float)) or not oldest <= stamp <= time.time() + 60:
                continue
            clean: Dict[str, Any] = {"t": float(stamp)}
            for key in FIELDS:
                value = item.get(key)
                ok = isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 1e7
                clean[key] = float(value) if ok else None
            self.buckets.append(clean)

    def save(self) -> None:
        if self.path is None:
            return
        with contextlib.suppress(OSError):
            atomic_write(self.path, json.dumps({"buckets": list(self.buckets)}), 0o600)

    # -- for the dashboard ------------------------------------------------

    def view(self, *, plan: str = "", enabled: bool = True) -> Dict[str, Any]:
        cutoff = time.time() - WINDOW
        window = [sample for sample in self.recent if sample["t"] >= cutoff]
        measuring = _target(ENV_HYPIXEL, HYPIXEL) is not None
        failures = sum(1 for sample in window if sample["hypixel"] is None) if measuring else 0
        return {
            "enabled": enabled,
            "interval": self.interval,
            "now": dict(self.recent[-1]) if self.recent else None,
            "recent": [dict(sample) for sample in self.recent],
            "day": [dict(bucket) for bucket in self.buckets][-288:],
            "verdict": assess(window, plan=plan, failures=failures),
            "errors": dict(self.errors),
        }

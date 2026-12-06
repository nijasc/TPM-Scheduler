"""How long an account was really flipping, and what that earned per hour.

"Online" is not "flipping": after logging in, a bot spends a while in the lobby and on
its way to the island, it is sent back to the lobby now and then, and it gets no flips
while its connection to Coflnet is down. TPM knows when it is where it flips and
connected, and says so the moment that changes:

    [TPM] Flipping <account> on
    [TPM] Flipping <account> off

The clock here turns those moments into spans of time and keeps them, so that "flipped
for 5h 12m today" is what happened, to the second, and not an estimate from samples.

What that time earned is read off the account's worth (worth.py: the purse plus
everything on the auction house): the worth at the end of a period minus the worth at
its start, divided by the flipping time in between.
"""

from __future__ import annotations

import contextlib
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .fsutil import atomic_write

# Anchored like everything the scheduler reads from the console: a line of chat from
# another player starts with that player's name and cannot produce this.
_LINE = re.compile(r"^\[TPM\] Flipping ([A-Za-z0-9_]{1,16}) (on|off)\Z")

KEEP = 90 * 86400.0         # spans older than this are forgotten
MAX_SPANS = 20000
SPANS = (("today", "Today"), ("7d", "7 days"), ("30d", "30 days"))

Span = Tuple[float, float]


def parse(line: str) -> Optional[Tuple[str, bool]]:
    """(account, flipping) if ``line`` is TPM saying that it started or stopped flipping."""
    match = _LINE.match(line)
    if not match:
        return None
    return match.group(1), match.group(2) == "on"


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or not 0 < value < 4 * 10 ** 9:
        return None
    return float(value)


class FlipClock:
    """The spans of time in which one account was flipping."""

    def __init__(self, path: Optional[Path] = None):
        self.path = path
        self.spans: List[List[float]] = []          # finished: [start, end], oldest first
        self.since: Optional[float] = None          # the start of the span that is running
        self._load()

    @property
    def flipping(self) -> bool:
        return self.since is not None

    # -- keeping it across restarts ---------------------------------------

    def _load(self) -> None:
        if self.path is None:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        rows = data.get("spans") if isinstance(data.get("spans"), list) else []
        # A span that was still running when the scheduler went away without saying goodbye
        # ended, as far as anybody knows, when it was last seen running.
        left_open = data.get("open")
        if isinstance(left_open, list):
            rows = rows + [left_open]
        last = 0.0
        for row in rows[-MAX_SPANS:]:
            if not isinstance(row, list) or len(row) != 2:
                continue
            start, end = _number(row[0]), _number(row[1])
            if start is None or end is None or end <= start or start < last:
                continue
            self.spans.append([start, end])
            last = end

    def save(self, now: Optional[float] = None) -> None:
        if self.path is None:
            return
        now = time.time() if now is None else now
        running = [self.since, max(now, self.since)] if self.since is not None else None
        with contextlib.suppress(OSError):
            atomic_write(self.path, json.dumps({"spans": self.spans, "open": running}), 0o600)

    # -- the clock ----------------------------------------------------------

    def set(self, flipping: bool, now: Optional[float] = None) -> bool:
        """Say whether the account is flipping right now. True if that was news."""
        now = time.time() if now is None else now
        if flipping == self.flipping:
            return False
        if flipping:
            # never before the end of what is already written down (a clock set back)
            self.since = max(now, self.spans[-1][1]) if self.spans else now
        else:
            if now > self.since:  # type: ignore[operator]
                self.spans.append([self.since, now])  # type: ignore[list-item]
            self.since = None
            self._forget(now)
        self.save(now)
        return True

    def clear(self, now: Optional[float] = None) -> None:
        """Forget the time that was counted. A clock that is running keeps running, from now."""
        now = time.time() if now is None else now
        self.spans = []
        if self.since is not None:
            self.since = now
        self.save(now)

    def beat(self, now: Optional[float] = None) -> None:
        """Called every few seconds while running: write down that it still is, so that a
        scheduler that dies loses seconds and not the whole span."""
        if self.since is not None:
            self.save(now)

    def _forget(self, now: float) -> None:
        cutoff = now - KEEP
        if self.spans and self.spans[0][1] < cutoff:
            self.spans = [span for span in self.spans if span[1] >= cutoff]
        if len(self.spans) > MAX_SPANS:
            self.spans = self.spans[-MAX_SPANS:]

    # -- reading it ---------------------------------------------------------

    def pieces(self, start: float, end: float, now: Optional[float] = None) -> List[Span]:
        """The parts of [start, end] in which the account was flipping, oldest first."""
        now = time.time() if now is None else now
        found: List[Span] = []
        spans: List[Sequence[float]] = list(self.spans)
        if self.since is not None and now > self.since:
            spans.append((self.since, now))
        for begin, finish in spans:
            low, high = max(begin, start), min(finish, end)
            if high > low:
                found.append((low, high))
        return found

    def seconds(self, start: float, end: float, now: Optional[float] = None) -> float:
        """How long the account was flipping between ``start`` and ``end``."""
        return sum(high - low for low, high in self.pieces(start, end, now))


def together(clocks: Sequence[FlipClock], start: float, end: float, now: Optional[float] = None) -> float:
    """How long at least one of several accounts was flipping between ``start`` and ``end``:
    the time the bots were at work, counted once however many of them were."""
    now = time.time() if now is None else now
    pieces = sorted(piece for clock in clocks for piece in clock.pieces(start, end, now))
    total, reach = 0.0, start
    for low, high in pieces:
        low = max(low, reach)
        if high > low:
            total += high - low
            reach = high
    return total


def span_start(span: str, now: Optional[float] = None) -> float:
    """Where a period begins: "today" at midnight (local time), the others so many days back."""
    now = time.time() if now is None else now
    if span == "7d":
        return now - 7 * 86400.0
    if span == "30d":
        return now - 30 * 86400.0
    today = time.localtime(now)
    return time.mktime((today.tm_year, today.tm_mon, today.tm_mday, 0, 0, 0, 0, 0, -1))


def view(clocks: Sequence[FlipClock], samples: Sequence[Dict[str, Any]], live: Optional[int], span: str,
         now: Optional[float] = None) -> Dict[str, Any]:
    """What the dashboard shows about one period: how long the account (or, with several
    clocks, at least one of the accounts) was flipping, what it was worth at the start and
    at the end, and what that makes per hour of flipping.

    ``samples`` is the worth over time (worth.History.samples, or worth.combined for several
    accounts), ``live`` the worth right now where it is known.
    """
    now = time.time() if now is None else now
    if span not in dict(SPANS):
        span = SPANS[0][0]
    since = span_start(span, now)

    # The worth along the period: what was written down in it, with what it was when the
    # period began in front (the last value from before) and what it is now behind.
    points: List[Dict[str, Any]] = []
    before = None
    for sample in samples:
        if sample["t"] < since:
            before = sample
        elif sample["t"] <= now:
            points.append({"t": sample["t"], "total": sample["total"]})
    if before is not None:
        points.insert(0, {"t": since, "total": before["total"]})
    if live is not None and (not points or now - points[-1]["t"] >= 1):
        points.append({"t": now, "total": int(live)})

    result: Dict[str, Any] = {
        "span": span,
        "since": since,
        "now": now,
        "flipping": any(clock.flipping for clock in clocks),
        "seconds": round(together(clocks, since, now, now), 1),      # flipping time in the whole period
        "points": points,
        "start": None, "end": None, "profit": None, "per_hour": None, "measured": 0.0,
    }
    if len(points) >= 2:
        start, end = points[0], points[-1]
        measured = together(clocks, start["t"], end["t"], now)
        result.update(start=start, end=end, profit=end["total"] - start["total"], measured=round(measured, 1))
        # Per hour of flipping between exactly those two points. Under ten minutes of it
        # a rate would be noise: a single sale would read as millions per hour.
        if measured >= 600:
            result["per_hour"] = round((end["total"] - start["total"]) / (measured / 3600.0))
    return result

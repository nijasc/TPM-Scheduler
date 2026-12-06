"""What the accounts are worth, over time.

The total worth the dashboard shows is written down every ten minutes while a bot is
online: the purse, everything on the auction house at its asking price, the coins that are
bid, and what the bot bought and has not listed yet at what it cost (panel.totals). What
else lies in the inventory is kept next to it but is not part of the sum. Two days are kept at that
resolution, after that one sample an hour for ninety days. The Overview draws them
as a line: a bot that buys a lot and sells little shows up there long before the
purse runs dry.

A sample is only written down once TPM has read both the purse and the auction house
(panel.loaded): until then the sum is too low by what is not known yet, and a line through
such numbers dips to nothing and back with every restart.
"""

from __future__ import annotations

import contextlib
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import panel
from .fsutil import atomic_write

EVERY = 600.0             # seconds between two samples
FINE_FOR = 48 * 3600.0    # every sample is kept this long ...
COARSE = 3600             # ... then the first of each hour ...
KEEP = 90 * 86400.0       # ... for this long
MAX_SAMPLES = 4000
MAX_COINS = 10 ** 14

FIELDS = ("total", "purse", "auctions", "inventory")
NEAR = 6 * 3600           # how far around a doubtful old sample to look for a sound one


def _coins(value: Any) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or not 0 <= value <= MAX_COINS:
        return None
    return int(value)


def sound(samples: Sequence[Dict[str, int]]) -> List[Dict[str, int]]:
    """``samples`` without those that were written down before everything was read.

    Versions up to 2.13 wrote a sample as soon as TPM had read anything: one with nothing in
    it while the purse was not read yet, and one without the auctions until the auction house
    had been looked at. Such a sample is recognised by what is missing: a part (purse or
    auctions) that is exactly zero while the nearest samples around it have it, without the
    other part having grown by anything like it. (Auctions that all sold show up in the purse;
    a purse that was all spent shows up in the auctions.)
    """
    kept: List[Dict[str, int]] = []
    for index, sample in enumerate(samples):
        if sample["total"] <= 0:
            continue
        doubtful = False
        for part, other in (("auctions", "purse"), ("purse", "auctions")):
            if sample[part] != 0:
                continue
            around = []
            for step in (-1, 1):
                at = index + step
                while 0 <= at < len(samples) and abs(samples[at]["t"] - sample["t"]) <= NEAR:
                    if samples[at][part] > 0:
                        around.append(samples[at])
                        break
                    at += step
            if around and all(sample[other] - near[other] < near[part] / 2 for near in around):
                doubtful = True
        if not doubtful:
            kept.append(sample)
    return kept


class History:
    def __init__(self, path: Optional[Path] = None):
        self.path = path
        # Oldest first: {"t": seconds, "total": .., "purse": .., "auctions": .., "inventory": ..}
        self.samples: List[Dict[str, int]] = []
        self._load()

    def _load(self) -> None:
        if self.path is None:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        rows = data.get("samples") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            return
        last = 0
        for row in rows[-MAX_SAMPLES:]:
            if not isinstance(row, dict):
                continue
            stamp = _coins(row.get("t"))
            values = {key: _coins(row.get(key)) for key in FIELDS}
            if stamp is None or stamp <= last or stamp > 4 * 10 ** 9 or any(value is None for value in values.values()):
                continue
            last = stamp
            # The sum is purse plus auctions. Samples written by 2.5 and 2.6 had the
            # inventory in it as well; working it out again keeps the line in one piece.
            values["total"] = values["purse"] + values["auctions"]  # type: ignore[operator]
            self.samples.append({"t": stamp, **values})  # type: ignore[arg-type]
        # What older versions wrote down too early is taken out, once.
        if data.get("sound") != 1:
            self.samples = sound(self.samples)
            self.save()

    def save(self) -> None:
        if self.path is None:
            return
        with contextlib.suppress(OSError):
            atomic_write(self.path, json.dumps({"samples": self.samples, "sound": 1}), 0o600)

    def add(self, totals: Dict[str, Any], now: Optional[float] = None) -> bool:
        """Write down the sums of panel.overview() if it is time for a sample. True if it did.

        The caller makes sure that the sums are whole (panel.loaded); here a sum without a
        purse or without the auctions' three parts is turned down as well."""
        now = time.time() if now is None else now
        if self.samples and now - self.samples[-1]["t"] < EVERY:
            return False            # also when the clock was set back
        purse = _coins(totals.get("purse"))
        parts = [_coins(totals.get(key)) for key in ("listed", "sold", "expired")]
        if purse is None or any(part is None for part in parts):
            return False            # not all of it is known: no sample rather than one that is too low
        # Everything that is the account's and not in its purse: what is asked for its own
        # auctions, the coins it bid on other people's (out of the purse until the auction is
        # claimed), and what the bot bought and has not listed yet, at what it cost.
        auctions = sum(part or 0 for part in parts) + (_coins(totals.get("bid_coins")) or 0) + (_coins(totals.get("stock")) or 0)
        sample = {"t": int(now), "total": purse + auctions, "purse": purse,
                  "auctions": auctions, "inventory": _coins(totals.get("inventory")) or 0}
        self.samples.append(sample)  # type: ignore[arg-type]
        self._thin(now)
        self.save()
        return True

    def clear(self) -> None:
        """Forget what was written down: the next sample is where the line starts."""
        self.samples = []
        self.save()

    def _thin(self, now: float) -> None:
        kept: List[Dict[str, int]] = []
        hour = None
        for sample in self.samples:
            age = now - sample["t"]
            if age > KEEP:
                continue
            if age > FINE_FOR:
                bucket = sample["t"] // COARSE
                if bucket == hour:
                    continue
                hour = bucket
            kept.append(sample)
        self.samples = kept[-MAX_SAMPLES:]

    def view(self) -> Dict[str, Any]:
        return {"samples": list(self.samples), "every": EVERY, "fine_for": FINE_FOR}


def combined(histories: Sequence[History]) -> List[Dict[str, int]]:
    """What several accounts were worth together, over time.

    Each account is written down at its own moments. At every such moment the sum takes the
    others with what they had last. An account that had nothing written down yet counts with
    what it had when it first was: an account that is added later did not earn its coins at
    that moment, and the line must not say so. Samples that fall into the same minute are
    one point.
    """
    histories = [history for history in histories if history.samples]
    events = sorted((sample["t"], index) for index, history in enumerate(histories)
                    for sample in history.samples)
    positions = [0] * len(histories)
    latest: Dict[int, Dict[str, int]] = {index: history.samples[0] for index, history in enumerate(histories)}
    points: List[Dict[str, int]] = []
    for stamp, index in events:
        latest[index] = histories[index].samples[positions[index]]
        positions[index] += 1
        point = {"t": stamp}
        for key in FIELDS:
            point[key] = sum(sample[key] for sample in latest.values())
        if points and stamp - points[-1]["t"] < 60:
            points[-1] = dict(point, t=points[-1]["t"])
        else:
            points.append(point)
    return points[-MAX_SAMPLES:]


def live_total(pairs: Sequence[Tuple[History, Dict[str, Any]]]) -> Optional[int]:
    """What the accounts are worth right now, to end the line of what they were worth with.
    ``pairs`` has each account's history and what TPM wrote down about it (panel.overview).
    None where no bot is there to say, or has not read all of it yet.

    With several accounts the line is the one combined() draws, and what ends it has to be made
    of the same accounts: one that has nothing written down yet is not in that line (a minute
    after it was added, or with its history reset), and counting it here would show all it has
    as profit. And one whose bot is away right now counts with what was written down last,
    not with nothing: that would show all it has as a loss.
    """
    if len(pairs) == 1:
        view = pairs[0][1]
        return view["totals"]["total"] if panel.loaded(view) else None
    total, anybody = 0, False
    for history, view in pairs:
        if not history.samples:
            continue
        if panel.loaded(view):
            total += view["totals"]["total"]
            anybody = True
        else:
            total += history.samples[-1]["total"]
    return total if anybody else None

"""What the accounts are worth, over time.

The total worth the dashboard shows (the purse plus everything on the auction house at
its asking price) is written down every ten minutes while a bot is online. What lies
in the inventory is kept next to it but is not part of the sum. Two days are kept at that
resolution, after that one sample an hour for ninety days. The Overview draws them
as a line: a bot that buys a lot and sells little shows up there long before the
purse runs dry.
"""

from __future__ import annotations

import contextlib
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .fsutil import atomic_write

EVERY = 600.0             # seconds between two samples
FINE_FOR = 48 * 3600.0    # every sample is kept this long ...
COARSE = 3600             # ... then the first of each hour ...
KEEP = 90 * 86400.0       # ... for this long
MAX_SAMPLES = 4000
MAX_COINS = 10 ** 14

FIELDS = ("total", "purse", "auctions", "inventory")


def _coins(value: Any) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or not 0 <= value <= MAX_COINS:
        return None
    return int(value)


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

    def save(self) -> None:
        if self.path is None:
            return
        with contextlib.suppress(OSError):
            atomic_write(self.path, json.dumps({"samples": self.samples}), 0o600)

    def add(self, totals: Dict[str, Any], now: Optional[float] = None) -> bool:
        """Write down the sums of panel.overview() if it is time for a sample. True if it did."""
        now = time.time() if now is None else now
        if self.samples and now - self.samples[-1]["t"] < EVERY:
            return False            # also when the clock was set back
        purse = _coins(totals.get("purse"))
        parts = [_coins(totals.get(key)) for key in ("listed", "sold", "expired")]
        if purse is None and all(part is None for part in parts):
            return False            # nothing is known: no sample rather than a zero
        auctions = sum(part or 0 for part in parts)
        sample = {"t": int(now), "total": (purse or 0) + auctions, "purse": purse or 0,
                  "auctions": auctions, "inventory": _coins(totals.get("inventory")) or 0}
        self.samples.append(sample)  # type: ignore[arg-type]
        self._thin(now)
        self.save()
        return True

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
    others with what they had last; an account that had nothing written down yet does not
    count, so the line steps up when an account is added. Samples that fall into the same
    minute are one point.
    """
    events = sorted((sample["t"], index) for index, history in enumerate(histories)
                    for sample in history.samples)
    positions = [0] * len(histories)
    latest: Dict[int, Dict[str, int]] = {}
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

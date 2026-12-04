"""What the accounts are worth, over time.

The sum the Items tab shows (purse + auctions + inventory at Coflnet's prices) is
written down every ten minutes while a bot is online. Two days are kept at that
resolution, after that one sample an hour for ninety days. The Overview draws them
as a line: a bot that buys a lot and sells little shows up there long before the
purse runs dry.
"""

from __future__ import annotations

import contextlib
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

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
        auctions = sum(_coins(totals.get(key)) or 0 for key in ("listed", "sold", "expired"))
        sample = {"t": int(now), "total": _coins(totals.get("total")), "purse": _coins(totals.get("purse")) or 0,
                  "auctions": auctions, "inventory": _coins(totals.get("inventory")) or 0}
        if sample["total"] is None:
            return False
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

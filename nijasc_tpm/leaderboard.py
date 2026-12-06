"""The leaderboard: the best of what was flipped.

The statistics (stats.py) count what was bought and sold and what that earned, day by day.
A ranking needs more than sums. For every sale whose real profit is known (an item the bot
bought and listed itself) this keeps:

  - the most profitable flips: the ten best of each day, and the ten best there ever were
  - the quickest flip that made a profit, the same way
  - what each item came to: how often it was sold, what that earned, how long it lay
  - what each day came to, for two years: the best day is found there

A day's ranking is kept for a month, so the page can ask for today, a week or a month;
"all" is everything since counting began (or since the statistics were last reset).

The notes are the scheduler's own file (leaderboard.json, next to stats.json). They are
read with the same care as anything else that comes from a disk: a part that is not what
it should be is left out, and is never the reason the bot does not start.
"""

from __future__ import annotations

import contextlib
import datetime
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .fsutil import atomic_write, read_regular

DAYS = 30               # a day's ranking is kept this long
TOTAL_DAYS = 730        # ... and what a day came to, this long
TOP = 10                # how many flips a ranking holds
ITEMS_A_DAY = 120       # how many different items one day keeps; the ones sold least go first
ITEMS = 400             # ... and how many the ranking over everything keeps
SHOWN = 10              # how many items a view names
SAVE_EVERY = 120.0      # the file is written this often at most (and when the scheduler stops)
MAX_BYTES = 4 * 1024 * 1024
MAX_COINS = 10 ** 13
SPANS = {"today": 1, "7d": 7, "30d": DAYS, "all": 0}

_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}\Z")
_TAG = re.compile(r"^[A-Z0-9_:\-]{1,60}\Z")
_AUCTION = re.compile(r"^[0-9a-f]{32}\Z")
_FINDER = re.compile(r"^[A-Za-z0-9_]{1,24}\Z")
_NAME = re.compile(r"^[A-Za-z0-9_]{1,16}\Z")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f  ]")
# What a day (or all of them) came to: sales, sales with a profit, the profit, what the
# items cost, what they sold for, the seconds they lay between buying and selling, and of
# how many sales that time is known (the average is over those).
_SUMS = ("sold", "won", "profit", "paid", "earned", "held", "timed")
_SUM_LIMITS = ((0, 10 ** 12), (0, 10 ** 12), (-10 ** 17, 10 ** 17), (0, 10 ** 17), (0, 10 ** 17), (0, 10 ** 17), (0, 10 ** 12))
# What an item came to: sales, the profit, the seconds it lay, the best single sale, and of
# how many sales the time is known.
_ITEM_LIMITS = ((1, 10 ** 12), (-10 ** 17, 10 ** 17), (0, 10 ** 17), (-MAX_COINS, MAX_COINS), (0, 10 ** 12))


def days_back(now: float, count: int) -> List[str]:
    """The last ``count`` days of this machine's calendar, newest first: today, yesterday, ...
    Counted in days and not in 86400 seconds: when the clocks change a day has 23 or 25
    hours, and stepping back by seconds then names one day twice or leaves one out."""
    today = datetime.date.fromtimestamp(now)
    return [(today - datetime.timedelta(days=offset)).isoformat() for offset in range(count)]


def _number(value: Any, low: int, high: int) -> Optional[int]:
    """``value`` as a whole number within ``low`` and ``high``, or None for anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or not low <= value <= high:
        return None
    return int(value)


def _moment(value: Any) -> float:
    """A moment as it is kept (seconds since 1970, to the fraction it was noted with), or 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 4 * 10 ** 9:
        return 0.0
    return float(value)


def _text(value: Any, limit: int) -> str:
    return _CONTROL.sub("", value).strip()[:limit] if isinstance(value, str) else ""


def _flip(source: Any) -> Optional[Dict[str, Any]]:
    """One sale as the rankings keep it, from a sale as the statistics know it (or from the
    file): when, what, what it sold for and what that earned, and whatever else is known.
    None for what is no sale with a known profit."""
    if not isinstance(source, dict):
        return None
    real, price = _number(source.get("real"), -MAX_COINS, MAX_COINS), _number(source.get("price"), 0, MAX_COINS)
    if real is None or price is None:
        return None
    flip: Dict[str, Any] = {"t": _moment(source.get("t")), "item": _text(source.get("item"), 80) or "An item", "price": price, "real": real}
    for key, high in (("paid", MAX_COINS), ("held", 10 ** 8)):
        value = _number(source.get(key), 0, high)
        if value is not None:
            flip[key] = value
    for key, pattern in (("tag", _TAG), ("auction", _AUCTION), ("finder", _FINDER), ("who", _NAME)):
        value = source.get(key)
        if isinstance(value, str) and pattern.match(value):
            flip[key] = value
    return flip


def _key(flip: Dict[str, Any]) -> str:
    """What an item is counted under: its tag, or its name where no tag is known ("~" in
    front: no tag has one, so a name is never taken for a tag)."""
    return flip.get("tag") or "~" + flip["item"]


def _empty() -> Dict[str, Any]:
    # "cut": items were let go because there were too many (how many different ones there
    # were is then only known as "more than")
    return {"top": [], "quick": None, "items": {}, "cut": False}


def _rank(top: List[Dict[str, Any]], flip: Dict[str, Any]) -> None:
    """Put ``flip`` where it belongs among the most profitable ones (the earlier of two
    equal ones first), and let whatever falls behind the last place go."""
    if flip["real"] <= 0:
        return
    top.append(flip)
    top.sort(key=lambda entry: (-entry["real"], entry["t"]))
    del top[TOP:]


def _quicker(old: Optional[Dict[str, Any]], flip: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The quicker of two flips that made a profit: the one sold sooner after it was bought."""
    if flip["real"] <= 0 or flip.get("held", 0) <= 0:
        return old
    return flip if old is None or flip["held"] < old["held"] else old


def _count(items: Dict[str, List[int]], key: str, flip: Dict[str, Any]) -> None:
    row = items.setdefault(key, [0, 0, 0, flip["real"], 0])
    row[0] += 1
    row[1] += flip["real"]
    row[2] += flip.get("held", 0)
    row[3] = max(row[3], flip["real"])
    row[4] += 1 if "held" in flip else 0


def _trim(items: Dict[str, List[int]], limit: int) -> bool:
    """No more than ``limit`` items, once there are a tenth more than that: the ones sold
    least go (of those, the ones that moved the fewest coins). The top of a ranking never
    loses anything by it; an item that is sold once in a long while starts again at one.
    True if some were let go."""
    if len(items) <= limit + limit // 10:
        return False
    kept = sorted(items.items(), key=lambda pair: (pair[1][0], abs(pair[1][1])), reverse=True)[:limit]
    items.clear()
    items.update(kept)
    return True


class Board:
    def __init__(self, path: Optional[Path] = None):
        self.path = path
        self.since = 0.0                                # when the first sale was counted here
        self.latest = 0.0                               # ... and the latest one (see Stats: what came after it is counted again)
        self.sums: Dict[str, List[int]] = {}            # day -> what it came to (see _SUMS)
        self.days: Dict[str, Dict[str, Any]] = {}       # day -> its ranking
        self.total: List[int] = [0] * len(_SUMS)        # everything that was ever counted
        self.ever: Dict[str, Any] = _empty()            # ... and its ranking
        self.names: Dict[str, str] = {}                 # what an item is counted under -> what it is called
        self._dirty = False
        self._saved_at = 0.0
        try:
            self._load()
        except (ValueError, TypeError, OverflowError, KeyError, AttributeError, IndexError, RecursionError):
            pass        # what was read so far stays; see the top of this file

    # -- input ----------------------------------------------------------

    def sale(self, entry: Dict[str, Any]) -> None:
        """Count one sale whose real profit is known. The statistics call this once per sale."""
        flip = _flip(entry)
        if flip is None:
            return
        if not flip["t"]:
            flip["t"] = time.time()
        if not self.since or flip["t"] < self.since:
            self.since = flip["t"]
        self.latest = max(self.latest, flip["t"])
        day = time.strftime("%Y-%m-%d", time.localtime(flip["t"]))
        key = _key(flip)
        known = self.names.get(key)
        if known is None or len(flip["item"]) < len(known):
            self.names[key] = flip["item"]              # the plainest name it was ever sold under
        bucket = self.days.setdefault(day, _empty())
        for sums, ranking, limit in ((self.sums.setdefault(day, [0] * len(_SUMS)), bucket, ITEMS_A_DAY), (self.total, self.ever, ITEMS)):
            for index, more in enumerate((1, 1 if flip["real"] > 0 else 0, flip["real"], flip.get("paid", 0), flip["price"],
                                          flip.get("held", 0), 1 if "held" in flip else 0)):
                sums[index] += more
            _rank(ranking["top"], flip)
            ranking["quick"] = _quicker(ranking["quick"], flip)
            _count(ranking["items"], key, flip)
            if _trim(ranking["items"], limit):
                ranking["cut"] = True
        self._forget_old()
        self._dirty = True
        self.save()

    def _forget_old(self) -> None:
        for kept, limit in ((self.days, DAYS), (self.sums, TOTAL_DAYS)):
            for old in sorted(kept)[: max(0, len(kept) - limit)]:
                del kept[old]
        if len(self.names) > 2 * ITEMS:
            used = set(self.ever["items"])
            for bucket in self.days.values():
                used.update(bucket["items"])
            self.names = {key: name for key, name in self.names.items() if key in used}

    def clear(self) -> None:
        """Forget every sale: counting starts again from now."""
        self.since = self.latest = 0.0
        self.sums, self.days, self.names = {}, {}, {}
        self.total, self.ever = [0] * len(_SUMS), _empty()
        self._dirty = True
        self.save(force=True)

    # -- the file -------------------------------------------------------

    def save(self, force: bool = False) -> None:
        if self.path is None or not self._dirty:
            return
        now = time.monotonic()
        if not force and now - self._saved_at < SAVE_EVERY and self._saved_at:
            return
        self._saved_at = now
        self._dirty = False
        payload = {"v": 1, "since": self.since, "latest": self.latest, "sums": self.sums, "days": self.days, "total": self.total,
                   "ever": self.ever, "names": self.names}
        with contextlib.suppress(OSError):
            atomic_write(self.path, json.dumps(payload, ensure_ascii=False, separators=(",", ":")), 0o600)

    def _load(self) -> None:
        if self.path is None:
            return
        raw = read_regular(self.path, MAX_BYTES)
        if raw is None:
            return
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            return
        if not isinstance(data, dict):
            return
        self.since, self.latest = _moment(data.get("since")), _moment(data.get("latest"))
        total = _sums(data.get("total"))
        if total is not None:
            self.total = total
        self.ever = _ranking(data.get("ever"), ITEMS)
        sums = data.get("sums")
        for day, values in sorted(sums.items())[-TOTAL_DAYS:] if isinstance(sums, dict) else ():
            loaded = _sums(values)
            if isinstance(day, str) and _DAY.match(day) and loaded is not None:
                self.sums[day] = loaded
        days = data.get("days")
        for day, values in sorted(days.items())[-DAYS:] if isinstance(days, dict) else ():
            if isinstance(day, str) and _DAY.match(day) and isinstance(values, dict):
                self.days[day] = _ranking(values, ITEMS_A_DAY)
        names = data.get("names")
        for key, name in list(names.items())[: 4 * ITEMS] if isinstance(names, dict) else ():
            if _item_key(key) and _text(name, 80):
                self.names[key] = _text(name, 80)


def _item_key(key: Any) -> bool:
    return isinstance(key, str) and bool(_TAG.match(key) or (key.startswith("~") and 1 < len(key) <= 81 and not _CONTROL.search(key)))


def _sums(values: Any) -> Optional[List[int]]:
    """What a day came to, as it is kept in the file, or None for what is nothing of the kind."""
    if not isinstance(values, list) or len(values) != len(_SUMS):
        return None
    loaded = [_number(value, low, high) for value, (low, high) in zip(values, _SUM_LIMITS)]
    return None if None in loaded else [int(value or 0) for value in loaded]


def _ranking(data: Any, limit: int) -> Dict[str, Any]:
    """A ranking as it is kept in the file, with everything in it that is what it should be."""
    ranking = _empty()
    if not isinstance(data, dict):
        return ranking
    top = data.get("top")
    for entry in top[: 4 * TOP] if isinstance(top, list) else ():
        flip = _flip(entry)
        if flip is not None:
            _rank(ranking["top"], flip)
    quick = _flip(data.get("quick"))
    if quick is not None:
        ranking["quick"] = _quicker(None, quick)
    items = data.get("items")
    for key, row in list(items.items())[: 2 * limit] if isinstance(items, dict) else ():
        if not _item_key(key) or not isinstance(row, list) or len(row) != len(_ITEM_LIMITS):
            continue
        loaded = [_number(value, low, high) for value, (low, high) in zip(row, _ITEM_LIMITS)]
        if None not in loaded:
            ranking["items"][key] = [int(value or 0) for value in loaded]
    ranking["cut"] = _trim(ranking["items"], limit) or data.get("cut") is True
    return ranking


# -- output ---------------------------------------------------------------


def view(parts: Sequence[Tuple[str, Board]], span: str, now: Optional[float] = None) -> Dict[str, Any]:
    """The rankings over a period ("today", "7d", "30d" or "all") for one account or for
    several together. ``parts`` are (name of the account, its Board); with more than one,
    every flip says whose it was ("account")."""
    now = time.time() if now is None else now
    if span not in SPANS:
        span = "today"
    wanted = set(days_back(now, SPANS[span])) if SPANS[span] else None
    several = len(parts) > 1
    sums = [0] * len(_SUMS)
    per_day: Dict[str, List[int]] = {}
    top: List[Dict[str, Any]] = []
    quick: Optional[Dict[str, Any]] = None
    items: Dict[str, List[int]] = {}
    names: Dict[str, str] = {}
    since = 0.0
    cut = False
    for label, board in parts:
        if board.since and (not since or board.since < since):
            since = board.since
        for day, values in board.sums.items():
            if wanted is None or day in wanted:
                merged = per_day.setdefault(day, [0] * len(_SUMS))
                for index, value in enumerate(values):
                    merged[index] += value
        rankings = [board.ever] if wanted is None else [bucket for day, bucket in board.days.items() if day in wanted]
        totals = [board.total] if wanted is None else [values for day, values in board.sums.items() if day in wanted]
        for values in totals:
            for index, value in enumerate(values):
                sums[index] += value
        for ranking in rankings:
            cut = cut or bool(ranking.get("cut"))
            for flip in ranking["top"]:
                top.append(dict(flip, account=label) if several else dict(flip))
            fastest = ranking["quick"]
            if fastest is not None and (quick is None or fastest["held"] < quick["held"]):
                quick = dict(fastest, account=label) if several else dict(fastest)
            for key, row in ranking["items"].items():
                merged = items.setdefault(key, [0, 0, 0, row[3], 0])
                for index in (0, 1, 2, 4):
                    merged[index] += row[index]
                merged[3] = max(merged[3], row[3])
        for key, name in board.names.items():
            if key not in names or len(name) < len(names[key]):
                names[key] = name
    top.sort(key=lambda entry: (-entry["real"], entry["t"]))
    best_day = max(per_day.items(), key=lambda pair: (pair[1][2], pair[0]), default=None)

    def row(key: str, values: List[int]) -> Dict[str, Any]:
        return {"key": key, "tag": key if _TAG.match(key) else "", "name": names.get(key) or key.lstrip("~"), "sold": values[0],
                "profit": values[1], "held": round(values[2] / values[4]) if values[4] else None, "best": values[3]}

    listed = sorted(items.items(), key=lambda pair: (-pair[1][0], -pair[1][1], pair[0]))
    earning = sorted((pair for pair in items.items() if pair[1][1] > 0), key=lambda pair: (-pair[1][1], -pair[1][0], pair[0]))
    result: Dict[str, Any] = dict(zip(_SUMS[:5], sums))
    result["held"] = round(sums[5] / sums[6]) if sums[6] else None       # how long an item lay, on average, where that is known
    result.update({
        "span": span,
        "since": since or None,
        "flips": top[:TOP],
        "quick": quick,
        "best_day": {"day": best_day[0], "profit": best_day[1][2], "sold": best_day[1][0]}
        if best_day is not None and best_day[1][2] > 0 else None,
        "most": [row(key, values) for key, values in listed[:SHOWN]],
        "earning": [row(key, values) for key, values in earning[:SHOWN]],
        # how many different items were sold; "kinds_more": at least that many (a day or the
        # whole ranking held more items than it keeps, and let the ones sold least go)
        "kinds": len(items),
        "kinds_more": cut,
    })
    return result

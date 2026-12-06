"""Flip statistics, gathered from what TPM prints.

TPM shows Hypixel's own chat lines for purchases and sales; the patterns here
are the ones TPM itself uses (MessageHandler.js). Totals are kept per day and
saved, so they survive restarts.
"""

from __future__ import annotations

import collections
import contextlib
import json
import re
import time
import urllib.parse
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Sequence, Tuple

from .fsutil import atomic_write
from .leaderboard import Board, days_back      # noqa: F401  (days_back is used here and by others through this module)

_BOUGHT = re.compile(r"^You purchased (.+?) for ([\d,]{1,20}) coins!\Z")
_SOLD = re.compile(r"^\[Auction\] (.+?) bought (.+?) for ([\d,]{1,20}) coins CLICK\Z")
_SPEED = re.compile(r"^\[TPM\] Auction bought in (\d{1,6})ms\Z")
# What the chat line does not say (MessageHandler.js, flipText):
#     [TPM] Flip bought tag=HYPERION auction=<32 hex> price=900 target=1200 profit=250
#     [TPM] Flip sold tag=HYPERION auction=<32 hex> price=1200 paid=900 real=264 held=5400 cuts=0 finder=SNIPER
#     [TPM] Flip collected name=Heroic%20Hyperion tag=HYPERION price=1200 paid=900 real=264 held=86400
# profit is what Coflnet expected when the item was bought; paid what it cost; real what the
# sale earned after Hypixel's fees (TPM's Ledger.js works that out); held the seconds from
# buying to selling. "collected" is a sale that happened while the bot was away: there is no
# chat line for it, so this line is the sale.
_FLIP = re.compile(r"^\[TPM\] Flip (bought|sold|collected)((?: [a-z]{1,12}=[A-Za-z0-9_:.%\-]{1,200}){1,12})\Z")
_FLIP_FINDER = re.compile(r"^[A-Za-z0-9_]{1,24}\Z")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
PROFIT_DAYS = 30        # the dashboard's sums and the table per finder look this far back
_FLIP_TAG = re.compile(r"^[A-Z0-9_:\-]{1,60}\Z")
_FLIP_AUCTION = re.compile(r"^[0-9a-f]{32}\Z")
_FLIP_NUMBER = re.compile(r"^-?\d{1,16}\Z")
FLIP_WINDOW = 60.0  # seconds between the chat line and the details of the same flip
_ACCOUNT_PREFIX = re.compile(r"^([A-Za-z0-9_]{1,16}): (.+)\Z")
_COFL_TIER = re.compile(r"You have (.+?) until (.+?)$")
_COFL_FREE = "You use the FREE version of the flip finder"
_COFL_CONNECTED = "[TPM] Started cofl connection!"
_COFL_DOWN = "[TPM] Cofl connection stopped"
_COFL_VERIFIED = re.compile(r"\b(?:successfully verified|(?:is|are) now verified|verification (?:was )?successful)",
                            re.IGNORECASE)
# Coflnet's answer to "/cofl verify" for an account it knows as its owner's. It comes without
# Coflnet's prefix; a line of chat starts with who wrote it and cannot begin like this.
_COFL_IS_VERIFIED = "You are verified."
MAX_COFL_LOGINS = 8

KEEP_DAYS = 90
RECENT = 40
MAX_COINS = 10 ** 13
SAVE_EVERY = 30.0

_EMPTY = {"bought": 0, "spent": 0, "sold": 0, "earned": 0}


def _coins(text: str) -> Optional[int]:
    digits = text.replace(",", "")
    if not digits.isdigit():
        return None
    value = int(digits)
    return value if 0 <= value <= MAX_COINS else None


def _clean_item(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()[:80]


class Stats:
    def __init__(self, path: Optional[Path] = None):
        self.path = path
        self.days: Dict[str, Dict[str, int]] = {}
        self.total: Dict[str, int] = dict(_EMPTY)
        self.session: Dict[str, int] = dict(_EMPTY)
        self.recent: Deque[Dict[str, Any]] = collections.deque(maxlen=RECENT)
        self.speeds: Deque[int] = collections.deque(maxlen=50)
        # Details that arrived before the chat line they belong to.
        self._pending: Deque[Dict[str, Any]] = collections.deque(maxlen=20)
        # What sales really earned: day -> finder -> {"sold", "profit", "held"}. Only sales
        # whose cost is known count (items TPM bought and listed itself).
        self.profit: Dict[str, Dict[str, Dict[str, int]]] = {}
        # logins: sign-in links Coflnet handed out, newest last ({"ign", "url", "at"}).
        # verify: Coflnet asking to prove that the Minecraft account is yours.
        self.cofl: Dict[str, Any] = {"connected": False, "tier": "", "until": "", "linked": None,
                                     "logins": [], "verify": None}
        self._dirty = False
        self._saved_at = 0.0
        try:
            self._load()
        except (ValueError, TypeError, OverflowError, KeyError, AttributeError):
            # Whatever is in the file: it is the scheduler's own notes, and a note that cannot
            # be read must never be the reason the bot does not start. What was read so far stays.
            pass
        # The rankings of the leaderboard (leaderboard.py): every sale that is booked below is
        # handed on to them, once. Their file is written less often than this one. So the sales
        # in the list of recent flips that are later than the last one they know are handed on
        # now: after a scheduler that was killed nothing is missing, and where the rankings
        # are new (the version before kept none) they start with what is still remembered.
        self.board = Board(path.with_name("leaderboard.json") if path is not None else None)
        for entry in list(self.recent):
            if entry["kind"] == "sold" and "real" in entry and entry["t"] > self.board.latest:
                self.board.sale(entry)
        self.board.save(force=True)

    # -- persistence ----------------------------------------------------

    def _load(self) -> None:
        if self.path is None:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            return
        if not isinstance(data, dict):
            return
        days = data.get("days")
        if isinstance(days, dict):
            for day, values in days.items():
                if isinstance(day, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) and isinstance(values, dict):
                    self.days[day] = {key: _as_int(values.get(key)) for key in _EMPTY}
        total = data.get("total")
        if isinstance(total, dict):
            self.total = {key: _as_int(total.get(key)) for key in _EMPTY}
        profit = data.get("profit")
        if isinstance(profit, dict):
            for day, finders in list(profit.items())[-KEEP_DAYS:]:
                if not (isinstance(day, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) and isinstance(finders, dict)):
                    continue
                for finder, values in list(finders.items())[:40]:
                    if isinstance(finder, str) and _FLIP_FINDER.match(finder) and isinstance(values, dict):
                        self.profit.setdefault(day, {})[finder] = {
                            "sold": _as_int(values.get("sold")), "profit": _signed(values.get("profit")),
                            "held": _as_int(values.get("held"))}
        recent = data.get("recent")
        if isinstance(recent, list):
            for entry in recent[-RECENT:]:
                if isinstance(entry, dict) and entry.get("kind") in ("bought", "sold"):
                    loaded = {
                        "t": _stamp(entry.get("t")),
                        "kind": entry["kind"],
                        "item": _clean_item(str(entry.get("item") or "")),
                        "price": _as_int(entry.get("price")),
                        "who": str(entry.get("who") or "")[:16],
                    }
                    loaded.update(_flip_details(entry))
                    self.recent.append(loaded)

    def save(self, force: bool = False) -> None:
        self.board.save(force)
        if self.path is None or not self._dirty:
            return
        now = time.monotonic()
        if not force and now - self._saved_at < SAVE_EVERY:
            return
        self._saved_at = now
        self._dirty = False
        payload = {"days": self.days, "total": self.total, "recent": list(self.recent), "profit": self.profit}
        with contextlib.suppress(OSError):
            atomic_write(self.path, json.dumps(payload, ensure_ascii=False), 0o600)

    # -- input ----------------------------------------------------------

    def feed(self, line: str, accounts: Sequence[str] = ()) -> Optional[str]:
        """Look at one cleaned console line. Returns what it was, if anything."""
        who = accounts[0] if len(accounts) == 1 else ""
        if len(accounts) > 1:
            # With several accounts TPM prefixes chat with "<account>: ".
            prefixed = _ACCOUNT_PREFIX.match(line)
            if prefixed and prefixed.group(1) in accounts:
                who, line = prefixed.group(1), prefixed.group(2)

        match = _BOUGHT.match(line)
        if match:
            price = _coins(match.group(2))
            if price is not None:
                self._count("bought", "spent", price, _clean_item(match.group(1)), who)
                return "bought"
            return None

        match = _SOLD.match(line)
        if match:
            price = _coins(match.group(3))
            if price is not None:
                self._count("sold", "earned", price, _clean_item(match.group(2)), who)
                return "sold"
            return None

        match = _SPEED.match(line)
        if match:
            self.speeds.append(int(match.group(1)))
            return "speed"

        if line.startswith(_COFL_CONNECTED):
            self.cofl["connected"] = True
            return "cofl"
        if line.startswith(_COFL_DOWN):
            # A sign-in link belongs to one connection and dies with it.
            self.cofl.update(connected=False, logins=[])
            return "cofl"
        # Coflnet's own lines only: chat from other people always starts with the sender.
        if (line.startswith("[Coflnet]") and _COFL_VERIFIED.search(line)) or line.startswith(_COFL_IS_VERIFIED):
            self.cofl["verify"] = None
            return "cofl"
        if line.startswith("[Coflnet]") or line.startswith("You "):
            if _COFL_FREE in line:
                self.cofl.update(tier="Free", until="")
                return "cofl"
            tier = _COFL_TIER.search(line)
            if tier and len(tier.group(1)) <= 40:
                name = tier.group(1).strip()
                pretty = {"PREMIUM PLUS": "Premium Plus", "PREMIUM": "Premium"}.get(name, name)
                self.cofl.update(tier=pretty, until=tier.group(2).strip()[:60])
                return "cofl"
        return None

    def feed_flip(self, line: str) -> bool:
        """TPM's line with a flip's tag and auction. True if ``line`` was one (it is machine
        data and stays out of the console), whether or not it could be used."""
        match = _FLIP.match(line)
        if not match:
            return False
        fields = dict(part.split("=", 1) for part in match.group(2).split())
        details = _flip_details(fields)
        price = _coins(fields.get("price", ""))
        kind, now = match.group(1), time.time()
        if kind == "collected":
            # No chat line will follow: this line is the sale.
            if price is None:
                return True
            name = _clean_item(_CONTROL.sub("", urllib.parse.unquote(fields.get("name", ""), errors="replace")))
            self._count("sold", "earned", price, name or details.get("tag", "") or "An item", "")
            self._attach(self.recent[-1], details)
            return True
        if not details:
            return True
        # TPM prints the details just before the chat line, but either order works.
        for entry in reversed(self.recent):
            if (entry["kind"] == kind and not _DETAIL_KEYS.intersection(entry)
                    and now - entry["t"] <= FLIP_WINDOW and (price is None or entry["price"] == price)):
                self._attach(entry, details)
                return True
        self._pending.append({"t": now, "kind": kind, "price": price, "details": details})
        return True

    def _attach(self, entry: Dict[str, Any], details: Dict[str, Any]) -> None:
        """Put a flip's details onto its entry. A sale whose real profit is known is
        booked, exactly once."""
        booked = "real" in entry
        entry.update(details)
        if entry["kind"] == "sold" and "real" in details and not booked:
            day = time.strftime("%Y-%m-%d", time.localtime(entry["t"]))
            bucket = self.profit.setdefault(day, {}).setdefault(
                str(details.get("finder") or "unknown"), {"sold": 0, "profit": 0, "held": 0})
            bucket["sold"] += 1
            bucket["profit"] += details["real"]
            bucket["held"] += details.get("held", 0)
            self.board.sale(entry)
            if len(self.profit) > KEEP_DAYS:
                for old in sorted(self.profit)[: len(self.profit) - KEEP_DAYS]:
                    del self.profit[old]
        self._dirty = True

    def profit_view(self, now: Optional[float] = None) -> Dict[str, Any]:
        """What sales really earned: today, the last 7 and 30 days, and per finder."""
        now = time.time() if now is None else now

        def total(count: int) -> Dict[str, int]:
            sold = profit = 0
            for day in days_back(now, count):
                for values in self.profit.get(day, {}).values():
                    sold += values["sold"]
                    profit += values["profit"]
            return {"sold": sold, "profit": profit}

        finders: Dict[str, Dict[str, int]] = {}
        for day in days_back(now, PROFIT_DAYS):
            for finder, values in self.profit.get(day, {}).items():
                merged = finders.setdefault(finder, {"sold": 0, "profit": 0, "held": 0})
                for key in merged:
                    merged[key] += values[key]
        table = [{"finder": finder, "sold": values["sold"], "profit": values["profit"],
                  "held": round(values["held"] / values["sold"]) if values["sold"] else 0}
                 for finder, values in finders.items()]
        table.sort(key=lambda row: row["profit"], reverse=True)
        return {"today": total(1), "week": total(7), "month": total(PROFIT_DAYS), "finders": table, "days": PROFIT_DAYS}

    def set_cofl_linked(self, linked: Optional[bool]) -> None:
        self.cofl["linked"] = linked

    def set_cofl_login(self, ign: str, url: str) -> bool:
        """Coflnet printed a sign-in link (one per account; a new one replaces the old).
        True if that link was not known yet: Coflnet repeats the one it handed out."""
        known = any(entry["ign"] == ign and entry["url"] == url for entry in self.cofl["logins"])
        self.cofl["linked"] = False
        if known:
            return False
        logins = [entry for entry in self.cofl["logins"] if entry["ign"] != ign]
        logins.append({"ign": ign, "url": url, "at": time.time()})
        self.cofl["logins"] = logins[-MAX_COFL_LOGINS:]
        return True

    def set_cofl_signed_in(self, ign: str) -> None:
        """Coflnet greeted the account: it is signed in, so its link is used up."""
        self.cofl["logins"] = [entry for entry in self.cofl["logins"] if entry["ign"] not in (ign, "")]
        if not self.cofl["logins"]:
            self.cofl["linked"] = True

    def set_cofl_verify(self, ign: str, amount: str) -> None:
        self.cofl["verify"] = {"ign": ign, "amount": amount, "at": time.time()}

    def cofl_view(self) -> Dict[str, Any]:
        """What is known about Coflnet right now (a copy)."""
        return dict(self.cofl, logins=[dict(entry) for entry in self.cofl["logins"]])

    def reset_run(self) -> None:
        """A new TPM process: connection facts start over."""
        self.cofl.update(connected=False, linked=None, logins=[], verify=None)

    def clear(self) -> None:
        """Forget every flip that was counted: counting starts again from now. What is known
        about Coflnet stays: that is the state of a connection, not something that was counted."""
        self.days, self.profit = {}, {}
        self.total, self.session = dict(_EMPTY), dict(_EMPTY)
        self.recent.clear()
        self.speeds.clear()
        self._pending.clear()
        self.board.clear()
        self._dirty = True
        self.save(force=True)

    def end_run(self) -> None:
        """The TPM process is gone, and with it its connection to Coflnet and the sign-in links
        that belonged to that connection. What is known about the account stays."""
        self.cofl.update(connected=False, logins=[])

    def _count(self, kind: str, coins_key: str, price: int, item: str, who: str) -> None:
        day = time.strftime("%Y-%m-%d")
        bucket = self.days.setdefault(day, dict(_EMPTY))
        for target in (bucket, self.total, self.session):
            target[kind] += 1
            target[coins_key] += price
        entry: Dict[str, Any] = {"t": time.time(), "kind": kind, "item": item, "price": price, "who": who}
        for waiting in list(self._pending):
            if (waiting["kind"] == kind and entry["t"] - waiting["t"] <= FLIP_WINDOW
                    and (waiting["price"] is None or waiting["price"] == price)):
                self._attach(entry, waiting["details"])
                self._pending.remove(waiting)
                break
        self.recent.append(entry)
        if len(self.days) > KEEP_DAYS:
            for old in sorted(self.days)[: len(self.days) - KEEP_DAYS]:
                del self.days[old]
        self._dirty = True
        self.save()

    # -- output ---------------------------------------------------------

    def snapshot(self, days: int = 14) -> Dict[str, Any]:
        today = time.strftime("%Y-%m-%d")
        series: List[Dict[str, Any]] = []
        now = time.time()
        for day in reversed(days_back(now, days)):
            values = self.days.get(day, _EMPTY)
            known = self.profit.get(day, {}).values()
            series.append({"day": day, **values, "profit": sum(value["profit"] for value in known),
                           "joined": sum(value["sold"] for value in known)})
        speeds = list(self.speeds)
        return {
            "today": dict(self.days.get(today, _EMPTY)),
            "session": dict(self.session),
            "total": dict(self.total),
            "days": series,
            "recent": list(self.recent)[::-1][:25],
            "buy_speed": round(sum(speeds) / len(speeds)) if speeds else None,
            "profit": self.profit_view(now),
            "cofl": self.cofl_view(),
        }


def combined(parts: Sequence[Tuple[str, "Stats"]]) -> "Stats":
    """What several accounts counted, as one Stats: for the sums the dashboard shows over
    all of them. ``parts`` are (name of the account, its Stats). The result is never saved,
    and each of its latest flips says whose it is ("account")."""
    total = Stats(None)
    speeds: List[int] = []
    recent: List[Dict[str, Any]] = []
    for label, part in parts:
        for day, values in part.days.items():
            bucket = total.days.setdefault(day, dict(_EMPTY))
            for key in _EMPTY:
                bucket[key] += values.get(key, 0)
        for key in _EMPTY:
            total.total[key] += part.total.get(key, 0)
            total.session[key] += part.session.get(key, 0)
        for day, finders in part.profit.items():
            for finder, values in finders.items():
                bucket = total.profit.setdefault(day, {}).setdefault(finder, {"sold": 0, "profit": 0, "held": 0})
                for key in bucket:
                    bucket[key] += values.get(key, 0)
        speeds.extend(part.speeds)
        recent.extend(dict(entry, account=label) for entry in part.recent)
    recent.sort(key=lambda entry: entry["t"])
    total.recent = collections.deque(recent[-RECENT:], maxlen=RECENT)
    total.speeds = collections.deque(speeds)        # all of them: the average is over every purchase
    return total


_DETAIL_KEYS = frozenset(("tag", "auction", "target", "profit", "paid", "real", "held", "cuts", "finder"))
_DETAIL_LIMITS = {"target": (0, MAX_COINS), "profit": (-MAX_COINS, MAX_COINS), "paid": (0, MAX_COINS),
                  "real": (-MAX_COINS, MAX_COINS), "held": (0, 10 ** 8), "cuts": (0, 100)}


def _flip_details(source: Dict[str, Any]) -> Dict[str, Any]:
    """The checked extras of a flip: tag, auction, target, expected and real profit,
    what was paid, how long it was held, how often its price was cut, and the finder."""
    details: Dict[str, Any] = {}
    tag, auction, finder = source.get("tag"), source.get("auction"), source.get("finder")
    if isinstance(tag, str) and _FLIP_TAG.match(tag):
        details["tag"] = tag
    if isinstance(auction, str) and _FLIP_AUCTION.match(auction):
        details["auction"] = auction
    if isinstance(finder, str) and _FLIP_FINDER.match(finder):
        details["finder"] = finder
    for key, (low, high) in _DETAIL_LIMITS.items():
        value = source.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, str) and _FLIP_NUMBER.match(value):
            value = int(value)
        if isinstance(value, (int, float)) and value == value and low <= value <= high:
            details[key] = int(value)
    return details


def _stamp(value: Any) -> float:
    """A moment as it is kept (seconds since 1970), or 0 for what is none."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 4 * 10 ** 9:
        return 0.0
    return float(value)


def _signed(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return 0
    return int(max(-10 ** 16, min(value, 10 ** 16)))        # limited first: Infinity is no whole number


def _as_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return 0
    return int(max(0, min(value, 10 ** 16)))

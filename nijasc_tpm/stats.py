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
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Sequence

from .fsutil import atomic_write

_BOUGHT = re.compile(r"^You purchased (.+?) for ([\d,]{1,20}) coins!$")
_SOLD = re.compile(r"^\[Auction\] (.+?) bought (.+?) for ([\d,]{1,20}) coins CLICK$")
_SPEED = re.compile(r"^\[TPM\] Auction bought in (\d{1,6})ms$")
# What the chat line does not say (MessageHandler.js, flipLine):
#     [TPM] Flip bought tag=HYPERION auction=<32 hex> price=900 target=1200 profit=250
_FLIP = re.compile(r"^\[TPM\] Flip (bought|sold)((?: [a-z]{1,12}=[A-Za-z0-9_:\-]{1,60}){1,6})$")
_FLIP_TAG = re.compile(r"^[A-Z0-9_:\-]{1,60}$")
_FLIP_AUCTION = re.compile(r"^[0-9a-f]{32}$")
_FLIP_NUMBER = re.compile(r"^-?\d{1,16}$")
FLIP_WINDOW = 60.0  # seconds between the chat line and the details of the same flip
_ACCOUNT_PREFIX = re.compile(r"^([A-Za-z0-9_]{1,16}): (.+)$")
_COFL_TIER = re.compile(r"You have (.+?) until (.+?)$")
_COFL_FREE = "You use the FREE version of the flip finder"
_COFL_CONNECTED = "[TPM] Started cofl connection!"
_COFL_DOWN = "[TPM] Cofl connection stopped"
_COFL_VERIFIED = re.compile(r"\b(?:successfully verified|(?:is|are) now verified|verification (?:was )?successful)",
                            re.IGNORECASE)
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
        # logins: sign-in links Coflnet handed out, newest last ({"ign", "url", "at"}).
        # verify: Coflnet asking to prove that the Minecraft account is yours.
        self.cofl: Dict[str, Any] = {"connected": False, "tier": "", "until": "", "linked": None,
                                     "logins": [], "verify": None}
        self._dirty = False
        self._saved_at = 0.0
        self._load()

    # -- persistence ----------------------------------------------------

    def _load(self) -> None:
        if self.path is None:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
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
        recent = data.get("recent")
        if isinstance(recent, list):
            for entry in recent[-RECENT:]:
                if isinstance(entry, dict) and entry.get("kind") in ("bought", "sold"):
                    loaded = {
                        "t": float(entry.get("t") or 0),
                        "kind": entry["kind"],
                        "item": _clean_item(str(entry.get("item") or "")),
                        "price": _as_int(entry.get("price")),
                        "who": str(entry.get("who") or "")[:16],
                    }
                    loaded.update(_flip_details(entry))
                    self.recent.append(loaded)

    def save(self, force: bool = False) -> None:
        if self.path is None or not self._dirty:
            return
        now = time.monotonic()
        if not force and now - self._saved_at < SAVE_EVERY:
            return
        self._saved_at = now
        self._dirty = False
        payload = {"days": self.days, "total": self.total, "recent": list(self.recent)}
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
        if line.startswith("[Coflnet]") and _COFL_VERIFIED.search(line):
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
        if not details:
            return True
        price = int(fields["price"]) if fields.get("price", "").isdigit() else None
        kind, now = match.group(1), time.time()
        # TPM prints the details just before the chat line, but either order works.
        for entry in reversed(self.recent):
            if (entry["kind"] == kind and "tag" not in entry and "auction" not in entry
                    and now - entry["t"] <= FLIP_WINDOW and (price is None or entry["price"] == price)):
                entry.update(details)
                self._dirty = True
                return True
        self._pending.append({"t": now, "kind": kind, "price": price, "details": details})
        return True

    def set_cofl_linked(self, linked: Optional[bool]) -> None:
        self.cofl["linked"] = linked

    def set_cofl_login(self, ign: str, url: str) -> None:
        """Coflnet printed a sign-in link (one per account; a new one replaces the old)."""
        logins = [entry for entry in self.cofl["logins"] if entry["ign"] != ign]
        logins.append({"ign": ign, "url": url, "at": time.time()})
        self.cofl["logins"] = logins[-MAX_COFL_LOGINS:]
        self.cofl["linked"] = False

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
                entry.update(waiting["details"])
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
        for offset in range(days - 1, -1, -1):
            day = time.strftime("%Y-%m-%d", time.localtime(now - offset * 86400))
            values = self.days.get(day, _EMPTY)
            series.append({"day": day, **values})
        speeds = list(self.speeds)
        return {
            "today": dict(self.days.get(today, _EMPTY)),
            "session": dict(self.session),
            "total": dict(self.total),
            "days": series,
            "recent": list(self.recent)[::-1][:25],
            "buy_speed": round(sum(speeds) / len(speeds)) if speeds else None,
            "cofl": self.cofl_view(),
        }


def _flip_details(source: Dict[str, Any]) -> Dict[str, Any]:
    """The checked extras of a flip: the item's tag, the auction, target and profit."""
    details: Dict[str, Any] = {}
    tag, auction = source.get("tag"), source.get("auction")
    if isinstance(tag, str) and _FLIP_TAG.match(tag):
        details["tag"] = tag
    if isinstance(auction, str) and _FLIP_AUCTION.match(auction):
        details["auction"] = auction
    for key in ("target", "profit"):
        value = source.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, str) and _FLIP_NUMBER.match(value):
            value = int(value)
        if isinstance(value, (int, float)) and value == value and abs(value) <= MAX_COINS:
            details[key] = int(value)
    return details


def _as_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return max(0, min(int(value), 10 ** 16))

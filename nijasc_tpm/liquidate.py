"""Selling out: turning what the accounts hold into coins in the purse.

A liquidation is a plan the owner starts on the dashboard: which accounts take part,
whether what lies in their inventories is sold as well, and optionally how many coins are
wanted ("max money"). From then on the scheduler walks every account that takes part
through the same steps, again and again, until nothing is left to sell or the purses
together hold what was wanted:

    hold      the bot stops buying (TPM's hold, tpm/TPM-bot/Hold.js). Nothing else happens
              before the bot says it is on hold: selling while it still buys raises nothing.
    collect   the coins of auctions that sold are claimed
    relist    expired auctions are taken back and listed again
    bids      what the account bid on is looked at; what has ended there is claimed (an item
              that was won comes into the inventory and is sold from there)
    sell      what lies in the inventory is listed, where the plan says so
    refresh   the auctions are looked at again, so that the numbers are current

Each step is a line typed into TPM's console, the same lines the Items tab sends. TPM does
the clicking, at prices from Coflnet, and refuses what it cannot do safely (see Panel.js).
One step at a time per account, with a pause after each.

What it will raise is worked out from what TPM writes down (panel.py): the purse, the
auctions at what they ask, the inventory at Coflnet's prices where it is to be sold, and
what the account bid on at what those items would sell for.

When it is over the accounts stay on hold: coins that were just raised are not spent again
until the owner says so ("Flip again"), which ends the plan and lifts the hold.
"""

from __future__ import annotations

import contextlib
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import panel
from .fsutil import atomic_write

MAX_TARGET = 10 ** 13
KEEP_EVENTS = 40

# What is typed into TPM's console for each step.
COMMANDS = {
    "hold": "/nt hold on",
    "release": "/nt hold off",
    "collect": "/nt collect",
    "relist": "/nt relist",
    "bids": "/nt bids",
    "sell": "/nt sell all",
    "refresh": "/nt refresh",
}
# What each step is called where a person reads it.
WORDS = {
    "hold": "stopped buying",
    "release": "buys again",
    "collect": "collecting sold auctions",
    "relist": "listing expired auctions again",
    "bids": "looking at its bids",
    "sell": "listing its inventory",
    "refresh": "looking at its auctions",
}
# Seconds before the same step is asked for again (TPM needs time to do it, and to write
# down what came of it), and between any two steps of one account.
AGAIN = {"hold": 20.0, "release": 20.0, "collect": 120.0, "relist": 180.0, "bids": 120.0, "sell": 150.0, "refresh": 180.0}
BETWEEN = 30.0
BIDS_LOOK = 600.0       # while bids are running: look this often whether one has ended
# The bids are read from a menu, and a menu can turn out not to be what was expected. After
# this many looks that wrote nothing down the bids are left alone: an account whose bids
# cannot be read is sold out when everything else is.
BIDS_TRIES = 3


class NotAPlan(ValueError):
    """What was asked for is not a liquidation that can be started; the text says why."""


def _sellable(account: Dict[str, Any]) -> Tuple[int, int, int]:
    """Of an account's inventory: how many items would be listed now (they have a price), how
    many are still being priced, and what the first are worth together."""
    ready = waiting = worth = 0
    for item in (account.get("inventory") or {}).get("items") or []:
        if item["keep"]:
            continue
        if item["value"] is not None:
            ready += 1
            worth += item["value"]
        elif not item["priced"]:
            waiting += 1
    return ready, waiting, worth


def holdings(account: Dict[str, Any], inventory: bool) -> Dict[str, Any]:
    """What one account (panel.read) has, and what selling it out would raise.

    ``inventory``: whether what lies in its inventory is sold as well.
    """
    totals = account["totals"]
    ready, waiting, worth = _sellable(account)
    auctions = totals["listed"] + totals["sold"] + totals["expired"]
    coming = auctions + totals["bids"] + (worth if inventory else 0)
    left = (totals["listed_count"] + totals["sold_count"] + totals["expired_count"] + totals["bids_count"]
            + ((ready + waiting) if inventory else 0))
    return {
        "purse": totals["purse"],
        "listed": totals["listed"], "listed_count": totals["listed_count"],
        "sold": totals["sold"], "sold_count": totals["sold_count"],
        "expired": totals["expired"], "expired_count": totals["expired_count"],
        "auctions": auctions, "auctions_known": totals["auctions_known"],
        "bids": totals["bids"], "bids_count": totals["bids_count"], "bids_known": totals["bids_known"],
        "inventory": worth, "inventory_count": ready, "unpriced": waiting,
        "coming": coming,                       # what is still to come in
        "end": (totals["purse"] or 0) + coming,     # the purse once all of it sold as priced
        "left": left,                           # how many things are still to be sold or claimed
    }


def next_step(account: Dict[str, Any], inventory: bool, last: Dict[str, float], now: float, wall: float) -> Optional[str]:
    """The step an account that takes part should take now, or None: nothing to do, or too
    soon after the last one. ``last``: when each step was last asked for (``now``'s clock);
    ``wall``: the time of day, for when a bid ends."""
    if not account["live"]:
        return None

    def due(step: str) -> bool:
        return now - last.get(step, -1e9) >= AGAIN[step]

    if not account["hold"]:
        return "hold" if due("hold") else None
    if now - last.get("any", -1e9) < BETWEEN:
        return None
    totals = account["totals"]
    if totals["sold_count"] and due("collect"):
        return "collect"
    if totals["expired_count"] and due("relist"):
        return "relist"
    bids = account["bids"]
    if due("bids"):
        if bids is None:
            if last.get("bids asked", 0) < BIDS_TRIES:
                return "bids"
        else:
            ended = any(item["status"] != "active" or (item["ends"] is not None and item["ends"] <= wall) for item in bids["items"])
            if ended or (bids["items"] and now - last.get("bids", -1e9) >= BIDS_LOOK):
                return "bids"
    if inventory and due("sell"):
        ready, _waiting, _worth = _sellable(account)
        slots = account["slots"]
        if ready and (slots is None or slots["used"] < slots["max"]):
            return "sell"
    if due("refresh"):
        return "refresh"
    return None


def sold_out(account: Dict[str, Any], inventory: bool, bids_unreadable: bool = False) -> bool:
    """True when nothing of the account is left to sell or to claim, as far as TPM knows, and
    TPM has looked: at the auctions, and at the bids at least once (``bids_unreadable``: it
    tried to, BIDS_TRIES times, and could not)."""
    if not account["live"] or not account["hold"]:
        return False
    have = holdings(account, inventory)
    return have["auctions_known"] and (have["bids_known"] or bids_unreadable) and have["left"] == 0


class Plan:
    """The liquidation that is going on, if one is, kept across restarts."""

    def __init__(self, path: Optional[Path] = None):
        self.path = path
        self.active = False                              # started and not ended by the owner yet
        self.accounts: Dict[str, Dict[str, bool]] = {}   # instance id -> {"inventory": bool}
        self.target: Optional[int] = None                # coins the purses are to hold together
        self.started: Optional[float] = None
        self.finished: Optional[float] = None            # when there was nothing left to do
        self.reason = ""                                 # why it finished: "sold" or "target"
        self.purse_at_start: Optional[int] = None
        self.release: List[str] = []                     # instance ids whose hold is still to be lifted
        self.events: List[Dict[str, Any]] = []           # what was done, oldest first
        self.last: Dict[str, Dict[str, float]] = {}      # account -> step -> when it was asked for (not kept)
        self._load()

    # -- kept on disk -------------------------------------------------------

    def _load(self) -> None:
        if self.path is None:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        accounts = data.get("accounts")
        if isinstance(accounts, dict):
            for ident, part in list(accounts.items())[:64]:
                if isinstance(ident, str) and isinstance(part, dict):
                    self.accounts[ident] = {"inventory": part.get("inventory") is True}
        self.active = data.get("active") is True and bool(self.accounts)
        target = data.get("target")
        self.target = target if isinstance(target, int) and not isinstance(target, bool) and 0 < target <= MAX_TARGET else None
        for key in ("started", "finished"):
            value = data.get(key)
            setattr(self, key, float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value < 4e9 else None)
        self.reason = data.get("reason") if data.get("reason") in ("sold", "target") and self.finished else ""
        if not self.reason:
            self.finished = None
        purse = data.get("purse_at_start")
        self.purse_at_start = purse if isinstance(purse, int) and not isinstance(purse, bool) and 0 <= purse <= 10 ** 15 else None
        release = data.get("release")
        self.release = [ident for ident in release[:64] if isinstance(ident, str)] if isinstance(release, list) else []
        events = data.get("events")
        if isinstance(events, list):
            for event in events[-KEEP_EVENTS:]:
                if isinstance(event, dict) and isinstance(event.get("t"), (int, float)) and isinstance(event.get("text"), str):
                    self.events.append({"t": float(event["t"]), "account": str(event.get("account") or "")[:16], "text": event["text"][:200]})

    def save(self) -> None:
        if self.path is None:
            return
        data = {"active": self.active, "accounts": self.accounts, "target": self.target, "started": self.started,
                "finished": self.finished, "reason": self.reason, "purse_at_start": self.purse_at_start,
                "release": self.release, "events": self.events}
        with contextlib.suppress(OSError):
            atomic_write(self.path, json.dumps(data), 0o600)

    # -- the owner's side -----------------------------------------------------

    @property
    def state(self) -> str:
        """"idle" (none), "running", or "done" (nothing left to do; the accounts stay on hold)."""
        if not self.active:
            return "idle"
        return "done" if self.finished else "running"

    @staticmethod
    def checked(accounts: Any, target: Any, known: List[str]) -> Tuple[Dict[str, Dict[str, bool]], Optional[int]]:
        """Who takes part and how many coins are wanted, from what a page sent. Raises NotAPlan."""
        if not isinstance(accounts, dict) or not accounts:
            raise NotAPlan("Choose at least one account.")
        parts: Dict[str, Dict[str, bool]] = {}
        for ident, part in accounts.items():
            if ident not in known:
                raise NotAPlan("One of the accounts is not there any more.")
            if not isinstance(part, dict) or not isinstance(part.get("inventory"), bool):
                raise NotAPlan("Say for each account whether its inventory is sold as well.")
            parts[ident] = {"inventory": part["inventory"]}
        if target is None:
            return parts, None
        if isinstance(target, bool) or not isinstance(target, (int, float)) or target != target or not 1 <= target <= MAX_TARGET:
            raise NotAPlan("The amount to reach has to be a number of coins.")
        return parts, int(target)

    def start(self, accounts: Dict[str, Dict[str, bool]], target: Optional[int], purse: Optional[int], now: Optional[float] = None) -> None:
        self.active = True
        self.accounts = dict(accounts)
        self.target = target
        self.started = time.time() if now is None else now
        self.finished, self.reason = None, ""
        self.purse_at_start = purse
        self.release = [ident for ident in self.release if ident not in accounts]
        self.events = []
        self.last = {}
        self.note("", "Started" + (": until the purses hold %s coins" % format(target, ",") if target else ": until everything is sold"))

    def change(self, accounts: Dict[str, Dict[str, bool]], target: Optional[int]) -> None:
        """Other accounts, other inventories or another amount, while it runs. An account that
        no longer takes part buys again."""
        self.release = [ident for ident in self.release if ident not in accounts] + [ident for ident in self.accounts if ident not in accounts]
        self.accounts = dict(accounts)
        self.target = target
        self.finished, self.reason = None, ""           # what is left to do is looked at again
        self.note("", "Changed")

    def end(self) -> None:
        """The owner is done with it: every account that took part buys again."""
        self.release = list(dict.fromkeys(self.release + list(self.accounts)))
        self.active = False
        self.accounts = {}
        self.target = None
        self.finished, self.reason = None, ""
        self.last = {}
        self.note("", "Ended: the accounts buy again")

    def forget(self, ident: str) -> None:
        """An account was removed from the scheduler."""
        self.accounts.pop(ident, None)
        self.release = [other for other in self.release if other != ident]
        if self.active and not self.accounts:
            self.active = False
        self.save()

    def finish(self, reason: str, now: Optional[float] = None) -> None:
        self.finished = time.time() if now is None else now
        self.reason = reason
        self.note("", "Finished: " + ("the purses hold what was wanted" if reason == "target" else "everything is sold"))

    def note(self, account: str, text: str, now: Optional[float] = None) -> None:
        self.events.append({"t": time.time() if now is None else now, "account": account[:16], "text": text[:200]})
        del self.events[:-KEEP_EVENTS]
        self.save()

    def asked(self, account: str, step: str, now: float) -> None:
        last = self.last.setdefault(account, {})
        last[step] = now
        if step == "bids":
            last["bids asked"] = last.get("bids asked", 0) + 1
        if step not in ("hold", "release"):
            last["any"] = now


def over(plan: Plan, accounts: List[Tuple[Dict[str, Any], bool]]) -> str:
    """Why a running liquidation is over ("target", "sold"), or "" while it is not.
    ``accounts``: every account that takes part (panel.read) with whether its inventory is sold."""
    if not accounts:
        return ""
    purses = [account["purse"] for account, _inventory in accounts if account["purse"] is not None]
    if plan.target and purses and sum(purses) >= plan.target:
        return "target"
    if all(sold_out(account, inventory, plan.last.get(account["name"], {}).get("bids asked", 0) >= BIDS_TRIES)
           for account, inventory in accounts):
        return "sold"
    return ""

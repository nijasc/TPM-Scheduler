"""Keeping an account's auction house in order, by itself.

TPM claims a sale when the game says so and lists what it buys. Where that fails (a restart
in between, a full inventory, a menu that did not open) things are left lying: coins of
sold auctions, items that wait in "View Bids", expired auctions, items that were bought and
never listed. Nobody notices until the purse is empty and the inventory full.

So after every start of TPM, and every quarter of an hour from then on, the scheduler has
the bot go through it once, one step at a time with a pause between them:

    collect   claim the coins of auctions that sold, where some wait
    sell      list what the bot itself brought into the inventory and did not get to list;
              or, where "Sell regularly" is switched on for the account, everything in the
              inventory that can be sold. First of all, because it makes room: what is
              claimed next needs a place in the inventory
    bids      look at what the account bid on, and claim what has ended there (an item that
              was bought while the inventory was full waits there, for one)
    relist    list expired auctions again, where there are any
    sell      once more: what was just claimed is listed in the same round

Each step is the console command the Items tab sends; TPM does the clicking and refuses
what it cannot do safely (Panel.js). A step that is not needed is left out. An account that
is on hold is left alone: selling out goes through all of this itself (liquidate.py).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

EVERY = 900.0           # a round every quarter of an hour ...
SETTLE = 60.0           # ... the first one this long after the account showed up in SkyBlock
BETWEEN = 30.0          # between two steps of a round
ROUND = ("collect", "sell", "bids", "relist", "sell")

COMMANDS = {
    "bids": "/nt bids",
    "collect": "/nt collect",
    "relist": "/nt relist",
    "sell all": "/nt sell all",
    "sell bought": "/nt sell bought",
}
WORDS = {
    "bids": "looking at its bids",
    "collect": "collecting sold auctions",
    "relist": "listing expired auctions again",
    "sell all": "listing its inventory",
    "sell bought": "listing what it bought",
}


def needed(step: str, account: Dict[str, Any], sell_all: bool) -> Optional[str]:
    """What a step of a round comes to for an account (panel.read) as it stands, or None where
    there is nothing to do. ``sell_all``: "Sell regularly" is on for the account."""
    totals = account["totals"]
    if step == "bids":
        # Always: what the account bid on is only known from looking, and what has ended there
        # (an item that was bought while the inventory was full, for one) waits until somebody does.
        return "bids"
    if step == "collect":
        return "collect" if totals["sold_count"] else None
    if step == "relist":
        return "relist" if totals["expired_count"] else None
    if step == "sell":
        slots = account["slots"]
        if slots is not None and slots["used"] >= slots["max"]:
            return None             # no auction slot is free: next round
        items = [item for item in (account.get("inventory") or {}).get("items") or []
                 if not item["keep"] and item["value"] is not None]
        if sell_all and items:
            return "sell all"
        if any(item["bought"] for item in items):
            return "sell bought"
    return None


# A step that failed this often in a row is told on the dashboard, as long as its last failure
# is not older than STALE (a step that is no longer needed is not tried again, and would
# otherwise be told for ever).
TROUBLE = 2
STALE = 3 * EVERY

# The step a command belongs to, for telling: "sell all" and "sell bought" are both listing.
KIND = {"bids": "bids", "collect": "collect", "relist": "relist", "sell all": "sell", "sell bought": "sell"}


class Rounds:
    """Where each account is in its round, for one run of TPM, and how its steps went.

    The steps click through menus of the game. Nothing here can see those menus: what tells
    whether a step worked is the note the bot leaves after every request (Panel.js), with
    what it did or why it could not. Each note is read once, as the answer to the step that
    was asked last; a step that fails again and again is trouble worth telling."""

    def __init__(self) -> None:
        self.accounts: Dict[str, Dict[str, Any]] = {}
        # account -> (step, when it was asked, by the wall clock), until the bot's answer is read
        self.asked: Dict[str, Any] = {}
        # account -> step -> {"times": failures in a row, "text": what the bot said, "at": when}
        self.failed: Dict[str, Dict[str, Dict[str, Any]]] = {}

    def reset(self) -> None:
        """TPM was started: every account begins again, with a first round. What failed before
        is kept: a restart does not change the game's menus."""
        self.accounts = {}
        self.asked = {}

    def sent(self, name: str, step: str, wall: float) -> None:
        """A step (a key of COMMANDS) was asked of an account just now."""
        self.asked[name] = (KIND.get(step, step), wall)

    def heard(self, account: Dict[str, Any]) -> None:
        """Read the bot's answer to what was asked last, once it is there."""
        name = account["name"]
        asked = self.asked.get(name)
        note = account.get("note")
        if asked is None or not note or note.get("at") is None:
            return
        step, when = asked
        if note["at"] < int(when):
            return                              # still the answer to something earlier
        del self.asked[name]
        book = self.failed.setdefault(name, {})
        if note.get("ok"):
            book.pop(step, None)
        else:
            entry = book.setdefault(step, {"times": 0})
            entry.update(times=entry["times"] + 1, text=str(note.get("text") or "")[:300], at=note["at"])

    def troubles(self, wall: float) -> List[Dict[str, Any]]:
        """The steps that keep failing, as [{account, step, times, text, at}]."""
        found = []
        for name in sorted(self.failed):
            for step in sorted(self.failed[name]):
                entry = self.failed[name][step]
                if entry["times"] >= TROUBLE and wall - entry["at"] <= STALE:
                    found.append({"account": name, "step": step, "times": entry["times"], "text": entry["text"], "at": entry["at"]})
        return found

    def step(self, account: Dict[str, Any], sell_all: bool, now: float) -> Optional[str]:
        """The step an account should take now (a key of COMMANDS), or None. Call it again and
        again; ``now`` is a clock that only runs forward."""
        if not account["live"] or account["hold"]:
            return None
        state = self.accounts.get(account["name"])
        if state is None:
            state = self.accounts[account["name"]] = {"seen": now, "round": None, "left": [], "last": -1e9}
        if not state["left"]:
            if state["round"] is None:
                if now - state["seen"] < SETTLE:
                    return None                 # it only just arrived: TPM is still getting ready
            elif now - state["round"] < EVERY:
                return None                     # the last round is not long ago
            state["round"] = now
            state["left"] = list(ROUND)
        while state["left"]:
            if now - state["last"] < BETWEEN:
                return None
            command = needed(state["left"].pop(0), account, sell_all)
            if command is not None:
                state["last"] = now
                return command
        return None

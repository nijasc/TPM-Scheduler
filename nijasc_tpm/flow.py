"""What became of the flips: how many came, and why the others were not bought.

A bot can be online for an hour and buy nothing, and the reason is in lines nobody reads.
Coflnet says once a minute how many flips the account's own settings blocked. TPM says for
every flip Coflnet sends that it tries to buy it, then that it opened it, that it had to
wait because it was busy, or that it was not where it flips. The game says that somebody
else was faster, or that the purse is too small.

This counts those lines, a minute at a time, and adds up the last hour. Nothing is asked of
the bot for it and nothing is typed into its console: it only reads what is printed anyway.

Every line is recognised at its start only, and with several accounts in one TPM after the
"<account>: " TPM puts in front of what the game says. Chat from other players starts with
who wrote it, so a chat message cannot pose as one of these lines.
"""

from __future__ import annotations

import re
import time
from typing import Dict, Optional, Sequence

WINDOW = 60                 # minutes that are added up
KINDS = ("offered", "blocked", "bought", "lost", "busy", "away", "poor")

# TPM, for every flip Coflnet sends (tpm/TPM-bot/CoflWs.js)
_OFFERED = re.compile(r"^\[TPM\] [A-Za-z0-9_]{1,16} is trying to purchase .{1,200} for \S{1,20} \(target \S{1,20}\)\Z")
# ... the bot was in a menu or in the middle of something: the flip waits, and is mostly gone by then
_BUSY = re.compile(r"^\[TPM\] .{1,200} added to pipeline because .{1,200}!\Z")
# ... the bot was on its way to its island, or not ready yet
_AWAY = re.compile(r"^\[TPM\] Can't open flips while .{1,40} :\(\Z")
# ... the auction showed a potato: somebody had bought it already
_POTATO = "[TPM] Potatoed :("
# Coflnet, once a minute: how many flips the account's settings blocked. The words have changed
# over time ("there were 135 flips blocked by your filter the last minute", "Your settings
# blocked 135 in the last minute"); the number is the first one in the line.
_BLOCKED = re.compile(r"^\[Coflnet\]:\s+(?=.{0,160}\bblocked\b)(?=.{0,160}\bminute\b)\D{0,80}(\d{1,3}(?:,\d{3}){0,3}|\d{1,9})\b")
# The game, to the account itself
_BOUGHT = re.compile(r"^You purchased .{1,200} for [\d,]{1,20} coins!\Z")
_LOST = ("This auction wasn't found!", "This auction is unavailable!", "This auction has expired!",
         "There was an error with the auction house!")
_POOR = ("You don't have enough coins to afford this bid!", "You cannot afford this bid!")
_ACCOUNT_PREFIX = re.compile(r"^([A-Za-z0-9_]{1,16}): (.+)\Z")


def kind_of(line: str, accounts: Sequence[str] = ()) -> Optional[Dict[str, int]]:
    """What one cleaned console line says about a flip: {kind: how many}, or None."""
    if line.startswith("[TPM] "):
        if _OFFERED.match(line):
            return {"offered": 1}
        if line == _POTATO:
            return {"lost": 1}
        if _AWAY.match(line):
            return {"away": 1}
        if _BUSY.match(line):
            return {"busy": 1}
        return None
    if line.startswith("[Coflnet]"):
        # what another Coflnet user wrote is passed on with "[Chat]": that is not Coflnet counting
        match = _BLOCKED.match(line) if "[Chat]" not in line else None
        return {"blocked": int(match.group(1).replace(",", ""))} if match else None
    if len(accounts) > 1:
        # With several accounts TPM puts "<account>: " in front of what the game says.
        prefixed = _ACCOUNT_PREFIX.match(line)
        if prefixed and prefixed.group(1) in accounts:
            line = prefixed.group(2)
    if _BOUGHT.match(line):
        return {"bought": 1}
    if line.startswith(_LOST):
        return {"lost": 1}
    if line in _POOR:
        return {"poor": 1}
    return None


class Flow:
    """The flips of the last hour, counted by what became of them."""

    def __init__(self, now: Optional[float] = None):
        self.since = time.time() if now is None else now        # from when on lines were counted
        self.minutes: Dict[int, Dict[str, int]] = {}
        self.offered_at = 0.0       # when Coflnet last sent a flip: they come in bursts (see Instance.upkeep_step)

    def feed(self, line: str, accounts: Sequence[str] = (), now: Optional[float] = None) -> bool:
        """Look at one cleaned console line. True if it was about a flip."""
        found = kind_of(line, accounts)
        if not found:
            return False
        now = time.time() if now is None else now
        if "offered" in found:
            self.offered_at = now
        minute = int(now // 60)
        bucket = self.minutes.setdefault(minute, {})
        for kind, count in found.items():
            bucket[kind] = bucket.get(kind, 0) + count
        if len(self.minutes) > WINDOW + 5:
            self._forget(minute)
        return True

    def _forget(self, minute: int) -> None:
        for old in [key for key in self.minutes if key <= minute - WINDOW]:
            del self.minutes[old]

    def reset(self, now: Optional[float] = None) -> None:
        self.since = time.time() if now is None else now
        self.minutes.clear()

    def view(self, now: Optional[float] = None) -> Dict[str, int]:
        """The sums of the last hour. "minutes" is how much of the hour was counted at all:
        less than sixty for a while after the scheduler started."""
        now = time.time() if now is None else now
        minute = int(now // 60)
        self._forget(minute)
        sums = {kind: 0 for kind in KINDS}
        for key, bucket in self.minutes.items():
            if key > minute:
                continue
            for kind in KINDS:
                sums[kind] += bucket.get(kind, 0)
        sums["minutes"] = max(0, min(WINDOW, int((now - self.since) // 60)))
        return sums

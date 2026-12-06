"""Coflnet's plans across several Minecraft accounts, read and changed through the bot.

A paid Coflnet plan belongs to a Coflnet account (an e-mail address), not to a Minecraft
account. It covers one Minecraft account at a time: the "default" one. Further Minecraft
accounts get a plan through "slots", bought on Coflnet and assigned to one account each
(older purchases are "licenses", which work the same way). Coflnet has no page for moving
these around; it is done in the game, with

    /cofl licenses list                      the licenses, and which account is the default
    /cofl licenses slots                     the slots, and whom each is assigned to
    /cofl licenses default <name>            use the account's own plan on <name>
    /cofl licenses slots <id> <name|clear>   assign a slot, or take it back
    /cofl licenses use <id> <name>           move a license
    /cofl licenses refresh                   read the end dates again

(Coflnet's SkyModCommands, Commands/State/LicensesCommand.cs.) This module builds exactly
those commands, from checked parts, and reads what Coflnet answers. Buying is not among
them: that stays on Coflnet's own page.

The answers are text meant for a chat window. What is recognised in them is handed on in
parts; all of it is handed on as lines as well, so that an answer that reads differently
from what is expected here is still shown.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import panel

_SLOT = re.compile(r"^[0-9]{1,12}\Z")
_LICENSE = re.compile(r"^[0-9]{1,3}\Z")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}\Z")

PREFIX = "[Coflnet]:"
BURST = 0.05            # lines of one message arrive together: closer than this to the one before
MAX_LINES = 60

# Text that can be clicked in the game reaches a bot as plain text. Coflnet then numbers it
# (MinecraftSocket.Dialog, for the kind of client TPM is): "Text(1)" where the text stands,
# and "(1) /cofl what a click does" after the message, on the same line or on lines of its own.
_CLICK_NOTE = re.compile(r"\s*\(\d{1,2}\)\s+/\S.*$")
_CLICK_MARK = re.compile(r"(?<=\S)\(\d{1,2}\)(?=\s|$)")

_ROW = re.compile(r"^(\d{1,3})>\s+(\S{1,40})\s+([A-Z_]{3,30})\s+(.{1,40}?)\s*\Z")
# An expired license has no number in front of its ">". At the start of a line the scheduler
# takes a ">" for TPM's prompt and removes it, so the row arrives with or without it.
_ROW_EXPIRED = re.compile(r"^(?:>\s+)?([A-Za-z0-9_.]{1,40})\s+([A-Z_]{3,30})\s+expired\b")
_DEFAULT = re.compile(r"\bYour default account is ([A-Za-z0-9_]{1,16})\b")
_UNCOVERED = re.compile(r"\bYou don't have a license for ([A-Za-z0-9_]{1,16})\b")
_SLOT_ROW = re.compile(r"^(\d{1,12}): ([A-Z_]{3,30}) until ([0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9:]{5,8})Z?, assigned to (\S{1,40})\Z")
_SLOT_OTHER = re.compile(r"^([A-Z_]{3,30}) until ([0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9:]{5,8})Z?: owned and managed by another account\Z")
_BUTTONS = re.compile(r"\s*\[?\s*\[?(?:EXTEND|RENEW)\]?\s*\]?\s*$")      # what can be clicked behind a license


class NotACommand(ValueError):
    """What was asked for is not one of the licence commands; the text says why."""


def command(do: Any, name: Any = None, number: Any = None) -> str:
    """The command for Coflnet, built from parts that were checked: nothing that was typed
    into a page reaches the game's chat unless it is a Minecraft name or a number."""
    if do in ("list", "slots", "refresh"):
        return "/cofl licenses " + do
    if do in ("default", "assign", "use"):
        if not isinstance(name, str) or not panel._NAME.match(name):
            raise NotACommand("That is not a Minecraft name.")
    if do == "default":
        return "/cofl licenses default " + name
    number = str(number) if isinstance(number, int) and not isinstance(number, bool) else number
    if do in ("assign", "release"):
        if not isinstance(number, str) or not _SLOT.match(number):
            raise NotACommand("That is not the number of a slot.")
        return "/cofl licenses slots %s %s" % (number, name if do == "assign" else "clear")
    if do == "use":
        if not isinstance(number, str) or not _LICENSE.match(number):
            raise NotACommand("That is not the number of a license.")
        return "/cofl licenses use %s %s" % (number, name)
    raise NotACommand("Unknown action.")


def answer(heard: Sequence[Tuple[float, str]]) -> List[str]:
    """Coflnet's lines among everything TPM printed (``heard``: when, what).

    A message of Coflnet's starts with its prefix; a message of several lines goes on without
    it, in the same breath. Lines from anybody else (the game's chat, TPM itself) are left out.
    """
    lines: List[str] = []
    last: Optional[float] = None
    for stamp, line in heard:
        if line.startswith(PREFIX):
            lines.append(line)
            last = stamp
        elif last is not None and stamp - last <= BURST and line.strip() and not line.startswith("["):
            lines.append(line)
            last = stamp
        else:
            last = None
    return lines[:MAX_LINES]


def clean(line: str) -> str:
    """A line of Coflnet's as it reads: without its prefix and without the numbers and notes
    that stand in for what can be clicked in the game. A line that is only such a note is empty."""
    text = line[len(PREFIX):] if line.startswith(PREFIX) else line
    text = _CLICK_NOTE.sub("", text)
    text = _CLICK_MARK.sub("", text)
    return re.sub(r"\s+", " ", text).strip()[:240]


def tier(name: str) -> str:
    """PREMIUM_PLUS -> Premium Plus."""
    return " ".join(word.capitalize() for word in name.split("_") if word)[:30]


def read(lines: Sequence[str]) -> Dict[str, Any]:
    """What Coflnet's answer says, as far as it is recognised, and all of it as text."""
    result: Dict[str, Any] = {"licenses": [], "slots": [], "default": None, "uncovered": None, "said": []}
    for line in lines:
        text = clean(line)
        if not text:
            continue
        result["said"].append(text)
        row = _BUTTONS.sub("", text)
        match = _ROW.match(row)
        if match:
            result["licenses"].append({"id": int(match.group(1)), "name": match.group(2)[:16], "tier": tier(match.group(3)),
                                       "left": match.group(4), "expired": False})
            continue
        match = _ROW_EXPIRED.match(row)
        if match:
            result["licenses"].append({"id": None, "name": match.group(1)[:16], "tier": tier(match.group(2)), "left": "", "expired": True})
            continue
        match = _SLOT_ROW.match(text)
        if match:
            whom = match.group(4)
            result["slots"].append({"id": int(match.group(1)), "tier": tier(match.group(2)), "until": match.group(3), "own": True,
                                    "assigned": whom.replace("-", "").lower() if _UUID.match(whom) else None,
                                    "free": whom == "nobody"})
            continue
        match = _SLOT_OTHER.match(text)
        if match:
            result["slots"].append({"id": None, "tier": tier(match.group(1)), "until": match.group(2), "own": False,
                                    "assigned": None, "free": False})
            continue
        match = _DEFAULT.search(text)
        if match:
            result["default"] = match.group(1)
        match = _UNCOVERED.search(text)
        if match:
            result["uncovered"] = match.group(1)
    return result

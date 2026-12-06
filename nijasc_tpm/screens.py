"""Pictures of what the bot sees, and the library that keeps them.

TPM has no graphics, so there is no screenshot in the usual sense. But TPM writes down
everything a player would have on the screen (tpm/TPM-bot/Screen.js, the file
``SavedData/screen-<account>.json``): the scoreboard, the chat, the line above the
hotbar, the open menu with its items, the inventory, health and food. The dashboard
draws that the way the game lays it out.

This module reads the file and keeps pictures of it: one whenever the dashboard asks,
and one every quarter of an hour by itself, so that there is something to look back at.
It also says where the bot is (its island, the hub, a lobby, limbo): the scoreboard of
the picture tells.

As with everything another program wrote, nothing in the file is trusted: every value
is checked for its type and size, and what is unexpected is dropped. Chat is other
people's text; it is only ever shown as text.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import panel
from .fsutil import atomic_write, read_regular

VERSION = 1
MAX_FILE = 512 * 1024
FRESH = 90.0                # TPM writes every 15 seconds; older than this and nobody is there
KEEP = 400                  # pictures per account: about four days at one every quarter of an hour
CHAT_LINES = 14
BOARD_LINES = 20
MAX_SLOTS = 90

_ID = re.compile(r"^[0-9]{9,11}[am]\Z")
_STATE = re.compile(r"^[A-Za-z ]{0,30}\Z")


def file_for(saved_data: Path, name: str) -> Optional[Path]:
    """Where TPM writes the account's screen, or None for a name that cannot be an account."""
    if not isinstance(name, str) or not panel._NAME.match(name):
        return None
    return saved_data / ("screen-%s.json" % name)


def _line(value: Any, limit: int) -> str:
    """A line of the game's text: its colour codes (§) stay, anything that could play tricks
    with a terminal or a page does not."""
    return panel._text(value, limit)


def _decimal(value: Any, low: float, high: float) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or not low <= value <= high:
        return None
    return round(float(value), 1)


def _items(raw: Any, max_slot: int) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []
    if not isinstance(raw, list):
        return found
    for entry in raw[:MAX_SLOTS]:
        item = panel._item(entry, max_slot)
        if item is None or item["slot"] < 0:
            continue
        item.pop("uuid", None)          # a picture, not a handle on the item
        found.append(item)
    return found


def clean(raw: Any, name: str, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """A picture as TPM wrote it, checked. None when it is not one."""
    if not isinstance(raw, dict) or raw.get("v") != VERSION:
        return None
    at = panel._time(raw.get("at"))
    if at is None:
        return None
    now = time.time() if now is None else now
    state = raw.get("state")
    shot: Dict[str, Any] = {
        "name": name,
        "at": at,
        "live": 0 <= now - at <= FRESH,
        "state": state if isinstance(state, str) and _STATE.match(state) else "",
        "health": _decimal(raw.get("health"), 0, 10 ** 6),
        "food": _decimal(raw.get("food"), 0, 100),
        "held": panel._number(raw.get("held"), 0, 8),
        "position": None,
        "scoreboard": None,
        "chat": [],
        "bar": _line(raw.get("bar"), 240),
        "window": None,
        "inventory": _items(raw.get("inventory"), 44),
    }
    position = raw.get("position")
    if isinstance(position, dict):
        place = {axis: _decimal(position.get(axis), -3 * 10 ** 7, 3 * 10 ** 7) for axis in ("x", "y", "z")}
        if all(value is not None for value in place.values()):
            shot["position"] = place
    board = raw.get("scoreboard")
    if isinstance(board, dict) and isinstance(board.get("lines"), list):
        shot["scoreboard"] = {"title": _line(board.get("title"), 60),
                              "lines": [_line(line, 80) for line in board["lines"][:BOARD_LINES]]}
    if isinstance(raw.get("chat"), list):
        lines = [_line(line, 240) for line in raw["chat"][-CHAT_LINES:]]
        shot["chat"] = [line for line in lines if line]
    window = raw.get("window")
    if isinstance(window, dict):
        # A menu has as many slots as it says, and no item sits outside them. A size that no
        # menu has leaves an empty one.
        size = panel._number(window.get("size"), 0, MAX_SLOTS) or 0
        shot["window"] = {"title": _line(window.get("title"), 60), "size": size,
                          "items": [item for item in _items(window.get("items"), MAX_SLOTS - 1) if item["slot"] < size]}
    return shot


# -- where the bot is ----------------------------------------------------------------
#
# The scoreboard says it. SkyBlock's has a line with the area the player stands in
# ("⏣ Your Island", "⏣ Village"); a lobby has a scoreboard of its own ("HYPIXEL"); limbo has
# none, and says so in the chat when a player arrives there. (TPM's scoreboard is never one
# of the server before: mineflayer drops it whenever the bot is sent to another server.)

_CODES = re.compile(r"§.")
_AREA = re.compile(r"[⏣ф]\s*(.*)$")                 # ф is what the Rift has in the place of ⏣
_NOT_A_NAME = re.compile(r"[^\w '’().:&/-]")        # what the game puts between the letters of a line
_SPACES = re.compile(r"\s+")
# The scoreboard names the area, not the island it belongs to. These are the hub's.
_HUB = frozenset(area.lower() for area in (
    "Village", "Auction House", "Bazaar Alley", "Bank", "Community Center", "Election Room", "Farm", "Farmhouse",
    "Forest", "Graveyard", "Coal Mine", "Mountain", "Wilderness", "Ruins", "Colosseum", "High Level", "Fashion Shop",
    "Flower House", "Library", "Tavern", "Blacksmith", "Builder's House", "Canvas Room", "Fisherman's Hut",
    "Unincorporated", "Museum", "Wizard Tower", "Thaumaturgist", "Hexatorum", "Pet Care", "Catacombs Entrance",
    "Archery Range", "Artist's Abode", "Trade Center", "Shen's Auction", "Regal Residence", "Taylor's Shop"))
_LIMBO = ("limbo", "you are afk")                   # "You were spawned in Limbo.", "You are AFK. Move around to return from AFK."


def _plain(value: Any) -> str:
    return _CODES.sub("", value) if isinstance(value, str) else ""


def _name(text: str, limit: int = 40) -> str:
    """The name of a place as a line of the scoreboard has it, without the signs around it."""
    return _SPACES.sub(" ", _NOT_A_NAME.sub("", text)).strip()[:limit].strip()


def location(shot: Any) -> Optional[Dict[str, str]]:
    """Where the account is, read off the scoreboard of a picture. None where that cannot be
    told (no picture; or no scoreboard, which is how the moment between two servers looks).

    "kind" is one of: "island" (its own island), "visit" (somebody else's), "hub", "skyblock"
    (anywhere else in SkyBlock), "lobby", "limbo". "label" is what to call the place and
    "area" what the scoreboard itself says ("" where it names nothing).
    """
    if not isinstance(shot, dict):
        return None
    board = shot.get("scoreboard")
    board = board if isinstance(board, dict) else {}
    title = _plain(board.get("title")).strip()
    lines = [_plain(line) for line in board["lines"]] if isinstance(board.get("lines"), list) else []
    if not title and not any(line.strip() for line in lines):
        # Limbo has no scoreboard, and neither has the moment between two servers. What the
        # chat said last tells them apart: in limbo that is where the player was put.
        chat = shot.get("chat")
        said = " ".join(_plain(line) for line in chat[-3:]).lower() if isinstance(chat, list) else ""
        return {"kind": "limbo", "label": "Limbo", "area": ""} if any(words in said for words in _LIMBO) else None
    areas = [_name(match.group(1)) for match in (_AREA.search(line) for line in lines) if match]
    if not areas and "SKYBLOCK" not in title.upper():
        game = _name(title)
        return {"kind": "lobby", "label": "Lobby", "area": "" if game.upper() == "HYPIXEL" else game.title()}
    area = areas[0] if areas else ""
    if area.lower() == "your island":
        return {"kind": "island", "label": "Private Island", "area": area}
    if "GUEST" in title.upper() or any("✌" in line for line in lines):       # ✌: how many guests an island has
        return {"kind": "visit", "label": "Visiting an island", "area": area}
    if area.lower() in _HUB:
        return {"kind": "hub", "label": "Hub", "area": area}
    return {"kind": "skyblock", "label": area or "SkyBlock", "area": area}


def written(saved_data: Path, name: str) -> int:
    """When TPM last wrote the account's screen (in nanoseconds; 0 when it never did)."""
    path = file_for(saved_data, name)
    try:
        return os.stat(str(path)).st_mtime_ns if path is not None else 0
    except OSError:
        return 0


def read(saved_data: Path, name: str, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """What is on the account's screen as TPM last wrote it down, or None."""
    path = file_for(saved_data, name)
    if path is None:
        return None
    data = read_regular(path, MAX_FILE)
    if data is None:
        return None
    try:
        raw = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    return clean(raw, name, now)


class Library:
    """The pictures that were kept of one account: files in one folder, newest wins.

    A picture's name is the second it shows and how it came about: ``1796420934a.json``
    was taken by itself ("a"), ``…m.json`` because somebody asked ("m").
    """

    def __init__(self, folder: Path):
        self.folder = Path(folder)

    def _names(self) -> List[str]:
        try:
            names = os.listdir(str(self.folder))
        except OSError:
            return []
        return sorted(name[:-5] for name in names if name.endswith(".json") and _ID.match(name[:-5]))

    def list(self) -> List[Dict[str, Any]]:
        """Every picture, newest first: when it was taken and whether somebody asked for it."""
        return [{"id": ident, "at": int(ident[:-1]), "auto": ident.endswith("a")} for ident in reversed(self._names())]

    def newest(self, auto: Optional[bool] = None) -> Optional[int]:
        """When the newest picture was taken (of those taken by themselves, or asked for)."""
        names = [name for name in self._names() if auto is None or name.endswith("a" if auto else "m")]
        return int(names[-1][:-1]) if names else None

    def add(self, shot: Dict[str, Any], auto: bool) -> Optional[Dict[str, Any]]:
        """Keep a picture. Returns how it is listed, or None when it could not be written.
        The same moment is kept once: asked for wins over taken by itself."""
        at = int(shot["at"])
        ident = "%d%s" % (at, "a" if auto else "m")
        if not _ID.match(ident):
            return None
        other = "%d%s" % (at, "m" if auto else "a")
        if auto and (self.folder / (other + ".json")).exists():
            return {"id": other, "at": at, "auto": False}
        kept = dict(shot)
        kept.pop("live", None)
        try:
            self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            atomic_write(self.folder / (ident + ".json"), json.dumps(kept, ensure_ascii=False), 0o600)
        except OSError:
            return None
        if not auto:
            with contextlib.suppress(OSError):
                (self.folder / (other + ".json")).unlink()
        self._forget()
        return {"id": ident, "at": at, "auto": auto}

    def get(self, ident: Any) -> Optional[Dict[str, Any]]:
        """One picture, checked again as it is read (the file may have been touched)."""
        if not isinstance(ident, str) or not _ID.match(ident):
            return None
        path = self.folder / (ident + ".json")
        data = read_regular(path, MAX_FILE)
        if data is None:
            return None
        try:
            raw = json.loads(data.decode("utf-8"))
        except (ValueError, RecursionError):
            return None
        if not isinstance(raw, dict):
            return None
        name = raw.get("name")
        shot = clean(dict(raw, v=VERSION), name if isinstance(name, str) and panel._NAME.match(name) else "", now=0)
        if shot is None:
            return None
        shot.pop("live", None)
        shot.update(id=ident, auto=ident.endswith("a"))
        return shot

    def delete(self, ident: Any) -> bool:
        if not isinstance(ident, str) or not _ID.match(ident):
            return False
        try:
            (self.folder / (ident + ".json")).unlink()
        except OSError:
            return False
        return True

    def clear(self) -> int:
        """Delete every picture. Returns how many there were."""
        names = self._names()
        for ident in names:
            with contextlib.suppress(OSError):
                (self.folder / (ident + ".json")).unlink()
        return len(names)

    def _forget(self) -> None:
        names = self._names()
        for ident in names[: max(0, len(names) - KEEP)]:
            with contextlib.suppress(OSError):
                (self.folder / (ident + ".json")).unlink()

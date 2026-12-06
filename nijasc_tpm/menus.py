"""The game's menus as TPM recorded them, for the checks that run before every release.

Everything in TPM that clicks through a menu was written from memory of what that menu looks
like. TPM can write down the menus the server really sends (tpm/TPM-bot/Recorder.js,
``/nt record on``): files in ``SavedData/menus/``, a few per title. With those in
``tpm/test/menus/`` every release is checked against what the game really shows.

This module is the scheduler's side of making that one button on the dashboard: it says which
menus were recorded and which of the ones that matter are still missing, and hands all of
them out as one archive, with the names of other players taken out (TPM replaces the bot's
own name; sellers and buyers are in the lore of an auction and would stay).

The files are TPM's: they are read as ordinary files of a sensible size or not at all, and a
file that is no recording is left out.
"""

from __future__ import annotations

import base64
import binascii
import io
import json
import os
import re
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set

from .fsutil import read_regular

RECORD_FOR = 30 * 60.0          # recording switches itself off after this long
MAX_FILES = 150                 # what TPM keeps at most
MAX_BYTES = 1024 * 1024         # a recording is far smaller
MAX_DEPTH = 40                  # how deep a recording's data is nested at most (a menu's is about ten deep)
MAX_PEOPLE = 200                # how many players one menu names at most (a page of auctions names a few dozen)
_FILE = re.compile(r"^([a-z0-9]+(?:-[a-z0-9]+)*)-(\d{8})-(\d{6})-\d{3}\.json\Z")
# The menus TPM clicks through: the start of the file's name, and what the menu is called.
WANTED = (
    ("auction-house", "Auction House"), ("manage-auctions", "Manage Auctions"), ("create-bin-auction", "Create BIN Auction"),
    ("bin-auction-view", "BIN Auction View"), ("confirm-purchase", "Confirm Purchase"), ("auction-view", "Auction View"),
    ("your-bids", "Your Bids"), ("skyblock-menu", "SkyBlock Menu"),
)
# Who an auction's lore names: "Seller: [MVP+] Someone", "Buyer: Someone", "Bidder: ..."
_BASE64 = re.compile(r"^[A-Za-z0-9+/]+={0,2}\Z")
_PERSON = re.compile(r"^(?:Seller|Buyer|Bidder|Top bid by|Owner|Winner|Co-op|Sold to|By|From): (?:\[[A-Za-z+]{1,9}\] )?([A-Za-z0-9_]{3,16})\b")
README = """Menus of the game as TPM recorded them.

Copy the .json files into tpm/test/menus/ of the repository and commit them: the checks that
run before every release (tpm/test/menus.test.js) then read every one of them.

The bot's own name was replaced by "Player" when they were written, and the names of other
players that the menus showed (sellers, buyers) by "Someone" when this archive was made. The
skin data of players' heads, which names the player too, was taken out. What stays is the
number a head carries for its player (its profile id): look for "profile" in a file before
you publish it, if a menu showed heads.
"""


def folder_of(saved_data: Path) -> Path:
    return Path(saved_data) / "menus"


def _names(folder: Path) -> List[str]:
    try:
        found = sorted(name for name in os.listdir(str(folder)) if _FILE.match(name))
    except OSError:
        return []
    return found[-MAX_FILES:]


def listing(folder: Path) -> Dict[str, Any]:
    """What was recorded: how many files, which menus (by the start of the file's name, with
    how many and when last), and which of the menus that matter are there."""
    titles: Dict[str, Dict[str, Any]] = {}
    names = _names(folder)
    for name in names:
        match = _FILE.match(name)
        assert match is not None
        entry = titles.setdefault(match.group(1), {"menu": match.group(1), "count": 0, "newest": ""})
        entry["count"] += 1
        entry["newest"] = max(entry["newest"], "%s-%s" % (match.group(2), match.group(3)))
    return {
        "files": len(names),
        "menus": sorted(titles.values(), key=lambda entry: entry["menu"]),
        "wanted": [{"title": title, "seen": slug in titles} for slug, title in WANTED],
    }


def _people(recording: Any) -> Set[str]:
    """The players a recording names in the lore of its items."""
    found: Set[str] = set()
    slots = recording.get("slots") if isinstance(recording, dict) else None
    for slot in slots if isinstance(slots, list) else []:
        says = slot.get("says") if isinstance(slot, dict) else None
        lore = says.get("lore") if isinstance(says, dict) else None
        for line in lore if isinstance(lore, list) else []:
            match = _PERSON.match(line.strip()) if isinstance(line, str) else None
            if match and match.group(1) not in ("Player", "Someone"):
                found.add(match.group(1))
    return found


def _skin(value: str) -> bool:
    """True for the data of a player's head: text in base64 that names the skin, and with it
    the player ("profileName", "profileId") whose head an item shows."""
    if len(value) < 60 or len(value) > 20000 or not _BASE64.match(value):
        return False
    try:
        inside = base64.b64decode(value + "=" * (-len(value) % 4), validate=False)
    except (ValueError, binascii.Error):
        return False
    return b"textures" in inside or b"profileId" in inside or b"profileName" in inside


def shallow(value: Any, limit: int = MAX_DEPTH) -> bool:
    """True if ``value`` is nested no deeper than ``limit``. A recording never is; a file made
    to be deep costs memory by the square of its depth when it is written out again."""
    level = [value]
    for _ in range(limit + 1):
        below = []
        for item in level:
            if isinstance(item, dict):
                below.extend(item.values())
            elif isinstance(item, list):
                below.extend(item)
        if not below:
            return True
        level = below
    return False


def scrubbed(recording: Any, keep: Sequence[str] = ()) -> Any:
    """``recording`` with every player it names replaced by "Someone", wherever the name
    stands (the readable lore and the item data as the server sent it), and without the skin
    data of players' heads, which says whose head it is."""
    people = sorted((name for name in _people(recording) if name not in keep), key=len, reverse=True)
    # The name as a word of its own. In the item's data a colour code stands right in front of
    # it ("§aSteve"): the letter of the code is not part of a longer name.
    pattern = re.compile(r"(?:(?<=§[0-9A-Za-z])|(?<![A-Za-z0-9_]))(?:%s)(?![A-Za-z0-9_])" % "|".join(re.escape(name) for name in people)) \
        if people else None

    def walk(value: Any, depth: int = 0) -> Any:
        if isinstance(value, str):
            if _skin(value):
                return ""
            return pattern.sub("Someone", value) if pattern is not None else value
        if depth > MAX_DEPTH:
            return value
        if isinstance(value, list):
            return [walk(item, depth + 1) for item in value]
        if isinstance(value, dict):
            return {key: walk(item, depth + 1) for key, item in value.items()}
        return value

    return walk(recording)


def bundle(folder: Path) -> Optional[bytes]:
    """Every recording as one zip archive (``menus/<file>``, and a note on where they go), with
    other players' names taken out. None when there is nothing to hand out."""
    out = io.BytesIO()
    count = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in _names(folder):
            data = read_regular(folder / name, MAX_BYTES)
            if data is None:
                continue
            try:
                recording = json.loads(data.decode("utf-8"))
            except (ValueError, RecursionError):
                continue
            if not isinstance(recording, dict) or recording.get("v") != 1 or not isinstance(recording.get("slots"), list):
                continue
            # What is no menu the game ever sent is left out: nested without end, or naming more
            # players than a menu has room for. Either would cost minutes or all of the memory.
            if not shallow(recording) or len(_people(recording)) > MAX_PEOPLE:
                continue
            archive.writestr("menus/" + name, json.dumps(scrubbed(recording), indent=1, ensure_ascii=False) + "\n")
            count += 1
        if count:
            archive.writestr("menus/READ-ME-FIRST.txt", README)
    return out.getvalue() if count else None

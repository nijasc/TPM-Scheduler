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
_FILE = re.compile(r"^([a-z0-9]+(?:-[a-z0-9]+)*)-(\d{8})-(\d{6})-\d{3}\.json\Z")
# The menus TPM clicks through: the start of the file's name, and what the menu is called.
WANTED = (
    ("auction-house", "Auction House"), ("manage-auctions", "Manage Auctions"), ("create-bin-auction", "Create BIN Auction"),
    ("bin-auction-view", "BIN Auction View"), ("confirm-purchase", "Confirm Purchase"), ("auction-view", "Auction View"),
    ("your-bids", "Your Bids"), ("skyblock-menu", "SkyBlock Menu"),
)
# Who an auction's lore names: "Seller: [MVP+] Someone", "Buyer: Someone", "Bidder: ..."
_PERSON = re.compile(r"^(?:Seller|Buyer|Bidder|Top bid by|Owner|Winner|Co-op|Sold to|By|From): (?:\[[A-Za-z+]{1,9}\] )?([A-Za-z0-9_]{3,16})\b")
README = """Menus of the game as TPM recorded them.

Copy the .json files into tpm/test/menus/ of the repository and commit them: the checks that
run before every release (tpm/test/menus.test.js) then read every one of them.

The bot's own name was replaced by "Player" when they were written, and the names of other
players that the menus showed (sellers, buyers) by "Someone" when this archive was made.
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


def scrubbed(recording: Any, keep: Sequence[str] = ()) -> Any:
    """``recording`` with every player it names replaced by "Someone", wherever the name
    stands (the readable lore and the item data as the server sent it)."""
    people = sorted((name for name in _people(recording) if name not in keep), key=len, reverse=True)
    if not people:
        return recording
    # The name as a word of its own. In the item's data a colour code stands right in front of
    # it ("§aSteve"): the letter of the code is not part of a longer name.
    pattern = re.compile(r"(?:(?<=§[0-9A-Za-z])|(?<![A-Za-z0-9_]))(?:%s)(?![A-Za-z0-9_])" % "|".join(re.escape(name) for name in people))

    def walk(value: Any, depth: int = 0) -> Any:
        if isinstance(value, str):
            return pattern.sub("Someone", value)
        if depth > 40:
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
            archive.writestr("menus/" + name, json.dumps(scrubbed(recording), indent=1, ensure_ascii=False) + "\n")
            count += 1
        if count:
            archive.writestr("menus/READ-ME-FIRST.txt", README)
    return out.getvalue() if count else None

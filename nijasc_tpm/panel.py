"""What TPM writes down about each account for the dashboard.

TPM (tpm/TPM-bot/Panel.js) writes ``SavedData/panel-<account>.json`` every quarter of
a minute: the purse, the inventory with Coflnet's price for each item, the account's
own auctions and the flip settings Coflnet uses. This module reads those files and
turns them into what the dashboard shows, including the sums ("what would I have if
everything sold").

The files are written by another program, so nothing in them is trusted: every value
is checked for its type and size, and anything unexpected is dropped rather than
passed on. A missing, old or broken file is a normal case, not an error.
"""

import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .fsutil import read_regular

VERSION = 1
MAX_FILE = 2 * 1024 * 1024
MAX_COINS = 10 ** 13
MAX_ITEMS = 60
MAX_AUCTIONS = 120
MAX_SETTINGS = 80
MAX_LIST = 100
# TPM writes every 15 seconds; older than this and the bot is not running (any more).
FRESH = 90.0

STATUSES = ("active", "sold", "expired", "ended")

_NAME = re.compile(r"^[A-Za-z0-9_]{1,16}\Z")
_TAG = re.compile(r"^[A-Z0-9_:\-]{1,60}\Z")
_UUID = re.compile(r"^[0-9a-fA-F\-]{8,40}\Z")
_KIND = re.compile(r"^[a-z0-9_]{1,60}\Z")
_KEY = re.compile(r"^[A-Za-z0-9_ \-]{1,60}\Z")
_FINGERPRINT = re.compile(r"[^A-Za-z0-9_]")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f  ]")


def file_for(saved_data: Path, name: str) -> Optional[Path]:
    """Where TPM writes the account's data, or None for a name that cannot be an account."""
    if not isinstance(name, str) or not _NAME.match(name):
        return None
    return saved_data / ("panel-%s.json" % name)


def _text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return _CONTROL.sub("", value).strip()[:limit]


def _number(value: Any, low: int = 0, high: int = MAX_COINS) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    number = int(round(value))
    return number if low <= number <= high else None


def _time(value: Any) -> Optional[int]:
    return _number(value, 1, 4 * 10 ** 9)


def fingerprint(item: Dict[str, Any]) -> str:
    """The short key TPM checks a slot against before it sells from it (Panel.js)."""
    return _FINGERPRINT.sub("", str(item.get("uuid") or item.get("tag") or ""))[:8]


def _item(raw: Any, max_slot: int) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    slot = _number(raw.get("slot"), -1, max_slot)
    name = _text(raw.get("name"), 80)
    if slot is None or not name:
        return None
    tag = _text(raw.get("tag"), 60)
    tag = tag if _TAG.match(tag) else ""
    icon = _text(raw.get("icon"), 60)
    uuid = _text(raw.get("uuid"), 40)
    kind = _text(raw.get("kind"), 60)
    color = _text(raw.get("color"), 1).lower()
    return {
        "slot": slot,
        "name": name,
        "kind": kind if _KIND.match(kind) else "",
        "color": color if color in "0123456789abcdef" and color else "",
        "count": _number(raw.get("count"), 1, 9999) or 1,
        "tag": tag,
        "icon": icon if _TAG.match(icon) else tag,     # the tag Coflnet has a picture for
        "uuid": uuid if _UUID.match(uuid) else "",
    }


def _inventory(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
        return None
    items: List[Dict[str, Any]] = []
    for entry in raw["items"][:MAX_ITEMS]:
        item = _item(entry, 44)
        if item is None or item["slot"] < 9:
            continue
        item["keep"] = _text(entry.get("keep"), 60)
        item["value"] = _number(entry.get("value"), 1)
        # False while TPM has not asked Coflnet for this item's price yet (older TPMs do not say).
        item["priced"] = entry.get("priced") is not False
        # An item the bot itself brought into the inventory (bought, claimed, taken back from
        # the auction house) and has not listed yet, and what it cost where TPM knows that.
        item["bought"] = entry.get("bought") is True
        item["paid"] = _number(entry.get("paid"), 0) if item["bought"] else None
        item["key"] = "%d:%s" % (item["slot"], fingerprint(item)) if fingerprint(item) else ""
        items.append(item)
    return {"at": _time(raw.get("at")), "items": items}


def _auctions(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
        return None
    items: List[Dict[str, Any]] = []
    for entry in raw["items"][:MAX_AUCTIONS]:
        item = _item(entry, 200)
        if item is None:
            continue
        status = entry.get("status")
        item["status"] = status if status in STATUSES else "active"
        item["price"] = _number(entry.get("price"), 0)
        item["bin"] = entry.get("bin") is not False
        item["ends"] = _time(entry.get("ends"))
        item["buyer"] = _text(entry.get("buyer"), 16)
        # From TPM's ledger, where it has the item: what it cost, since when it is listed,
        # how often its price was cut, and what a cut would make it now (or why not).
        item["paid"] = _number(entry.get("paid"), 0)
        item["since"] = _time(entry.get("since"))
        item["cuts"] = _number(entry.get("cuts"), 0, 100) or 0
        item["cut"] = _number(entry.get("cut"), 1)
        item["hold"] = _text(entry.get("hold"), 160)
        item["key"] = fingerprint({"uuid": item["uuid"]}) if item["status"] == "active" and item["uuid"] else ""
        items.append(item)
    # One item is on the auction house once. TPM adds what it lists to the list it last read, so
    # an item it took back and listed again can be there twice until the list is read anew: the
    # later entry is the listing that exists.
    latest = {item["uuid"]: index for index, item in enumerate(items) if item["uuid"]}
    items = [item for index, item in enumerate(items) if not item["uuid"] or latest[item["uuid"]] == index]
    return {"at": _time(raw.get("at")), "items": items}


def _cookie(raw: Any) -> Optional[Dict[str, Any]]:
    """The booster cookie as TPM knows it: whether one is active (None: it has not found out
    yet) and when it runs out. None where TPM says nothing about one: an older TPM, or a bot
    that flips from the hub and needs none."""
    if not isinstance(raw, dict):
        return None
    active = raw.get("active")
    active = active if isinstance(active, bool) else None
    return {"active": active, "ends": _time(raw.get("ends")) if active else None}


def _bids(raw: Any) -> Optional[Dict[str, Any]]:
    """What the account bid on, as TPM last saw it in "View Bids". None when it never looked."""
    if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
        return None
    items: List[Dict[str, Any]] = []
    for entry in raw["items"][:MAX_AUCTIONS]:
        item = _item(entry, 200)
        if item is None:
            continue
        status = entry.get("status")
        item["status"] = status if status in STATUSES else "active"
        item["price"] = _number(entry.get("price"), 0)                  # the top bid
        item["ends"] = _time(entry.get("ends"))
        item["mine"] = entry.get("mine") if isinstance(entry.get("mine"), bool) else None    # whether the top bid is the account's
        item["value"] = _number(entry.get("value"), 0)                  # Coflnet's price for the item
        item["priced"] = entry.get("priced") is True
        items.append(item)
    return {"at": _time(raw.get("at")), "items": items}


def _scalars(raw: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if not isinstance(raw, dict):
        return out
    for key, value in list(raw.items())[:MAX_SETTINGS]:
        if not isinstance(key, str) or not _KEY.match(key):
            continue
        if isinstance(value, bool):
            out[key] = value
        elif isinstance(value, (int, float)):
            if value == value and value not in (float("inf"), float("-inf")):
                out[key] = value
        elif isinstance(value, str):
            out[key] = _text(value, 160)
    return out


def _entries(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
        return {"count": 0, "items": []}
    items = []
    for entry in raw["items"][:MAX_LIST]:
        if not isinstance(entry, dict):
            continue
        tag = _text(entry.get("tag"), 60)
        items.append({"tag": tag if _TAG.match(tag) else "", "name": _text(entry.get("name"), 80),
                      "filter": _scalars(entry.get("filter"))})
    count = _number(raw.get("count"), 0, 10 ** 6)
    return {"count": count if count is not None else len(items), "items": items}


def _cofl(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict) or not isinstance(raw.get("settings"), dict):
        return None
    settings = raw["settings"]
    return {
        "at": _time(raw.get("at")),
        "main": _scalars(settings.get("main")),
        "mod": _scalars(settings.get("mod")),
        "visibility": _scalars(settings.get("visibility")),
        "filters": _scalars(settings.get("filters")),
        "whitelist": _entries(settings.get("whitelist")),
        "blacklist": _entries(settings.get("blacklist")),
    }


def read(saved_data: Path, name: str, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """The account's data, checked and with its sums, or None when there is none."""
    path = file_for(saved_data, name)
    if path is None:
        return None
    data = read_regular(path, MAX_FILE)
    if data is None:
        return None
    try:
        raw = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):        # the last: a file of nothing but "[[[[..."
        return None
    if not isinstance(raw, dict) or raw.get("v") != VERSION:
        return None
    at = _time(raw.get("at"))
    if at is None:
        return None
    now = time.time() if now is None else now
    view: Dict[str, Any] = {
        "name": name,
        "at": at,
        "live": 0 <= now - at <= FRESH,
        "purse": _number(raw.get("purse")),
        "slots": None,
        "inventory": _inventory(raw.get("inventory")),
        "auctions": _auctions(raw.get("auctions")),
        "cofl": _cofl(raw.get("cofl")),
        "note": None,
        "cuts": None,       # TPM's "priceCuts" settings, when it says them
        "hold": raw.get("hold") is True,     # on hold the bot buys nothing (tpm/TPM-bot/Hold.js)
        "cookie": _cookie(raw.get("cookie")),
        # Coins paid for purchases whose item TPM has not seen yet (on its way into the inventory,
        # or waiting among the bids because the inventory was full).
        "pending": _number(raw.get("pending"), 0) or 0,
        "bids": _bids(raw.get("bids")),
        # The account's Hypixel rank, once TPM has seen it on the account's name tag.
        "rank": raw.get("rank") if isinstance(raw.get("rank"), str) and raw.get("rank") in RANKS else None,
    }
    slots = raw.get("slots")
    if isinstance(slots, dict):
        used, most = _number(slots.get("used"), 0, 500), _number(slots.get("max"), 0, 500)
        if used is not None and most is not None:
            view["slots"] = {"used": used, "max": most, "relist": slots.get("relist") is not False}
    cuts = raw.get("cuts")
    if isinstance(cuts, dict):
        hours, percent = cuts.get("afterHours"), cuts.get("percent")
        if all(isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and 0 <= value <= 10 ** 5
               for value in (hours, percent)):
            view["cuts"] = {"afterHours": hours, "percent": percent, "maxCuts": _number(cuts.get("maxCuts"), 0, 1000) or 0,
                            "allowLoss": cuts.get("allowLoss") is True}
    note = raw.get("note")
    if isinstance(note, dict) and _time(note.get("at")) and _text(note.get("text"), 300):
        view["note"] = {"at": _time(note.get("at")), "text": _text(note.get("text"), 300),
                        "ok": note.get("ok") is not False}
    view["totals"] = totals(view)
    return view


def after_claim(price: int) -> int:
    """What arrives in the purse when a sale of ``price`` is collected: from a million on, 1%
    stays with Hypixel, but never so much that less than a million is left. (The same as
    collected() in tpm/TPM-bot/Ledger.js.)"""
    if price < 1_000_000:
        return max(0, price)
    return max(1_000_000, (price * 99 + 50) // 100)


def _counted(view: Dict[str, Any]) -> Tuple[List[Tuple[str, str, int]], Set[str]]:
    """Where the account's coins on the auction house are, with every item counted in one place.

    Returns the auctions that count, each as (the item's id, "listed" / "sold" / "expired",
    its coins), and the ids of inventory items that do not count as "bought, not listed yet".

    TPM writes the inventory down every quarter of a minute and the list of auctions when it
    opens the menu (and adds what it lists itself). Between two looks the same item can be in
    both: listed a moment ago and still in the inventory as it was read before, or taken back
    from the auction house and still in the list as it was last opened. The newer look is
    believed, and the item counts once.
    """
    auctions = view.get("auctions") or {}
    inventory = view.get("inventory") or {}
    seen_list, seen_inventory = auctions.get("at") or 0, inventory.get("at") or 0
    held = {item["uuid"] for item in inventory.get("items") or [] if item["uuid"]}
    parts: List[Tuple[str, str, int]] = []
    listed_since: Set[str] = set()
    for item in auctions.get("items") or []:
        price = item["price"] or 0
        if item["status"] in ("sold", "ended"):
            parts.append((item["uuid"], "sold", after_claim(price)))
            continue
        if item["uuid"] in held:
            if max(seen_list, item["since"] or 0) < seen_inventory:
                continue                            # it is back in the inventory: the list is the older look
            listed_since.add(item["uuid"])          # it was listed since the inventory was read
        parts.append((item["uuid"], "expired" if item["status"] == "expired" else "listed", price))
    return parts, listed_since


def totals(view: Dict[str, Any]) -> Dict[str, Any]:
    """What the account holds, in coins.

    purse      in the purse right now
    listed     asking prices of the auctions that are still running
    sold       auctions that sold and wait to be collected: what arrives when they are, which
               is the price less Hypixel's 1% from a million on (after_claim)
    expired    asking prices of expired auctions (the items are still the account's)
    inventory  Coflnet's prices of the items in the inventory that can be sold (shown, not summed)
    total      where the account's coins are: the purse, everything on the auction house (what
               there would be if all of it sold as priced), the coins that are bid (bid_coins),
               and what the bot bought and has not listed yet, at what it cost (stock). A coin
               that leaves the purse for one of those is not lost, and must not look lost: the
               worth over time, and every profit worked out from it, would dip with each
               purchase otherwise. The rest of the inventory is not part of it: what lies there
               is not on offer, and its price is Coflnet's guess rather than something paid.
    stock      what the items cost that the bot itself brought into the inventory and has not
               listed yet (TPM says which, and what it paid for them), and what it paid for
               purchases whose item it has not seen yet
    bid_coins  the coins the account has put on auctions that are not claimed yet: they are
               out of the purse, and come back as coins or as the item. A bid that was beaten
               is left out: what was bid there is not what the menu shows.
    unpriced   sellable inventory items whose price is still being looked up
    bids       what the items the account bid on would sell for (Coflnet's price). Where that
               is not known yet, the bid itself. That is what selling out would raise; the
               total counts the coins that were bid instead (bid_coins).
    """
    inventory = (view.get("inventory") or {}).get("items") or []
    bids = (view.get("bids") or {}).get("items") or []
    parts, listed_since = _counted(view)

    def of(kind: str) -> int:
        return sum(coins for _uuid, where, coins in parts if where == kind)

    def count(kind: str) -> int:
        return sum(1 for _uuid, where, _coins in parts if where == kind)

    result = {
        "purse": view.get("purse"),
        "listed": of("listed"),
        "listed_count": count("listed"),
        "sold": of("sold"),
        "sold_count": count("sold"),
        "expired": of("expired"),
        "expired_count": count("expired"),
        "inventory": sum(item["value"] or 0 for item in inventory if not item["keep"]),
        "inventory_count": sum(1 for item in inventory if not item["keep"]),
        # sellable items whose price has not been looked up yet: until then the sum is too low
        "unpriced": sum(1 for item in inventory if not item["keep"] and item["value"] is None and not item["priced"]),
        "auctions_known": view.get("auctions") is not None,
        "bids": sum(item["value"] if item["value"] is not None else (item["price"] or 0) for item in bids),
        "bids_count": len(bids),
        "bids_known": view.get("bids") is not None,
        "bid_coins": sum(item["price"] or 0 for item in bids if item["mine"] is not False),
        "stock": sum(item["paid"] or 0 for item in inventory if item["bought"] and item["uuid"] not in listed_since)
        + (view.get("pending") or 0),
        "stock_count": sum(1 for item in inventory if item["bought"] and item["uuid"] not in listed_since),
    }
    result["total"] = ((result["purse"] or 0) + result["listed"] + result["sold"] + result["expired"]
                       + result["bid_coins"] + result["stock"])
    return result


RANKS = ("VIP", "VIP+", "MVP", "MVP+", "MVP++", "YOUTUBE")


def overview(saved_data: Path, names: Sequence[str], now: Optional[float] = None) -> Dict[str, Any]:
    """All accounts and the sums over them."""
    accounts = []
    for name in list(names)[:32]:
        view = read(saved_data, name, now)
        if view is not None:
            accounts.append(view)
    return merged([{"accounts": accounts}])


SUMMED = ("listed", "listed_count", "sold", "sold_count", "expired", "expired_count",
          "inventory", "inventory_count", "unpriced", "total", "bids", "bids_count", "bid_coins", "stock", "stock_count")


def merged(views: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Several overview() results as one: every account of every one, and the sums over all."""
    found = [account for view in views for account in view["accounts"]]
    summed: Dict[str, Any] = {key: sum(account["totals"][key] for account in found) for key in SUMMED}
    # Accounts that share a co-op each see the co-op's auctions in their own list. Such an
    # auction is one auction: it counts for the first account that has it, not once per member.
    seen: Set[str] = set()
    for account in found:
        for uuid, where, coins in _counted(account)[0]:
            if uuid and uuid in seen:
                summed[where] -= coins
                summed[where + "_count"] -= 1
                summed["total"] -= coins
            elif uuid:
                seen.add(uuid)
    purses = [account["purse"] for account in found if account["purse"] is not None]
    summed["purse"] = sum(purses) if purses else None
    summed["accounts"] = len(found)
    summed["live"] = sum(1 for account in found if account["live"])
    return {"accounts": found, "totals": summed}


def loaded(view: Dict[str, Any]) -> bool:
    """True when the sums of ``view`` are whole: somebody is online, and of every account both
    the purse and the auction house were read. Until then a sum is too low by what is not
    known yet: fine to show next to what it is made of, but not a worth to write down or to
    work out a profit from."""
    found = view["accounts"]
    return (any(account["live"] for account in found)
            and all(account["purse"] is not None and account["totals"]["auctions_known"] for account in found))


def money(view: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The short form of overview() for the first page: the sums only. None without any data."""
    if not view["accounts"]:
        return None
    result = dict(view["totals"])
    result["at"] = max(account["at"] for account in view["accounts"])
    # Per account also what is not of this moment: since when its bot is away (its numbers are
    # what it had then), and whether its auctions were read at all since it came back.
    result["per_account"] = [{"name": account["name"], "purse": account["purse"], "total": account["totals"]["total"],
                              "live": account["live"], "at": None if account["live"] else account["at"],
                              "auctions_known": account["totals"]["auctions_known"]} for account in view["accounts"]]
    return result


def cofl_brief(view: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Coflnet's main flip settings of the first account that has them (the lists as counts)."""
    for account in view["accounts"]:
        cofl = account.get("cofl")
        if cofl and cofl["main"]:
            return {"account": account["name"], "at": cofl["at"], "main": cofl["main"],
                    "whitelist": cofl["whitelist"]["count"], "blacklist": cofl["blacklist"]["count"]}
    return None


def cut_command(view: Dict[str, Any], key: Any) -> Optional[str]:
    """The console command that cuts the price of one auction, or None when ``key`` is not
    the key of an auction that is running according to TPM's data."""
    if isinstance(key, list) and len(key) == 1:
        key = key[0]
    if not isinstance(key, str) or not key:
        return None
    auctions = (view.get("auctions") or {}).get("items") or []
    if any(item["key"] == key for item in auctions):
        return "/nt cut " + key
    return None


def sell_command(view: Dict[str, Any], keys: Any) -> Optional[str]:
    """The console command that sells the chosen inventory items, or None if none is valid.

    ``keys`` is "all" or a list of the "slot:fingerprint" keys the dashboard was given.
    Only keys of items that are in the data right now and may be sold are passed on.
    """
    items = (view.get("inventory") or {}).get("items") or []
    sellable = {item["key"] for item in items if item["key"] and not item["keep"]}
    if keys == "all":
        return "/nt sell all" if sellable else None
    if not isinstance(keys, list):
        return None
    chosen = [key for key in keys[:40] if isinstance(key, str) and key in sellable]
    if not chosen:
        return None
    return "/nt sell " + " ".join(sorted(set(chosen), key=lambda key: int(key.split(":")[0])))

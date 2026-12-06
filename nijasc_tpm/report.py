"""The public report: what the bots earned, with nothing in it that says whose they are.

The dashboard needs a password. This is the one page that does not (/public, when it is
switched on): something to show around. So it is built the other way round from everything
else here: not "all there is, minus what is secret", but a short list of numbers that are
put in on purpose, and nothing else leaves this module.

What is in it:

  - how long the bots flipped in a period, what they were worth at its start and its end,
    and what that makes per hour of flipping (the same figures as the Flipping card);
  - the worth along the period, and bought and sold flips per day;
  - one row per account with the same figures and the account's Hypixel rank.

What is not, and why:

  - names, account ids, skins, the host's name: they say who it is. An account is "1", "2",
    ... in the order of what it earned; the page draws a black bar and a made-up face
    where a name and a skin would be. There is nothing under the bar: the name never
    reaches the page, so it cannot be copied out of it or out of a PDF made from it.
  - items, single flips, auctions, times of purchases: the auction house is public, and an
    item bought at a known price at a known minute leads straight to the buyer.
  - exact amounts: coins are rounded to three digits that count (166,612,384 -> 167,000,000),
    the worth along the line to four so that it does not turn into steps. A purse that can
    be read to the coin can be looked for.
  - exact counts: how many flips were bought and sold on a day is rounded as well (37 -> 35,
    137 -> 140), and there is no count per account. Thirty days of exact numbers are a
    pattern that could be looked for in the auction house's history.
"""

from __future__ import annotations

import math
import time
from typing import Any, Dict, List, Optional, Sequence

from . import flipclock, panel, stats as stats_mod, worth as worth_mod

VERSION = 1
MAX_POINTS = 160            # of the worth's line
MAX_ACCOUNTS = 16
SPANS = flipclock.SPANS
_DAYS = {"today": 7, "7d": 7, "30d": 30}        # how many days the bars show for each period


def rounded(value: Any, digits: int = 3) -> Optional[int]:
    """``value`` with only ``digits`` digits that count, or None if it is not a number."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or abs(value) > 10 ** 15:
        return None
    if value == 0:
        return 0
    size = int(math.floor(math.log10(abs(value))))
    step = 10 ** max(size - digits + 1, 0)
    return int(round(value / step) * step)


def blurred(count: Any) -> int:
    """How many, without saying exactly how many: below ten as it is, below a hundred to the
    nearest five, above that with two digits that count."""
    if isinstance(count, bool) or not isinstance(count, (int, float)) or count != count or count <= 0:
        return 0
    count = int(count)
    if count < 10:
        return count
    if count < 100:
        return int(round(count / 5.0)) * 5
    return rounded(count, 2) or 0


def _minutes(seconds: float) -> int:
    """A time in seconds, to the minute."""
    return int(round(seconds / 60.0)) * 60


def _thinned(points: Sequence[Dict[str, Any]]) -> List[Dict[str, int]]:
    """The worth's line with at most MAX_POINTS points: the first and the last always, the
    ones between evenly. Times to the minute, coins to four digits that count."""
    if len(points) > MAX_POINTS:
        step = (len(points) - 1) / float(MAX_POINTS - 1)
        points = [points[int(round(index * step))] for index in range(MAX_POINTS)]
    return [{"t": int(point["t"]) // 60 * 60, "v": rounded(point["total"], 4) or 0} for point in points]


def _flipped(instance: Any, span: str, now: float) -> Dict[str, Any]:
    """flipclock.view of one account, with what it is worth right now where that is known."""
    money = instance._panel_overview()
    live = money["totals"]["total"] if panel.loaded(money) else None
    return flipclock.view([instance.clock], instance.worth.samples, live, span, now)


def _counted(exact: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Per day: flips bought and sold, and what the sales with a known cost really earned."""
    return [{"day": day["day"], "bought": blurred(day["bought"]), "sold": blurred(day["sold"]), "earned": rounded(day["profit"]) or 0}
            for day in exact]


def build(instances: Sequence[Any], span: str, now: Optional[float] = None) -> Dict[str, Any]:
    """The report about ``instances`` (the scheduler's accounts) for one period."""
    now = time.time() if now is None else now
    if span not in dict(SPANS):
        span = SPANS[0][0]
    instances = list(instances)[:MAX_ACCOUNTS]

    # all of them together
    views = [instance._panel_overview() for instance in instances]
    live = worth_mod.live_total([(instance.worth, view) for instance, view in zip(instances, views)])
    if len(instances) == 1:
        samples = instances[0].worth.samples
    else:
        samples = worth_mod.combined([instance.worth for instance in instances])
    whole = flipclock.view([instance.clock for instance in instances], samples, live, span, now)
    days = _DAYS[span]
    book = stats_mod.combined([(instance.id, instance.flips) for instance in instances])
    exact = book.snapshot(days)["days"]
    counted = _counted(exact)
    # The days that lie in the period, as they were counted. Their sums are made of these and
    # rounded once: a sum of numbers that were each rounded already can be a sixth off.
    inside = exact[-1:] if span == "today" else exact

    # each of them alone
    rows = []
    for instance, view in zip(instances, views):
        flipped = _flipped(instance, span, now)
        ranks = [account["rank"] for account in view["accounts"] if account.get("rank")]
        rows.append({
            "rank": ranks[0] if ranks else None,
            "worth": rounded(flipped["end"]["total"]) if flipped["end"] else None,
            "profit": rounded(flipped["profit"]),
            "per_hour": rounded(flipped["per_hour"]),
            "seconds": _minutes(flipped["seconds"]),
            # the flipping time the rate was measured over: between the first and the last worth
            "measured": _minutes(flipped["measured"]),
        })
    # In the order of what they earned, and numbered in that order: a number that follows from
    # the figures on the page says nothing that the page does not say already.
    rows.sort(key=lambda row: (row["profit"] is None, -(row["profit"] or 0), -(row["worth"] or 0)))
    for position, row in enumerate(rows, 1):
        row["n"] = position

    return {
        "v": VERSION,
        "span": span,
        "spans": [list(entry) for entry in SPANS],
        "at": int(now) // 60 * 60,
        "totals": {
            "profit": rounded(whole["profit"]),
            "per_hour": rounded(whole["per_hour"]),
            "seconds": _minutes(whole["seconds"]),
            "measured": _minutes(whole["measured"]),
            "worth": rounded(whole["end"]["total"]) if whole["end"] else None,
            "start": rounded(whole["start"]["total"]) if whole["start"] else None,
            "bought": blurred(sum(day["bought"] for day in inside)),
            "sold": blurred(sum(day["sold"] for day in inside)),
            "earned": rounded(sum(day["profit"] for day in inside)),
        },
        "line": _thinned(whole["points"]),
        "days": counted,
        "accounts": rows,
    }

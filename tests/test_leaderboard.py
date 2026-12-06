"""The leaderboard: the best flips, the items flipped most, and the accounts next to each other."""

import datetime
import json
import os
import stat
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402
from support import wait_for  # noqa: E402

from nijasc_tpm import leaderboard, stats, supervisor as sup_mod  # noqa: E402
from test_web import WebBase  # noqa: E402


def noon(days_ago=0):
    """Noon of a day of this machine's calendar: a moment that is on that day whatever the clocks do."""
    day = datetime.date.today() - datetime.timedelta(days=days_ago)
    return time.mktime(datetime.datetime(day.year, day.month, day.day, 12).timetuple())


def sale(item="Hyperion", real=264, price=1200, paid=900, held=5400, tag="HYPERION", days_ago=0, **more):
    entry = {"t": noon(days_ago), "kind": "sold", "item": item, "price": price, "real": real, "who": "Notch"}
    for key, value in (("paid", paid), ("held", held), ("tag", tag)):
        if value is not None:
            entry[key] = value
    entry.update(more)
    return entry


def one(board, span="all"):
    return leaderboard.view([("Notch", board)], span)


class CountingTests(unittest.TestCase):
    def test_what_sales_come_to(self):
        board = leaderboard.Board()
        self.assertEqual(one(board), {
            "sold": 0, "won": 0, "profit": 0, "paid": 0, "earned": 0, "held": None, "span": "all", "since": None, "flips": [], "quick": None,
            "best_day": None, "most": [], "earning": [], "kinds": 0, "kinds_more": False})
        board.sale(sale(real=264, price=1200, paid=900, held=5400, auction="a" * 32, finder="SNIPER"))
        board.sale(sale("Terminator", real=-1050, price=5000, paid=6000, held=600, tag="TERMINATOR"))
        board.sale(sale("Withered Hyperion", real=500, price=2000, paid=1400, held=60))
        board.sale(sale("Stick", real=5, price=77, paid=70, held=None, tag=None))
        view = one(board)
        self.assertEqual({key: view[key] for key in ("sold", "won", "profit", "paid", "earned", "kinds")},
                         {"sold": 4, "won": 3, "profit": 264 - 1050 + 500 + 5, "paid": 900 + 6000 + 1400 + 70, "earned": 1200 + 5000 + 2000 + 77, "kinds": 3})
        # how long an item lay, over the three sales that say so (the fourth does not count as "at once")
        self.assertEqual(view["held"], round((5400 + 600 + 60) / 3))
        self.assertEqual(view["since"], noon())
        # the flips that earned something, the best first; a loss is not among "the most profitable"
        self.assertEqual([(flip["item"], flip["real"]) for flip in view["flips"]], [("Withered Hyperion", 500), ("Hyperion", 264), ("Stick", 5)])
        self.assertEqual(view["flips"][1], {"t": noon(), "item": "Hyperion", "price": 1200, "real": 264, "paid": 900, "held": 5400, "tag": "HYPERION",
                                            "auction": "a" * 32, "finder": "SNIPER", "who": "Notch"})
        self.assertNotIn("account", view["flips"][0])                    # one account: no need to say whose
        # the quickest one that earned something (the loss was quicker than the first, and does not count)
        self.assertEqual((view["quick"]["item"], view["quick"]["held"]), ("Withered Hyperion", 60))
        # the items: by how often, and by what they earned. One item under its plainest name.
        self.assertEqual(view["most"], [
            {"key": "HYPERION", "tag": "HYPERION", "name": "Hyperion", "sold": 2, "profit": 764, "held": 2730, "best": 500},
            {"key": "~Stick", "tag": "", "name": "Stick", "sold": 1, "profit": 5, "held": None, "best": 5},
            {"key": "TERMINATOR", "tag": "TERMINATOR", "name": "Terminator", "sold": 1, "profit": -1050, "held": 600, "best": -1050}])
        self.assertEqual([row["key"] for row in view["earning"]], ["HYPERION", "~Stick"])        # what lost coins earned nothing
        self.assertIsNone(view["best_day"])                             # the one day there is ended with a loss

    def test_two_flips_that_earned_the_same_keep_their_order(self):
        board = leaderboard.Board()
        board.sale(sale("Later", real=100, days_ago=0, tag="A"))
        board.sale(sale("Earlier", real=100, days_ago=2, tag="B"))
        board.sale(sale("Best", real=101, days_ago=1, tag="C"))
        self.assertEqual([flip["item"] for flip in one(board)["flips"]], ["Best", "Earlier", "Later"])

    def test_a_period_takes_the_days_it_names(self):
        board = leaderboard.Board()
        for days_ago, real in ((0, 10), (1, 300), (6, 70), (7, 1000), (29, 5), (30, 7000)):
            board.sale(sale("Item %d" % days_ago, real=real, tag="T%d" % days_ago, days_ago=days_ago))
        for span, expected in (("today", [10]), ("7d", [300, 70, 10]), ("30d", [1000, 300, 70, 10, 5]), ("all", [7000, 1000, 300, 70, 10, 5])):
            view = one(board, span)
            self.assertEqual([flip["real"] for flip in view["flips"]], expected, span)
            self.assertEqual((view["sold"], view["profit"], view["kinds"], view["span"]), (len(expected), sum(expected), len(expected), span), span)
        # the best day of a period is one of its days
        day = lambda days_ago: time.strftime("%Y-%m-%d", time.localtime(noon(days_ago)))        # noqa: E731
        self.assertEqual(one(board, "today")["best_day"], {"day": day(0), "profit": 10, "sold": 1})
        self.assertEqual(one(board, "7d")["best_day"], {"day": day(1), "profit": 300, "sold": 1})
        self.assertEqual(one(board, "30d")["best_day"], {"day": day(7), "profit": 1000, "sold": 1})
        self.assertEqual(one(board, "all")["best_day"], {"day": day(30), "profit": 7000, "sold": 1})
        # a word that names no period is today
        self.assertEqual(one(board, "forever")["span"], "today")
        self.assertEqual(one(board, "")["sold"], 1)
        # a day that ended with a loss is nobody's best day
        lost = leaderboard.Board()
        lost.sale(sale(real=-5))
        self.assertIsNone(one(lost)["best_day"])
        self.assertEqual((one(lost)["sold"], one(lost)["won"], one(lost)["flips"], one(lost)["quick"]), (1, 0, [], None))

    def test_a_day_is_a_day_of_the_calendar_when_the_clocks_change(self):
        # 29 March 2026: the clocks go forward in Europe, the day has 23 hours
        with support.env(TZ="Europe/Berlin"):
            time.tzset()
            now = time.mktime((2026, 3, 30, 0, 30, 0, 0, 0, -1))
            self.assertEqual(leaderboard.days_back(now, 3), ["2026-03-30", "2026-03-29", "2026-03-28"])
            self.assertEqual(stats.days_back(now, 2), ["2026-03-30", "2026-03-29"])
        time.tzset()

    def test_only_the_best_ten_are_kept_and_a_day_does_not_grow_without_end(self):
        board = leaderboard.Board()
        for index in range(40):
            board.sale(sale("Item %d" % index, real=index + 1, tag="T%d" % index))
        view = one(board)
        self.assertEqual([flip["real"] for flip in view["flips"]], list(range(40, 30, -1)))
        self.assertEqual(len(board.ever["top"]), leaderboard.TOP)
        self.assertEqual((view["sold"], view["kinds"], view["kinds_more"], len(view["most"])), (40, 40, False, leaderboard.SHOWN))
        # more different items than a day keeps: the ones sold least go, the sums stay whole
        board = leaderboard.Board()
        for index in range(leaderboard.ITEMS_A_DAY * 2):
            board.sale(sale("Item %d" % index, real=1, tag="T%d" % index))
        for _ in range(5):
            board.sale(sale("Often", real=3, tag="OFTEN"))
        today = time.strftime("%Y-%m-%d", time.localtime(noon()))
        self.assertLessEqual(len(board.days[today]["items"]), leaderboard.ITEMS_A_DAY + leaderboard.ITEMS_A_DAY // 10)
        self.assertEqual(one(board, "today")["most"][0], {"key": "OFTEN", "tag": "OFTEN", "name": "Often", "sold": 5, "profit": 15, "held": 5400, "best": 3})
        self.assertEqual((one(board, "today")["sold"], one(board, "today")["profit"]), (leaderboard.ITEMS_A_DAY * 2 + 5, leaderboard.ITEMS_A_DAY * 2 + 15))
        self.assertLessEqual(len(board.names), 2 * leaderboard.ITEMS + 1)
        # How many different items there were is then only known as "at least": the day says so,
        # and so does every period that takes that day. All time kept every one of them so far.
        today_view = one(board, "today")
        self.assertEqual((today_view["kinds_more"], one(board, "7d")["kinds_more"], one(board, "all")["kinds_more"]), (True, True, False))
        self.assertLess(today_view["kinds"], leaderboard.ITEMS_A_DAY * 2 + 1)
        self.assertEqual(one(board, "all")["kinds"], leaderboard.ITEMS_A_DAY * 2 + 1)
        with mock.patch.object(leaderboard, "ITEMS", 50):
            board.sale(sale("One more", real=1, tag="ONE_MORE"))
        self.assertEqual((one(board, "all")["kinds_more"], one(board, "all")["kinds"]), (True, 50))

    def test_old_days_go_and_what_was_ever_counted_stays(self):
        board = leaderboard.Board()
        for days_ago in range(leaderboard.DAYS + 5, -1, -1):
            board.sale(sale("Item", real=10 + days_ago, tag="ITEM", days_ago=days_ago))
        self.assertEqual(len(board.days), leaderboard.DAYS)
        self.assertEqual(len(board.sums), leaderboard.DAYS + 6)                # what a day came to is kept much longer
        view = one(board)
        self.assertEqual((view["sold"], view["flips"][0]["real"]), (leaderboard.DAYS + 6, 10 + leaderboard.DAYS + 5))
        self.assertEqual(one(board, "30d")["sold"], 30)
        with mock.patch.object(leaderboard, "TOTAL_DAYS", 10):
            board.sale(sale("Item", real=1, tag="ITEM"))
        self.assertEqual(len(board.sums), 10)
        self.assertEqual(one(board)["sold"], leaderboard.DAYS + 7)             # ... and the sum over everything is not touched by that

    def test_what_is_no_sale_is_not_counted(self):
        board = leaderboard.Board()
        for junk in (None, "text", {}, {"real": 5}, {"price": 5}, sale(real="5"), sale(real=float("nan")), sale(real=float("inf")), sale(real=True),
                     sale(price=-1), sale(real=10 ** 14), sale(price=10 ** 14)):
            board.sale(junk)
        self.assertEqual(one(board)["sold"], 0)
        # odd parts of a sale that is one are left out, the sale counts
        board.sale(sale(item="A\x00 name with\x1b[31m junk", tag="lower case", paid=-5, held=10 ** 9, auction="nope", finder="a b", who="x" * 40))
        flip = one(board)["flips"][0]
        self.assertEqual(flip, {"t": noon(), "item": "A namewith[31m junk", "price": 1200, "real": 264})
        self.assertEqual(one(board)["most"][0]["key"], "~A namewith[31m junk")
        # a sale without a time is one of now
        board = leaderboard.Board()
        board.sale(dict(sale(), t=None))
        self.assertAlmostEqual(one(board)["since"], time.time(), delta=5)
        self.assertEqual(one(board, "today")["sold"], 1)


class SeveralAccountsTests(unittest.TestCase):
    def test_together_they_are_one_ranking_and_each_flip_says_whose_it_was(self):
        first, second = leaderboard.Board(), leaderboard.Board()
        first.sale(sale("Hyperion", real=300, held=900, days_ago=1))
        first.sale(sale("Terminator", real=-500, tag="TERMINATOR", held=10))
        second.sale(sale("Withered Hyperion", real=700, held=30, days_ago=3))
        second.sale(sale("Juju Shortbow", real=250, tag="JUJU_SHORTBOW", held=4000, days_ago=1))
        view = leaderboard.view([("Notch", first), ("Steve", second)], "all")
        self.assertEqual([(flip["item"], flip["account"]) for flip in view["flips"]],
                         [("Withered Hyperion", "Steve"), ("Hyperion", "Notch"), ("Juju Shortbow", "Steve")])
        self.assertEqual((view["quick"]["item"], view["quick"]["account"]), ("Withered Hyperion", "Steve"))
        self.assertEqual({key: view[key] for key in ("sold", "won", "profit")}, {"sold": 4, "won": 3, "profit": 750})
        self.assertEqual(view["most"][0], {"key": "HYPERION", "tag": "HYPERION", "name": "Hyperion", "sold": 2, "profit": 1000, "held": 465, "best": 700})
        # the best day is the best day of both together: 700 by one account three days ago beats
        # yesterday's 300 + 250, until yesterday gets 200 more
        day = lambda days_ago: time.strftime("%Y-%m-%d", time.localtime(noon(days_ago)))        # noqa: E731
        self.assertEqual(view["best_day"], {"day": day(3), "profit": 700, "sold": 1})
        second.sale(sale("Stick", real=200, tag="STICK", days_ago=1))
        self.assertEqual(leaderboard.view([("Notch", first), ("Steve", second)], "all")["best_day"], {"day": day(1), "profit": 750, "sold": 3})
        self.assertEqual(view["since"], noon(3))
        # each alone is untouched by having been looked at together
        self.assertEqual([flip["item"] for flip in one(first)["flips"]], ["Hyperion"])
        self.assertNotIn("account", first.ever["top"][0])


class FileTests(unittest.TestCase):
    def setUp(self):
        self.home = support.make_home("board")
        self.path = self.home / "leaderboard.json"
        self.addCleanup(support.cleanup, self.home)

    def test_it_is_all_there_again_after_a_restart(self):
        board = leaderboard.Board(self.path)
        self.assertEqual(board.latest, 0.0)
        board.sale(sale(real=264, auction="a" * 32, finder="SNIPER"))
        board.sale(sale("Terminator", real=-1050, tag="TERMINATOR", days_ago=2))
        board.sale(sale("Stick", real=5, tag=None, held=None, days_ago=40))
        board.save(force=True)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        again = leaderboard.Board(self.path)
        for span in leaderboard.SPANS:
            self.assertEqual(one(again, span), one(board, span), span)
        self.assertEqual((again.since, again.latest, again.names), (noon(40), noon(), board.names))
        # ... also that a ranking let items go
        self.assertFalse(again.ever["cut"])
        board.ever["cut"] = True
        board.sale(sale(real=1))
        board.save(force=True)
        self.assertTrue(leaderboard.Board(self.path).ever["cut"])
        self.assertTrue(one(leaderboard.Board(self.path))["kinds_more"])
        board.ever["cut"] = False
        # a moment is kept to the fraction it was noted with: the statistics compare with it
        board.sale(dict(sale(), t=noon() + 0.123456))
        board.save(force=True)
        self.assertEqual(leaderboard.Board(self.path).latest, noon() + 0.123456)

    def test_the_file_is_not_written_for_every_sale(self):
        board = leaderboard.Board(self.path)
        board.sale(sale())                                  # the first one is written at once
        first = self.path.read_bytes()
        board.sale(sale(real=999))
        self.assertEqual(self.path.read_bytes(), first)     # ... the next waits
        board.save()
        self.assertEqual(self.path.read_bytes(), first)
        board.save(force=True)                              # as when the scheduler stops
        self.assertNotEqual(self.path.read_bytes(), first)
        self.assertEqual(one(leaderboard.Board(self.path))["sold"], 2)
        # nothing new: nothing is written
        written = self.path.stat().st_mtime_ns
        board.save(force=True)
        self.assertEqual(self.path.stat().st_mtime_ns, written)

    def test_forgetting_everything(self):
        board = leaderboard.Board(self.path)
        board.sale(sale())
        board.clear()
        self.assertEqual(one(board)["sold"], 0)
        again = leaderboard.Board(self.path)
        self.assertEqual((one(again)["sold"], one(again)["since"], again.latest), (0, None, 0.0))

    def test_a_file_that_is_not_what_it_should_be_never_stops_anything(self):
        good = leaderboard.Board(self.path)
        good.sale(sale())
        good.save(force=True)
        kept = json.loads(self.path.read_text())
        day = sorted(kept["days"])[0]
        for junk in ["", "{not json", "[]", "null", '"text"', "{" * 5000, json.dumps({"since": "yesterday", "sums": [], "days": "x", "total": {}, "ever": 5, "names": []}),
                     json.dumps(dict(kept, total=[1, 2, 3])),                                   # too short
                     json.dumps(dict(kept, total=[1e400, 1, 1, 1, 1, 1, 1])),
                     json.dumps(dict(kept, sums={day: ["a"] * 7, "not a day": [1] * 7, "2026-12-06\n": [1] * 7})),
                     json.dumps(dict(kept, days={day: {"top": "x", "quick": 5, "items": []}, "junk": {}})),
                     json.dumps(dict(kept, days={day: {"top": [5, None, {"real": "x"}], "quick": {"real": 5, "price": 5}, "items": {"HYPERION": [1, 2], "bad key": [1, 1, 1, 1, 1]}}})),
                     json.dumps(dict(kept, names={"HYPERION": 5, "bad key": "x", "~" + "x" * 200: "y"}))]:
            self.path.write_text(junk)
            board = leaderboard.Board(self.path)
            for span in leaderboard.SPANS:
                view = one(board, span)
                json.dumps(view, allow_nan=False)
                self.assertGreaterEqual(view["sold"], 0)
            board.sale(sale(real=77))                       # and it goes on counting
            self.assertGreaterEqual(one(board, "today")["sold"], 1)
            self.assertGreaterEqual(one(board, "today")["flips"][0]["real"], 77)
        # what is in the file is checked on the way in: more than ten flips, a loss among "the best", a quickest one that lost
        flips = [dict(sale(real=index), t=1000.0 + index) for index in range(-5, 30)]
        self.path.write_text(json.dumps(dict(kept, ever={"top": flips, "quick": dict(sale(real=-5), held=1), "items": {"HYPERION": [3, 30, 90, 20, 3]}})))
        board = leaderboard.Board(self.path)
        self.assertEqual([flip["real"] for flip in board.ever["top"]], list(range(29, 19, -1)))
        self.assertIsNone(board.ever["quick"])
        self.assertEqual(one(board)["most"][0]["sold"], 3)
        # a link to another file is not followed, and a file far too large is not read
        self.path.unlink()
        secret = self.home / "secret.json"
        secret.write_text(json.dumps(kept))
        os.symlink(str(secret), str(self.path))
        self.assertEqual(one(leaderboard.Board(self.path))["sold"], 0)
        self.path.unlink()
        self.path.write_text(" " * (leaderboard.MAX_BYTES + 1))
        self.assertEqual(one(leaderboard.Board(self.path))["sold"], 0)


class StatisticsTests(unittest.TestCase):
    """The statistics hand every sale they book to the leaderboard, once."""

    def setUp(self):
        self.home = support.make_home("boardstats")
        self.addCleanup(support.cleanup, self.home)

    def test_a_sale_is_counted_once_however_its_lines_arrive(self):
        book = stats.Stats(self.home / "stats.json")
        auction = "d" * 32
        # the details first, then the chat line (the order TPM prints them in)
        book.feed_flip("[TPM] Flip sold tag=HYPERION auction=%s price=1200 paid=900 real=264 held=5400 cuts=1 finder=SNIPER" % auction)
        self.assertEqual(one(book.board)["sold"], 0)                        # not before the sale is known
        book.feed("[Auction] Steve bought Hyperion for 1,200 coins CLICK", ["Notch"])
        # the other order, a loss
        book.feed("[Auction] Alex bought Terminator for 5,000 coins CLICK", ["Notch"])
        book.feed_flip("[TPM] Flip sold tag=TERMINATOR price=5000 paid=6000 real=-1050 held=600 finder=USER")
        # the details once more: not booked twice
        book.feed_flip("[TPM] Flip sold tag=TERMINATOR price=5000 paid=6000 real=-1050 held=600 finder=USER")
        # a sale whose cost is not known is no flip that can be ranked
        book.feed("[Auction] Alex bought Stick for 77 coins CLICK", ["Notch"])
        book.feed_flip("[TPM] Flip sold tag=STICK price=77 profit=5")
        # an auction that was collected without its chat line
        book.feed_flip("[TPM] Flip collected name=Heroic%20Juju%20Shortbow tag=JUJU_SHORTBOW price=3000 paid=2000 real=940 held=86400")
        view = one(book.board)
        self.assertEqual((view["sold"], view["won"], view["profit"], view["paid"], view["earned"]), (3, 2, 264 - 1050 + 940, 900 + 6000 + 2000, 1200 + 5000 + 3000))
        self.assertEqual([(flip["item"], flip["real"], flip.get("finder"), flip.get("who")) for flip in view["flips"]],
                         [("Heroic Juju Shortbow", 940, None, None), ("Hyperion", 264, "SNIPER", "Notch")])
        self.assertEqual(view["flips"][1]["auction"], auction)
        # the same sums as the statistics' own
        profit = book.profit_view()
        self.assertEqual((profit["today"]["sold"], profit["today"]["profit"]), (view["sold"], view["profit"]))
        # both files are written when the scheduler stops, and both are back after a restart
        book.save(force=True)
        self.assertTrue((self.home / "leaderboard.json").exists())
        again = stats.Stats(self.home / "stats.json")
        self.assertEqual(one(again.board), view)
        # resetting the statistics starts the leaderboard over as well, for good
        again.clear()
        self.assertEqual(one(again.board)["sold"], 0)
        self.assertEqual(one(stats.Stats(self.home / "stats.json").board)["sold"], 0)

    def test_a_scheduler_that_kept_no_leaderboard_before_starts_with_the_sales_it_still_knows(self):
        book = stats.Stats(self.home / "stats.json")
        book.feed_flip("[TPM] Flip sold tag=HYPERION price=1200 paid=900 real=264 held=5400 finder=SNIPER")
        book.feed("[Auction] Steve bought Hyperion for 1,200 coins CLICK", ["Notch"])
        book.feed("You purchased Stick for 5 coins!", ["Notch"])
        book.feed("[Auction] Alex bought Stick for 77 coins CLICK", ["Notch"])          # a sale whose profit is not known
        book.save(force=True)
        (self.home / "leaderboard.json").unlink()                                       # as after an update from a version without one
        updated = stats.Stats(self.home / "stats.json")
        view = one(updated.board)
        self.assertEqual((view["sold"], view["profit"], view["flips"][0]["item"]), (1, 264, "Hyperion"))
        self.assertTrue((self.home / "leaderboard.json").exists())
        # ... once: the next start reads the file and adds nothing to it
        self.assertEqual(one(stats.Stats(self.home / "stats.json").board)["sold"], 1)
        # A scheduler that was killed: the statistics were written (every half minute), the
        # rankings not yet (every two). The sale in between is counted when it starts again,
        # and the ones the rankings already had are not counted twice.
        before = (self.home / "leaderboard.json").read_bytes()
        updated.feed_flip("[TPM] Flip sold tag=TERMINATOR price=5000 paid=4000 real=900 held=60 finder=USER")
        updated.feed("[Auction] Alex bought Terminator for 5,000 coins CLICK", ["Notch"])
        updated.save(force=True)
        (self.home / "leaderboard.json").write_bytes(before)
        self.assertEqual(json.loads(before)["total"][0], 1)
        restarted = stats.Stats(self.home / "stats.json")
        view = one(restarted.board)
        self.assertEqual((view["sold"], view["profit"], [flip["item"] for flip in view["flips"]]), (2, 1164, ["Terminator", "Hyperion"]))
        self.assertEqual(one(stats.Stats(self.home / "stats.json").board)["sold"], 2)
        # statistics that are kept nowhere (the sum over several accounts) keep no file either
        self.assertIsNone(stats.Stats(None).board.path)
        self.assertEqual(one(stats.combined([("Notch", updated)]).board)["sold"], 0)


class ApiTests(WebBase):
    scenario = "; ".join([
        "try:Notch", "in:Notch",
        "logmc:[TPM] Flip sold tag=TERMINATOR auction=" + "ab" * 16 + " price=1200000 paid=900000 real=264000 held=5400 cuts=1 finder=SNIPER",
        "logmc:[Auction] Someone bought Terminator for 1,200,000 coins CLICK",
        "echo"])

    def before_start(self):
        self.steve = support.add_account(self.paths, "Steve", "; ".join([
            "try:Steve", "in:Steve",
            "logmc:[TPM] Flip sold tag=HYPERION price=5000000 paid=4000000 real=900000 held=120 finder=FLIPPER",
            "logmc:[Auction] Someone bought Hyperion for 5,000,000 coins CLICK",
            "logmc:[TPM] Flip sold tag=STICK price=100 paid=500 real=-401 held=30 finder=USER",
            "logmc:[Auction] Someone bought Stick for 100 coins CLICK",
            "echo"]))

    async def test_the_rankings_of_one_account_and_of_all(self):
        self.assertEqual((await self.call("GET", "/api/leaderboard"))[0], 401)                  # nothing for strangers
        self.assertEqual((await self.call("GET", "/api/leaderboard?instance=all&span=all"))[0], 401)
        await self.login()
        first, second = self.sup.instances.values()
        await wait_for(lambda: first.flips.board.total[0] == 1 and second.flips.board.total[0] == 2, 15, "the sales")
        status, data, headers = await self.call("GET", "/api/leaderboard?span=all")
        self.assertEqual((status, headers["Cache-Control"]), (200, "no-store"))
        self.assertEqual(sorted(data), ["accounts", "best_day", "earned", "earning", "flips", "held", "kinds", "kinds_more", "most", "paid", "profit",
                                        "quick", "since", "sold", "span", "won"])
        # the first account alone ...
        self.assertEqual((data["span"], data["sold"], data["profit"], [flip["item"] for flip in data["flips"]]), ("all", 1, 264000, ["Terminator"]))
        self.assertNotIn("account", data["flips"][0])
        # ... with every account next to it, the one that earned most first
        self.assertEqual(data["accounts"], [
            {"id": second.id, "label": "Steve", "head": "Steve", "sold": 2, "won": 1, "profit": 900000 - 401, "paid": 4000500, "held": 75, "best": 900000},
            {"id": first.id, "label": "Notch", "head": "Notch", "sold": 1, "won": 1, "profit": 264000, "paid": 900000, "held": 5400, "best": 264000}])
        # the second one, by its name
        status, data, _ = await self.call("GET", "/api/leaderboard?span=7d&instance=" + second.id)
        self.assertEqual((data["span"], data["sold"], data["won"], [flip["item"] for flip in data["flips"]]), ("7d", 2, 1, ["Hyperion"]))
        self.assertEqual([row["name"] for row in data["most"]], ["Hyperion", "Stick"])
        # everybody together: every flip says whose it was
        status, data, _ = await self.call("GET", "/api/leaderboard?span=today&instance=all")
        self.assertEqual((data["sold"], data["won"], data["profit"]), (3, 2, 900000 - 401 + 264000))
        self.assertEqual([(flip["item"], flip["account"]) for flip in data["flips"]], [("Hyperion", "Steve"), ("Terminator", "Notch")])
        self.assertEqual((data["quick"]["item"], data["quick"]["held"]), ("Hyperion", 120))
        self.assertEqual(len(data["accounts"]), 2)
        # a period that is none is today; an account that is none is not found
        status, data, _ = await self.call("GET", "/api/leaderboard?span=%00forever")
        self.assertEqual((status, data["span"]), (200, "today"))
        self.assertEqual((await self.call("GET", "/api/leaderboard?instance=nobody"))[0], 404)
        self.assertEqual((await self.call("POST", "/api/leaderboard", {}))[0], 404)

        # resetting the statistics of one account empties its rankings and leaves the other's
        status, _, _ = await self.call("POST", "/api/reset", {"what": "stats", "instance": second.id})
        self.assertEqual(status, 200)
        status, data, _ = await self.call("GET", "/api/leaderboard?span=all&instance=all")
        self.assertEqual((data["sold"], [flip["item"] for flip in data["flips"]]), (1, ["Terminator"]))
        self.assertEqual([(row["label"], row["sold"], row["best"]) for row in data["accounts"]], [("Notch", 1, 264000), ("Steve", 0, None)])
        self.assertEqual(self.sup.instances[first.id].state, sup_mod.ONLINE)


if __name__ == "__main__":
    unittest.main()

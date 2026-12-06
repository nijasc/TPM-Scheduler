"""The flipping clock: how long an account really flipped, and what an hour of it earned."""

import json
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402,F401  (sets up sys.path and test-mode variables)
from support import RunningSupervisor, wait_for  # noqa: E402

from nijasc_tpm import detectors, flipclock, supervisor as sup_mod  # noqa: E402
from nijasc_tpm.flipclock import FlipClock  # noqa: E402
from test_web import WebBase  # noqa: E402

DAY = 1_800_000_000.0       # some moment; the tests count from it
HOUR = 3600.0


def sample(offset, total):
    return {"t": int(DAY + offset), "total": total, "purse": total, "auctions": 0, "inventory": 0}


class LineTests(unittest.TestCase):
    def test_only_tpms_own_line_starts_or_stops_the_clock(self):
        self.assertEqual(flipclock.parse("[TPM] Flipping Notch on"), ("Notch", True))
        self.assertEqual(flipclock.parse("[TPM] Flipping jeb_ off"), ("jeb_", False))
        # as TPM prints it, with its colours, once the console has been cleaned
        printed = "\x1b[0m\x1b[1m\x1b[90m\x1b[33m[\x1b[96mTPM\x1b[33m] \x1b[90mFlipping Notch on\x1b[0m"
        self.assertEqual(flipclock.parse(detectors.clean_line(printed)), ("Notch", True))
        for other in ("[MVP+] Someone: [TPM] Flipping Notch on", "Notch: [TPM] Flipping Notch on", "[TPM] Flipping Notch maybe",
                      "[TPM] Flipping Notch on now", " [TPM] Flipping Notch on", "[TPM] Flipping not a name on", "[TPM] Flipping on", ""):
            self.assertIsNone(flipclock.parse(other), other)


class ClockTests(unittest.TestCase):
    def setUp(self):
        self.home = support.make_home("clock")
        self.path = self.home / "flipping.json"

    def tearDown(self):
        support.cleanup(self.home)

    def test_spans_are_counted_to_the_second(self):
        clock = FlipClock(None)
        self.assertFalse(clock.flipping)
        self.assertTrue(clock.set(True, DAY + 10))
        self.assertFalse(clock.set(True, DAY + 20))                         # said twice: still the same span
        self.assertTrue(clock.flipping)
        self.assertEqual(clock.seconds(DAY, DAY + 100, now=DAY + 70), 60)   # running: counted up to now
        self.assertTrue(clock.set(False, DAY + 70.5))
        self.assertFalse(clock.set(False, DAY + 80))
        clock.set(True, DAY + 100)
        clock.set(False, DAY + 130)
        self.assertEqual(clock.spans, [[DAY + 10, DAY + 70.5], [DAY + 100, DAY + 130]])
        self.assertEqual(clock.seconds(DAY, DAY + 1000), 90.5)
        self.assertEqual(clock.seconds(DAY + 60, DAY + 110), 10.5 + 10)     # only what lies inside
        self.assertEqual(clock.seconds(DAY + 200, DAY + 300), 0)
        self.assertEqual(clock.pieces(DAY + 60, DAY + 110), [(DAY + 60, DAY + 70.5), (DAY + 100, DAY + 110)])

    def test_it_survives_a_restart_and_a_sudden_end(self):
        clock = FlipClock(self.path)
        clock.set(True, DAY)
        clock.set(False, DAY + 50)
        clock.set(True, DAY + 100)
        clock.beat(DAY + 130)                                               # still running, written down
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        # the scheduler dies here; the next one knows the span ran at least until it was last seen
        again = FlipClock(self.path)
        self.assertFalse(again.flipping)
        self.assertEqual(again.spans, [[DAY, DAY + 50], [DAY + 100, DAY + 130]])
        again.set(True, DAY + 200)
        again.set(False, DAY + 260)
        self.assertEqual(FlipClock(self.path).seconds(DAY, DAY + 1000), 50 + 30 + 60)
        # a clean stop leaves nothing open
        self.assertIsNone(json.loads(self.path.read_text())["open"])

    def test_a_damaged_file_is_no_reason_to_stop(self):
        for content in ("", "not json", "[]", '{"spans": "x"}', '{"spans": [[1, 2, 3], ["a", "b"], [5, 4], [true, 9], null]}'):
            self.path.write_text(content)
            clock = FlipClock(self.path)
            self.assertEqual(clock.spans, [], content)
            self.assertTrue(clock.set(True, DAY))
        self.path.write_text(json.dumps({"spans": [[DAY, DAY + 10], [DAY + 5, DAY + 20], [DAY + 30, DAY + 40]], "open": [DAY + 35, DAY + 50]}))
        self.assertEqual(FlipClock(self.path).spans, [[DAY, DAY + 10], [DAY + 30, DAY + 40]])     # nothing counted twice

    def test_a_clock_set_back_counts_nothing_twice(self):
        clock = FlipClock(None)
        clock.set(True, DAY + 100)
        clock.set(False, DAY + 200)
        clock.set(True, DAY + 150)                                          # the machine's clock jumped back
        clock.set(False, DAY + 260)
        self.assertEqual(clock.seconds(DAY, DAY + 1000), 100 + 60)
        clock.set(True, DAY + 300)
        clock.set(False, DAY + 290)                                         # ended "before" it began: no time at all
        self.assertEqual(clock.seconds(DAY, DAY + 1000), 160)

    def test_old_spans_are_forgotten(self):
        clock = FlipClock(None)
        clock.set(True, DAY)
        clock.set(False, DAY + HOUR)
        clock.set(True, DAY + flipclock.KEEP + 2 * HOUR)
        clock.set(False, DAY + flipclock.KEEP + 3 * HOUR)
        self.assertEqual(len(clock.spans), 1)

    def test_several_accounts_at_work_are_counted_once(self):
        first, second, third = FlipClock(None), FlipClock(None), FlipClock(None)
        first.set(True, DAY)
        first.set(False, DAY + 100)
        second.set(True, DAY + 50)                                          # overlaps the first
        second.set(False, DAY + 150)
        third.set(True, DAY + 300)                                          # alone, later, still running
        self.assertEqual(flipclock.together([first, second, third], DAY, DAY + 1000, now=DAY + 340), 150 + 40)
        self.assertEqual(flipclock.together([first, second], DAY + 80, DAY + 120), 40)
        self.assertEqual(flipclock.together([], DAY, DAY + 1000), 0)
        self.assertEqual(first.seconds(DAY, DAY + 1000) + second.seconds(DAY, DAY + 1000), 200)   # each for itself


class ViewTests(unittest.TestCase):
    def clock(self, *spans):
        clock = FlipClock(None)
        for start, end in spans:
            clock.set(True, DAY + start)
            if end is not None:
                clock.set(False, DAY + end)
        return clock

    def test_today_begins_at_midnight(self):
        now = time.mktime((2026, 12, 4, 15, 30, 0, 0, 0, -1))
        self.assertEqual(flipclock.span_start("today", now), time.mktime((2026, 12, 4, 0, 0, 0, 0, 0, -1)))
        self.assertEqual(flipclock.span_start("7d", now), now - 7 * 86400)
        self.assertEqual(flipclock.span_start("30d", now), now - 30 * 86400)

    def test_profit_is_worth_at_the_end_minus_at_the_start_per_hour_of_flipping(self):
        now = DAY + 30 * 86400
        since = now - 7 * 86400
        # flipping 2 hours, a break of 1, flipping 3 hours: 5 hours between the first and the last sample
        clock = FlipClock(None)
        clock.set(True, since + HOUR)
        clock.set(False, since + 3 * HOUR)
        clock.set(True, since + 4 * HOUR)
        clock.set(False, since + 7 * HOUR)
        samples = [{"t": since + HOUR, "total": 100_000_000}, {"t": since + 3 * HOUR, "total": 108_000_000},
                   {"t": since + 7 * HOUR, "total": 125_000_000}]
        seen = flipclock.view([clock], samples, None, "7d", now)
        self.assertEqual((seen["span"], seen["since"], seen["flipping"]), ("7d", since, False))
        self.assertEqual(seen["seconds"], 5 * HOUR)
        self.assertEqual((seen["start"]["total"], seen["end"]["total"], seen["profit"]), (100_000_000, 125_000_000, 25_000_000))
        self.assertEqual(seen["measured"], 5 * HOUR)
        self.assertEqual(seen["per_hour"], 5_000_000)                       # not 25M / 6 hours on the wall
        self.assertEqual([point["total"] for point in seen["points"]], [100_000_000, 108_000_000, 125_000_000])

    def test_the_period_starts_with_what_there_was_and_ends_with_what_there_is(self):
        now = DAY + 30 * 86400
        since = now - 7 * 86400
        clock = FlipClock(None)
        clock.set(True, since - 2 * HOUR)                                   # was flipping before the period, and still is
        samples = [{"t": since - 9 * HOUR, "total": 1}, {"t": since - HOUR, "total": 50_000_000},
                   {"t": since + 2 * HOUR, "total": 60_000_000}]
        seen = flipclock.view([clock], samples, 90_000_000, "7d", now)
        self.assertTrue(seen["flipping"])
        self.assertEqual(seen["points"][0], {"t": since, "total": 50_000_000})   # the last value from before, at the start
        self.assertEqual(seen["points"][-1], {"t": now, "total": 90_000_000})    # what it is right now, at the end
        self.assertEqual(seen["seconds"], 7 * 86400)
        self.assertEqual(seen["profit"], 40_000_000)
        self.assertEqual(seen["per_hour"], round(40_000_000 / (7 * 24)))

    def test_too_little_to_say_anything(self):
        now = DAY + 86400
        clock = self.clock()
        empty = flipclock.view([clock], [], None, "7d", now)
        self.assertEqual((empty["seconds"], empty["points"], empty["profit"], empty["per_hour"], empty["start"]), (0, [], None, None, None))
        one = flipclock.view([clock], [], 5_000_000, "7d", now)
        self.assertEqual((len(one["points"]), one["profit"], one["per_hour"]), (1, None, None))
        # a profit, but after five minutes of flipping an hourly figure would be noise
        clock.set(True, now - 300)
        samples = [{"t": now - 300, "total": 1_000_000}]
        brief = flipclock.view([clock], samples, 3_000_000, "7d", now)
        self.assertEqual((brief["profit"], brief["per_hour"], brief["seconds"]), (2_000_000, None, 300))
        # an unknown period is the first one
        self.assertEqual(flipclock.view([clock], [], None, "nonsense", now)["span"], "today")

    def test_all_accounts_together(self):
        now = DAY + 30 * 86400
        since = now - 7 * 86400
        first, second = FlipClock(None), FlipClock(None)
        first.set(True, since + HOUR)
        first.set(False, since + 5 * HOUR)
        second.set(True, since + 3 * HOUR)
        second.set(False, since + 9 * HOUR)
        samples = [{"t": since + HOUR, "total": 200_000_000}, {"t": since + 9 * HOUR, "total": 240_000_000}]
        seen = flipclock.view([first, second], samples, None, "7d", now)
        self.assertEqual(seen["seconds"], 8 * HOUR)                         # the bots were at work for 8 hours
        self.assertEqual(seen["per_hour"], 5_000_000)                       # and earned 40M in them


class RunningClockTests(unittest.IsolatedAsyncioTestCase):
    """The clock of a running account: started and stopped by what its TPM says."""

    def setUp(self):
        self.home = support.make_home("flip")
        support.install_fake_tpm(self.home)

    def tearDown(self):
        support.cleanup(self.home)

    def configure(self, *runs, settings=None):
        support.write_scenario(self.home, *runs)
        return support.configure(self.home, settings=settings)

    async def test_tpm_says_when_it_flips_and_the_time_in_between_is_counted(self):
        paths = self.configure("try:Notch; in:Notch; logmc:[TPM] Flipping Notch off; sleep:0.4; logmc:[TPM] Flipping Notch on; sleep:1.0; "
                               "logmc:[TPM] Flipping Notch off; sleep:0.4; logmc:[TPM] Flipping Notch on; hang")
        async with RunningSupervisor(paths, clock_every=0.1) as running:
            sup = running.sup
            clock = sup.clock
            await running.state(sup_mod.ONLINE)
            self.assertFalse(clock.flipping)                                # online, but not where it flips yet
            self.assertFalse(sup.status()["flipping"])
            await wait_for(lambda: clock.flipping, 5, "the first on")
            self.assertTrue(sup.status()["flipping"])
            await wait_for(lambda: len(clock.spans) == 1, 5, "the off")
            start, end = clock.spans[0]
            self.assertAlmostEqual(end - start, 1.0, delta=0.2)             # what TPM said, not when somebody looked
            await wait_for(lambda: clock.flipping, 5, "the second on")
            # machine data: none of it in the console
            self.assertFalse(any("Flipping" in line for line in sup.recent_lines()))
            self.assertNotIn("Flipping", paths.console_log.read_text())
            # written down while it runs, so that a sudden end loses seconds
            await wait_for(lambda: json.loads((paths.runtime / "flipping.json").read_text())["open"] is not None, 5, "the heartbeat")
            # a restart ends the span at that moment, and the new TPM has not said anything yet
            sup.request_restart("manual")
            await running.starts(2)
            await wait_for(lambda: len(clock.spans) == 2 and not clock.flipping, 5, "the restart to stop the clock")
        again = FlipClock(paths.runtime / "flipping.json")
        self.assertEqual(len(again.spans), 2)
        self.assertFalse(again.flipping)

    async def test_stopping_and_pausing_stop_the_clock(self):
        paths = self.configure("try:Notch; in:Notch; logmc:[TPM] Flipping Notch on; hang")
        async with RunningSupervisor(paths) as running:
            clock = running.sup.clock
            await wait_for(lambda: clock.flipping, 10, "flipping")
            running.sup.request_pause(None)
            await running.state(sup_mod.PAUSED)
            self.assertFalse(clock.flipping)
            self.assertEqual(len(clock.spans), 1)
            running.sup.request_resume()
            await wait_for(lambda: clock.flipping, 10, "flipping again")
        self.assertEqual(len(FlipClock(paths.runtime / "flipping.json").spans), 2)      # the scheduler stopped: span closed

    async def test_a_kicked_or_crashed_account_does_not_flip(self):
        paths = self.configure("try:Notch; in:Notch; logmc:[TPM] Flipping Notch on; sleep:0.3; kick:Notch:You were kicked; hang",
                               "try:Notch; in:Notch; logmc:[TPM] Flipping Notch on; sleep:0.3; crash:boom",
                               "try:Notch; in:Notch; hang")
        async with RunningSupervisor(paths) as running:
            clock = running.sup.clock
            await running.starts(3, timeout=20)
            await running.state(sup_mod.ONLINE)
            self.assertFalse(clock.flipping)
            self.assertEqual(len(clock.spans), 2)
            for start, end in clock.spans:
                self.assertAlmostEqual(end - start, 0.3, delta=0.25)

    async def test_only_an_account_that_is_logged_in_is_believed(self):
        paths = self.configure("try:Notch; in:Notch; logmc:[TPM] Flipping Herobrine on; logmc:[MVP+] Someone: [TPM] Flipping Notch on; "
                               "print:Notch: [TPM] Flipping Notch on; sleep:0.5; chat")
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.ONLINE)
            await wait_for(lambda: any("hello 2" in line for line in running.sup.recent_lines()), 5, "the chat")
            self.assertFalse(running.sup.clock.flipping)
            self.assertEqual(running.sup.clock.spans, [])

    async def test_a_tpm_that_does_not_say_flips_while_online_and_connected_to_coflnet(self):
        # an older TPM, or another program behind a custom start command
        paths = self.configure("try:Notch; in:Notch; sleep:0.3; logmc:[TPM] Started cofl connection!; sleep:0.8; "
                               "logmc:[TPM] Cofl connection stopped. Auto reconnecting; hang")
        async with RunningSupervisor(paths) as running:
            clock = running.sup.clock
            await running.state(sup_mod.ONLINE)
            self.assertFalse(clock.flipping)
            await wait_for(lambda: len(clock.spans) == 1, 5, "the connection to come and go")
            self.assertAlmostEqual(clock.spans[0][1] - clock.spans[0][0], 0.8, delta=0.2)
            self.assertFalse(clock.flipping)


class FlippingApiTests(WebBase):
    """What the dashboard is told: time, worth at both ends, profit per hour."""
    scenario = "try:Notch; in:Notch; logmc:[TPM] Flipping Notch on; echo"

    async def test_time_profit_and_profit_per_hour(self):
        self.assertEqual((await self.call("GET", "/api/flipping"))[0], 401)
        await self.login()
        instance = self.sup.primary
        await wait_for(lambda: instance.clock.flipping, 10, "flipping")
        await wait_for(lambda: instance.clock.seconds(0, time.time()) >= 0.2, 5, "a moment of flipping")
        # nothing is known about its worth yet: the time counts, the rest waits
        status, data, _ = await self.call("GET", "/api/flipping?span=7d")
        self.assertEqual(status, 200)
        self.assertEqual(sorted(data), ["end", "flipping", "measured", "now", "per_hour", "points", "profit", "seconds", "since", "span", "start"])
        self.assertEqual((data["span"], data["flipping"], data["points"], data["profit"], data["per_hour"]), ("7d", True, [], None, None))
        self.assertGreater(data["seconds"], 0)

        # it flipped for two hours earlier today, and was worth 100M three hours ago
        now = time.time()
        instance.clock.spans.insert(0, [now - 3 * 3600, now - 3600])
        self.assertTrue(instance.worth.add({"purse": 100_000_000, "listed": 0, "sold": 0, "expired": 0}, now - 3 * 3600))
        # the bot has read its purse but not the auction house yet: what it is worth right now is
        # not known, and the line does not end in a number that is too low
        support.write_panel(self.paths, "Notch", auctions=None)
        instance._panel_cache = None
        status, data, _ = await self.call("GET", "/api/flipping?span=7d")
        self.assertEqual((len(data["points"]), data["end"], data["profit"]), (1, None, None))
        support.write_panel(self.paths, "Notch")
        instance._panel_cache = None
        worth_now = instance.money()["total"]
        status, data, _ = await self.call("GET", "/api/flipping?span=7d")
        self.assertEqual(data["start"]["total"], 100_000_000)
        self.assertEqual(data["end"]["total"], worth_now)                    # what it is worth right now ends the line
        self.assertEqual(data["profit"], worth_now - 100_000_000)
        self.assertAlmostEqual(data["measured"], 2 * 3600, delta=30)
        self.assertAlmostEqual(data["per_hour"], data["profit"] / (data["measured"] / 3600), delta=abs(data["profit"]) * 0.01 + 1)
        self.assertEqual(len(data["points"]), 2)
        # the same in short with every account, for today
        status, state, _ = await self.call("GET", "/api/state")
        flip = state["instances"][0]["flip"]
        self.assertEqual(sorted(flip), ["flipping", "measured", "per_hour", "profit", "seconds"])
        self.assertTrue(flip["flipping"])
        # the flipping time the rate was measured over is never more than all of it
        self.assertLessEqual(flip["measured"], flip["seconds"] + 1)
        self.assertTrue(state["status"]["flipping"])
        # an unknown period is today; an unknown account is said to be gone
        self.assertEqual((await self.call("GET", "/api/flipping?span=forever"))[1]["span"], "today")
        self.assertEqual((await self.call("GET", "/api/flipping"))[1]["span"], "today")
        self.assertEqual((await self.call("GET", "/api/flipping?instance=herobrine"))[0], 404)
        # with one account "all" is that account
        self.assertEqual((await self.call("GET", "/api/flipping?instance=all&span=7d"))[1]["profit"], data["profit"])


if __name__ == "__main__":
    unittest.main()

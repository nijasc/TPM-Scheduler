"""What became of the flips of the last hour: counted from what TPM, Coflnet and the game print."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402
from support import RunningSupervisor, wait_for  # noqa: E402

from nijasc_tpm import flow, supervisor as sup_mod  # noqa: E402
from test_web import WebBase  # noqa: E402

NOW = 1_800_000_000
OFFER = "[TPM] Notch is trying to purchase Hyperion for 900M (target 1.2B)"


class LineTests(unittest.TestCase):
    def test_every_line_that_says_what_became_of_a_flip(self):
        for line, expected in [
            (OFFER, {"offered": 1}),
            ("[TPM] Notch is trying to purchase ✪ Heroic Hyperion ✪✪ for 1,250,000 (target 2M)", {"offered": 1}),
            ("[TPM] Heroic Hyperion added to pipeline because Auction House is open and state is listing!", {"busy": 1}),
            ("[TPM] Can't open flips while moving :(", {"away": 1}),
            ("[TPM] Can't open flips while getting ready :(", {"away": 1}),
            ("[TPM] Potatoed :(", {"lost": 1}),
            ("This auction wasn't found!", {"lost": 1}),
            ("This auction is unavailable!", {"lost": 1}),
            ("There was an error with the auction house! (AUCTION_EXPIRED_OR_NOT_FOUND)", {"lost": 1}),
            ("You purchased Hyperion for 900,000,000 coins!", {"bought": 1}),
            ("You don't have enough coins to afford this bid!", {"poor": 1}),
            # Coflnet's count of what the account's own settings blocked, however it words it
            ("[Coflnet]: there were 135 flips blocked by your filter the last minute", {"blocked": 135}),
            ("[Coflnet]: Your settings blocked 135 in the last minute", {"blocked": 135}),
            ("[Coflnet]: Your settings blocked 1,350 in the last minute", {"blocked": 1350}),
            ("[Coflnet]: Your settings blocked 20481 in the last minute", {"blocked": 20481}),
        ]:
            self.assertEqual(flow.kind_of(line), expected, line)

    def test_what_is_no_such_line(self):
        for line in [
            "", "a plain line", "[TPM] Opening Hyperion", "[TPM] Auction bought in 87ms", "[TPM] Started cofl connection!",
            "[Coflnet]: Hello Notch (jan*************@****l.com)", "[Coflnet]: You have PREMIUM PLUS until 2027-Mar-04 09:51 UTC",
            "[Coflnet]: nothing was blocked", "[Coflnet]: blocked for a minute", "[Coflnet]: 5 minutes until the update",
            # a number that is no count
            "[Coflnet]: Your settings blocked 99999999999999 in the last minute",
            # what other people write starts with who wrote it, or is passed on by Coflnet as chat
            "[MVP+] Someone: You purchased Hyperion for 900,000,000 coins!",
            "Someone: This auction wasn't found!",
            "[Coflnet]: [Chat] Someone: my settings blocked 500 in the last minute",
            "[Chat] Someone: [Coflnet]: Your settings blocked 500 in the last minute",
            "From Someone: [TPM] Potatoed :(",
            " [TPM] Potatoed :(",
            "You purchased Hyperion for lots of coins!",
        ]:
            self.assertIsNone(flow.kind_of(line), line)

    def test_several_accounts_in_one_tpm(self):
        both = ["Notch", "Steve"]
        self.assertEqual(flow.kind_of("Steve: You purchased Hyperion for 900,000,000 coins!", both), {"bought": 1})
        self.assertEqual(flow.kind_of("Notch: This auction wasn't found!", both), {"lost": 1})
        self.assertEqual(flow.kind_of("[TPM] Steve is trying to purchase Hyperion for 900M (target 1.2B)", both), {"offered": 1})
        # somebody who is not one of the accounts is somebody writing in the chat
        self.assertIsNone(flow.kind_of("Herobrine: You purchased Hyperion for 900,000,000 coins!", both))
        self.assertIsNone(flow.kind_of("Steve: You purchased Hyperion for 900,000,000 coins!", ["Notch"]))


class HourTests(unittest.TestCase):
    def test_the_last_hour_is_added_up_and_what_is_older_is_forgotten(self):
        counted = flow.Flow(now=NOW)
        self.assertEqual(counted.view(NOW), {"offered": 0, "blocked": 0, "bought": 0, "lost": 0, "busy": 0, "away": 0, "poor": 0, "minutes": 0})
        self.assertFalse(counted.feed("a plain line", now=NOW))
        for minute in range(90):
            at = NOW + minute * 60
            self.assertTrue(counted.feed(OFFER, now=at))
            self.assertTrue(counted.feed("[Coflnet]: there were 10 flips blocked by your filter the last minute", now=at + 1))
            if minute % 30 == 0:
                counted.feed("You purchased Hyperion for 900,000,000 coins!", now=at + 2)
        # ten minutes in: ten minutes were counted, and the page can say so
        early = flow.Flow(now=NOW)
        for minute in range(10):
            early.feed(OFFER, now=NOW + minute * 60)
        self.assertEqual((early.view(NOW + 600)["offered"], early.view(NOW + 600)["minutes"]), (10, 10))
        # after an hour and a half: the last sixty minutes, no more
        view = counted.view(NOW + 89 * 60 + 30)
        self.assertEqual((view["offered"], view["blocked"], view["bought"], view["minutes"]), (60, 600, 2, 60))
        self.assertLessEqual(len(counted.minutes), 66)
        # nothing happens for an hour: nothing is left, and nothing is kept
        self.assertEqual(counted.view(NOW + 200 * 60)["offered"], 0)
        self.assertEqual(counted.minutes, {})
        # a clock that was set back does not count the future
        counted.feed(OFFER, now=NOW + 300 * 60)
        self.assertEqual(counted.view(NOW + 290 * 60)["offered"], 0)

    def test_starting_over(self):
        counted = flow.Flow(now=NOW)
        counted.feed(OFFER, now=NOW + 60)
        counted.reset(now=NOW + 3000)
        self.assertEqual((counted.view(NOW + 3060)["offered"], counted.view(NOW + 3060)["minutes"]), (0, 1))


class RunningTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.home = support.make_home("flow")
        support.install_fake_tpm(self.home)

    def tearDown(self):
        support.cleanup(self.home)

    async def test_the_console_is_counted_as_it_is_printed(self):
        support.write_scenario(self.home, "; ".join([
            "try:Notch", "in:Notch",
            "logmc:" + OFFER,
            "logmc:[TPM] Opening Hyperion",
            "logmc:You purchased Hyperion for 900,000,000 coins!",
            "logmc:" + OFFER,
            "logmc:This auction wasn't found!",
            "logmc:[Coflnet]: there were 42 flips blocked by your filter the last minute",
            # somebody in the chat: not the game, not Coflnet
            "logmc:[MVP+] Someone: You purchased Hyperion for 900,000,000 coins!",
            "echo"]))
        paths = support.configure(self.home)
        async with RunningSupervisor(paths) as running:
            sup = running.sup
            await running.state(sup_mod.ONLINE)
            await wait_for(lambda: sup.flow.view()["blocked"] == 42, 10, "the lines of the console")
            view = sup.status()["flow"]
            self.assertEqual({kind: view[kind] for kind in flow.KINDS},
                             {"offered": 2, "blocked": 42, "bought": 1, "lost": 1, "busy": 0, "away": 0, "poor": 0})
            # the lines themselves stay in the console: they are the bot's and Coflnet's own words
            self.assertTrue(any(OFFER in line for line in sup.recent_lines()))
            # "Reset data > Statistics" starts this count over too
            sup.primary.reset_data(["stats"])
            self.assertEqual(sup.status()["flow"]["offered"], 0)


    async def test_a_tpm_with_several_accounts_is_counted_while_one_of_them_is_away(self):
        # TPM keeps "<account>: " in front of the game's lines as long as it runs several
        # accounts, also while only one of them is logged in.
        support.write_scenario(self.home, "try:Notch; in:Notch; logmc:Notch: You purchased Hyperion for 900,000,000 coins!; "
                                          "logmc:Herobrine: You purchased Hyperion for 900,000,000 coins!; echo")
        paths = support.configure(self.home, igns=["Notch", "jeb_"])
        async with RunningSupervisor(paths) as running:
            sup = running.sup
            await wait_for(lambda: any("ready for input" in line for line in sup.recent_lines()), 10, "the echo loop")
            self.assertEqual(sup.logged_in, ["Notch"])
            self.assertEqual((sup.flow.view()["bought"], sup.flips.total["bought"]), (1, 1))
            self.assertEqual(sup.flips.recent[-1]["who"], "Notch")


class FlowApiTests(WebBase):
    scenario = "try:Notch; in:Notch; logmc:" + OFFER + "; echo"

    async def test_the_state_has_the_count(self):
        await self.login()
        await self.running.state(sup_mod.ONLINE)
        await wait_for(lambda: self.sup.flow.view()["offered"] == 1, 10, "the offer")
        status = (await self.call("GET", "/api/state"))[1]["status"]
        self.assertEqual(sorted(status["flow"]), sorted(flow.KINDS + ("minutes",)))
        self.assertEqual(status["flow"]["offered"], 1)


if __name__ == "__main__":
    unittest.main()

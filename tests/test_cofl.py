"""Coflnet's sign-in, followed up by the scheduler: it asks Coflnet whether somebody signed in,
and once somebody did, whether the account is verified."""

import asyncio
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402
from support import RunningSupervisor, wait_for  # noqa: E402

from nijasc_tpm import supervisor as sup_mod  # noqa: E402
from test_web import WebBase  # noqa: E402

SCENARIO = "try:Notch; in:Notch; cofl:Notch"
QUICK = {"tick": 0.05, "every": 0.3, "slow_after": 1800.0, "slow": 600.0, "fast": 0.1, "fast_for": 300.0,
         "signed_in": 0.1, "bid": 0.3, "again": 0.3}
ASK = "/cofl verify"        # a TPM with one account takes it as it is


def asked(sup):
    return sum(1 for line in sup.recent_lines() if "got: " + ASK in line)


def said(sup, words):
    return any(words in line for line in sup.recent_lines())


class SignInTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.home = support.make_home("cofl")
        support.install_fake_tpm(self.home)
        support.write_scenario(self.home, SCENARIO)
        self.paths = support.configure(self.home)

    def tearDown(self):
        support.cleanup(self.home)

    async def test_a_sign_in_is_picked_up_and_the_account_verified_by_itself(self):
        async with RunningSupervisor(self.paths, cofl_pace=QUICK) as running:
            sup = running.sup
            await running.state(sup_mod.ONLINE)
            await wait_for(lambda: sup.flips.cofl["logins"], 5, "the sign-in link")
            # nobody signed in yet: the bot asks now and then, and Coflnet says so
            await wait_for(lambda: asked(sup) >= 2, 5, "two questions")
            self.assertTrue(said(sup, "You are not logged in. Please log in first."))
            self.assertIs(sup.flips.cofl["linked"], False)
            self.assertEqual(len(sup.flips.cofl["logins"]), 1)                     # the same link, repeated: still one
            # the owner signs in on Coflnet's website. Nothing tells the bot; it finds out by asking
            (self.home / "fake-cofl.txt").write_text("signed")
            with self.assertLogs("nijasc_tpm", "INFO") as logs:
                await wait_for(lambda: sup.flips.cofl["linked"] is True, 5, "the sign-in to be picked up")
            self.assertTrue(any("Notch is signed in to Coflnet" in line for line in logs.output), logs.output)
            self.assertEqual((sup.flips.cofl["logins"], sup.flips.cofl["tier"]), ([], "Premium Plus"))
            # asked once more, Coflnet wants a bid; TPM places it; asked again, Coflnet has seen it
            await wait_for(lambda: said(sup, "Bid 868 coins for Coflnet's check"), 5, "the bid")
            await wait_for(lambda: said(sup, "You are verified."), 5, "Coflnet to know the account")
            self.assertIsNone(sup.flips.cofl["verify"])
            # ... and that is the end of it
            await asyncio.sleep(0.2)
            count = asked(sup)
            await asyncio.sleep(1.0)
            self.assertEqual(asked(sup), count)
            self.assertIsNone(sup._cofl_due)

    async def test_an_account_coflnet_knows_is_asked_about_once(self):
        (self.home / "fake-cofl.txt").write_text("verified")
        async with RunningSupervisor(self.paths, cofl_pace=QUICK) as running:
            sup = running.sup
            await running.state(sup_mod.ONLINE)
            await wait_for(lambda: said(sup, "You are verified."), 5, "Coflnet to know the account")
            await asyncio.sleep(0.8)
            self.assertEqual(asked(sup), 2)                 # "did somebody sign in?" and "is the account verified?"
            self.assertFalse(said(sup, "Bid 868"))
            self.assertIs(sup.flips.cofl["linked"], True)

    async def test_how_often_coflnet_is_asked(self):
        pace = dict(sup_mod.Supervisor(self.paths).cofl_pace, tick=3600.0)         # the real pace, by hand
        self.assertEqual((pace["every"], pace["slow"], pace["fast"]), (60.0, 600.0, 15.0))
        async with RunningSupervisor(self.paths, cofl_pace=pace) as running:
            sup = running.sup
            await running.state(sup_mod.ONLINE)
            await wait_for(lambda: sup.flips.cofl["logins"], 5, "the sign-in link")
            start = sup._cofl_since
            # every minute for the first half hour after the link came ...
            self.assertEqual(sup._cofl_step(start + 59), [])
            self.assertEqual(sup._cofl_step(start + 61), [ASK])
            self.assertEqual(sup._cofl_step(start + 100), [])
            self.assertEqual(sup._cofl_step(start + 122), [ASK])
            # ... then every ten minutes
            self.assertEqual(sup._cofl_step(start + 1900), [ASK])
            self.assertEqual(sup._cofl_step(start + 1900 + 500), [])
            self.assertEqual(sup._cofl_step(start + 1900 + 601), [ASK])
            # the link is opened on the dashboard: somebody is signing in right now
            self.assertTrue(sup.cofl_link_opened())
            now = time.monotonic()
            self.assertEqual(sup._cofl_step(now + 14), [])
            self.assertEqual(sup._cofl_step(now + 16), [ASK])
            self.assertEqual(sup._cofl_step(now + 25), [])
            self.assertEqual(sup._cofl_step(now + 32), [ASK])
            # nobody signed in within five minutes: back to the calmer pace
            self.assertEqual(sup._cofl_step(now + 301), [ASK])
            self.assertEqual(sup._cofl_step(now + 330), [])
            self.assertEqual(sup._cofl_step(now + 362), [ASK])
            # a bot that is not there is not asked, and the question is not lost
            sup.request_pause(None)
            await running.state(sup_mod.PAUSED)
            self.assertEqual(sup._cofl_step(now + 5000), [])
            self.assertFalse(sup.cofl_link_opened())        # the link went with the bot's connection

    async def test_a_bot_that_is_signed_in_is_left_alone(self):
        support.write_scenario(self.home, "try:Notch; in:Notch; logmc:[TPM] Started cofl connection!; "
                                          "logmc:[Coflnet]: Hello Notch (own**********@****l.com) ; echo")
        async with RunningSupervisor(self.paths, cofl_pace=QUICK) as running:
            sup = running.sup
            await running.state(sup_mod.ONLINE)
            await wait_for(lambda: said(sup, "ready for input"), 5, "the echo loop")
            await asyncio.sleep(0.8)
            self.assertFalse(said(sup, "/cofl verify"))
            self.assertEqual(sup._cofl_step(time.monotonic() + 99999), [])


class OpenedTests(WebBase):
    """The dashboard says when the sign-in link was opened."""
    scenario = SCENARIO

    async def test_opening_the_link_makes_the_bot_ask_soon(self):
        self.assertEqual((await self.call("POST", "/api/cofl", {"action": "opened"}))[0], 401)
        await self.login()
        await self.running.state(sup_mod.ONLINE)
        await wait_for(lambda: self.sup.flips.cofl["logins"], 5, "the sign-in link")
        before = time.monotonic()
        status, data, _ = await self.call("POST", "/api/cofl", {"action": "opened"})
        self.assertEqual((status, data), (200, {"ok": True, "waiting": True}))
        due = self.sup.primary._cofl_due
        self.assertTrue(before + 14 <= due <= time.monotonic() + 15.5, due - before)
        self.assertEqual(self.sup._cofl_step(due + 0.1), [ASK])
        # without a link there is nothing to wait for, and saying so is no error: a bot that is
        # stopped has no connection to Coflnet, and the link went with it
        self.sup.request_pause(None)
        await self.running.state(sup_mod.PAUSED)
        self.assertEqual(self.sup.flips.cofl["logins"], [])
        self.assertIs(self.sup.flips.cofl["connected"], False)
        status, data, _ = await self.call("POST", "/api/cofl", {"action": "opened"})
        self.assertEqual((status, data), (200, {"ok": True, "waiting": False}))


if __name__ == "__main__":
    unittest.main()

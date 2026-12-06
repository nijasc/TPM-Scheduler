"""Keeping the auction house in order: the round every account goes through after a start and
every quarter of an hour, and "Sell regularly"."""

import asyncio
import json
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402
from support import RunningSupervisor, wait_for  # noqa: E402

from nijasc_tpm import liquidate, panel, settings as settings_mod, supervisor as sup_mod, upkeep  # noqa: E402
from nijasc_tpm.paths import Paths  # noqa: E402
from test_web import WebBase  # noqa: E402

NOW = 1_800_000_000


class AccountBase(unittest.TestCase):
    def setUp(self):
        self.home = support.make_home("upkeep")
        self.paths = Paths(self.home)
        self.paths.ensure()

    def tearDown(self):
        support.cleanup(self.home)

    def account(self, **changes):
        support.write_panel(self.paths, "Notch", at=NOW, **changes)
        return panel.read(self.paths.saved_data, "Notch", NOW)

    def inventory(self, **marks):
        """The usual inventory, with the Hyperion (and others, by tag) marked: bought=..., value=..."""
        data = support.panel_data("Notch")["inventory"]
        for item in data["items"]:
            if item["tag"] == "HYPERION":
                item.update(marks)
        return data

    def tidy(self, **changes):
        """An account with nothing to collect, nothing expired and nothing of the bot's in the inventory."""
        base = support.panel_data("Notch")
        running = [item for item in base["auctions"]["items"] if item["status"] == "active"]
        changes.setdefault("auctions", {"at": NOW, "items": running})
        return self.account(**changes)


class NeededTests(AccountBase):
    def test_what_each_step_comes_to(self):
        full = self.account()                                     # one sold, one expired, a Hyperion that nobody says the bot bought
        self.assertEqual(upkeep.needed("bids", full, False), "bids")
        self.assertEqual(upkeep.needed("collect", full, False), "collect")
        self.assertEqual(upkeep.needed("relist", full, False), "relist")
        self.assertIsNone(upkeep.needed("sell", full, False))     # not the bot's: left alone
        self.assertEqual(upkeep.needed("sell", full, True), "sell all")                # ... unless everything is sold regularly
        tidy = self.tidy()
        self.assertEqual(upkeep.needed("bids", tidy, False), "bids")                   # always: only looking tells
        self.assertIsNone(upkeep.needed("collect", tidy, False))
        self.assertIsNone(upkeep.needed("relist", tidy, False))
        self.assertIsNone(upkeep.needed("nonsense", tidy, True))

    def test_what_the_bot_bought_is_listed_and_nothing_else(self):
        bought = self.account(inventory=self.inventory(bought=True, paid=45_000_000))
        self.assertEqual(upkeep.needed("sell", bought, False), "sell bought")
        self.assertEqual(upkeep.needed("sell", bought, True), "sell all")
        # without a price from Coflnet there is nothing to list it at
        unpriced = self.account(inventory=self.inventory(bought=True, paid=45_000_000, value=None))
        self.assertIsNone(upkeep.needed("sell", unpriced, False))
        # every auction slot is taken: next round
        packed = self.account(inventory=self.inventory(bought=True, paid=1), slots={"used": 14, "max": 14, "relist": True})
        self.assertIsNone(upkeep.needed("sell", packed, False))
        self.assertIsNone(upkeep.needed("sell", packed, True))
        # what the bot may never sell (the stack, the menu) does not make a round sell
        data = support.panel_data("Notch")["inventory"]
        only_kept = {"at": NOW, "items": [item for item in data["items"] if item["tag"] in ("ENCHANTED_PAPER", "SKYBLOCK_MENU")]}
        self.assertIsNone(upkeep.needed("sell", self.account(inventory=only_kept), True))
        self.assertIsNone(upkeep.needed("sell", self.account(inventory=None), True))


class RoundTests(AccountBase):
    def steps(self, rounds, account, sell_all, start, seconds, every=5.0):
        """Everything an account is asked to do in a stretch of time, as (second, step)."""
        asked = []
        moment = start
        while moment <= start + seconds:
            step = rounds.step(account, sell_all, moment)
            if step:
                asked.append((round(moment - start), step))
            moment += every
        return asked

    def test_a_first_round_after_the_start_and_one_every_quarter_of_an_hour(self):
        rounds = upkeep.Rounds()
        account = self.account(inventory=self.inventory(bought=True, paid=1))
        asked = self.steps(rounds, account, False, 1000.0, 2000)
        # a minute to settle, then one step at a time, half a minute apart; then again after a quarter of an hour
        self.assertEqual(asked[:5], [(60, "collect"), (90, "sell bought"), (120, "bids"), (150, "relist"), (180, "sell bought")])
        self.assertEqual([step for _, step in asked[5:10]], ["collect", "sell bought", "bids", "relist", "sell bought"])
        self.assertEqual(asked[5][0], 60 + 900)
        self.assertEqual(asked[10][0], 60 + 1800)
        self.assertLessEqual(len(asked), 15)

    def test_steps_that_are_not_needed_cost_no_time(self):
        rounds = upkeep.Rounds()
        tidy = self.tidy()
        asked = self.steps(rounds, tidy, False, 0.0, 1000)
        self.assertEqual(asked, [(60, "bids"), (960, "bids")])             # only the bids are looked at, every round
        # with everything sold regularly the inventory goes as well, before the bids and after
        rounds = upkeep.Rounds()
        self.assertEqual(self.steps(rounds, tidy, True, 0.0, 200), [(60, "sell all"), (90, "bids"), (120, "sell all")])

    def test_what_is_needed_is_looked_at_when_the_step_comes_up(self):
        rounds = upkeep.Rounds()
        tidy = self.tidy()
        self.assertEqual(rounds.step(tidy, False, 100.0), None)             # settling
        self.assertEqual(rounds.step(tidy, False, 161.0), "bids")           # nothing to collect or sell: straight to the bids
        # the claim brought an item into the inventory: the last step of the same round lists it
        claimed = self.tidy(inventory=self.inventory(bought=True, paid=868))
        self.assertIsNone(rounds.step(claimed, False, 170.0))               # half a minute between steps
        self.assertEqual(rounds.step(claimed, False, 192.0), "sell bought")
        self.assertIsNone(rounds.step(claimed, False, 300.0))               # the round is over
        self.assertEqual(rounds.step(claimed, False, 161.0 + 900), "sell bought")

    def test_an_account_that_is_away_or_on_hold_is_left_alone(self):
        rounds = upkeep.Rounds()
        self.assertIsNone(rounds.step(self.account(hold=True), True, 5000.0))
        support.write_panel(self.paths, "Notch", at=NOW - 600)
        away = panel.read(self.paths.saved_data, "Notch", NOW)
        self.assertIsNone(rounds.step(away, True, 5000.0))
        self.assertEqual(rounds.accounts, {})
        # each account has its own round, and a new run of TPM starts every one over
        first, second = self.account(), dict(self.account(), name="Steve")
        rounds.step(first, False, 0.0)
        rounds.step(second, False, 500.0)
        self.assertEqual(rounds.step(first, False, 61.0), "collect")
        self.assertIsNone(rounds.step(second, False, 61.0 + 400))            # it arrived later
        self.assertEqual(rounds.step(second, False, 561.0), "collect")
        rounds.reset()
        self.assertIsNone(rounds.step(first, False, 2000.0))                 # settling again
        self.assertEqual(rounds.step(first, False, 2061.0), "collect")


class TroubleTests(AccountBase):
    """How a step went is what the bot says in its note; one that keeps failing is told."""

    def noted(self, at, ok, text="words"):
        return self.account(note={"at": at, "text": text, "ok": ok})

    def test_a_step_that_fails_again_and_again_is_trouble(self):
        rounds = upkeep.Rounds()
        self.assertEqual(rounds.troubles(NOW), [])
        rounds.heard(self.noted(NOW, False))                        # nothing was asked: not an answer to anything
        self.assertEqual(rounds.failed, {})
        rounds.sent("Notch", "bids", NOW + 10)
        rounds.heard(self.noted(NOW, False))                        # a note from before the request
        rounds.heard(self.account())                                # no note at all
        self.assertEqual((rounds.failed, list(rounds.asked)), ({}, ["Notch"]))
        rounds.heard(self.noted(NOW + 11, False, '"Some Menu" opened instead'))
        self.assertEqual(rounds.failed["Notch"]["bids"]["times"], 1)
        self.assertEqual(rounds.asked, {})
        rounds.heard(self.noted(NOW + 11, False))                   # the same note is not read twice
        self.assertEqual(rounds.failed["Notch"]["bids"]["times"], 1)
        self.assertEqual(rounds.troubles(NOW + 20), [])             # once is not trouble
        rounds.sent("Notch", "bids", NOW + 900)
        rounds.heard(self.noted(NOW + 902, False, '"Some Menu" opened instead'))
        self.assertEqual(rounds.troubles(NOW + 910),
                         [{"account": "Notch", "step": "bids", "times": 2, "text": '"Some Menu" opened instead', "at": NOW + 902}])
        # listing counts as one thing, whichever way it was asked for
        rounds.sent("Notch", "sell bought", NOW + 930)
        rounds.heard(self.noted(NOW + 931, False))
        rounds.sent("Notch", "sell all", NOW + 960)
        rounds.heard(self.noted(NOW + 961, False, "x" * 500))
        told = rounds.troubles(NOW + 970)
        self.assertEqual([(entry["step"], entry["times"]) for entry in told], [("bids", 2), ("sell", 2)])
        self.assertEqual(len(told[1]["text"]), 300)
        # it works again: no longer trouble; the other one stays
        rounds.sent("Notch", "bids", NOW + 1800)
        rounds.heard(self.noted(NOW + 1801, True))
        self.assertEqual([entry["step"] for entry in rounds.troubles(NOW + 1810)], ["sell"])
        # a step that is not tried any more (nothing left to list) is not told for ever
        self.assertEqual(rounds.troubles(NOW + 961 + upkeep.STALE + 1), [])
        # a restart of TPM begins the rounds again and forgets what was asked, not what failed
        rounds.sent("Notch", "collect", NOW + 2000)
        rounds.reset()
        self.assertEqual((rounds.asked, rounds.accounts), ({}, {}))
        self.assertEqual(rounds.failed["Notch"]["sell"]["times"], 2)


QUICK = {"SETTLE": 0.3, "BETWEEN": 0.2, "EVERY": 3.0}


def on_disk(paths, name="Notch"):
    return json.loads((paths.saved_data / ("panel-%s.json" % name)).read_text())


class RunningTests(unittest.IsolatedAsyncioTestCase):
    """Against a stand-in for TPM that does what Panel.js does with the commands."""

    def setUp(self):
        self.home = support.make_home("upkeep")
        support.install_fake_tpm(self.home)
        support.write_scenario(self.home, "try:Notch; in:Notch; echo", "try:Notch; in:Notch; echo")
        self.patches = [unittest.mock.patch.object(upkeep, key, value) for key, value in QUICK.items()]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()
        support.cleanup(self.home)

    def typed(self, sup):
        return [line.split("got: ", 1)[1] for line in sup.recent_lines() if "got: /nt" in line]

    async def test_after_a_start_the_bot_collects_claims_and_relists_by_itself(self):
        paths = support.configure(self.home, settings={"screenshot_every": "off", "network_checks": False})
        async with RunningSupervisor(paths, upkeep_tick=0.05, worth_every=3600.0) as running:
            sup = running.sup
            await running.state(sup_mod.ONLINE)
            await wait_for(lambda: any("ready for input" in line for line in sup.recent_lines()), 5, "the echo loop")
            data = support.panel_data("Notch")
            data["inventory"]["items"][0].update(bought=True, paid=45_000_000)          # a Hyperion the bot bought and never listed
            bid = {"slot": 10, "kind": "stick", "name": "Stick", "color": "f", "count": 1, "tag": "STICK", "icon": "STICK", "uuid": "",
                   "status": "ended", "price": 868, "ends": None, "mine": True, "value": 5, "priced": True}
            support.write_panel(paths, "Notch", inventory=data["inventory"], bids={"at": int(time.time()), "items": [bid]})
            await wait_for(lambda: len(self.typed(sup)) >= 4, 10, "a whole round")
            self.assertEqual(self.typed(sup)[:4], ["/nt collect", "/nt sell bought", "/nt bids", "/nt relist"])
            # the stand-in says that it got a command before it has done it: wait for what the last one does
            await wait_for(lambda: all(item["status"] == "active" for item in on_disk(paths)["auctions"]["items"]), 5, "the relisting")
            after = on_disk(paths)
            self.assertEqual(after["purse"], 87322384 + 900000)                         # the sold auction was collected
            self.assertEqual(after["bids"]["items"], [])                                # what had ended was claimed
            self.assertEqual(sorted(item["status"] for item in after["auctions"]["items"]), ["active", "active", "active"])
            self.assertFalse(any(item["tag"] == "HYPERION" for item in after["inventory"]["items"]))      # listed
            self.assertFalse(sup.primary.regular_sell)
            self.assertNotIn("/nt sell all", self.typed(sup))
            # a quarter of an hour later (three seconds here) the next round looks at the bids again
            count = len(self.typed(sup))
            await wait_for(lambda: self.typed(sup)[count:].count("/nt bids") >= 1, 10, "the next round")
            # TPM is restarted: a first round again, without waiting for the quarter of an hour
            before = len(self.typed(sup))
            sup.request_restart("test")
            await wait_for(lambda: sup.stats["starts"] >= 2 and sup.state == sup_mod.ONLINE, 10, "the restart")
            await wait_for(lambda: any("ready for input" in line for line in sup.recent_lines()[-5:]), 5, "the echo loop")
            support.write_panel(paths, "Notch")
            await wait_for(lambda: "/nt bids" in self.typed(sup)[before:], 10, "the bids after the restart")

    async def test_sell_regularly_lists_the_whole_inventory_and_is_kept(self):
        paths = support.configure(self.home, settings={"screenshot_every": "off", "network_checks": False})
        async with RunningSupervisor(paths, upkeep_tick=0.05, worth_every=3600.0) as running:
            sup = running.sup
            await running.state(sup_mod.ONLINE)
            await wait_for(lambda: any("ready for input" in line for line in sup.recent_lines()), 5, "the echo loop")
            sup.primary.set_regular_sell(True)
            self.assertEqual(json.loads((paths.runtime / "upkeep.json").read_text()), {"sell_inventory": True})
            support.write_panel(paths, "Notch")
            await wait_for(lambda: "/nt sell all" in self.typed(sup), 10, "the inventory to be listed")
            await wait_for(lambda: not any(item["tag"] == "HYPERION" for item in on_disk(paths)["inventory"]["items"]), 5, "the Hyperion to be listed")
        # the scheduler is started again: the switch is still on
        self.assertTrue(sup_mod.Supervisor(paths).primary.regular_sell)
        (paths.runtime / "upkeep.json").write_text("{ not json")
        self.assertFalse(sup_mod.Supervisor(paths).primary.regular_sell)
        (paths.runtime / "upkeep.json").write_text(json.dumps({"sell_inventory": "yes"}))
        self.assertFalse(sup_mod.Supervisor(paths).primary.regular_sell)

    async def test_no_step_is_asked_right_after_a_flip_came(self):
        # Flips come in bursts, and a step takes the bot for a second or more. Not then.
        paths = support.configure(self.home, settings={"screenshot_every": "off", "network_checks": False})
        async with RunningSupervisor(paths, upkeep_tick=3600.0, worth_every=3600.0) as running:
            sup = running.sup
            first = sup.primary
            await running.state(sup_mod.ONLINE)
            await wait_for(lambda: any("ready for input" in line for line in sup.recent_lines()), 5, "the echo loop")
            support.write_panel(paths, "Notch")
            offer = "[TPM] Notch is trying to purchase Hyperion for 900M (target 1.2B)"
            self.assertEqual(first.upkeep_step(now=0.0), [])                             # the account is seen; its first round comes later
            first.flow.feed(offer)
            self.assertEqual(first.upkeep_step(now=1000.0), [])                          # the round is due, but a flip came a moment ago
            first.flow.feed(offer)
            self.assertEqual(first.upkeep_step(now=1060.0), [])                          # and another: still waiting
            # flips come all the time: after two minutes of waiting the step is taken all the same
            first.flow.feed(offer)
            self.assertEqual(len(first.upkeep_step(now=1121.0)), 1)
            # a flip came, and then none for a while: the next step is asked as usual
            first.flow.feed(offer)
            self.assertEqual(first.upkeep_step(now=2000.0), [])
            first.flow.offered_at -= sup.upkeep_quiet + 1
            self.assertEqual(len(first.upkeep_step(now=2031.0)), 1)
            self.assertIsNone(first._upkeep_waiting)

    async def test_switched_off_paused_or_selling_out_nothing_is_asked(self):
        self.assertIs(settings_mod.Settings()["upkeep"], True)
        paths = support.configure(self.home, settings={"screenshot_every": "off", "network_checks": False, "upkeep": False})
        async with RunningSupervisor(paths, upkeep_tick=0.05, worth_every=3600.0) as running:
            sup = running.sup
            await running.state(sup_mod.ONLINE)
            await wait_for(lambda: any("ready for input" in line for line in sup.recent_lines()), 5, "the echo loop")
            support.write_panel(paths, "Notch")
            await asyncio.sleep(1.0)
            self.assertEqual(self.typed(sup), [])                                       # the setting is off
            self.assertEqual(sup.primary.upkeep_step(), [])
            sup.settings.values["upkeep"] = True
            # selling out does all of it itself: the upkeep keeps out of its way
            sup.liquidation.start({"main": {"inventory": False}}, None, 0)
            await asyncio.sleep(1.0)
            self.assertEqual([line for line in self.typed(sup) if line not in ("/nt hold on",)], [])
            sup.liquidation.end()
            sup.liquidation.release = []
            await wait_for(lambda: "/nt collect" in self.typed(sup), 10, "the upkeep once selling out is over")
            # a bot that is paused is not asked for anything
            sup.request_pause(None)
            await running.state(sup_mod.PAUSED)
            self.assertEqual(sup.primary.upkeep_step(), [])


class TroubleRunningTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.home = support.make_home("upkeep")
        support.install_fake_tpm(self.home)
        support.write_scenario(self.home, "try:Notch; in:Notch; echo")
        self.patches = [unittest.mock.patch.object(upkeep, key, value) for key, value in dict(QUICK, EVERY=1.5, STALE=600.0).items()]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()
        support.cleanup(self.home)

    async def test_bids_that_cannot_be_claimed_are_told_until_it_works_again(self):
        paths = support.configure(self.home, settings={"screenshot_every": "off", "network_checks": False})
        (self.home / "fake-fail.txt").write_text("bids\n")              # the bids menu is not what the bot expects
        async with RunningSupervisor(paths, upkeep_tick=0.05, worth_every=3600.0) as running:
            sup = running.sup
            await running.state(sup_mod.ONLINE)
            await wait_for(lambda: any("ready for input" in line for line in sup.recent_lines()), 5, "the echo loop")
            support.write_panel(paths, "Notch")
            await wait_for(lambda: sup.primary.upkeep_troubles(), 15, "the bids to fail twice")
            told = sup.primary.upkeep_troubles()
            self.assertEqual([(entry["account"], entry["step"]) for entry in told], [("Notch", "bids")])
            self.assertGreaterEqual(told[0]["times"], 2)
            self.assertIn('"Some Menu" opened instead', told[0]["text"])
            # collecting and relisting went on meanwhile, and are not among the trouble
            self.assertEqual(sorted(item["status"] for item in on_disk(paths)["auctions"]["items"]), ["active", "active"])
            # with the upkeep switched off nothing is told
            sup.settings.values["upkeep"] = False
            self.assertEqual(sup.primary.upkeep_troubles(), [])
            sup.settings.values["upkeep"] = True
            # the menu is as expected again: the next round claims, and the trouble is over
            (self.home / "fake-fail.txt").unlink()
            await wait_for(lambda: not sup.primary.upkeep_troubles(), 15, "the bids to work again")


class RegularApiTests(WebBase):
    scenario = "try:Notch; in:Notch; echo"
    extra_settings = {"screenshot_every": "off", "network_checks": False, "upkeep": False}

    def before_start(self):
        self.other = support.add_account(self.paths, "Steve", "try:Steve; in:Steve; echo")

    async def test_the_switch_for_one_account_and_for_all(self):
        self.assertEqual((await self.call("POST", "/api/items", {"action": "regular", "instance": "main", "on": True}))[0], 401)
        await self.login()
        first, second = list(self.sup.instances.values())
        await wait_for(lambda: first.state == sup_mod.ONLINE and second.state == sup_mod.ONLINE, 10, "both online")
        support.write_panel(first.paths, "Notch")
        support.write_panel(second.paths, "Steve")
        view = (await self.call("GET", "/api/items?instance=all"))[1]
        self.assertEqual([(account["name"], account["regular_sell"]) for account in view["accounts"]], [("Notch", False), ("Steve", False)])
        status, data, _ = await self.call("POST", "/api/items", {"action": "regular", "instance": "steve", "on": True})
        self.assertEqual((status, data), (200, {"ok": True, "on": True, "instances": ["steve"]}))
        self.assertEqual((first.regular_sell, second.regular_sell), (False, True))
        self.assertTrue((await self.call("GET", "/api/items?instance=steve"))[1]["accounts"][0]["regular_sell"])
        status, data, _ = await self.call("POST", "/api/items", {"action": "regular", "instance": "all", "on": True})
        self.assertEqual((status, data["instances"]), (200, ["main", "steve"]))
        self.assertEqual((first.regular_sell, second.regular_sell), (True, True))
        status, data, _ = await self.call("POST", "/api/items", {"action": "regular", "instance": "all", "on": False})
        self.assertEqual((first.regular_sell, second.regular_sell), (False, False))
        for body in ({"action": "regular", "instance": "main"}, {"action": "regular", "instance": "main", "on": "yes"}, {"action": "regular", "instance": "main", "on": 1}):
            self.assertEqual((await self.call("POST", "/api/items", body))[0], 400, body)
        self.assertEqual((await self.call("POST", "/api/items", {"action": "regular", "instance": "herobrine", "on": True}))[0], 404)
        # the setting that switches the whole upkeep is among the settings
        fields = {field["key"]: field for field in (await self.call("GET", "/api/settings"))[1]["fields"]}
        self.assertEqual((fields["upkeep"]["kind"], fields["upkeep"]["value"]), ("bool", False))


if __name__ == "__main__":
    unittest.main()

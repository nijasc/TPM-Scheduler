"""Selling out: the plan, what it will raise, the next step of each account, and when it is over."""

import asyncio
import json
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402
from support import wait_for  # noqa: E402

from nijasc_tpm import liquidate, messages, panel, supervisor as sup_mod  # noqa: E402
from nijasc_tpm.paths import Paths  # noqa: E402
from test_web import WebBase  # noqa: E402

NOW = 1_800_000_000
PURSE = 87_322_384
AUCTIONS = 1_250_000 + 900_000 + 2_000_000          # running, sold, expired (support.panel_data)


def bid(slot, name, value, status="active", ends=NOW + 3600, price=1000):
    return {"slot": slot, "kind": "stick", "name": name, "color": "f", "count": 1, "tag": "STICK", "icon": "STICK", "uuid": "",
            "status": status, "price": price, "ends": ends, "mine": True, "value": value, "priced": value is not None}


class AccountBase(unittest.TestCase):
    def setUp(self):
        self.home = support.make_home("liquidate")
        self.paths = Paths(self.home)
        self.paths.ensure()

    def tearDown(self):
        support.cleanup(self.home)

    def account(self, **changes):
        changes.setdefault("hold", True)
        support.write_panel(self.paths, "Notch", at=NOW, **changes)
        return panel.read(self.paths.saved_data, "Notch", NOW)

    def empty(self, **changes):
        """An account with nothing left on the auction house, in the inventory or bid on."""
        base = support.panel_data("Notch")
        keep = [item for item in base["inventory"]["items"] if item["tag"] == "SKYBLOCK_MENU"]
        changes.setdefault("auctions", {"at": NOW, "items": []})
        changes.setdefault("inventory", {"at": NOW, "items": keep})
        changes.setdefault("bids", {"at": NOW, "items": []})
        return self.account(**changes)


class HoldingsTests(AccountBase):
    def test_what_selling_out_would_raise(self):
        have = liquidate.holdings(self.account(), inventory=True)
        self.assertEqual((have["purse"], have["auctions"], have["listed_count"], have["sold_count"], have["expired_count"]), (PURSE, AUCTIONS, 1, 1, 1))
        # of the inventory: the Hyperion has a price; the axe is still being priced; the stack and the menu stay
        self.assertEqual((have["inventory"], have["inventory_count"], have["unpriced"]), (880_000_000, 1, 1))
        self.assertEqual(have["coming"], AUCTIONS + 880_000_000)
        self.assertEqual(have["end"], PURSE + AUCTIONS + 880_000_000)
        self.assertEqual(have["left"], 3 + 2)
        # without the inventory it is the auctions alone
        kept = liquidate.holdings(self.account(), inventory=False)
        self.assertEqual((kept["coming"], kept["end"], kept["left"]), (AUCTIONS, PURSE + AUCTIONS, 3))
        self.assertEqual(kept["inventory"], 880_000_000)                # still said, so that the page can show what the switch adds

    def test_what_the_account_bid_on_counts_at_what_it_would_sell_for(self):
        bids = {"at": NOW, "items": [bid(10, "Hyperion", 900_000), bid(11, "Stick", None, price=868)]}
        have = liquidate.holdings(self.account(bids=bids), inventory=False)
        self.assertEqual((have["bids"], have["bids_count"], have["bids_known"]), (900_000 + 868, 2, True))
        self.assertEqual(have["coming"], AUCTIONS + 900_868)
        self.assertEqual(have["left"], 3 + 2)
        self.assertIs(liquidate.holdings(self.account(), inventory=False)["bids_known"], False)

    def test_an_account_that_knows_nothing_yet(self):
        have = liquidate.holdings(self.account(purse=None, auctions=None, inventory=None), inventory=True)
        self.assertEqual((have["purse"], have["coming"], have["end"], have["left"], have["auctions_known"]), (None, 0, 0, 0, False))


class StepTests(AccountBase):
    def step(self, account, inventory=True, last=None, now=1000.0):
        return liquidate.next_step(account, inventory, last or {}, now, NOW)

    def test_first_the_bot_stops_buying_and_nothing_else_before(self):
        buying = self.account(hold=False)
        self.assertEqual(self.step(buying), "hold")
        self.assertIsNone(self.step(buying, last={"hold": 990.0}))                   # asked a moment ago: wait for TPM to say so
        self.assertEqual(self.step(buying, last={"hold": 970.0}), "hold")            # it did not: again

    def test_the_order_of_the_steps(self):
        full = self.account()
        self.assertEqual(self.step(full), "collect")                                 # coins that are lying there first
        self.assertEqual(self.step(full, last={"collect": 950.0}), "relist")         # asked for a moment ago: the next thing
        self.assertEqual(self.step(full, last={"collect": 950.0, "relist": 950.0}), "bids")           # never looked at
        looked = self.account(bids={"at": NOW, "items": []})
        last = {"collect": 950.0, "relist": 950.0}
        self.assertEqual(self.step(looked, last=last), "sell")
        self.assertEqual(self.step(looked, inventory=False, last=last), "refresh")   # its inventory is not to be sold
        self.assertEqual(self.step(looked, last=dict(last, sell=900.0)), "refresh")
        self.assertIsNone(self.step(looked, last=dict(last, sell=900.0, refresh=900.0)))
        self.assertEqual(self.step(full, last={"collect": 800.0}), "collect")        # still not collected after a while: again
        # one step at a time: after any of them the account is left alone for a moment
        self.assertIsNone(self.step(full, last={"any": 980.0}))
        self.assertEqual(self.step(full, last={"any": 960.0}), "collect")
        # an account that is not there is not asked for anything
        support.write_panel(self.paths, "Notch", at=NOW - 600, hold=True)
        self.assertIsNone(self.step(panel.read(self.paths.saved_data, "Notch", NOW)))

    def test_the_inventory_is_listed_when_something_has_a_price_and_a_slot_is_free(self):
        last = {"collect": 950.0, "relist": 950.0, "bids": 950.0, "refresh": 950.0}
        self.assertEqual(self.step(self.account(bids={"at": NOW, "items": []}), last=last), "sell")
        full = self.account(bids={"at": NOW, "items": []}, slots={"used": 14, "max": 14, "relist": True})
        self.assertIsNone(self.step(full, last=last))                               # every auction slot is taken
        data = support.panel_data("Notch")
        unpriced = [dict(item, value=None, priced=False) for item in data["inventory"]["items"]]
        waiting = self.account(bids={"at": NOW, "items": []}, inventory={"at": NOW, "items": unpriced})
        self.assertIsNone(self.step(waiting, last=last))                            # nothing has a price yet

    def test_bids_are_looked_at_when_one_has_ended_and_now_and_then_while_they_run(self):
        last = {"collect": 950.0, "relist": 950.0, "sell": 950.0, "refresh": 950.0}
        running = self.account(bids={"at": NOW, "items": [bid(10, "Stick", 5)]})
        self.assertIsNone(self.step(running, last=dict(last, bids=800.0)))           # looked at three minutes ago, still running
        self.assertEqual(self.step(running, last=dict(last, bids=300.0)), "bids")    # ten minutes: look again
        ended = self.account(bids={"at": NOW, "items": [bid(10, "Stick", 5, status="ended")]})
        self.assertEqual(self.step(ended, last=dict(last, bids=800.0)), "bids")      # there is something to claim
        past = self.account(bids={"at": NOW, "items": [bid(10, "Stick", 5, ends=NOW - 5)]})
        self.assertEqual(self.step(past, last=dict(last, bids=800.0)), "bids")       # its time is up
        self.assertIsNone(self.step(ended, last=dict(last, bids=950.0)))             # asked a moment ago
        # a menu that cannot be read: after three looks that wrote nothing down the bids are left alone
        never = self.account()
        self.assertEqual(self.step(never, last=dict(last, bids=300.0, **{"bids asked": 2})), "bids")
        self.assertIsNone(self.step(never, last=dict(last, bids=300.0, **{"bids asked": 3})))

    def test_sold_out(self):
        self.assertTrue(liquidate.sold_out(self.empty(), True))
        self.assertFalse(liquidate.sold_out(self.account(), True))                   # auctions and inventory left
        self.assertFalse(liquidate.sold_out(self.empty(hold=False), True))           # it may be buying again
        self.assertFalse(liquidate.sold_out(self.empty(bids=None), True))            # nobody looked at its bids
        self.assertTrue(liquidate.sold_out(self.empty(bids=None), True, bids_unreadable=True))     # ... and nobody can
        self.assertFalse(liquidate.sold_out(self.empty(auctions=None), True))        # ... or at its auctions
        self.assertFalse(liquidate.sold_out(self.empty(bids={"at": NOW, "items": [bid(10, "Stick", 5)]}), True))
        # what lies in the inventory only counts where it is to be sold; what Coflnet has no price for never does
        data = support.panel_data("Notch")
        self.assertFalse(liquidate.sold_out(self.empty(inventory=data["inventory"]), True))
        self.assertTrue(liquidate.sold_out(self.empty(inventory=data["inventory"]), False))
        priceless = [dict(item, value=None, priced=True) for item in data["inventory"]["items"]]
        self.assertTrue(liquidate.sold_out(self.empty(inventory={"at": NOW, "items": priceless}), True))


class PlanTests(AccountBase):
    def test_what_a_page_may_ask_for(self):
        known = ["main", "steve"]
        self.assertEqual(liquidate.Plan.checked({"main": {"inventory": True}}, None, known), ({"main": {"inventory": True}}, None))
        self.assertEqual(liquidate.Plan.checked({"main": {"inventory": False}, "steve": {"inventory": True}}, 5e8, known)[1], 500_000_000)
        for accounts, target in (({}, None), (None, None), ([], None), ({"herobrine": {"inventory": True}}, None), ({"main": {}}, None),
                                 ({"main": {"inventory": "yes"}}, None), ({"main": True}, None), ({"main": {"inventory": True}}, 0),
                                 ({"main": {"inventory": True}}, -5), ({"main": {"inventory": True}}, "500m"), ({"main": {"inventory": True}}, True),
                                 ({"main": {"inventory": True}}, float("nan")), ({"main": {"inventory": True}}, 10 ** 14)):
            with self.assertRaises(liquidate.NotAPlan, msg=(accounts, target)):
                liquidate.Plan.checked(accounts, target, known)

    def test_a_plan_from_its_start_to_its_end_and_across_a_restart(self):
        path = self.home / "liquidation.json"
        plan = liquidate.Plan(path)
        self.assertEqual((plan.state, plan.active, plan.accounts), ("idle", False, {}))
        plan.start({"main": {"inventory": True}, "steve": {"inventory": False}}, 500_000_000, 100, NOW)
        self.assertEqual((plan.state, plan.target, plan.purse_at_start, plan.started), ("running", 500_000_000, 100, NOW))
        self.assertIn("500,000,000", plan.events[-1]["text"])
        plan.asked("Notch", "sell", 50.0)
        self.assertEqual(plan.last["Notch"], {"sell": 50.0, "any": 50.0})
        plan.asked("Notch", "hold", 60.0)                                   # the hold is not a step that needs a pause after it
        self.assertEqual(plan.last["Notch"]["any"], 50.0)
        # the scheduler restarts: the plan is still there (when which step was asked for is not; they are asked again)
        again = liquidate.Plan(path)
        self.assertEqual((again.state, again.accounts, again.target, again.purse_at_start, again.last),
                         ("running", {"main": {"inventory": True}, "steve": {"inventory": False}}, 500_000_000, 100, {}))
        again.finish("target", NOW + 60)
        self.assertEqual((liquidate.Plan(path).state, liquidate.Plan(path).reason), ("done", "target"))
        # changed while it is done: it runs again, and who no longer takes part buys again
        again.change({"main": {"inventory": False}}, None)
        self.assertEqual((again.state, again.release, again.target), ("running", ["steve"], None))
        again.end()
        self.assertEqual((again.state, again.accounts, sorted(again.release)), ("idle", {}, ["main", "steve"]))
        self.assertEqual(sorted(liquidate.Plan(path).release), ["main", "steve"])      # the holds are still to be lifted
        again.forget("steve")
        self.assertEqual(liquidate.Plan(path).release, ["main"])
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_a_file_that_was_tampered_with(self):
        path = self.home / "liquidation.json"
        for content in ("", "{", "[]", json.dumps({"active": True}), json.dumps({"active": "yes", "accounts": {"main": {"inventory": True}}})):
            path.write_text(content)
            self.assertEqual(liquidate.Plan(path).state, "idle", content)
        path.write_text(json.dumps({"active": True, "accounts": {"main": {"inventory": 1}, 5: {}, "x": "y"}, "target": "many", "started": "now",
                                    "finished": NOW, "reason": "because", "purse_at_start": -5, "release": ["a", 5, None], "events": [{"t": "x"}, "junk",
                                    {"t": NOW, "text": "x" * 500, "account": "n" * 99}]}))
        plan = liquidate.Plan(path)
        self.assertEqual((plan.state, plan.accounts, plan.target, plan.started, plan.finished, plan.reason, plan.purse_at_start, plan.release),
                         ("running", {"main": {"inventory": False}, "5": {"inventory": False}}, None, None, None, "", None, ["a"]))
        self.assertEqual([(len(event["text"]), len(event["account"])) for event in plan.events], [(200, 16)])

    def test_when_it_is_over(self):
        plan = liquidate.Plan(None)
        plan.start({"main": {"inventory": True}}, None, PURSE, NOW)
        self.assertEqual(liquidate.over(plan, [(self.account(), True)]), "")
        self.assertEqual(liquidate.over(plan, [(self.empty(), True)]), "sold")
        self.assertEqual(liquidate.over(plan, [(self.empty(), True), (self.account(), True)]), "")     # one of them is not done
        # bids that could never be read do not keep it from ending, once it tried three times
        unread = self.empty(bids=None)
        self.assertEqual(liquidate.over(plan, [(unread, True)]), "")
        for moment in (1.0, 200.0, 400.0):
            plan.asked("Notch", "bids", moment)
        self.assertEqual(plan.last["Notch"]["bids asked"], 3)
        self.assertEqual(liquidate.over(plan, [(unread, True)]), "sold")
        plan.last = {}
        self.assertEqual(liquidate.over(plan, []), "")
        # a wanted amount ends it as soon as the purses hold it, whatever is left
        plan.target = PURSE * 2
        self.assertEqual(liquidate.over(plan, [(self.account(), True)]), "")
        self.assertEqual(liquidate.over(plan, [(self.account(), True), (self.account(), False)]), "target")
        plan.target = PURSE + 1
        self.assertEqual(liquidate.over(plan, [(self.account(), True)]), "")
        self.assertEqual(liquidate.over(plan, [(self.account(purse=None), True)]), "")                  # a purse nobody read is not "enough"
        self.assertEqual(liquidate.over(plan, [(self.empty(), True)]), "sold")

    def test_the_message_when_it_is_done(self):
        ctx = messages.Context(host="tpm-server", igns=["Notch"])
        for reason, words in (("target", "hold what was wanted"), ("sold", "Everything is sold")):
            text = json.dumps(messages.liquidation_finished(ctx, reason, 500_000_000, 100_000_000).embed)
            self.assertIn(words, text)
            self.assertIn("500,000,000 coins", text)
            self.assertIn("400,000,000 more", text)
            self.assertIn("Flip again", text)
        self.assertNotIn("more than", json.dumps(messages.liquidation_finished(ctx, "sold", 5, None).embed))


def on_disk(paths, name="Notch"):
    return json.loads((paths.saved_data / ("panel-%s.json" % name)).read_text())


def rewrite(paths, change, name="Notch"):
    """Something happens in the game: the file TPM writes says so."""
    data = on_disk(paths, name)
    change(data)
    data["at"] = int(time.time())
    (paths.saved_data / ("panel-%s.json" % name)).write_text(json.dumps(data))


def everything_sells(data):
    """Buyers take every running auction: the coins are waiting to be collected."""
    for item in data["auctions"]["items"]:
        if item["status"] == "active":
            item["status"] = "sold"


def coflnet_has_no_price(data):
    """What was still being priced turns out to have no price: it cannot be listed."""
    for item in data["inventory"]["items"]:
        if item.get("value") is None:
            item["priced"] = True


QUICK = {"hold": 0.2, "release": 0.2, "collect": 0.3, "relist": 0.3, "bids": 0.3, "sell": 0.3, "refresh": 0.4}


class RunningTests(WebBase):
    """A whole liquidation against a stand-in for TPM that does what Panel.js does."""
    scenario = "try:Notch; in:Notch; echo"
    extra_settings = {"screenshot_every": "off", "network_checks": False}
    tunables = {"liquidate_every": 0.05, "worth_every": 3600.0}

    async def asyncSetUp(self):
        self._quick = [unittest.mock.patch.dict(liquidate.AGAIN, QUICK), unittest.mock.patch.object(liquidate, "BETWEEN", 0.05)]
        for patch in self._quick:
            patch.start()
        await super().asyncSetUp()

    async def asyncTearDown(self):
        await super().asyncTearDown()
        for patch in self._quick:
            patch.stop()

    async def ready(self):
        await self.login()
        await self.running.state(sup_mod.ONLINE)
        await wait_for(lambda: any("ready for input" in line for line in self.sup.recent_lines()), 5, "the echo loop")
        support.write_panel(self.paths, "Notch")
        self.sup.primary._panel_cache = None

    def typed(self):
        return [line.split("got: ", 1)[1] for line in self.sup.recent_lines() if "got: /nt" in line]

    async def test_everything_is_sold_and_the_bot_stays_on_hold_until_it_is_ended(self):
        self.assertEqual((await self.call("GET", "/api/liquidation"))[0], 401)
        self.assertEqual((await self.call("POST", "/api/liquidation", {"action": "start"}))[0], 401)
        await self.ready()
        status, view, _ = await self.call("GET", "/api/liquidation")
        self.assertEqual((status, view["state"], view["target"], view["events"]), (200, "idle", None, []))
        row = view["accounts"][0]
        self.assertEqual((row["id"], row["label"], row["head"], row["online"], row["hold"], row["part"], row["inventory"]),
                         ("main", "Notch", "Notch", True, False, False, True))
        self.assertEqual((row["purse"], row["auctions"], row["auctions_count"], row["inventory_value"], row["inventory_count"], row["unpriced"]),
                         (PURSE, AUCTIONS, 3, 880_000_000, 1, 1))
        self.assertEqual((row["bids_known"], row["coming"], row["end"], row["left"]), (False, AUCTIONS + 880_000_000, PURSE + AUCTIONS + 880_000_000, 5))
        self.assertEqual([item["name"] for item in row["items"]][:2], ["Hyperion", "Enchanted Paper"])           # the inventory, to look at
        self.assertEqual(view["totals"], {"purse": PURSE, "coming": AUCTIONS + 880_000_000, "end": PURSE + AUCTIONS + 880_000_000, "left": 5})

        status, view, _ = await self.call("POST", "/api/liquidation", {"action": "start", "accounts": {"main": {"inventory": True}}, "target": None})
        self.assertEqual((status, view["ok"], view["state"], view["purse_at_start"]), (200, True, "running", PURSE))
        self.assertEqual((await self.call("GET", "/api/state"))[1]["liquidation"], {"state": "running", "reason": ""})
        # first the bot stops buying; then it collects, relists, looks at its bids and lists its inventory
        await wait_for(lambda: on_disk(self.paths).get("hold") is True, 5, "the hold")
        self.assertEqual(self.typed()[0], "/nt hold on")
        await wait_for(lambda: {"/nt collect", "/nt relist", "/nt bids", "/nt sell all"} <= set(self.typed()), 10, "its steps")
        order = self.typed()
        self.assertLess(order.index("/nt collect"), order.index("/nt relist"))
        self.assertLess(order.index("/nt relist"), order.index("/nt sell all"))
        data = on_disk(self.paths)
        self.assertEqual(data["purse"], PURSE + 900_000)                                    # what had sold is in the purse
        self.assertEqual(sorted((item["name"], item["status"]) for item in data["auctions"]["items"]),
                         [("Hyperion", "active"), ("Hyperion", "active"), ("Terminator", "active")])
        self.assertTrue((await self.call("GET", "/api/state"))[1]["instances"][0]["hold"])
        self.assertEqual((await self.call("GET", "/api/liquidation"))[1]["state"], "running")   # auctions are running: not over
        # buyers take all of it, and what could not be priced has no price: nothing is left
        rewrite(self.paths, everything_sells)
        rewrite(self.paths, coflnet_has_no_price)
        await wait_for(lambda: self.sup.liquidation.state == "done", 10, "the end")
        status, view, _ = await self.call("GET", "/api/liquidation")
        raised = PURSE + 900_000 + 1_250_000 + 2_000_000 + 880_000_000
        self.assertEqual((view["state"], view["reason"], view["totals"]["purse"], view["totals"]["left"], view["totals"]["coming"]), ("done", "sold", raised, 0, 0))
        self.assertTrue(any("everything is sold" in event["text"] for event in view["events"]))
        self.assertIn("Notch", [event["account"] for event in view["events"]])
        # it stays on hold, also across a restart of the scheduler's own view of it, until the owner ends it
        self.assertTrue(on_disk(self.paths)["hold"])
        self.assertEqual(sup_mod.Supervisor(self.paths).liquidation.state, "done")
        before = len(self.typed())
        status, view, _ = await self.call("POST", "/api/liquidation", {"action": "end"})
        self.assertEqual((status, view["state"]), (200, "idle"))
        await wait_for(lambda: on_disk(self.paths).get("hold") is False, 5, "the hold to be lifted")
        self.assertIn("/nt hold off", self.typed()[before:])
        await wait_for(lambda: not self.sup.liquidation.release, 5, "nothing left to lift")
        self.assertEqual((await self.call("GET", "/api/state"))[1]["liquidation"]["state"], "idle")

    async def test_a_wanted_amount_ends_it_early_and_what_is_listed_stays_listed(self):
        await self.ready()
        status, view, _ = await self.call("POST", "/api/liquidation",
                                          {"action": "start", "accounts": {"main": {"inventory": False}}, "target": PURSE + 500_000})
        self.assertEqual((status, view["target"]), (200, PURSE + 500_000))
        await wait_for(lambda: self.sup.liquidation.state == "done", 10, "the amount to be reached")      # collecting the 900K did it
        view = (await self.call("GET", "/api/liquidation"))[1]
        self.assertEqual((view["reason"], view["totals"]["purse"]), ("target", PURSE + 900_000))
        self.assertNotIn("/nt sell all", self.typed())                                      # the inventory was not to be sold
        self.assertTrue(any(item["tag"] == "HYPERION" for item in on_disk(self.paths)["inventory"]["items"]))
        self.assertGreater(view["totals"]["left"], 0)                                       # auctions still run
        self.assertTrue(on_disk(self.paths)["hold"])
        # the plan is changed while it is done: it runs again
        status, view, _ = await self.call("POST", "/api/liquidation", {"action": "start", "accounts": {"main": {"inventory": True}}, "target": None})
        self.assertEqual((status, view["state"], view["accounts"][0]["inventory"]), (200, "running", True))
        await wait_for(lambda: "/nt sell all" in self.typed(), 10, "the inventory to be listed after all")

    async def test_a_hold_that_is_left_over_can_be_lifted_by_itself(self):
        await self.ready()
        rewrite(self.paths, lambda data: data.update(hold=True))        # on hold, and no plan says why
        self.sup.primary._panel_cache = None
        self.assertTrue((await self.call("GET", "/api/state"))[1]["instances"][0]["hold"])
        self.assertEqual(self.sup.liquidation.state, "idle")
        status, view, _ = await self.call("POST", "/api/liquidation", {"action": "release", "instance": "main"})
        self.assertEqual((status, view["state"], view["releasing"]), (200, "idle", 1))
        await wait_for(lambda: on_disk(self.paths).get("hold") is False, 5, "the hold to be lifted")
        self.assertEqual(self.typed(), ["/nt hold off"])
        await wait_for(lambda: not self.sup.liquidation.release, 5, "nothing left to lift")
        self.assertEqual((await self.call("POST", "/api/liquidation", {"action": "release", "instance": "herobrine"}))[0], 404)
        # an account that is selling out is not let go this way: that is what "Flip again" is for
        await self.call("POST", "/api/liquidation", {"action": "start", "accounts": {"main": {"inventory": False}}})
        status, data, _ = await self.call("POST", "/api/liquidation", {"action": "release", "instance": "main"})
        self.assertEqual(status, 409)
        self.assertIn("Flip again", data["error"])
        self.assertEqual(self.sup.liquidation.state, "running")

    async def test_what_cannot_be_started(self):
        await self.ready()
        for body in ({"action": "start"}, {"action": "start", "accounts": {}}, {"action": "start", "accounts": {"herobrine": {"inventory": True}}},
                     {"action": "start", "accounts": {"main": {"inventory": "yes"}}}, {"action": "start", "accounts": {"main": {"inventory": True}}, "target": "all"},
                     {"action": "start", "accounts": {"main": {"inventory": True}}, "target": -1}, {"action": "sell"}, {}):
            status, data, _ = await self.call("POST", "/api/liquidation", body)
            self.assertEqual(status, 400, body)
        self.assertEqual(self.sup.liquidation.state, "idle")
        self.assertEqual(self.typed(), [])
        self.assertEqual((await self.call("POST", "/api/liquidation", {"action": "end"}))[0], 200)       # nothing to end is no error
        self.assertEqual((await self.call("POST", "/api/liquidation", {"action": "start", "accounts": {"main": {"inventory": True}}},
                                          headers={"Origin": "https://evil.example"}))[0], 403)

    async def test_a_bot_that_is_away_is_waited_for(self):
        await self.ready()
        self.sup.request_pause(None)
        await self.running.state(sup_mod.PAUSED)
        status, view, _ = await self.call("POST", "/api/liquidation", {"action": "start", "accounts": {"main": {"inventory": True}}})
        self.assertEqual((status, view["state"], view["accounts"][0]["online"]), (200, "running", False))
        await asyncio.sleep(0.5)
        self.assertEqual(self.typed(), [])
        self.assertEqual(self.sup.liquidation.state, "running")


class SeveralTests(WebBase):
    scenario = "try:Notch; in:Notch; echo"
    extra_settings = {"screenshot_every": "off", "network_checks": False}
    tunables = {"liquidate_every": 0.05, "worth_every": 3600.0}

    def before_start(self):
        self.other = support.add_account(self.paths, "Steve", "try:Steve; in:Steve; echo")

    async def test_only_the_accounts_that_take_part_stop_buying_and_the_amount_is_all_purses_together(self):
        with unittest.mock.patch.dict(liquidate.AGAIN, QUICK), unittest.mock.patch.object(liquidate, "BETWEEN", 0.05):
            await self.login()
            first, second = list(self.sup.instances.values())
            await wait_for(lambda: first.state == sup_mod.ONLINE and second.state == sup_mod.ONLINE, 10, "both online")
            await wait_for(lambda: all(any("ready for input" in line for line in instance.recent_lines()) for instance in (first, second)), 5, "the echo loops")
            support.write_panel(first.paths, "Notch")
            support.write_panel(second.paths, "Steve")
            view = (await self.call("GET", "/api/liquidation"))[1]
            self.assertEqual([(row["id"], row["label"]) for row in view["accounts"]], [("main", "Notch"), ("steve", "Steve")])
            self.assertEqual(view["totals"]["purse"], 2 * PURSE)
            # only Steve sells out
            status, view, _ = await self.call("POST", "/api/liquidation", {"action": "start", "accounts": {"steve": {"inventory": False}}, "target": None})
            self.assertEqual([row["part"] for row in view["accounts"]], [False, True])
            self.assertEqual(view["totals"]["purse"], PURSE)                             # of those that take part
            await wait_for(lambda: on_disk(second.paths, "Steve").get("hold") is True, 5, "Steve's hold")
            self.assertFalse(on_disk(first.paths, "Notch").get("hold"))
            self.assertFalse(any("/nt" in line for line in first.recent_lines()))
            # now both, until they hold a little more than they do: collecting what sold does it
            status, view, _ = await self.call("POST", "/api/liquidation",
                                              {"action": "start", "accounts": {"main": {"inventory": False}, "steve": {"inventory": False}}, "target": 2 * PURSE + 1_000_000})
            await wait_for(lambda: self.sup.liquidation.state == "done", 10, "the amount")
            self.assertEqual(self.sup.liquidation.reason, "target")
            self.assertTrue(on_disk(first.paths, "Notch")["hold"])
            # an account that is removed is forgotten by the plan
            status, _, _ = await self.call("POST", "/api/accounts", {"action": "remove", "instance": "steve"})
            self.assertEqual(status, 200)
            self.assertEqual(list(self.sup.liquidation.accounts), ["main"])
            await self.call("POST", "/api/liquidation", {"action": "end"})
            await wait_for(lambda: on_disk(first.paths, "Notch").get("hold") is False, 5, "Notch buys again")


if __name__ == "__main__":
    unittest.main()

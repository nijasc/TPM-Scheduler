"""Settings > Danger zone: forgetting what was collected, one kind at a time or all of it."""

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402
from support import wait_for  # noqa: E402

from nijasc_tpm import supervisor as sup_mod  # noqa: E402
from nijasc_tpm.instance import DATA_KINDS  # noqa: E402
from test_web import PASSWORD, WebBase  # noqa: E402

BOUGHT = "[TPM] Auction bought in 61ms"


def collect(instance, paths, name):
    """Give an account something of everything that can be reset."""
    now = time.time()
    instance.flips.feed("You purchased Hyperion for 1,000,000 coins!", [name])
    instance.flips.save(force=True)
    instance.worth.add({"purse": 100, "listed": 5, "sold": 0, "expired": 0}, now - 3600)
    instance.clock.spans.append([now - 3600, now - 1800])
    instance.clock.save()
    instance.net.buckets.append({"t": int(now) - 600, "hypixel": 40})
    instance.net.recent.append({"t": int(now) - 5, "hypixel": 40})
    instance.net.save()
    support.write_screen(paths, name, at=now - 5)
    instance.shots.add(instance.screen_now(), auto=True)


def holds(instance):
    """Which kinds of data the account has anything of."""
    now = time.time()
    return {
        "stats": instance.flips.total["bought"] > 0 or bool(instance.flips.recent),
        "worth": bool(instance.worth.samples) or instance.clock.seconds(0, now - 60) > 0,
        "network": bool(instance.net.buckets) or bool(instance.net.recent),
        "screens": bool(instance.shots.list()),
    }


EVERYTHING = {kind: True for kind in DATA_KINDS}
NOTHING = {kind: False for kind in DATA_KINDS}


class ResetTests(WebBase):
    scenario = "try:Notch; in:Notch; logmc:[TPM] Flipping Notch on; echo"
    extra_settings = {"screenshot_every": "off", "network_checks": False}
    tunables = {"worth_every": 3600.0}

    async def ready(self):
        await self.login()
        await self.running.state(sup_mod.ONLINE)
        await wait_for(lambda: self.sup.primary.clock.flipping, 5, "flipping")
        collect(self.sup.primary, self.paths, "Notch")
        self.assertEqual(holds(self.sup.primary), EVERYTHING)

    async def test_one_kind_at_a_time(self):
        self.assertEqual((await self.call("POST", "/api/reset", {"what": "stats"}))[0], 401)
        await self.ready()
        instance = self.sup.primary
        left = dict(EVERYTHING)
        for kind in DATA_KINDS:
            status, data, _ = await self.call("POST", "/api/reset", {"what": kind})
            self.assertEqual((status, data), (200, {"ok": True, "reset": [kind], "instances": ["main"]}))
            left[kind] = False
            self.assertEqual(holds(instance), left, kind)             # that kind and nothing else
        # it is gone from the disk too, not only from memory
        again = sup_mod.Supervisor(self.paths).primary
        self.assertEqual((again.flips.total["bought"], again.worth.samples, again.clock.spans, again.shots.list(), list(again.net.buckets)),
                         (0, [], [], [], []))
        # the bot was not disturbed, and what is counted from now on counts
        self.assertEqual(instance.state, sup_mod.ONLINE)
        self.assertTrue(instance.clock.flipping)                      # the clock runs on, from the reset
        self.assertLess(instance.clock.seconds(0, time.time()), 30)
        instance.flips.feed("You purchased Hyperion for 1,000,000 coins!", ["Notch"])
        self.assertEqual(instance.flips.total["bought"], 1)
        self.assertTrue(instance.worth.add({"purse": 7, "listed": 0, "sold": 0, "expired": 0}))    # the new starting point
        self.assertEqual([sample["total"] for sample in instance.worth.samples], [7])
        # what is not data stays
        self.assertTrue(self.paths.settings.exists())
        self.assertTrue(self.paths.tpm_config.exists())

    async def test_everything_needs_the_password_again(self):
        await self.ready()
        instance = self.sup.primary
        for body, status in (({"what": "all"}, 400), ({"what": "all", "password": ""}, 400), ({"what": "all", "password": 5}, 400),
                             ({"what": "all", "password": "wrong-password"}, 403), ({"what": "all", "password": "x" * 500}, 400)):
            answer = await self.call("POST", "/api/reset", body)
            self.assertEqual(answer[0], status, body)
            self.assertEqual(holds(instance), EVERYTHING, body)
        # a wrong password here does not sign the page out
        self.assertEqual((await self.call("GET", "/api/state"))[0], 200)
        status, data, _ = await self.call("POST", "/api/reset", {"what": "all", "password": PASSWORD})
        self.assertEqual((status, data["ok"], data["reset"]), (200, True, list(DATA_KINDS)))
        self.assertEqual(holds(instance), NOTHING)
        # the dashboard still shows a bot that runs, with nothing counted
        status, state, _ = await self.call("GET", "/api/state")
        self.assertEqual((state["status"]["state"], state["stats"]["total"]["bought"]), ("online", 0))
        self.assertEqual((await self.call("GET", "/api/worth"))[1]["samples"], [])
        self.assertEqual((await self.call("GET", "/api/screens"))[1]["shots"], [])

    async def test_wrong_passwords_are_counted_like_at_the_login(self):
        await self.ready()
        for _ in range(12):
            status = (await self.call("POST", "/api/reset", {"what": "all", "password": "wrong-password"}))[0]
            if status == 429:
                break
        self.assertEqual(status, 429)
        # ... and now the right one has to wait as well
        self.assertEqual((await self.call("POST", "/api/reset", {"what": "all", "password": PASSWORD}))[0], 429)
        self.assertEqual(holds(self.sup.primary), EVERYTHING)

    async def test_what_cannot_be_reset(self):
        await self.ready()
        for body in ({}, {"what": "settings"}, {"what": "accounts"}, {"what": ["stats"]}, {"what": "../stats"}, {"what": "logs"}):
            self.assertEqual((await self.call("POST", "/api/reset", body))[0], 400, body)
        self.assertEqual((await self.call("POST", "/api/reset", {"what": "stats", "instance": "herobrine"}))[0], 404)
        self.assertEqual((await self.call("POST", "/api/reset", {"what": "stats"}, headers={"Origin": "https://evil.example"}))[0], 403)
        self.assertEqual(holds(self.sup.primary), EVERYTHING)


class ResetSeveralTests(WebBase):
    scenario = "try:Notch; in:Notch; echo"
    extra_settings = {"screenshot_every": "off", "network_checks": False}
    tunables = {"worth_every": 3600.0}

    def before_start(self):
        self.other = support.add_account(self.paths, "Steve", "try:Steve; in:Steve; echo")

    async def test_one_account_or_all_of_them(self):
        await self.login()
        first, second = list(self.sup.instances.values())
        await wait_for(lambda: first.state == sup_mod.ONLINE and second.state == sup_mod.ONLINE, 10, "both online")
        collect(first, first.paths, "Notch")
        collect(second, second.paths, "Steve")
        # one kind of one account
        status, data, _ = await self.call("POST", "/api/reset", {"what": "stats", "instance": "steve"})
        self.assertEqual((status, data["instances"]), (200, ["steve"]))
        self.assertEqual((holds(first), holds(second)), (EVERYTHING, dict(EVERYTHING, stats=False)))
        # one kind of every account
        status, data, _ = await self.call("POST", "/api/reset", {"what": "screens", "instance": "all"})
        self.assertEqual((status, data["instances"]), (200, ["main", "steve"]))
        self.assertEqual((holds(first), holds(second)), (dict(EVERYTHING, screens=False), dict(EVERYTHING, stats=False, screens=False)))
        # everything is always everybody's
        status, data, _ = await self.call("POST", "/api/reset", {"what": "all", "password": PASSWORD, "instance": "steve"})
        self.assertEqual((status, data["instances"]), (200, ["main", "steve"]))
        self.assertEqual((holds(first), holds(second)), (NOTHING, NOTHING))


if __name__ == "__main__":
    unittest.main()

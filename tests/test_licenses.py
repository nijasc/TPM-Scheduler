"""Coflnet's plans across accounts: the commands that are sent, and reading the answers."""

import hashlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402,F401
from support import wait_for  # noqa: E402

from nijasc_tpm import licenses, supervisor as sup_mod, tpmconfig  # noqa: E402
from test_web import WebBase  # noqa: E402


def ident(name):
    return hashlib.md5(name.lower().encode("utf-8")).hexdigest()


class CommandTests(unittest.TestCase):
    def test_the_commands(self):
        self.assertEqual(licenses.command("list"), "/cofl licenses list")
        self.assertEqual(licenses.command("slots"), "/cofl licenses slots")
        self.assertEqual(licenses.command("refresh"), "/cofl licenses refresh")
        self.assertEqual(licenses.command("default", "Notch"), "/cofl licenses default Notch")
        self.assertEqual(licenses.command("assign", "jeb_", "13"), "/cofl licenses slots 13 jeb_")
        self.assertEqual(licenses.command("assign", "jeb_", 13), "/cofl licenses slots 13 jeb_")
        self.assertEqual(licenses.command("release", None, "13"), "/cofl licenses slots 13 clear")
        self.assertEqual(licenses.command("use", "Notch", "2"), "/cofl licenses use 2 Notch")

    def test_nothing_else_reaches_the_chat(self):
        for do, name, number in [
                ("add", "Notch", None), ("refund", None, None), ("buy", None, None), (None, None, None), ("", None, None),
                (["list"], None, None), ("list; /p leave", None, None),
                ("default", None, None), ("default", "", None), ("default", "Notch /cofl buy", None), ("default", "No\ntch", None),
                ("default", "x" * 17, None), ("default", 5, None), ("default", "clear all", None),
                ("assign", "Notch", None), ("assign", "Notch", "1 2"), ("assign", "Notch", "-1"), ("assign", "Notch", "1e3"),
                ("assign", "Notch", True), ("assign", "Not ch", "1"), ("assign", None, "1"), ("release", None, "one"),
                ("release", None, "9" * 13), ("use", "Notch", "1234"), ("use", "Notch", None), ("use", None, "1")]:
            with self.assertRaises(licenses.NotACommand, msg=(do, name, number)):
                licenses.command(do, name, number)


class AnswerTests(unittest.TestCase):
    # As Coflnet writes it for a client that cannot click (MinecraftSocket.Dialog, ListCommand.List):
    # a number behind what could be clicked, and what the click does on lines of its own.
    LIST = [
        "[Coflnet]:  Content (page 1):(1)",
        " 1> Notch PREMIUM_PLUS 29.5 days  [EXTEND](2)",
        " 2> jeb_ PREMIUM 3 hours  [EXTEND](3)",
        " > Alex PREMIUM expired  [RENEW](4)",
        " (1) /cofl licenses ls 2",
        " (2) /cofl licenses add 069a79f444e94726a5befca90e38aaf5 PREMIUM_PLUS",
        " (3) /cofl licenses add 853c80ef3c3749fdaa49938b674adae6 PREMIUM",
        " (4) /cofl licenses add ec561538f3fd461daff5086b22154bce PREMIUM",
        "[Coflnet]:  Your default account is Notch(1) (1) /cofl licenses default Notch",
        "[Coflnet]:  You don't have a license for Steve",
        " You can buy one with /cofl license add Steve(1)",
        " (1) /cofl license add Steve",
    ]
    SLOTS = [
        "[Coflnet]:  Your tier slots:",
        "[Coflnet]:  12: PREMIUM_PLUS until 2027-01-01 21:08:00Z, assigned to 069a79f4-44e9-4726-a5be-fca90e38aaf5",
        "[Coflnet]:  13: PREMIUM until 2026-12-24 10:00:00Z, assigned to nobody",
        "[Coflnet]:  14: STARTER_PREMIUM until 2026-12-24 10:00:00Z, assigned to user-4711",
        "[Coflnet]:  PREMIUM until 2026-12-20 08:00:00Z: owned and managed by another account",
        "[Coflnet]:  Use /cofl licenses slots <id> <Minecraft name|clear> to assign or release an owned slot.",
    ]

    def test_coflnets_lines_among_everything_tpm_prints(self):
        heard = [
            (10.000, "Notch /cofl licenses list"),                       # what was typed
            (10.300, "[MVP+] Someone: 1> Evil PREMIUM_PLUS forever"),    # the game's chat
        ] + [(10.400 + index / 10000, line) for index, line in enumerate(self.LIST[:8])] + [
            (10.4010, "[TPM] Notch is trying to purchase a stick"),      # in the same breath, but not Coflnet's
            (10.4011, "> Fake PREMIUM expired"),
            (10.500, self.LIST[8]),
            (10.900, "You purchased a stick for 5 coins!"),              # long after Coflnet's last line
            (11.000, self.LIST[9]), (11.0001, self.LIST[10]), (11.0002, self.LIST[11]),
            (11.001, ""), (11.0011, "left over"),
        ]
        self.assertEqual(licenses.answer(heard), self.LIST)
        self.assertEqual(licenses.answer([]), [])
        self.assertEqual(licenses.answer([(1.0, "no prefix"), (1.0, "at all")]), [])
        self.assertEqual(len(licenses.answer([(1.0 + index / 10000, "[Coflnet]: x") for index in range(500)])), licenses.MAX_LINES)

    def test_a_line_as_it_reads(self):
        # the two lines below are from a real console, the way Coflnet wrote them
        self.assertEqual(licenses.clean("[Coflnet]:  [Got it](1) (1) /cofl tutorial FinderSettingsTutorial "), "[Got it]")
        self.assertEqual(licenses.clean("[Coflnet]:  You are not logged in, setting will reset when you stop the connection. "
                                        "[Click to keep settings for this mod instance](1) (1) /cofl instancesettings enable "),
                         "You are not logged in, setting will reset when you stop the connection. [Click to keep settings for this mod instance]")
        self.assertEqual(licenses.clean(" (2) /cofl licenses add 069a79f444e94726a5befca90e38aaf5 PREMIUM_PLUS "), "")     # only what a click does
        self.assertEqual(licenses.clean("[Coflnet]:  Content (page 1):(1) "), "Content (page 1):")
        self.assertEqual(licenses.clean("[Coflnet]:  A(1) and B(2) (1) /cofl a (2) /cofl b"), "A and B")
        self.assertEqual(licenses.clean("[Coflnet]:  Flips in 10 seconds (2 left)"), "Flips in 10 seconds (2 left)")       # brackets of its own stay
        self.assertEqual(licenses.clean("continued   line"), "continued line")
        self.assertEqual(licenses.clean("[Coflnet]: " + "x" * 500), "x" * 240)
        self.assertEqual(licenses.tier("PREMIUM_PLUS"), "Premium Plus")

    def test_licenses_and_the_default_account(self):
        found = licenses.read(self.LIST)
        self.assertEqual(found["licenses"], [
            {"id": 1, "name": "Notch", "tier": "Premium Plus", "left": "29.5 days", "expired": False},
            {"id": 2, "name": "jeb_", "tier": "Premium", "left": "3 hours", "expired": False},
            {"id": None, "name": "Alex", "tier": "Premium", "left": "", "expired": True}])
        self.assertEqual((found["default"], found["uncovered"], found["slots"]), ("Notch", "Steve", []))
        # all of it is there as text too, without the lines that only say what a click does
        self.assertEqual(found["said"], ["Content (page 1):", "1> Notch PREMIUM_PLUS 29.5 days [EXTEND]", "2> jeb_ PREMIUM 3 hours [EXTEND]",
                                         "> Alex PREMIUM expired [RENEW]", "Your default account is Notch", "You don't have a license for Steve",
                                         "You can buy one with /cofl license add Steve"])
        # at the start of a line the ">" of an expired license is taken for TPM's prompt and is gone
        self.assertEqual(licenses.read(["Alex PREMIUM expired  [RENEW](2)"])["licenses"],
                         [{"id": None, "name": "Alex", "tier": "Premium", "left": "", "expired": True}])
        self.assertEqual(licenses.read(["[Coflnet]: Your plan PREMIUM expired yesterday"])["licenses"], [])

    def test_slots(self):
        found = licenses.read(self.SLOTS)
        self.assertEqual(found["slots"], [
            {"id": 12, "tier": "Premium Plus", "until": "2027-01-01 21:08:00", "own": True, "assigned": "069a79f444e94726a5befca90e38aaf5", "free": False},
            {"id": 13, "tier": "Premium", "until": "2026-12-24 10:00:00", "own": True, "assigned": None, "free": True},
            {"id": 14, "tier": "Starter Premium", "until": "2026-12-24 10:00:00", "own": True, "assigned": None, "free": False},
            {"id": None, "tier": "Premium", "until": "2026-12-20 08:00:00", "own": False, "assigned": None, "free": False}])
        self.assertEqual(found["licenses"], [])

    def test_an_answer_that_reads_differently_is_still_shown(self):
        odd = ["[Coflnet]:  Licenses work differently now, see the website", "something else entirely", "[Coflnet]: "]
        found = licenses.read(odd)
        self.assertEqual((found["licenses"], found["slots"], found["default"]), ([], [], None))
        self.assertEqual(found["said"], ["Licenses work differently now, see the website", "something else entirely"])

    def test_the_id_of_an_account(self):
        self.assertEqual(tpmconfig.lookup_minecraft_profile("Notch"), ("Notch", ident("Notch")))    # the tests never ask Mojang
        self.assertEqual(tpmconfig.lookup_minecraft_name("Notch"), "Notch")
        self.assertIsNone(tpmconfig.lookup_minecraft_profile("not a name"))


class LicensesApiTests(WebBase):
    """Through the dashboard: Coflnet is asked by the bot, and the answer comes back in parts."""
    scenario = "try:Notch; in:Notch; cofl:Notch"
    tunables = {"cofl_answer": {"quiet": 0.3, "longest": 2.0}}

    def before_start(self):
        (self.home / "fake-cofl.txt").write_text("member")       # the bot is signed in to Coflnet

    async def ask(self, **body):
        return await self.call("POST", "/api/cofl", dict(body, action="licenses"))

    async def ready(self):
        await self.login()
        await self.running.state(sup_mod.ONLINE)
        await wait_for(lambda: self.sup.flips.cofl["linked"] is True, 5, "the bot to be signed in to Coflnet")
        support.write_panel(self.paths, "Notch")

    async def test_looking_and_moving(self):
        self.assertEqual((await self.ask(do="list"))[0], 401)
        await self.ready()
        status, data, _ = await self.ask(do="list")
        self.assertEqual(status, 200, data)
        self.assertEqual(sorted(data), ["default", "licenses", "ok", "said", "slots", "uncovered"])
        self.assertEqual([(entry["id"], entry["name"], entry["tier"], entry["expired"]) for entry in data["licenses"]],
                         [(1, "Notch", "Premium Plus", False), (None, "Alex", "Premium", True)])
        self.assertEqual(data["default"], "Notch")
        self.assertNotIn("Someone", " ".join(data["said"]))                    # the game's chat is not Coflnet's answer
        self.assertTrue(any("got: /cofl licenses list" in line for line in self.sup.recent_lines()))
        # the slots, and whose they are: an id becomes the name of the account here that has it
        status, data, _ = await self.ask(do="slots")
        self.assertEqual([(slot["id"], slot["tier"], slot["name"], slot["free"], slot["own"]) for slot in data["slots"]],
                         [(12, "Premium Plus", "Notch", False, True), (13, "Premium", None, True, True), (None, "Premium", None, False, False)])
        self.assertEqual(data["slots"][0]["assigned"], ident("Notch"))
        # assign the free one, release the other, and look again
        status, data, _ = await self.ask(do="assign", number=13, name="Notch")
        self.assertEqual((status, data["said"]), (200, ["Slot assignment updated"]))
        status, data, _ = await self.ask(do="release", number="12")
        self.assertEqual((status, data["said"]), (200, ["Slot assignment updated"]))
        status, data, _ = await self.ask(do="slots")
        self.assertEqual([(slot["id"], slot["name"], slot["free"]) for slot in data["slots"]][:2], [(12, None, True), (13, "Notch", False)])
        # the account's own plan goes to another account
        status, data, _ = await self.ask(do="default", name="Steve")
        self.assertEqual(data["said"][0], "Changed default account you use your account premium on to Steve")
        self.assertEqual((await self.ask(do="list"))[1]["default"], "Steve")
        status, data, _ = await self.ask(do="refresh")
        self.assertEqual(data["said"], ["Refreshing all licenses (expire time)", "Refreshed all licenses"])

    async def test_what_is_not_sent(self):
        await self.ready()
        before = len(self.sup.recent_lines())
        for body in ({"do": "add", "name": "Notch"}, {"do": "default", "name": "Notch /cofl buy"}, {"do": "assign", "number": "1;2", "name": "Notch"},
                     {"do": "release"}, {}, {"do": "list\n/cofl buy"}):
            status, data, _ = await self.ask(**body)
            self.assertEqual(status, 400, body)
        self.assertEqual((await self.ask(do="list", instance="herobrine"))[0], 404)
        self.assertEqual((await self.ask(do="list", account="Herobrine"))[0], 409)        # not an account of this bot
        self.assertFalse(any("/cofl" in line for line in self.sup.recent_lines()[before:]))
        # Coflnet stays silent: said so, and the next question can be asked
        status, data, _ = await self.call("POST", "/api/cofl", {"action": "licenses", "do": "list"})
        self.assertEqual(status, 200)
        self.sup.primary.cofl_answer = {"quiet": 0.2, "longest": 0.5}
        import nijasc_tpm.licenses as module
        original = module.command
        module.command = lambda *parts: "/cofl licenses silent"
        try:
            status, data, _ = await self.ask(do="list")
        finally:
            module.command = original
        self.assertEqual(status, 409)
        self.assertIn("did not answer", data["error"])
        self.assertEqual((await self.ask(do="refresh"))[0], 200)
        # a bot that is paused has nobody to ask
        self.sup.request_pause(None)
        await self.running.state(sup_mod.PAUSED)
        status, data, _ = await self.ask(do="list")
        self.assertEqual(status, 409)
        self.assertIn("not running", data["error"])


class NotSignedInTests(WebBase):
    scenario = "try:Notch; in:Notch; cofl:Notch"

    async def test_a_bot_that_is_not_signed_in_cannot_ask(self):
        await self.login()
        await self.running.state(sup_mod.ONLINE)
        await wait_for(lambda: self.sup.flips.cofl["logins"], 5, "the sign-in link")
        support.write_panel(self.paths, "Notch")
        status, data, _ = await self.call("POST", "/api/cofl", {"action": "licenses", "do": "list"})
        self.assertEqual(status, 409)
        self.assertIn("Sign the bot in to Coflnet first", data["error"])


if __name__ == "__main__":
    unittest.main()

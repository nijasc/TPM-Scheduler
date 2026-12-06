"""Several accounts: each a bot folder, a TPM process and statistics of its own."""

import asyncio
import json
import os
import socket
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402,F401  (sets up sys.path and test-mode variables)
from support import RunningSupervisor, cleanup, configure, install_fake_tpm, make_home, wait_for  # noqa: E402

from nijasc_tpm import accounts, control, panel, stats, supervisor as sup_mod, tpmconfig, updater, worth  # noqa: E402
from nijasc_tpm.paths import Paths  # noqa: E402
from test_cli import CliBase  # noqa: E402
from test_web import WebBase  # noqa: E402


class AccountFolderTests(unittest.TestCase):
    """accounts.py: the folders are the list of accounts."""

    def setUp(self):
        self.home = make_home("acc")
        self.paths = configure(self.home, tpm={"webhook": "https://discord.com/api/webhooks/1/x", "delay": 250,
                                              "autoRotate": {"Notch": "12f:12r"}, "discordID": "123456789012345678"})

    def tearDown(self):
        cleanup(self.home)

    def config(self):
        return tpmconfig.read(self.paths.tpm_config)

    def test_a_bot_folder_starts_with_the_one_account_it_always_had(self):
        self.assertEqual(accounts.all_ids(self.paths), ["main"])
        self.assertIs(accounts.account_paths(self.paths, "main"), self.paths)
        empty = make_home("acc-empty")
        self.addCleanup(cleanup, empty)
        self.assertEqual(accounts.all_ids(Paths(empty)), ["main"])       # not set up yet: still one place to set up

    def test_a_new_account_gets_a_folder_laid_out_like_a_bot_folder(self):
        ident = accounts.create(self.paths, "Steve_2", self.config())
        self.assertEqual(ident, "steve_2")
        mine = accounts.account_paths(self.paths, ident)
        self.assertEqual(mine.home, self.home / "accounts" / "steve_2")
        self.assertTrue(mine.runtime.is_dir())
        self.assertEqual(os.stat(str(mine.home)).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(str(mine.tpm_config)).st_mode & 0o777, 0o600)
        self.assertEqual(mine.saved_data, mine.home / "SavedData")
        self.assertEqual(mine.auth_cache, mine.home / ".minecraft" / "nmp-cache")
        self.assertEqual(mine.console_log, mine.home / ".nijasc-tpm" / "console.log")
        self.assertEqual(accounts.all_ids(self.paths), ["main", "steve_2"])

    def test_it_starts_with_the_settings_of_another_but_as_itself(self):
        ident = accounts.create(self.paths, "Steve", self.config())
        config = tpmconfig.read(accounts.account_paths(self.paths, ident).tpm_config)
        self.assertEqual(config["igns"], ["Steve"])
        self.assertEqual(config["delay"], 250)                                       # how it flips: taken over
        self.assertEqual(config["webhook"], "https://discord.com/api/webhooks/1/x")
        self.assertEqual(config["discordID"], "123456789012345678")
        self.assertNotIn("session", config)                                          # its own Coflnet session
        self.assertNotIn("autoRotate", config)
        self.assertEqual(self.config()["igns"], ["Notch"])                           # the model is untouched
        self.assertEqual(self.config()["session"], "11111111-2222-3333-4444-555555555555")
        bare = accounts.create(self.paths, "Alex")
        self.assertEqual(tpmconfig.read(accounts.account_paths(self.paths, bare).tpm_config), {"igns": ["Alex"]})

    def test_folder_names_are_safe_and_never_taken_twice(self):
        self.assertEqual(accounts.new_id(self.paths, "Notch"), "notch")
        self.assertEqual(accounts.new_id(self.paths, "main"), "account")             # that name is the first account's
        self.assertEqual(accounts.new_id(self.paths, "x" * 300), "account")          # a login token is never a folder name
        first = accounts.create(self.paths, "Steve")
        second = accounts.create(self.paths, "steve")
        self.assertEqual((first, second), ("steve", "steve-2"))
        (self.home / "accounts" / "alex").mkdir()                                    # a leftover folder without a config
        self.assertEqual(accounts.create(self.paths, "Alex"), "alex-2")
        self.assertEqual(accounts.ids(self.paths), ["alex-2", "steve", "steve-2"])   # by name, and only real accounts
        for bad in ("../x", "A", "", "a/b", ".hidden", "x" * 40):
            with self.assertRaises(accounts.AccountError):
                accounts.account_paths(self.paths, bad)

    def test_only_real_account_folders_count(self):
        base = self.home / "accounts"
        base.mkdir()
        (base / "Capital").mkdir()
        (base / "Capital" / "config.json5").write_text("{}")
        (base / "main").mkdir()
        (base / "main" / "config.json5").write_text("{}")
        (base / "file").write_text("x")
        outside = make_home("acc-outside")
        self.addCleanup(cleanup, outside)
        (outside / "config.json5").write_text("{}")
        os.symlink(str(outside), str(base / "linked"))
        self.assertEqual(accounts.ids(self.paths), [])

    def test_an_account_is_found_by_folder_or_by_minecraft_name(self):
        ident = accounts.create(self.paths, "Steve")
        self.assertEqual(accounts.find(self.paths, "steve"), ident)
        self.assertEqual(accounts.find(self.paths, " STEVE "), ident)
        self.assertEqual(accounts.find(self.paths, "notch"), "main")
        self.assertEqual(accounts.find(self.paths, "main"), "main")
        self.assertIsNone(accounts.find(self.paths, "nobody"))
        self.assertIsNone(accounts.find(self.paths, ""))

    def test_removing_an_account_takes_its_folder_and_nothing_else(self):
        ident = accounts.create(self.paths, "Steve")
        other = accounts.create(self.paths, "Alex")
        mine = accounts.account_paths(self.paths, ident)
        (mine.home / ".minecraft").mkdir()
        (mine.home / ".minecraft" / "token.json").write_text("secret")
        accounts.remove(self.paths, ident)
        self.assertFalse(mine.home.exists())
        self.assertEqual(accounts.all_ids(self.paths), ["main", other])
        self.assertTrue(self.paths.tpm_config.exists())
        accounts.remove(self.paths, other)
        self.assertFalse((self.home / "accounts").exists())                          # the last one: as it was before
        with self.assertRaises(accounts.AccountError):
            accounts.remove(self.paths, "steve")                                     # already gone

    def test_removing_never_follows_a_link_out_of_the_bot_folder(self):
        outside = make_home("acc-outside")
        self.addCleanup(cleanup, outside)
        (outside / "config.json5").write_text("{}")
        (self.home / "accounts").mkdir()
        os.symlink(str(outside), str(self.home / "accounts" / "linked"))
        with self.assertRaises(accounts.AccountError):
            accounts.remove(self.paths, "linked")
        with self.assertRaises(accounts.AccountError):
            accounts.remove(self.paths, "../" + outside.name)
        self.assertTrue((outside / "config.json5").exists())

    def test_removing_the_first_account_leaves_what_all_accounts_share(self):
        other = accounts.create(self.paths, "Steve")
        program = install_fake_tpm(self.home)
        for folder in ("logs", "SavedData", ".minecraft"):
            (self.home / folder).mkdir()
            (self.home / folder / "file").write_text("x")
        (self.paths.runtime / "stats.json").write_text("{}")
        (self.paths.runtime / "leaderboard.json").write_text("{}")
        (self.paths.runtime / "console.log").write_text("x")
        (self.paths.runtime / "web-secrets.json").write_text("{}")
        (self.paths.runtime / "screens").mkdir()
        (self.paths.runtime / "screens" / "1800000000a.json").write_text("{}")
        accounts.remove(self.paths, "main")
        # (the rankings too: the account that takes its place must not start with its best flips)
        for gone in ("config.json5", "logs", "SavedData", ".minecraft", ".nijasc-tpm/stats.json", ".nijasc-tpm/leaderboard.json",
                     ".nijasc-tpm/console.log", ".nijasc-tpm/screens"):
            self.assertFalse((self.home / gone).exists(), gone)
        self.assertTrue(self.paths.settings.exists())                                # nijasc-tpm's own settings
        self.assertTrue(program.exists())                                            # the TPM program
        self.assertTrue((self.paths.runtime / "web-secrets.json").exists())          # the dashboard's password
        self.assertEqual(accounts.all_ids(self.paths), [other])                      # the other one is now the first shown
        accounts.remove(self.paths, other)
        self.assertEqual(accounts.all_ids(self.paths), ["main"])                     # nothing left: ready to be set up again

    def test_there_is_a_limit(self):
        with mock.patch.object(accounts, "MAX_ACCOUNTS", 3):
            accounts.create(self.paths, "One")
            accounts.create(self.paths, "Two")
            with self.assertRaises(accounts.AccountError) as raised:
                accounts.create(self.paths, "Three")
        self.assertIn("3 accounts", str(raised.exception))

    def test_every_account_folder_gets_the_program_under_its_own_name(self):
        program = install_fake_tpm(self.home, "1.0.0")
        mine = accounts.account_paths(self.paths, accounts.create(self.paths, "Steve"))
        self.assertEqual(accounts.link_program(program, self.home), program)         # the first account runs the download itself
        linked = accounts.link_program(program, mine.home)
        self.assertEqual(linked, mine.home / "TPM-1.0.0-linux")
        self.assertTrue(os.path.samefile(str(program), str(linked)))                 # a second name, not a second copy
        self.assertEqual(os.stat(str(program)).st_nlink, 2)
        self.assertTrue(os.access(str(linked), os.X_OK))
        self.assertEqual(accounts.link_program(program, mine.home), linked)          # again: nothing to do
        self.assertEqual(os.stat(str(program)).st_nlink, 2)
        # a newer program: the account gets it and the old name goes
        newer = install_fake_tpm(self.home, "1.1.0")
        (mine.home / ".TPM-0.9.0-linux.part").write_text("left over")
        linked = accounts.link_program(newer, mine.home)
        self.assertEqual([version for version, _ in updater.installed(mine.home)], ["1.1.0"])
        self.assertFalse((mine.home / ".TPM-0.9.0-linux.part").exists())
        self.assertEqual(os.stat(str(program)).st_nlink, 1)

    def test_where_linking_is_not_possible_the_program_is_copied(self):
        program = install_fake_tpm(self.home, "1.0.0")
        mine = accounts.account_paths(self.paths, accounts.create(self.paths, "Steve"))
        with mock.patch.object(accounts.os, "link", side_effect=OSError(18, "Invalid cross-device link")):
            linked = accounts.link_program(program, mine.home)
        self.assertFalse(os.path.samefile(str(program), str(linked)))
        self.assertEqual(linked.read_bytes(), program.read_bytes())
        self.assertTrue(os.access(str(linked), os.X_OK))
        self.assertEqual(sorted(name for name in os.listdir(str(mine.home)) if "TPM" in name), ["TPM-1.0.0-linux"])


class SumsTests(unittest.TestCase):
    """What the dashboard shows over all accounts together."""

    def setUp(self):
        self.home = make_home("sums")
        self.paths = configure(self.home)

    def tearDown(self):
        cleanup(self.home)

    def test_flips_of_all_accounts_add_up(self):
        notch, steve = stats.Stats(None), stats.Stats(None)
        notch.feed("You purchased Hyperion for 900 coins!", ["Notch"])
        notch.feed("[TPM] Auction bought in 40ms")
        notch.feed_flip("[TPM] Flip sold tag=HYPERION auction=" + "a" * 32 + " price=1200 paid=900 real=264 held=1000 cuts=0 finder=SNIPER")
        notch.feed("[Auction] Buyer bought Hyperion for 1,200 coins CLICK", ["Notch"])
        steve.feed("You purchased Terminator for 5,000 coins!", ["Steve"])
        steve.feed("You purchased Juju Shortbow for 2,000 coins!", ["Steve"])
        steve.feed("[TPM] Auction bought in 60ms")
        steve.feed("[TPM] Auction bought in 80ms")
        steve.feed_flip("[TPM] Flip sold tag=TERMINATOR auction=" + "b" * 32 + " price=7000 paid=5000 real=1800 held=3000 cuts=1 finder=SNIPER")
        steve.feed("[Auction] Buyer bought Terminator for 7,000 coins CLICK", ["Steve"])
        steve.feed_flip("[TPM] Flip sold tag=JUJU_SHORTBOW auction=" + "c" * 32 + " price=1500 paid=2000 real=-530 held=500 cuts=0 finder=FLIPPER")
        steve.feed("[Auction] Buyer bought Juju Shortbow for 1,500 coins CLICK", ["Steve"])

        both = stats.combined([("Notch", notch), ("Steve", steve)]).snapshot()
        self.assertEqual(both["today"], {"bought": 3, "spent": 7900, "sold": 3, "earned": 9700})
        self.assertEqual(both["total"], both["today"])
        self.assertEqual(both["days"][-1]["bought"], 3)
        self.assertEqual((both["days"][-1]["profit"], both["days"][-1]["joined"]), (264 + 1800 - 530, 3))
        self.assertEqual(both["buy_speed"], 60)                                       # of every purchase, not of the averages
        self.assertEqual(both["profit"]["today"], {"sold": 3, "profit": 1534})
        finders = {row["finder"]: row for row in both["profit"]["finders"]}
        self.assertEqual(finders["SNIPER"], {"finder": "SNIPER", "sold": 2, "profit": 2064, "held": 2000})
        self.assertEqual(finders["FLIPPER"]["profit"], -530)
        # the latest flips of everybody in one list, newest first, each saying whose it is
        self.assertEqual(len(both["recent"]), 6)
        self.assertEqual({entry["account"] for entry in both["recent"]}, {"Notch", "Steve"})
        times = [entry["t"] for entry in both["recent"]]
        self.assertEqual(times, sorted(times, reverse=True))
        self.assertEqual(both["recent"][0]["item"], "Juju Shortbow")
        # the accounts' own numbers are what they were
        self.assertEqual(notch.snapshot()["today"], {"bought": 1, "spent": 900, "sold": 1, "earned": 1200})
        self.assertNotIn("account", notch.snapshot()["recent"][0])
        self.assertEqual(stats.combined([]).snapshot()["today"], {"bought": 0, "spent": 0, "sold": 0, "earned": 0})

    def test_worth_of_all_accounts_over_time(self):
        notch, steve = worth.History(None), worth.History(None)
        day = 1_800_000_000
        for offset, purse in ((0, 100), (600, 110), (1200, 130)):
            notch.add({"purse": purse, "listed": 50, "sold": 0, "expired": 0, "inventory": 7}, day + offset)
        # the second account is added later, and written down at its own moments. Before that it
        # counts with what it had when it was first written down: adding an account is not a gain
        for offset, purse in ((900, 1000), (1500, 900)):
            steve.add({"purse": purse, "listed": 0, "sold": 100, "expired": 0, "inventory": 0}, day + offset)
        line = worth.combined([notch, steve])
        self.assertEqual([(point["t"] - day, point["total"]) for point in line],
                         [(0, 150 + 1100), (600, 160 + 1100), (900, 160 + 1100), (1200, 180 + 1100), (1500, 180 + 1000)])
        self.assertEqual(line[-1], {"t": day + 1500, "total": 1180, "purse": 1030, "auctions": 150, "inventory": 7})
        self.assertEqual(line[-1]["total"] - line[0]["total"], (180 - 150) + (1000 - 1100))     # what each of them made, added up
        self.assertEqual(worth.combined([notch]), notch.samples)
        self.assertEqual(worth.combined([]), [])
        self.assertEqual(worth.combined([notch, worth.History(None)]), notch.samples)           # one without anything written down
        # written down in the same minute: one point
        other = worth.History(None)
        other.add({"purse": 5, "listed": 0, "sold": 0, "expired": 0}, day + 20)
        together = worth.combined([notch, other])
        self.assertEqual([(point["t"] - day, point["total"]) for point in together][:2], [(0, 155), (600, 165)])

    def test_money_of_all_accounts(self):
        steve = support.add_account(self.paths, "Steve")
        support.write_panel(self.paths, "Notch")
        support.write_panel(steve, "Steve", purse=1000)
        one = panel.overview(self.paths.saved_data, ["Notch"])
        two = panel.overview(steve.saved_data, ["Steve"])
        both = panel.merged([one, two])
        self.assertEqual([account["name"] for account in both["accounts"]], ["Notch", "Steve"])
        self.assertEqual(both["totals"]["purse"], 87322384 + 1000)
        self.assertEqual(both["totals"]["total"], one["totals"]["total"] + two["totals"]["total"])
        self.assertEqual(both["totals"]["listed_count"], 2)
        self.assertEqual((both["totals"]["accounts"], both["totals"]["live"]), (2, 2))
        self.assertEqual(panel.merged([one])["totals"], one["totals"])
        self.assertIsNone(panel.merged([])["totals"]["purse"])
        self.assertIsNone(panel.money(panel.merged([])))


def alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


class SeveralAccountsTests(unittest.IsolatedAsyncioTestCase):
    """The supervisor with more than one account: side by side, and apart."""

    def setUp(self):
        self.home = make_home("accs")
        install_fake_tpm(self.home)
        self.discord = support.FakeDiscord()

    def tearDown(self):
        self.discord.close()
        cleanup(self.home)

    def configure(self, *runs, settings=None):
        support.write_scenario(self.home, *(runs or ("try:Notch; in:Notch; chat",)))
        return configure(self.home, settings=settings, tpm={"webhook": self.discord.url})

    async def ask(self, paths, cmd, **args):
        """What the command line does: one request through the control socket."""
        return await asyncio.get_running_loop().run_in_executor(None, lambda: control.request(paths, cmd, **args))

    async def online(self, *instances):
        await wait_for(lambda: all(instance.state == sup_mod.ONLINE for instance in instances), 15,
                       "everybody online (%s)" % [(i.id, i.state, i.state_detail) for i in instances])

    async def test_each_account_has_its_own_tpm_folder_console_and_statistics(self):
        paths = self.configure()
        steve = support.add_account(paths, "Steve", "try:Steve; in:Steve; print:You purchased Hyperion for 900 coins!; chat")
        with self.assertLogs("nijasc_tpm", "INFO") as logged:
            await self.side_by_side(paths, steve)
        # with several accounts every line of the scheduler's log says whose it is
        lines = [record.getMessage() for record in logged.records]
        self.assertIn("Steve: online as Steve after", " | ".join(lines))
        self.assertIn("Notch: online as Notch after", " | ".join(lines))
        self.assertTrue(all(line.startswith(("Notch: ", "Steve: ", "nijasc-tpm ", "shutting down", "stopped")) for line in lines), lines)

    async def side_by_side(self, paths, steve):
        async with RunningSupervisor(paths) as running:
            sup = running.sup
            self.assertEqual(list(sup.instances), ["main", "steve"])
            first, second = sup.instances.values()
            await self.online(first, second)
            self.assertEqual((first.logged_in, second.logged_in), (["Notch"], ["Steve"]))
            self.assertEqual((first.label, second.label), ("Notch", "Steve"))
            reply = await self.ask(paths, "status")
            self.assertEqual([(entry["id"], entry["state"], entry["logged_in"]) for entry in reply["instances"]],
                             [("main", "online", ["Notch"]), ("steve", "online", ["Steve"])])
            self.assertEqual((reply["state"], reply["logged_in"]), ("online", ["Notch"]))      # the first, where it always was
            pids = [entry["tpm_pid"] for entry in reply["instances"]]
            self.assertEqual(len(set(pids)), 2)
            await wait_for(lambda: second.flips.total["bought"] == 1, 5, "Steve's purchase")
            self.assertEqual(first.flips.total["bought"], 0)                                   # counted for him alone
            self.assertIs(sup.find_instance("STEVE"), second)
            self.assertIs(sup.find_instance("main"), first)
            self.assertIsNone(sup.find_instance("nobody"))
        # two TPMs, each in its own folder with that folder as its home
        mine, his = support.runs(self.home), support.runs(steve.home)
        self.assertEqual([(run["cwd"], run["home"]) for run in mine], [(str(self.home), str(self.home))])
        self.assertEqual([(run["cwd"], run["home"]) for run in his], [(str(steve.home), str(steve.home))])
        self.assertTrue(os.path.samefile(str(self.home / "TPM-0.0.1-linux"), str(steve.home / "TPM-0.0.1-linux")))
        # nothing of one shows up with the other
        self.assertIn("Notch logged in!", paths.console_log.read_text())
        self.assertNotIn("Steve", paths.console_log.read_text())
        self.assertIn("Steve logged in!", steve.console_log.read_text())
        self.assertNotIn("Notch", steve.console_log.read_text())
        self.assertTrue((steve.runtime / "stats.json").exists())
        self.assertFalse((paths.runtime / "stats.json").exists())                              # the first bought nothing
        # each reports for itself, and says who it is
        titles = self.discord.titles()
        self.assertEqual((titles.count("🟢 Online"), titles.count("🛑 Stopped")), (2, 2))
        described = [body["embeds"][0]["description"] for body in self.discord.bodies() if body["embeds"][0]["title"] == "🟢 Online"]
        self.assertEqual(sorted("Steve" in text for text in described), [False, True])

    async def test_what_happens_to_one_account_does_not_touch_the_other(self):
        paths = self.configure()
        support.add_account(paths, "Steve", "try:Steve; in:Steve; sleep:0.3; crash:TypeError: boom",
                            "try:Steve; in:Steve; sleep:0.2; kick:Steve:You were kicked; hang", "try:Steve; in:Steve; chat")
        async with RunningSupervisor(paths) as running:
            first, second = running.sup.instances.values()
            await self.online(first)
            pid = first.status()["tpm_pid"]
            await wait_for(lambda: second.stats["starts"] >= 3, 20, "Steve's third start")
            await self.online(first, second)
            self.assertEqual((second.stats["crashes"], second.stats["kicks"]), (1, 1))
            self.assertEqual(first.stats, {"starts": 1, "planned_restarts": 0, "crashes": 0, "kicks": 0})
            self.assertEqual(first.status()["tpm_pid"], pid)                                   # never restarted
            self.assertEqual(first.failures, 0)
        self.assertEqual(len(support.runs(self.home)), 1)

    async def test_a_command_names_an_account_or_means_all_of_them(self):
        paths = self.configure()
        support.add_account(paths, "Steve", "try:Steve; in:Steve; echo")
        async with RunningSupervisor(paths) as running:
            first, second = running.sup.instances.values()
            await self.online(first, second)
            await self.ask(paths, "pause", account="steve")
            await wait_for(lambda: second.state == sup_mod.PAUSED, 10, "Steve paused")
            self.assertEqual(first.state, sup_mod.ONLINE)
            await self.ask(paths, "pause", seconds=600)                                        # nobody named: everybody
            await wait_for(lambda: first.state == sup_mod.PAUSED, 10, "Notch paused")
            await self.ask(paths, "resume")
            await self.online(first, second)
            self.assertEqual((first.stats["starts"], second.stats["starts"]), (2, 2))
            await self.ask(paths, "restart", account="Notch")                                  # by Minecraft name
            await wait_for(lambda: first.stats["starts"] == 3, 10, "the restart")
            await self.online(first, second)
            self.assertEqual(second.stats["starts"], 2)
            # typing needs to know into whose console
            with self.assertRaises(control.ControlError) as raised:
                await self.ask(paths, "send", text="/stats")
            self.assertIn("--account", str(raised.exception))
            self.assertIn("Notch, Steve", str(raised.exception))
            await self.ask(paths, "send", text="/stats", account="Steve")
            await wait_for(lambda: any("got: /stats" in line for line in second.recent_lines()), 5, "the echo")
            self.assertFalse(any("/stats" in line for line in first.recent_lines()))
            with self.assertRaises(control.ControlError) as raised:
                await self.ask(paths, "restart", account="Herobrine")
            self.assertIn("there is no account 'Herobrine'", str(raised.exception))
            # the console of one account
            def attach(account):
                sock, reader, hello = control.open_attach(paths) if account is None else self.attach(paths, account)
                sock.close()
                return hello
            with self.assertRaises(control.ControlError):
                await asyncio.get_running_loop().run_in_executor(None, attach, None)

    @staticmethod
    def attach(paths, account):
        sock = control.connect(paths)
        control.send_line(sock, {"cmd": "attach", "account": account})
        reader = control.LineReader(sock)
        return sock, reader, reader.read()

    async def test_the_console_of_one_account(self):
        paths = self.configure()
        support.add_account(paths, "Steve", "try:Steve; in:Steve; echo")
        async with RunningSupervisor(paths) as running:
            first, second = running.sup.instances.values()
            await self.online(first, second)

            def talk():
                sock, reader, hello = self.attach(paths, "steve")
                try:
                    control.send_line(sock, {"i": "hello there"})
                    seen = []
                    for _ in range(200):
                        item = reader.read()
                        if item is None:
                            break
                        seen.append(str(item.get("o", "")))
                        if "got: hello there" in seen[-1]:
                            break
                    return hello, seen
                finally:
                    sock.close()

            hello, seen = await asyncio.get_running_loop().run_in_executor(None, talk)
            self.assertEqual((hello["ok"], hello["account"], hello["state"]), (True, "Steve", "online"))
            self.assertTrue(any("Steve logged in!" in line for line in seen))
            self.assertFalse(any("Notch" in line for line in seen))
            self.assertTrue(any("got: hello there" in line for line in seen))
            await wait_for(lambda: not second._clients, 5, "the console to be let go")

    async def test_accounts_are_added_and_removed_while_the_others_keep_running(self):
        paths = self.configure()
        async with RunningSupervisor(paths) as running:
            sup = running.sup
            first = sup.primary
            await self.online(first)
            with self.assertRaises(sup_mod.Refused):
                sup.add_account("not a name!")
            with self.assertRaises(sup_mod.Refused) as raised:
                sup.add_account("notch")                                                       # he is there already
            self.assertIn("already set up", str(raised.exception))
            second = sup.add_account("Steve", like=first)
            support.write_scenario(second.paths.home, "try:Steve; in:Steve; chat")
            self.assertEqual(list(sup.instances), ["main", "steve"])
            self.assertEqual(tpmconfig.read(second.paths.tpm_config)["webhook"], self.discord.url)
            await self.online(first, second)
            self.assertEqual(second.logged_in, ["Steve"])
            early = sup.add_account("Alex")                                                    # shown in the order of the next start
            support.write_scenario(early.paths.home, "try:Alex; in:Alex; chat")
            self.assertEqual(list(sup.instances), ["main", "alex", "steve"])
            await self.online(early)

            pid, folder = second.status()["tpm_pid"], second.paths.home
            await sup.remove_account(second)
            self.assertEqual(list(sup.instances), ["main", "alex"])
            self.assertFalse(alive(pid))
            self.assertFalse(folder.exists())
            self.assertEqual(second.state, sup_mod.STOPPED)
            with self.assertRaises(sup_mod.Refused):
                await sup.remove_account(second)                                               # gone is gone
            self.assertEqual((first.state, first.stats["starts"]), (sup_mod.ONLINE, 1))        # nobody else noticed
            self.assertEqual((early.state, early.stats["starts"]), (sup_mod.ONLINE, 1))

            # the first account can go as well; the next one is then the one meant by default
            main_pid = first.status()["tpm_pid"]
            await sup.remove_account(first)
            self.assertEqual(list(sup.instances), ["alex"])
            self.assertFalse(alive(main_pid))
            self.assertFalse(paths.tpm_config.exists())
            self.assertTrue(paths.settings.exists())
            self.assertIs(sup.primary, early)
            self.assertEqual(sup.status()["logged_in"], ["Alex"])
            # and with the last one gone the bot folder is ready to be set up again
            await sup.remove_account(early)
            self.assertEqual(list(sup.instances), ["main"])
            await wait_for(lambda: sup.primary.state == sup_mod.HALTED, 10, "the empty first account")
            self.assertIn("No Minecraft account is configured yet", sup.primary.halted_reason)
            self.assertFalse((self.home / "accounts").exists())

    async def test_a_second_account_needs_a_first(self):
        support.write_scenario(self.home, "try:Notch; in:Notch; chat")
        paths = configure(self.home, igns=[])
        async with RunningSupervisor(paths) as running:
            await wait_for(lambda: running.sup.primary.state == sup_mod.HALTED, 10, "nothing to run")
            with self.assertRaises(sup_mod.Refused) as raised:
                running.sup.add_account("Steve")
            self.assertIn("first account", str(raised.exception))
        self.assertFalse((self.home / "accounts").exists())


class DashboardTwoAccountsTests(WebBase):
    """The dashboard's API with two accounts: every request is about one of them, or all."""
    scenario = "try:Notch; in:Notch; logmc:You purchased Hyperion for 900,000,000 coins!; echo"

    def before_start(self):
        self.steve = support.add_account(
            self.paths, "Steve", "try:Steve; in:Steve; logmc:You purchased Terminator for 1,000 coins!; echo")

    async def ready(self):
        await self.login()
        self.first, self.second = self.sup.instances.values()
        await wait_for(lambda: self.first.state == self.second.state == sup_mod.ONLINE, 15, "both online")
        await wait_for(lambda: self.first.flips.total["bought"] == self.second.flips.total["bought"] == 1, 5, "the purchases")

    async def test_the_state_has_every_account_in_short_and_the_sums(self):
        await self.ready()
        support.write_panel(self.paths, "Notch")
        support.write_panel(self.steve, "Steve", purse=1000)
        self.first._panel_cache = self.second._panel_cache = None
        status, data, _ = await self.call("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual((data["instance"], data["status"]["logged_in"], data["setup_needed"]), ("main", ["Notch"], False))
        self.assertEqual([(entry["id"], entry["label"], entry["head"], entry["state"], entry["running"]) for entry in data["instances"]],
                         [("main", "Notch", "Notch", "online", True), ("steve", "Steve", "Steve", "online", True)])
        steve = data["instances"][1]
        self.assertEqual(steve["today"], {"bought": 1, "spent": 1000, "sold": 0, "earned": 0})
        self.assertEqual(steve["money"]["purse"], 1000)
        self.assertEqual(steve["profit"]["today"], {"sold": 0, "profit": 0})
        self.assertEqual((steve["cofl"]["linked"], steve["login"], steve["paused"], steve["problems"]), (None, None, False, []))
        self.assertEqual(steve["counts"]["starts"], 1)
        self.assertIsNotNone(steve["online_since"])
        # the sums over both
        totals = data["totals"]
        self.assertEqual(totals["stats"]["today"], {"bought": 2, "spent": 900_001_000, "sold": 0, "earned": 0})
        self.assertEqual({entry["account"] for entry in totals["stats"]["recent"]}, {"Notch", "Steve"})
        self.assertNotIn("cofl", totals["stats"])
        self.assertEqual(totals["money"]["purse"], 87322384 + 1000)
        self.assertEqual(totals["money"]["total"], data["instances"][0]["money"]["total"] + steve["money"]["total"])
        self.assertEqual(totals["counts"], {"starts": 2, "planned_restarts": 0, "crashes": 0, "kicks": 0})
        # the same, looked at from the other account
        status, data, _ = await self.call("GET", "/api/state?instance=steve")
        self.assertEqual((data["instance"], data["status"]["logged_in"], data["status"]["id"]), ("steve", ["Steve"], "steve"))
        self.assertEqual(data["stats"]["today"]["spent"], 1000)
        self.assertEqual(len(data["instances"]), 2)
        self.assertNotIn("instances", data["status"])
        self.assertNotIn("home", data["status"])
        self.assertEqual([link["group"] for link in data["links"] if link["label"] == "NameMC"], ["Steve"])
        # an account that is gone: the page is answered with the first one, and told so
        status, data, _ = await self.call("GET", "/api/state?instance=herobrine")
        self.assertEqual((status, data["instance"]), (200, "main"))
        # nothing secret in any of it
        self.assertNotIn("SECRETtoken", json.dumps(data))
        self.assertNotIn("sess-1234", json.dumps(data))

    async def test_an_action_is_for_one_account_or_for_all(self):
        await self.ready()
        status, _, _ = await self.call("POST", "/api/action", {"action": "pause", "instance": "steve"})
        self.assertEqual(status, 200)
        await wait_for(lambda: self.second.state == sup_mod.PAUSED, 10, "Steve paused")
        self.assertEqual(self.first.state, sup_mod.ONLINE)
        await self.call("POST", "/api/action", {"action": "resume", "instance": "steve"})
        await wait_for(lambda: self.second.state == sup_mod.ONLINE, 10, "Steve back")
        self.assertEqual((self.first.stats["starts"], self.second.stats["starts"]), (1, 2))
        await self.call("POST", "/api/action", {"action": "restart"})                     # nobody named: both
        await wait_for(lambda: (self.first.stats["starts"], self.second.stats["starts"]) == (2, 3), 10, "both restarted")
        status, data, _ = await self.call("POST", "/api/action", {"action": "restart", "instance": "herobrine"})
        self.assertEqual((status, data["error"]), (404, "That account is not there any more."))
        # typing goes into one console
        await wait_for(lambda: self.first.state == self.second.state == sup_mod.ONLINE, 10, "both back")
        await wait_for(lambda: any("ready for input" in line for line in self.second.recent_lines()[-3:]), 5, "the echo loop")
        status, _, _ = await self.call("POST", "/api/send", {"text": "hello steve", "instance": "steve"})
        self.assertEqual(status, 200)
        await wait_for(lambda: any("got: hello steve" in line for line in self.second.recent_lines()), 5, "the echo")
        self.assertFalse(any("hello steve" in line for line in self.first.recent_lines()))
        self.assertEqual((await self.call("POST", "/api/send", {"text": "x", "instance": "herobrine"}))[0], 404)

    async def test_every_account_has_its_own_settings(self):
        await self.ready()
        status, data, _ = await self.call("GET", "/api/account?instance=steve")
        self.assertEqual((data["igns"], data["cofl"]["session_set"]), ([{"name": "Steve", "token": False}], False))
        self.assertTrue((await self.call("GET", "/api/account"))[1]["cofl"]["session_set"])
        status, data, _ = await self.call("POST", "/api/account", {
            "instance": "steve", "igns": ["Steve"], "discord_id": "123456789012345679", "webhook": None,
            "flips_webhook": None, "cofl_session": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"})
        self.assertEqual((status, data["discord_id"]), (200, "123456789012345679"))
        his, mine = tpmconfig.read(self.steve.tpm_config), tpmconfig.read(self.paths.tpm_config)
        self.assertEqual((his["discordID"], his["session"]), ("123456789012345679", "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"))
        self.assertEqual((mine["discordID"], mine["session"], mine["igns"]), ("", "sess-1234-5678-secret", ["Notch"]))
        # TPM's own settings
        status, data, _ = await self.call("GET", "/api/tpm-config?instance=steve")
        self.assertEqual((data["values"]["igns"], data["values"]["delay"]), (["Steve"], 250))
        edited = dict(data["values"], delay=300)
        status, data, _ = await self.call("POST", "/api/tpm-config", {"instance": "steve", "text": json.dumps(edited), "restart": True})
        self.assertEqual((status, data["values"]["delay"]), (200, 300))
        self.assertEqual(tpmconfig.read(self.steve.tpm_config)["delay"], 300)
        self.assertEqual(tpmconfig.read(self.steve.tpm_config)["session"], "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")   # hidden, kept
        self.assertEqual(tpmconfig.read(self.paths.tpm_config)["delay"], 250)
        await wait_for(lambda: self.second.stats["starts"] == 2, 10, "Steve's restart")                               # and only his
        self.assertEqual(self.first.stats["starts"], 1)
        for path in ("/api/tpm-config", "/api/account", "/api/network", "/api/items", "/api/worth"):
            self.assertEqual((await self.call("GET", path + "?instance=herobrine"))[0], 404, path)

    async def test_items_and_worth_of_one_account_and_of_all(self):
        await self.ready()
        support.write_panel(self.paths, "Notch")
        support.write_panel(self.steve, "Steve", purse=1000)
        status, data, _ = await self.call("GET", "/api/items?instance=steve")
        self.assertEqual([(account["name"], account["instance"], account["running"]) for account in data["accounts"]],
                         [("Steve", "steve", True)])
        self.assertEqual(data["totals"]["purse"], 1000)
        status, data, _ = await self.call("GET", "/api/items")                              # nobody named: the first
        self.assertEqual([account["name"] for account in data["accounts"]], ["Notch"])
        status, both, _ = await self.call("GET", "/api/items?instance=all")
        self.assertEqual([(account["name"], account["instance"]) for account in both["accounts"]], [("Notch", "main"), ("Steve", "steve")])
        self.assertEqual(both["totals"]["purse"], 87322384 + 1000)
        self.assertEqual((both["totals"]["accounts"], both["running"]), (2, True))
        # a button on the Items tab types into the console of the account it belongs to
        status, data, _ = await self.call("POST", "/api/items", {"action": "refresh", "account": "Steve", "instance": "steve"})
        self.assertEqual(status, 200, data)
        await wait_for(lambda: any("got: Steve /nt refresh" in line for line in self.second.recent_lines()), 5, "the command")
        self.assertFalse(any("/nt" in line for line in self.first.recent_lines()))
        status, data, _ = await self.call("POST", "/api/items", {"action": "refresh", "account": "Steve"})
        self.assertEqual(status, 409)                                                       # that name is not on the first account
        # worth over time: each account's own line, and the two together
        now = time.time()
        self.assertTrue(self.first.sample_worth(now - 700))
        self.assertTrue(self.second.sample_worth(now - 300))
        self.assertTrue(self.first.sample_worth(now))
        mine = (await self.call("GET", "/api/worth"))[1]["samples"]
        his = (await self.call("GET", "/api/worth?instance=steve"))[1]["samples"]
        together = (await self.call("GET", "/api/worth?instance=all"))[1]["samples"]
        self.assertEqual((len(mine), len(his), len(together)), (2, 1, 3))
        # the second account was first written down later: before that it counts with what it had then
        self.assertEqual([point["total"] for point in together],
                         [mine[0]["total"] + his[0]["total"], mine[0]["total"] + his[0]["total"], mine[1]["total"] + his[0]["total"]])

    async def test_flipping_time_of_all_accounts_counts_the_time_once(self):
        await self.ready()
        now = time.time()
        # both flipped for an hour, half of it at the same time; together they were worth 300M then, 330M later
        self.first.clock.spans.append([now - 4 * 3600, now - 3 * 3600])
        self.second.clock.spans.append([now - 3.5 * 3600, now - 2.5 * 3600])
        self.first.worth.add({"purse": 100_000_000, "listed": 0, "sold": 0, "expired": 0}, now - 4 * 3600)
        self.second.worth.add({"purse": 200_000_000, "listed": 0, "sold": 0, "expired": 0}, now - 4 * 3600 + 30)
        self.first.worth.add({"purse": 110_000_000, "listed": 0, "sold": 0, "expired": 0}, now - 2 * 3600)
        self.second.worth.add({"purse": 220_000_000, "listed": 0, "sold": 0, "expired": 0}, now - 2 * 3600 + 30)
        status, both, _ = await self.call("GET", "/api/flipping?instance=all&span=7d")
        self.assertEqual((both["start"]["total"], both["end"]["total"], both["profit"]), (300_000_000, 330_000_000, 30_000_000))
        self.assertAlmostEqual(both["seconds"], 1.5 * 3600, delta=2)                      # the bots were at work for an hour and a half
        self.assertAlmostEqual(both["per_hour"], 20_000_000, delta=20_000)
        status, one, _ = await self.call("GET", "/api/flipping?instance=steve&span=7d")
        self.assertEqual(one["profit"], 20_000_000)
        self.assertAlmostEqual(one["seconds"], 3600, delta=2)
        self.assertAlmostEqual(one["per_hour"], 20_000_000, delta=20_000)

    async def test_the_live_stream_is_the_console_of_one_account(self):
        await self.ready()

        def read_events(count):
            sock = socket.create_connection(("127.0.0.1", self.port), timeout=10)
            try:
                sock.sendall(("GET /api/stream?instance=steve HTTP/1.1\r\nHost: x\r\nCookie: %s\r\n\r\n" % self.cookie).encode())
                data = b""
                deadline = time.monotonic() + 10
                while data.count(b"\n\n") < count + 1 and time.monotonic() < deadline:
                    chunk = sock.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                return data.decode("utf-8", "replace")
            finally:
                sock.close()

        reader = asyncio.get_running_loop().run_in_executor(None, read_events, 3)
        await wait_for(lambda: self.second._subscribers, 5, "the stream")
        self.first.write_input("for notch")
        self.second.write_input("for steve")
        text = await reader
        self.assertIn("Steve logged in!", text)
        self.assertIn("got: for steve", text)
        self.assertNotIn("Notch logged in!", text)
        self.assertNotIn("for notch", text)
        state = json.loads(next(block for block in text.split("\n\n") if block.startswith("event: state")).split("data: ", 1)[1])
        self.assertEqual((state["instance"], len(state["instances"])), ("steve", 2))
        await wait_for(lambda: not self.second._subscribers, 5, "the stream to be cleaned up")
        self.assertFalse(self.first._subscribers)

    async def test_accounts_are_added_and_removed_from_the_page(self):
        await self.ready()
        status, data, _ = await self.call("POST", "/api/accounts", {"action": "add", "name": "Alex", "like": "main"})
        self.assertEqual((status, data["instance"]), (200, "alex"))
        self.assertEqual([entry["id"] for entry in data["instances"]], ["main", "alex", "steve"])
        alex = self.sup.instances["alex"]
        support.write_scenario(alex.paths.home, "try:Alex; in:Alex; chat")
        config = tpmconfig.read(alex.paths.tpm_config)
        self.assertEqual((config["igns"], config["delay"], config.get("session")), (["Alex"], 250, None))
        await wait_for(lambda: alex.state == sup_mod.ONLINE, 15, "Alex online")
        bare = (await self.call("POST", "/api/accounts", {"action": "add", "name": "Bare"}))[1]["instance"]
        self.assertEqual(tpmconfig.read(self.sup.instances[bare].paths.tpm_config), {"igns": ["Bare"]})   # TPM's own defaults
        for body, expected in (({"action": "add", "name": "alex"}, 409), ({"action": "add", "name": "no good"}, 400),
                               ({"action": "add", "name": "Zed", "like": "herobrine"}, 404), ({"action": "add"}, 400),
                               ({"action": "remove"}, 400), ({"action": "remove", "instance": "herobrine"}, 404),
                               ({"action": "rename", "instance": "alex"}, 400)):
            self.assertEqual((await self.call("POST", "/api/accounts", body))[0], expected, body)
        # removing: its TPM stops, its folder goes, the others never notice
        folder = alex.paths.home
        status, data, _ = await self.call("POST", "/api/accounts", {"action": "remove", "instance": "alex"})
        self.assertEqual((status, [entry["id"] for entry in data["instances"]]), (200, ["main", "bare", "steve"]))
        self.assertFalse(folder.exists())
        self.assertEqual((self.first.stats["starts"], self.second.stats["starts"]), (1, 1))
        self.assertEqual((await self.call("GET", "/api/state?instance=alex"))[1]["instance"], "main")
        # not without logging in, and not from another site
        self.assertEqual((await self.call("POST", "/api/accounts", {"action": "remove", "instance": "steve"}, cookie="x=y"))[0], 401)
        status, _, _ = await self.call("POST", "/api/accounts", {"action": "remove", "instance": "steve"},
                                       headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertIn("steve", self.sup.instances)


class DashboardOneAccountTests(WebBase):
    async def test_with_one_account_nothing_is_summed(self):
        await self.login()
        status, data, _ = await self.call("GET", "/api/state")
        self.assertEqual((data["instance"], data["totals"]), ("main", None))
        self.assertEqual([entry["id"] for entry in data["instances"]], ["main"])
        self.assertEqual((await self.call("GET", "/api/items?instance=all"))[1]["accounts"], [])
        status, data, _ = await self.call("POST", "/api/accounts", {"action": "remove", "instance": "main"})
        self.assertEqual(status, 200)
        self.assertEqual([entry["id"] for entry in data["instances"]], ["main"])            # the empty place to set up again
        status, data, _ = await self.call("GET", "/api/state")
        self.assertTrue(data["setup_needed"])


class CommandLineTests(CliBase):
    """The real command with two accounts, from the setup to the uninstall."""

    def states(self):
        data, _ = self.status()
        return {entry["label"]: entry["state"] for entry in (data["status"] or {}).get("instances", [])}

    def test_two_accounts_from_setup_to_removal(self):
        self.scenario("try:Notch; in:Notch; echo")
        result = self.cli("setup", "--yes", "--ign", "Notch", "--ign", "Steve", "--webhook", self.discord.url,
                          "--no-start", "--no-wait", timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout)
        his = self.home / "accounts" / "steve"
        self.assertIn("Steve gets a bot of its own (%s)" % his, result.stdout)
        paths = Paths(self.home)
        self.assertEqual(tpmconfig.read(paths.tpm_config)["igns"], ["Notch"])                 # one account per bot
        theirs = tpmconfig.read(his / "config.json5")
        self.assertEqual((theirs["igns"], theirs["webhook"]), (["Steve"], self.discord.url))
        support.write_scenario(his, "try:Steve; in:Steve; echo")
        self.assertEqual(self.cli("start").returncode, 0)
        support.wait_blocking(lambda: self.states() == {"Notch": "online", "Steve": "online"}, 30, "both online")

        # status: each in short, then what they share; one of them in full when it is named
        text = self.cli("status").stdout
        for expected in ["online as Notch", "online as Steve", "Bot folder", str(self.home), "--account NAME status"]:
            self.assertIn(expected, text)
        text = self.cli("--account", "steve", "status").stdout
        self.assertIn("online as Steve", text)
        self.assertNotIn("Notch", text)
        self.assertIn("TPM", text)
        result = self.cli("--account", "herobrine", "status")
        self.assertEqual(result.returncode, 1)
        self.assertIn("There is no account 'herobrine' (accounts: Notch, Steve)", result.stdout)
        self.assertNotIn("not running", result.stdout)

        # a command names an account, or means every one
        self.assertIn("Paused for 30m", self.cli("--account", "Steve", "pause", "30m").stdout)
        support.wait_blocking(lambda: self.states() == {"Notch": "online", "Steve": "paused"}, 15, "only Steve paused")
        self.assertEqual(self.cli("resume").returncode, 0)
        support.wait_blocking(lambda: self.states() == {"Notch": "online", "Steve": "online"}, 15, "both online again")
        result = self.cli("--account", "herobrine", "restart")
        self.assertEqual(result.returncode, 1)
        self.assertIn("there is no account 'herobrine'", result.stdout)

        # typing and reading need to know whose console
        result = self.cli("send", "/stats")
        self.assertEqual(result.returncode, 1)
        self.assertIn("--account NAME", result.stdout)
        self.assertEqual(self.cli("--account", "Steve", "send", "hello", "steve").returncode, 0)
        support.wait_blocking(lambda: "got: hello steve" in self.cli("--account", "Steve", "logs", "-n", "20").stdout, 10, "the sent line")
        self.assertNotIn("hello steve", self.cli("--account", "Notch", "logs").stdout)
        result = self.cli("logs")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Several accounts are set up", result.stdout)
        self.assertIn("online as", self.cli("logs", "--scheduler").stdout)                     # the scheduler's own log is one
        self.assertEqual(self.cli("config", "path").stdout.split(),
                         [str(paths.settings), str(paths.tpm_config), str(his / "config.json5")])
        shown = self.cli("config").stdout
        self.assertIn(str(his / "config.json5"), shown)
        self.assertNotIn(self.discord.url.rsplit("/", 1)[-1], shown)

        # the accounts themselves
        listed = self.cli("account").stdout
        for expected in ["Notch", "Steve", str(his)]:
            self.assertIn(expected, listed)
        result = self.cli("account", "add", "Alex")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Added Alex as a bot of its own", result.stdout)
        alex = self.home / "accounts" / "alex"
        self.assertEqual(tpmconfig.read(alex / "config.json5")["webhook"], self.discord.url)   # like the first one
        support.wait_blocking(lambda: "Alex" in self.states(), 10, "Alex in the list")
        for bad, why in (("notch", "already set up"), ("no good", "not a Minecraft name")):
            result = self.cli("account", "add", bad)
            self.assertEqual(result.returncode, 1, bad)
            self.assertIn(why, result.stdout)
        self.assertEqual(self.cli("account", "add", "Zed", "--like", "herobrine").returncode, 1)
        doctor = self.cli("doctor").stdout
        for expected in ["TPM config: account Notch", "TPM config: account Steve", "Microsoft login of Steve", "Other TPM copies running: none"]:
            self.assertIn(expected, doctor)
        result = self.cli("account", "remove", "Alex", "--yes")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertFalse(alex.exists())
        self.assertEqual(self.states(), {"Notch": "online", "Steve": "online"})
        self.assertEqual(self.cli("account", "remove", "Alex", "--yes").returncode, 1)

        # with the scheduler stopped the folders are changed directly
        self.assertEqual(self.cli("stop").returncode, 0)
        result = self.cli("account", "add", "Zed", "--like", "none")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(tpmconfig.read(self.home / "accounts" / "zed" / "config.json5"), {"igns": ["Zed"]})
        self.assertEqual(self.cli("account", "remove", "zed", "-y").returncode, 0)
        self.assertFalse((self.home / "accounts" / "zed").exists())
        self.assertTrue(his.exists())

        result = self.cli("uninstall", "--purge", "--yes")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertFalse(self.home.exists())


if __name__ == "__main__":
    unittest.main()

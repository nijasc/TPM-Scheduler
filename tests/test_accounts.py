"""Several accounts: each a bot folder, a TPM process and statistics of its own."""

import asyncio
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402,F401  (sets up sys.path and test-mode variables)
from support import RunningSupervisor, cleanup, configure, install_fake_tpm, make_home, wait_for  # noqa: E402

from nijasc_tpm import accounts, control, panel, stats, supervisor as sup_mod, tpmconfig, updater, worth  # noqa: E402
from nijasc_tpm.paths import Paths  # noqa: E402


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
        (self.paths.runtime / "console.log").write_text("x")
        (self.paths.runtime / "web-secrets.json").write_text("{}")
        accounts.remove(self.paths, "main")
        for gone in ("config.json5", "logs", "SavedData", ".minecraft", ".nijasc-tpm/stats.json", ".nijasc-tpm/console.log"):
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
        # the second account is added later, and written down at its own moments
        for offset, purse in ((900, 1000), (1500, 900)):
            steve.add({"purse": purse, "listed": 0, "sold": 100, "expired": 0, "inventory": 0}, day + offset)
        line = worth.combined([notch, steve])
        self.assertEqual([(point["t"] - day, point["total"]) for point in line],
                         [(0, 150), (600, 160), (900, 160 + 1100), (1200, 180 + 1100), (1500, 180 + 1000)])
        self.assertEqual(line[-1], {"t": day + 1500, "total": 1180, "purse": 1030, "auctions": 150, "inventory": 7})
        self.assertEqual(worth.combined([notch]), notch.samples)
        self.assertEqual(worth.combined([]), [])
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


if __name__ == "__main__":
    unittest.main()

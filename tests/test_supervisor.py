"""The supervisor against a stand-in TPM: every situation it has to handle."""

import asyncio
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402
from support import RunningSupervisor, wait_for  # noqa: E402

from nijasc_tpm import control, settings as settings_mod, supervisor as sup_mod, tpmconfig  # noqa: E402

MSA = ("To sign in, use a web browser to open the page https://www.microsoft.com/link "
       "and use the code %s or visit http://microsoft.com/link?otc=%s")


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.home = support.make_home("sup")
        support.install_fake_tpm(self.home)
        self.discord = support.FakeDiscord()

    def tearDown(self):
        self.discord.close()
        support.cleanup(self.home)

    def configure(self, *runs, settings=None, igns=None, tpm=None, discord=True):
        support.write_scenario(self.home, *runs)
        tpm = dict(tpm or {})
        if discord:
            tpm.setdefault("webhook", self.discord.url)
        return support.configure(self.home, igns=igns, settings=settings, tpm=tpm)

    async def titles(self, count, timeout=10.0):
        await wait_for(lambda: len(self.discord.titles()) >= count, timeout,
                       "%d Discord messages (have %s)" % (count, self.discord.titles()))
        return self.discord.titles()


class LifecycleTests(Base):
    async def test_an_installation_of_an_earlier_version_restarts_every_six_hours_from_now_on(self):
        paths = self.configure("try:Notch; in:Notch; chat")
        # the settings as a version before 2.26 wrote them: every setting is in the file, also the
        # ones nobody chose, and nothing says which defaults it was written with
        kept = json.loads(paths.settings.read_text())
        del kept["_defaults"]
        kept["restart_every"] = "1h"
        paths.settings.write_text(json.dumps(kept))
        with self.assertLogs("nijasc_tpm", level="WARNING") as logged:
            async with RunningSupervisor(paths) as running:
                await running.state(sup_mod.ONLINE)
                self.assertEqual(running.sup.settings.restart_every, 6 * 3600)
                left = running.sup.primary.next_restart_at - time.time()
                self.assertTrue(6 * 3600 - 60 < left <= 6 * 3600, left)
        self.assertEqual(len([line for line in logged.output if "restart_every is 6h now (it was 1h" in line]), 1)
        self.assertEqual(json.loads(paths.settings.read_text())["restart_every"], "6h")
        # the owner sets it back: it stays that way over the next start
        settings_mod.update(paths.settings, {"restart_every": "1h"})
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.ONLINE)
            self.assertEqual(running.sup.settings.restart_every, 3600)

    async def test_login_planned_restart_and_clean_stop(self):
        paths = self.configure("try:Notch; sleep:0.2; in:Notch; chat", settings={"restart_every": "2s"})
        async with RunningSupervisor(paths) as running:
            sup = running.sup
            await running.state(sup_mod.ONLINE)
            self.assertEqual(sup.logged_in, ["Notch"])
            status = control.status  # the same call the CLI makes, through the socket
            reply = await asyncio.get_running_loop().run_in_executor(None, status, paths)
            self.assertEqual(reply["state"], "online")
            self.assertEqual(reply["tpm_version"], "0.0.1")
            self.assertGreater(reply["next_restart_at"], time.time())
            first_pid = reply["tpm_pid"]
            await running.starts(2)
            await running.state(sup_mod.ONLINE)
            self.assertEqual(sup.stats["planned_restarts"], 1)
            self.assertNotEqual(sup.status()["tpm_pid"], first_pid)
            self.assertEqual(sup.failures, 0)
            titles = await self.titles(3)
            self.assertEqual(titles[:3], ["🟢 Online", "🔄 Planned restart", "edit:🔄 Restarted"])
        self.assertEqual(self.discord.titles()[-1], "🛑 Stopped")
        # the child got a real terminal, its own session, the bot folder as HOME, no leaked variables
        for run in support.runs(self.home):
            self.assertTrue(run["tty"] and run["sid_leader"])
            self.assertEqual(run["home"], str(self.home))
            self.assertEqual(run["env_leak"], [])
        self.assertFalse(paths.socket.exists())
        log = paths.console_log.read_text()
        self.assertIn("Notch logged in!", log)
        self.assertNotIn("\x1b", log)
        self.assertEqual(os.stat(paths.console_log).st_mode & 0o777, 0o600)

    async def test_quiet_planned_restarts(self):
        paths = self.configure("try:Notch; in:Notch; chat",
                               settings={"restart_every": "1.5s", "notify_scheduled_restarts": False})
        async with RunningSupervisor(paths) as running:
            await running.starts(3)
            await running.state(sup_mod.ONLINE)
        self.assertEqual(self.discord.titles(), ["🟢 Online", "🛑 Stopped"])

    async def test_crash_is_reported_and_recovered(self):
        paths = self.configure("try:Notch; in:Notch; sleep:0.3; crash:TypeError: boom", "try:Notch; in:Notch; chat")
        async with RunningSupervisor(paths) as running:
            sup = running.sup
            await running.starts(2)
            await running.state(sup_mod.ONLINE)
            self.assertEqual(sup.stats["crashes"], 1)
            self.assertEqual(sup.failures, 1)
            self.assertEqual(sup.last_end["exit_code"], 1)
            titles = await self.titles(3)
            self.assertEqual(titles[:3], ["🟢 Online", "💥 TPM crashed", "🟢 Back online"])
            crash = self.discord.bodies()[1]["embeds"][0]
            self.assertIn("exited with code 1", crash["description"])
            fields = {field["name"]: field["value"] for field in crash["fields"]}
            self.assertIn("TypeError: boom", fields["Error"])
            self.assertIn("Stack trace", fields["Last output"])
            self.assertNotIn(self.discord.url.rsplit("/", 1)[-1], json.dumps(self.discord.bodies()))

    async def test_crash_loop_backs_off_and_alerts_once(self):
        paths = self.configure("try:Notch; crash:broken", settings={"max_backoff": "5s", "ping_on_alert": True},
                               tpm={"discordID": "123456789012345678"})
        async with RunningSupervisor(paths, base_backoff=0.05) as running:
            await running.starts(7, timeout=30)
            self.assertGreaterEqual(running.sup.failures, 6)
            self.assertGreaterEqual(running.sup._backoff(), 1.6)      # doubled every time ...
            running.sup.primary.failures = 40
            self.assertEqual(running.sup._backoff(), 5.0)             # ... up to max_backoff
        titles = self.discord.titles()
        self.assertEqual(titles.count("🚨 TPM keeps failing"), 1)
        loop_alert = next(b for b in self.discord.bodies() if b["embeds"][0]["title"] == "🚨 TPM keeps failing")
        self.assertEqual(loop_alert["content"], "<@123456789012345678>")
        self.assertNotIn("🟢 Online", titles)

    async def test_signal_exit_is_described(self):
        paths = self.configure("try:Notch; in:Notch; hang", "try:Notch; in:Notch; chat")
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.ONLINE)
            os.kill(running.sup.status()["tpm_pid"], signal.SIGKILL)
            await running.starts(2)
            self.assertEqual(running.sup.last_end["signal"], signal.SIGKILL)
            await self.titles(2)
            self.assertIn("was killed by SIGKILL", self.discord.bodies()[1]["embeds"][0]["description"])

    async def test_missing_program_is_a_failure_not_a_crash_of_ours(self):
        paths = self.configure("hang", settings={"command": "/nonexistent/tpm-binary"})
        async with RunningSupervisor(paths) as running:
            await running.starts(2)
            self.assertIn(running.sup.last_end["exit_code"], (126, 127))


class KickTests(Base):
    async def test_generic_kick_reconnects(self):
        paths = self.configure("try:Notch; in:Notch; sleep:0.3; kick:Notch:Server closed; hang", "try:Notch; in:Notch; chat")
        async with RunningSupervisor(paths) as running:
            await running.starts(2)
            await running.state(sup_mod.ONLINE)
            self.assertEqual(running.sup.stats["kicks"], 1)
            self.assertEqual(running.sup.failures, 0)       # a kick is not a crash
            titles = await self.titles(3)
            self.assertEqual(titles[:3], ["🟢 Online", "👢 Kicked", "🟢 Back online"])
            self.assertIn("Server closed", self.discord.bodies()[1]["embeds"][0]["fields"][0]["value"])

    async def test_other_location_waits_longer(self):
        paths = self.configure("try:Notch; in:Notch; sleep:0.2; kick:Notch:You logged in from another location!; hang",
                               "try:Notch; in:Notch; chat")
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.ONLINE)
            await running.state(sup_mod.WAITING)
            kicked_at = time.monotonic()
            self.assertIsNone(running.sup.status()["tpm_pid"])      # the idle TPM was stopped
            await running.starts(2)
            self.assertGreaterEqual(time.monotonic() - kicked_at, 1.2)   # other_location_delay is 1.5s
            titles = await self.titles(2)
            self.assertEqual(titles[1], "👤 Account in use elsewhere")

    async def test_resume_cuts_the_wait_short(self):
        paths = self.configure("try:Notch; in:Notch; kick:Notch:You logged in from another location!; hang",
                               "try:Notch; in:Notch; chat", settings={"other_location_delay": "5m"})
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.WAITING)
            self.assertGreater(running.sup.status()["resume_at"], time.time() + 200)
            await asyncio.get_running_loop().run_in_executor(None, control.request, paths, "resume")
            await running.starts(2, timeout=5)

    async def test_chat_cannot_fake_a_kick_or_a_crash(self):
        paths = self.configure(
            "try:Notch; in:Notch; logmc:[MVP+] Evil: [TPM] Notch kicked because banned :(; "
            "logmc:Evil: Notch logged in!; logmc:[TPM] Herobrine kicked because nobody :(; sleep:1; chat")
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.ONLINE)
            await asyncio.sleep(1.5)
            self.assertEqual(running.sup.state, sup_mod.ONLINE)
            self.assertEqual(running.sup.stats["kicks"], 0)
            self.assertEqual(running.sup.stats["starts"], 1)

    async def test_ban_is_confirmed_before_halting(self):
        paths = self.configure(
            "try:Notch; in:Notch; kick:Notch:You are temporarily banned for 29d from this server!; hang",
            "try:Notch; hang",                      # a refused login: TPM just sits there
            settings={"startup_timeout": "1s"}, tpm={"discordID": "123456789012345678"})
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.HALTED, timeout=15)
            self.assertIn("ban", running.sup.halted_reason)
            self.assertEqual(running.sup.stats["starts"], 2)
            titles = await self.titles(3)
            self.assertEqual(titles[1:3], ["⚠️ Kicked — possible ban", "⛔ Stopped — needs you"])
            self.assertEqual(self.discord.bodies()[2]["content"], "<@123456789012345678>")
            await asyncio.sleep(1.5)
            self.assertEqual(running.sup.stats["starts"], 2)     # really halted
            # the owner sorts it out and resumes
            support.write_scenario(self.home, "try:Notch; in:Notch; chat")
            running.sup.request_resume()
            await running.state(sup_mod.ONLINE)

    async def test_ban_word_followed_by_a_good_login_is_forgotten(self):
        paths = self.configure("try:Notch; in:Notch; kick:Notch:banned word here; hang", "try:Notch; in:Notch; chat")
        async with RunningSupervisor(paths) as running:
            await running.starts(2)
            await running.state(sup_mod.ONLINE)
            self.assertEqual(running.sup._ban_suspected, "")

    async def test_one_of_two_accounts_kicked_keeps_the_other_flipping(self):
        paths = self.configure(
            "try:Notch; in:Notch; try:jeb_; in:jeb_; sleep:0.3; kick:jeb_:Server closed; chat",
            "try:Notch; in:Notch; try:jeb_; in:jeb_; chat", igns=["Notch", "jeb_"],
            settings={"kick_restart_delay": "1.5s"})
        async with RunningSupervisor(paths) as running:
            await wait_for(lambda: running.sup.stats["kicks"] == 1, 10, "the kick")
            self.assertEqual(running.sup.logged_in, ["Notch"])
            self.assertEqual(running.sup.state, sup_mod.ONLINE)       # still running for Notch
            self.assertIsNotNone(running.sup.status()["tpm_pid"])
            await running.starts(2, timeout=8)
            await wait_for(lambda: running.sup.logged_in == ["Notch", "jeb_"], 8, "both accounts back")


TOO_OLD = "You must be using Minecraft Version 26.1 or later to play SkyBlock!"


class OutdatedTests(Base):
    """Hypixel refusing TPM's Minecraft version: restarting cannot help."""

    async def test_tpm_is_stopped_and_the_owner_is_told_once(self):
        paths = self.configure("try:Notch; in:Notch; sleep:0.3; logmc:%s; sleep:0.3; logmc:%s; chat" % (TOO_OLD, TOO_OLD),
                               tpm={"discordID": "123456789012345678"})
        async with RunningSupervisor(paths) as running:
            sup = running.sup
            await running.state(sup_mod.HALTED)
            self.assertEqual(sup.outdated["needs"], "26.1")
            self.assertEqual(sup.outdated["tpm"], "0.0.1")
            self.assertFalse(sup.outdated["auto"])                    # automatic TPM updates are off in this test
            self.assertIn("Minecraft 26.1 or later", sup.halted_reason)
            self.assertIn("nijasc-tpm update", sup.halted_reason)
            self.assertIsNone(sup.status()["tpm_pid"])                  # not left idling in the lobby
            self.assertEqual(sup.status()["last_end"]["kind"], "outdated")
            titles = await self.titles(2)
            self.assertEqual(titles[:2], ["🟢 Online", "📦 TPM is too old for Hypixel"])
            body = self.discord.bodies()[1]
            self.assertEqual(body["content"], "<@123456789012345678>")
            self.assertIn("Minecraft 26.1 or later", body["embeds"][0]["description"])
            await asyncio.sleep(1.2)
            self.assertEqual(sup.stats["starts"], 1)                  # no restart loop
            self.assertEqual((sup.stats["crashes"], sup.stats["kicks"], sup.failures), (0, 0, 0))
            self.assertEqual(len(self.discord.titles()), 2)
            # the owner tries again by hand; nothing changed, so it stops again
            sup.request_resume()
            await running.starts(2)
            await running.state(sup_mod.HALTED)
            self.assertEqual(sup.outdated["needs"], "26.1")

    async def test_the_same_sentence_as_a_kick_reason(self):
        paths = self.configure("try:Notch; in:Notch; kick:Notch:%s; hang" % TOO_OLD)
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.HALTED)
            self.assertEqual(running.sup.outdated["needs"], "26.1")
            self.assertEqual(running.sup.stats["kicks"], 0)
            self.assertNotIn("👢 Kicked", self.discord.titles())

    async def test_with_several_accounts_tpm_names_the_account(self):
        paths = self.configure("try:Notch; in:Notch; try:jeb_; in:jeb_; logmc:jeb_: %s; chat" % TOO_OLD,
                               igns=["Notch", "jeb_"])
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.HALTED)
            self.assertEqual(running.sup.outdated["needs"], "26.1")

    async def test_other_players_cannot_stop_the_bot_with_it(self):
        paths = self.configure(
            "print:%s; try:Notch; in:Notch; logmc:Evil: %s; logmc:[MVP+] Evil: %s; logmc:Herobrine: %s; sleep:1; chat"
            % (TOO_OLD, TOO_OLD, TOO_OLD, TOO_OLD))                      # also: said before anyone logged in
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.ONLINE)
            await asyncio.sleep(1.5)
            self.assertEqual(running.sup.state, sup_mod.ONLINE)
            self.assertIsNone(running.sup.outdated)
            self.assertEqual(running.sup.stats["starts"], 1)

    async def test_a_new_tpm_release_is_picked_up_by_itself(self):
        github = support.FakeGitHub()
        github.version = "0.0.1"                                         # nothing newer yet
        self.addCleanup(github.close)
        paths = self.configure("try:Notch; in:Notch; logmc:%s; chat" % TOO_OLD, "try:Notch; in:Notch; chat",
                               settings={"auto_update": True})
        with support.env(NIJASC_TPM_RELEASE_API=github.api):
            async with RunningSupervisor(paths, outdated_check_every=0.3) as running:
                sup = running.sup
                await running.state(sup_mod.HALTED)
                self.assertTrue(sup.outdated["auto"])
                self.assertIn("Waiting for a TPM update", sup.halted_reason)
                await wait_for(lambda: sup.outdated and sup.outdated["checked_at"], 5, "a look at GitHub")
                self.assertEqual(sup.stats["starts"], 1)                 # the same version is not tried again
                github.version = "0.0.2"
                await running.state(sup_mod.ONLINE, timeout=15)
                self.assertEqual(sup.tpm_version, "0.0.2")
                self.assertIsNone(sup.outdated)
                self.assertEqual(sup.halted_reason, "")
                self.assertIn("⬆️ TPM updated", self.discord.titles())

    async def test_pause_clears_it(self):
        paths = self.configure("try:Notch; in:Notch; logmc:%s; chat" % TOO_OLD, "try:Notch; in:Notch; chat")
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.HALTED)
            running.sup.request_pause(None)
            await running.state(sup_mod.PAUSED)
            self.assertIsNone(running.sup.outdated)
            running.sup.request_resume()
            await running.state(sup_mod.ONLINE)


class CoflnetTests(Base):
    LINK = "https://sky.coflnet.com/authmod?mcid=Notch&conId=W25BxWMljQVrwAKc%2bEv0Zk8%3d"

    async def test_sign_in_link_is_offered_and_goes_away_after_signing_in(self):
        paths = self.configure(
            "try:Notch; in:Notch; logmc:[TPM] Started cofl connection!; "
            "logmc:[Coflnet]:  Please click %s to login ; "
            "logmc: Until you do you are using the free version which will make less profit; "
            "logmc:[Chat] evil: [Coflnet]:  Please click https://sky.coflnet.com/authmod?mcid=Evil&conId=x to login; "
            "echo" % self.LINK)
        async with RunningSupervisor(paths) as running:
            sup = running.sup
            await wait_for(lambda: sup.flips.cofl["logins"], 5, "the link")
            cofl = sup.flips.snapshot()["cofl"]
            self.assertEqual([(entry["ign"], entry["url"]) for entry in cofl["logins"]], [("Notch", self.LINK)])
            self.assertIs(cofl["linked"], False)
            # asking for a fresh link types Coflnet's command into TPM
            await wait_for(lambda: "ready for input" in paths.console_log.read_text(), 5, "the echo loop")
            self.assertTrue(sup.request_cofl_login())
            await wait_for(lambda: "got: /cofl login" in paths.console_log.read_text(), 5, "the command")
            sup._emit("[Coflnet]: You connected from an unknown account. Please verify that you are indeed Notch "
                      "by bidding 297 on a random auction. Alternative create one ending in 297")
            self.assertEqual(sup.flips.cofl["verify"]["amount"], "297")
            sup._emit("[Coflnet]: Hello Notch (jan*************@****l.com)")
            self.assertEqual(sup.flips.cofl["logins"], [])
            self.assertIs(sup.flips.cofl["linked"], True)

    async def test_no_link_can_be_asked_for_while_tpm_is_down(self):
        paths = self.configure("try:Notch; in:Notch; chat")
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.ONLINE)
            running.sup.request_pause(None)
            await running.state(sup_mod.PAUSED)
            self.assertFalse(running.sup.request_cofl_login())


class SelfUpdateHintTests(Base):
    """TPM and nijasc-tpm are released together: a newer TPM means a newer nijasc-tpm."""

    def setUp(self):
        super().setUp()
        self.releases = support.FakeReleases()
        self._env = support.env(NIJASC_TPM_SELF_API=self.releases.api, NIJASC_TPM_SELF_MODE=sup_mod.selfupdate.MANUAL)
        self._env.__enter__()

    def tearDown(self):
        self._env.__exit__(None, None, None)
        self.releases.close()
        super().tearDown()

    async def test_a_newer_tpm_makes_it_look_at_once(self):
        support.install_fake_tpm(self.home, "99.1.0")
        self.releases.add("99.1.0", "### Features\n\n* something new")
        paths = self.configure("try:Notch; in:Notch; chat", settings={"check_for_updates": True})
        # the regular check is an hour away: only the hint can find the release
        async with RunningSupervisor(paths, self_check_delay=3600.0) as running:
            sup = running.sup
            await wait_for(lambda: sup.update["available"], 5, "the update to be noticed")
            self.assertEqual((sup.update["latest"], sup.tpm_version), ("99.1.0", "99.1.0"))
            calls = self.releases.api_calls
            sup._hint_self_update("99.1.0")                       # known by now: not asked again
            await asyncio.sleep(0.2)
            self.assertEqual(self.releases.api_calls, calls)

    async def test_note_from_the_version_before_makes_it_fetch_tpm_on_its_first_start(self):
        paths = self.configure("try:Notch; in:Notch; chat")
        paths.tpm_update_wanted.write_text("1\n")
        sup = sup_mod.Supervisor(paths, echo=False)
        self.assertTrue(sup._force_update)
        self.assertFalse(paths.tpm_update_wanted.exists())                 # read once
        self.assertFalse(sup_mod.Supervisor(paths, echo=False)._force_update)

    async def test_no_hint_from_an_older_or_foreign_tpm_or_when_switched_off(self):
        self.releases.add("99.1.0", "### Features\n\n* something new")
        paths = self.configure("try:Notch; in:Notch; chat", settings={"check_for_updates": True})
        async with RunningSupervisor(paths, self_check_delay=3600.0) as running:
            sup = running.sup
            await running.state(sup_mod.ONLINE)
            for version in ("0.0.1", sup_mod.__version__, "custom command", "", "1.2.3-beta"):
                sup._hint_self_update(version)
            await asyncio.sleep(0.3)
            self.assertEqual((self.releases.api_calls, sup.update["available"]), (0, False))
            sup.settings.values["check_for_updates"] = False
            sup._hint_self_update("99.1.0")
            await asyncio.sleep(0.3)
            self.assertEqual(self.releases.api_calls, 0)

    async def test_a_check_that_blows_up_does_not_stop_later_checks(self):
        paths = self.configure("try:Notch; in:Notch; chat", settings={"check_for_updates": True})
        async with RunningSupervisor(paths, self_check_delay=0.05, self_check_every=0.2) as running:
            sup = running.sup
            original = sup_mod.selfupdate.check
            calls = []

            def broken(*args, **kwargs):
                calls.append(1)
                if len(calls) == 1:
                    raise RuntimeError("unexpected")
                return original(*args, **kwargs)

            sup_mod.selfupdate.check = broken
            try:
                await wait_for(lambda: len(calls) >= 1, 5, "the first check")
                await wait_for(lambda: "unexpectedly" in sup.update["check_error"], 5, "the problem to be noted")
                self.releases.add("99.2.0", "### Features\n\n* later")
                await wait_for(lambda: sup.update["available"], 5, "the next check")
                self.assertEqual((sup.update["latest"], sup.update["check_error"]), ("99.2.0", ""))
            finally:
                sup_mod.selfupdate.check = original


class ItemsTests(Base):
    """Purse, inventory and auctions (what TPM writes down) and what the dashboard can ask for."""

    async def test_flip_details_reach_the_statistics_and_stay_out_of_the_console(self):
        auction = "a" * 32
        paths = self.configure("try:Notch; in:Notch; logmc:[TPM] Flip bought tag=HYPERION auction=%s price=900 target=1200 profit=250; "
                               "logmc:You purchased Hyperion for 900 coins!; chat" % auction)
        async with RunningSupervisor(paths) as running:
            sup = running.sup
            await wait_for(lambda: sup.flips.recent, 5, "the purchase")
            entry = sup.flips.snapshot()["recent"][0]
            self.assertEqual((entry["item"], entry["tag"], entry["auction"], entry["target"], entry["profit"]),
                             ("Hyperion", "HYPERION", auction, 1200, 250))
            self.assertNotIn("Flip bought", "\n".join(sup.recent_lines()))
            self.assertNotIn("Flip bought", paths.console_log.read_text())
            self.assertIn("You purchased Hyperion", paths.console_log.read_text())

    async def test_purse_worth_and_requests(self):
        paths = self.configure("try:Notch; in:Notch; echo")
        async with RunningSupervisor(paths) as running:
            sup = running.sup
            await running.state(sup_mod.ONLINE)
            # an older TPM writes nothing: no numbers instead of wrong ones
            self.assertIsNone(sup.status()["money"])
            self.assertIsNone(sup.status()["cofl_settings"])
            self.assertEqual(sup.items_view()["accounts"], [])
            with self.assertRaisesRegex(sup_mod.Refused, "no data for that account"):
                sup.items_action("refresh", "Notch")

            support.write_panel(paths, "Notch")
            view = sup.items_view()
            self.assertTrue(view["running"])
            self.assertEqual([account["name"] for account in view["accounts"]], ["Notch"])
            status = sup.status()
            self.assertEqual((status["money"]["purse"], status["money"]["listed"], status["money"]["total"]),
                             (87322384, 1250000, view["accounts"][0]["totals"]["total"]))
            self.assertEqual(status["cofl_settings"]["main"]["minProfit"], 500000)
            json.dumps(status, allow_nan=False)

            await wait_for(lambda: "ready for input" in paths.console_log.read_text(), 5, "the echo loop")
            self.assertEqual(sup.items_action("refresh", "Notch"), "Looking at the auction house")
            await wait_for(lambda: "got: Notch /nt refresh" in paths.console_log.read_text(), 5, "the refresh")
            with self.assertRaisesRegex(sup_mod.Refused, "One thing at a time"):
                sup.items_action("relist", "Notch")
            sup._panel_asked.clear()
            sup.items_action("relist", "Notch")
            await wait_for(lambda: "got: Notch /nt relist" in paths.console_log.read_text(), 5, "the relist")
            sup._panel_asked.clear()
            # only what is in the data and free to sell is passed on, whatever was sent
            sup.items_action("sell", "Notch", ["12:cccc1111", "9:aaaa1111", "44:SKYBLOCK", "9:aaaa1111 /cofl logout", 7])
            await wait_for(lambda: "got: Notch /nt sell 9:aaaa1111 12:cccc1111" in paths.console_log.read_text(), 5, "the sale")
            self.assertNotIn("logout", paths.console_log.read_text())

            sup._panel_asked.clear()
            self.assertEqual(sup.items_action("cut", "Notch", "dddd1111"), "Taking the auction back to list it cheaper")
            await wait_for(lambda: "got: Notch /nt cut dddd1111" in paths.console_log.read_text(), 5, "the cut")

            for action, account, items, why in [
                    ("cut", "Notch", "eeee1111", "not running any more"),          # sold: nothing to cut
                    ("cut", "Notch", "dddd1111 /cofl logout", "not running any more"),
                    ("cut", "Notch", None, "not running any more"),
                    ("format", "Notch", None, "Unknown action"),
                    ("refresh", "Evil", None, "no data for that account"),
                    ("refresh", "../Notch", None, "no data for that account"),
                    ("sell", "Notch", ["10:ENCHANTE"], "None of the chosen items"),
                    ("sell", "Notch", "everything", "None of the chosen items"),
                    ("sell", "Notch", None, "None of the chosen items")]:
                sup._panel_asked.clear()
                with self.assertRaisesRegex(sup_mod.Refused, why, msg=(action, account, items)):
                    sup.items_action(action, account, items)

            # nothing has expired: there is nothing to relist
            sup._panel_asked.clear()
            data = support.panel_data()
            data["auctions"]["items"] = data["auctions"]["items"][:2]
            support.write_panel(paths, "Notch", auctions=data["auctions"])
            with self.assertRaisesRegex(sup_mod.Refused, "No expired auctions"):
                sup.items_action("relist", "Notch")
            # the bot stopped writing: it is not asked to do anything
            support.write_panel(paths, "Notch", at=time.time() - 600)
            with self.assertRaisesRegex(sup_mod.Refused, "not online"):
                sup.items_action("refresh", "Notch")
            self.assertFalse(sup.items_view()["accounts"][0]["live"])
            # and neither is a TPM that is not running
            support.write_panel(paths, "Notch")
            sup.request_pause(None)
            await running.state(sup_mod.PAUSED)
            with self.assertRaisesRegex(sup_mod.Refused, "not online"):
                sup.items_action("refresh", "Notch")
            self.assertFalse(sup.items_view()["running"])

    async def test_worth_is_written_down_only_when_the_number_can_be_trusted(self):
        paths = self.configure("try:Notch; in:Notch; echo")
        async with RunningSupervisor(paths, worth_every=3600.0) as running:
            sup = running.sup
            await running.state(sup_mod.ONLINE)
            self.assertFalse(sup.sample_worth())                                    # TPM wrote nothing yet
            data = support.panel_data()
            # the purse and the auction house are read one after the other. Until both are, the sum
            # is too low by what is missing, and is not written down
            support.write_panel(paths, "Notch", purse=None)
            self.assertFalse(sup.sample_worth())
            support.write_panel(paths, "Notch", auctions=None)
            self.assertEqual(sup.items_view()["totals"]["total"], 87322384)         # shown as far as it is known ...
            self.assertFalse(sup.sample_worth())                                    # ... but not kept
            self.assertEqual(sup.worth.samples, [])
            support.write_panel(paths, "Notch")
            self.assertTrue(sup.sample_worth())
            total = sup.items_view()["totals"]["total"]
            self.assertEqual(total, 87322384 + 1250000 + 900000 + 2000000)          # purse and auctions, not the inventory
            self.assertEqual(sup.worth.samples[-1]["total"], total)
            self.assertEqual(sup.worth.samples[-1]["purse"], 87322384)
            self.assertEqual(sup.worth.samples[-1]["auctions"], 1250000 + 900000 + 2000000)
            self.assertEqual(sup.worth.samples[-1]["inventory"], 880000000)         # kept next to it
            self.assertFalse(sup.sample_worth())                                    # not again within ten minutes
            self.assertTrue(sup.sample_worth(time.time() + 601))
            self.assertEqual(len(json.loads((paths.runtime / "worth.json").read_text())["samples"]), 2)
            # a bot that is not online adds nothing: its file says what was, not what is
            support.write_panel(paths, "Notch", at=time.time() - 600, inventory=data["inventory"])
            self.assertFalse(sup.sample_worth(time.time() + 7200))

    async def test_a_look_that_fell_between_two_halves_of_a_change_is_not_written_down(self):
        paths = self.configure("try:Notch; in:Notch; echo")
        sale = {"slot": 10, "kind": "diamond_sword", "name": "Hyperion", "color": "6", "count": 1, "tag": "HYPERION", "icon": "HYPERION",
                "uuid": "aaaa1111-2222", "status": "sold", "price": 60_000_000, "bin": True, "ends": None, "buyer": "Someone"}
        empty = {"at": int(time.time()), "items": []}
        async with RunningSupervisor(paths, worth_every=3600.0) as running:
            sup = running.sup
            await running.state(sup_mod.ONLINE)
            # every minute a look; a sample is made of three of them
            support.write_panel(paths, "Notch", purse=40_000_000, inventory=empty, auctions={"at": int(time.time()), "items": [sale]})
            self.assertFalse(sup.steady_worth())
            # the sale was collected: for a moment it is off the list and not in the purse yet
            support.write_panel(paths, "Notch", purse=40_000_000, inventory=empty, auctions=empty)
            self.assertFalse(sup.steady_worth())
            self.assertEqual(sup.items_view()["totals"]["total"], 40_000_000)
            support.write_panel(paths, "Notch", purse=99_400_000, inventory=empty, auctions=empty)
            self.assertTrue(sup.steady_worth())
            self.assertEqual([sample["total"] for sample in sup.worth.samples], [99_400_000])      # the middle one of the three
            # a bot that is away starts the three looks over
            support.write_panel(paths, "Notch", purse=None)
            self.assertFalse(sup.steady_worth(time.time() + 700))
            support.write_panel(paths, "Notch", purse=99_400_000, inventory=empty, auctions=empty)
            self.assertFalse(sup.steady_worth(time.time() + 700))
            self.assertFalse(sup.steady_worth(time.time() + 700))
            self.assertTrue(sup.steady_worth(time.time() + 700))
            self.assertEqual(len(sup.worth.samples), 2)

    async def test_a_coflnet_session_tpm_made_up_itself_stays_out_of_the_console(self):
        # TPM starts without a session, makes one up and writes it into its config. The scheduler
        # read the config before that.
        paths = self.configure("sleep:0.6; try:Notch; in:Notch; echo", tpm={"session": ""})
        made_up = "made-up-by-tpm-0123456789abcdef"
        async with RunningSupervisor(paths) as running:
            sup = running.sup
            config = tpmconfig.read(paths.tpm_config)
            tpmconfig.write(paths.tpm_config, dict(config, session=made_up))
            await running.state(sup_mod.ONLINE)
            await wait_for(lambda: any("ready for input" in line for line in sup.recent_lines()), 5, "the echo loop")
            sup.write_input("my session is %s" % made_up)
            await wait_for(lambda: any("my session is" in line for line in sup.recent_lines()), 5, "the echo")
            self.assertNotIn(made_up, "\n".join(sup.recent_lines()))
            self.assertNotIn(made_up, (paths.console_log.read_text() if paths.console_log.exists() else ""))
            self.assertEqual(sup.expected, ["Notch"])                                # nothing else of the file was taken over

    async def test_accounts_that_log_in_with_a_token_are_found_by_their_file(self):
        paths = self.configure("try:Notch; in:Notch; echo", igns=["x" * 40])
        async with RunningSupervisor(paths) as running:
            sup = running.sup
            await wait_for(lambda: "Notch" in sup.logged_in, 5, "the login")
            support.write_panel(paths, "Notch")
            support.write_panel(paths, "jeb_", purse=5)
            (paths.saved_data / "panel-..json").write_text("{}")
            (paths.saved_data / "other.json").write_text("{}")
            self.assertEqual(sorted(account["name"] for account in sup.items_view()["accounts"]), ["Notch", "jeb_"])


class NetworkTests(Base):
    """Speed measurements for the dashboard's Network tab."""

    def start(self, paths, **tunables):
        running = RunningSupervisor(paths, **tunables)
        running.sup.net.interval = 0.2
        return running

    async def test_samples_are_taken_and_tpm_statistics_stay_out_of_the_console(self):
        minecraft, tcp = support.FakeMinecraft(), support.FakeTcp()
        self.addCleanup(minecraft.close)
        self.addCleanup(tcp.close)
        paths = self.configure(
            "try:Notch; in:Notch; stats:Notch:19.75:6; logmc:[TPM] Auction bought in 91ms; "
            "logmc:[MVP+] Evil: [TPM] Stats Notch tps=1 lag=9999; chat", settings={"network_checks": True})
        with support.env(NIJASC_TPM_PING_TARGET=minecraft.target, NIJASC_TPM_COFL_TARGET=tcp.target):
            async with self.start(paths) as running:
                sup = running.sup
                await running.state(sup_mod.ONLINE)
                await wait_for(lambda: any(sample["tps"] for sample in sup.net.recent), 10, "a sample with TPS")
                sample = next(sample for sample in sup.net.recent if sample["tps"])
                self.assertEqual((sample["tps"], sample["lag"], sample["buy"]), (19.75, 6.0, 91.0))
                await wait_for(lambda: any(sample["cpu"] is not None for sample in sup.net.recent), 10, "CPU use")
                # the memory TPM holds, in MB: the stand-in is a small program, and it is not nothing
                held = [sample["mem"] for sample in sup.net.recent if sample["mem"] is not None]
                self.assertTrue(held and all(1 < value < 500 for value in held), held)
                self.assertIn("MB of memory", sup.network_view()["verdict"]["areas"]["client"]["text"])
                self.assertTrue(all(sample["hypixel"] is not None for sample in sup.net.recent))
                view = sup.network_view()
                self.assertTrue(view["enabled"])
                self.assertEqual(view["verdict"]["areas"]["server"]["value"], "19.8 TPS")
                self.assertEqual(view["verdict"]["areas"]["connection"]["status"], "good")
                shown = "\n".join(sup.recent_lines())
                self.assertNotIn("Stats Notch tps=19.75", shown)                  # machine data, not for reading
                self.assertIn("Evil: [TPM] Stats Notch tps=1", shown)             # chat stays chat
                self.assertNotIn("tps=19.75", paths.console_log.read_text())
        self.assertTrue((paths.runtime / "network.json").exists() or not sup.net.buckets)

    async def test_statistics_lines_count_as_a_sign_of_life(self):
        runs = "try:Notch; in:Notch; " + "stats:Notch:20:1; sleep:0.4; " * 8 + "hang"
        paths = self.configure(runs, settings={"stall_timeout": "1s"})
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.ONLINE)
            await asyncio.sleep(2.2)
            self.assertEqual(running.sup.stats["starts"], 1)                      # not taken for frozen
            await running.starts(2, timeout=8)                                    # ... until it really is

    async def test_coflnet_is_asked_for_its_own_figures(self):
        paths = self.configure("try:Notch; in:Notch; echo", settings={"network_checks": True})
        async with self.start(paths, cofl_ask_after=0.3, cofl_ask_every=30.0) as running:
            await running.state(sup_mod.ONLINE)
            await wait_for(lambda: "got: /cofl delay" in paths.console_log.read_text(), 10, "the questions")
            text = paths.console_log.read_text()
            self.assertEqual((text.count("got: /cofl ping"), text.count("got: /cofl delay")), (1, 1))
            running.sup._emit("[Coflnet]: The time to receive flips is estimated to be 27ms")
            running.sup._emit("[Coflnet]: You are currently not delayed at all")
            await wait_for(lambda: running.sup.net.recent and running.sup.net.recent[-1]["cofl_ping"] == 27.0, 5, "the answer")
            self.assertEqual(running.sup.net.recent[-1]["cofl_delay"], 0.0)
            await asyncio.sleep(1.0)
            self.assertEqual(paths.console_log.read_text().count("got: /cofl ping"), 1)   # not every sample

    async def test_switched_off_means_no_checks_and_no_questions(self):
        minecraft = support.FakeMinecraft()
        self.addCleanup(minecraft.close)
        paths = self.configure("try:Notch; in:Notch; echo", settings={"network_checks": False})
        with support.env(NIJASC_TPM_PING_TARGET=minecraft.target):
            async with self.start(paths, cofl_ask_after=0.1, cofl_ask_every=0.2) as running:
                await running.state(sup_mod.ONLINE)
                await wait_for(lambda: len(running.sup.net.recent) >= 4, 10, "samples")
                self.assertFalse(running.sup.network_view()["enabled"])
                self.assertTrue(all(sample["load"] is not None for sample in running.sup.net.recent))
        self.assertEqual(minecraft.pings, 0)
        self.assertNotIn("/cofl", paths.console_log.read_text())

    async def test_several_accounts_are_not_asked(self):
        # With more than one account TPM wants a prefix in front of every command.
        paths = self.configure("try:Notch; in:Notch; try:jeb_; in:jeb_; echo", igns=["Notch", "jeb_"],
                               settings={"network_checks": True})
        async with self.start(paths, cofl_ask_after=0.1, cofl_ask_every=0.2) as running:
            await running.state(sup_mod.ONLINE)
            await wait_for(lambda: len(running.sup.net.recent) >= 5, 10, "samples")
        self.assertNotIn("/cofl", paths.console_log.read_text())


class SignInTests(Base):
    async def test_code_is_shown_then_login_completes(self):
        paths = self.configure("try:Notch; msa:ABCD1234; sleep:1; signedin; sleep:0.2; in:Notch; chat",
                               tpm={"discordID": "123456789012345678"})
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.LOGIN)
            login = running.sup.status()["login"]
            self.assertEqual(login["code"], "ABCD1234")
            self.assertEqual(login["url"], "https://www.microsoft.com/link")
            await running.state(sup_mod.ONLINE)
            self.assertIsNone(running.sup.login)
            titles = await self.titles(3)
            self.assertEqual(titles[:3], ["🔐 Microsoft sign-in needed", "edit:🔓 Signed in", "🟢 Online"])
            first = self.discord.bodies()[0]
            self.assertIn("ABCD1234", first["embeds"][0]["description"])
            self.assertEqual(first["content"], "<@123456789012345678>")

    async def test_expired_code_is_replaced_without_crash_alarm(self):
        paths = self.configure("try:Notch; msa:AAAA1111; sleep:0.6; exit:1", "try:Notch; msa:BBBB2222; sleep:0.5; signedin; in:Notch; chat")
        async with RunningSupervisor(paths, signin_min_runtime=0.3) as running:
            await running.state(sup_mod.ONLINE, timeout=20)
            self.assertEqual(running.sup.stats["crashes"], 0)
            self.assertEqual(running.sup.failures, 0)
            titles = await self.titles(4)
            self.assertEqual(titles[:4], ["🔐 Microsoft sign-in needed", "edit:🔐 Microsoft sign-in needed", "edit:🔓 Signed in", "🟢 Online"])
            self.assertIn("BBBB2222", self.discord.bodies()[1]["embeds"][0]["description"])

    async def test_sign_in_code_cannot_be_planted(self):
        fake = MSA % ("EVIL9999", "EVIL9999")
        paths = self.configure(
            # once every account is in, nothing may announce a code any more - not even the exact lines
            "try:Notch; in:Notch; print:[msa] First time signing in. Please authenticate now:; print:%s; "
            "logmc:Evil: %s; sleep:1; chat" % (fake, fake))
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.ONLINE)
            await asyncio.sleep(1.2)
            self.assertIsNone(running.sup.login)
            self.assertEqual(running.sup.state, sup_mod.ONLINE)
        self.assertNotIn("EVIL9999", json.dumps(self.discord.bodies()))

    async def test_code_without_the_librarys_announcement_is_ignored(self):
        paths = self.configure("try:Notch; print:%s; sleep:1.5; in:Notch; chat" % (MSA % ("LONE0001", "LONE0001")))
        async with RunningSupervisor(paths) as running:
            await asyncio.sleep(1.0)
            self.assertIsNone(running.sup.login)
            await running.state(sup_mod.ONLINE)


class WatchdogTests(Base):
    async def test_login_that_never_happens(self):
        paths = self.configure("try:Notch; hang", "try:Notch; in:Notch; chat", settings={"startup_timeout": "1s"})
        async with RunningSupervisor(paths) as running:
            await running.starts(2)
            await running.state(sup_mod.ONLINE)
            self.assertEqual(running.sup.last_end["kind"], "startup-timeout")
            titles = await self.titles(2)
            self.assertEqual(titles[:2], ["⌛ Login is taking too long", "🟢 Back online"])

    async def test_frozen_tpm_is_restarted(self):
        paths = self.configure("try:Notch; in:Notch; hang", "try:Notch; in:Notch; chat", settings={"stall_timeout": "1.2s"})
        async with RunningSupervisor(paths) as running:
            await running.starts(2)
            self.assertEqual(running.sup.last_end["kind"], "stalled")
            titles = await self.titles(2)
            self.assertEqual(titles[1], "🧊 TPM looked frozen")

    async def test_quiet_console_but_busy_log_file_is_not_frozen(self):
        paths = self.configure("try:Notch; in:Notch; touchlog:3; hang", settings={"stall_timeout": "1s"})
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.ONLINE)
            await asyncio.sleep(2.4)
            self.assertEqual(running.sup.stats["starts"], 1)        # latest.log kept changing
            await running.starts(2, timeout=8)                       # ... until it stopped too

    async def test_rotation_switches_the_watchdogs_off(self):
        paths = self.configure("try:Notch; hang", settings={"startup_timeout": "1s", "stall_timeout": "1s"},
                               tpm={"autoRotate": {"ign": "12r:12f", "Notch": "12r:12f"}})
        async with RunningSupervisor(paths) as running:
            await asyncio.sleep(2.5)
            self.assertEqual(running.sup.stats["starts"], 1)

    async def test_stubborn_tpm_is_killed_with_everything_it_started(self):
        paths = self.configure("try:Notch; in:Notch; child; stubborn", settings={"stop_timeout": "1s"})
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.ONLINE)
            await wait_for(lambda: "grandchild" in paths.console_log.read_text(), 5, "the grandchild")
            grandchild = int(paths.console_log.read_text().split("grandchild ")[1].split()[0])
            tpm_pid = running.sup.status()["tpm_pid"]
        for pid in (tpm_pid, grandchild):
            with self.assertRaises(ProcessLookupError, msg="process %d survived" % pid):
                os.kill(pid, 0)

    async def test_name_prompt_means_not_set_up(self):
        paths = self.configure("prompt")
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.HALTED)
            self.assertIn("setup", running.sup.halted_reason)
            self.assertIsNone(running.sup.status()["tpm_pid"])

    async def test_leftover_copy_of_our_tpm_is_stopped_first(self):
        paths = self.configure("try:Notch; in:Notch; chat")
        # A real program under TPM's file name inside the bot folder (a copy of bash).
        stray_binary = self.home / "TPM-0.0.0-linux"
        shutil.copy(shutil.which("bash"), str(stray_binary))
        stray = subprocess.Popen([str(stray_binary), "-c", "while true; do sleep 1; done"])
        other = subprocess.Popen(["sleep", "300"])                 # unrelated: must be left alone
        try:
            await asyncio.sleep(0.3)
            self.assertIsNone(stray.poll(), "the stand-in stray did not keep running")
            async with RunningSupervisor(paths) as running:
                await running.state(sup_mod.ONLINE)
                self.assertEqual(stray.wait(timeout=5), -signal.SIGTERM)
                self.assertIsNone(other.poll())
        finally:
            for proc in (stray, other):
                if proc.poll() is None:
                    proc.kill()
                proc.wait()


class GuardTests(Base):
    """A TPM that runs and is still not well is restarted for that. Until 2.25 every TPM was
    restarted once an hour whatever state it was in, which also ended such states; now the
    planned restart comes every six hours, and these are looked for."""

    async def test_online_and_not_able_to_flip_is_restarted(self):
        # the first run never gets to where it flips; the second one does
        paths = self.configure("try:Notch; in:Notch; logmc:[TPM] Flipping Notch off; chat",
                               "try:Notch; in:Notch; logmc:[TPM] Flipping Notch on; chat",
                               settings={"idle_timeout": "1s"})
        with self.assertLogs("nijasc_tpm", level="WARNING") as logged:
            async with RunningSupervisor(paths) as running:
                sup = running.sup
                await running.starts(2)
                await running.state(sup_mod.ONLINE)
                self.assertEqual(sup.last_end["kind"], "idle")
                # it ran and was not well: that is no crash, and no failure of a start
                self.assertEqual((sup.stats["crashes"], sup.stats["planned_restarts"], sup.primary.failures), (0, 0, 0))
                await wait_for(lambda: sup.primary.clock.flipping, 5, "the second run flipping")
                await asyncio.sleep(2.5)
                self.assertEqual(sup.stats["starts"], 2)                 # it flips: nothing more happens
                titles = await self.titles(3)
        self.assertEqual(titles[:3], ["🟢 Online", "💤 TPM was not flipping", "🟢 Back online"])
        said = [request["body"]["embeds"][0]["description"] for request in self.discord.requests if request.get("body")]
        self.assertIn("could not flip for 1s", said[1])
        self.assertIn("at most every 1h", said[1])
        self.assertIn("is flipping again after a restart", said[2])
        self.assertTrue(any("TPM was online and could not flip for" in line for line in logged.output))

    async def test_it_flips_then_stops_flipping(self):
        paths = self.configure("try:Notch; in:Notch; logmc:[TPM] Flipping Notch on; sleep:2; logmc:[TPM] Flipping Notch off; chat",
                               "try:Notch; in:Notch; logmc:[TPM] Flipping Notch on; chat", settings={"idle_timeout": "1.5s"})
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.ONLINE)
            await asyncio.sleep(1.8)
            self.assertEqual(running.sup.stats["starts"], 1)             # the time it flipped does not count
            await running.starts(2, timeout=8)
            self.assertEqual(running.sup.last_end["kind"], "idle")

    async def test_a_restart_that_does_not_help_is_not_repeated_right_away(self):
        # never connected to Coflnet, never says that it flips: every run is the same
        paths = self.configure("try:Notch; in:Notch; chat", settings={"idle_timeout": "1s"})
        async with RunningSupervisor(paths, guard_every=5.0) as running:
            await running.starts(2)
            again = time.monotonic()
            await running.state(sup_mod.ONLINE)
            await asyncio.sleep(2.5)
            self.assertEqual(running.sup.stats["starts"], 2)             # not flipping for longer than a second again, and left alone
            await running.starts(3, timeout=10)                          # ... until that long after the restart before
            self.assertGreaterEqual(time.monotonic() - again, 3.5)
            self.assertEqual((running.sup.stats["crashes"], running.sup.primary.failures), (0, 0))

    async def test_a_bot_that_does_not_flip_for_a_reason_a_restart_cannot_change_is_left_alone(self):
        for what, panel in (("on hold", {"hold": True}), ("without a booster cookie", {"cookie": {"active": False}})):
            paths = self.configure("try:Notch; in:Notch; logmc:[TPM] Flipping Notch off; chat", settings={"idle_timeout": "1s"})
            support.write_panel(paths, "Notch", **panel)
            async with RunningSupervisor(paths) as running:
                await running.state(sup_mod.ONLINE)
                await asyncio.sleep(2.5)
                self.assertEqual(running.sup.stats["starts"], 1, what)
                # the reason is gone and it still does not flip: now something is wrong
                support.write_panel(paths, "Notch")
                running.sup.primary._panel_cache = None
                await running.starts(2, timeout=8)
                self.assertEqual(running.sup.last_end["kind"], "idle", what)
        # a cookie nothing is known about yet is no reason, and neither is one that is active
        instance_reasons = []
        for panel in ({"cookie": {"active": None}}, {"cookie": {"active": True, "ends": int(time.time()) + 3600}}, {}):
            paths = self.configure("try:Notch; in:Notch; chat")
            support.write_panel(paths, "Notch", **panel)
            async with RunningSupervisor(paths) as running:
                await running.state(sup_mod.ONLINE)
                instance_reasons.append(running.sup.primary._idle_for_a_reason())
        self.assertEqual(instance_reasons, [False, False, False])

    async def test_a_tpm_whose_memory_passed_the_limit_is_restarted_once_it_ran_for_an_hour(self):
        # 1 MB: any program holds more. "An hour" is two seconds here.
        flipping = "try:Notch; in:Notch; logmc:[TPM] Flipping Notch on; chat"
        paths = self.configure(flipping, settings={"memory_limit": 1})
        with self.assertLogs("nijasc_tpm", level="WARNING") as logged:
            async with RunningSupervisor(paths, guard_every=2.0) as running:
                sup = running.sup
                await running.state(sup_mod.ONLINE)
                started = time.monotonic()
                await asyncio.sleep(1.2)
                self.assertEqual(sup.stats["starts"], 1)                 # over the limit from the first moment, and left alone
                await running.starts(2, timeout=8)
                self.assertGreaterEqual(time.monotonic() - started, 1.5)
                self.assertEqual(sup.last_end["kind"], "memory")
                self.assertEqual((sup.stats["crashes"], sup.stats["planned_restarts"], sup.primary.failures), (0, 0, 0))
                await running.state(sup_mod.ONLINE)
                titles = await self.titles(3)
        self.assertEqual(titles[:3], ["🟢 Online", "📈 TPM used a lot of memory", "🟢 Back online"])
        said = [request["body"]["embeds"][0]["description"] for request in self.discord.requests if request.get("body")][1]
        self.assertRegex(said, r"^TPM held \d+ MB of memory after \ds of running; the limit is 1 MB\.")
        self.assertTrue(any("MB of memory after" in line and "the limit is 1 MB" in line for line in logged.output))

    async def test_memory_that_is_within_the_limit_or_has_none_sets_nothing_off(self):
        flipping = "try:Notch; in:Notch; logmc:[TPM] Flipping Notch on; chat"
        for what, settings, tunables in (
            ("a limit far above", {"memory_limit": 100000}, {"guard_every": 0.5}),
            ("no limit", {"memory_limit": 0}, {"guard_every": 0.5}),
            ("the limit that is the default", {}, {"guard_every": 0.5}),
            ("over the limit, and not running for an hour yet", {"memory_limit": 1}, {}),
        ):
            paths = self.configure(flipping, settings=settings)
            async with RunningSupervisor(paths, **tunables) as running:
                await running.state(sup_mod.ONLINE)
                await asyncio.sleep(2.2)
                self.assertEqual(running.sup.stats["starts"], 1, what)

    async def test_what_does_not_set_it_off(self):
        for what, scenario, settings, tpm in (
            ("switched off", "try:Notch; in:Notch; logmc:[TPM] Flipping Notch off; chat", {"idle_timeout": "off"}, None),
            # accounts that take turns (autoRotate): one that rests is exactly "online and not flipping"
            ("accounts that take turns", "try:Notch; in:Notch; logmc:[TPM] Flipping Notch off; chat", {"idle_timeout": "1s"},
             {"autoRotate": {"ign": "12r:12f", "Notch": "12r:12f"}}),
            # a TPM that does not say whether it flips: connected to Coflnet is taken for flipping
            ("an older TPM", "try:Notch; in:Notch; logmc:[TPM] Started cofl connection!; chat", {"idle_timeout": "1s"}, None),
            # still signing in: that has a watchdog of its own
            ("not logged in yet", "try:Notch; chat", {"idle_timeout": "1s", "startup_timeout": "off"}, None),
        ):
            paths = self.configure(scenario, settings=settings, tpm=tpm)
            async with RunningSupervisor(paths) as running:
                await asyncio.sleep(2.6)
                self.assertEqual(running.sup.stats["starts"], 1, what)


class ControlTests(Base):
    async def call(self, paths, cmd, **args):
        return await asyncio.get_running_loop().run_in_executor(None, lambda: control.request(paths, cmd, **args))

    async def test_pause_resume_restart(self):
        paths = self.configure("try:Notch; in:Notch; chat")
        async with RunningSupervisor(paths) as running:
            sup = running.sup
            await running.state(sup_mod.ONLINE)
            await self.call(paths, "pause", seconds=1.5)
            await running.state(sup_mod.PAUSED)
            self.assertIsNone(sup.status()["tpm_pid"])
            self.assertTrue(sup.status()["paused"])
            await running.state(sup_mod.ONLINE, timeout=8)            # came back by itself
            self.assertEqual(sup.stats["starts"], 2)
            await self.call(paths, "pause")
            await running.state(sup_mod.PAUSED)
            await asyncio.sleep(0.5)
            self.assertEqual(sup.state, sup_mod.PAUSED)
            await self.call(paths, "resume")
            await running.state(sup_mod.ONLINE)
            await self.call(paths, "restart")
            await running.starts(4)
            await running.state(sup_mod.ONLINE)
            self.assertEqual(sup.stats["crashes"], 0)
            self.assertIn("⏸️ Paused", self.discord.titles())

    async def test_send_and_console_stream(self):
        paths = self.configure("try:Notch; in:Notch; escape; echo")
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.ONLINE)
            await wait_for(lambda: "ready for input" in paths.console_log.read_text(), 5, "the echo loop")

            def session():
                sock, reader, hello = control.open_attach(paths)
                try:
                    control.send_line(sock, {"i": "/stats \x1b[2J\x07now"})
                    deadline = time.monotonic() + 5
                    seen = []
                    while time.monotonic() < deadline:
                        item = reader.read()
                        if item is None:
                            break
                        seen.append(item.get("o", ""))
                        if any("got: /stats" in line for line in seen):
                            break
                    return hello, seen
                finally:
                    sock.close()

            hello, seen = await asyncio.get_running_loop().run_in_executor(None, session)
            self.assertEqual(hello["state"], "online")
            joined = "\n".join(seen)
            self.assertIn("Notch logged in!", joined)                 # the replay of earlier output
            self.assertIn("got: /stats [2Jnow", joined)               # control characters were dropped from input
            hostile = next(line for line in seen if "evil" in line)
            self.assertNotIn("\x1b]", hostile)                        # no title/clipboard sequences
            self.assertNotIn("\x1b[2J", hostile)
            self.assertIn("\x1b[", joined)                            # colours survive
            await self.call(paths, "send", text="hello there")
            await wait_for(lambda: "got: hello there" in paths.console_log.read_text(), 5, "the sent line")

    async def test_bad_requests_do_not_hurt(self):
        paths = self.configure("try:Notch; in:Notch; chat")
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.ONLINE)

            def poke(raw):
                sock = control.connect(paths)
                try:
                    sock.sendall(raw)
                    sock.settimeout(3)
                    try:
                        return sock.recv(65536)
                    except OSError:
                        return b""
                finally:
                    sock.close()

            loop = asyncio.get_running_loop()
            for raw in [b"\n", b"not json\n", b"[]\n", b'{"cmd": 5}\n', b'{"cmd": "nope"}\n', b"x" * 200000 + b"\n", b'{"cmd":"send"}\n', b"\xff\xfe\n"]:
                reply = await loop.run_in_executor(None, poke, raw)
                if reply:
                    self.assertFalse(json.loads(reply.split(b"\n")[0])["ok"])
            with self.assertRaises(control.ControlError):
                await self.call(paths, "send", text="")
            self.assertEqual(running.sup.state, sup_mod.ONLINE)
            self.assertEqual(os.stat(paths.socket).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(paths.runtime).st_mode & 0o777, 0o700)

    async def test_only_one_supervisor_per_folder(self):
        paths = self.configure("try:Notch; in:Notch; chat")
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.ONLINE)
            second = sup_mod.Supervisor(paths, echo=False)
            with self.assertRaises(sup_mod.AlreadyRunning):
                await second.run()
            self.assertEqual(running.sup.state, sup_mod.ONLINE)
            self.assertTrue(paths.socket.exists())                    # the loser did not remove our socket

    async def test_not_configured_waits_then_starts(self):
        paths = self.configure("try:Notch; in:Notch; chat", igns=[], discord=False)
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.HALTED)
            self.assertIn("setup", running.sup.halted_reason)
            self.assertEqual(support.runs(self.home), [])
            tpmconfig.update(paths.tpm_config, {"igns": ["Notch"]})
            running.sup.reload_config()
            running.sup.request_restart("reload")
            await running.state(sup_mod.ONLINE)

    async def test_broken_tpm_config_is_explained(self):
        paths = self.configure("try:Notch; in:Notch; chat")
        paths.tpm_config.write_text('{ "igns": ["Notch" ')
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.HALTED)
            self.assertIn("config.json5", running.sup.halted_reason)

    async def test_settings_are_reread_on_restart(self):
        paths = self.configure("try:Notch; in:Notch; chat")
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.ONLINE)
            self.assertIsNone(running.sup.status()["next_restart_at"])
            settings_mod.update(paths.settings, {"restart_every": "10m"})
            os.kill(os.getpid(), signal.SIGHUP)                       # what `systemctl reload` sends
            await running.starts(2)
            await running.state(sup_mod.ONLINE)
            self.assertGreater(running.sup.status()["next_restart_at"], time.time() + 500)


class NotifierTests(Base):
    async def test_discord_trouble_never_stops_the_bot(self):
        paths = self.configure("try:Notch; in:Notch; chat")
        self.discord.fail_next = [(429, {"retry_after": 0.3}), (500, {})]
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.ONLINE)
            titles = await self.titles(1, timeout=15)
            self.assertEqual(titles, ["🟢 Online"])                    # delivered on the third try
            self.assertEqual(len(self.discord.requests), 3)

    async def test_deleted_webhook_is_logged_once_and_ignored(self):
        paths = self.configure("try:Notch; in:Notch; sleep:0.3; crash:x", "try:Notch; in:Notch; chat")
        self.discord.fail_next = [(404, {"message": "Unknown Webhook"})] * 20
        async with RunningSupervisor(paths) as running:
            await running.starts(2)
            await running.state(sup_mod.ONLINE)
            await wait_for(lambda: running.sup._notifier.failed >= 3, 10, "the failed sends")
        log = paths.scheduler_log.read_text() if paths.scheduler_log.exists() else ""
        self.assertNotIn(self.discord.url.rsplit("/", 1)[-1], log)

    async def test_edit_falls_back_to_a_new_message(self):
        paths = self.configure("try:Notch; in:Notch; chat", settings={"restart_every": "1.5s"})
        async with RunningSupervisor(paths) as running:
            await self.titles(1)                                        # online
            # From here on every message that is edited turns out to be deleted. (Deleting
            # only the first "planned restart" was a race: TPM is back, and the message
            # edited, a moment after it is posted.)
            self.discord.every_message_missing = True
            # the edit hit a deleted message, so the news was posted fresh
            await wait_for(lambda: "🔄 Restarted" in self.discord.titles(), 10, "the fallback post")
            self.assertIn("edit:🔄 Restarted", self.discord.titles())

    async def test_no_webhook_means_silence_not_errors(self):
        paths = self.configure("try:Notch; in:Notch; chat", discord=False)
        async with RunningSupervisor(paths) as running:
            await running.state(sup_mod.ONLINE)
            self.assertFalse(running.sup.status()["notifications"])
        self.assertEqual(self.discord.requests, [])


if __name__ == "__main__":
    unittest.main()

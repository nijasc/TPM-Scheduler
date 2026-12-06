"""Pictures of what the bot sees: read from what TPM writes, kept in a library."""

import asyncio
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402
from support import RunningSupervisor, wait_for  # noqa: E402

from nijasc_tpm import screens, settings as settings_mod, supervisor as sup_mod  # noqa: E402
from nijasc_tpm.paths import Paths  # noqa: E402
from test_web import WebBase  # noqa: E402

NOW = 1_800_000_000


class ReadingTests(unittest.TestCase):
    def setUp(self):
        self.home = support.make_home("screen")
        self.paths = Paths(self.home)
        self.paths.ensure()

    def tearDown(self):
        support.cleanup(self.home)

    def test_what_tpm_wrote_becomes_a_picture(self):
        support.write_screen(self.paths, "Notch", at=NOW - 10)
        shot = screens.read(self.paths.saved_data, "Notch", now=NOW)
        self.assertEqual(sorted(shot), ["at", "bar", "chat", "food", "health", "held", "inventory", "live", "name", "position",
                                        "scoreboard", "state", "window"])
        self.assertEqual((shot["name"], shot["at"], shot["live"], shot["health"], shot["food"], shot["held"]), ("Notch", NOW - 10, True, 20.0, 20.0, 0))
        self.assertEqual(shot["position"], {"x": 8.5, "y": 100.0, "z": 41.5})
        self.assertEqual(shot["scoreboard"]["title"], "§e§lSKYBLOCK")                     # the game's colours stay
        self.assertEqual(shot["scoreboard"]["lines"][6], "§fPurse: §687,322,384")
        self.assertEqual(len(shot["chat"]), 3)
        self.assertEqual((shot["window"]["title"], shot["window"]["size"]), ("Auction House", 54))
        self.assertEqual([(item["slot"], item["name"]) for item in shot["window"]["items"]],
                         [(11, "Auctions Browser"), (13, "Manage Auctions"), (15, "Create Auction"), (49, "Close")])
        self.assertEqual([(item["slot"], item["tag"], item["count"]) for item in shot["inventory"]],
                         [(9, "ENCHANTED_PAPER", 16), (36, "HYPERION", 1), (44, "SKYBLOCK_MENU", 1)])
        self.assertNotIn("uuid", shot["inventory"][0])
        # nobody wrote for a while: the picture is there, but it is not of now
        self.assertFalse(screens.read(self.paths.saved_data, "Notch", now=NOW + 200)["live"])

    def test_nothing_in_the_file_is_trusted(self):
        hostile = support.screen_data("Notch", at=NOW)
        hostile.update(
            state="<script>", health="lots", food=-5, held=99, position={"x": 1, "y": "up", "z": 3},
            scoreboard={"title": "x" * 500, "lines": ["ok", 5, None, "\x1b[31mred\x07", "y" * 500] + ["more"] * 50},
            chat=["a\x00b", {"not": "text"}, "", "last"] + ["line %d" % index for index in range(40)],
            bar=["not", "a", "line"],
            window={"title": 7, "size": 5000, "items": [{"slot": 500, "name": "far"}, {"slot": 3, "name": ""}, "junk",
                                                        {"slot": 4, "name": "Fine", "tag": "bad tag!", "count": 10 ** 9, "extra": "x"}]},
            inventory="everything")
        shot = screens.clean(hostile, "Notch", NOW)
        self.assertEqual((shot["state"], shot["health"], shot["food"], shot["held"], shot["position"], shot["bar"]), ("", None, None, None, None, ""))
        self.assertEqual(len(shot["scoreboard"]["title"]), 60)
        self.assertEqual(shot["scoreboard"]["lines"][:5], ["ok", "", "", "[31mred", "y" * 80])   # no escape, no bell
        self.assertEqual(len(shot["scoreboard"]["lines"]), 20)
        self.assertEqual(len(shot["chat"]), 14)
        self.assertEqual(shot["chat"][-1], "line 39")
        self.assertEqual(shot["window"], {"title": "", "size": 0, "items": []})                  # a size nobody has: no menu to draw
        self.assertEqual(shot["inventory"], [])
        fine = screens.clean(dict(hostile, window={"title": "Menu", "size": 27, "items": hostile["window"]["items"]}), "Notch", NOW)
        self.assertEqual(fine["window"]["items"], [{"slot": 4, "name": "Fine", "kind": "", "color": "", "count": 1, "tag": "", "icon": ""}])
        for not_one in (None, [], "text", {}, {"v": 2, "at": NOW}, {"v": 1}, {"v": 1, "at": "now"}):
            self.assertIsNone(screens.clean(not_one, "Notch", NOW), not_one)

    def test_missing_broken_and_huge_files_are_no_picture(self):
        self.assertIsNone(screens.read(self.paths.saved_data, "Notch"))
        self.assertIsNone(screens.read(self.paths.saved_data, "../../etc/passwd"))
        self.assertIsNone(screens.file_for(self.paths.saved_data, "not a name"))
        path = support.write_screen(self.paths, "Notch")
        path.write_text("{ not json")
        self.assertIsNone(screens.read(self.paths.saved_data, "Notch"))
        path.write_text(json.dumps(support.screen_data("Notch", bar="x" * (screens.MAX_FILE + 10))))
        self.assertIsNone(screens.read(self.paths.saved_data, "Notch"))


class LocationTests(unittest.TestCase):
    """Where the bot is, read off the scoreboard of a picture."""

    def place(self, title="§e§lSKYBLOCK", lines=(), chat=()):
        board = None if title is None else {"title": title, "lines": list(lines)}
        shot = screens.clean(support.screen_data("Notch", at=NOW, scoreboard=board, chat=list(chat)), "Notch", NOW)
        return screens.location(shot)

    def test_its_island_the_hub_and_the_rest_of_skyblock(self):
        # the picture the other tests use: the bot on its island
        self.assertEqual(screens.location(screens.clean(support.screen_data("Notch", at=NOW), "Notch", NOW)),
                         {"kind": "island", "label": "Private Island", "area": "Your Island"})
        # the scoreboard names the area, not the island: the hub's areas are the hub
        self.assertEqual(self.place(lines=["§712/04/26 §8m12A", "", " §7⏣ §bVillage", "§fPurse: §65"]),
                         {"kind": "hub", "label": "Hub", "area": "Village"})
        self.assertEqual(self.place(lines=[" §7⏣ §bAuction House"])["label"], "Hub")
        # anywhere else is called what the game calls it
        self.assertEqual(self.place(lines=[" §7⏣ §bDwarven Village"]), {"kind": "skyblock", "label": "Dwarven Village", "area": "Dwarven Village"})
        self.assertEqual(self.place(lines=[" §7⏣ §bJerry's Workshop"])["label"], "Jerry's Workshop")
        self.assertEqual(self.place(lines=[" §5ф §dWyld Woods"])["label"], "Wyld Woods")                      # the Rift has a sign of its own
        # on somebody else's island: the title says "guest", or the line that counts the guests is there
        self.assertEqual(self.place(title="§e§lSKYBLOCK GUEST", lines=[" §7⏣ §aPrivate Island"]),
                         {"kind": "visit", "label": "Visiting an island", "area": "Private Island"})
        self.assertEqual(self.place(lines=[" §7⏣ §aSome Island", "§a✌ §7(§a2§7/15)"])["kind"], "visit")
        self.assertEqual(self.place(lines=[" §7⏣ §aYour Island", "§a✌ §7(§a2§7/15)"])["kind"], "island")    # guests on its own island
        # SkyBlock, and the line with the area is not there (yet)
        self.assertEqual(self.place(lines=["§fPurse: §65"]), {"kind": "skyblock", "label": "SkyBlock", "area": ""})

    def test_a_lobby_and_limbo(self):
        self.assertEqual(self.place(title="§e§lHYPIXEL", lines=["§fRank: §bMVP§c+", "", "§fLobby: §a12", "§ewww.hypixel.net"]),
                         {"kind": "lobby", "label": "Lobby", "area": ""})
        self.assertEqual(self.place(title="§e§lBED WARS", lines=["§fLevel: §73"]), {"kind": "lobby", "label": "Lobby", "area": "Bed Wars"})
        # limbo has no scoreboard, and the chat said where the player was put
        limbo = {"kind": "limbo", "label": "Limbo", "area": ""}
        self.assertEqual(self.place(title=None, chat=["§cYou were spawned in Limbo.", "§e/limbo for more information."]), limbo)
        self.assertEqual(self.place(title=None, chat=["§cYou are AFK. Move around to return from AFK."]), limbo)
        self.assertEqual(self.place(title="", lines=["", ""], chat=["§cYou were spawned in Limbo."]), limbo)  # an empty one is none
        self.assertEqual(self.place(title=None, chat=["§cYou were spawned in Limbo.", "§2Guild > §7Someone§f: hi"]), limbo)
        # on its way out of limbo the chat went on: no scoreboard is the moment between two servers again
        self.assertIsNone(self.place(title=None, chat=["§cYou were spawned in Limbo.", "§e/limbo for more information.",
                                                       "§b[MVP§c+§b] Notch §6joined the lobby!", "§7Sending to server mini12A...", "§f"]))
        # back in a lobby the chat still has that line: the scoreboard is what counts
        self.assertEqual(self.place(title="§e§lHYPIXEL", lines=["§fLobby: §a3"], chat=["§cYou were spawned in Limbo."])["kind"], "lobby")

    def test_nothing_is_said_where_nothing_is_known(self):
        # no scoreboard and no word of limbo: the moment between two servers looks like this
        self.assertIsNone(self.place(title=None, chat=["§b[MVP§c+§b] Someone§f: hello"]))
        self.assertIsNone(self.place(title=None))
        for not_one in (None, [], "text", {}, {"scoreboard": "SKYBLOCK"}, {"scoreboard": {"title": 5, "lines": "⏣ Village"}}):
            self.assertIsNone(screens.location(not_one), not_one)

    def test_what_the_game_puts_between_the_letters_is_not_part_of_a_name(self):
        # a line is put together from parts, with a sign of its own in the middle; the title's colours move
        self.assertEqual(self.place(title="§e§lSKYB§f§lL§e§lOCK", lines=[" §7⏣ §aYour Isla🏀§and"])["kind"], "island")
        self.assertEqual(self.place(lines=[" §7⏣ §bBazaar 🌠§bAlley  "]), {"kind": "hub", "label": "Hub", "area": "Bazaar Alley"})
        # the area is there, so it is SkyBlock, whatever the title is on a given day
        self.assertEqual(self.place(title="§e§lSKIBLOCK", lines=[" §7⏣ §bVillage"])["kind"], "hub")
        # a name is as long as a name is
        self.assertEqual(len(self.place(lines=[" §7⏣ §b" + "Very Long Place " * 10])["label"]), 40)


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.home = support.make_home("shots")
        self.library = screens.Library(self.home / "screens")

    def tearDown(self):
        support.cleanup(self.home)

    def shot(self, at, **changes):
        return screens.clean(support.screen_data("Notch", at=at, **changes), "Notch", at)

    def test_pictures_are_kept_listed_and_read_back(self):
        self.assertEqual(self.library.list(), [])
        self.assertIsNone(self.library.newest())
        first = self.library.add(self.shot(NOW), auto=True)
        second = self.library.add(self.shot(NOW + 900, bar="§alater"), auto=False)
        self.assertEqual(first, {"id": "%da" % NOW, "at": NOW, "auto": True})
        self.assertEqual(second, {"id": "%dm" % (NOW + 900), "at": NOW + 900, "auto": False})
        self.assertEqual(self.library.list(), [second, first])                                   # newest first
        self.assertEqual(self.library.newest(), NOW + 900)
        kept = self.library.get(second["id"])
        self.assertEqual((kept["id"], kept["auto"], kept["at"], kept["bar"], kept["name"]), (second["id"], False, NOW + 900, "§alater", "Notch"))
        self.assertEqual(kept["window"]["title"], "Auction House")
        self.assertNotIn("live", kept)
        for name in os.listdir(str(self.home / "screens")):
            self.assertEqual(os.stat(str(self.home / "screens" / name)).st_mode & 0o777, 0o600)
        self.assertTrue(self.library.delete(first["id"]))
        self.assertFalse(self.library.delete(first["id"]))
        self.assertEqual(self.library.list(), [second])

    def test_one_moment_is_kept_once_and_asked_for_wins(self):
        taken = self.library.add(self.shot(NOW), auto=True)
        asked = self.library.add(self.shot(NOW), auto=False)
        self.assertEqual(self.library.list(), [asked])                                            # the one somebody asked for
        again = self.library.add(self.shot(NOW), auto=True)
        self.assertEqual((again, self.library.list()), (asked, [asked]))
        self.assertNotEqual(taken["id"], asked["id"])

    def test_only_its_own_pictures_can_be_asked_for(self):
        self.library.add(self.shot(NOW), auto=True)
        (self.home / "secret.json").write_text('{"v": 1, "at": 5, "bar": "secret"}')
        for ident in ("../secret", "..%2fsecret", "/etc/passwd", "", None, 5, "%da/../x" % NOW, "%d" % NOW, "%dz" % NOW, "x" * 500):
            self.assertIsNone(self.library.get(ident), ident)
            self.assertFalse(self.library.delete(ident), ident)
        self.assertTrue((self.home / "secret.json").exists())
        # a file that was touched is checked again on the way out
        (self.home / "screens" / ("%da.json" % NOW)).write_text(json.dumps({"at": NOW, "name": "x y", "bar": "ok\x1b[2J", "chat": "none"}))
        kept = self.library.get("%da" % NOW)
        self.assertEqual((kept["name"], kept["bar"], kept["chat"]), ("", "ok[2J", []))
        (self.home / "screens" / ("%da.json" % NOW)).write_text("[]")
        self.assertIsNone(self.library.get("%da" % NOW))

    def test_old_pictures_make_room(self):
        with mock.patch.object(screens, "KEEP", 5):
            for index in range(8):
                self.library.add(self.shot(NOW + index * 900), auto=True)
        self.assertEqual([entry["at"] - NOW for entry in self.library.list()], [6300, 5400, 4500, 3600, 2700])
        # what else lies in the folder is neither listed nor removed
        (self.home / "screens" / "notes.txt").write_text("mine")
        (self.home / "screens" / "123.json").write_text("{}")
        self.assertEqual(len(self.library.list()), 5)
        self.library.add(self.shot(NOW + 99999), auto=True)
        self.assertTrue((self.home / "screens" / "notes.txt").exists())


class RunningTests(unittest.IsolatedAsyncioTestCase):
    """Pictures of a running account: by themselves, and when somebody asks."""

    def setUp(self):
        self.home = support.make_home("shoot")
        support.install_fake_tpm(self.home)

    def tearDown(self):
        support.cleanup(self.home)

    def configure(self, *runs, settings=None):
        support.write_scenario(self.home, *runs)
        return support.configure(self.home, settings=settings)

    async def test_a_picture_is_kept_by_itself_as_often_as_the_settings_say(self):
        paths = self.configure("try:Notch; in:Notch; echo", settings={"screenshot_every": "1s"})
        async with RunningSupervisor(paths, shot_check_every=0.1) as running:
            sup = running.sup
            await running.state(sup_mod.ONLINE)
            self.assertIsNone(sup.screen_now())                                    # TPM has not written anything yet
            self.assertIsNone(sup.keep_shot(auto=True))
            support.write_screen(paths, "Notch")
            self.assertEqual(sup.screen_now()["window"]["title"], "Auction House")
            await wait_for(lambda: len(sup.shots.list()) >= 1, 5, "the first picture")
            first = sup.shots.list()[-1]
            self.assertTrue(first["auto"])
            support.write_screen(paths, "Notch", at=time.time() + 2, bar="later")  # the bot keeps writing its screen down
            await wait_for(lambda: len(sup.shots.list()) >= 2, 5, "the next one, a second later")
            self.assertEqual(sup.shots.get(sup.shots.list()[0]["id"])["bar"], "later")
            # while it is paused there is nothing to see, and nothing is kept
            sup.request_pause(None)
            await running.state(sup_mod.PAUSED)
            count = len(sup.shots.list())
            support.write_screen(paths, "Notch", at=time.time() + 10)
            self.assertIsNone(sup.keep_shot(auto=True))
            self.assertEqual(len(sup.shots.list()), count)
        self.assertTrue((paths.runtime / "screens").is_dir())

    async def test_off_means_only_when_asked(self):
        self.assertEqual(settings_mod.Settings()["screenshot_every"], "15m")
        paths = self.configure("try:Notch; in:Notch; echo", settings={"screenshot_every": "off"})
        support.write_screen(paths, "Notch")
        async with RunningSupervisor(paths, shot_check_every=0.05) as running:
            sup = running.sup
            await running.state(sup_mod.ONLINE)
            await wait_for(lambda: any("ready for input" in line for line in sup.recent_lines()), 5, "the echo loop")
            support.write_screen(paths, "Notch")
            await asyncio.sleep(0.5)
            self.assertEqual(sup.shots.list(), [])
            # asked for: TPM is told to write its screen down at once, and that very picture is kept
            entry = await sup.take_shot()
            self.assertFalse(entry["auto"])
            self.assertTrue(any("got: Notch /nt screenshot" in line for line in sup.recent_lines()))
            kept = sup.shots.get(entry["id"])
            self.assertEqual((kept["bar"], kept["chat"]), ("taken on request", ["asked for"]))
            self.assertEqual(sup.shots.list(), [entry])
            with self.assertRaises(sup_mod.Refused) as raised:
                await sup.take_shot()                                               # not twice within a moment
            self.assertIn("One picture at a time", str(raised.exception))

    async def test_where_the_account_is_follows_its_scoreboard(self):
        paths = self.configure("try:Notch; in:Notch; echo", settings={"screenshot_every": "off"})
        support.write_screen(paths, "Notch", at=time.time() - 5)                   # from the run before: where it was, not where it is
        async with RunningSupervisor(paths) as running:
            sup = running.sup
            await running.state(sup_mod.ONLINE)
            self.assertEqual(sup.locations(), [])
            support.write_screen(paths, "Notch")                                    # TPM writes its screen down: on its island
            self.assertEqual(sup.locations(), [{"name": "Notch", "kind": "island", "label": "Private Island", "area": "Your Island"}])
            # sent to a lobby, then to limbo
            support.write_screen(paths, "Notch", scoreboard={"title": "§e§lHYPIXEL", "lines": ["§fLobby: §a12"]})
            self.assertEqual([(place["name"], place["kind"], place["label"]) for place in sup.locations()], [("Notch", "lobby", "Lobby")])
            support.write_screen(paths, "Notch", scoreboard=None, chat=["§cYou were spawned in Limbo."])
            self.assertEqual([place["label"] for place in sup.locations()], ["Limbo"])
            # between two servers nothing is known, and nothing is said
            support.write_screen(paths, "Notch", scoreboard=None, chat=[])
            self.assertEqual(sup.locations(), [])
            # a screen nobody wrote for a while says nothing about now
            support.write_screen(paths, "Notch")
            self.assertEqual(len(sup.locations()), 1)
            self.assertEqual(sup.locations(now=time.time() + 200), [])
            # and an account that is not running is nowhere
            sup.request_pause(None)
            await running.state(sup_mod.PAUSED)
            support.write_screen(paths, "Notch")
            self.assertEqual(sup.locations(), [])

    async def test_nothing_to_take_a_picture_of(self):
        paths = self.configure("try:Notch; in:Notch; echo", settings={"screenshot_every": "off"})
        async with RunningSupervisor(paths) as running:
            sup = running.sup
            await running.state(sup_mod.ONLINE)
            with self.assertRaises(sup_mod.Refused) as raised:
                await sup.take_shot()                                               # an older TPM, or not in SkyBlock yet
            self.assertIn("nothing to take a picture of yet", str(raised.exception))
            support.write_screen(paths, "Notch", at=time.time() - 600)              # a picture from before, of nobody there now
            with self.assertRaises(sup_mod.Refused):
                await sup.take_shot()
            sup.request_pause(None)
            await running.state(sup_mod.PAUSED)
            support.write_screen(paths, "Notch")
            with self.assertRaises(sup_mod.Refused) as raised:
                await sup.take_shot()
            self.assertIn("Notch is not online right now", str(raised.exception))
            self.assertEqual(sup.shots.list(), [])


class ScreensApiTests(WebBase):
    """The library over the dashboard's API."""
    scenario = "try:Notch; in:Notch; echo"
    extra_settings = {"screenshot_every": "off"}

    async def test_take_look_and_delete(self):
        for path in ("/api/screens", "/api/screen?id=1800000000a"):
            self.assertEqual((await self.call("GET", path))[0], 401, path)
        self.assertEqual((await self.call("POST", "/api/screens", {"action": "take"}))[0], 401)
        await self.login()
        await self.running.state(sup_mod.ONLINE)
        status, data, _ = await self.call("GET", "/api/screens")
        self.assertEqual((status, data), (200, {"shots": [], "newest": None, "every": 0, "online": True}))
        # nothing to take a picture of yet
        status, data, _ = await self.call("POST", "/api/screens", {"action": "take"})
        self.assertEqual(status, 409)
        self.assertIn("nothing to take a picture of yet", data["error"])
        await wait_for(lambda: any("ready for input" in line for line in self.sup.recent_lines()), 5, "the echo loop")
        support.write_screen(self.paths, "Notch")
        status, data, _ = await self.call("POST", "/api/screens", {"action": "take"})
        self.assertEqual(status, 200, data)
        self.assertEqual((data["ok"], data["shot"]["bar"], data["shot"]["auto"], len(data["shots"])), (True, "taken on request", False, 1))
        ident = data["shots"][0]["id"]
        self.assertEqual(data["newest"]["id"], ident)
        status, shot, _ = await self.call("GET", "/api/screen?id=" + ident)
        self.assertEqual((status, shot["id"], shot["name"], shot["scoreboard"]["title"]), (200, ident, "Notch", "SKYBLOCK"))
        self.assertEqual((await self.call("GET", "/api/screens"))[1]["shots"], data["shots"])
        for bad in ("nope", "../../nijasc-tpm", "", "1800000000a"):
            self.assertEqual((await self.call("GET", "/api/screen?id=" + bad))[0], 404, bad)
        self.assertEqual((await self.call("GET", "/api/screens?instance=herobrine"))[0], 404)
        # delete it
        status, data, _ = await self.call("POST", "/api/screens", {"action": "delete", "id": ident})
        self.assertEqual((status, data["shots"], data["newest"]), (200, [], None))
        self.assertEqual((await self.call("POST", "/api/screens", {"action": "delete", "id": ident}))[0], 404)
        self.assertEqual((await self.call("POST", "/api/screens", {"action": "print"}))[0], 400)
        self.assertEqual((await self.call("POST", "/api/screens", {"action": "take"}, headers={"Origin": "https://evil.example"}))[0], 403)

    async def test_the_state_says_where_each_account_is(self):
        await self.login()
        await self.running.state(sup_mod.ONLINE)
        self.assertEqual((await self.call("GET", "/api/state"))[1]["instances"][0]["locations"], [])
        support.write_screen(self.paths, "Notch", scoreboard={"title": "§e§lSKYBLOCK", "lines": [" §7⏣ §bVillage"]})
        self.assertEqual((await self.call("GET", "/api/state"))[1]["instances"][0]["locations"],
                         [{"name": "Notch", "kind": "hub", "label": "Hub", "area": "Village"}])

    async def test_the_setting_is_in_the_settings(self):
        await self.login()
        fields = {field["key"]: field for field in (await self.call("GET", "/api/settings"))[1]["fields"]}
        self.assertEqual((fields["screenshot_every"]["kind"], fields["screenshot_every"]["value"]), ("duration", "off"))
        status, _, _ = await self.call("POST", "/api/settings", {"changes": {"screenshot_every": "15m"}})
        self.assertEqual(status, 200)
        self.assertEqual((await self.call("GET", "/api/screens"))[1]["every"], 900)


if __name__ == "__main__":
    unittest.main()

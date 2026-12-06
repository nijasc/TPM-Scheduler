"""The game's menus as TPM recorded them: what there is, and the archive that hands them out."""

import io
import json
import os
import sys
import time
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402
from support import wait_for  # noqa: E402

from nijasc_tpm import menus, supervisor as sup_mod  # noqa: E402
from test_web import WebBase  # noqa: E402


def recording(title="Manage Auctions", lore=None, **more):
    """A menu as tpm/TPM-bot/Recorder.js writes it down."""
    lore = lore or ["Seller: [MVP+] Herobrine", "Buy it now: 1,250,000 coins", "", "Bidder: Steve_99", "Player is fine"]
    data = {"v": 1, "at": "2026-12-06T15:30:45.000Z", "title": title, "rawTitle": {"type": "string", "value": title}, "type": "minecraft:generic_9x6",
            "inventoryStart": 2, "slots": [
                {"slot": 0, "name": "diamond_sword", "count": 1, "type": 1, "metadata": 0, "legacy": None,
                 "components": [{"type": "lore", "data": [{"type": "string", "value": "§7Seller: §b[MVP§c+§b] Herobrine"},
                                                          {"type": "string", "value": "§7Bidder: §aSteve_99, not Steve_990"}]}],
                 "says": {"name": "Hyperion", "lore": lore}},
                None]}
    data.update(more)
    return data


class RecordingTests(unittest.TestCase):
    def setUp(self):
        self.home = support.make_home("menus")
        self.folder = self.home / "SavedData" / "menus"
        self.folder.mkdir(parents=True)

    def tearDown(self):
        support.cleanup(self.home)

    def put(self, name, data=None):
        (self.folder / name).write_text(json.dumps(recording() if data is None else data))

    def test_what_was_recorded_and_what_is_still_missing(self):
        self.assertEqual(menus.listing(self.home / "nowhere")["files"], 0)
        empty = menus.listing(self.folder)
        self.assertEqual((empty["files"], empty["menus"]), (0, []))
        self.assertEqual([entry["title"] for entry in empty["wanted"]][:3], ["Auction House", "Manage Auctions", "Create BIN Auction"])
        self.assertFalse(any(entry["seen"] for entry in empty["wanted"]))
        for name in ("auction-house-20261206-153045-000.json", "manage-auctions-20261206-153050-001.json", "manage-auctions-20261206-160000-002.json",
                     "bin-auction-view-20261206-153100-003.json", "notes.txt", "../escape.json", "Manage-Auctions-20261206-153050-001.json",
                     "manage-auctions-2026-153050-001.json", "x.json"):
            if "/" not in name:
                self.put(name)
        view = menus.listing(self.folder)
        self.assertEqual(view["files"], 4)
        self.assertEqual(view["menus"], [{"menu": "auction-house", "count": 1, "newest": "20261206-153045"},
                                          {"menu": "bin-auction-view", "count": 1, "newest": "20261206-153100"},
                                          {"menu": "manage-auctions", "count": 2, "newest": "20261206-160000"}])
        self.assertEqual({entry["title"] for entry in view["wanted"] if entry["seen"]}, {"Auction House", "Manage Auctions", "BIN Auction View"})
        self.assertEqual({entry["title"] for entry in view["wanted"] if not entry["seen"]},
                         {"Create BIN Auction", "Confirm Purchase", "Auction View", "Your Bids", "SkyBlock Menu"})

    def test_other_players_names_are_taken_out_wherever_they_stand(self):
        clean = menus.scrubbed(recording())
        text = json.dumps(clean)
        for name in ("Herobrine", "Steve_99,"):
            self.assertNotIn(name, text)
        self.assertEqual(clean["slots"][0]["says"]["lore"][0], "Seller: [MVP+] Someone")
        self.assertEqual(clean["slots"][0]["says"]["lore"][3], "Bidder: Someone")
        # also in the item's data as the server sent it, and only the name itself: "Steve_990" is somebody else
        self.assertEqual(clean["slots"][0]["components"][0]["data"][0]["value"], "§7Seller: §b[MVP§c+§b] Someone")
        self.assertEqual(clean["slots"][0]["components"][0]["data"][1]["value"], "§7Bidder: §aSomeone, not Steve_990")
        # the bot's own name was replaced by TPM already, and stays what it is; so does everything else
        self.assertEqual(clean["slots"][0]["says"]["lore"][4], "Player is fine")
        self.assertEqual((clean["title"], clean["slots"][0]["says"]["name"], clean["slots"][1]), ("Manage Auctions", "Hyperion", None))
        # a menu that names nobody is handed out as it is; what is no recording does no harm
        plain = recording(lore=["Buy it now: 5 coins"])
        self.assertEqual(menus.scrubbed(plain), plain)
        for not_one in (None, [], "text", {}, {"slots": "x"}, {"slots": [5, {"says": 5}, {"says": {"lore": [5, None]}}]}):
            self.assertEqual(menus.scrubbed(not_one), not_one)

    def test_a_players_head_does_not_say_whose_it_is(self):
        import base64

        skin = base64.b64encode(json.dumps({"timestamp": 1, "profileId": "0123456789abcdef0123456789abcdef", "profileName": "Herobrine",
                                            "textures": {"SKIN": {"url": "http://textures.minecraft.net/texture/abc"}}}).encode()).decode()
        data = recording(lore=["Click to view"])
        data["slots"][0]["components"].append({"type": "profile", "data": {"properties": [{"name": "textures", "value": skin, "signature": "c2lnbmVk" * 20}]}})
        clean = menus.scrubbed(data)
        self.assertEqual(clean["slots"][0]["components"][-1]["data"]["properties"][0]["value"], "")
        self.assertNotIn("SGVyb2JyaW5l", json.dumps(clean))                      # "Herobrine" in base64
        # text that only looks like it is left alone: a long word, an address, base64 of something else
        for other in ("A" * 80, "http://textures.minecraft.net/texture/" + "a" * 60, base64.b64encode(b"just some bytes of nothing at all, long enough to count").decode(),
                      "c2lnbmVk" * 20):
            self.assertFalse(menus._skin(other), other[:20])
        self.assertTrue(menus._skin(skin))
        self.assertTrue(menus._skin(skin.rstrip("=")))

    def test_what_is_no_menu_the_game_ever_sent_is_left_out_of_the_archive(self):
        self.put("manage-auctions-20261206-153050-001.json")
        deep = recording()
        inner = deep["slots"][0]["components"]
        for _ in range(60):
            inner.append([[]])
            inner = inner[-1][0]
        self.put("deep-menu-20261206-153050-002.json", deep)
        crowd = recording(lore=["Seller: Player%d" % index for index in range(menus.MAX_PEOPLE + 5)])
        self.put("crowd-20261206-153050-003.json", crowd)
        archive = zipfile.ZipFile(io.BytesIO(menus.bundle(self.folder)))
        self.assertEqual(sorted(archive.namelist()), ["menus/READ-ME-FIRST.txt", "menus/manage-auctions-20261206-153050-001.json"])
        self.assertTrue(menus.shallow(recording()))
        self.assertFalse(menus.shallow(deep))
        self.assertTrue(menus.shallow([[[]]], 2))
        self.assertFalse(menus.shallow([[[[]]]], 2))

    def test_the_archive_has_every_recording_and_nothing_else(self):
        self.assertIsNone(menus.bundle(self.folder))
        self.put("manage-auctions-20261206-153050-001.json")
        self.put("auction-house-20261206-153045-000.json", recording("Auction House", lore=["Click to open"]))
        (self.folder / "your-bids-20261206-153045-000.json").write_text("{ not json")
        self.put("broken-20261206-153045-000.json", {"v": 2})
        (self.folder / "deep-20261206-153045-000.json").write_text("[" * 100000)
        os.symlink("/etc/passwd", str(self.folder / "auction-view-20261206-153045-000.json"))
        (self.folder / "huge-20261206-153045-000.json").write_text(json.dumps(recording(lore=["x" * (menus.MAX_BYTES + 5)])))
        archive = zipfile.ZipFile(io.BytesIO(menus.bundle(self.folder)))
        self.assertEqual(sorted(archive.namelist()), ["menus/READ-ME-FIRST.txt", "menus/auction-house-20261206-153045-000.json",
                                                      "menus/manage-auctions-20261206-153050-001.json"])
        kept = json.loads(archive.read("menus/manage-auctions-20261206-153050-001.json"))
        self.assertEqual((kept["v"], kept["title"], kept["slots"][0]["says"]["lore"][0]), (1, "Manage Auctions", "Seller: [MVP+] Someone"))
        self.assertNotIn(b"Herobrine", archive.read("menus/manage-auctions-20261206-153050-001.json"))
        self.assertIn("tpm/test/menus/", archive.read("menus/READ-ME-FIRST.txt").decode())


class MenusApiTests(WebBase):
    scenario = "try:Notch; in:Notch; echo"
    extra_settings = {"screenshot_every": "off"}
    tunables = {"upkeep_tick": 0.05}

    def typed(self):
        return [line.split("got: ", 1)[1] for line in self.sup.recent_lines() if "got: /nt record" in line]

    async def test_record_see_what_is_there_and_download_it(self):
        for path in ("/api/menus", "/api/menus.zip"):
            self.assertEqual((await self.call("GET", path))[0], 401, path)
        self.assertEqual((await self.call("POST", "/api/menus", {"action": "record", "on": True}))[0], 401)
        await self.login()
        await self.running.state(sup_mod.ONLINE)
        await wait_for(lambda: any("ready for input" in line for line in self.sup.recent_lines()), 5, "the echo loop")
        status, view, _ = await self.call("GET", "/api/menus")
        self.assertEqual((status, view["files"], view["recording"], view["online"], len(view["wanted"])), (200, 0, False, True, 8))
        self.assertEqual((await self.call("GET", "/api/menus.zip"))[0], 404)
        # one button: TPM is told to write down every menu it opens
        status, view, _ = await self.call("POST", "/api/menus", {"action": "record", "on": True})
        self.assertEqual((status, view["ok"], view["recording"]), (200, True, True))
        self.assertTrue(0 < view["seconds_left"] <= menus.RECORD_FOR)
        await wait_for(lambda: self.typed() == ["/nt record on"], 5, "the command")
        for bad in ({"action": "record"}, {"action": "record", "on": "yes"}, {"action": "erase", "on": True}):
            self.assertEqual((await self.call("POST", "/api/menus", bad))[0], 400, bad)
        # what TPM then writes shows up, and can be downloaded without the names of other players
        folder = self.paths.saved_data / "menus"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "manage-auctions-20261206-153050-001.json").write_text(json.dumps(recording()))
        view = (await self.call("GET", "/api/menus"))[1]
        self.assertEqual((view["files"], [entry["title"] for entry in view["wanted"] if entry["seen"]]), (1, ["Manage Auctions"]))
        status, body, headers = await self.call("GET", "/api/menus.zip")
        self.assertEqual((status, headers["Content-Type"], headers["Content-Disposition"]), (200, "application/zip", 'attachment; filename="tpm-menus.zip"'))
        self.assertIn("no-store", headers["Cache-Control"])
        archive = zipfile.ZipFile(io.BytesIO(body))
        self.assertIn("menus/manage-auctions-20261206-153050-001.json", archive.namelist())
        self.assertNotIn(b"Herobrine", archive.read("menus/manage-auctions-20261206-153050-001.json"))
        # it stops by itself after half an hour, and when it is switched off by hand
        self.sup.primary._recording_until = time.time() - 1
        await wait_for(lambda: self.typed() == ["/nt record on", "/nt record off"], 5, "the end of the recording")
        self.assertFalse((await self.call("GET", "/api/menus"))[1]["recording"])
        self.assertEqual((await self.call("POST", "/api/menus", {"action": "record", "on": True}))[0], 200)
        status, view, _ = await self.call("POST", "/api/menus", {"action": "record", "on": False})
        self.assertEqual((status, view["recording"]), (200, False))
        await wait_for(lambda: self.typed()[-1] == "/nt record off" and len(self.typed()) == 4, 5, "switched off")
        # a bot that is not online cannot be told anything
        self.sup.request_pause(None)
        await self.running.state(sup_mod.PAUSED)
        status, data, _ = await self.call("POST", "/api/menus", {"action": "record", "on": True})
        self.assertEqual((status, data["error"]), (409, "Notch is not online right now."))
        self.assertEqual((await self.call("GET", "/api/menus?instance=herobrine"))[0], 404)
        self.assertEqual((await self.call("POST", "/api/menus", {"action": "record", "on": True}, headers={"Origin": "https://evil.example"}))[0], 403)


if __name__ == "__main__":
    unittest.main()

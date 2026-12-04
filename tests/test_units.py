"""Pure logic: no processes, no network."""

import json
import math
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402,F401  (sets up sys.path and test-mode variables)

from nijasc_tpm import (detectors, durations, fsutil, json5, messages, service, settings,  # noqa: E402
                        stats, tpmconfig, tunnel, webapp, webhook)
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


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.home = support.make_home("units")
        self.path = self.home / "nijasc-tpm.json"

    def tearDown(self):
        support.cleanup(self.home)

    def test_defaults_when_missing(self):
        loaded, problems = settings.load(self.path)
        self.assertEqual(problems, [])
        self.assertEqual(loaded.restart_every, 3600)
        self.assertTrue(loaded["auto_update"])
        self.assertFalse(loaded["web_enabled"])

    def test_bad_values_fall_back_and_are_reported(self):
        self.path.write_text(json.dumps({"restart_every": "soon", "auto_update": "maybe",
                                         "typo_key": 1, "max_backoff": "off", "web_port": 80,
                                         "webhook_url": "http://evil.example/api/webhooks/1/x"}))
        loaded, problems = settings.load(self.path)
        self.assertEqual(loaded.restart_every, 3600)
        self.assertEqual(loaded["web_port"], 8717)
        self.assertEqual(loaded["webhook_url"], "")
        self.assertEqual(len(problems), 6)
        self.assertTrue(any("typo_key" in p for p in problems))

    def test_broken_file_does_not_raise(self):
        self.path.write_text("{ not json")
        loaded, problems = settings.load(self.path)
        self.assertEqual(loaded.restart_every, 3600)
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

    def test_sign_in_link_never_comes_from_the_output(self):
        evil = self.MSA.replace("https://www.microsoft.com/link", "https://www.microsoft.com.evil.io/link")
        self.assertIsNone(detectors.detect(evil))
        self.assertEqual(detectors.detect(self.MSA).url, detectors.MSA_PAGE)

    def test_cleaning(self):
        raw = "\x1b[0m\x1b[1m\x1b[90m> \x1b[92mNotch logged in!\x1b[0m\r"
        self.assertEqual(detectors.clean_line(raw), "Notch logged in!")
        self.assertEqual(detectors.clean_line("progress 10%\rprogress 100%"), "progress 100%")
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

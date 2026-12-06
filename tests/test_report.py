"""The public report: numbers and charts for everybody, and nothing in them that says whose."""

import json
import re
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402
from support import wait_for  # noqa: E402

from nijasc_tpm import report, stats as stats_mod, supervisor as sup_mod, webapp  # noqa: E402
from test_web import WebBase  # noqa: E402

FIRST, SECOND = "Zq_FirstOne", "Xy_Second2"


class RoundingTests(unittest.TestCase):
    def test_three_digits_that_count(self):
        for value, expected in ((166_612_384, 167_000_000), (279_049_999, 279_000_000), (1_234, 1_230), (999, 999), (12, 12), (0, 0),
                                (-45_678_901, -45_700_000), (1_006_000_000, 1_010_000_000), (87_322_384.7, 87_300_000)):
            self.assertEqual(report.rounded(value), expected, value)
        self.assertEqual(report.rounded(166_612_384, 4), 166_600_000)
        for nothing in (None, "12", True, float("nan"), float("inf"), [5]):
            self.assertIsNone(report.rounded(nothing), nothing)

    def test_the_line_keeps_its_ends(self):
        points = [{"t": 1_800_000_000 + index * 600 + 17, "total": 100_000_000 + index * 123_456} for index in range(1000)]
        line = report._thinned(points)
        self.assertEqual(len(line), report.MAX_POINTS)
        self.assertEqual((line[0]["t"], line[-1]["t"]), (points[0]["t"] // 60 * 60, points[-1]["t"] // 60 * 60))
        self.assertEqual(line[-1]["v"], report.rounded(points[-1]["total"], 4))
        self.assertEqual(report._thinned([]), [])
        self.assertTrue(all(sorted(point) == ["t", "v"] for point in line))


class PublicReportTests(WebBase):
    scenario = "try:%s; in:%s; logmc:[TPM] Flipping %s on; echo" % (FIRST, FIRST, FIRST)
    igns = [FIRST]
    extra_settings = {"screenshot_every": "off", "network_checks": False}
    tunables = {"worth_every": 3600.0}

    def before_start(self):
        support.add_account(self.paths, SECOND, "try:%s; in:%s; echo" % (SECOND, SECOND))

    async def collect(self):
        first, second = list(self.sup.instances.values())
        await wait_for(lambda: first.state == sup_mod.ONLINE and second.state == sup_mod.ONLINE, 10, "both online")
        now = time.time()
        # the first flipped for two hours and went from 100M to its 91.47M of now; the second stood still
        first.clock.spans.insert(0, [now - 3 * 3600, now - 3600])
        first.worth.add({"purse": 100_000_000, "listed": 0, "sold": 0, "expired": 0}, now - 3 * 3600)
        second.worth.add({"purse": 55_555_555, "listed": 0, "sold": 0, "expired": 0}, now - 3 * 3600)
        support.write_panel(first.paths, FIRST, rank="MVP+")
        support.write_panel(second.paths, SECOND, purse=55_555_555, auctions={"at": int(now), "items": []})
        first._panel_cache = second._panel_cache = None
        first.flips.feed("You purchased Hyperion for 1,000,000 coins!", [FIRST])
        first.flips.feed("You purchased Hyperion for 1,000,000 coins!", [FIRST])
        second.flips.feed("You purchased Hyperion for 1,000,000 coins!", [SECOND])
        return first, second

    async def test_it_is_off_until_it_is_switched_on(self):
        for path in ("/public", "/public/", "/api/public", "/api/public?span=7d"):
            self.assertEqual((await self.call("GET", path))[0], 404, path)
        # switching it on needs the login; reading it then does not
        self.assertEqual((await self.call("POST", "/api/settings", {"changes": {"public_report": True}}))[0], 401)
        await self.login()
        fields = {field["key"]: field for field in (await self.call("GET", "/api/settings"))[1]["fields"]}
        self.assertEqual((fields["public_report"]["kind"], fields["public_report"]["value"]), ("bool", False))
        self.assertEqual((await self.call("POST", "/api/settings", {"changes": {"public_report": True}}))[0], 200)
        status, page, headers = await self.call("GET", "/public", cookie="")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertIn("no-store", headers["Cache-Control"])
        text = page.decode("utf-8")
        mark = self.sup._web_app.assets_fingerprint() if hasattr(self.sup, "_web_app") else None
        self.assertRegex(text, r'src="/public\.js\?v=[0-9a-f]{16}"')
        self.assertRegex(text, r'href="/public\.css\?v=[0-9a-f]{16}"')
        self.assertIn('content="noindex, nofollow"', text)
        if mark:
            self.assertIn(mark, text)
        for name in ("/public.js", "/public.css"):
            self.assertEqual((await self.call("GET", name, cookie=""))[0], 200, name)
        self.assertEqual((await self.call("GET", "/api/public", cookie=""))[0], 200)
        # everything else still needs the login
        for path in ("/api/state", "/api/items", "/api/worth", "/api/flipping", "/api/screens"):
            self.assertEqual((await self.call("GET", path, cookie=""))[0], 401, path)
        self.assertEqual((await self.call("POST", "/api/public", {}, cookie=""))[0], 401)
        # and off again
        self.assertEqual((await self.call("POST", "/api/settings", {"changes": {"public_report": False}}))[0], 200)
        self.assertEqual((await self.call("GET", "/public", cookie=""))[0], 404)
        self.assertEqual((await self.call("GET", "/api/public", cookie=""))[0], 404)

    async def test_numbers_and_nothing_that_says_whose(self):
        await self.login()
        first, second = await self.collect()
        self.assertEqual((await self.call("POST", "/api/settings", {"changes": {"public_report": True}}))[0], 200)
        status, data, _ = await self.call("GET", "/api/public?span=7d", cookie="")
        self.assertEqual(status, 200)
        self.assertEqual(sorted(data), ["accounts", "at", "days", "line", "span", "spans", "totals", "v"])
        self.assertEqual(sorted(data["totals"]), ["bought", "earned", "measured", "per_hour", "profit", "seconds", "sold", "start", "worth"])
        self.assertEqual((data["span"], data["at"] % 60), ("7d", 0))
        # the sums: three significant digits, never the coin
        worth_first = first.money()["total"]
        self.assertEqual(data["totals"]["start"], report.rounded(100_000_000 + 55_555_555))
        self.assertEqual(data["totals"]["worth"], report.rounded(worth_first + 55_555_555))
        self.assertEqual(data["totals"]["profit"], report.rounded(worth_first - 100_000_000))
        self.assertEqual((data["totals"]["bought"], data["totals"]["sold"]), (3, 0))
        self.assertEqual(data["totals"]["seconds"] % 60, 0)
        self.assertAlmostEqual(data["totals"]["seconds"], 2 * 3600, delta=120)
        # what the rate was measured over: flipping time too, to the minute, and never more than all of it
        self.assertEqual(data["totals"]["measured"] % 60, 0)
        self.assertLessEqual(data["totals"]["measured"], data["totals"]["seconds"])
        self.assertTrue(all(row["measured"] % 60 == 0 and row["measured"] <= row["seconds"] for row in data["accounts"]))
        self.assertEqual(len(data["days"]), 7)
        self.assertEqual(sorted(data["days"][-1]), ["bought", "day", "earned", "sold"])
        self.assertEqual(data["days"][-1]["bought"], 3)
        self.assertTrue(all(sorted(point) == ["t", "v"] and point["t"] % 60 == 0 for point in data["line"]))
        self.assertGreaterEqual(len(data["line"]), 2)
        # the accounts: a number, a rank and figures. In the order of what they earned: the one that stood still first
        self.assertEqual([sorted(account) for account in data["accounts"]],
                         [["measured", "n", "per_hour", "profit", "rank", "seconds", "worth"]] * 2)
        self.assertEqual([(account["n"], account["rank"]) for account in data["accounts"]], [(1, None), (2, "MVP+")])
        # how many flips is not said per account at all, and per day not to the flip
        self.assertTrue(all("bought" not in account and "sold" not in account for account in data["accounts"]))
        self.assertEqual([report.blurred(count) for count in (0, 1, 9, 10, 12, 13, 37, 98, 99, 100, 137, 1234, 99999)],
                         [0, 1, 9, 10, 10, 15, 35, 100, 100, 100, 140, 1200, 100000])
        self.assertEqual([report.blurred(count) for count in (-3, None, "7", True, float("nan"), 12.9)], [0, 0, 0, 0, 0, 10])
        self.assertEqual(data["accounts"][0]["worth"], 55_600_000)
        self.assertEqual(data["accounts"][1]["profit"], report.rounded(worth_first - 100_000_000))
        self.assertEqual(data["accounts"][1]["per_hour"], report.rounded((worth_first - 100_000_000) / 2), "two hours of flipping")
        # no coin value says more than three digits (the line: four)
        def digits(value):
            return len(str(abs(value)).rstrip("0"))
        for value in list(data["totals"].values()) + [account[key] for account in data["accounts"] for key in ("worth", "profit", "per_hour")]:
            if isinstance(value, int) and abs(value) >= 1000:
                self.assertLessEqual(digits(value), 3, value)
        self.assertTrue(all(digits(point["v"]) <= 4 for point in data["line"]))
        # and nothing in all of it says whose it is: no name, no account folder, no host, no item
        for path in ("/api/public", "/api/public?span=7d", "/api/public?span=30d", "/api/public?span=today", "/public", "/public.js", "/public.css"):
            status, body, _ = await self.call("GET", path, cookie="")
            self.assertEqual(status, 200, path)
            text = (json.dumps(body) if not isinstance(body, bytes) else body.decode("utf-8")).lower()
            for secret in (FIRST, SECOND, self.sup.host, str(self.home), "hyperion", "sess-1234", "discord.com", "mc-heads", "auction"):
                if path == "/public.js" and secret == "auction":
                    continue        # the page's own words ("Purse and auctions")
                self.assertNotIn(secret.lower(), text, (path, secret))
            self.assertIsNone(re.search(r"[0-9a-f]{32}", text.replace(webapp_mark(text), "")), path)
        # an unknown period is today; the answer is kept for a moment, so that asking often costs nothing
        self.assertEqual((await self.call("GET", "/api/public?span=forever", cookie=""))[1]["span"], "today")
        first.flips.feed("You purchased Hyperion for 1,000,000 coins!", [FIRST])
        self.assertEqual((await self.call("GET", "/api/public?span=7d", cookie=""))[1]["totals"]["bought"], 3)

    async def test_a_sum_is_rounded_once_and_not_made_of_rounded_numbers(self):
        await self.login()
        first, _second = await self.collect()
        self.assertEqual((await self.call("POST", "/api/settings", {"changes": {"public_report": True}}))[0], 200)
        # twelve flips on each of thirty days are 360 flips, not thirty times "about ten"
        for day in stats_mod.days_back(time.time(), 30):
            first.flips.days[day] = {"bought": 12, "spent": 0, "sold": 12, "earned": 0}
        status, data, _ = await self.call("GET", "/api/public?span=30d", cookie="")
        self.assertEqual(status, 200)
        self.assertEqual((data["totals"]["bought"], data["totals"]["sold"]), (360, 360))
        self.assertEqual((data["days"][0]["bought"], data["days"][0]["sold"]), (10, 10))        # a day still says "about ten"

    async def test_a_bot_that_knows_nothing_yet(self):
        await self.login()
        self.assertEqual((await self.call("POST", "/api/settings", {"changes": {"public_report": True}}))[0], 200)
        status, data, _ = await self.call("GET", "/api/public", cookie="")
        self.assertEqual(status, 200)
        self.assertEqual((data["totals"]["profit"], data["totals"]["worth"], data["totals"]["per_hour"], data["line"]), (None, None, None, []))
        self.assertEqual([(account["n"], account["rank"], account["worth"]) for account in data["accounts"]], [(1, None, None), (2, None, None)])


def webapp_mark(text):
    """The fingerprint the page's files are asked for under: sixteen hex digits, not an id."""
    found = re.search(r"\?v=([0-9a-f]{16})", text)
    return found.group(1) if found else "\0"


class PageTests(unittest.TestCase):
    """What the page's files say about themselves."""

    def test_the_page_draws_a_box_where_a_name_would_be(self):
        script = (webapp.WEB_ROOT / "public.js").read_text(encoding="utf-8")
        style = (webapp.WEB_ROOT / "public.css").read_text(encoding="utf-8")
        page = (webapp.WEB_ROOT / "public.html").read_text(encoding="utf-8")
        # the bar has no text in it, and the page asks for nothing but its own report
        self.assertIn("h('span', { class: 'redacted', role: 'img', 'aria-label': 'Name not shown' })", script)
        self.assertEqual(re.findall(r"fetch\('([^']*)'", script), ["/api/public"])
        self.assertIn("credentials: 'omit'", script)
        elsewhere = script.replace("'http://www.w3.org/2000/svg'", "")     # the name of SVG's own elements; nothing is fetched from there
        for never in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "localStorage", "cookie", "http://", "https://", "mc-heads"):
            self.assertNotIn(never, elsewhere, never)
        self.assertIn("window.print()", script)
        self.assertIn("@media print", style)
        self.assertIn("border-top: 16px solid #000", style)                 # a border: printers leave backgrounds out
        self.assertNotIn("http", style)
        self.assertEqual(re.findall(r'(?:src|href)="([^"]+)"', page), ["/favicon.svg", "/app.css", "/public.css", "/public.js"])
        self.assertIn(("/public.js", ("public.js", "text/javascript; charset=utf-8")), webapp._STATIC.items())
        self.assertNotIn("/public", webapp._STATIC)                         # the page itself is only there while switched on
        worker = (webapp.WEB_ROOT / "sw.js").read_text(encoding="utf-8")
        self.assertIn("url.pathname.startsWith('/public')", worker)


if __name__ == "__main__":
    unittest.main()

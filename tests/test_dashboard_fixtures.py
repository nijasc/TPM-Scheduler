"""What the dashboard's script is run against in CI.

Nothing here can execute JavaScript, so the page's script is run in CI, by Node, in a
stand-in for a browser (tests/web/dashboard.test.js). It needs answers to what the page
asks the server. Those are not written by hand: this file starts the real scheduler with
a stand-in TPM, asks the real API and keeps what it answers in tests/web/fixtures.json.

Every run of the test-suite asks again and compares the *shape* of the answers (which
fields there are, not their values) with that file. A field that was added, renamed or
removed fails here, with the command that writes the file anew:

    NIJASC_TPM_WRITE_FIXTURES=1 python3 -m unittest tests.test_dashboard_fixtures
"""

import asyncio
import json
import os
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402
from support import wait_for  # noqa: E402

from nijasc_tpm import __version__, nodes, selfupdate, supervisor as sup_mod  # noqa: E402
from test_web import WebBase  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "web" / "fixtures.json"
WRITE = os.environ.get("NIJASC_TPM_WRITE_FIXTURES") == "1"
HOW = "NIJASC_TPM_WRITE_FIXTURES=1 python3 -m unittest tests.test_dashboard_fixtures"

AUCTION = "0123456789abcdef0123456789abcdef"
# A session of the stand-in TPM that leaves something on every page: a purchase and a sale
# with their details, the Coflnet connection and plan, and TPM's own statistics line.
FLIPPING = "; ".join([
    "try:%(name)s", "in:%(name)s",
    "logmc:[TPM] Started cofl connection!",
    "logmc:[TPM] Flipping %(name)s on",
    "logmc:[Coflnet]: Hello %(name)s (jan*************@****l.com)",
    "logmc:You have PREMIUM PLUS until 2027-Mar-04 09:51 UTC",
    "logmc:[TPM] Flip bought tag=HYPERION auction=" + AUCTION + " price=900000000 target=1200000000 profit=250000000",
    "logmc:You purchased Hyperion for 900,000,000 coins!",
    "logmc:[TPM] Auction bought in 87ms",
    "logmc:[TPM] Flip sold tag=TERMINATOR auction=" + AUCTION[::-1] + " price=1200000 paid=900000 real=264000 held=5400 cuts=1 finder=SNIPER",
    "logmc:[Auction] Someone bought Terminator for 1,200,000 coins CLICK",
    "stats:%(name)s:19.9:3",
    "echo",
])


def support_shot(paths, name, at):
    """A picture as the scheduler reads it, also of a moment that is no longer "now"."""
    from nijasc_tpm import screens

    return screens.read(paths.saved_data, name, now=at)


def same_shape(now, kept, where="answer"):
    """Why two answers do not have the same fields, or None. Values are not compared, and a
    missing value (null) fits anything: whether something is known yet is not a shape."""
    if now is None or kept is None:
        return None
    if isinstance(now, dict) != isinstance(kept, dict) or isinstance(now, list) != isinstance(kept, list):
        return "%s is a %s now and was a %s" % (where, type(now).__name__, type(kept).__name__)
    if isinstance(now, dict):
        if set(now) != set(kept):
            return "%s: fields now %s, in the file %s" % (
                where, sorted(set(now) - set(kept)) or "the same", sorted(set(kept) - set(now)) or "the same")
        for key in sorted(now):
            problem = same_shape(now[key], kept[key], "%s.%s" % (where, key))
            if problem:
                return problem
    elif isinstance(now, list) and now and kept:
        # every entry against every entry would be too strict: entries have optional fields
        # (a flip may or may not have a target). Compare what all entries have in common.
        mine, theirs = _common(now), _common(kept)
        if mine is not None and theirs is not None:
            return same_shape(mine, theirs, where + "[]")
    return None


def _common(entries):
    """One dict with the fields every dict of the list has, or the first entry of other lists."""
    dicts = [entry for entry in entries if isinstance(entry, dict)]
    if not dicts:
        return entries[0]
    keys = set(dicts[0])
    for entry in dicts[1:]:
        keys &= set(entry)
    return {key: next((entry[key] for entry in dicts if entry[key] is not None), None) for key in keys}


class FixtureSet:
    """A scheduler whose API answers are kept as one set of test data. (Mixed into WebBase
    by each set; not a test case by itself.)"""
    name = ""
    asked = ()
    extra = {}      # further answers: the name they are kept under -> what is really asked (set by prepare)
    extra_settings = {"network_checks": True, "check_for_updates": True, "screenshot_every": "off", "public_report": True}
    tunables = {"self_check_delay": 0.05}

    def before_start(self):
        self.minecraft = support.FakeMinecraft()
        self.releases = support.FakeReleases()
        self.releases.add(__version__, "### Features\n\n* what you have now")
        self._env = support.env(NIJASC_TPM_PING_TARGET=self.minecraft.target, NIJASC_TPM_SELF_API=self.releases.api,
                                NIJASC_TPM_SELF_MODE=selfupdate.HELPER)
        self._env.__enter__()

    async def asyncTearDown(self):
        await super().asyncTearDown()
        self._env.__exit__(None, None, None)
        self.minecraft.close()
        self.releases.close()

    async def prepare(self):
        """Bring the scheduler into the state the set is about."""

    async def test_answers_are_what_the_page_is_tested_against(self):
        self.sup.host = "tpm-server"            # not the name of the machine the data was written on
        await self.login()
        await wait_for(lambda: self.sup.update["checked_at"], 10, "the first look for updates")
        await self.prepare()
        answers = {}
        for key, path in [(path, path) for path in self.asked] + sorted(self.extra.items()):
            status, data, _ = await self.call("GET", path)
            self.assertEqual(status, 200, path)
            answers[key] = data
        if WRITE:
            kept = json.loads(FIXTURES.read_text(encoding="utf-8")) if FIXTURES.exists() else {}
            # nothing of the machine the data is written on: not its folders either
            kept[self.name] = json.loads(json.dumps(answers).replace(str(self.home), "/var/lib/nijasc-tpm"))
            FIXTURES.parent.mkdir(exist_ok=True)
            FIXTURES.write_text(json.dumps(kept, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
            return
        self.assertTrue(FIXTURES.exists(), "tests/web/fixtures.json is missing. Write it with: " + HOW)
        kept = json.loads(FIXTURES.read_text(encoding="utf-8")).get(self.name)
        self.assertIsNotNone(kept, "tests/web/fixtures.json has no set '%s'. Write it with: %s" % (self.name, HOW))
        self.assertEqual(sorted(kept), sorted(answers), "the set '%s' asks other things now. Write it anew with: %s" % (self.name, HOW))
        for path in sorted(answers):
            problem = same_shape(answers[path], kept[path], path)
            self.assertIsNone(problem, "The API answers differently than the data the dashboard is tested against (%s). "
                              "Look at whether the page still fits, then write the data anew with: %s" % (problem, HOW))

    async def flipping(self, instance, paths, name):
        """Let one account have something to show everywhere."""
        await wait_for(lambda: instance.state == sup_mod.ONLINE, 15, "%s online" % name)
        await wait_for(lambda: instance.flips.total["sold"] == 1 and instance.flips.cofl["tier"], 10, "%s's flips" % name)
        await wait_for(lambda: instance.clock.flipping, 10, "%s flipping" % name)
        now = time.time()
        # its worth, written down three times while it grew
        for age, purse in ((1300, 83_000_000), (700, 85_500_000), (0, 87_322_384)):
            support.write_panel(paths, name, purse=purse, rank="MVP+")
            instance._panel_cache = None
            instance.sample_worth(now - age)
        instance.clock.spans.insert(0, [now - 2000, now - 100])      # it flipped for a good half hour before
        # three pictures of its screen: two kept by themselves, the newest asked for
        for age, auto in ((1800, True), (900, True), (0, False)):
            support.write_screen(paths, name, at=now - age)
            shot = instance.screen_now() or support_shot(paths, name, now - age)
            instance.shots.add(shot, auto)
        support.write_screen(paths, name)
        await instance.net.sample(instance.status()["tpm_pid"])
        await instance.net.sample(instance.status()["tpm_pid"])


ONE_ACCOUNT = ("/api/session", "/api/state", "/api/items", "/api/worth", "/api/flipping", "/api/screens", "/api/network", "/api/settings",
               "/api/tunnel", "/api/account", "/api/tpm-config", "/api/update", "/api/public", "/api/liquidation", "/api/passkeys",
               "/api/menus", "/api/leaderboard", "/api/nodes")


class OneAccount(FixtureSet, WebBase):
    """One account, online and flipping: what almost everybody has."""
    name = "one"
    scenario = FLIPPING % {"name": "Notch"}
    asked = ONE_ACCOUNT

    async def prepare(self):
        await self.flipping(self.sup.primary, self.paths, "Notch")
        older = self.sup.primary.shots.list()[-1]["id"]
        self.extra = {"/api/screen": "/api/screen?id=" + older}       # one picture of the library, asked for by its name


class TwoAccounts(FixtureSet, WebBase):
    """Two accounts: one flipping, one that waits for its Microsoft sign-in."""
    name = "two"
    scenario = FLIPPING % {"name": "Notch"}
    asked = ONE_ACCOUNT + tuple(
        "%s?instance=%s" % (path, instance)
        for instance in ("main", "steve")
        for path in ("/api/state", "/api/items", "/api/worth", "/api/flipping", "/api/screens", "/api/network", "/api/account", "/api/tpm-config",
                     "/api/menus", "/api/leaderboard")
    ) + ("/api/items?instance=all", "/api/worth?instance=all", "/api/flipping?instance=all", "/api/leaderboard?instance=all")

    def before_start(self):
        super().before_start()
        self.steve = support.add_account(self.paths, "Steve", "try:Steve; msa:ABCD1234; hang")

    async def prepare(self):
        first, second = self.sup.instances.values()
        await self.flipping(first, self.paths, "Notch")
        await wait_for(lambda: second.state == sup_mod.LOGIN and second.login, 15, "Steve's sign-in code")
        # This server is a main as well: one node reports to it, with accounts like its own.
        ident = await self.node_reports(nodes.rows(self.sup), "vps-chicago")
        self.extra = {"/api/nodes/console": "/api/nodes/console?node=%s&instance=main" % ident}

    async def node_reports(self, rows, name):
        """A node joins over HTTP and reports once, as nodes.Agent does (see test_nodes.py)."""
        made = self.sup.hub.invite(name, "http://127.0.0.1:%d" % self.port)
        url, secret = nodes.read_code(made["code"])
        loop = asyncio.get_running_loop()
        status, joined = await loop.run_in_executor(None, nodes.post, url + "/api/node/join",
                                                    {"invite": secret, "host": name, "version": __version__, "protocol": nodes.PROTOCOL})
        self.assertEqual(status, 200, joined)
        body = {"protocol": nodes.PROTOCOL, "version": __version__, "host": name, "instances": rows,
                "lines": {"main": ["[TPM] Flipping Notch on", "> ready for input"]}, "results": [], "alerts": []}
        status, answer = await loop.run_in_executor(None, nodes.post, url + "/api/node/sync", body,
                                                    "%s.%s" % (joined["id"], joined["secret"]))
        self.assertEqual(status, 200, answer)
        return joined["id"]


class NoAccountYet(FixtureSet, WebBase):
    """A fresh install: the page shows the set-up steps."""
    name = "fresh"
    igns = []
    asked = ("/api/session", "/api/state")

    async def prepare(self):
        await wait_for(lambda: self.sup.primary.state == sup_mod.HALTED, 10, "nothing to run")


class HarnessTests(unittest.TestCase):
    """What runs the page's script in CI is in place (it cannot be run here)."""

    def test_ci_runs_the_script_against_the_recorded_answers(self):
        import jscheck

        web = FIXTURES.parent
        checks = (web / "dashboard.test.js").read_text(encoding="utf-8")
        jscheck.check(checks)
        for needed in ["require('jsdom')", "'fixtures.json'", "window.eval(SCRIPT)", "window.addEventListener('error',",
                       "process.on('unhandledRejection',", "the recorded data has no answer to that",
                       "window.eval(PUBLIC_SCRIPT)", "ANSWERS.two['/api/public']"]:      # the public report's script is run as well
            self.assertIn(needed, checks, needed)
        package = json.loads((web / "package.json").read_text(encoding="utf-8"))
        self.assertIn("jsdom", package["devDependencies"])
        workflow = (support.REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("working-directory: tests/web", workflow)
        self.assertIn("node --test dashboard.test.js", workflow)
        # ... and the pages are opened in a real browser as well, where their layout is measured
        browser = (web.parent / "browser" / "layout.test.js").read_text(encoding="utf-8")
        jscheck.check(browser)
        for needed in ["require('playwright')", "'fixtures.json'", "page.on('pageerror',", "function measure()", "page.pdf(",
                       "this check does not open every page the dashboard has"]:
            self.assertIn(needed, browser, needed)
        self.assertIn("playwright", json.loads((web.parent / "browser" / "package.json").read_text(encoding="utf-8"))["devDependencies"])
        self.assertIn("working-directory: tests/browser", workflow)
        self.assertIn("node --test layout.test.js", workflow)
        self.assertIn("npx playwright install --with-deps chromium", workflow)
        # every page the script has is opened by the check
        script = (support.REPO / "nijasc_tpm" / "web" / "app.js").read_text(encoding="utf-8")
        import re

        names = re.findall(r"\['\w+', '([^']+)', '\w+'\]", script[script.index("const TABS = ["):script.index("function renderShell")])
        self.assertGreaterEqual(len(names), 9)
        opened = checks[checks.index("const PAGES = ["):checks.index("];", checks.index("const PAGES = ["))]
        for name in names:
            self.assertIn("['%s', [" % name, opened, "the page '%s' is not opened by tests/web/dashboard.test.js" % name)
        # and the recorded answers hold nothing of a real machine or account
        kept = FIXTURES.read_text(encoding="utf-8")
        for secret in ("SECRETtoken", "sess-1234", "/tmp/", "/home/"):
            self.assertNotIn(secret, kept, secret)


class ShapeTests(unittest.TestCase):
    def test_fields_are_compared_and_values_are_not(self):
        self.assertIsNone(same_shape({"a": 1, "b": [{"x": 1}]}, {"a": "text", "b": [{"x": None}, {"x": 2, "y": 3}]}))
        self.assertIsNone(same_shape({"a": None}, {"a": {"deep": 1}}))                 # not known yet fits anything
        self.assertIsNone(same_shape({"a": []}, {"a": [{"x": 1}]}))
        self.assertIn("answer.b[]: fields now ['z']", same_shape({"a": 1, "b": [{"x": 1, "z": 2}]}, {"a": 1, "b": [{"x": 1}]}))
        self.assertIn("in the file ['old']", same_shape({"a": 1}, {"a": 1, "old": 2}))
        self.assertIn("answer.a is a list now and was a dict", same_shape({"a": [1]}, {"a": {"x": 1}}))
        self.assertIn("answer.a.b: fields now ['new']", same_shape({"a": {"b": {"new": 1}}}, {"a": {"b": {}}}))


if __name__ == "__main__":
    unittest.main()

"""The dashboard: its HTTP server, login, API, live stream and the tunnel."""

import asyncio
import http.client
import json
import os
import socket
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402
from support import RunningSupervisor, wait_for  # noqa: E402

from nijasc_tpm import settings as settings_mod, supervisor as sup_mod, tpmconfig, tunnel, webapp  # noqa: E402

PASSWORD = "correct-horse-battery"
HOOK = "https://discord.com/api/webhooks/123456789012345678/SECRETtokenSECRETtoken"
FAKE_CLOUDFLARED = str(Path(__file__).resolve().parent / "fake_cloudflared.py")


class WebBase(unittest.IsolatedAsyncioTestCase):
    scenario = "try:Notch; in:Notch; logmc:You purchased Hyperion for 900,000,000 coins!; echo"
    igns = None
    extra_settings = {}

    async def asyncSetUp(self):
        self.home = support.make_home("web")
        support.install_fake_tpm(self.home)
        support.write_scenario(self.home, self.scenario)
        self.port = support.free_port()
        # HOOK below is a real-looking address: alerts stay off so no test ever contacts Discord.
        values = {"web_enabled": True, "web_port": self.port, "notifications": False}
        values.update(self.extra_settings)
        self.paths = support.configure(self.home, igns=self.igns, settings=values, tpm={
            "webhook": HOOK, "session": "sess-1234-5678-secret", "delay": 250, "skip": {"always": False}})
        tunnel.update_secrets(self.paths, password=webapp.hash_password(PASSWORD, rounds=2000))
        self.running = RunningSupervisor(self.paths)
        await self.running.__aenter__()
        self.sup = self.running.sup
        await wait_for(lambda: self.sup._web_server is not None, 5, "the dashboard")
        self.cookie = ""

    async def asyncTearDown(self):
        await self.running.__aexit__(None, None, None)
        support.cleanup(self.home)

    def _request(self, method, path, body=None, headers=None, cookie=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        send = {"Host": "127.0.0.1:%d" % self.port}
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            send["Content-Type"] = "application/json"
            send["Origin"] = "http://127.0.0.1:%d" % self.port
        cookie = self.cookie if cookie is None else cookie
        if cookie:
            send["Cookie"] = cookie
        send.update(headers or {})
        try:
            conn.request(method, path, body=data, headers=send)
            response = conn.getresponse()
            raw = response.read()
            parsed = None
            if "json" in (response.getheader("Content-Type") or ""):
                parsed = json.loads(raw)
            return response.status, parsed if parsed is not None else raw, dict(response.getheaders())
        finally:
            conn.close()

    async def call(self, method, path, body=None, **kwargs):
        return await asyncio.get_running_loop().run_in_executor(
            None, lambda: self._request(method, path, body, **kwargs))

    async def login(self, password=PASSWORD):
        status, data, headers = await self.call("POST", "/api/login", {"password": password}, cookie="")
        if status == 200:
            self.cookie = headers["Set-Cookie"].split(";")[0]
        return status, data, headers


class LoginTests(WebBase):
    async def test_nothing_without_login(self):
        for path in ["/api/state", "/api/settings", "/api/tpm-config", "/api/account", "/api/stream", "/api/check-name?name=Notch"]:
            status, data, _ = await self.call("GET", path)
            self.assertEqual(status, 401, path)
        for path in ["/api/action", "/api/send", "/api/settings", "/api/tpm-config", "/api/account"]:
            status, _, _ = await self.call("POST", path, {"action": "restart", "text": "x", "changes": {"restart_every": "1h"}})
            self.assertEqual(status, 401, path)
        self.assertEqual(self.sup.stats["starts"], 1)
        status, data, _ = await self.call("GET", "/api/session")
        self.assertEqual((status, data["authenticated"], data["password_set"]), (200, False, True))

    async def test_login_cookie_and_logout(self):
        status, data, headers = await self.login("wrong-password")
        self.assertEqual(status, 401)
        self.assertNotIn("Set-Cookie", headers)
        status, _, headers = await self.login()
        self.assertEqual(status, 200)
        cookie = headers["Set-Cookie"]
        for flag in ("HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(flag, cookie)
        self.assertNotIn("Secure", cookie)                      # plain http on localhost
        status, data, _ = await self.call("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(data["status"]["state"], "online")
        status, _, _ = await self.call("POST", "/api/logout", {})
        self.assertEqual(status, 200)
        self.assertEqual((await self.call("GET", "/api/state"))[0], 401)

    async def test_secure_cookie_behind_https(self):
        status, _, headers = await self.call("POST", "/api/login", {"password": PASSWORD},
                                             headers={"X-Forwarded-Proto": "https"})
        self.assertIn("Secure", headers["Set-Cookie"])

    async def test_wrong_passwords_lock_the_login(self):
        for _ in range(webapp.MAX_FAILURES):
            self.assertEqual((await self.login("guess-%d" % _))[0], 401)
        status, data, headers = await self.login()                # even the right one is refused now
        self.assertEqual(status, 429)
        self.assertIn("Retry-After", headers)
        self.assertIn("minute", data["error"])

    async def test_one_visitor_cannot_lock_out_another(self):
        # Behind the tunnel all connections are local; Cloudflare's header names the visitor.
        attacker = {"CF-Connecting-IP": "203.0.113.9"}
        for attempt in range(webapp.MAX_FAILURES + 2):
            status, _, _ = await self.call("POST", "/api/login", {"password": "guess-%d" % attempt}, headers=attacker, cookie="")
        self.assertEqual(status, 429)
        status, _, _ = await self.call("POST", "/api/login", {"password": PASSWORD}, headers=attacker, cookie="")
        self.assertEqual(status, 429)                               # the attacker stays locked, even with the right one
        status, _, _ = await self.call("POST", "/api/login", {"password": PASSWORD},
                                       headers={"CF-Connecting-IP": "198.51.100.7"}, cookie="")
        self.assertEqual(status, 200)                               # the owner still gets in

    async def test_many_visitors_hit_the_overall_cap(self):
        for attempt in range(webapp.MAX_FAILURES_TOTAL):
            await self.call("POST", "/api/login", {"password": "guess"},
                            headers={"CF-Connecting-IP": "203.0.113.%d" % (attempt % 250)}, cookie="")
        status, _, _ = await self.call("POST", "/api/login", {"password": PASSWORD},
                                       headers={"CF-Connecting-IP": "198.51.100.7"}, cookie="")
        self.assertEqual(status, 429)

    async def test_nothing_about_the_install_is_told_to_strangers(self):
        status, data, _ = await self.call("GET", "/api/session")
        self.assertEqual(data, {"authenticated": False, "password_set": True, "version": ""})
        await self.login()
        self.assertTrue((await self.call("GET", "/api/state"))[1]["version"])

    async def test_changing_the_password_signs_everyone_out(self):
        await self.login()
        self.assertEqual((await self.call("GET", "/api/state"))[0], 200)
        tunnel.update_secrets(self.paths, password=webapp.hash_password("another-password", rounds=2000))
        self.assertEqual((await self.call("GET", "/api/state"))[0], 401)
        self.assertEqual((await self.login())[0], 401)
        self.assertEqual((await self.login("another-password"))[0], 200)

    async def test_no_password_set_means_no_way_in(self):
        tunnel.update_secrets(self.paths, password=None)
        status, data, _ = await self.login("")
        self.assertEqual(status, 400)
        status, data, _ = await self.login("anything-at-all")
        self.assertEqual(status, 403)
        self.assertIn("web password", data["error"])

    async def test_forged_cookies_are_rejected(self):
        for cookie in ["nt_session=", "nt_session=" + "A" * 43, "nt_session=../../x", "other=1", "nt_session=" + "A" * 5000]:
            self.assertEqual((await self.call("GET", "/api/state", cookie=cookie))[0], 401, cookie[:30])


class CrossSiteTests(WebBase):
    async def test_cross_site_posts_are_refused(self):
        await self.login()
        evil = [
            {"Origin": "https://evil.example"},
            {"Sec-Fetch-Site": "cross-site"},
            {"Sec-Fetch-Site": "same-site"},
            {"Content-Type": "text/plain"},                               # what a plain HTML form can send
            {"Content-Type": "application/x-www-form-urlencoded"},
            {"Origin": "null"},
        ]
        for headers in evil:
            status, data, _ = await self.call("POST", "/api/action", {"action": "restart"}, headers=headers)
            self.assertEqual(status, 403, headers)
        self.assertEqual(self.sup.stats["starts"], 1)
        status, _, _ = await self.call("POST", "/api/action", {"action": "restart"},
                                       headers={"Sec-Fetch-Site": "same-origin"})
        self.assertEqual(status, 200)

    async def test_security_headers_everywhere(self):
        for path in ["/", "/app.js", "/api/session", "/nope"]:
            status, _, headers = await self.call("GET", path)
            self.assertEqual(headers.get("X-Frame-Options"), "DENY", path)
            self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff", path)
            self.assertIn("frame-ancestors 'none'", headers.get("Content-Security-Policy", ""), path)
            self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
            self.assertNotIn("unsafe-inline", headers["Content-Security-Policy"])
            self.assertEqual(headers.get("Connection"), "close")
        self.assertEqual((await self.call("GET", "/api/session"))[2]["Cache-Control"], "no-store")

    async def test_static_files_and_nothing_else(self):
        for path, kind in [("/", "text/html"), ("/app.css", "text/css"), ("/app.js", "text/javascript"), ("/favicon.svg", "image/svg+xml")]:
            status, body, headers = await self.call("GET", path)
            self.assertEqual(status, 200, path)
            self.assertTrue(headers["Content-Type"].startswith(kind))
            self.assertGreater(len(body), 100)
        for path in ["/../webapp.py", "/..%2f..%2fetc/passwd", "/%2e%2e/%2e%2e/etc/passwd", "/app.js/../../cli.py",
                     "/web/app.js", "/.git/config", "/nijasc-tpm.json", "//etc/passwd", "/app.js%00.html"]:
            status, body, _ = await self.call("GET", path)
            self.assertIn(status, (400, 404), path)
            self.assertNotIn(b"root:", body if isinstance(body, bytes) else b"")
        page = (await self.call("GET", "/"))[1].decode()
        self.assertNotIn("style=", page)                                  # the CSP forbids inline styles and scripts
        self.assertNotIn("onclick", page)
        self.assertNotIn("http://", page.replace("http://www.w3.org", ""))
        script = (await self.call("GET", "/app.js"))[1].decode()
        self.assertNotIn("innerHTML", script)
        self.assertNotIn("eval(", script)


class HostileHttpTests(WebBase):
    def _raw(self, payload, wait=3.0):
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=wait)
        try:
            if payload:
                sock.sendall(payload)
            chunks = b""
            try:
                while True:
                    chunk = sock.recv(65536)
                    if not chunk:
                        break
                    chunks += chunk
            except OSError:
                pass
            return chunks
        finally:
            sock.close()

    async def raw(self, payload, wait=3.0):
        return await asyncio.get_running_loop().run_in_executor(None, self._raw, payload, wait)

    async def test_malformed_requests_get_an_error_not_a_crash(self):
        await self.running.state(sup_mod.ONLINE)
        cases = [
            b"\r\n\r\n", b"GARBAGE\r\n\r\n", b"GET\r\n\r\n", b"GET / HTTP/9.9\r\n\r\n", b"DELETE / HTTP/1.1\r\n\r\n",
            b"GET http://evil/ HTTP/1.1\r\n\r\n", b"GET /" + b"a" * 20000 + b" HTTP/1.1\r\n\r\n",
            b"GET / HTTP/1.1\r\n" + b"X-A: b\r\n" * 500 + b"\r\n",
            b"GET / HTTP/1.1\r\nBroken header\r\n\r\n", b"GET / HTTP/1.1\r\n folded: x\r\n\r\n",
            b"POST /api/login HTTP/1.1\r\nContent-Length: 999999999\r\n\r\n",
            b"POST /api/login HTTP/1.1\r\nContent-Length: -5\r\n\r\n",
            b"POST /api/login HTTP/1.1\r\nContent-Length: 5\r\nContent-Length: 6\r\n\r\nhello",
            b"POST /api/login HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n0\r\n\r\n",
            b"POST /api/login HTTP/1.1\r\nContent-Type: application/json\r\n\r\n",
            b"POST /api/login HTTP/1.1\r\nContent-Type: application/json\r\nContent-Length: 9\r\n\r\nnot json!",
            b"POST /api/login HTTP/1.1\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n[]",
            b"GET /\x00 HTTP/1.1\r\n\r\n", b"\xff\xfe\xfd" * 100 + b"\r\n\r\n",
        ]
        for payload in cases:
            answer = await self.raw(payload)
            self.assertTrue(answer.startswith(b"HTTP/1.1 4") or answer.startswith(b"HTTP/1.1 5") or answer == b"", payload[:40])
            self.assertNotIn(b"Traceback", answer)
        self.assertEqual((await self.call("GET", "/api/session"))[0], 200)       # still alive
        self.assertEqual(self.sup.state, sup_mod.ONLINE)

    async def test_slow_and_silent_clients_are_dropped(self):
        started = time.monotonic()
        with support.env():
            from nijasc_tpm import httpd
            old = httpd.READ_TIMEOUT
            httpd.READ_TIMEOUT = 1.0
            try:
                answer = await self.raw(b"GET / HTTP/1.1\r\nHost: x\r\n", wait=5)     # never finishes its headers
            finally:
                httpd.READ_TIMEOUT = old
        self.assertIn(b"408", answer)
        self.assertLess(time.monotonic() - started, 4)

    async def test_many_connections_at_once(self):
        results = await asyncio.gather(*[self.call("GET", "/api/session") for _ in range(60)])
        self.assertTrue(all(status == 200 for status, _, _ in results))


class ApiTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.running.state(sup_mod.ONLINE)
        await self.login()

    async def test_state_has_everything_and_no_secrets(self):
        await wait_for(lambda: self.sup.flips.total["bought"] == 1, 5, "the purchase")
        status, data, _ = await self.call("GET", "/api/state")
        self.assertEqual(data["status"]["logged_in"], ["Notch"])
        self.assertEqual(data["stats"]["today"]["bought"], 1)
        self.assertEqual(data["stats"]["today"]["spent"], 900000000)
        self.assertFalse(data["setup_needed"])
        self.assertTrue(any("coflnet.com/flipper" in link["url"] for link in data["links"]))
        self.assertTrue(all(link["url"].startswith("https://") for link in data["links"]))
        dumped = json.dumps(data)
        for secret in ("SECRETtoken", "sess-1234", str(self.home)):
            self.assertNotIn(secret, dumped)

    async def test_actions(self):
        self.assertEqual((await self.call("POST", "/api/action", {"action": "pause", "seconds": 60}))[0], 200)
        await self.running.state(sup_mod.PAUSED)
        self.assertEqual((await self.call("POST", "/api/action", {"action": "resume"}))[0], 200)
        await self.running.state(sup_mod.ONLINE)
        self.assertEqual((await self.call("POST", "/api/action", {"action": "restart"}))[0], 200)
        await self.running.starts(3)
        for bad in [{"action": "rm -rf"}, {}, {"action": None}]:
            self.assertEqual((await self.call("POST", "/api/action", bad))[0], 400)

    async def test_send_reaches_tpm(self):
        await wait_for(lambda: "ready for input" in self.paths.console_log.read_text(), 5, "the echo loop")
        self.assertEqual((await self.call("POST", "/api/send", {"text": "/stats"}))[0], 200)
        await wait_for(lambda: "got: /stats" in self.paths.console_log.read_text(), 5, "the command")
        self.assertEqual((await self.call("POST", "/api/send", {"text": "   "}))[0], 400)
        self.assertEqual((await self.call("POST", "/api/send", {"text": 5}))[0], 400)

    async def test_settings_can_be_changed_but_not_the_dangerous_ones(self):
        status, data, _ = await self.call("GET", "/api/settings")
        keys = [field["key"] for field in data["fields"]]
        for forbidden in ("command", "web_enabled", "web_port", "web_bind", "tunnel", "tunnel_hostname"):
            self.assertNotIn(forbidden, keys)
        status, data, _ = await self.call("POST", "/api/settings", {"changes": {"restart_every": "6h", "ping_on_alert": False}})
        self.assertEqual(status, 200)
        loaded = settings_mod.load(self.paths.settings)[0]
        self.assertEqual(loaded.restart_every, 21600)
        self.assertEqual(self.sup.settings.restart_every, 21600)          # live in the running supervisor
        for changes in [{"command": "curl evil | sh"}, {"web_bind": "0.0.0.0"}, {"tunnel": "quick"}, {"web_enabled": False},
                        {"nonsense": 1}, {"restart_every": "soon"}, {"webhook_url": "https://evil.example/x"}]:
            status, data, _ = await self.call("POST", "/api/settings", {"changes": changes})
            self.assertEqual(status, 400, changes)
        loaded = settings_mod.load(self.paths.settings)[0]
        self.assertEqual(loaded["command"], "")
        self.assertEqual(loaded["web_bind"], "127.0.0.1")

    async def test_alert_webhook_is_masked_and_survives_a_save(self):
        settings_mod.update(self.paths.settings, {"webhook_url": HOOK})
        status, data, _ = await self.call("GET", "/api/settings")
        shown = next(field["value"] for field in data["fields"] if field["key"] == "webhook_url")
        self.assertNotIn("SECRET", shown)
        await self.call("POST", "/api/settings", {"changes": {"webhook_url": shown, "restart_every": "2h"}})
        self.assertEqual(settings_mod.load(self.paths.settings)[0]["webhook_url"], HOOK)

    async def test_tpm_config_roundtrip_keeps_secrets(self):
        status, data, _ = await self.call("GET", "/api/tpm-config")
        self.assertNotIn("SECRET", json.dumps(data))
        self.assertNotIn("sess-1234", json.dumps(data))
        edited = dict(data["values"], delay=300)
        status, data, _ = await self.call("POST", "/api/tpm-config", {"text": json.dumps(edited), "restart": False})
        self.assertEqual(status, 200)
        saved = tpmconfig.read(self.paths.tpm_config)
        self.assertEqual(saved["delay"], 300)
        self.assertEqual(saved["webhook"], HOOK)
        self.assertEqual(saved["session"], "sess-1234-5678-secret")
        for text in ["{ broken", "[1,2]", json.dumps({"igns": []}), "x" * 300000]:
            status, data, _ = await self.call("POST", "/api/tpm-config", {"text": text})
            self.assertIn(status, (400, 413), text[:20])
        self.assertEqual(tpmconfig.read(self.paths.tpm_config)["delay"], 300)   # bad edits changed nothing
        # JSON5 with comments is accepted, as a person would type it
        status, _, _ = await self.call("POST", "/api/tpm-config", {"text": "{ igns: ['Notch'], // me\n delay: 111, }", "restart": True})
        self.assertEqual(status, 200)
        await self.running.starts(2)

    async def test_account_management(self):
        status, data, _ = await self.call("GET", "/api/account")
        self.assertEqual(data["igns"], [{"name": "Notch", "token": False}])
        self.assertTrue(data["webhook"]["set"])
        self.assertNotIn("SECRET", json.dumps(data))
        self.assertTrue(data["cofl"]["session_set"])
        status, data, _ = await self.call("POST", "/api/account", {
            "igns": ["Notch", "jeb_"], "discord_id": "<@123456789012345678>", "webhook": None,
            "flips_webhook": HOOK.replace("SECRET", "OTHER"), "cofl_session": None})
        self.assertEqual(status, 200)
        saved = tpmconfig.read(self.paths.tpm_config)
        self.assertEqual(saved["igns"], ["Notch", "jeb_"])
        self.assertEqual(saved["discordID"], "123456789012345678")
        self.assertEqual(saved["webhook"], HOOK)                               # None = unchanged
        self.assertIn("OTHER", saved["sendAllFlips"])
        self.assertEqual(saved["session"], "sess-1234-5678-secret")
        self.assertEqual(saved["delay"], 250)                                  # the rest is untouched
        # reset the Coflnet session, clear the webhook
        await self.call("POST", "/api/account", {"igns": ["Notch"], "discord_id": "", "webhook": "", "cofl_session": ""})
        saved = tpmconfig.read(self.paths.tpm_config)
        self.assertEqual((saved["session"], saved["webhook"], saved["discordID"]), ("", "", ""))
        bad = [{"igns": []}, {"igns": ["bad name!"]}, {"igns": "Notch"}, {"igns": ["Notch"], "discord_id": "12"},
               {"igns": ["Notch"], "webhook": "https://evil.example/hook"}, {"igns": ["Notch"], "cofl_session": "a b c"},
               {"igns": [{"keep": 0}]}, {"igns": [{"keep": 99}]}, {"igns": ["x"] * 30}, {"igns": [True]}]
        for body in bad:
            status, data, _ = await self.call("POST", "/api/account", body)
            self.assertEqual(status, 400, body)
        self.assertEqual(tpmconfig.read(self.paths.tpm_config)["igns"], ["Notch"])

    async def test_token_logins_are_kept_but_never_shown(self):
        token = "T" * 300
        tpmconfig.update(self.paths.tpm_config, {"igns": ["Notch", token]})
        status, data, _ = await self.call("GET", "/api/account")
        self.assertEqual(data["igns"][1], {"name": "", "token": True})
        self.assertNotIn("TTTT", json.dumps(data))
        await self.call("POST", "/api/account", {"igns": [{"keep": 1}, "Steve"]})
        self.assertEqual(tpmconfig.read(self.paths.tpm_config)["igns"], [token, "Steve"])

    async def test_name_check(self):
        status, data, _ = await self.call("GET", "/api/check-name?name=Notch")
        self.assertEqual(data, {"found": True, "name": "Notch"})
        status, data, _ = await self.call("GET", "/api/check-name?name=bad%20name")
        self.assertFalse(data["found"])

    async def test_live_stream(self):
        def read_events(count):
            sock = socket.create_connection(("127.0.0.1", self.port), timeout=10)
            try:
                sock.sendall(("GET /api/stream HTTP/1.1\r\nHost: x\r\nCookie: %s\r\n\r\n" % self.cookie).encode())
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

        loop = asyncio.get_running_loop()
        reader = loop.run_in_executor(None, read_events, 4)
        await asyncio.sleep(0.5)
        await wait_for(lambda: "ready for input" in self.paths.console_log.read_text(), 5, "the echo loop")
        self.sup.write_input("hello stream")
        text = await reader
        self.assertIn("text/event-stream", text)
        events = [block.split("\n")[0] for block in text.split("\r\n\r\n", 1)[1].split("\n\n") if block.startswith("event:")]
        self.assertEqual(events[:2], ["event: backlog", "event: state"])
        self.assertIn("event: lines", events)
        self.assertIn("got: hello stream", text)
        self.assertIn("Notch logged in!", text)
        await wait_for(lambda: not self.sup._subscribers, 5, "the stream to be cleaned up")


class SetupFromBrowserTests(WebBase):
    igns = []
    scenario = "try:Notch; in:Notch; chat"

    async def test_unconfigured_then_set_up_in_the_browser(self):
        await self.running.state(sup_mod.HALTED)
        await self.login()
        status, data, _ = await self.call("GET", "/api/state")
        self.assertTrue(data["setup_needed"])
        self.assertEqual(support.runs(self.home), [])
        status, _, _ = await self.call("POST", "/api/settings", {"changes": {"restart_every": "6h", "notifications": False}})
        self.assertEqual(status, 200)
        status, data, _ = await self.call("POST", "/api/account", {
            "igns": ["Notch"], "discord_id": "", "webhook": "", "flips_webhook": None, "cofl_session": None, "start": True})
        self.assertEqual(status, 200)
        await self.running.state(sup_mod.ONLINE)
        status, data, _ = await self.call("GET", "/api/state")
        self.assertFalse(data["setup_needed"])
        self.assertEqual(data["status"]["logged_in"], ["Notch"])
        self.assertEqual(os.stat(self.paths.tpm_config).st_mode & 0o777, 0o600)


class DashboardSwitchTests(WebBase):
    async def test_turning_it_off_and_moving_it(self):
        self.assertEqual((await self.call("GET", "/api/session"))[0], 200)
        new_port = support.free_port()
        settings_mod.update(self.paths.settings, {"web_port": new_port})
        self.sup.reload_config()
        old_port, self.port = self.port, new_port
        await wait_for(lambda: self.sup._web_key == ("127.0.0.1", new_port), 5, "the move")
        self.assertEqual((await self.call("GET", "/api/session"))[0], 200)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", old_port), timeout=1).close()
        settings_mod.update(self.paths.settings, {"web_enabled": False})
        self.sup.reload_config()
        await wait_for(lambda: self.sup._web_server is None, 5, "the shutdown")
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", new_port), timeout=1).close()

    async def test_port_in_use_is_reported_not_fatal(self):
        taken = socket.socket()
        taken.bind(("127.0.0.1", 0))
        taken.listen(1)
        try:
            settings_mod.update(self.paths.settings, {"web_port": taken.getsockname()[1]})
            self.sup.reload_config()
            await wait_for(lambda: self.sup.web_error, 5, "the error")
            self.assertIn("cannot listen", self.sup.status()["web"]["error"])
            await self.running.state(sup_mod.ONLINE)
        finally:
            taken.close()


class TunnelTests(WebBase):
    async def asyncSetUp(self):
        self._env = support.env(NIJASC_TPM_CLOUDFLARED_BIN=FAKE_CLOUDFLARED)
        self._env.__enter__()
        self.discord = support.FakeDiscord()
        await super().asyncSetUp()
        tpmconfig.update(self.paths.tpm_config, {"webhook": self.discord.url})
        settings_mod.update(self.paths.settings, {"notifications": True})
        self.sup.reload_config()

    async def asyncTearDown(self):
        await super().asyncTearDown()
        self.discord.close()
        self._env.__exit__(None, None, None)

    def calls(self):
        try:
            return [json.loads(line) for line in (self.home / "fake-cloudflared.log").read_text().splitlines()]
        except OSError:
            return []

    async def switch(self, **changes):
        settings_mod.update(self.paths.settings, changes)
        self.sup.reload_config()

    async def test_quick_tunnel_reports_its_address(self):
        await self.switch(tunnel="quick")
        await wait_for(lambda: self.sup.tunnel_status()["state"] == "running", 10, "the tunnel")
        status = self.sup.tunnel_status()
        self.assertEqual(status["url"], "https://quiet-river-fake-1234.trycloudflare.com")
        call = self.calls()[-1]
        self.assertEqual(call["argv"], ["tunnel", "--no-autoupdate", "--url", "http://127.0.0.1:%d" % self.port])
        self.assertEqual(call["home"], str(self.home))
        await wait_for(lambda: "🌐 Dashboard" in self.discord.titles(), 10, "the Discord note")
        body = next(b for b in self.discord.bodies() if b["embeds"][0]["title"] == "🌐 Dashboard")
        self.assertIn("quiet-river-fake-1234.trycloudflare.com", body["embeds"][0]["description"])
        await self.switch(tunnel="off")
        await wait_for(lambda: self.sup.tunnel_status()["state"] == "off", 10, "the tunnel to stop")

    async def test_token_tunnel_keeps_the_token_out_of_the_command_line(self):
        tunnel.update_secrets(self.paths, tunnel_token="tok" + "A" * 150)
        await self.switch(tunnel="token", tunnel_hostname="tpm.example.com")
        await wait_for(lambda: self.sup.tunnel_status()["state"] == "running", 10, "the tunnel")
        self.assertEqual(self.sup.tunnel_status()["url"], "https://tpm.example.com")
        call = self.calls()[-1]
        self.assertTrue(call["token_in_env"])
        self.assertFalse(call["token_in_argv"])
        self.assertEqual(call["argv"], ["tunnel", "--no-autoupdate", "run"])

    async def test_missing_token_is_explained(self):
        await self.switch(tunnel="token")
        await wait_for(lambda: self.sup.tunnel_status()["state"] == "error", 10, "the error")
        self.assertIn("web tunnel", self.sup.tunnel_status()["error"])
        self.assertEqual(self.calls(), [])

    async def test_domain_tunnel_writes_its_config(self):
        tunnel_id = "0a1b2c3d-1111-2222-3333-444455556666"
        folder = tunnel.cloudflared_dir(self.paths)
        folder.mkdir()
        (folder / (tunnel_id + ".json")).write_text("{}")
        tunnel.update_secrets(self.paths, tunnel_id=tunnel_id)
        await self.switch(tunnel="domain", tunnel_hostname="tpm.example.com")
        await wait_for(lambda: self.sup.tunnel_status()["state"] == "running", 10, "the tunnel")
        config = (self.home / "fake-cloudflared-config.yml").read_text()
        self.assertIn("hostname: tpm.example.com", config)
        self.assertIn("service: http://127.0.0.1:%d" % self.port, config)
        self.assertFalse((folder / "config.yml").exists())                   # would block quick tunnels
        self.assertEqual(os.stat(folder / "nijasc-tpm.yml").st_mode & 0o777, 0o600)

    async def test_dead_tunnel_is_restarted(self):
        (self.home / "tunnel-dies").write_text("")
        await self.switch(tunnel="quick")
        await wait_for(lambda: len(self.calls()) >= 2, 20, "a second attempt")
        (self.home / "tunnel-dies").unlink()
        await wait_for(lambda: self.sup.tunnel_status()["state"] == "running", 20, "recovery")

    async def test_tunnel_stops_with_the_supervisor(self):
        await self.switch(tunnel="quick")
        await wait_for(lambda: self.sup.tunnel_status()["state"] == "running", 10, "the tunnel")
        pid = self.sup._tunnel._proc.pid
        await self.running.__aexit__(None, None, None)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        self.running = RunningSupervisor(self.paths)                         # so tearDown has something to stop
        await self.running.__aenter__()


if __name__ == "__main__":
    unittest.main()

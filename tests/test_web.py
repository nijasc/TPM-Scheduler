"""The dashboard: its HTTP server, login, API, live stream and the tunnel."""

import asyncio
import hashlib
import http.client
import json
import os
import re
import socket
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402
from support import RunningSupervisor, wait_for  # noqa: E402

import jscheck  # noqa: E402

from nijasc_tpm import __version__, selfupdate, settings as settings_mod, supervisor as sup_mod  # noqa: E402
from nijasc_tpm import tpmconfig, tunnel, webapp  # noqa: E402

PASSWORD = "correct-horse-battery"
HOOK = "https://discord.com/api/webhooks/123456789012345678/SECRETtokenSECRETtoken"
FAKE_CLOUDFLARED = str(Path(__file__).resolve().parent / "fake_cloudflared.py")


class WebBase(unittest.IsolatedAsyncioTestCase):
    scenario = "try:Notch; in:Notch; logmc:You purchased Hyperion for 900,000,000 coins!; echo"
    igns = None
    extra_settings = {}
    tunables = {}

    def before_start(self):
        """For tests that need something in the bot folder before the scheduler starts."""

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
        self.before_start()
        self.running = RunningSupervisor(self.paths, **self.tunables)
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

    async def test_an_address_reached_over_https_is_https_only_from_then_on(self):
        # behind the tunnel every answer says so: the page, the data, an error, the live connection
        secure = {"X-Forwarded-Proto": "https"}
        for path in ["/", "/app.js", "/api/session", "/api/state", "/nothing", "/api/public"]:
            headers = (await self.call("GET", path, headers=secure))[2]
            self.assertEqual(headers.get("Strict-Transport-Security"), "max-age=15552000", path)
        # over plain HTTP nothing of the kind is said (a browser would ignore it anyway)
        for path in ["/", "/api/session", "/api/state"]:
            self.assertNotIn("Strict-Transport-Security", (await self.call("GET", path))[2], path)
        self.assertNotIn("Strict-Transport-Security", (await self.call("GET", "/", headers={"X-Forwarded-Proto": "http"}))[2])

    async def test_no_answer_is_kept_by_a_cache_unless_it_says_how_long(self):
        # answers that say nothing about it themselves: an unknown address, a refused request, a malformed one
        await self.login()
        for method, path, body in [("GET", "/nothing", None), ("GET", "/api/nothing", None), ("GET", "/api/screen?id=none", None),
                                   ("POST", "/api/action", {"action": "nonsense"}), ("POST", "/api/items", {"action": "nonsense"}),
                                   ("GET", "/api/tpm-config?instance=nobody", None)]:
            status, _, headers = await self.call(method, path, body)
            self.assertGreaterEqual(status, 400, path)
            self.assertEqual(headers.get("Cache-Control"), "no-store", path)
        status, _, headers = await self.call("GET", "/api/state", cookie="")
        self.assertEqual((status, headers.get("Cache-Control")), (401, "no-store"))
        # what does say how long keeps its own word
        self.assertEqual((await self.call("GET", "/favicon.svg"))[2]["Cache-Control"], "no-cache")

    async def test_wrong_passwords_lock_the_login(self):
        for _ in range(webapp.MAX_FAILURES):
            self.assertEqual((await self.login("guess-%d" % _))[0], 401)
        status, data, headers = await self.login()                # even the right one is refused now
        self.assertEqual(status, 429)
        self.assertIn("Retry-After", headers)
        self.assertIn("minute", data["error"])

    async def test_one_visitor_cannot_lock_out_another(self):
        # Behind the tunnel all connections are local; Cloudflare's header names the visitor.
        self.sup.settings.values["tunnel"] = "token"
        attacker = {"CF-Connecting-IP": "203.0.113.9"}
        for attempt in range(webapp.MAX_FAILURES + 2):
            status, _, _ = await self.call("POST", "/api/login", {"password": "guess-%d" % attempt}, headers=attacker, cookie="")
        self.assertEqual(status, 429)
        status, _, _ = await self.call("POST", "/api/login", {"password": PASSWORD}, headers=attacker, cookie="")
        self.assertEqual(status, 429)                               # the attacker stays locked, even with the right one
        status, _, _ = await self.call("POST", "/api/login", {"password": PASSWORD},
                                       headers={"CF-Connecting-IP": "198.51.100.7"}, cookie="")
        self.assertEqual(status, 200)                               # the owner still gets in

    async def test_cloudflares_header_is_only_believed_behind_a_tunnel(self):
        # Without a tunnel nothing stands in front of this machine that would write the header:
        # whoever sends it wrote it themselves, and stays one visitor whatever it says.
        for attempt in range(webapp.MAX_FAILURES):
            await self.call("POST", "/api/login", {"password": "guess"}, headers={"CF-Connecting-IP": "203.0.113.%d" % attempt}, cookie="")
        status, _, _ = await self.call("POST", "/api/login", {"password": PASSWORD}, headers={"CF-Connecting-IP": "198.51.100.7"}, cookie="")
        self.assertEqual(status, 429)

    async def test_one_ipv6_network_is_one_visitor(self):
        # one line at home has 2^64 addresses: they are counted together
        self.assertEqual(webapp.network_of("2001:db8:1:2:aaaa:bbbb:cccc:dddd"), "2001:db8:1:2::/64")
        self.assertEqual(webapp.network_of("::ffff:203.0.113.9"), "203.0.113.9")
        self.assertEqual([webapp.network_of(text) for text in ("203.0.113.9", "?", "", "garbage")], ["203.0.113.9", "?", "", "garbage"])
        self.sup.settings.values["tunnel"] = "token"
        for attempt in range(webapp.MAX_FAILURES):
            await self.call("POST", "/api/login", {"password": "guess"}, headers={"CF-Connecting-IP": "2001:db8:1:2::%x" % (attempt + 1)}, cookie="")
        status, _, _ = await self.call("POST", "/api/login", {"password": PASSWORD}, headers={"CF-Connecting-IP": "2001:db8:1:2:ffff::9"}, cookie="")
        self.assertEqual(status, 429)                               # the same network: locked
        status, _, _ = await self.call("POST", "/api/login", {"password": PASSWORD}, headers={"CF-Connecting-IP": "2001:db8:1:3::1"}, cookie="")
        self.assertEqual(status, 200)                               # the one next to it is somebody else

    async def test_a_new_password_set_on_the_server_lifts_the_lock(self):
        # somebody guessed until the sign-in was locked for everybody behind this address ...
        for attempt in range(webapp.MAX_FAILURES):
            self.assertEqual((await self.login("guess-%d" % attempt))[0], 401)
        self.assertEqual((await self.login())[0], 429)
        # ... the owner sets the password again on the server (nijasc-tpm web password): only they can
        tunnel.update_secrets(self.paths, password=webapp.hash_password("brand-new-password", rounds=2000))
        self.assertEqual((await self.login(PASSWORD))[0], 401)             # the old one is gone, and counted
        self.assertEqual((await self.login("brand-new-password"))[0], 200)
        # wrong ones are counted against the new one as before
        for attempt in range(webapp.MAX_FAILURES):
            await self.login("guess-%d" % attempt)
        self.assertEqual((await self.login("brand-new-password"))[0], 429)

    async def test_plain_http_through_the_tunnel_is_sent_on_to_https(self):
        plain = {"X-Forwarded-Proto": "http", "Host": "tpm.example.com"}
        # without a tunnel the header says nothing here: a proxy of the owner's own may well speak plain http
        self.assertEqual((await self.call("GET", "/", headers=plain))[0], 200)
        self.sup.settings.values["tunnel"] = "token"
        status, _, headers = await self.call("GET", "/?v=1", headers=plain)
        self.assertEqual((status, headers["Location"], headers["Cache-Control"]), (301, "https://tpm.example.com/?v=1", "no-store"))
        status, _, headers = await self.call("GET", "/api/state", headers=plain)
        self.assertEqual((status, headers["Location"]), (301, "https://tpm.example.com/api/state"))
        # a password is not taken over plain http, and nothing is done
        status, data, headers = await self.call("POST", "/api/login", {"password": PASSWORD}, headers=plain, cookie="")
        self.assertEqual(status, 403)
        self.assertNotIn("Set-Cookie", headers)
        # a host that is no host is not made into an address
        status, _, headers = await self.call("GET", "/", headers=dict(plain, Host="evil.example/x?y"))
        self.assertEqual(status, 403)
        self.assertNotIn("Location", headers)
        # over https it is served, and without the header (this machine itself) too
        self.assertEqual((await self.call("GET", "/", headers={"X-Forwarded-Proto": "https", "Host": "tpm.example.com"}))[0], 200)
        self.assertEqual((await self.call("GET", "/"))[0], 200)

    async def test_many_visitors_hit_the_overall_cap(self):
        self.sup.settings.values["tunnel"] = "token"
        for attempt in range(webapp.MAX_FAILURES_TOTAL):
            await self.call("POST", "/api/login", {"password": "guess"},
                            headers={"CF-Connecting-IP": "203.0.113.%d" % (attempt % 250)}, cookie="")
        status, _, _ = await self.call("POST", "/api/login", {"password": PASSWORD},
                                       headers={"CF-Connecting-IP": "198.51.100.7"}, cookie="")
        self.assertEqual(status, 429)

    async def test_nothing_about_the_install_is_told_to_strangers(self):
        status, data, _ = await self.call("GET", "/api/session")
        self.assertEqual(data, {"authenticated": False, "password_set": True, "passkey": False, "version": ""})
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
        for path, kind in [("/", "text/html"), ("/app.css", "text/css"), ("/app.js", "text/javascript"), ("/favicon.svg", "image/svg+xml"),
                           # what makes the page installable as an app
                           ("/manifest.webmanifest", "application/manifest+json"), ("/sw.js", "text/javascript"),
                           ("/icon-192.png", "image/png"), ("/icon-512.png", "image/png"), ("/icon-maskable-512.png", "image/png"),
                           ("/apple-touch-icon.png", "image/png")]:
            status, body, headers = await self.call("GET", path)
            self.assertEqual(status, 200, path)
            self.assertTrue(headers["Content-Type"].startswith(kind), path)
            self.assertGreater(len(body if isinstance(body, bytes) else json.dumps(body)), 100, path)   # the manifest arrives parsed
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

    async def test_requests_made_to_trip_a_handler_get_an_answer_and_one_line_in_the_log(self):
        await self.running.state(sup_mod.ONLINE)
        with self.assertLogs("nijasc_tpm", level="ERROR") as logged, mock.patch.object(type(self.sup), "request_restart", side_effect=RuntimeError("boom")):
            # nobody is signed in for these
            status, _, headers = await self.call("GET", "/app.js?v=%C3%A9")                # a version that is no fingerprint
            self.assertEqual((status, "no-store" in headers["Cache-Control"]), (200, True))
            status, data, _ = await self.call("POST", "/api/login", b'{"password":"\\ud800"}')   # half a character
            self.assertEqual((status, data["error"]), (400, "The request was not valid JSON."))
            status, data, _ = await self.call("POST", "/api/login", {"password": PASSWORD}, headers={"Origin": "http://["})
            self.assertEqual(status, 403)
            self.assertEqual((await self.call("POST", "/api/login", b'{"password": NaN}'))[0], 400)
            self.assertEqual((await self.call("POST", "/api/login", b'{"a":' + b"[" * 20000 + b"]" * 20000 + b"}"))[0], 400)
            # signed in: text that is none, a number that is none
            await self.login()
            self.assertEqual((await self.call("POST", "/api/send", b'{"text":"\\ud800"}'))[0], 400)
            self.assertEqual((await self.call("POST", "/api/action", b'{"action":"pause","seconds":NaN}'))[0], 400)
            self.assertEqual((await self.call("POST", "/api/action", b'{"action":"pause","seconds":Infinity}'))[0], 400)
            # ... and a number too large to be one is read as Infinity just the same
            self.assertEqual((await self.call("POST", "/api/action", b'{"action":"pause","seconds":1e999}'))[0], 400)
            self.assertEqual((await self.call("POST", "/api/login", b'{"password": "x", "n": [-1e999]}'))[0], 400)
            # a handler that fails for a reason of its own: an answer, and a line that says what
            status, data, _ = await self.call("POST", "/api/action", {"action": "restart"})
            self.assertEqual((status, data), (500, {"error": "That request could not be handled."}))
        failed = [line for line in logged.output if "dashboard request failed" in line]
        self.assertEqual(len(failed), 1, logged.output)
        self.assertIn("POST /api/action: RuntimeError: boom", failed[0])
        self.assertNotIn("Traceback", "\n".join(logged.output))
        # the dashboard is still there, and nothing was paused or restarted
        status, state, _ = await self.call("GET", "/api/state")
        self.assertEqual((status, state["status"]["paused"], state["status"]["state"]), (200, False, "online"))
        self.assertEqual(self.sup.stats["starts"], 1)

    async def test_an_answer_never_holds_a_number_a_browser_cannot_read(self):
        from nijasc_tpm.httpd import Response

        body = Response.json({"a": float("nan"), "b": [1.5, float("inf"), {"c": float("-inf")}], "d": "NaN"}).body
        self.assertEqual(json.loads(body), {"a": None, "b": [1.5, None, {"c": None}], "d": "NaN"})
        self.assertNotIn(b"NaN,", body)
        # a pause for a time that is no time is a pause until it is resumed, and the state stays readable
        await self.login()
        await self.running.state(sup_mod.ONLINE)
        self.sup.request_pause(float("nan"))
        await self.running.state(sup_mod.PAUSED)
        status, state, _ = await self.call("GET", "/api/state")
        self.assertEqual((status, state["status"]["paused"]), (200, True))

    async def test_signing_out_without_a_session_writes_nothing(self):
        sessions = self.paths.web_sessions
        await self.login()
        before = sessions.stat().st_mtime_ns
        for cookie in ("nt_session=nobody", "nt_session=" + "x" * 150, ""):
            status, _, _ = await self.call("POST", "/api/logout", {}, cookie=cookie)
            self.assertEqual(status, 200)
        self.assertEqual(sessions.stat().st_mtime_ns, before)
        self.assertEqual((await self.call("GET", "/api/state"))[0], 200)
        self.assertEqual((await self.call("POST", "/api/logout", {}))[0], 200)
        self.assertEqual((await self.call("GET", "/api/state"))[0], 401)
        self.assertNotIn(hashlib.sha256(self.cookie.split("=", 1)[1].encode()).hexdigest(), sessions.read_text())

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
        # These once ended in an exception that nobody caught: no answer, and a traceback in the
        # log for each. An address that cannot be read, a length that only looks like a number,
        # a body nested deeper than Python goes, and "//host/path".
        for payload in [b"GET //[ HTTP/1.1\r\n\r\n", b"GET /?a=[ HTTP/1.1\r\n\r\n", b"POST /api/login HTTP/1.1\r\nContent-Length: \xb2\r\n\r\n",
                        b"POST /api/login HTTP/1.1\r\nContent-Type: application/json\r\nContent-Length: 2000\r\n\r\n" + b"[" * 2000,
                        b"GET //x/api/state HTTP/1.1\r\n\r\n", b"GET //x/api/public HTTP/1.1\r\n\r\n",
                        b"GET /?" + b"&".join(b"a%d=1" % index for index in range(200)) + b" HTTP/1.1\r\n\r\n"]:
            before = self.paths.scheduler_log.read_text(encoding="utf-8", errors="replace").count("dashboard request failed") if self.paths.scheduler_log.exists() else 0
            answer = await self.raw(payload)
            if payload.startswith(b"GET /?a=["):
                self.assertTrue(answer.startswith(b"HTTP/1.1 200"), answer[:60])       # a bracket in a question is just text
            else:
                self.assertTrue(answer.startswith(b"HTTP/1.1 400"), (payload[:40], answer[:60]))
            after = self.paths.scheduler_log.read_text(encoding="utf-8", errors="replace").count("dashboard request failed") if self.paths.scheduler_log.exists() else 0
            self.assertEqual(after, before, payload[:40])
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

    async def test_the_console_never_shows_a_secret_it_knows(self):
        # TPM does not print them. If anything does, the Coflnet session and a webhook's token
        # are taken out before the line reaches the console, the log file or a browser.
        await wait_for(lambda: "ready for input" in self.paths.console_log.read_text(), 5, "the echo loop")
        self.sup.write_input("my session is sess-1234-5678-secret and I post to " + HOOK)
        await wait_for(lambda: any("got: my session" in line for line in self.sup.recent_lines()), 5, "the echo")
        shown = "\n".join(self.sup.recent_lines()) + self.paths.console_log.read_text()
        self.assertNotIn("sess-1234-5678-secret", shown)
        self.assertNotIn("SECRETtoken", shown)
        self.assertIn("my session is [hidden]", shown)

    async def test_a_live_stream_ends_with_its_session(self):
        def read_until_closed(cookie, seconds):
            sock = socket.create_connection(("127.0.0.1", self.port), timeout=seconds)
            try:
                sock.sendall(("GET /api/stream HTTP/1.1\r\nHost: x\r\nCookie: %s\r\n\r\n" % cookie).encode())
                data, deadline = b"", time.monotonic() + seconds
                while time.monotonic() < deadline:
                    try:
                        chunk = sock.recv(65536)
                    except OSError:
                        break
                    if not chunk:
                        return True, data
                    data += chunk
                return False, data
            finally:
                sock.close()

        loop = asyncio.get_running_loop()
        # signed out: what follows is not sent to that browser any more
        reader = loop.run_in_executor(None, read_until_closed, self.cookie, 12)
        await asyncio.sleep(1.0)
        self.assertEqual((await self.call("POST", "/api/logout", {}))[0], 200)
        closed, data = await reader
        self.assertTrue(closed, "the live connection went on after signing out")
        self.assertIn(b"event: state", data)
        # the password is changed on the server, to lock somebody out: their open page hears nothing more
        self.assertEqual((await self.login())[0], 200)
        reader = loop.run_in_executor(None, read_until_closed, self.cookie, 12)
        await asyncio.sleep(1.0)
        tunnel.update_secrets(self.paths, password=webapp.hash_password("another-password", rounds=2000))
        closed, _ = await reader
        self.assertTrue(closed, "the live connection went on after the password was changed")
        # a session that is good keeps its stream
        self.assertEqual((await self.login("another-password"))[0], 200)
        closed, data = await loop.run_in_executor(None, read_until_closed, self.cookie, 5)
        self.assertFalse(closed)
        self.assertGreaterEqual(data.count(b"event: state"), 2)

    async def test_a_webhook_typed_into_the_config_as_text_has_to_be_one(self):
        shown = dict((await self.call("GET", "/api/tpm-config"))[1]["values"])
        before = self.paths.tpm_config.read_text()
        for key in ("webhook", "sendAllFlips"):
            for bad in ("http://169.254.169.254/latest/meta-data", "https://evil.example/hook", "https://discord.com.evil.example/api/webhooks/1/x",
                        ["https://evil.example/a"]):
                status, data, _ = await self.call("POST", "/api/tpm-config", {"text": json.dumps(dict(shown, **{key: bad}))})
                self.assertEqual(status, 400, (key, bad))
                self.assertIn(key, data["error"])
        self.assertEqual(self.paths.tpm_config.read_text(), before)
        # the one that is saved stays (it comes back as the placeholder), and a real new one is taken
        good = "https://discord.com/api/webhooks/123456789012345678/AbCdEf-_0123456789abcdef"
        status, data, _ = await self.call("POST", "/api/tpm-config", {"text": json.dumps(dict(shown, sendAllFlips=good))})
        self.assertEqual(status, 200, data)
        saved = tpmconfig.read(self.paths.tpm_config)
        self.assertEqual((saved["sendAllFlips"], saved["webhook"]), (good, HOOK))

    async def test_the_server_that_may_control_the_bot_cannot_be_changed_from_here(self):
        # TPM's "backend" is sent the webhook and may control the bot: a stolen session must not be able to set it
        status, data, _ = await self.call("GET", "/api/tpm-config")
        self.assertEqual(status, 200)
        shown = dict(data["values"])
        for value in ("wss://evil.example:1241", "wss://sky.coflnet.com/x", " x "):
            status, data, _ = await self.call("POST", "/api/tpm-config", {"text": json.dumps(dict(shown, backend=value))})
            self.assertEqual(status, 400, value)
            self.assertIn("backend", data["error"])
        self.assertNotIn("evil.example", self.paths.tpm_config.read_text())
        # everything else is saved as before, with the key left as it is, left out or empty
        for edited in (dict(shown, delay=321), {key: value for key, value in dict(shown, delay=322).items() if key != "backend"}, dict(shown, backend="", delay=323)):
            status, data, _ = await self.call("POST", "/api/tpm-config", {"text": json.dumps(edited)})
            self.assertEqual(status, 200, data)
        self.assertEqual(tpmconfig.read(self.paths.tpm_config)["delay"], 323)
        # one that was set on the server stays, and can still not be changed here
        tpmconfig.update(self.paths.tpm_config, {"backend": "wss://mine.example:1241"})
        status, data, _ = await self.call("GET", "/api/tpm-config")
        self.assertEqual(data["values"]["backend"], "wss://mine.example:1241")
        self.assertEqual((await self.call("POST", "/api/tpm-config", {"text": json.dumps(dict(data["values"], delay=324))}))[0], 200)
        self.assertEqual((await self.call("POST", "/api/tpm-config", {"text": json.dumps(dict(data["values"], backend=""))}))[0], 400)
        self.assertEqual(tpmconfig.read(self.paths.tpm_config)["backend"], "wss://mine.example:1241")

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


class StaticFileTests(unittest.TestCase):
    """The page itself. There is no JavaScript engine here, so this is a sanity check."""

    def test_script_is_well_formed(self):
        text = (webapp.WEB_ROOT / "app.js").read_text(encoding="utf-8")
        jscheck.check(text)
        for broken in ["function a() { return [1, 2); }", "const a = 'x;\n", "if (a) { b(); ", "/* never closed"]:
            with self.assertRaises(jscheck.JsError, msg=broken):
                jscheck.check(broken)

    def test_a_name_declared_twice_is_caught(self):
        # A second "const HOUR" at the top of a test file once went out: the file did not load,
        # none of its checks ran, and the build that a release waits for failed.
        for fine in ["const a = 1; function f() { const a = 2; } for (const x of y) { } for (const x of z) { }",
                     "function a() {} function b() { function a() {} }",
                     "const { a, b: c, ...d } = e; const [f, [g, h]] = i; let j;",
                     "const { a = [b, c] } = d; const b = 1; const c = 2;",
                     "const x = function a() {}; const a = 1;",
                     "const o = { const: 1, let: 2 }; const t = `${(() => { const o = 1; return o; })()}`;",
                     "switch (a) { case 1: { const b = 1; break; } case 2: { const b = 2; break; } }",
                     "class A { b() { const c = 1; } d() { const c = 2; } }",
                     "const a = (b) => { const { c } = b; return c; }; const d = (b) => { const { c } = b; return c; };"]:
            jscheck.check(fine)
        for twice in ["const HOUR = 1;\nfunction f() {}\nconst HOUR = 2;", "let a; const a = 1;", "const { a, b } = c; const b = 1;",
                      "const { a: b } = c; let b;", "const [a, [b]] = c; class b {}", "function a() {}\nconst a = 1;", "class A {}\nclass A {}",
                      "function f() { const a = 1; if (x) { const a = 2; } const a = 3; }", "for (const [key, key] of x) {}",
                      "switch (a) { case 1: const b = 1; break; case 2: const b = 2; }", "const { a, ...b } = c; const b = 2;",
                      # two functions of one name: the language allows it, and the later one silently takes the place of
                      # the earlier. That is how an account switch once ran a function of the danger zone.
                      "function a() {} function a() {}", "function forget() { one(); }\nfunction other() {}\nfunction forget() { two(); }",
                      "(() => { function a() {} async function a() {} })();"]:
            with self.assertRaises(jscheck.JsError, msg=twice) as caught:
                jscheck.check(twice)
            self.assertIn("declared twice", str(caught.exception))
        with self.assertRaises(jscheck.JsError) as caught:
            jscheck.check("const HOUR = 1;\n\nconst HOUR = 2;")
        self.assertEqual(str(caught.exception), "line 3: 'HOUR' is declared twice in the same scope (first on line 1)")

    def test_every_tab_has_its_page(self):
        import re

        text = (webapp.WEB_ROOT / "app.js").read_text(encoding="utf-8")
        tabs = re.findall(r"\['(\w+)', '[^']+', '\w+'\]", text[text.index("const TABS = ["):text.index("function renderShell")])
        self.assertEqual(tabs, ["overview", "nodes", "items", "liquidate", "stats", "network", "leaderboard", "console", "screens", "settings", "accounts", "config",
                                "coflnet", "danger"])
        # the top row shows six places; every page is in exactly one of them
        nav = re.search(r"const NAV = (\[\[.*?\]\]);", text).group(1)
        groups = [re.findall(r"'(\w+)'", group) for group in re.findall(r"\[([^\[\]]+)\]", nav)]
        self.assertEqual([group[0] for group in groups], ["overview", "items", "stats", "leaderboard", "console", "settings"])
        # six in one row at the bottom of a phone: a long name stands there in short, drawn by the
        # style sheet, and the button is still called by its whole name
        self.assertIn("const SHORT_NAMES = { stats: 'Stats', leaderboard: 'Leaders' };", text)
        self.assertIn("'aria-label': short ? label : null", text)
        css = (webapp.WEB_ROOT / "app.css").read_text(encoding="utf-8")
        self.assertIn(".tab span[data-short]::after { content: attr(data-short); font-size: 10.5px; }", css)
        self.assertEqual(sorted(page for group in groups for page in group), sorted(tabs))
        for tab in tabs:
            self.assertRegex(text, r"\b%s: mount\w+" % tab)                    # opening it calls something
        for function in re.findall(r": (mount\w+)", text):
            self.assertRegex(text, r"function %s\(view\)" % function)          # ... that exists
        # every icon that is asked for is one that is drawn
        icons = set(re.findall(r"^    (\w+): \[\[", text, re.M))
        for name in set(re.findall(r"icon\('(\w+)'\)", text)) | set(re.findall(r"icon: '(\w+)'", text)):
            self.assertIn(name, icons, name)
        # charts: one measure each, taken from the fields the server sends
        from nijasc_tpm import netstat
        for key in re.findall(r"\{ key: '(\w+)', title:", text):
            self.assertIn(key, netstat.FIELDS, key)
        for area in re.findall(r"^    \['(\w+)', '[^']+', '\w+', '", text, re.M):
            self.assertIn(area, netstat.AREAS, area)

    def test_item_pictures_and_links_are_built_from_checked_parts(self):
        text = (webapp.WEB_ROOT / "app.js").read_text(encoding="utf-8")
        for needle in ["const ITEM_TAG = /^[A-Z0-9_:-]{1,60}$/;", "const AUCTION_ID = /^[0-9a-f]{32}$/;",
                       "if (typeof tag === 'string' && ITEM_TAG.test(tag)) {",
                       "img.src = COFL_ICON + encodeURIComponent(tag);",
                       "if (typeof auction === 'string' && AUCTION_ID.test(auction)) return 'https://sky.coflnet.com/auction/' + auction;",
                       "if (typeof tag === 'string' && ITEM_TAG.test(tag)) return 'https://sky.coflnet.com/item/' + encodeURIComponent(tag);"]:
            self.assertIn(needle, text, needle)
        self.assertEqual(text.count("COFL_ICON +"), 1)                    # the one place a picture's address is put together
        self.assertEqual(text.count("sky.coflnet.com/auction/"), 1)
        # pictures may come from Coflnet and nowhere else new, and they are asked for without a referrer
        policy = dict(webapp.SECURITY_HEADERS)["Content-Security-Policy"]
        self.assertIn("img-src 'self' data: https://mc-heads.net https://sky.coflnet.com;", policy)
        self.assertIn("referrerPolicy: 'no-referrer'", text)
        self.assertIn(("Referrer-Policy", "no-referrer"), webapp.SECURITY_HEADERS)
        # selling asks first and sends the keys of exactly the items that were shown
        self.assertIn("await itemsAction(account, 'sell', items.map((item) => item.key));", text)
        self.assertLess(text.index("const sure = await confirmDialog({ title: 'Sell '"), text.index("await itemsAction(account, 'sell'"))
        # ... to the account the items belong to, also when the page shows several
        self.assertIn("{ action: action, account: account.name, instance: account.instance, items: items }", text)
        styles = (webapp.WEB_ROOT / "app.css").read_text(encoding="utf-8")
        for name in (".inv-cell", ".item-icon", ".inv-gap", ".item-line", ".section-title"):
            self.assertIn(name + " ", styles, name)

    def test_overview_shows_what_matters_and_always_the_inventory(self):
        text = (webapp.WEB_ROOT / "app.js").read_text(encoding="utf-8")
        overview = text[text.index("function mountOverview(view)"):text.index("function overviewInventory(")]
        # state and account, three numbers, today in a line, the inventory, the latest flips: nothing else
        self.assertEqual(re.findall(r"keyed\((?:view|left|right), '(\w+)'", overview),
                         ["alerts", "hero", "money", "flipping", "today", "columns", "inventory", "recent"])
        self.assertIn("if (Date.now() - S.items.at > 10000) loadItems();", overview)
        for elsewhere in ["chartCard(", "worthCard(", "profitCard(", "linksCard(", "coflSettingsCard(", "coflCard(", "'peek'", "statTile("]:
            self.assertNotIn(elsewhere, overview, elsewhere)
        # the flipping card: time, profit, profit per hour, over the line of the worth from its start to its end
        flipping = text[text.index("function flippingCard()"):text.index("// ------------------------------------------------------ worth over time")]
        for needle in ("figure('Flipping time',", "figure('Profit',", "figure('Per hour',", "data.start.total", "data.end.total", "data.per_hour",
                       "ends: true", "above: figures", "}, data.points, long);"):
            self.assertIn(needle, flipping, needle)
        self.assertIn("data = await api(scoped('/api/flipping?span=' + span, true));", text)
        self.assertIn("const FLIP_SPANS = [['today', 'Today'], ['7d', '7 days'], ['30d', '30 days']];", text)
        from nijasc_tpm import flipclock
        self.assertEqual([list(entry) for entry in flipclock.SPANS], [["today", "Today"], ["7d", "7 days"], ["30d", "30 days"]])
        statistics = text[text.index("function mountStats(view)"):text.index("function mountCoflnet(view)")]
        self.assertEqual(re.findall(r"keyed\(view, '(\w+)'", statistics), ["tiles", "worth", "profit", "chart", "recent"])
        coflnet = text[text.index("function mountCoflnet(view)"):text.index("function chartCard(days)")]
        for here in ("coflCard(", "coflSettingsCard("):
            self.assertIn(here, coflnet, here)
        # three numbers, and the inventory is not one of them
        tiles = text[text.index("function moneyTiles(money)"):text.index("async function loadItems()")]
        self.assertEqual(tiles.count("statTile("), 3)
        self.assertNotIn("money.inventory", tiles)
        # with several accounts and none chosen, the first page is about all of them: their sums and each in a row
        fleet = text[text.index("function mountFleet(view)"):text.index("function mountOverview(view)")]
        self.assertEqual(re.findall(r"keyed\(view, '(\w+)'", fleet), ["alerts", "money", "flipping", "today", "accounts", "latest"])
        self.assertIn("if (showingAll()) { mountFleet(view); return; }", overview)
        row = text[text.index("function accountsCard()"):text.index("function mountFleet(view)")]
        for needle in ("face(entry, 'lg')", "entry.money.total", "flip.profit", "flip.per_hour", "flip.seconds", "chooseAccount(entry.id)",
                       "act('pause', mine,", "act('restart', mine,"):
            self.assertIn(needle, row, needle)
        # the inventory is drawn for every account, and loading the items redraws the page it is on
        self.assertIn("accounts.map((account) => inventoryCard(account, Boolean(account.live && running), accounts.length > 1))", text)
        self.assertIn("if (view && S.tab === 'overview') mountOverview(view);\n  }\n\n  function mountItems(view) {", text)
        self.assertNotIn("function accessCard(", text)

    def test_update_everything_is_one_button(self):
        text = (webapp.WEB_ROOT / "app.js").read_text(encoding="utf-8")
        self.assertIn("const data = await run(api('/api/update', { action: 'everything' }));", text)
        self.assertEqual(text.count("onclick: updateEverything"), 2)             # next to the account, and under Settings
        # where the dashboard may not install a version, it hands out the command instead of a dead end
        self.assertEqual(text.count("commandBox(up.command || 'sudo nijasc-tpm self-update')"), 1)
        self.assertEqual(text.count("commandBox(status.command || 'sudo nijasc-tpm self-update')"), 1)
        self.assertEqual(selfupdate.UPDATE_COMMAND, "curl -fsSL https://raw.githubusercontent.com/nijasc/TPM-Scheduler/main/update.sh | sudo bash")
        self.assertIn(selfupdate.UPDATE_COMMAND, (support.REPO / "README.md").read_text())
        self.assertTrue((support.REPO / "update.sh").exists())

    def test_release_notes_always_have_something_to_show(self):
        text = (webapp.WEB_ROOT / "app.js").read_text(encoding="utf-8")
        notes = text[text.index("async function showChangelog(which)"):text.index("async function installUpdate()")]
        # pending if asked for and there, else what the last update brought, else the installed version's notes
        self.assertLess(notes.index("let notes = data.history || [];"), notes.index("notes = data.pending;"))
        self.assertLess(notes.index("notes = data.pending;"), notes.index("notes = data.recent;"))
        self.assertIn("'The notes could not be loaded from GitHub: ' + data.status.check_error", notes)
        self.assertIn("section.items.map(changelogItem)", text)
        self.assertIn("match[1] === 'tpm' ? 'TPM' : words(match[1])", text)

    def test_price_cuts_ask_first_and_say_what_they_mean(self):
        text = (webapp.WEB_ROOT / "app.js").read_text(encoding="utf-8")
        cut = text[text.index("async function cutPrice(account, entry)"):text.index("function auctionsCard(account, can)")]
        self.assertLess(cut.index("const sure = await confirmDialog("), cut.index("await itemsAction(account, 'cut', entry.key)"))
        for needle in ["if (!entry.cut) {", "'Hypixel takes its listing fee once more.'", "'What it cost is not known, so nothing checks whether this price still earns coins.'"]:
            self.assertIn(needle, cut, needle)
        self.assertIn("entry.key ? button('Cut',", text)
        for key in ("afterHours", "percent", "maxCuts", "allowLoss", "priceCuts"):
            self.assertIn("    %s: ['" % key, text, key)

    def test_installable_as_an_app(self):
        import struct

        manifest = json.loads((webapp.WEB_ROOT / "manifest.webmanifest").read_text(encoding="utf-8"))
        self.assertEqual((manifest["start_url"], manifest["scope"], manifest["display"]), ("/", "/", "standalone"))
        sizes = {}
        for entry in manifest["icons"]:
            self.assertIn(entry["src"], webapp._STATIC, entry)                 # every icon it names is served
            if entry["type"] == "image/png":
                data = (webapp.WEB_ROOT / webapp._STATIC[entry["src"]][0]).read_bytes()
                self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
                width, height = struct.unpack(">II", data[16:24])
                self.assertEqual("%dx%d" % (width, height), entry["sizes"], entry)
                sizes[entry["purpose"]] = sizes.get(entry["purpose"], []) + [width]
        self.assertEqual((sorted(sizes["any"]), sizes["maskable"]), ([192, 512], [512]))
        page = (webapp.WEB_ROOT / "index.html").read_text(encoding="utf-8")
        for needle in ['<link rel="manifest" href="/manifest.webmanifest">', '<link rel="apple-touch-icon" href="/apple-touch-icon.png">',
                       'viewport-fit=cover', '<meta name="theme-color"', '<meta name="apple-mobile-web-app-capable" content="yes">']:
            self.assertIn(needle, page, needle)
        policy = dict(webapp.SECURITY_HEADERS)["Content-Security-Policy"]
        for directive in ("manifest-src 'self'", "worker-src 'self'", "default-src 'none'"):
            self.assertIn(directive, policy)
        script = (webapp.WEB_ROOT / "app.js").read_text(encoding="utf-8")
        self.assertIn("navigator.serviceWorker.register('/sw.js')", script)
        self.assertIn("window.addEventListener('beforeinstallprompt',", script)

    def test_every_class_a_page_uses_has_a_style_and_every_style_is_used(self):
        # Nothing here ever looks at the pages, so a class that is written into a page without
        # a rule for it is a layout that silently is not there; and a rule nobody uses is dead
        # weight that the next change has to read around.
        web = webapp.WEB_ROOT
        style = re.sub(r"/\*.*?\*/", "", (web / "app.css").read_text(encoding="utf-8") + (web / "public.css").read_text(encoding="utf-8"), flags=re.S)
        ruled = set(re.findall(r"\.([A-Za-z_][A-Za-z0-9_-]*)", style))
        scripts = {name: (web / name).read_text(encoding="utf-8") for name in ("app.js", "public.js")}
        for name, script in scripts.items():
            used = set()
            for match in re.finditer(r"(?:class|variant): '([^']*)'", script):
                used.update(match.group(1).split())
            used.update(re.findall(r"classList\.(?:add|toggle|remove)\('([a-z0-9-]+)'", script))
            # a class that ends in "-" is the start of one that is put together ("mc-" + colour)
            missing = sorted(token for token in used if token not in ruled and not token.endswith("-"))
            self.assertEqual(missing, [], "%s uses classes that have no style" % name)
        everything = "".join(scripts.values()) + (web / "index.html").read_text(encoding="utf-8") + (web / "public.html").read_text(encoding="utf-8")
        unused = []
        for token in sorted(ruled):
            if re.search(r"(?<![A-Za-z0-9_-])" + re.escape(token) + r"(?![A-Za-z0-9_-])", everything):
                continue
            # put together in the script: "a" + an ANSI colour number, "mc-" + a colour, "rarity-" + a colour ...
            if re.fullmatch(r"a[0-9]{2}", token) or any(token.startswith(prefix) and (prefix + "' +") in everything for prefix in ("mc-", "rarity-")):
                continue
            unused.append(token)
        self.assertEqual(unused, [], "styles for classes no page uses")

    def test_service_worker_keeps_the_page_and_nothing_the_page_shows(self):
        worker = (webapp.WEB_ROOT / "sw.js").read_text(encoding="utf-8")
        jscheck.check(worker)
        # requests for data are left alone before anything else happens with them
        self.assertIn("if (request.method !== 'GET' || url.origin !== self.location.origin || url.pathname.startsWith('/api/') "
                      "|| url.pathname.startsWith('/public')) return;", worker)
        self.assertLess(worker.index("url.pathname.startsWith('/public')) return;"), worker.index("event.respondWith("))
        # only the page's own files are ever stored, and each of them is something the server serves
        kept = re.search(r"const PAGE = \[(.*?)\];", worker).group(1)
        files = re.findall(r"'([^']+)'", kept)
        self.assertEqual(files, ["/", "/app.css", "/app.js", "/favicon.svg", "/manifest.webmanifest", "/icon-192.png"])
        for name in files:
            self.assertIn(name, webapp._STATIC)
            self.assertFalse(name.startswith("/api"))
        self.assertIn("if (response.ok && PAGE.indexOf(url.pathname) !== -1) {", worker)
        # the network comes first: the stored copy is only for when it fails
        self.assertLess(worker.index("fetch(request)"), worker.index("caches.match(url.pathname)"))

    def test_icons_are_the_ones_the_generator_draws(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location("make_icons", str(support.REPO / "tools" / "make_icons.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(sorted(module.ICONS), ["apple-touch-icon.png", "icon-192.png", "icon-512.png", "icon-maskable-512.png"])
        for name in module.ICONS:
            self.assertTrue((webapp.WEB_ROOT / name).exists(), name)
        # drawing the small one again gives the committed file, byte for byte
        self.assertEqual(module.render(**module.ICONS["apple-touch-icon.png"]), (webapp.WEB_ROOT / "apple-touch-icon.png").read_bytes())

    def test_phones_get_their_own_layout(self):
        styles = (webapp.WEB_ROOT / "app.css").read_text(encoding="utf-8")
        self.assertEqual(styles.count("{"), styles.count("}"))
        phone = styles[styles.index("/* The pages move to the bottom edge"):styles.index("/* fingers need more room")]
        for needle in ["position: fixed; left: 0; right: 0; bottom: 0;", "env(safe-area-inset-bottom)", ".input, .textarea, .select, .console-input input { font-size: 16px; }",
                       ".main { padding-bottom: calc(76px + env(safe-area-inset-bottom)); }"]:
            self.assertIn(needle, phone, needle)
        self.assertIn("@media (pointer: coarse) {", styles)
        self.assertIn(".grid.cols-3.tight { grid-template-columns: repeat(3, minmax(0, 1fr)); }", styles)

    def test_a_page_that_runs_an_old_script_notices_and_reloads_once(self):
        text = (webapp.WEB_ROOT / "app.js").read_text(encoding="utf-8")
        self.assertIn("new URL(document.currentScript.src).searchParams.get('v')", text)
        check = text[text.index("if (BUILT && data.assets && data.assets !== BUILT) {"):text.index("const first = !S.data;")]
        self.assertIn("sessionStorage.setItem('nt-reloaded-for', data.assets);", check)
        self.assertIn("if (before !== data.assets) { location.reload(); return; }", check)
        # without a place to remember that it reloaded, it does not reload at all: no loop
        self.assertIn("} catch (_) { before = data.assets;", check)
        # the page names both files without a fingerprint; the server adds it when it serves the page
        page = (webapp.WEB_ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn('<link rel="stylesheet" href="/app.css">', page)
        self.assertIn('<script src="/app.js"></script>', page)

    def test_version_is_shown_in_the_header(self):
        text = (webapp.WEB_ROOT / "app.js").read_text(encoding="utf-8")
        shell = text[text.index("function renderShell()"):text.index("function openTab(")]
        self.assertIn("h('span', { class: 'brand-version', text: 'v' + S.version,", shell)
        self.assertLess(shell.index("class: 'brand-version'"), shell.index("connectionBadge()"))      # inside the top bar
        self.assertIn(".brand-version {", (webapp.WEB_ROOT / "app.css").read_text(encoding="utf-8"))

    def test_recent_flips_show_target_and_profit(self):
        text = (webapp.WEB_ROOT / "app.js").read_text(encoding="utf-8")
        recent = text[text.index("function recentCard(recent, full)"):text.index("const COFL_ICON")]
        for needle in ["h('th', { class: 'num hide-sm', text: 'Target',", "h('th', { class: 'num', text: 'Profit',",
                       "typeof entry.target === 'number' ? fmt.coins(entry.target) : ''",
                       "itemName(entry.item, entry.tag, entry.auction)",
                       # what a sale really earned comes first (in bold); otherwise the estimate from when it was bought
                       "if (typeof entry.real === 'number') {", "class: 'num nowrap strong', text: signedCoins(entry.real),",
                       "class: 'num nowrap muted', text: signedCoins(entry.profit), title: 'Estimated when it was bought: '"]:
            self.assertIn(needle, recent, needle)
        self.assertLess(recent.index("typeof entry.real === 'number'"), recent.index("text: signedCoins(entry.profit)"))
        # the profit column is always there; the target only on the Statistics page
        self.assertIn("const targets = full && shown.some(", recent)
        self.assertEqual(text.count("recentCard(stats.recent, false)"), 1)
        self.assertEqual(text.count("recentCard(stats.recent, true)"), 1)

    def test_profit_card_shows_what_the_server_counts(self):
        from nijasc_tpm import stats

        text = (webapp.WEB_ROOT / "app.js").read_text(encoding="utf-8")
        card = text[text.index("function profitCard(profit)"):text.index("// ----------------------------------------------------------- leaderboard")]
        view = stats.Stats().profit_view()
        self.assertEqual(sorted(view), ["days", "finders", "month", "today", "week"])
        for field in ("profit.today", "profit.week", "profit.month", "profit.days", "profit.finders"):
            self.assertIn(field, card, field)
        for field in ("row.finder", "row.sold", "row.profit", "row.held"):
            self.assertIn(field, card, field)
        self.assertIn("keyed(view, 'profit', stats.profit,", text)
        # and per day, in the chart's table and its tooltip
        chart = text[text.index("function chartCard(days)"):text.index("function recentCard(recent, full)")]
        self.assertEqual(chart.count("day.joined ?"), 3)

    def test_worth_chart_reads_what_the_server_sends(self):
        from nijasc_tpm import worth

        text = (webapp.WEB_ROOT / "app.js").read_text(encoding="utf-8")
        card = text[text.index("function worthCard()"):text.index("function linksCard(")]
        self.assertIn("title: 'Worth over time', key: 'total', floor: 'auto', area: false,", card)
        # the total is always drawn; its two parts are lines that can be switched on, and are off at first
        lines = re.search(r"const WORTH_LINES = (\[\[.*?\]\]);", text).group(1)
        self.assertEqual(re.findall(r"\['(\w+)', '([^']+)', '(\w+)'\]", lines), [("purse", "Purse", "s2"), ("auctions", "Auction items", "s3")])
        for field in ("purse", "auctions"):
            self.assertIn(field, worth.FIELDS)
        self.assertIn("lines: { purse: false, auctions: false }", text)
        self.assertIn("extra: shown.map(", card)
        self.assertIn("'aria-pressed': String(Boolean(S.worth.lines[key]))", card)
        self.assertNotIn("inventory", card)                            # the inventory is not part of the worth
        styles = (webapp.WEB_ROOT / "app.css").read_text(encoding="utf-8")
        for needle in (".linechart .series-line.s2 {", ".linechart .series-line.s3 {", "--series-3:", "stroke-dasharray"):
            self.assertIn(needle, styles, needle)
        self.assertIn("data = await api(scoped('/api/worth', true));", text)
        # the chart it is drawn with still serves the Network tab the way it did
        chart = text[text.index("function lineChartCard(spec, samples, day)"):text.index("const WORTH_SPANS")]
        for needle in ["spec.format ? spec.format(value) : netValue(value, spec)", "spec.clock || ((stamp) => netClock(stamp, day))",
                       "spec.floor === 'auto' ? Math.max(0, least - pad)", "spec.area === false ? null : svgEl('path', { class: 'series-area', d: area })"]:
            self.assertIn(needle, chart, needle)

    def test_page_never_builds_html_from_data(self):
        text = (webapp.WEB_ROOT / "app.js").read_text(encoding="utf-8")
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
            self.assertNotIn(forbidden, text, forbidden)

    def test_every_link_target_is_checked_or_fixed(self):
        # Addresses that come from the server (Coflnet's sign-in link, Cloudflare's
        # authorisation link, the tunnel and release pages) are only used after a prefix check.
        text = (webapp.WEB_ROOT / "app.js").read_text(encoding="utf-8")
        for needle in ("entry.url.indexOf(COFL_LOGIN) === 0", "setup.login_url.indexOf(CLOUDFLARE_LOGIN) === 0",
                       "/^https:\\/\\/github\\.com\\//.test(page", "/^https:\\/\\//.test(tunnel.url)"):
            self.assertIn(needle, text, needle)


class SessionPersistenceTests(WebBase):
    async def test_restarting_the_dashboard_keeps_people_signed_in(self):
        await self.login()
        self.assertEqual((await self.call("GET", "/api/state"))[0], 200)
        self.assertEqual(os.stat(self.paths.web_sessions).st_mode & 0o777, 0o600)
        stored = self.paths.web_sessions.read_text()
        self.assertNotIn(self.cookie.split("=", 1)[1], stored)                 # only a hash of the token is kept
        for enabled in (False, True):                                          # the same as a restart of the scheduler
            settings_mod.update(self.paths.settings, {"web_enabled": enabled})
            self.sup.reload_config()
            await wait_for(lambda: (self.sup._web_server is not None) == enabled, 5, "the dashboard switch")
        self.assertEqual((await self.call("GET", "/api/state"))[0], 200)
        self.assertEqual((await self.call("POST", "/api/logout", {}))[0], 200)
        self.assertEqual(json.loads(self.paths.web_sessions.read_text()), {})
        self.assertEqual((await self.call("GET", "/api/state"))[0], 401)

    async def test_a_new_password_or_a_planted_file_signs_nobody_in(self):
        await self.login()
        tunnel.update_secrets(self.paths, password=webapp.hash_password("another-password", rounds=2000))
        for enabled in (False, True):
            settings_mod.update(self.paths.settings, {"web_enabled": enabled})
            self.sup.reload_config()
            await wait_for(lambda: (self.sup._web_server is not None) == enabled, 5, "the dashboard switch")
        self.assertEqual((await self.call("GET", "/api/state"))[0], 401)
        for junk in ["nonsense", "[]", json.dumps({"x": [9e18, "tag"]}), json.dumps({"a" * 64: [time.time() - 5, "t"]}),
                     json.dumps({"a" * 64: [time.time() + 10 ** 9, "t"]}), json.dumps({"a" * 64: "forever"})]:
            self.paths.web_sessions.write_text(junk)
            self.assertEqual(webapp.WebApp(self.sup)._sessions, {}, junk)


class CoflApiTests(WebBase):
    LINK = "https://sky.coflnet.com/authmod?mcid=Notch&conId=abc%3d"
    scenario = ("try:Notch; in:Notch; logmc:[TPM] Started cofl connection!; "
                "logmc:[Coflnet]:  Please click https://sky.coflnet.com/authmod?mcid=Notch&conId=abc%3d to login ; echo")

    async def test_link_is_shown_and_a_new_one_can_be_asked_for(self):
        await self.running.state(sup_mod.ONLINE)
        await self.login()
        await wait_for(lambda: self.sup.flips.cofl["logins"], 5, "the link")
        status, data, _ = await self.call("GET", "/api/state")
        cofl = data["stats"]["cofl"]
        self.assertEqual([(entry["ign"], entry["url"]) for entry in cofl["logins"]], [("Notch", self.LINK)])
        self.assertIs(cofl["linked"], False)
        await wait_for(lambda: "ready for input" in self.paths.console_log.read_text(), 5, "the echo loop")
        self.assertEqual((await self.call("POST", "/api/cofl", {"action": "login"}))[0], 200)
        await wait_for(lambda: "got: /cofl login" in self.paths.console_log.read_text(), 5, "the command")
        for bad in [{"action": "logout"}, {}, {"action": "/cofl login; rm"}]:
            self.assertEqual((await self.call("POST", "/api/cofl", bad))[0], 400, bad)
        self.sup.request_pause(None)
        await self.running.state(sup_mod.PAUSED)
        status, data, _ = await self.call("POST", "/api/cofl", {"action": "login"})
        self.assertEqual(status, 400)
        self.assertIn("not running", data["error"])

    async def test_needs_a_login(self):
        self.assertEqual((await self.call("POST", "/api/cofl", {"action": "login"}))[0], 401)


class FreshPageTests(WebBase):
    """An update has to reach the browser at once, whatever caches sit in between.

    Cloudflare (the tunnel) keeps .js and .css files and tells browsers to keep them for four
    hours, whatever this server says: after an update the old script went on running against
    the new server. So the script and the stylesheet are addressed by a fingerprint of their
    content, and the page itself is never kept."""

    async def test_script_and_stylesheet_are_addressed_by_their_content(self):
        status, body, headers = await self.call("GET", "/")
        page = body.decode()
        marks = re.findall(r'"/app\.(?:css|js)\?v=([0-9a-f]{16})"', page)
        self.assertEqual(len(marks), 2, page)
        self.assertEqual(marks[0], marks[1])
        mark = marks[0]
        self.assertNotIn('"/app.js"', page)
        self.assertNotIn('"/app.css"', page)
        # the page itself is never kept, neither by a browser nor by a proxy
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["Cloudflare-CDN-Cache-Control"], "no-store")
        self.assertEqual(headers["CDN-Cache-Control"], "no-store")
        for path in ("/app.js", "/app.css"):
            fresh = (await self.call("GET", "%s?v=%s" % (path, mark)))
            self.assertEqual((fresh[0], fresh[2]["Cache-Control"]), (200, "public, max-age=31536000, immutable"), path)
            # asked for in any other way it is still served (an old page must keep working), but not kept
            for other in (path, path + "?v=0123456789abcdef", path + "?v=", path + "?x=1", path + "?v=" + "a" * 500):
                status, _, got = await self.call("GET", other)
                self.assertEqual((status, got["Cache-Control"]), (200, "no-store"), other)
        self.assertEqual((await self.call("GET", "/sw.js"))[2]["Cache-Control"], "no-store")
        # and the server says which script it serves, so that a page running another one can tell
        await self.login()
        self.assertEqual((await self.call("GET", "/api/state"))[1]["assets"], mark)

    async def test_a_changed_file_gets_a_new_address(self):
        import shutil

        copy = self.home / "web-copy"
        shutil.copytree(str(webapp.WEB_ROOT), str(copy))
        original, webapp.WEB_ROOT = webapp.WEB_ROOT, copy
        try:
            def mark(page):
                return re.search(r"/app\.js\?v=([0-9a-f]{16})", page.decode()).group(1)

            first = mark((await self.call("GET", "/"))[1])
            with open(str(copy / "app.css"), "a") as handle:
                handle.write("\n/* an update */\n")
            later = time.time() + 5
            os.utime(str(copy / "app.css"), (later, later))
            second = mark((await self.call("GET", "/"))[1])
            self.assertNotEqual(first, second)
            # the old address is no longer one to keep; the new one is
            self.assertEqual((await self.call("GET", "/app.js?v=" + first))[2]["Cache-Control"], "no-store")
            self.assertEqual((await self.call("GET", "/app.js?v=" + second))[2]["Cache-Control"],
                             "public, max-age=31536000, immutable")
            await self.login()
            self.assertEqual((await self.call("GET", "/api/state"))[1]["assets"], second)
        finally:
            webapp.WEB_ROOT = original


class ItemsApiTests(WebBase):
    scenario = "try:Notch; in:Notch; echo"

    async def test_items_and_requests(self):
        self.assertEqual((await self.call("GET", "/api/items"))[0], 401)
        self.assertEqual((await self.call("POST", "/api/items", {"action": "refresh", "account": "Notch"}))[0], 401)
        await self.running.state(sup_mod.ONLINE)
        await self.login()
        status, data, _ = await self.call("GET", "/api/items")
        self.assertEqual((status, data["accounts"], data["running"], data["totals"]["purse"]), (200, [], True, None))
        status, state, _ = await self.call("GET", "/api/state")
        self.assertEqual((state["status"]["money"], state["status"]["cofl_settings"]), (None, None))
        self.assertEqual(state["stats"]["profit"]["today"], {"sold": 0, "profit": 0})
        self.assertEqual((state["stats"]["days"][-1]["profit"], state["stats"]["days"][-1]["joined"]), (0, 0))

        support.write_panel(self.paths, "Notch")
        status, data, _ = await self.call("GET", "/api/items")
        account = data["accounts"][0]
        self.assertEqual((account["name"], account["live"], account["purse"]), ("Notch", True, 87322384))
        self.assertEqual([item["key"] for item in account["inventory"]["items"]], ["9:aaaa1111", "10:ENCHANTE", "12:cccc1111", "44:SKYBLOCK"])
        self.assertEqual([item["status"] for item in account["auctions"]["items"]], ["active", "sold", "expired"])
        self.assertEqual(account["cofl"]["mod"], {"justProfit": True, "maxItemsInInventory": 1})
        self.assertEqual(data["totals"]["total"], account["totals"]["total"])
        status, state, _ = await self.call("GET", "/api/state")
        self.assertEqual(state["status"]["money"]["total"], account["totals"]["total"])
        self.assertEqual(state["status"]["money"]["per_account"], [{"name": "Notch", "purse": 87322384, "total": account["totals"]["total"], "live": True, "at": None, "auctions_known": True}])
        self.assertEqual((state["status"]["cofl_settings"]["account"], state["status"]["cofl_settings"]["blacklist"]), ("Notch", 250))

        await wait_for(lambda: "ready for input" in self.paths.console_log.read_text(), 5, "the echo loop")
        status, data, _ = await self.call("POST", "/api/items", {"action": "sell", "account": "Notch", "items": ["9:aaaa1111", "44:SKYBLOCK"]})
        self.assertEqual((status, data), (200, {"ok": True, "message": "Listing the chosen items"}))
        await wait_for(lambda: "got: Notch /nt sell 9:aaaa1111" in self.paths.console_log.read_text(), 5, "the sale")
        self.assertNotIn("44:SKYBLOCK", self.paths.console_log.read_text())
        status, data, _ = await self.call("POST", "/api/items", {"action": "refresh", "account": "Notch"})
        self.assertEqual(status, 409)                                                  # one request at a time
        self.assertIn("One thing at a time", data["error"])
        for body, code in [({"action": "format", "account": "Notch"}, 400), ({"action": "refresh"}, 400),
                           ({"action": "refresh", "account": 5}, 400), ({}, 400),
                           ({"action": "refresh", "account": "Evil"}, 409),
                           ({"action": "sell", "account": "Notch", "items": ["9:ffff0000"]}, 409),
                           ({"action": "sell", "account": "Notch", "items": "9:aaaa1111; /cofl logout"}, 409)]:
            self.sup._panel_asked.clear()
            self.assertEqual((await self.call("POST", "/api/items", body))[0], code, body)
        self.sup._panel_asked.clear()
        self.assertEqual(account["auctions"]["items"][0]["key"], "dddd1111")
        self.assertEqual((account["auctions"]["items"][0]["paid"], account["auctions"]["items"][0]["cut"]), (1000000, 1212500))
        self.assertEqual(account["cuts"]["afterHours"], 24)
        status, data, _ = await self.call("POST", "/api/items", {"action": "cut", "account": "Notch", "items": "dddd1111"})
        self.assertEqual((status, data["message"]), (200, "Taking the auction back to list it cheaper"))
        await wait_for(lambda: "got: Notch /nt cut dddd1111" in self.paths.console_log.read_text(), 5, "the cut")
        self.sup._panel_asked.clear()
        self.assertEqual((await self.call("POST", "/api/items", {"action": "cut", "account": "Notch", "items": "ffff1111"}))[0], 409)
        self.sup._panel_asked.clear()
        self.assertEqual((await self.call("POST", "/api/items", {"action": "relist", "account": "Notch"}))[0], 200)
        await wait_for(lambda: "got: Notch /nt relist" in self.paths.console_log.read_text(), 5, "the relist")
        # the coins of what sold: collected on request, and only while something waits
        self.sup._panel_asked.clear()
        support.write_panel(self.paths, "Notch")
        status, data, _ = await self.call("POST", "/api/items", {"action": "collect", "account": "Notch"})
        self.assertEqual((status, data["message"]), (200, "Collecting the coins of the sold auctions"))
        await wait_for(lambda: "got: Notch /nt collect" in self.paths.console_log.read_text(), 5, "the collecting")
        self.sup._panel_asked.clear()
        support.write_panel(self.paths, "Notch", auctions={"at": int(time.time()), "items": []})
        status, data, _ = await self.call("POST", "/api/items", {"action": "collect", "account": "Notch"})
        self.assertEqual(status, 409)
        self.assertIn("No sold auctions are waiting", data["error"])
        self.assertNotIn("logout", self.paths.console_log.read_text())

    async def test_worth_over_time(self):
        self.assertEqual((await self.call("GET", "/api/worth"))[0], 401)
        await self.running.state(sup_mod.ONLINE)
        await self.login()
        status, data, _ = await self.call("GET", "/api/worth")
        self.assertEqual((status, data["samples"], data["every"]), (200, [], 600))
        support.write_panel(self.paths, "Notch")
        self.assertTrue(self.sup.sample_worth())
        status, data, _ = await self.call("GET", "/api/worth")
        self.assertEqual(sorted(data["samples"][0]), ["auctions", "inventory", "purse", "t", "total"])
        self.assertEqual((data["samples"][0]["purse"], data["samples"][0]["total"]), (87322384, 87322384 + 1250000 + 900000 + 2000000))

    async def test_pictures_may_be_loaded_from_coflnet(self):
        status, _, headers = await self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("https://sky.coflnet.com", headers["Content-Security-Policy"])


class NetworkApiTests(WebBase):
    scenario = "try:Notch; in:Notch; stats:Notch:19.9:3; echo"
    extra_settings = {"network_checks": True}

    def before_start(self):
        self.minecraft = support.FakeMinecraft()
        self._env = support.env(NIJASC_TPM_PING_TARGET=self.minecraft.target)
        self._env.__enter__()

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.sup.net.interval = 0.2

    async def asyncTearDown(self):
        await super().asyncTearDown()
        self._env.__exit__(None, None, None)
        self.minecraft.close()

    async def test_network_view(self):
        self.assertEqual((await self.call("GET", "/api/network"))[0], 401)
        await self.login()
        # the first sample comes after the default interval; take one right away instead
        await self.sup.net.sample(self.sup.status()["tpm_pid"])
        status, data, _ = await self.call("GET", "/api/network")
        self.assertEqual(status, 200)
        self.assertEqual(sorted(data), ["day", "enabled", "errors", "interval", "now", "recent", "verdict"])
        self.assertTrue(data["enabled"])
        self.assertEqual(sorted(data["verdict"]["areas"]), ["client", "coflnet", "connection", "server"])
        for area in data["verdict"]["areas"].values():
            self.assertIn(area["status"], ("good", "fair", "slow", "unknown"))
            self.assertIsInstance(area["text"], str)
        sample = data["recent"][-1]
        self.assertEqual(sorted(sample), sorted(("t",) + tuple(__import__("nijasc_tpm.netstat", fromlist=["x"]).FIELDS)))
        self.assertGreater(sample["hypixel"], 0)
        status, settings, _ = await self.call("GET", "/api/settings")
        self.assertIn("network_checks", [field["key"] for field in settings["fields"]])
        self.assertEqual((await self.call("POST", "/api/settings", {"changes": {"network_checks": False}}))[0], 200)
        self.assertFalse((await self.call("GET", "/api/network"))[1]["enabled"])


class TunnelApiTests(WebBase):
    """Changing the tunnel from the dashboard."""

    async def asyncSetUp(self):
        self._env = support.env(NIJASC_TPM_CLOUDFLARED_BIN=FAKE_CLOUDFLARED)
        self._env.__enter__()
        await super().asyncSetUp()
        await self.login()

    async def asyncTearDown(self):
        await super().asyncTearDown()
        self._env.__exit__(None, None, None)

    def calls(self):
        try:
            return [json.loads(line) for line in (self.home / "fake-cloudflared.log").read_text().splitlines()]
        except OSError:
            return []

    def saved(self):
        return settings_mod.load(self.paths.settings)[0]

    async def tunnel_state(self, wanted, what="the tunnel"):
        await wait_for(lambda: self.sup.tunnel_status()["state"] == wanted, 10, what)

    async def setup_done(self):
        await wait_for(lambda: (self.sup.tunnel_status()["setup"] or {}).get("finished"), 15, "the tunnel setup")
        return self.sup.tunnel_status()["setup"]

    async def test_quick_link_and_off(self):
        status, data, _ = await self.call("GET", "/api/tunnel")
        self.assertEqual((status, data["mode"], data["token_set"], data["domain_ready"]), (200, "off", False, False))
        self.assertEqual(data["port"], self.port)
        status, data, _ = await self.call("POST", "/api/tunnel", {"mode": "quick"})
        self.assertEqual((status, data["mode"]), (200, "quick"))
        await self.tunnel_state("running")
        status, data, _ = await self.call("GET", "/api/state")
        self.assertEqual(data["tunnel"]["url"], "https://quiet-river-fake-1234.trycloudflare.com")
        self.assertIsNone(data["tunnel"]["setup"])
        status, data, _ = await self.call("POST", "/api/tunnel", {"mode": "off"})
        self.assertEqual((status, data["mode"]), (200, "off"))
        await self.tunnel_state("off", "the tunnel to stop")
        self.assertTrue(self.saved()["web_enabled"])                        # never switches the dashboard itself off

    async def test_token(self):
        status, data, _ = await self.call("POST", "/api/tunnel", {"mode": "token"})
        self.assertEqual(status, 400)                                       # no token yet
        self.assertIn("token", data["error"])
        self.assertEqual(self.saved()["tunnel"], "off")
        self.assertEqual((await self.call("POST", "/api/tunnel", {"mode": "token", "token": "short"}))[0], 400)
        token = "tok" + "A" * 150
        status, data, _ = await self.call("POST", "/api/tunnel", {
            "mode": "token", "token": "sudo cloudflared service install " + token, "hostname": "https://TPM.Example.com/"})
        self.assertEqual((status, data["mode"], data["hostname"], data["token_set"]), (200, "token", "tpm.example.com", True))
        self.assertNotIn(token, json.dumps(data))                           # the token never comes back
        self.assertEqual(tunnel.load_secrets(self.paths)["tunnel_token"], token)
        await self.tunnel_state("running")
        self.assertEqual(self.sup.tunnel_status()["url"], "https://tpm.example.com")
        call = [entry for entry in self.calls() if entry["argv"][-1:] == ["run"]][-1]
        self.assertTrue(call["token_in_env"])
        self.assertFalse(call["token_in_argv"])
        self.assertNotIn(token, json.dumps((await self.call("GET", "/api/tunnel"))[1]))
        self.assertNotIn(token, json.dumps((await self.call("GET", "/api/state"))[1]))
        # the saved token is kept when the field is left empty
        status, data, _ = await self.call("POST", "/api/tunnel", {"mode": "token", "hostname": "other.example.com"})
        self.assertEqual((status, data["hostname"]), (200, "other.example.com"))
        self.assertEqual(tunnel.load_secrets(self.paths)["tunnel_token"], token)

    async def test_bad_requests_change_nothing(self):
        for body in [{"mode": "evil"}, {}, {"mode": None}, {"mode": "domain"}, {"mode": "domain", "hostname": "not a host"},
                     {"mode": "domain", "hostname": "--overwrite-dns"}, {"mode": "token", "token": "x" * 150, "hostname": "a b"},
                     {"mode": "domain", "hostname": "x.example.com; rm -rf /"}]:
            status, data, _ = await self.call("POST", "/api/tunnel", body)
            self.assertEqual(status, 400, body)
        self.assertEqual((self.saved()["tunnel"], self.saved()["tunnel_hostname"]), ("off", ""))
        self.assertIsNone(self.sup.tunnel_status()["setup"])
        self.assertEqual(self.calls(), [])
        self.cookie = ""
        self.assertEqual((await self.call("POST", "/api/tunnel", {"mode": "quick"}))[0], 401)
        self.assertEqual((await self.call("GET", "/api/tunnel"))[0], 401)
        # the general settings form still cannot touch the tunnel
        await self.login()
        self.assertEqual((await self.call("POST", "/api/settings", {"changes": {"tunnel": "quick"}}))[0], 400)

    async def test_own_domain_with_one_click(self):
        status, data, _ = await self.call("POST", "/api/tunnel", {"mode": "domain", "hostname": "tpm.example.com"})
        self.assertEqual(status, 200)
        self.assertEqual(data["mode"], "off")                               # nothing changes before Cloudflare agreed
        await wait_for(lambda: (self.sup.tunnel_status()["setup"] or {}).get("login_url"), 10, "Cloudflare's link")
        status, data, _ = await self.call("GET", "/api/state")
        setup = data["tunnel"]["setup"]
        self.assertEqual((setup["step"], setup["hostname"], setup["finished"]), ("login", "tpm.example.com", False))
        self.assertTrue(setup["login_url"].startswith("https://dash.cloudflare.com/argotunnel?"))
        # a second one cannot be started meanwhile
        self.assertEqual((await self.call("POST", "/api/tunnel", {"mode": "quick"}))[0], 409)
        (self.home / "approve-login").write_text("")                        # the owner picked the domain
        setup = await self.setup_done()
        self.assertEqual((setup["ok"], setup["step"], setup["error"], setup["login_url"]), (True, "done", "", ""))
        saved = self.saved()
        self.assertEqual((saved["tunnel"], saved["tunnel_hostname"]), ("domain", "tpm.example.com"))
        tunnel_id = tunnel.load_secrets(self.paths)["tunnel_id"]
        folder = tunnel.cloudflared_dir(self.paths)
        self.assertEqual(os.stat(folder / (tunnel_id + ".json")).st_mode & 0o777, 0o600)
        self.assertFalse((folder / "cert.pem").exists())                    # the account-wide key is not kept
        await self.tunnel_state("running")
        self.assertEqual(self.sup.tunnel_status()["url"], "https://tpm.example.com")
        route = [entry["argv"] for entry in self.calls() if entry["argv"][1:3] == ["route", "dns"]]
        self.assertEqual(route, [["tunnel", "route", "dns", tunnel_id, "tpm.example.com"]])
        status, data, _ = await self.call("GET", "/api/tunnel")
        self.assertEqual((data["mode"], data["domain_ready"]), ("domain", True))
        # dismissing the result, then choosing the same name again needs no second authorisation
        self.assertEqual((await self.call("POST", "/api/tunnel", {"cancel": True}))[0], 200)
        self.assertIsNone(self.sup.tunnel_status()["setup"])
        await self.call("POST", "/api/tunnel", {"mode": "off"})
        await self.tunnel_state("off")
        logins = len([entry for entry in self.calls() if entry["argv"][1:2] == ["login"]])
        status, data, _ = await self.call("POST", "/api/tunnel", {"mode": "domain", "hostname": "tpm.example.com"})
        self.assertEqual((status, data["mode"]), (200, "domain"))
        await self.tunnel_state("running")
        self.assertEqual(len([entry for entry in self.calls() if entry["argv"][1:2] == ["login"]]), logins)

    async def test_existing_dns_record_is_only_replaced_on_request(self):
        (self.home / "approve-login").write_text("")
        (self.home / "dns-exists").write_text("")
        await self.call("POST", "/api/tunnel", {"mode": "domain", "hostname": "tpm.example.com"})
        setup = await self.setup_done()
        self.assertEqual((setup["ok"], setup["dns_exists"]), (False, True))
        self.assertIn("already has a DNS record", setup["error"])
        self.assertEqual(self.saved()["tunnel"], "off")
        self.assertEqual(tunnel.credentials_files(self.paths), [])          # the half-made tunnel was removed again
        status, data, _ = await self.call("POST", "/api/tunnel", {
            "mode": "domain", "hostname": "tpm.example.com", "overwrite_dns": True})
        self.assertEqual(status, 200)
        setup = await self.setup_done()
        self.assertTrue(setup["ok"], setup)
        self.assertIn("--overwrite-dns", [entry["argv"] for entry in self.calls() if entry["argv"][1:3] == ["route", "dns"]][-1])
        self.assertEqual(self.saved()["tunnel"], "domain")

    async def test_refused_or_cancelled_authorisation(self):
        (self.home / "deny-login").write_text("")
        await self.call("POST", "/api/tunnel", {"mode": "domain", "hostname": "tpm.example.com"})
        setup = await self.setup_done()
        self.assertFalse(setup["ok"])
        self.assertIn("did not authorise", setup["error"])
        (self.home / "deny-login").unlink()
        await self.call("POST", "/api/tunnel", {"mode": "domain", "hostname": "tpm.example.com"})
        await wait_for(lambda: (self.sup.tunnel_status()["setup"] or {}).get("login_url"), 10, "Cloudflare's link")
        job = self.sup._tunnel_setup
        pid = job._proc.pid
        self.assertEqual((await self.call("POST", "/api/tunnel", {"cancel": True}))[0], 200)
        self.assertIsNone(self.sup.tunnel_status()["setup"])
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)                                                 # cloudflared was not left waiting
        self.assertEqual(self.saved()["tunnel"], "off")

    async def test_setup_is_stopped_with_the_scheduler(self):
        await self.call("POST", "/api/tunnel", {"mode": "domain", "hostname": "tpm.example.com"})
        await wait_for(lambda: (self.sup.tunnel_status()["setup"] or {}).get("login_url"), 10, "Cloudflare's link")
        pid = self.sup._tunnel_setup._proc.pid
        await self.running.__aexit__(None, None, None)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        self.running = RunningSupervisor(self.paths)                        # so that tearDown has something to stop
        await self.running.__aenter__()


class UpdateApiTests(WebBase):
    """nijasc-tpm's own updates on the dashboard."""
    mode = selfupdate.HELPER
    tunables = {"self_check_delay": 0.05, "helper_timeout": 30.0}
    extra_settings = {"check_for_updates": True}

    async def asyncSetUp(self):
        self.releases = support.FakeReleases()
        self.releases.add(__version__, "### Features\n\n* what you have now")
        self._env = support.env(NIJASC_TPM_SELF_API=self.releases.api, NIJASC_TPM_SELF_MODE=self.mode)
        self._env.__enter__()
        await super().asyncSetUp()
        await self.login()

    async def asyncTearDown(self):
        await super().asyncTearDown()
        self._env.__exit__(None, None, None)
        self.releases.close()

    async def publish(self, version="99.1.0", notes=support.NOTES):
        self.releases.add(version, notes, archive=b"\x1f\x8b not really an archive")
        status, data, _ = await self.call("POST", "/api/update", {"action": "check"})
        self.assertEqual(status, 200, data)
        return data

    async def test_nothing_new(self):
        await wait_for(lambda: self.sup.update["checked_at"], 5, "the first look at GitHub")
        status, data, _ = await self.call("GET", "/api/state")
        update = data["status"]["update"]
        self.assertEqual((update["current"], update["available"], update["latest"], update["state"], update["mode"]),
                         (__version__, False, "", "idle", self.mode))
        status, data, _ = await self.call("POST", "/api/update", {"action": "install"})
        self.assertEqual(status, 409)
        self.assertFalse(self.paths.update_request.exists())
        for bad in [{"action": "downgrade"}, {}, {"action": "install", "version": "1.0.0"}]:
            self.assertIn((await self.call("POST", "/api/update", bad))[0], (400, 409), bad)

    async def test_everything_at_once(self):
        tpm = support.FakeGitHub()                       # where TPM's releases are looked up; never the real GitHub
        tpm.version = "0.0.1"                            # what is installed: nothing to download
        self.addCleanup(tpm.close)
        env = support.env(NIJASC_TPM_RELEASE_API=tpm.api)
        env.__enter__()
        self.addCleanup(env.__exit__, None, None, None)
        await self.running.state(sup_mod.ONLINE)
        # nothing newer of nijasc-tpm: TPM is looked for and restarted
        starts = self.sup.stats["starts"]
        status, data, _ = await self.call("POST", "/api/update", {"action": "everything"})
        self.assertEqual(status, 200, data)
        self.assertEqual((data["result"]["scheduler"], data["result"]["tpm"], data["status"]["state"]), ("current", "restarting", "idle"))
        await wait_for(lambda: self.sup.stats["starts"] > starts, 10, "TPM to be started again")
        self.assertGreaterEqual(tpm.api_calls, 1)                                # it did look for a newer TPM
        self.assertFalse(self.paths.tpm_update_wanted.exists())
        self.assertEqual(data["status"]["command"], selfupdate.UPDATE_COMMAND)

        # a newer nijasc-tpm: installed where the dashboard may do that, otherwise the command is handed out
        self.releases.add("99.1.0", support.NOTES, archive=b"\x1f\x8b not really an archive")
        started = []
        original, selfupdate.spawn = selfupdate.spawn, started.append
        try:
            status, data, _ = await self.call("POST", "/api/update", {"action": "everything"})
            self.assertEqual(status, 200, data)
            if self.mode == selfupdate.MANUAL:
                self.assertEqual((data["result"]["scheduler"], data["result"]["tpm"], data["result"]["latest"]),
                                 ("manual", "restarting", "99.1.0"))
                self.assertEqual(data["status"]["state"], "idle")
                self.assertFalse(self.paths.tpm_update_wanted.exists())
                self.assertFalse(self.paths.update_request.exists())
            else:
                self.assertEqual((data["result"]["scheduler"], data["result"]["tpm"], data["result"]["latest"]),
                                 ("updating", "after the restart", "99.1.0"))
                self.assertEqual(data["status"]["state"], "running")
                self.assertTrue(self.paths.tpm_update_wanted.exists())   # the new version fetches TPM when it starts
                self.assertEqual(bool(started), self.mode == selfupdate.DIRECT)
                self.assertEqual(self.paths.update_request.exists(), self.mode == selfupdate.HELPER)
                self.assertEqual((await self.call("POST", "/api/update", {"action": "everything"}))[0], 409)   # one at a time
        finally:
            selfupdate.spawn = original

    async def test_new_version_is_offered_with_its_changes(self):
        self.releases.add("99.0.0", "### Bug Fixes\n\n* an older fix", archive=b"\x1f\x8b")
        data = await self.publish()
        self.assertEqual((data["status"]["available"], data["status"]["latest"]), (True, "99.1.0"))
        self.assertEqual([entry["version"] for entry in data["pending"]], ["99.1.0", "99.0.0"])   # everything since yours
        self.assertEqual(data["pending"][0]["sections"][0],
                         {"title": "Features", "items": ["dashboard: tunnel settings in the browser", "one-click update (#12)"]})
        self.assertEqual(data["page"], "https://github.com/nijasc/TPM-Scheduler/releases/tag/v99.1.0")
        dumped = json.dumps(data)
        for markup in ("](", "**", "abc1234"):                                # plain text only, no Markdown or links
            self.assertNotIn(markup, dumped)
        status, state, _ = await self.call("GET", "/api/state")
        self.assertTrue(state["status"]["update"]["available"])
        self.assertNotIn("sections", json.dumps(state))                        # the notes are fetched on request only

    async def test_one_click_asks_the_root_helper_and_follows_it(self):
        await self.publish()
        status, data, _ = await self.call("POST", "/api/update", {"action": "install"})
        self.assertEqual((status, data["status"]["state"]), (200, "running"))
        self.assertTrue(self.paths.update_request.exists())
        self.assertEqual(os.stat(self.paths.update_request).st_mode & 0o777, 0o600)
        self.assertNotIn("99.1.0", self.paths.update_request.read_text())      # the request says nothing about what to install
        self.assertEqual((await self.call("POST", "/api/update", {"action": "install"}))[0], 409)
        # what the root helper does: take the request, install, leave the result
        self.assertTrue(selfupdate.take_request(self.paths))
        self.sup.restart_grace = 0.8
        selfupdate.write_result(self.paths, ok=True, old=__version__, new="99.1.0")
        await wait_for(lambda: self.sup.update["state"] == "restarting", 5, "the result to be noticed")
        # Normally the scheduler is restarted now. If that never happens, the page must not wait for ever.
        await wait_for(lambda: self.sup.update["state"] == "failed", 5, "noticing the missing restart")
        self.assertIn("restart --service", self.sup.update["error"])

    async def test_failed_update_is_explained_and_can_be_retried(self):
        await self.publish()
        await self.call("POST", "/api/update", {"action": "install"})
        selfupdate.take_request(self.paths)
        selfupdate.write_result(self.paths, ok=False, old=__version__, new="99.1.0", error="the installer failed (code 1)")
        await wait_for(lambda: self.sup.update["state"] == "failed", 5, "the failure")
        status, data, _ = await self.call("GET", "/api/state")
        self.assertIn("installer failed", data["status"]["update"]["error"])
        self.assertTrue(data["status"]["update"]["available"])
        self.assertEqual((await self.call("POST", "/api/update", {"action": "install"}))[0], 200)

    async def test_helper_that_never_reacts(self):
        await self.publish()
        self.sup.helper_timeout = 0.6
        await self.call("POST", "/api/update", {"action": "install"})
        await wait_for(lambda: self.sup.update["state"] == "failed", 8, "giving up")
        self.assertIn("sudo nijasc-tpm self-update", self.sup.update["error"])
        self.assertFalse(self.paths.update_request.exists())                   # no stale request is left behind

    async def test_github_trouble_is_reported_not_fatal(self):
        self.releases.status = 503
        status, data, _ = await self.call("POST", "/api/update", {"action": "check"})
        self.assertEqual(status, 502)
        self.assertIn("HTTP 503", data["error"])
        self.releases.status = 200
        self.assertEqual((await self.call("POST", "/api/update", {"action": "check"}))[0], 200)
        self.assertEqual((await self.call("GET", "/api/state"))[1]["status"]["update"]["check_error"], "")

    async def test_needs_a_login(self):
        self.cookie = ""
        self.assertEqual((await self.call("POST", "/api/update", {"action": "install"}))[0], 401)
        self.assertEqual((await self.call("GET", "/api/update"))[0], 401)


class UpdateWithoutHelperTests(UpdateApiTests):
    mode = selfupdate.MANUAL

    async def test_one_click_asks_the_root_helper_and_follows_it(self):
        await self.publish()
        status, data, _ = await self.call("POST", "/api/update", {"action": "install"})
        self.assertEqual(status, 409)
        self.assertIn("sudo nijasc-tpm self-update", data["error"])
        self.assertFalse(self.paths.update_request.exists())
        self.assertEqual((await self.call("GET", "/api/update"))[1]["how_to"], "Run on the server: sudo nijasc-tpm self-update")

    test_failed_update_is_explained_and_can_be_retried = None
    test_helper_that_never_reacts = None


class UpdateDirectTests(UpdateApiTests):
    """An install without root: the scheduler starts the updater itself."""
    mode = selfupdate.DIRECT

    async def test_one_click_asks_the_root_helper_and_follows_it(self):
        started = []
        original, selfupdate.spawn = selfupdate.spawn, started.append
        self.addCleanup(setattr, selfupdate, "spawn", original)
        await self.publish()
        status, data, _ = await self.call("POST", "/api/update", {"action": "install"})
        self.assertEqual((status, data["status"]["state"]), (200, "running"))
        self.assertEqual([paths.home for paths in started], [self.paths.home])
        self.assertFalse(self.paths.update_request.exists())
        selfupdate.write_result(self.paths, ok=True, old=__version__, new="99.1.0")
        await wait_for(lambda: self.sup.update["state"] == "restarting", 5, "the result to be noticed")

    test_failed_update_is_explained_and_can_be_retried = None
    test_helper_that_never_reacts = None


class AfterUpdateTests(WebBase):
    """The first start of a new version says so, with what changed."""
    tunables = {"self_check_delay": 0.05}
    extra_settings = {"check_for_updates": True}

    def before_start(self):
        self.releases = support.FakeReleases()
        self.releases.add("0.9.0", "### Features\n\n* ancient")
        self.releases.add("1.0.0", "### Features\n\n* the version before")
        self.releases.add(__version__, "### Features\n\n* brand new")
        self._env = support.env(NIJASC_TPM_SELF_API=self.releases.api, NIJASC_TPM_SELF_MODE=selfupdate.HELPER)
        self._env.__enter__()
        selfupdate.write_result(self.paths, ok=True, old="0.9.0", new=__version__)

    async def asyncTearDown(self):
        await super().asyncTearDown()
        self._env.__exit__(None, None, None)
        self.releases.close()

    async def test_notice_and_changes(self):
        await self.login()
        await wait_for(lambda: self.sup.update["checked_at"], 5, "the look at GitHub")
        status, data, _ = await self.call("GET", "/api/state")
        updated = data["status"]["update"]["updated"]
        self.assertEqual((updated["from"], updated["to"]), ("0.9.0", __version__))
        self.assertFalse(data["status"]["update"]["available"])
        status, data, _ = await self.call("GET", "/api/update")
        self.assertEqual([entry["version"] for entry in data["recent"]], [__version__, "1.0.0"])
        self.assertEqual(data["pending"], [])
        # and, whatever was or was not updated, the notes of what is running and what came before
        self.assertEqual([entry["version"] for entry in data["history"]], [__version__, "1.0.0", "0.9.0"])
        self.assertEqual(data["history"][0]["sections"], [{"title": "Features", "items": ["brand new"]}])

    async def test_notes_are_there_the_moment_somebody_asks(self):
        # right after a start nothing has been looked up yet (and with the check switched off, never)
        await self.login()
        self.sup._update_info = None
        self.sup.settings.values["check_for_updates"] = False
        calls = self.releases.api_calls
        status, data, _ = await self.call("GET", "/api/update")
        self.assertEqual(status, 200)
        self.assertEqual([entry["version"] for entry in data["recent"]], [__version__, "1.0.0"])
        self.assertEqual(data["history"][0]["version"], __version__)
        self.assertLessEqual(self.releases.api_calls, calls + 1)
        # GitHub being down is said, not hidden behind an empty list
        self.sup._update_info = None
        self.paths.self_release_cache.unlink()
        self.releases.status = 503
        status, data, _ = await self.call("GET", "/api/update")
        self.assertEqual((status, data["recent"], data["history"]), (200, [], []))
        self.assertIn("503", data["status"]["check_error"])


class ConnectionTests(unittest.IsolatedAsyncioTestCase):
    """How many connections one address may hold, and what happens to an answer nobody reads.
    With stand-ins for the sockets: from this machine every connection is a local one."""

    async def test_one_address_cannot_hold_every_connection_and_unread_answers_are_cut_off(self):
        from unittest import mock

        from nijasc_tpm import httpd

        class Transport:
            aborted = False

            def abort(self):
                self.aborted = True

            def get_write_buffer_size(self):
                return 0

        class Writer:
            def __init__(self, peer, stuck=False):
                self.peer, self.stuck, self.sent, self.transport = peer, stuck, b"", Transport()

            def get_extra_info(self, name):
                return (self.peer, 5555) if name == "peername" else None

            def write(self, data):
                self.sent += data

            async def drain(self):
                pass

            def close(self):
                pass

            async def wait_closed(self):
                if self.stuck:
                    await asyncio.sleep(3600)          # the visitor does not read: the answer never leaves

        async def handler(request):
            return httpd.Response(200, "hello")

        def asking(payload=b"GET / HTTP/1.1\r\n\r\n"):
            reader = asyncio.StreamReader()
            reader.feed_data(payload)
            reader.feed_eof()
            return reader

        server = httpd.Server(handler, [])
        # sixteen visitors from one address that do not get on with their request ...
        waiting = []
        for _ in range(httpd.MAX_PER_PEER):
            silent, writer = asyncio.StreamReader(), Writer("203.0.113.9")
            waiting.append((asyncio.ensure_future(server._client(silent, writer)), silent, writer))
        await asyncio.sleep(0.05)
        self.assertEqual(server._peers, {"203.0.113.9": httpd.MAX_PER_PEER})
        # ... the next one from there is turned away, somebody else is served, and so is this machine (the tunnel)
        refused, other = Writer("203.0.113.9"), Writer("198.51.100.7")
        await server._client(asking(), refused)
        await server._client(asking(), other)
        self.assertTrue(refused.sent.startswith(b"HTTP/1.1 503"), refused.sent[:40])
        self.assertTrue(other.sent.startswith(b"HTTP/1.1 200"), other.sent[:40])
        for _ in range(httpd.MAX_PER_PEER + 4):
            local = Writer("127.0.0.1")
            await server._client(asking(), local)
            self.assertTrue(local.sent.startswith(b"HTTP/1.1 200"))
        for task, silent, _ in waiting:
            silent.feed_eof()
        await asyncio.gather(*(task for task, _, _ in waiting))
        self.assertEqual((server._peers, server._tasks), ({}, set()))
        self.assertTrue(all(writer.transport.aborted for _, _, writer in waiting))     # nothing is left open behind them
        # an answer that is not read: its connection counts until it is cut off, and it is cut off
        with mock.patch.object(httpd, "LINGER", 0.2):
            stuck = Writer("203.0.113.9", stuck=True)
            task = asyncio.ensure_future(server._client(asking(), stuck))
            await asyncio.sleep(0.05)
            self.assertEqual(server._peers, {"203.0.113.9": 1})
            self.assertFalse(stuck.transport.aborted)
            await task
        self.assertTrue(stuck.transport.aborted)
        self.assertEqual((server._peers, server._tasks), ({}, set()))

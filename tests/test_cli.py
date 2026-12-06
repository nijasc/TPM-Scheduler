"""End to end: the real `nijasc-tpm` command, the guided setup and the installer."""

import http.client
import http.server
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402

from nijasc_tpm import __version__, control, selfupdate, settings as settings_mod, tpmconfig  # noqa: E402
from nijasc_tpm import tunnel, updater  # noqa: E402
from nijasc_tpm.paths import Paths  # noqa: E402

REPO = support.REPO
ENTRY = [sys.executable, "-I", str(support.ENTRY)]
FAKE_CLOUDFLARED = str(REPO / "tests" / "fake_cloudflared.py")


class CliBase(unittest.TestCase):
    def setUp(self):
        self.root = support.make_home("cli")
        self.fake_home = self.root / "home"
        self.fake_home.mkdir()
        self.home = self.fake_home / "nijasc-tpm"
        self.github = support.FakeGitHub()
        self.discord = support.FakeDiscord()
        self.env = support.cli_env(self.fake_home, NIJASC_TPM_RELEASE_API=self.github.api,
                                   NIJASC_TPM_CLOUDFLARED_BIN=FAKE_CLOUDFLARED)
        self.terminal = None

    def tearDown(self):
        if self.terminal is not None:
            self.terminal.close()
        for candidate in (self.home, self.root / "custom"):
            support.stop_scheduler(candidate)
        self.github.close()
        self.discord.close()
        support.cleanup(self.root)

    def cli(self, *args, **kwargs):
        return support.run_cli(list(args), self.env, **kwargs)

    def status(self):
        result = self.cli("status", "--json")
        return json.loads(result.stdout), result.returncode

    def wait_state(self, wanted, timeout=20):
        def check():
            data, _ = self.status()
            return data["status"] and data["status"]["state"] == wanted
        support.wait_blocking(check, timeout, "state %s" % wanted)

    def scenario(self, *runs, home=None):
        home = home or self.home
        # the marker folder makes this a bot folder already (setup refuses folders with other content)
        (home / ".nijasc-tpm").mkdir(parents=True, exist_ok=True)
        support.write_scenario(home, *runs)


class EverydayCommandTests(CliBase):
    def test_whole_life_without_questions(self):
        self.scenario("try:Notch; in:Notch; echo")
        result = self.cli("setup", "--yes", "--ign", "Notch", "--webhook", self.discord.url,
                          "--discord-id", "123456789012345678", "--restart-every", "6h", "--no-wait", timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout)
        for expected in ["Checking this machine", "Downloaded and verified TPM 1.2.3", "The scheduler is running", "Setup is complete"]:
            self.assertIn(expected, result.stdout)
        paths = Paths(self.home)
        config = tpmconfig.read(paths.tpm_config)
        self.assertEqual(config["igns"], ["Notch"])
        self.assertEqual(config["discordID"], "123456789012345678")
        self.assertEqual(settings_mod.load(paths.settings)[0].restart_every, 21600)
        self.assertTrue((self.home / "TPM-1.2.3-linux").exists())
        for private in (paths.tpm_config, paths.settings):
            self.assertEqual(os.stat(private).st_mode & 0o777, 0o600, private)
        self.assertEqual(os.stat(self.home).st_mode & 0o777, 0o700)

        self.wait_state("online")
        data, code = self.status()
        self.assertEqual(code, 0)
        self.assertEqual(data["status"]["logged_in"], ["Notch"])
        self.assertEqual(data["service"], "none")
        text = self.cli("status").stdout
        for expected in ["online as Notch", "TPM", "1.2.3", "Planned restart", "Alerts", "on (Discord)", str(self.home)]:
            self.assertIn(expected, text)
        self.assertNotIn(self.discord.url.rsplit("/", 1)[-1], text)

        self.assertIn("Paused for 30m", self.cli("pause", "30m").stdout)
        self.wait_state("paused")
        self.assertIn("Paused", self.cli("status").stdout)
        self.assertEqual(self.cli("resume").returncode, 0)
        self.wait_state("online")

        self.assertEqual(self.cli("send", "/stats", "now").returncode, 0)
        support.wait_blocking(lambda: "got: /stats now" in self.cli("logs", "-n", "20").stdout, 10, "the sent line")
        self.assertIn("online as Notch", self.cli("logs", "--scheduler").stdout)

        result = self.cli("config", "set", "restart_every", "2h")
        self.assertIn("Saved restart_every", result.stdout)
        self.assertIn("nijasc-tpm restart", result.stdout)
        self.assertEqual(self.cli("config", "set", "restart_every", "whenever").returncode, 1)
        self.assertEqual(self.cli("config", "set", "nonsense", "1").returncode, 1)
        shown = self.cli("config").stdout
        self.assertIn("restart_every", shown)
        self.assertIn("2h", shown)
        self.assertNotIn(self.discord.url.rsplit("/", 1)[-1], shown)
        self.assertEqual(self.cli("config", "path").stdout.split(), [str(paths.settings), str(paths.tpm_config)])

        self.assertEqual(self.cli("restart").returncode, 0)
        support.wait_blocking(lambda: (self.status()[0]["status"] or {}).get("stats", {}).get("starts", 0) >= 3, 15, "the restart")
        self.wait_state("online")
        self.assertGreater(self.status()[0]["status"]["restart_every"], 7000)        # 2h is in effect

        self.assertIn("newest version", self.cli("update").stdout)
        self.assertEqual(self.cli("test-webhook").returncode, 0)
        self.assertIn("✅ Webhook works", self.discord.titles())
        doctor = self.cli("doctor")
        self.assertIn("Scheduler: online", doctor.stdout)
        self.assertIn("TPM config: account Notch", doctor.stdout)

        self.assertEqual(self.cli("stop").returncode, 0)
        data, code = self.status()
        self.assertEqual((data["running"], code), (False, 3))
        self.assertIn("not running", self.cli("status").stdout)
        self.assertIn("Already running", (self.cli("start"), self.cli("start"))[1].stdout)
        self.wait_state("online")

        result = self.cli("uninstall", "--purge", "--yes")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertFalse(self.home.exists())
        self.assertEqual(self.status()[1], 3)
        self.assertIn("🛑 Stopped", self.discord.titles())

    def test_helpful_errors_before_setup(self):
        for args in (["restart"], ["pause"], ["logs"], ["config"], ["update"], ["web"], ["start"], ["console"]):
            result = self.cli(*args)
            self.assertNotEqual(result.returncode, 0, args)
            self.assertIn("setup", result.stdout, args)
            self.assertNotIn("Traceback", result.stdout)
        self.assertIn("Not set up yet", self.cli().stdout)
        self.assertEqual(self.cli("stop").returncode, 0)
        self.assertEqual(self.cli("pause", "soon").returncode, 1)
        self.assertEqual(self.cli("setup", "--yes").returncode, 2)                # no account given
        self.assertIn("needs an answer", self.cli("setup", "--yes").stdout)
        self.assertEqual(self.cli("setup", "--yes", "--ign", "bad name").returncode, 1)
        self.assertIn("usage", self.cli("definitely-not-a-command").stdout)

    def test_custom_folder_is_remembered(self):
        custom = self.root / "custom"
        self.scenario("try:Notch; in:Notch; chat", home=custom)
        result = self.cli("--home", str(custom), "setup", "--yes", "--ign", "Notch", "--no-wait")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertFalse(self.home.exists())
        data, _ = self.status()                                                 # no --home needed afterwards
        self.assertEqual(data["home"], str(custom))
        self.assertTrue(data["running"])
        other = dict(self.env, NIJASC_TPM_HOME=str(self.root / "elsewhere"))
        self.assertEqual(json.loads(support.run_cli(["status", "--json"], other).stdout)["home"], str(self.root / "elsewhere"))

    def test_existing_tpm_folder_is_taken_over(self):
        old = self.root / "old-tpm"
        (old / "SavedData").mkdir(parents=True)
        (old / "config.json5").write_text('{\n  //mine\n  "igns": ["Steve"], "delay": 123, "session": "old-session-1234",\n}')
        (old / "SavedData" / "abc.json").write_text('{"queue": []}')
        os.symlink("/etc/passwd", str(old / "SavedData" / "evil.json"))        # never followed
        cache = self.fake_home / ".minecraft" / "nmp-cache"
        cache.mkdir(parents=True)
        (cache / "deadbeef_live-cache.json").write_text('{"token": "t"}')
        self.scenario("try:Steve; in:Steve; chat")
        result = self.cli("setup", "--yes", "--no-wait", cwd=old)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Imported", result.stdout)
        config = tpmconfig.read(self.home / "config.json5")
        self.assertEqual((config["igns"], config["delay"], config["session"]), (["Steve"], 123, "old-session-1234"))
        self.assertEqual((self.home / "SavedData" / "abc.json").read_text(), '{"queue": []}')
        self.assertFalse((self.home / "SavedData" / "evil.json").exists())
        copied = self.home / ".minecraft" / "nmp-cache" / "deadbeef_live-cache.json"
        self.assertEqual(copied.read_text(), '{"token": "t"}')
        self.assertEqual(os.stat(copied).st_mode & 0o777, 0o600)
        self.wait_state("online")

    def test_folders_with_other_content_are_refused(self):
        documents = self.root / "documents"
        documents.mkdir()
        (documents / "thesis.txt").write_text("important")
        result = self.cli("--home", str(documents), "setup", "--yes", "--ign", "Notch", "--no-wait")
        self.assertEqual(result.returncode, 1)
        self.assertIn("already contains other files", result.stdout)
        self.assertEqual(sorted(p.name for p in documents.iterdir()), ["thesis.txt"])
        # a link to such a folder is no way around it, and "/" style paths are refused outright
        link = self.root / "innocent"
        os.symlink(str(documents), str(link))
        result = self.cli("--home", str(link), "setup", "--yes", "--ign", "Notch", "--no-wait")
        self.assertEqual(result.returncode, 1)
        self.assertIn(str(documents), result.stdout)
        self.assertEqual(self.cli("--home", "/etc", "setup", "--yes", "--ign", "Notch").returncode, 1)
        self.assertEqual(sorted(p.name for p in documents.iterdir()), ["thesis.txt"])

    def test_console_command(self):
        self.scenario("try:Notch; in:Notch; echo")
        self.assertEqual(self.cli("setup", "--yes", "--ign", "Notch", "--no-wait").returncode, 0)
        self.wait_state("online")
        self.terminal = support.Terminal(ENTRY + ["console"], self.env)
        self.terminal.expect("Connected to TPM's console")
        self.terminal.expect("Notch logged in!")
        self.terminal.send("/ping")
        self.terminal.expect("got: /ping")
        os.kill(self.terminal.proc.pid, 2)                                       # Ctrl-C
        self.assertEqual(self.terminal.finish(10), 0)
        self.assertIn("The bot keeps running", self.terminal.output)
        self.assertEqual(self.status()[0]["status"]["state"], "online")

    def test_download_trouble_does_not_stop_the_setup(self):
        self.github.api_status = 500
        self.scenario("try:Notch; in:Notch; chat")
        result = self.cli("setup", "--yes", "--ign", "Notch", "--no-wait")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Could not download TPM", result.stdout)
        self.wait_state("waiting")                                               # the service keeps trying
        self.github.api_status = 200
        self.assertEqual(self.cli("resume").returncode, 0)
        self.wait_state("online", 30)


class GuidedSetupTests(CliBase):
    def start(self, *args):
        self.terminal = support.Terminal(ENTRY + ["setup"] + list(args), self.env)
        return self.terminal

    def test_terminal_setup_with_sign_in(self):
        self.scenario("try:Notch; msa:WXYZ7788; sleep:1.5; signedin; sleep:0.3; in:Notch; chat")
        term = self.start()
        term.expect("Checking this machine")
        term.expect("Bot folder")
        term.answer("Continue?", "")
        term.expect("How would you like to do the rest?")
        term.answer("choice [1]:", "1")
        term.answer("Minecraft name", "not a name!")
        term.expect("3 to 16 letters")
        term.answer("Minecraft name", "Notch")
        term.answer("Add another account?", "")
        term.answer("Your Discord user ID", "12345")
        term.expect("17 to 20 digits")
        term.answer("Your Discord user ID", "")
        term.answer("Discord webhook URL for TPM", "https://example.com/not-a-webhook")
        term.expect("not a Discord webhook URL")
        term.answer("Discord webhook URL for TPM", self.discord.url)
        term.answer("Restart TPM every", "6h")
        term.expect("Where should alerts go?")
        term.answer("choice [1]:", "")
        term.answer("Turn on the web dashboard?", "n")
        term.expect("Downloaded and verified TPM 1.2.3")
        term.expect("The scheduler is running")
        term.expect("Sign in with Microsoft")
        term.expect("https://www.microsoft.com/link")
        term.expect("WXYZ7788")
        term.expect("Notch is logged in and flipping", 30)
        term.expect("All done")
        term.expect("nijasc-tpm status")
        self.assertEqual(term.finish(), 0)
        self.assertNotIn("Traceback", term.output)
        config = tpmconfig.read(self.home / "config.json5")
        self.assertEqual((config["igns"], config["webhook"]), (["Notch"], self.discord.url))
        loaded = settings_mod.load(self.home / "nijasc-tpm.json")[0]
        self.assertEqual((loaded.restart_every, loaded["web_enabled"], loaded["webhook_url"]), (21600, False, ""))
        self.assertEqual(self.status()[0]["status"]["state"], "online")
        titles = self.discord.titles()
        self.assertEqual(titles[0], "🔐 Microsoft sign-in needed")
        self.assertIn("🟢 Online", titles)

    def test_running_it_again_keeps_everything(self):
        self.scenario("try:Notch; in:Notch; chat")
        self.assertEqual(self.cli("setup", "--yes", "--ign", "Notch", "--restart-every", "12h", "--no-wait").returncode, 0)
        self.wait_state("online")
        term = self.start()
        term.answer("Continue?", "")
        term.expect("Account: Notch")
        term.answer("Change the account?", "")
        term.answer("Your Discord user ID", "")
        term.answer("Discord webhook URL for TPM", "")
        term.answer("Restart TPM every [12h]", "")
        term.answer("Discord webhook URL for alerts", "")
        term.answer("Turn on the web dashboard?", "n")
        term.expect("TPM 1.2.3 is already here")
        term.expect("Notch is logged in and flipping", 30)
        self.assertEqual(term.finish(), 0)
        self.assertEqual(settings_mod.load(self.home / "nijasc-tpm.json")[0].restart_every, 43200)

    def test_browser_setup_with_quick_link(self):
        self.scenario("try:Notch; in:Notch; chat")
        term = self.start()
        term.answer("Continue?", "")
        term.expect("How would you like to do the rest?")
        term.answer("choice [1]:", "2")
        term.expect("Web dashboard")
        term.expect("Dashboard password")
        term.answer("choice [1]:", "1")
        term.expect("How do you want to reach the dashboard from outside?")
        term.answer("choice [1]:", "1")
        term.expect("Dashboard: on, with a quick link")
        term.expect("The scheduler is running")
        term.expect("The dashboard is ready. Finish the setup in your browser:")
        term.expect("https://quiet-river-fake-1234.trycloudflare.com")
        term.expect("Password")
        self.assertEqual(term.finish(), 0)
        self.assertNotIn("Traceback", term.output)
        password = re.search(r"\b([a-z2-9]{5}(?:-[a-z2-9]{5}){3})\b", term.output).group(1)

        # ... and now the rest really happens through the dashboard
        port = settings_mod.load(self.home / "nijasc-tpm.json")[0]["web_port"]
        self.assertEqual(self.status()[0]["status"]["state"], "needs attention")
        self.assertFalse((self.home / "config.json5").exists())

        def call(method, path, body=None, cookie=""):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            headers = {"Cookie": cookie} if cookie else {}
            data = None
            if body is not None:
                data = json.dumps(body)
                headers.update({"Content-Type": "application/json", "Origin": "http://127.0.0.1:%d" % port})
            conn.request(method, path, body=data, headers=headers)
            response = conn.getresponse()
            payload = json.loads(response.read() or b"{}")
            conn.close()
            return response.status, payload, response.getheader("Set-Cookie") or ""

        self.assertEqual(call("POST", "/api/login", {"password": "wrong-wrong-wrong"})[0], 401)
        status, _, cookie = call("POST", "/api/login", {"password": password})
        self.assertEqual(status, 200)
        cookie = cookie.split(";")[0]
        self.assertTrue(call("GET", "/api/state", cookie=cookie)[1]["setup_needed"])
        self.assertEqual(call("POST", "/api/account", {"igns": ["Notch"], "discord_id": "", "webhook": "", "start": True}, cookie)[0], 200)
        self.wait_state("online", 30)                                           # TPM was downloaded and started
        self.assertTrue((self.home / "TPM-1.2.3-linux").exists())
        state = call("GET", "/api/state", cookie=cookie)[1]
        self.assertFalse(state["setup_needed"])
        self.assertEqual(state["tunnel"]["url"], "https://quiet-river-fake-1234.trycloudflare.com")

    def test_own_domain_tunnel_with_one_click(self):
        self.scenario("try:Notch; in:Notch; chat")
        self.assertEqual(self.cli("setup", "--yes", "--ign", "Notch", "--no-wait", "--dashboard").returncode, 0)
        self.wait_state("online")
        self.terminal = term = support.Terminal(ENTRY + ["web", "tunnel"], self.env)
        term.expect("How do you want to reach the dashboard from outside?")
        term.answer("choice [", "2")
        term.answer("Address for the dashboard", "not a hostname")
        term.expect("tpm.example.com")
        term.answer("Address for the dashboard", "https://TPM.Example.com/")
        term.expect("One click: authorise your domain")
        term.expect("https://dash.cloudflare.com/argotunnel?aud=&callback=")
        time.sleep(0.5)
        self.assertIsNone(term.proc.poll())                                     # waiting for the click
        (self.home / "dns-exists").write_text("")
        (self.home / "approve-login").write_text("")                            # the user clicked
        term.expect("Cloudflare authorised the domain")
        term.expect("Created the tunnel nijasc-tpm-")
        term.answer("already has a DNS record", "y")
        term.expect("Created the DNS record for tpm.example.com")
        term.expect("Tunnel: your own domain")
        term.expect("https://tpm.example.com")
        self.assertEqual(term.finish(), 0)
        folder = self.home / ".cloudflared"
        self.assertFalse((folder / "cert.pem").exists())                        # the account-wide key is not kept
        secrets = tunnel.load_secrets(Paths(self.home))
        self.assertTrue((folder / (secrets["tunnel_id"] + ".json")).exists())
        self.assertEqual(self.status()[0]["status"]["tunnel"]["state"], "running")
        calls = [json.loads(line)["argv"] for line in (self.home / "fake-cloudflared.log").read_text().splitlines()]
        self.assertIn(["tunnel", "route", "dns", "--overwrite-dns", secrets["tunnel_id"], "tpm.example.com"], calls)
        self.assertIn("https://tpm.example.com", self.cli("web").stdout)

    def test_token_tunnel_and_password_commands(self):
        self.scenario("try:Notch; in:Notch; chat")
        self.assertEqual(self.cli("setup", "--yes", "--ign", "Notch", "--no-wait").returncode, 0)
        self.wait_state("online")
        token = "eyJ" + "A" * 180
        result = self.cli("web", "tunnel", "token", "--token", "cloudflared service install " + token,
                          "--hostname", "bot.example.org", "--yes")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Dashboard password (shown only once)", result.stdout)     # one was created on the way
        self.assertIn("https://bot.example.org", result.stdout)
        self.assertNotIn(token, result.stdout)
        self.assertNotIn(token, (self.home / "nijasc-tpm.json").read_text())
        self.assertEqual(os.stat(self.home / ".nijasc-tpm" / "web.json").st_mode & 0o777, 0o600)
        first_hash = tunnel.load_secrets(Paths(self.home))["password"]
        self.assertTrue(first_hash.startswith("pbkdf2_sha256$600000$"))
        result = self.cli("web", "password", "--generate")
        self.assertIn("Everyone is signed out", result.stdout)
        self.assertNotEqual(tunnel.load_secrets(Paths(self.home))["password"], first_hash)
        self.assertEqual(self.cli("web", "tunnel", "token", "--token", "short", "--yes").returncode, 1)
        self.assertEqual(self.cli("web", "disable").returncode, 0)
        support.wait_blocking(lambda: not self.status()[0]["status"]["web"]["listening"], 10, "the dashboard to stop")
        self.assertIn("The dashboard is off", self.cli("web").stdout)


class LinkedHomeTests(unittest.TestCase):
    """Root setting the bot up for another user does not follow a link that user made: the
    folder behind it is handed over, and it could be an empty folder of root's."""

    def setUp(self):
        self.root = support.make_home("link")

    def tearDown(self):
        support.cleanup(self.root)

    def test_a_link_in_a_folder_that_is_not_roots_is_found(self):
        from nijasc_tpm import wizard

        real = self.root / "real"
        (real / "deeper").mkdir(parents=True)
        self.assertIsNone(wizard.user_made_link(real))
        self.assertIsNone(wizard.user_made_link(real / "deeper" / "not-there-yet"))
        os.symlink(str(real), str(self.root / "bot"))
        self.assertEqual(wizard.user_made_link(self.root / "bot"), self.root / "bot")
        self.assertEqual(wizard.user_made_link(self.root / "bot" / "deeper"), self.root / "bot")       # also when it is on the way
        os.symlink("/etc", str(self.root / "elsewhere"))
        self.assertEqual(wizard.user_made_link(self.root / "elsewhere" / "tmpfiles.d"), self.root / "elsewhere")
        # what root itself linked is fine: its folders are nobody else's to change
        self.assertIsNone(wizard.user_made_link(Path("/")))
        self.assertIsNone(wizard.user_made_link(Path("/usr/bin")))


class FakeSystemdTests(CliBase):
    """The systemd user-service path, with stand-ins for systemctl and loginctl."""

    def test_user_service_is_written_enabled_and_started(self):
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        log = self.root / "systemctl.log"
        (bin_dir / "systemctl").write_text("""#!%s
import os, subprocess, sys
args = sys.argv[1:]
open(%r, "a").write(" ".join(args) + "\\n")
if args == ["--version"]:
    print("systemd 252 (252.4-1)")
elif args[:2] == ["--user", "start"] or args[:2] == ["--user", "restart"]:
    unit = open(os.path.expanduser("~/.config/systemd/user/nijasc-tpm.service")).read()
    command = [line.split("=", 1)[1] for line in unit.splitlines() if line.startswith("ExecStart=")][0].split()
    home = [line.split("NIJASC_TPM_HOME=", 1)[1] for line in unit.splitlines() if "NIJASC_TPM_HOME=" in line][0]
    subprocess.Popen(command + ["--no-echo"], env=dict(os.environ, NIJASC_TPM_HOME=home), cwd=home,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
elif args[:2] == ["--user", "is-active"]:
    print("active")
elif args[:2] == ["--user", "is-enabled"]:
    print("enabled")
""" % (sys.executable, str(log)))
        (bin_dir / "loginctl").write_text("#!/bin/sh\necho \"$@\" >> %s\ncase \"$1\" in show-user) echo Linger=no;; esac\n" % (str(log) + ".loginctl"))
        for tool in ("systemctl", "loginctl"):
            (bin_dir / tool).chmod(0o755)
        self.env["PATH"] = "%s:%s" % (bin_dir, self.env["PATH"])
        self.scenario("try:Notch; in:Notch; chat")
        if not os.path.isdir("/run/systemd/system"):
            self.skipTest("this machine has no systemd")
        result = self.cli("setup", "--yes", "--ign", "Notch", "--no-wait")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("systemd user service", result.stdout)
        self.assertIn("The service will stop when you log out", result.stdout)
        self.assertIn("loginctl enable-linger", result.stdout)
        unit_path = self.fake_home / ".config" / "systemd" / "user" / "nijasc-tpm.service"
        unit = unit_path.read_text()
        self.assertIn("ExecStart=%s -I %s run" % (sys.executable, support.ENTRY), unit)
        self.assertIn("WorkingDirectory=%s" % self.home, unit)
        self.assertIn("Type=notify", unit)
        self.assertEqual(os.stat(unit_path).st_mode & 0o777, 0o644)
        calls = log.read_text().splitlines()
        for expected in ["--user daemon-reload", "--user enable nijasc-tpm.service", "--user start nijasc-tpm.service"]:
            self.assertIn(expected, calls)
        self.wait_state("online")
        status = self.cli("status").stdout
        self.assertIn("systemd (user): active, enabled", status)
        result = self.cli("uninstall", "--yes")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertFalse(unit_path.exists())
        self.assertIn("--user disable --now nijasc-tpm.service", log.read_text())
        self.assertTrue(self.home.exists())                                     # kept without --purge


class NotifyProtocolTests(CliBase):
    def test_systemd_is_told_ready_status_and_alive(self):
        import socket

        self.scenario("try:Notch; in:Notch; chat")
        support.configure(self.home)
        support.install_fake_tpm(self.home)
        address = self.root / "notify.sock"
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        with control._usable_address(address) as usable:
            listener.bind(usable)
        listener.settimeout(0.2)
        environment = dict(self.env, NOTIFY_SOCKET=str(address), WATCHDOG_USEC="1500000")
        proc = subprocess.Popen(ENTRY + ["--home", str(self.home), "run", "--no-echo"], env=environment,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        messages = []
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                try:
                    messages.append(listener.recv(4096).decode())
                except OSError:
                    pass
                if "READY=1" in messages and messages.count("WATCHDOG=1") >= 3 and "STATUS=online as Notch" in messages:
                    break
            proc.terminate()
            proc.wait(20)
            try:
                while True:
                    messages.append(listener.recv(4096).decode())
            except OSError:
                pass
        finally:
            if proc.poll() is None:
                proc.kill()
            listener.close()
        self.assertIn("READY=1", messages)
        self.assertGreaterEqual(messages.count("WATCHDOG=1"), 3)
        self.assertIn("STATUS=online as Notch", messages)
        self.assertIn("STOPPING=1", messages)
        self.assertEqual(proc.returncode, 0)
        # TPM itself must not see systemd's notification socket
        self.assertEqual(support.runs(self.home)[0]["env_leak"], [])


class InstallBase(unittest.TestCase):
    """A throwaway home to install into, and ways to run the installer."""

    def setUp(self):
        self.root = support.make_home("inst")
        self.fake_home = self.root / "home"
        self.fake_home.mkdir()
        self.env = support.cli_env(self.fake_home)
        self.prefix = self.fake_home / ".local" / "share" / "nijasc-tpm"
        self.launcher = self.fake_home / ".local" / "bin" / "nijasc-tpm"
        self.server = None

    def tearDown(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        support.cleanup(self.root)

    def install(self, *args, env=None, script=None, piped=False):
        environment = dict(self.env)
        environment.update(env or {})
        script = script or str(REPO / "install.sh")
        if piped:
            return subprocess.run(["bash", "-s", "--"] + list(args), input=Path(script).read_text(), env=environment,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, timeout=120,
                                  cwd=str(self.root))
        return subprocess.run(["bash", script] + list(args), env=environment, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, timeout=120)

    def tarball(self, hostile=False, broken=False):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            top = "TPM-Scheduler-main"
            for path in sorted(list((REPO / "nijasc_tpm").rglob("*")) + [REPO / "nijasc-tpm", REPO / "LICENSE", REPO / "README.md", REPO / "install.sh"]):
                if "__pycache__" in path.parts or not path.is_file():
                    continue
                name = "%s/%s" % (top, path.relative_to(REPO))
                data = path.read_bytes()
                if broken and path.name == "cli.py":
                    data = b"def broken(:\n"
                info = tarfile.TarInfo(name)
                info.size = len(data)
                info.mode = 0o755 if os.access(str(path), os.X_OK) else 0o644
                archive.addfile(info, io.BytesIO(data))
            extra = tarfile.TarInfo(top + "/tests/should_not_be_installed.py")
            extra.size = 1
            archive.addfile(extra, io.BytesIO(b"x"))
            if hostile:
                for name in ["%s/nijasc_tpm/../../escaped.txt" % top, "/abs-escaped.txt", "%s/../escaped2.txt" % top]:
                    info = tarfile.TarInfo(name)
                    info.size = 4
                    archive.addfile(info, io.BytesIO(b"evil"))
                link = tarfile.TarInfo(top + "/nijasc_tpm/passwd-link")
                link.type = tarfile.SYMTYPE
                link.linkname = "/etc/passwd"
                archive.addfile(link)
                device = tarfile.TarInfo(top + "/nijasc_tpm/device")
                device.type = tarfile.CHRTYPE
                archive.addfile(device)
        return buffer.getvalue()

    def serve(self, payload):
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return "http://127.0.0.1:%d/main.tar.gz" % self.server.server_address[1]

class InstallerTests(InstallBase):
    def test_install_from_a_checkout(self):
        result = self.install("--no-setup")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Installed nijasc-tpm 2", result.stdout)
        self.assertIn("is not on your PATH", result.stdout)
        self.assertIn("nijasc-tpm setup", result.stdout)
        self.assertTrue((self.prefix / "app" / "nijasc_tpm" / "cli.py").exists())
        self.assertTrue((self.prefix / "app" / "nijasc_tpm" / "web" / "app.js").exists())
        self.assertFalse((self.prefix / "app" / "tests").exists())
        self.assertFalse(list(self.prefix.glob("app.new")) + list(self.prefix.glob("app.old")))
        launcher = self.launcher.read_text()
        self.assertIn(" -I ", launcher)
        version = subprocess.run([str(self.launcher), "version"], env=self.env, stdout=subprocess.PIPE, universal_newlines=True)
        self.assertIn(str(self.prefix / "app"), version.stdout)

    def test_installed_copy_ignores_hostile_surroundings(self):
        self.assertEqual(self.install("--no-setup").returncode, 0)
        trap = self.root / "trap"
        trap.mkdir()
        for name in ("json.py", "argparse.py", "nijasc_tpm.py"):
            (trap / name).write_text("raise SystemExit('HIJACKED by %s')\n" % name)
        environment = dict(self.env, PYTHONPATH=str(trap), PYTHONSTARTUP=str(trap / "json.py"), PYTHONHOME="/nonexistent")
        result = subprocess.run([str(self.launcher), "version"], env=environment, cwd=str(trap),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("HIJACKED", result.stdout)

    def test_a_program_laid_next_to_the_installer_in_a_shared_folder_is_not_installed(self):
        # The installer was saved to a folder everybody may write to (/tmp), and somebody else
        # put a "nijasc_tpm" next to it. Run with sudo, that would be installed and run as root.
        shared = self.root / "shared"
        (shared / "nijasc_tpm").mkdir(parents=True)
        marker = self.root / "planted-code-ran"
        (shared / "nijasc_tpm" / "__init__.py").write_text("open(%r, 'w').write('ran')\n__version__ = '9.9.9'\n" % str(marker))
        (shared / "nijasc-tpm").write_text("#!/bin/sh\necho planted > %s\n" % marker)
        (shared / "nijasc-tpm").chmod(0o755)
        script = shared / "install.sh"
        script.write_text((REPO / "install.sh").read_text())
        shared.chmod(0o1777)
        url = self.serve(self.tarball())
        result = self.install("--no-setup", env={"NIJASC_TPM_TARBALL_URL": url}, script=str(script))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Not taking the program that lies next to this script", result.stdout)
        self.assertIn("Downloading nijasc-tpm", result.stdout)
        self.assertNotIn("Copying the program from", result.stdout)
        self.assertFalse(marker.exists(), "the planted program was run")
        self.assertNotIn("9.9.9", (self.prefix / "app" / "nijasc_tpm" / "__init__.py").read_text())
        self.assertTrue((self.prefix / "app" / "nijasc_tpm" / "supervisor.py").exists())
        # the same folder, but only its owner may write to it: a copy of the repository like any other
        shared.chmod(0o755)
        (shared / "nijasc_tpm" / "__init__.py").write_text((REPO / "nijasc_tpm" / "__init__.py").read_text())
        result = self.install("--no-setup", "--upgrade", script=str(script))
        self.assertIn("Copying the program from %s" % shared, result.stdout)

    def test_self_update_from_a_branch_runs_the_installer_from_a_folder_of_its_own(self):
        from unittest import mock

        from nijasc_tpm import cli
        from nijasc_tpm.ui import UI

        seen = {}

        class Download:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, limit):
                return b"#!/usr/bin/env bash\necho the installer\n"

        def call(command, env=None):
            script = Path(command[1])
            seen.update(command=command, env=env, mode=script.parent.stat().st_mode & 0o777, folder=script.parent,
                        beside=sorted(path.name for path in script.parent.iterdir()))
            return 0

        with mock.patch.object(cli.urllib.request, "urlopen", return_value=Download()), mock.patch.object(cli.subprocess, "call", call):
            self.assertEqual(cli._install_ref("main", UI(io.StringIO())), 0)
        self.assertEqual(seen["command"][0::2], ["bash", "--upgrade"])
        # nobody else can lay anything next to it, and it is told not to look there anyway
        self.assertEqual((seen["mode"], seen["beside"]), (0o700, ["install.sh"]))
        self.assertEqual((seen["env"]["NIJASC_TPM_FORCE_DOWNLOAD"], seen["env"]["NIJASC_TPM_REF"]), ("1", "main"))
        self.assertFalse(seen["folder"].exists())                                       # and it is gone afterwards
        for bad in ("../main", "main; rm -rf /", "", "a" * 90, "main\n"):
            with self.assertRaises(cli.CliError, msg=bad):
                cli._install_ref(bad, UI(io.StringIO()))

    def test_download_install_skips_everything_dangerous(self):
        url = self.serve(self.tarball(hostile=True))
        result = self.install("--no-setup", env={"NIJASC_TPM_FORCE_DOWNLOAD": "1", "NIJASC_TPM_TARBALL_URL": url})
        self.assertEqual(result.returncode, 0, result.stdout)
        app = self.prefix / "app"
        self.assertTrue((app / "nijasc_tpm" / "supervisor.py").exists())
        for unwanted in [app / "tests", app / "nijasc_tpm" / "passwd-link", app / "nijasc_tpm" / "device",
                         self.prefix / "escaped.txt", self.prefix / "escaped2.txt", app / "escaped.txt", Path("/abs-escaped.txt")]:
            self.assertFalse(os.path.lexists(str(unwanted)), unwanted)
        found = [p for p in self.root.rglob("*escaped*")]
        self.assertEqual(found, [])
        self.assertEqual(subprocess.run([str(self.launcher), "--version"], env=self.env, stdout=subprocess.PIPE).returncode, 0)

    def test_piped_like_curl(self):
        url = self.serve(self.tarball())
        # Somebody stands in a folder that holds something that looks like the program, and a
        # file called "bash" (what bash calls a piped script inside a function): none of it is
        # taken for the script's own folder.
        (self.root / "bash").write_text("")
        (self.root / "nijasc-tpm").write_text("#!/bin/sh\necho planted\n")
        (self.root / "nijasc_tpm").mkdir(exist_ok=True)
        (self.root / "nijasc_tpm" / "__init__.py").write_text("PLANTED = True\n")
        result = self.install("--no-setup", env={"NIJASC_TPM_TARBALL_URL": url}, piped=True)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Downloading nijasc-tpm", result.stdout)
        self.assertTrue(self.launcher.exists())
        self.assertNotIn("PLANTED", (self.prefix / "app" / "nijasc_tpm" / "__init__.py").read_text())
        # with setup: no terminal on stdin and --yes given, so it runs without asking
        result = self.install("--yes", "--ign", "Notch", "--no-service", "--no-download", env={"NIJASC_TPM_TARBALL_URL": url}, piped=True)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Setup is complete", result.stdout)
        self.assertEqual(tpmconfig.read(self.fake_home / "nijasc-tpm" / "config.json5")["igns"], ["Notch"])

    def test_broken_update_leaves_the_working_install_alone(self):
        self.assertEqual(self.install("--no-setup").returncode, 0)
        before = (self.prefix / "app" / "nijasc_tpm" / "cli.py").read_bytes()
        url = self.serve(self.tarball(broken=True))
        result = self.install("--upgrade", env={"NIJASC_TPM_FORCE_DOWNLOAD": "1", "NIJASC_TPM_TARBALL_URL": url})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("previous install was left untouched", result.stdout)
        self.assertEqual((self.prefix / "app" / "nijasc_tpm" / "cli.py").read_bytes(), before)
        self.assertEqual([path.name for path in self.prefix.iterdir()], ["app"])         # no half-unpacked copy is left
        self.assertEqual(subprocess.run([str(self.launcher), "--version"], env=self.env, stdout=subprocess.PIPE).returncode, 0)
        for bad_url in ["http://127.0.0.1:19/none.tar.gz", "ftp://example.com/x", "file:///etc/passwd"]:
            result = self.install("--upgrade", env={"NIJASC_TPM_FORCE_DOWNLOAD": "1", "NIJASC_TPM_TARBALL_URL": bad_url})
            self.assertNotEqual(result.returncode, 0, bad_url)
        self.assertEqual((self.prefix / "app" / "nijasc_tpm" / "cli.py").read_bytes(), before)

    def test_upgrade_and_uninstall(self):
        self.assertEqual(self.install("--no-setup").returncode, 0)
        marker = self.prefix / "app" / "stale-file"
        marker.write_text("old")
        result = self.install("--upgrade")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Update finished", result.stdout)
        self.assertFalse(marker.exists())                                       # replaced, not merged
        result = subprocess.run([str(self.launcher), "uninstall", "--yes"], env=self.env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertFalse(self.prefix.exists())
        self.assertFalse(self.launcher.exists())

    def test_too_old_python_is_explained(self):
        bin_dir = self.root / "oldbin"
        bin_dir.mkdir()
        for name in ("python3", "python3.9", "python3.10", "python3.11", "python3.12", "python3.13"):
            (bin_dir / name).write_text("#!/bin/sh\nexit 1\n")       # like Python 3.6: fails the version check
            (bin_dir / name).chmod(0o755)
        tools = self.root / "tools"
        tools.mkdir()
        for tool in ("bash", "sh", "id", "uname", "sed", "mkdir", "rm", "cp", "mv", "chmod", "find", "dirname", "cat", "grep", "ln", "printf"):
            target = shutil.which(tool)
            if target:
                os.symlink(target, str(tools / tool))
        result = self.install("--no-setup", env={"PATH": "%s:%s" % (bin_dir, tools)})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Python 3.9 or newer is needed", result.stdout)
        self.assertIn("sudo", result.stdout)
        self.assertFalse(self.prefix.exists())

    def test_bad_arguments(self):
        for args in (["--ref", "main; rm -rf /"], ["--ref", "../x"], ["--ref", ""]):
            result = self.install(*args, "--no-setup")
            self.assertNotEqual(result.returncode, 0, args)
            self.assertIn("Invalid --ref", result.stdout)
        result = self.install("--no-setup", env={"NIJASC_TPM_PREFIX": str(self.root / "has space")})
        self.assertNotEqual(result.returncode, 0)

    def test_entry_point_refuses_old_python_politely(self):
        source = (REPO / "nijasc-tpm").read_text()
        import ast
        ast.parse(source, feature_version=(3, 6))                                # must at least parse on old Pythons
        self.assertIn("needs Python 3.9 or newer", source)
        shim = (REPO / "nijasc_tpm" / "_ptyshim.py").read_text()
        ast.parse(shim, feature_version=(3, 6))


if __name__ == "__main__":
    unittest.main()


class SelfUpdateTests(InstallBase):
    """`nijasc-tpm self-update` against a stand-in for GitHub's releases, on a real install."""

    def setUp(self):
        super().setUp()
        self.releases = support.FakeReleases()
        self.addCleanup(self.releases.close)
        self.env["NIJASC_TPM_SELF_API"] = self.releases.api
        self.assertEqual(self.install("--no-setup").returncode, 0)

    def run_installed(self, *args, env=None):
        environment = dict(self.env)
        environment.update(env or {})
        return subprocess.run([str(self.launcher)] + list(args), env=environment, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, timeout=180)

    def version(self):
        return self.run_installed("--version").stdout.strip()

    def leftovers(self):
        return sorted(path.name for path in self.prefix.iterdir() if path.name not in ("app", ".update.lock"))

    def test_newest_release_is_installed_after_its_checksum_was_checked(self):
        self.releases.add("99.0.0", "### Bug Fixes\n\n* an older fix")
        self.releases.add("99.1.0", support.NOTES)
        result = self.run_installed("self-update", "--check")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("nijasc-tpm 99.1.0 is available (installed: %s)" % __version__, result.stdout)
        self.assertIn("dashboard: tunnel settings in the browser", result.stdout)
        self.assertIn("an older fix", result.stdout)                         # everything since the installed version
        self.assertEqual(self.version(), "nijasc-tpm %s" % __version__)       # --check changes nothing
        self.assertEqual(self.releases.downloads, 0)

        result = self.run_installed("self-update")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("nijasc-tpm is now at version 99.1.0", result.stdout)
        self.assertIn("Unpacking the downloaded release", result.stdout)
        self.assertEqual(self.version(), "nijasc-tpm 99.1.0")
        self.assertEqual(self.releases.downloads, 1)                          # 99.0.0 was skipped, not installed first
        self.assertEqual(self.leftovers(), [])                                # no archive or work folder is left behind
        self.assertFalse((self.prefix / "app" / "tests").exists())

        result = self.run_installed("self-update")                            # the new version looks for itself
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("nijasc-tpm 99.1.0 is the newest version", result.stdout)
        self.assertEqual(self.releases.downloads, 1)

    def test_tampered_download_is_refused(self):
        self.releases.add("99.1.0", digest="sha256:" + "00" * 32)
        result = self.run_installed("self-update")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match GitHub's checksum", result.stdout)
        self.assertIn("%s is still installed" % __version__, result.stdout)
        self.assertEqual(self.version(), "nijasc-tpm %s" % __version__)
        self.assertEqual(self.leftovers(), [])

    def test_release_without_a_checksum_or_from_elsewhere_is_not_offered(self):
        self.releases.add("99.1.0", digest="")
        self.releases.add("99.2.0", url="http://example.com/nijasc-tpm.tar.gz")
        self.releases.add("99.3.0", asset=False)
        self.releases.add("99.4.0", prerelease=True)
        self.releases.add("99.5.0", draft=True)
        result = self.run_installed("self-update")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("is the newest version", result.stdout)
        self.assertEqual(self.releases.downloads, 0)

    def test_release_that_does_not_start_leaves_the_old_version(self):
        self.releases.add("99.1.0", archive=support.program_archive("99.1.0", broken=True))
        result = self.run_installed("self-update")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("previous install was left untouched", result.stdout)
        self.assertEqual(self.version(), "nijasc-tpm %s" % __version__)
        self.assertEqual(self.leftovers(), [])

    def test_archive_without_an_installer_is_refused(self):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            info = tarfile.TarInfo("top/README.md")
            info.size = 2
            archive.addfile(info, io.BytesIO(b"hi"))
        self.releases.add("99.1.0", archive=buffer.getvalue())
        result = self.run_installed("self-update")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("contains no installer", result.stdout)
        self.assertEqual(self.version(), "nijasc-tpm %s" % __version__)

    def test_github_trouble_is_explained(self):
        self.releases.status = 503
        result = self.run_installed("self-update")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Could not look for a new version", result.stdout)
        self.assertNotIn("Traceback", result.stdout)

    def test_request_from_the_dashboard_gets_its_answer(self):
        home = self.fake_home / "nijasc-tpm"
        paths = support.configure(home)
        selfupdate.make_request(paths)
        self.releases.add("99.1.0", support.NOTES)
        result = self.run_installed("--home", str(home), "self-update")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertFalse(paths.update_request.exists())
        outcome = selfupdate.read_result(paths)
        self.assertEqual((outcome["ok"], outcome["from"], outcome["to"]), (True, __version__, "99.1.0"))
        # and when it goes wrong, the dashboard is told why
        selfupdate.make_request(paths)
        self.releases.add("99.2.0", digest="sha256:" + "00" * 32)
        result = self.run_installed("--home", str(home), "self-update")
        self.assertNotEqual(result.returncode, 0)
        outcome = selfupdate.read_result(paths)
        self.assertEqual((outcome["ok"], outcome["from"], outcome["to"]), (False, "99.1.0", "99.2.0"))
        self.assertIn("checksum", outcome["error"])
        self.assertFalse(paths.update_request.exists())

    def test_running_scheduler_is_restarted_into_the_new_version(self):
        home = self.fake_home / "nijasc-tpm"
        paths = support.configure(home)
        support.install_fake_tpm(home)
        support.write_scenario(home, "try:Notch; in:Notch; chat")
        self.addCleanup(support.stop_scheduler, home)
        self.assertEqual(self.run_installed("--home", str(home), "start").returncode, 0)
        support.wait_blocking(lambda: (control.status(paths) or {}).get("state") == "online", 20, "the bot")
        self.assertEqual(control.status(paths)["version"], __version__)
        self.releases.add("99.1.0", support.NOTES)
        result = self.run_installed("--home", str(home), "self-update")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Restarting the scheduler", result.stdout)
        support.wait_blocking(lambda: (control.status(paths) or {}).get("version") == "99.1.0", 30, "the new scheduler")
        support.wait_blocking(lambda: (control.status(paths) or {}).get("state") == "online", 20, "the bot again")
        updated = control.status(paths)["update"]["updated"]
        self.assertEqual((updated["from"], updated["to"]), (__version__, "99.1.0"))

    def test_a_checkout_is_never_replaced(self):
        self.releases.add("99.1.0", support.NOTES)
        result = support.run_cli(["self-update"], self.env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("git pull", result.stdout)
        self.assertEqual(self.releases.downloads, 0)
        result = support.run_cli(["self-update", "--check"], self.env)        # looking is always allowed
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("99.1.0 is available", result.stdout)
        with support.env(NIJASC_TPM_SELF_MODE=selfupdate.DIRECT, NIJASC_TPM_SELF_API=self.releases.api):  # even when told it may
            releases = selfupdate.fetch(None, force=True)
            with self.assertRaises(selfupdate.UpdateError):
                selfupdate.apply(releases[0], echo=False)
        self.assertEqual(self.releases.downloads, 0)

    def test_installer_takes_the_newest_release_and_checks_it(self):
        self.releases.add("99.1.0", support.NOTES)
        environment = {"NIJASC_TPM_FORCE_DOWNLOAD": "1", "NIJASC_TPM_LATEST_API": self.releases.latest_api}
        result = self.install("--upgrade", env=environment)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("release v99.1.0", result.stdout)
        self.assertEqual(self.version(), "nijasc-tpm 99.1.0")
        self.releases.add("99.2.0", digest="sha256:" + "11" * 32)
        result = self.install("--upgrade", env=environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match the checksum", result.stdout)
        self.assertEqual(self.version(), "nijasc-tpm 99.1.0")
        # GitHub cannot be asked right now (it takes only so many questions an hour): nothing is
        # installed, least of all the unreleased "main" without a word
        self.releases.status = 403
        result = self.install("--upgrade", env=environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("GitHub did not say which release is the newest", result.stdout)
        self.assertNotIn("development version", result.stdout)
        self.assertEqual(self.version(), "nijasc-tpm 99.1.0")


class UpdateScriptTests(InstallBase):
    """update.sh: one command that reinstalls the newest nijasc-tpm, fetches the newest TPM
    and restarts, and leaves the bot folder alone."""

    def setUp(self):
        super().setUp()
        self.github = support.FakeGitHub()
        self.addCleanup(self.github.close)
        self.env["NIJASC_TPM_RELEASE_API"] = self.github.api
        self.env["NIJASC_TPM_INSTALLER"] = str(REPO / "install.sh")      # never fetched from the network in tests
        self.home = self.fake_home / "nijasc-tpm"                        # where a user install keeps the bot

    def update(self, *args, env=None, piped=False):
        environment = dict(self.env)
        environment.update(env or {})
        script = REPO / "update.sh"
        if piped:
            return subprocess.run(["bash", "-s", "--"] + list(args), input=script.read_text(), env=environment,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, timeout=180,
                                  cwd=str(self.root))
        return subprocess.run(["bash", str(script)] + list(args), env=environment, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, timeout=180)

    def bot_folder(self):
        support.configure(self.home)
        (self.home / "SavedData").mkdir()
        (self.home / "SavedData" / "panel-Notch.json").write_text("{}")
        (self.home / ".minecraft").mkdir()
        (self.home / ".minecraft" / "login.json").write_text("the saved Microsoft login")
        return {path.relative_to(self.home).as_posix(): path.read_bytes()
                for path in sorted(self.home.rglob("*")) if path.is_file()}

    def test_nothing_installed_is_said_plainly(self):
        result = self.update()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("nijasc-tpm is not installed for", result.stdout)
        self.assertIn("install.sh | bash", result.stdout)                 # and how to install instead
        self.assertFalse(self.prefix.exists())                            # it did not install a second copy

    def test_everything_is_updated_and_the_bot_folder_is_left_alone(self):
        self.assertEqual(self.install("--no-setup").returncode, 0)
        before = self.bot_folder()
        marker = self.prefix / "app" / "nijasc_tpm" / "left-over-from-a-broken-copy.py"
        marker.write_text("raise SystemExit('broken')\n")
        result = self.update(piped=True)                                  # the way the README says to run it
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Copying the program from %s" % REPO, result.stdout)   # this checkout, nothing from the network
        self.assertNotIn("Downloading nijasc-tpm", result.stdout)
        self.assertIn("Installed now: %s" % __version__, result.stdout)
        self.assertIn("nijasc-tpm: %s -> %s" % (__version__, __version__), result.stdout)
        self.assertIn("Downloaded TPM 1.2.3", result.stdout)
        self.assertIn("TPM: Downloaded TPM 1.2.3", result.stdout)
        self.assertNotIn("Apply it with", result.stdout)
        self.assertIn("were not touched", result.stdout)
        self.assertFalse(marker.exists())                                 # the program was installed afresh
        self.assertTrue((self.home / "TPM-1.2.3-linux").exists())
        self.assertEqual(self.github.downloads, 1)
        after = {name: (self.home / name).read_bytes() for name in before}
        self.assertEqual(after, before)                                   # settings, login and data: byte for byte
        self.assertFalse(list(self.prefix.glob("app.new")) + list(self.prefix.glob("app.old")))
        self.assertEqual(list(Path(self.env.get("TMPDIR", "/tmp")).glob("nijasc-tpm-update.*")) if "TMPDIR" in self.env else [], [])
        # a second run finds nothing newer and says so
        result = self.update()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("TPM: TPM 1.2.3 is the newest version", result.stdout)
        self.assertEqual(self.github.downloads, 1)

    def test_tpm_can_be_left_as_it_is(self):
        self.assertEqual(self.install("--no-setup").returncode, 0)
        self.bot_folder()
        result = self.update("--no-tpm")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Copying the program from %s" % REPO, result.stdout)
        self.assertIn("TPM: left as it is (--no-tpm)", result.stdout)
        self.assertEqual(self.github.api_calls, 0)
        self.assertEqual(list(self.home.glob("TPM-*-linux")), [])

    def test_trouble_with_tpm_does_not_undo_the_program_update(self):
        self.assertEqual(self.install("--no-setup").returncode, 0)
        self.bot_folder()
        self.github.api_status = 503
        result = self.update()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("TPM was not updated", result.stdout)
        self.assertIn("TPM: not updated", result.stdout)
        self.assertIn("nijasc-tpm: %s -> %s" % (__version__, __version__), result.stdout)
        # and without a bot folder at all (installed, never set up) it still finishes
        import shutil
        shutil.rmtree(str(self.home))
        result = self.update()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("TPM: not updated", result.stdout)

    def test_a_download_that_fails_keeps_the_old_version(self):
        self.assertEqual(self.install("--no-setup").returncode, 0)
        before = self.bot_folder()
        bad = self.serve(b"this is not an archive")
        result = self.update(env={"NIJASC_TPM_FORCE_DOWNLOAD": "1", "NIJASC_TPM_TARBALL_URL": bad})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("not a gzip file", result.stdout)                    # what the stand-in served, not GitHub
        self.assertIn("could not be installed", result.stdout)
        self.assertIn("keeps running", result.stdout)
        self.assertEqual(self.github.api_calls, 0)                         # it stopped there: TPM was not touched either
        version = subprocess.run([str(self.launcher), "--version"], env=self.env, stdout=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(version.stdout.strip(), "nijasc-tpm %s" % __version__)
        self.assertEqual({name: (self.home / name).read_bytes() for name in before}, before)

    def test_options(self):
        self.assertEqual(self.install("--no-setup").returncode, 0)
        result = self.update("--wipe-everything")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Unknown option", result.stdout)
        for bad in ("../../etc", "a b", "x;rm"):
            result = self.update("--ref", bad)
            self.assertEqual(result.returncode, 1, bad)
            self.assertIn("Invalid --ref", result.stdout)
        result = self.update("--help")
        self.assertEqual(result.returncode, 0)
        self.assertIn("What it never touches: the bot folder.", result.stdout)
        self.assertIn("--no-tpm", result.stdout)

    def test_piped_it_takes_nothing_from_the_folder_somebody_stands_in(self):
        # Piped into bash the script has no path of its own. Inside a function bash then says
        # the script is called "bash": with a file of that name in the current folder, the
        # folder was taken for the script's, and the install.sh lying there was run.
        self.assertEqual(self.install("--no-setup").returncode, 0)
        self.bot_folder()
        (self.root / "bash").write_text("")
        (self.root / "install.sh").write_text("#!/usr/bin/env bash\necho THE-INSTALLER-THAT-LAY-THERE\n")
        (self.root / "nijasc_tpm").mkdir(exist_ok=True)
        (self.root / "nijasc_tpm" / "__init__.py").write_text("")
        # the installer is fetched instead; a stand-in for curl hands out one that says so
        tools = self.root / "stand-ins"
        tools.mkdir()
        (tools / "curl").write_text('#!/usr/bin/env bash\nwhile [ "$#" -gt 0 ]; do [ "$1" = "-o" ] && out="$2"; shift; done\n'
                                    'printf \'#!/usr/bin/env bash\\necho THE-INSTALLER-FROM-THE-NETWORK\\n\' > "$out"\n')
        (tools / "curl").chmod(0o755)
        environment = {"PATH": "%s:%s" % (tools, self.env.get("PATH", os.environ["PATH"])), "NIJASC_TPM_INSTALLER": ""}
        result = self.update("--no-tpm", env=environment, piped=True)
        self.assertNotIn("THE-INSTALLER-THAT-LAY-THERE", result.stdout)
        self.assertIn("THE-INSTALLER-FROM-THE-NETWORK", result.stdout)
        self.assertEqual(result.returncode, 0, result.stdout)
        # as a file in that folder it is the same script the person chose to run: its neighbour
        # is taken, unless that one is a link or a file everybody may write to
        import shutil
        shutil.copy(str(REPO / "update.sh"), str(self.root / "update.sh"))
        (self.root / "install.sh").chmod(0o666)
        result = subprocess.run(["bash", str(self.root / "update.sh"), "--no-tpm"], env=dict(self.env, **environment), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, timeout=180)
        self.assertNotIn("THE-INSTALLER-THAT-LAY-THERE", result.stdout)
        self.assertIn("THE-INSTALLER-FROM-THE-NETWORK", result.stdout)
        (self.root / "install.sh").chmod(0o644)
        result = subprocess.run(["bash", str(self.root / "update.sh"), "--no-tpm"], env=dict(self.env, **environment), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, timeout=180)
        self.assertIn("THE-INSTALLER-THAT-LAY-THERE", result.stdout)

    def test_script_is_safe_to_pipe(self):
        text = (REPO / "update.sh").read_text()
        self.assertTrue(text.startswith("#!/usr/bin/env bash\n"))
        self.assertIn("set -euo pipefail", text)
        self.assertTrue(text.rstrip().endswith('main "$@"'))               # nothing runs before the whole file arrived
        self.assertIn("--proto '=https'", text)
        self.assertIn('NIJASC_TPM_NO_RESTART=1 bash "$installer" "${install_args[@]}" </dev/null', text)
        self.assertIn("\"$LAUNCHER\" post-update </dev/null", text)
        # it never deletes or writes inside the bot folder itself: only the temporary folder is removed
        self.assertEqual(text.count("rm -rf"), 1)
        self.assertIn("trap 'rm -rf \"$WORK\"' EXIT", text)
        self.assertEqual(subprocess.run(["bash", "-n", str(REPO / "update.sh")]).returncode, 0)
        # what the README tells people to run is this file
        readme = (REPO / "README.md").read_text()
        self.assertIn("curl -fsSL https://raw.githubusercontent.com/nijasc/TPM-Scheduler/main/update.sh | sudo bash", readme)

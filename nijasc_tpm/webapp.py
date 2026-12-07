"""The dashboard's backend: login, sessions and the JSON API.

Security model in short:
* nothing works without logging in (one password, stored only as a PBKDF2 hash);
* sessions are random tokens in an HttpOnly, SameSite=Strict cookie;
* every state-changing request must be same-origin JSON (no cross-site forms);
* repeated wrong passwords lock the login for a while;
* secrets (webhook URLs, Coflnet session, login tokens, the tunnel token) never
  reach the browser;
* the start command, the dashboard's port and address and its password are
  command-line only. The tunnel can be changed here, through its own endpoint
  that only accepts the four known modes, a validated hostname and a token;
* TPM's "backend" (a server that is sent the webhook and may control the bot)
  can be seen here but only be changed in the file on the server: a stolen
  session must not be able to hand the bot and a secret to somebody else;
* an update of nijasc-tpm can be started here, but never chosen: it is always
  the newest official release (see selfupdate.py).
"""

from __future__ import annotations

import asyncio
import base64
import collections
import contextlib
import copy
import hashlib
import hmac
import ipaddress
import json
import logging
import math
import os
import secrets as secrets_mod
import time
import re
import urllib.parse
from pathlib import Path
from typing import Any, AsyncIterator, Deque, Dict, List, Optional, Tuple, Union

from . import REPO_URL, TPM_SOURCE_URL, __version__, flipclock, json5, panel, settings as settings_mod, stats as stats_mod
from . import leaderboard as leaderboard_mod, licenses, liquidate, menus as menus_mod, report, tpmconfig, webauthn, worth as worth_mod
from . import nodes as nodes_mod, tunnel as tunnel_mod
from .fsutil import atomic_write, mask_webhook
from .httpd import LOOPBACK, BadRequest, EventStream, Request, Response
from .instance import DATA_KINDS
from .supervisor import Refused
from .tunnel import load_secrets
from .webhook import validate_webhook_url

_SESSION_ID = re.compile(r"^[A-Za-z0-9-]{8,128}\Z")
log = logging.getLogger("nijasc_tpm")
_HOST = re.compile(r"^[A-Za-z0-9.-]{1,253}(?::[0-9]{1,5})?\Z")


def network_of(address: str) -> str:
    """Who a visitor is for counting wrong passwords. An IPv6 address is counted by its /64:
    one line at home has that many addresses, and each would otherwise be a visitor of its own."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return "%s/64" % ipaddress.IPv6Address(int(ip) >> 64 << 64)
    return str(ip)

PBKDF2_ROUNDS = 600_000
SESSION_LIFETIME = 7 * 86400
COOKIE = "nt_session"
MAX_FAILURES = 8            # wrong passwords from one visitor ...
MAX_FAILURES_TOTAL = 40     # ... and from everybody together
FAILURE_WINDOW = 600.0      # ... within ten minutes
MAX_PASSKEYS = 10
CHALLENGE_LIFETIME = 180.0  # how long a passkey has to answer
MAX_CHALLENGES = 64         # ... and how many of one kind may wait for their answer at once
CHALLENGES_EACH = 4         # ... of them for one visitor
HIDDEN = "•••••• hidden (leave as is to keep it)"
SECRET_KEYS = ("session", "webhook", "sendAllFlips")
# Keys of TPM's config that the dashboard shows and never changes (see the top of this file).
LOCKED_KEYS = ("backend",)
WEB_ROOT = Path(__file__).with_name("web")

_STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    # the public report (see report.py). Its page itself is only served while it is switched on.
    "/public.css": ("public.css", "text/css; charset=utf-8"),
    "/public.js": ("public.js", "text/javascript; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
    # what makes the page installable as an app (see web/sw.js for what is and is not cached)
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
    "/sw.js": ("sw.js", "text/javascript; charset=utf-8"),
    "/icon-192.png": ("icon-192.png", "image/png"),
    "/icon-512.png": ("icon-512.png", "image/png"),
    "/icon-maskable-512.png": ("icon-maskable-512.png", "image/png"),
    "/apple-touch-icon.png": ("apple-touch-icon.png", "image/png"),
}

# The script and the stylesheet are asked for under an address that carries a fingerprint of
# their content: index.html is rewritten to "/app.js?v=<fingerprint>" when it is served.
#
# Why: a proxy in front of the dashboard cannot be trusted with "do not cache". Cloudflare
# (the tunnel) keeps .js and .css files and tells browsers to keep them for four hours,
# whatever this server says. After an update the browser then went on running the old script
# against the new server for hours. An address that changes with the content is the one thing
# every cache respects.
_FINGERPRINTED = ("app.css", "app.js", "public.css", "public.js")
_PAGES = ("index.html", "public.html")      # they name those files, and are rewritten to name them by fingerprint
_NEVER_STORE = [("Cache-Control", "no-store"), ("CDN-Cache-Control", "no-store"),
                ("Cloudflare-CDN-Cache-Control", "no-store")]
_KEEP_FOR_EVER = [("Cache-Control", "public, max-age=31536000, immutable")]

SECURITY_HEADERS: List[Tuple[str, str]] = [
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()"),
    # neither the sign-in page nor the public report belongs in a search engine
    ("X-Robots-Tag", "noindex, nofollow"),
    ("Content-Security-Policy",
     "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: "
     "https://mc-heads.net https://sky.coflnet.com; connect-src 'self'; font-src 'self'; base-uri 'none'; "
     "form-action 'self'; frame-ancestors 'none'; manifest-src 'self'; worker-src 'self'"),
]


# -- passwords ---------------------------------------------------------------


def hash_password(password: str, rounds: int = PBKDF2_ROUNDS) -> str:
    salt = secrets_mod.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, rounds)
    return "pbkdf2_sha256$%d$%s$%s" % (
        rounds, base64.b64encode(salt).decode("ascii"), base64.b64encode(digest).decode("ascii"))


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, rounds_text, salt_text, digest_text = stored.split("$")
        rounds = int(rounds_text)
        if scheme != "pbkdf2_sha256" or not 1000 <= rounds <= 5_000_000:
            return False
        salt = base64.b64decode(salt_text)
        expected = base64.b64decode(digest_text)
    except (ValueError, TypeError):
        return False
    try:
        typed = password.encode("utf-8")
    except UnicodeEncodeError:
        return False                # half a character: no password that was ever set
    digest = hashlib.pbkdf2_hmac("sha256", typed, salt, rounds)
    return hmac.compare_digest(digest, expected)


def generate_password() -> str:
    """A strong password that is still easy to type: four groups of five characters."""
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    groups = ["".join(secrets_mod.choice(alphabet) for _ in range(5)) for _ in range(4)]
    return "-".join(groups)


def check_new_password(password: str) -> str:
    if len(password) < 10:
        raise ValueError("Use at least 10 characters.")
    if len(password) > 200:
        raise ValueError("That is too long (200 characters at most).")
    if password.lower() in ("password12", "1234567890", "0123456789", "qwertyuiop"):
        raise ValueError("That password is too easy to guess.")
    return password


# -- hiding secrets ----------------------------------------------------------


def mask_config(config: Dict[str, Any]) -> Dict[str, Any]:
    """A copy of TPM's config that is safe to show in a browser."""
    shown = copy.deepcopy(config)
    for key in SECRET_KEYS:
        value = shown.get(key)
        if isinstance(value, str) and value:
            shown[key] = HIDDEN
        elif isinstance(value, list):
            shown[key] = [HIDDEN if isinstance(item, str) and item else item for item in value]
    igns = shown.get("igns")
    if isinstance(igns, list):
        shown["igns"] = [HIDDEN if isinstance(item, str) and len(item) > 16 else item for item in igns]
    return shown


def unmask_config(edited: Dict[str, Any], original: Dict[str, Any]) -> Dict[str, Any]:
    """Put the real secrets back where the placeholder was left untouched."""
    result = copy.deepcopy(edited)
    for key in SECRET_KEYS + ("igns",):
        value = result.get(key)
        old = original.get(key)
        if value == HIDDEN:
            result[key] = old if isinstance(old, str) else ""
        elif isinstance(value, list):
            restored = []
            for index, item in enumerate(value):
                if item == HIDDEN:
                    if isinstance(old, list) and index < len(old) and isinstance(old[index], str):
                        restored.append(old[index])
                else:
                    restored.append(item)
            result[key] = restored
    return result


def _plain_name(value: Any, limit: int = 40) -> str:
    """A name somebody typed, as it is kept and shown: one line of ordinary characters."""
    if not isinstance(value, str):
        return ""
    return " ".join("".join(ch for ch in value if ch.isprintable()).split())[:limit].strip()


class WebApp:
    def __init__(self, supervisor: Any):
        self.sup = supervisor
        self.paths = supervisor.paths
        # Kept on disk too (only hashes of the random tokens), so that a restart of
        # the scheduler - an update, for one - does not sign everybody out.
        self._sessions: Dict[str, Tuple[float, str]] = self._load_sessions()
        self._failures: Deque[Tuple[float, str]] = collections.deque(maxlen=400)
        self._failures_tag: Optional[str] = None       # the password the wrong ones were counted against
        self._verify_lock = asyncio.Lock()
        self._static_cache: Dict[str, Tuple[float, bytes]] = {}
        self._fingerprint: Optional[Tuple[Any, str]] = None
        self._streams = 0
        self._last_lookup = 0.0
        self._ids: Dict[str, str] = {}      # Minecraft name -> id, of the accounts here, as Mojang said
        self._reports: Dict[str, Tuple[float, Dict[str, Any]]] = {}     # the public report per period, and when it was made
        # What a passkey is asked to sign: the challenge -> (until when it is good, what for, the page's address, who asked)
        self._challenges: Dict[str, Tuple[float, str, str, str]] = {}

    # -- helpers --------------------------------------------------------

    def _password_hash(self) -> str:
        value = load_secrets(self.paths).get("password")
        return value if isinstance(value, str) else ""

    def _load_sessions(self) -> Dict[str, Tuple[float, str]]:
        try:
            data = json.loads(self.paths.web_sessions.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        found: Dict[str, Tuple[float, str]] = {}
        if isinstance(data, dict):
            now = time.time()
            for key, entry in list(data.items())[:200]:
                if (isinstance(key, str) and re.fullmatch(r"[0-9a-f]{64}", key) and isinstance(entry, list)
                        and len(entry) == 2 and isinstance(entry[0], (int, float))
                        and not isinstance(entry[0], bool) and isinstance(entry[1], str)
                        and now < entry[0] <= now + SESSION_LIFETIME):
                    found[key] = (float(entry[0]), entry[1])
        return found

    def _save_sessions(self) -> None:
        data = {key: [expires, tag] for key, (expires, tag) in self._sessions.items()}
        with contextlib.suppress(OSError):
            atomic_write(self.paths.web_sessions, json.dumps(data), 0o600)

    @staticmethod
    def _tag(stored: str) -> str:
        return hashlib.sha256(stored.encode("utf-8")).hexdigest()[:16]

    def _authenticated(self, request: Request) -> bool:
        token = request.cookie(COOKIE)
        if not token or len(token) > 200:
            return False
        key = hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()
        entry = self._sessions.get(key)
        if entry is None:
            return False
        expires, tag = entry
        stored = self._password_hash()
        if time.time() > expires or not stored or tag != self._tag(stored):
            self._sessions.pop(key, None)
            return False
        return True

    def _behind_tunnel(self, request: Request) -> bool:
        """True for a request that cloudflared handed on: it comes from this machine while a
        tunnel is switched on. Only then is what Cloudflare's headers say believed; without a
        tunnel anybody on this machine (or a page that talks to it) could write them."""
        return request.peer in LOOPBACK and self.sup.settings["tunnel"] != "off"

    def _visitor(self, request: Request) -> str:
        """Who is knocking. Behind the tunnel every connection comes from this
        machine, and Cloudflare (which overwrites this header) names the visitor."""
        address = request.peer or "?"
        if self._behind_tunnel(request):
            forwarded = request.headers.get("cf-connecting-ip", "").strip()
            if forwarded and len(forwarded) <= 45:
                address = forwarded
        return network_of(address)

    def _locked_for(self, visitor: str) -> float:
        now = time.monotonic()
        while self._failures and now - self._failures[0][0] > FAILURE_WINDOW:
            self._failures.popleft()
        mine = [stamp for stamp, who in self._failures if who == visitor]
        if len(mine) >= MAX_FAILURES:
            return max(1.0, FAILURE_WINDOW - (now - mine[0]))
        if len(self._failures) >= MAX_FAILURES_TOTAL:
            return max(1.0, FAILURE_WINDOW - (now - self._failures[0][0]))
        return 0.0

    @staticmethod
    def _same_origin_json(request: Request) -> bool:
        site = request.headers.get("sec-fetch-site")
        if site and site != "same-origin":
            return False
        origin = request.headers.get("origin")
        if origin:
            host = request.headers.get("host", "").lower()
            try:
                sender = urllib.parse.urlsplit(origin).netloc.lower()
            except ValueError:          # "http://[": not an address at all
                return False
            if sender != host or not host:
                return False
        kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
        return kind == "application/json"

    @staticmethod
    def _body(request: Request) -> Dict[str, Any]:
        try:
            return request.json()
        except (ValueError, UnicodeDecodeError, RecursionError):      # the last: a body of nothing but "[[[[..."
            raise BadRequest(400, "The request was not valid JSON.") from None

    def _read_static(self, name: str) -> Optional[Tuple[float, bytes]]:
        """A file of the page with the time it was last changed, read again only when it changed."""
        path = WEB_ROOT / name
        try:
            mtime = path.stat().st_mtime
            cached = self._static_cache.get(str(path))
            if cached is None or cached[0] != mtime:
                cached = (mtime, path.read_bytes())
                self._static_cache[str(path)] = cached
        except OSError:
            return None
        return cached

    def assets_fingerprint(self) -> str:
        """Changes whenever the page's script or stylesheet does."""
        files = [self._read_static(name) for name in _FINGERPRINTED]
        key = tuple((str(WEB_ROOT), name, found[0] if found else None) for name, found in zip(_FINGERPRINTED, files))
        if self._fingerprint is None or self._fingerprint[0] != key:
            digest = hashlib.sha256()
            for found in files:
                digest.update(found[1] if found else b"")
            self._fingerprint = (key, digest.hexdigest()[:16])
        return self._fingerprint[1]

    def _static(self, name: str, content_type: str, version: str = "") -> Response:
        found = self._read_static(name)
        if found is None:
            return Response(404, "not found")
        data = found[1]
        if name in _PAGES:
            # Never kept anywhere, and it names the script and the stylesheet by their fingerprint.
            mark = self.assets_fingerprint()
            text = data.decode("utf-8")
            for asset in _FINGERPRINTED:
                text = text.replace('"/%s"' % asset, '"/%s?v=%s"' % (asset, mark))
            return Response(200, text.encode("utf-8"), content_type, list(_NEVER_STORE))
        if name in _FINGERPRINTED:
            # Under its own fingerprint a file can be kept for good: when it changes, so does
            # its address. Asked for any other way, it must not be kept at all.
            fresh = bool(version) and version.isascii() and hmac.compare_digest(version, self.assets_fingerprint())
            return Response(200, data, content_type, list(_KEEP_FOR_EVER if fresh else _NEVER_STORE))
        if name == "sw.js":
            return Response(200, data, content_type, list(_NEVER_STORE))
        return Response(200, data, content_type, [("Cache-Control", "no-cache")])

    # -- which account ----------------------------------------------------

    def _pick(self, wanted: Any, lenient: bool = False) -> Any:
        """The account (Instance) a request is about, named by its id. A request that names
        none means the first one. ``lenient``: so does one that names an account which is
        gone, where answering with another is better than not answering (the page's state)."""
        if wanted is None or wanted == "":
            return self.sup.primary
        instance = self.sup.instances.get(wanted) if isinstance(wanted, str) else None
        if instance is None or instance._stop:
            if lenient:
                return self.sup.primary
            raise BadRequest(404, "That account is not there any more.")
        return instance

    # -- routing --------------------------------------------------------

    async def handle(self, request: Request) -> Union[Response, EventStream]:
        path = request.path
        no_store = [("Cache-Control", "no-store")]
        # Somebody typed the tunnel's address with "http://": Cloudflare hands that on as it
        # is. Nothing is served that way, least of all the sign-in: on to https.
        if self._behind_tunnel(request) and request.headers.get("x-forwarded-proto", "").strip().lower() == "http":
            host = request.headers.get("host", "")
            if request.method in ("GET", "HEAD") and _HOST.match(host):
                target = "https://%s%s" % (host, urllib.parse.quote(path, safe="/~-._"))
                if request.query:
                    target += "?" + urllib.parse.urlencode(request.query)
                return Response(301, "", headers=[("Location", target)] + no_store)
            return Response.json({"error": "Use https for this address."}, 403, no_store)
        if request.method in ("GET", "HEAD") and path in _STATIC:
            return self._static(*_STATIC[path], version=str(request.query.get("v", ""))[:64])
        # The public report: the one page and the one answer that need no login, and only
        # while the owner has switched them on. What the answer holds is decided in report.py.
        if request.method in ("GET", "HEAD") and path in ("/public", "/public/", "/api/public"):
            if not self.sup.settings["public_report"]:
                if path == "/api/public":
                    return Response.json({"error": "There is no public report here."}, 404, no_store)
                return Response(404, "There is no public report here.", headers=list(_NEVER_STORE))
            if path == "/api/public":
                return Response.json(self._public_report(str(request.query.get("span", ""))), headers=list(_NEVER_STORE))
            return self._static("public.html", "text/html; charset=utf-8")
        if not path.startswith("/api/"):
            return Response(404, "not found")
        # Other servers of this owner (nodes.py): they sign in with a secret of their own,
        # never with a cookie, and are never a browser.
        if path.startswith("/api/node/"):
            return await self._node_request(request)

        if request.method == "POST" and not self._same_origin_json(request):
            return Response.json({"error": "Cross-site requests are not allowed."}, 403, no_store)

        if path == "/api/session" and request.method == "GET":
            authenticated = self._authenticated(request)
            return Response.json({
                "authenticated": authenticated,
                "password_set": bool(self._password_hash()),
                # a passkey may sign in here: the sign-in form then offers that too
                "passkey": bool(self._password_hash() and self._passkeys()),
                "version": __version__ if authenticated else "",
            }, headers=no_store)
        if path == "/api/login" and request.method == "POST":
            return await self._login(request)
        if path == "/api/passkey/login" and request.method == "POST":
            return await self._passkey_login(request)
        if path == "/api/passkey/options" and request.method == "POST":
            return await self._passkey_options(request)
        if path == "/api/logout" and request.method == "POST":
            token = request.cookie(COOKIE)
            # written down only when somebody really was signed out: anybody can ask for this
            if token and self._sessions.pop(hashlib.sha256(token.encode("utf-8", "replace")).hexdigest(), None) is not None:
                self._save_sessions()
            return Response.json({"ok": True}, headers=no_store + [
                ("Set-Cookie", "%s=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0" % COOKIE)])

        if not self._authenticated(request):
            return Response.json({"error": "Please log in."}, 401, no_store)

        if request.method == "GET":
            # Which account it is about ("instance": its id). Without one: the first.
            wanted = request.query.get("instance")
            if path == "/api/state":
                return Response.json(self.state(wanted), headers=no_store)
            if path == "/api/stream":
                if self._streams >= 24:
                    return Response.json({"error": "Too many open dashboards."}, 503, no_store)
                # checked again as long as it runs: a stream must not outlive its session
                return EventStream(self._events(self._pick(wanted, lenient=True), lambda: self._authenticated(request)))
            if path == "/api/settings":
                return Response.json(self._settings_view(), headers=no_store)
            if path == "/api/tpm-config":
                return Response.json(self._tpm_config_view(self._pick(wanted)), headers=no_store)
            if path == "/api/account":
                return Response.json(self._account_view(self._pick(wanted)), headers=no_store)
            if path == "/api/check-name":
                return Response.json(await self._check_name(request), headers=no_store)
            if path == "/api/tunnel":
                return Response.json(self._tunnel_view(), headers=no_store)
            if path == "/api/update":
                # Somebody wants to read the notes: get them now if they are not there yet
                # (right after a start, or with the regular check switched off).
                if self.sup._update_info is None:
                    await self.sup.check_self_update()
                return Response.json(self.sup.update_details(), headers=no_store)
            if path == "/api/network":
                return Response.json(self._pick(wanted).network_view(), headers=no_store)
            if path == "/api/items":
                return Response.json(self._items_view(wanted), headers=no_store)
            if path == "/api/worth":
                return Response.json(self._worth_view(wanted), headers=no_store)
            if path == "/api/flipping":
                return Response.json(self._flipping_view(wanted, str(request.query.get("span", ""))), headers=no_store)
            if path == "/api/leaderboard":
                return Response.json(self._leaderboard_view(wanted, str(request.query.get("span", ""))), headers=no_store)
            if path == "/api/liquidation":
                return Response.json(self.sup.liquidation_view(), headers=no_store)
            if path == "/api/screens":
                return Response.json(self._screens_view(self._pick(wanted)), headers=no_store)
            if path == "/api/passkeys":
                return Response.json(self._passkeys_view(), headers=no_store)
            if path == "/api/nodes":
                return Response.json(self.sup.hub.view(), headers=no_store)
            if path == "/api/nodes/console":
                try:
                    lines = self.sup.hub.console(str(request.query.get("node", "")), str(request.query.get("instance", "")))
                except nodes_mod.Refused as exc:
                    raise BadRequest(exc.status, str(exc)) from None
                return Response.json({"lines": lines}, headers=no_store)
            if path == "/api/menus":
                return Response.json(self._pick(wanted).menus_view(), headers=no_store)
            if path == "/api/menus.zip":
                # every recorded menu as one archive, with other players' names taken out
                # made off to the side: reading and packing up to 150 files takes seconds, and
                # nobody else's request waits for that
                archive = await asyncio.get_running_loop().run_in_executor(
                    None, menus_mod.bundle, menus_mod.folder_of(self._pick(wanted).paths.saved_data))
                if archive is None:
                    return Response.json({"error": "No menu was recorded yet."}, 404, no_store)
                return Response(200, archive, "application/zip",
                                no_store + [("Content-Disposition", 'attachment; filename="tpm-menus.zip"')])
            if path == "/api/screen":
                shot = self._pick(wanted).shots.get(request.query.get("id"))
                if shot is None:
                    return Response.json({"error": "That picture is not there any more."}, 404, no_store)
                return Response.json(shot, headers=no_store)
        elif request.method == "POST":
            body = self._body(request)
            if path == "/api/accounts":
                return Response.json(await self._change_accounts(body), headers=no_store)
            if path == "/api/nodes":
                return Response.json(self._nodes(body), headers=no_store)
            if path in ("/api/passkey/add", "/api/passkey/remove"):
                return self._passkey_change(request, body, path.rsplit("/", 1)[1])
            if path == "/api/screens":
                return Response.json(await self._screens(body), headers=no_store)
            if path == "/api/menus":
                instance = self._pick(body.get("instance"))
                if body.get("action") != "record" or not isinstance(body.get("on"), bool):
                    raise BadRequest(400, "Unknown action.")
                try:
                    instance.menus_record(body["on"])
                except Refused as exc:
                    raise BadRequest(409, str(exc)) from None
                return Response.json(dict(instance.menus_view(), ok=True), headers=no_store)
            if path == "/api/reset":
                return await self._reset(request, body)
            if path == "/api/liquidation":
                return Response.json(self._liquidation(body), headers=no_store)
            if path == "/api/tunnel":
                return Response.json(await self._save_tunnel(body), headers=no_store)
            if path == "/api/update":
                return Response.json(await self._update(body), headers=no_store)
            if path == "/api/cofl":
                return Response.json(await self._cofl(body), headers=no_store)
            if path == "/api/items":
                return Response.json(self._items(body), headers=no_store)
            if path == "/api/action":
                return Response.json(self._action(body), headers=no_store)
            if path == "/api/send":
                return Response.json(self._send(body), headers=no_store)
            if path == "/api/settings":
                return Response.json(self._save_settings(body), headers=no_store)
            if path == "/api/tpm-config":
                return Response.json(self._save_tpm_config(body), headers=no_store)
            if path == "/api/account":
                return Response.json(self._save_account(body), headers=no_store)
        return Response.json({"error": "Not found."}, 404, no_store)

    # -- login ----------------------------------------------------------

    def _sign_in_closed(self, visitor: str) -> Optional[Response]:
        """Why nobody can sign in right now: too many wrong tries, or no password yet. None if
        the sign-in is open. (Called with the lock held: see _wrong_password.)"""
        no_store = [("Cache-Control", "no-store")]
        # The password was set anew on the server (nijasc-tpm web password): only the owner
        # can do that, so what was counted against the old one is forgotten. That is the
        # way out when somebody else's guessing has locked the sign-in.
        tag = self._tag(self._password_hash())
        if tag != self._failures_tag:
            self._failures.clear()
            self._failures_tag = tag
        locked = self._locked_for(visitor)
        if locked:
            minutes = int(math.ceil(locked / 60))
            return Response.json(
                {"error": "Too many wrong passwords. Try again in %d minute%s."
                          % (minutes, "" if minutes == 1 else "s")},
                429, no_store + [("Retry-After", str(int(locked)))])
        if not self._password_hash():
            return Response.json(
                {"error": "No password is set yet. On the server run: nijasc-tpm web password"},
                403, no_store)
        return None

    async def _wrong_password(self, request: Request, password: str, wrong: int = 401) -> Optional[Response]:
        """Check the dashboard password. None if it is right, otherwise the answer that says what
        is wrong. Wrong ones are counted per visitor, and too many of them lock that visitor out
        for a while: the same count for the login and for anything else that asks for it."""
        return (await self._checked_password(request, password, wrong))[0]

    async def _checked_password(self, request: Request, password: str, wrong: int = 401) -> Tuple[Optional[Response], str]:
        """_wrong_password, and the stored password the typed one was checked against. A session
        is tied to that one: checking takes a third of a second, and a password that is changed
        in that time must not let in whoever knew the old one."""
        no_store = [("Cache-Control", "no-store")]
        visitor = self._visitor(request)
        async with self._verify_lock:
            closed = self._sign_in_closed(visitor)
            if closed is not None:
                return closed, ""
            stored = self._password_hash()
            loop = asyncio.get_running_loop()
            valid = await loop.run_in_executor(None, verify_password, password, stored)
            if not valid:
                self._failures.append((time.monotonic(), visitor))
                await asyncio.sleep(0.4)
                return Response.json({"error": "Wrong password."}, wrong, no_store), ""
        self._failures = collections.deque(
            (item for item in self._failures if item[1] != visitor), maxlen=400)
        return None, stored

    async def _login(self, request: Request) -> Response:
        no_store = [("Cache-Control", "no-store")]
        body = self._body(request)
        password = body.get("password")
        if not isinstance(password, str) or not password or len(password) > 200:
            return Response.json({"error": "Type the dashboard password."}, 400, no_store)
        refused, stored = await self._checked_password(request, password)
        if refused is not None:
            return refused
        return self._signed_in(request, stored)

    def _signed_in(self, request: Request, stored: str) -> Response:
        """Somebody showed that they are the owner: a session, and its cookie. ``stored`` is the
        password as it was kept when they showed it. The session is tied to that one, not to
        the one that is kept now: if the password was changed meanwhile, the session is one of
        the old password and ends with it."""
        no_store = [("Cache-Control", "no-store")]
        now = time.time()
        for key in [key for key, (expires, _tag) in self._sessions.items() if expires < now]:
            del self._sessions[key]
        if len(self._sessions) > 200:
            self._sessions.clear()
        token = secrets_mod.token_urlsafe(32)
        self._sessions[hashlib.sha256(token.encode("utf-8")).hexdigest()] = (
            now + SESSION_LIFETIME, self._tag(stored))
        self._save_sessions()
        secure = "; Secure" if request.headers.get("x-forwarded-proto", "").lower() == "https" else ""
        cookie = "%s=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=%d%s" % (
            COOKIE, token, SESSION_LIFETIME, secure)
        return Response.json({"ok": True}, headers=no_store + [("Set-Cookie", cookie)])

    # -- passkeys (webauthn.py) -------------------------------------------
    #
    # A passkey signs in like the password does, and is added by somebody who is signed in
    # and types the password once more: a session that fell into other hands cannot leave a
    # key of its own behind. A passkey works at the address it was made at and nowhere else.
    # Setting a new password on the server removes them all (webcli.set_password).

    def _passkeys(self) -> List[Dict[str, Any]]:
        """The passkeys that may sign in, as they are kept. What is no passkey is left out."""
        kept = load_secrets(self.paths).get("passkeys")
        found = []
        for entry in kept if isinstance(kept, list) else []:
            if (isinstance(entry, dict) and isinstance(entry.get("id"), str) and 1 <= len(entry["id"]) <= 1400
                    and isinstance(entry.get("origin"), str) and webauthn.rp_of(entry["origin"]) is not None
                    and webauthn.rp_of(entry["origin"]) == entry.get("rp") and webauthn.good_key(entry.get("key"))):
                found.append(entry)
        return found[:MAX_PASSKEYS]

    def _passkeys_view(self) -> Dict[str, Any]:
        def stamp(value: Any) -> Optional[int]:
            return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else None

        return {"limit": MAX_PASSKEYS, "passkeys": [
            {"id": entry["id"], "name": _plain_name(entry.get("name")) or "Passkey", "origin": entry["origin"],
             "added": stamp(entry.get("added")), "used": stamp(entry.get("used"))} for entry in self._passkeys()]}

    @staticmethod
    def _page(request: Request) -> str:
        """The address of the page a request was sent from, as the browser states it, if
        passkeys can be had there at all ("" otherwise)."""
        origin = request.headers.get("origin", "")
        return origin if webauthn.rp_of(origin) is not None else ""

    def _challenge(self, kind: str, origin: str, visitor: str) -> str:
        """Something new for a passkey to sign: good once, for a few minutes, for this page.

        Anybody may ask for one to sign in with. So one visitor has a few at a time (a new one
        takes the place of that visitor's oldest, never of somebody else's), and the ones for
        adding a passkey, which need the password, are not counted with those at all: asking in
        a loop does not push out the challenge the owner is about to answer."""
        now = time.monotonic()
        for key in [key for key, entry in self._challenges.items() if entry[0] < now]:
            del self._challenges[key]
        mine = [key for key, entry in self._challenges.items() if entry[1] == kind and entry[3] == visitor]
        for key in mine[: max(0, len(mine) - (CHALLENGES_EACH - 1))]:
            del self._challenges[key]
        same = [key for key, entry in self._challenges.items() if entry[1] == kind]
        for key in same[: max(0, len(same) - (MAX_CHALLENGES - 1))]:
            del self._challenges[key]                                   # the oldest of that kind gives way
        challenge = webauthn.b64e(secrets_mod.token_bytes(32))
        self._challenges[challenge] = (now + CHALLENGE_LIFETIME, kind, origin, visitor)
        return challenge

    def _answered(self, client: bytes, kind: str, origin: str) -> bytes:
        """The challenge a browser says it answered, if it is one that waits: handed out for
        this, to this page, not long ago, and not answered before."""
        claimed = webauthn.challenge_of(client)
        entry = self._challenges.pop(claimed, None) if claimed else None
        if entry is None or entry[0] < time.monotonic() or entry[1] != kind or entry[2] != origin:
            raise webauthn.Refused("That took too long. Try again.")
        return webauthn.b64d(claimed, 128)

    async def _passkey_options(self, request: Request) -> Response:
        """What the browser hands to the device: to sign in (anybody may ask), or to make a
        new passkey (only who is signed in and knows the password)."""
        no_store = [("Cache-Control", "no-store")]
        body = self._body(request)
        origin = self._page(request)
        if not origin:
            return Response.json({"error": "Passkeys need https (or http://localhost) and an address that is a name."}, 400, no_store)
        rp_id = webauthn.rp_of(origin)
        here = [entry for entry in self._passkeys() if entry["origin"] == origin]
        if body.get("for") == "login":
            if not self._password_hash() or not here:
                return Response.json({"error": "No passkey was added for this address. Sign in with the password."}, 404, no_store)
            return Response.json({"publicKey": {
                "challenge": self._challenge("login", origin, self._visitor(request)), "rpId": rp_id, "timeout": int(CHALLENGE_LIFETIME * 1000),
                "userVerification": "required",
                "allowCredentials": [{"type": "public-key", "id": entry["id"]} for entry in here]}}, headers=no_store)
        if body.get("for") != "add":
            return Response.json({"error": "Unknown request."}, 400, no_store)
        if not self._authenticated(request):
            return Response.json({"error": "Please log in."}, 401, no_store)
        password = body.get("password")
        if not isinstance(password, str) or not password or len(password) > 200:
            return Response.json({"error": "Type the dashboard password."}, 400, no_store)
        refused = await self._wrong_password(request, password, wrong=403)
        if refused is not None:
            return refused
        if len(self._passkeys()) >= MAX_PASSKEYS:
            return Response.json({"error": "There are %d passkeys already. Remove one first." % MAX_PASSKEYS}, 409, no_store)
        user = load_secrets(self.paths).get("passkey_user")
        if not isinstance(user, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", user):
            user = webauthn.b64e(secrets_mod.token_bytes(16))
            tunnel_mod.update_secrets(self.paths, passkey_user=user)
        return Response.json({"publicKey": {
            "challenge": self._challenge("add", origin, self._visitor(request)), "timeout": int(CHALLENGE_LIFETIME * 1000),
            "rp": {"id": rp_id, "name": "nijasc-tpm"},
            "user": {"id": user, "name": "dashboard", "displayName": "nijasc-tpm dashboard"},
            "pubKeyCredParams": [{"type": "public-key", "alg": algorithm} for algorithm in webauthn.ALGORITHMS],
            "authenticatorSelection": {"residentKey": "preferred", "userVerification": "required"},
            "attestation": "none",
            "excludeCredentials": [{"type": "public-key", "id": entry["id"]} for entry in here]}}, headers=no_store)

    def _passkey_change(self, request: Request, body: Dict[str, Any], what: str) -> Response:
        """Keep the passkey the browser just made, or remove one. For who is signed in."""
        no_store = [("Cache-Control", "no-store")]
        kept = self._passkeys()
        if what == "remove":
            def without(data: Dict[str, Any]) -> bool:
                now = data.get("passkeys") if isinstance(data.get("passkeys"), list) else []
                left = [entry for entry in now if not (isinstance(entry, dict) and entry.get("id") == body.get("id"))]
                if len(left) == len(now):
                    return False
                data["passkeys"] = left
                if not left:
                    del data["passkeys"]
                return True

            if not isinstance(body.get("id"), str) or not tunnel_mod.change_secrets(self.paths, without):
                return Response.json({"error": "That passkey is not there any more."}, 404, no_store)
            log.warning("dashboard: a passkey was removed")
            return Response.json(dict(self._passkeys_view(), ok=True), headers=no_store)
        origin = self._page(request)
        try:
            if not origin:
                raise webauthn.Refused("Passkeys need https (or http://localhost) and an address that is a name.")
            client = webauthn.b64d(body.get("client"))
            made = webauthn.registration(client, webauthn.b64d(body.get("attestation")), self._answered(client, "add", origin), origin)
        except webauthn.Refused as exc:
            return Response.json({"error": str(exc)}, 400, no_store)
        if any(entry["id"] == made["id"] for entry in kept):
            return Response.json({"error": "That passkey is here already."}, 409, no_store)
        if len(kept) >= MAX_PASSKEYS:
            return Response.json({"error": "There are %d passkeys already. Remove one first." % MAX_PASSKEYS}, 409, no_store)
        made.update(origin=origin, name=_plain_name(body.get("name")) or "Passkey %d" % (len(kept) + 1), added=int(time.time()), used=None)
        stored = self._password_hash()

        def add(data: Dict[str, Any]) -> bool:
            # with what the file holds at this moment: a password that was set anew meanwhile took
            # the passkeys with it, and this one was made under the old one
            now = data.get("passkeys") if isinstance(data.get("passkeys"), list) else []
            if data.get("password") != stored or len(now) >= MAX_PASSKEYS or any(isinstance(entry, dict) and entry.get("id") == made["id"] for entry in now):
                return False
            data["passkeys"] = now + [made]
            return True

        if not tunnel_mod.change_secrets(self.paths, add):
            return Response.json({"error": "The passkey could not be kept: the password or the passkeys changed meanwhile. Try again."}, 409, no_store)
        log.warning("dashboard: a passkey was added for %s", origin)
        return Response.json(dict(self._passkeys_view(), ok=True), headers=no_store)

    async def _passkey_login(self, request: Request) -> Response:
        """Sign in with a passkey. A try that fails counts like a wrong password does."""
        no_store = [("Cache-Control", "no-store")]
        body = self._body(request)
        visitor = self._visitor(request)
        origin = self._page(request)
        async with self._verify_lock:
            closed = self._sign_in_closed(visitor)
            if closed is not None:
                return closed
            stored = self._password_hash()
            kept = self._passkeys()
            try:
                if not origin:
                    raise webauthn.Refused("Passkeys need https (or http://localhost) and an address that is a name.")
                client = webauthn.b64d(body.get("client"))
            except webauthn.Refused as exc:
                return Response.json({"error": str(exc)}, 400, no_store)
            try:
                challenge = self._answered(client, "login", origin)
            except webauthn.Refused as exc:
                # An answer to nothing that waits: it took too long, or somebody pushed the
                # challenge out. Not a wrong try: nothing was tried against a passkey, and the
                # owner is not locked out for somebody else's doing.
                return Response.json({"error": str(exc)}, 400, no_store)
            try:
                found = next((entry for entry in kept if entry["id"] == body.get("id") and entry["origin"] == origin), None)
                if found is None:
                    raise webauthn.Refused("That passkey is not known here.")
                count = webauthn.assertion(found, client, webauthn.b64d(body.get("device")), webauthn.b64d(body.get("signature"), 1024),
                                           challenge, origin)
            except webauthn.Refused as exc:
                self._failures.append((time.monotonic(), visitor))
                await asyncio.sleep(0.4)
                return Response.json({"error": str(exc)}, 401, no_store)

            def used(data: Dict[str, Any]) -> bool:
                # In the file as it is now, and only this one passkey. Written back whole as it
                # was read before the check, the list would put back passkeys that a new
                # password (nijasc-tpm web password) removed while the signature was checked.
                if data.get("password") != stored:
                    return False
                for entry in data.get("passkeys") if isinstance(data.get("passkeys"), list) else []:
                    if isinstance(entry, dict) and entry.get("id") == found["id"] and entry.get("origin") == origin:
                        entry.update(count=count, used=int(time.time()))
                        return True
                return False

            if not tunnel_mod.change_secrets(self.paths, used):
                return Response.json({"error": "That passkey was removed, or the password was changed. Sign in with the password."}, 401, no_store)
        self._failures = collections.deque((item for item in self._failures if item[1] != visitor), maxlen=400)
        return self._signed_in(request, stored)

    # -- reading --------------------------------------------------------

    def state(self, wanted: Any = None) -> Dict[str, Any]:
        """What the page shows all the time. "status" and "stats" are those of one account
        ("instance" says which); "instances" has every account in short, and "totals" the
        sums over all of them once there are several."""
        sup = self.sup
        chosen = self._pick(wanted, lenient=True)
        status = sup.status(chosen)
        status.pop("home", None)
        status.pop("instances", None)
        names = [name for name in status.get("accounts", []) if tpmconfig.IGN_RE.match(name)]
        listed = self._instances()
        return {
            "status": status,
            "stats": chosen.flips.snapshot(),
            "instance": chosen.id,
            "instances": listed,
            "totals": self._totals() if len(listed) > 1 else None,
            "tunnel": sup.tunnel_status(),
            "links": self._links(names),
            "host": sup.host,
            "version": __version__,
            # which script and stylesheet this server hands out: a page that runs another one reloads
            "assets": self.assets_fingerprint(),
            "time": time.time(),
            # Selling out, if it is going on: "running", or "done" (the accounts stay on hold).
            "liquidation": {"state": sup.liquidation.state, "reason": sup.liquidation.reason},
            # True until an account is configured: the page then shows the set-up form.
            "setup_needed": len(listed) == 1 and not chosen.expected and not sup.settings["command"],
            "download": sup.download_percent,
        }

    def _instances(self) -> List[Dict[str, Any]]:
        """Every account in short: who it is, what it is doing, what it has and what it earned."""
        today = time.strftime("%Y-%m-%d")
        listed = []
        for instance in self.sup.instances.values():
            status = instance.status()
            money = status["money"]
            profit = instance.flips.profit_view()
            cofl = status["cofl"]
            flipped = self._flipping([instance], "today")
            faces = [name for name in instance.names if tpmconfig.IGN_RE.match(name)]
            listed.append({
                "id": instance.id,
                "label": instance.label,
                "head": faces[0] if faces else "",          # whose skin stands for the account
                "state": status["state"],
                "detail": status["detail"],
                "running": status["tpm_pid"] is not None,
                "online_since": status["online_since"],
                "next_restart_at": status["next_restart_at"],
                "resume_at": status["resume_at"],
                "paused": status["paused"],
                "paused_until": status["paused_until"],
                "halted_reason": status["halted_reason"],
                "outdated": status["outdated"],
                "login": status["login"],
                "problems": status["problems"],
                "tpm_version": status["tpm_version"],
                "counts": status["stats"],
                "money": {key: money[key] for key in ("purse", "total", "listed", "sold", "expired", "listed_count")}
                if money else None,
                "today": dict(instance.flips.days.get(today) or {"bought": 0, "spent": 0, "sold": 0, "earned": 0}),
                "profit": {key: profit[key] for key in ("today", "week", "month")},
                "cofl": {"connected": cofl["connected"], "linked": cofl["linked"], "tier": cofl["tier"],
                         "logins": cofl["logins"]},
                # today: how long it flipped, and what it is worth more than at midnight
                "flip": {key: flipped[key] for key in ("flipping", "seconds", "measured", "profit", "per_hour")},
                # on hold the bot buys nothing (a liquidation, see liquidate.py)
                "hold": any(account["hold"] for account in instance._panel_overview()["accounts"]),
                # "Sell regularly": everything in its inventory that can be sold is listed every round (upkeep.py)
                "regular_sell": instance.regular_sell,
                # steps of the upkeep that failed again and again, with what the bot said: the
                # game's menus cannot be tested from outside the game, so the bot tells
                "trouble": instance.upkeep_troubles(),
                # The booster cookie of each of its accounts that says something about one: whether
                # it is active and when it runs out. Without one the bot cannot work from its island.
                "cookies": [{"name": account["name"], "active": account["cookie"]["active"], "ends": account["cookie"]["ends"]}
                            for account in instance._panel_overview()["accounts"] if account["cookie"] is not None],
                # Where each of its accounts is in the game, as its scoreboard says: its island, the
                # hub, a lobby, limbo. An account nothing is known of right now is not in the list.
                "locations": instance.locations(),
            })
        return listed

    def _totals(self) -> Dict[str, Any]:
        """The sums over every account: flips, money, and what went wrong how often."""
        instances = list(self.sup.instances.values())
        flips = stats_mod.combined([(instance.label, instance.flips) for instance in instances]).snapshot()
        flips.pop("cofl", None)                 # that is a fact about one connection, not a sum
        counts: Dict[str, int] = {}
        for instance in instances:
            for key, value in instance.stats.items():
                counts[key] = counts.get(key, 0) + value
        money = panel.money(panel.merged([instance._panel_overview() for instance in instances]))
        return {"stats": flips, "money": money, "counts": counts}

    def _items_view(self, wanted: Any) -> Dict[str, Any]:
        """Purse, inventory and auctions of one account, or ("all") of every account. Each
        entry says which account it belongs to and whether its TPM is running."""
        chosen = list(self.sup.instances.values()) if wanted == "all" else [self._pick(wanted)]
        views = []
        for instance in chosen:
            view = instance.items_view()
            view["accounts"] = [dict(account, instance=instance.id, running=view["running"], regular_sell=instance.regular_sell)
                                for account in view["accounts"]]
            views.append(view)
        if len(views) == 1:
            return views[0]
        both = panel.merged(views)
        both["running"] = any(view["running"] for view in views)
        both["now"] = time.time()
        return both

    def _flipping(self, instances: List[Any], span: str) -> Dict[str, Any]:
        """Flipping time and what it earned (see flipclock.view), for one account or several."""
        if len(instances) == 1:
            samples = instances[0].worth.samples
        else:
            samples = worth_mod.combined([instance.worth for instance in instances])
        # What it is worth right now ends the line, where a bot is there to say so and has
        # read all of it (purse and auction house).
        live = worth_mod.live_total([(instance.worth, instance._panel_overview()) for instance in instances])
        return flipclock.view([instance.clock for instance in instances], samples, live, span)

    def _flipping_view(self, wanted: Any, span: str) -> Dict[str, Any]:
        """How long one account flipped in a period and what an hour of it earned; with "all":
        how long at least one account flipped, and what all of them earned together."""
        chosen = list(self.sup.instances.values()) if wanted == "all" else [self._pick(wanted)]
        return self._flipping(chosen, span)

    def _leaderboard_view(self, wanted: Any, span: str) -> Dict[str, Any]:
        """The rankings (leaderboard.py) over a period: the best flips, the items that were
        flipped most and what earned most, of one account or ("all") of every account
        together; and every account next to the others, the best one first."""
        everyone = list(self.sup.instances.values())
        chosen = everyone if wanted == "all" else [self._pick(wanted)]
        now = time.time()
        view = leaderboard_mod.view([(instance.label, instance.flips.board) for instance in chosen], span, now)
        accounts = []
        for instance in everyone:
            own = leaderboard_mod.view([(instance.label, instance.flips.board)], view["span"], now)
            faces = [name for name in instance.names if tpmconfig.IGN_RE.match(name)]
            accounts.append({"id": instance.id, "label": instance.label, "head": faces[0] if faces else "",
                             "sold": own["sold"], "won": own["won"], "profit": own["profit"], "paid": own["paid"], "held": own["held"],
                             "best": own["flips"][0]["real"] if own["flips"] else None})
        accounts.sort(key=lambda row: (-row["profit"], -row["sold"], row["label"]))
        view["accounts"] = accounts
        return view

    def _worth_view(self, wanted: Any) -> Dict[str, Any]:
        if wanted != "all":
            return self._pick(wanted).worth.view()
        histories = [instance.worth for instance in self.sup.instances.values()]
        return {"samples": worth_mod.combined(histories), "every": worth_mod.EVERY, "fine_for": worth_mod.FINE_FOR}

    @staticmethod
    def _links(names: List[str]) -> List[Dict[str, str]]:
        links = [
            {"group": "Coflnet", "label": "Flip settings and filters", "url": "https://sky.coflnet.com/flipper"},
            {"group": "Coflnet", "label": "Premium and account", "url": "https://sky.coflnet.com/premium"},
        ]
        for name in names[:4]:
            links.append({"group": name, "label": "SkyCrypt profile",
                          "url": "https://sky.shiiyu.moe/stats/%s" % name})
            links.append({"group": name, "label": "NameMC", "url": "https://namemc.com/profile/%s" % name})
        links += [
            {"group": "More", "label": "Hypixel status", "url": "https://status.hypixel.net"},
            {"group": "More", "label": "TPM's source", "url": TPM_SOURCE_URL},
            {"group": "More", "label": "nijasc-tpm docs", "url": REPO_URL},
        ]
        return links

    async def _events(self, instance: Any = None, alive: Any = None) -> AsyncIterator[Tuple[str, Any]]:
        """The console of one account as it is printed, and the state of everything every
        two seconds. Ends when the account is removed; the page then asks again. Ends too
        when ``alive`` says no: the visitor signed out, the password was changed or the
        session ran out, and what follows is not theirs to read any more."""
        instance = self.sup.primary if instance is None else instance
        queue: "asyncio.Queue[str]" = asyncio.Queue(maxsize=2000)
        instance.subscribe(queue)
        self._streams += 1
        try:
            yield ("backlog", instance.recent_lines())
            yield ("state", self.state(instance.id))
            last_state = time.monotonic()
            last_any = last_state
            while not instance._stop:
                try:
                    first = await asyncio.wait_for(queue.get(), 1.0)
                except asyncio.TimeoutError:
                    first = None
                now = time.monotonic()
                if first is not None:
                    lines = [first]
                    while not queue.empty() and len(lines) < 300:
                        lines.append(queue.get_nowait())
                    yield ("lines", lines)
                    last_any = now
                if now - last_state >= 2.0:
                    if alive is not None and not alive():
                        break
                    yield ("state", self.state(instance.id))
                    last_state = last_any = now
                elif now - last_any >= 15.0:
                    yield ("", None)
                    last_any = now
        finally:
            self._streams -= 1
            instance.unsubscribe(queue)

    def _settings_view(self) -> Dict[str, Any]:
        current, problems = settings_mod.load(self.paths.settings)
        fields = []
        for key, spec in settings_mod.SPECS.items():
            if not spec.web:
                continue
            value = current[key]
            if spec.kind == "webhook":
                value = mask_webhook(value) if value else ""
            fields.append({"key": key, "kind": spec.kind, "value": value, "help": spec.help,
                           "default": spec.default})
        return {"fields": fields, "problems": problems}

    def _tpm_config_view(self, instance: Any = None) -> Dict[str, Any]:
        path = (instance or self.sup.primary).paths.tpm_config
        try:
            config = tpmconfig.read(path)
        except tpmconfig.TPMConfigError as exc:
            return {"exists": path.exists(), "text": "", "values": {}, "problems": [str(exc)]}
        shown = mask_config(config)
        return {
            "exists": True,
            "text": json.dumps(shown, indent=4, ensure_ascii=False),
            "values": shown,
            "problems": tpmconfig.problems(config),
        }

    def _account_view(self, instance: Any = None) -> Dict[str, Any]:
        path = (instance or self.sup.primary).paths.tpm_config
        problems: List[str] = []
        try:
            config = tpmconfig.read(path)
            exists = True
            problems = tpmconfig.problems(config)
        except tpmconfig.TPMConfigError as exc:
            config = {}
            exists = path.exists()
            if exists:
                problems = [str(exc)]

        def hooks(key: str) -> Dict[str, Any]:
            value = config.get(key)
            items = [value] if isinstance(value, str) else value if isinstance(value, list) else []
            items = [item for item in items if isinstance(item, str) and item.strip()]
            return {"set": bool(items), "shown": mask_webhook(items[0]) if items else "", "count": len(items)}

        raw_id = config.get("discordID")
        return {
            "exists": exists,
            "configured": bool(tpmconfig.igns(config)),
            "igns": [{"name": name if len(name) <= 16 else "", "token": len(name) > 16}
                     for name in tpmconfig.igns(config)],
            "discord_id": tpmconfig.discord_id(config) or (raw_id.strip()[:30] if isinstance(raw_id, str) else ""),
            "webhook": hooks("webhook"),
            "flips_webhook": hooks("sendAllFlips"),
            "cofl": {"session_set": bool(tpmconfig.session(config))},
            "problems": problems,
        }

    async def _check_name(self, request: Request) -> Dict[str, Any]:
        name = request.query.get("name", "")
        if not tpmconfig.IGN_RE.match(name):
            return {"found": False, "name": name[:16]}
        wait = 0.6 - (time.monotonic() - self._last_lookup)
        if wait > 0:
            await asyncio.sleep(wait)
        self._last_lookup = time.monotonic()
        loop = asyncio.get_running_loop()
        try:
            exact = await loop.run_in_executor(None, tpmconfig.lookup_minecraft_name, name)
        except OSError:
            return {"found": None, "name": name}
        return {"found": exact is not None, "name": exact or name}

    # -- changing -------------------------------------------------------

    def _save_account(self, body: Dict[str, Any]) -> Dict[str, Any]:
        instance = self._pick(body.get("instance"))
        path = instance.paths.tpm_config
        original: Dict[str, Any] = {}
        if path.exists():
            try:
                original = tpmconfig.read(path)
            except tpmconfig.TPMConfigError as exc:
                raise BadRequest(400, "%s. Fix it under TPM config > Edit as text first." % exc) from None
        old_names = tpmconfig.igns(original)
        wanted = body.get("igns")
        if not isinstance(wanted, list) or len(wanted) > 20:
            raise BadRequest(400, "Send the list of Minecraft accounts.")
        names: List[str] = []
        for item in wanted:
            if isinstance(item, str):
                name = item.strip()
                if not tpmconfig.IGN_RE.match(name):
                    raise BadRequest(400, "'%s' is not a Minecraft name." % name[:20])
            elif isinstance(item, dict) and isinstance(item.get("keep"), int) \
                    and not isinstance(item.get("keep"), bool):
                index = item["keep"]
                if not 0 <= index < len(old_names) or len(old_names[index]) <= 16:
                    raise BadRequest(400, "That saved login no longer exists. Reload the page.")
                name = old_names[index]
            else:
                raise BadRequest(400, "Send the list of Minecraft accounts.")
            if name not in names:
                names.append(name)
        if not names:
            raise BadRequest(400, "Add at least one Minecraft account.")
        changes: Dict[str, Any] = {"igns": names}

        discord = body.get("discord_id")
        if isinstance(discord, str):
            discord = discord.strip().strip("<@!>")
            if discord and not tpmconfig.DISCORD_ID_RE.match(discord):
                raise BadRequest(400, "A Discord user ID is a number with 17 to 20 digits.")
            changes["discordID"] = discord

        for field, key in (("webhook", "webhook"), ("flips_webhook", "sendAllFlips")):
            value = body.get(field)
            if value is None:
                continue
            if not isinstance(value, str):
                raise BadRequest(400, "The webhook must be text.")
            if value.strip():
                try:
                    changes[key] = validate_webhook_url(value)
                except ValueError as exc:
                    raise BadRequest(400, str(exc)[0].upper() + str(exc)[1:] + ".") from None
            else:
                changes[key] = ""

        session = body.get("cofl_session")
        if isinstance(session, str):
            session = session.strip()
            if session and not _SESSION_ID.match(session):
                raise BadRequest(400, "That does not look like a Coflnet session ID.")
            changes["session"] = session

        tpmconfig.update(path, changes)
        self.sup.reload_config()
        if body.get("start") or body.get("restart"):
            instance.request_restart("reload")
        view = self._account_view(instance)
        view["ok"] = True
        return view

    def _action(self, body: Dict[str, Any]) -> Dict[str, Any]:
        # For one account when it names one ("instance"), else for every account.
        sup = self._pick(body["instance"]) if body.get("instance") else self.sup
        action = body.get("action")
        if action == "restart":
            sup.request_restart("manual")
        elif action == "update":
            sup.request_update()
        elif action == "resume":
            sup.request_resume()
        elif action == "pause":
            seconds = body.get("seconds")
            # "not above zero" also for a number that is none (NaN compares false with everything)
            if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not seconds > 0:
                sup.request_pause(None)
            else:
                sup.request_pause(min(float(seconds), 365 * 86400.0))
        else:
            raise BadRequest(400, "Unknown action.")
        return {"ok": True}

    def _send(self, body: Dict[str, Any]) -> Dict[str, Any]:
        text = body.get("text")
        if not isinstance(text, str) or not text.strip():
            raise BadRequest(400, "Nothing to send.")
        if not self._pick(body.get("instance")).write_input(text.strip()):
            raise BadRequest(400, "TPM is not running right now.")
        return {"ok": True}

    def _save_settings(self, body: Dict[str, Any]) -> Dict[str, Any]:
        changes = body.get("changes")
        if not isinstance(changes, dict) or not changes:
            raise BadRequest(400, "Nothing to change.")
        clean: Dict[str, Any] = {}
        for key, value in changes.items():
            spec = settings_mod.SPECS.get(key) if isinstance(key, str) else None
            if spec is None or not spec.web:
                raise BadRequest(400, "'%s' cannot be changed here. Use the command line." % str(key)[:40])
            if spec.kind == "webhook" and isinstance(value, str) and "…" in value:
                continue  # the masked value was sent back unchanged
            try:
                clean[key] = settings_mod.normalize(key, value)
            except settings_mod.SettingError as exc:
                raise BadRequest(400, str(exc)) from None
        if clean:
            settings_mod.update(self.paths.settings, clean)
            self.sup.reload_config()
        view = self._settings_view()
        view["ok"] = True
        return view

    def _save_tpm_config(self, body: Dict[str, Any]) -> Dict[str, Any]:
        text = body.get("text")
        if not isinstance(text, str) or len(text) > 200_000:
            raise BadRequest(400, "No config was sent.")
        try:
            edited = json5.loads(text)
        except json5.JSON5Error as exc:
            raise BadRequest(400, "Syntax error: %s" % exc) from None
        except RecursionError:
            raise BadRequest(400, "The config is nested too deeply.") from None
        if not isinstance(edited, dict):
            raise BadRequest(400, "The config must be an object: { … }")
        instance = self._pick(body.get("instance"))
        original = tpmconfig.read_or_empty(instance.paths.tpm_config)
        final = unmask_config(edited, original)
        for key in ("webhook", "sendAllFlips"):
            # TPM posts to these: a new one has to be a Discord webhook, as on the Accounts page
            def listed(value: Any) -> List[Any]:
                return [value] if isinstance(value, str) else value if isinstance(value, list) else []
            known = listed(original.get(key))
            for item in listed(final.get(key)):
                if isinstance(item, str) and item.strip() and item not in known:
                    try:
                        validate_webhook_url(item)
                    except ValueError as exc:
                        raise BadRequest(400, "\"%s\": %s." % (key, exc)) from None
        for key in LOCKED_KEYS:
            if (final.get(key) or "") != (original.get(key) or ""):
                raise BadRequest(400, "\"%s\" cannot be changed from the dashboard: whoever runs that server is sent "
                                      "the webhook and can control the bot. Change it in config.json5 on the server "
                                      "if you mean it." % key)
        if not tpmconfig.igns(final):
            raise BadRequest(400, "At least one Minecraft name is needed in \"igns\".")
        tpmconfig.write(instance.paths.tpm_config, final)
        self.sup.reload_config()
        if body.get("restart"):
            instance.request_restart("reload")
        view = self._tpm_config_view(instance)
        view["ok"] = True
        return view

    # -- Coflnet ----------------------------------------------------------

    async def _licenses(self, instance: Any, body: Dict[str, Any]) -> Dict[str, Any]:
        """Coflnet's plans across accounts (see licenses.py): ask Coflnet through the bot, and
        hand on what it answered, in parts and as text."""
        try:
            command = licenses.command(body.get("do"), body.get("name"), body.get("number"))
        except licenses.NotACommand as exc:
            raise BadRequest(400, str(exc)) from None
        account = body.get("account")
        try:
            lines = await instance.ask_coflnet(command, account if isinstance(account, str) else None)
        except Refused as exc:
            raise BadRequest(409, str(exc)) from None
        result = licenses.read(lines)
        # A slot is assigned to an account by its id. Which of the accounts here that is can
        # be said once Mojang has been asked for their ids (once each, then remembered).
        if any(slot["assigned"] for slot in result["slots"]):
            ids = await self._account_ids()
            for slot in result["slots"]:
                slot["name"] = ids.get(slot["assigned"] or "")
        for slot in result["slots"]:
            slot.setdefault("name", None)
        result["ok"] = True
        return result

    async def _account_ids(self) -> Dict[str, str]:
        """Minecraft id -> name, of the accounts this scheduler runs."""
        loop = asyncio.get_running_loop()
        for instance in self.sup.instances.values():
            for name in instance._panel_names():
                if name in self._ids or not tpmconfig.IGN_RE.match(name):
                    continue
                try:
                    found = await loop.run_in_executor(None, tpmconfig.lookup_minecraft_profile, name)
                except OSError:
                    continue            # asked again the next time
                self._ids[name] = found[1] if found else ""
        return {ident: name for name, ident in self._ids.items() if ident}

    async def _cofl(self, body: Dict[str, Any]) -> Dict[str, Any]:
        instance, action = self._pick(body.get("instance")), body.get("action")
        if action == "licenses":
            return await self._licenses(instance, body)
        if action == "opened":
            # The sign-in link was opened on the page: the bot asks Coflnet often for a while,
            # so that the sign-in is picked up within seconds of it.
            return {"ok": True, "waiting": instance.cofl_link_opened()}
        if action != "login":
            raise BadRequest(400, "Unknown action.")
        if not instance.request_cofl_login():
            raise BadRequest(400, "TPM is not running right now, so Coflnet cannot be asked for a link.")
        return {"ok": True}

    def _items(self, body: Dict[str, Any]) -> Dict[str, Any]:
        action, account = body.get("action"), body.get("account")
        if action == "regular":
            # "Sell regularly", for one account or ("all") for every one
            if not isinstance(body.get("on"), bool):
                raise BadRequest(400, "Say whether it is to be on or off.")
            wanted = body.get("instance")
            chosen = [instance for instance in self.sup.instances.values() if not instance._stop] if wanted == "all" else [self._pick(wanted)]
            for instance in chosen:
                instance.set_regular_sell(body["on"])
            return {"ok": True, "on": body["on"], "instances": [instance.id for instance in chosen]}
        if action not in ("refresh", "relist", "collect", "sell", "cut") or not isinstance(account, str):
            raise BadRequest(400, "Unknown action.")
        try:
            done = self._pick(body.get("instance")).items_action(action, account, body.get("items"))
        except Refused as exc:
            raise BadRequest(409, str(exc)) from None
        return {"ok": True, "message": done}

    # -- selling out (liquidate.py) -------------------------------------------

    def _liquidation(self, body: Dict[str, Any]) -> Dict[str, Any]:
        action = body.get("action")
        if action == "start":
            try:
                self.sup.liquidation_start(body.get("accounts"), body.get("target"))
            except liquidate.NotAPlan as exc:
                raise BadRequest(400, str(exc)) from None
        elif action == "end":
            self.sup.liquidation_end()
        elif action == "release":
            # one account that is on hold without selling out buys again
            try:
                self.sup.liquidation_release(self._pick(body.get("instance")))
            except liquidate.NotAPlan as exc:
                raise BadRequest(409, str(exc)) from None
        else:
            raise BadRequest(400, "Unknown action.")
        view = self.sup.liquidation_view()
        view["ok"] = True
        return view

    # -- the public report ----------------------------------------------------

    def _public_report(self, span: str) -> Dict[str, Any]:
        """What /public shows (report.build), worked out at most twice a minute for each period:
        the page needs no login, so anybody may ask as often as they like."""
        if span not in dict(report.SPANS):
            span = report.SPANS[0][0]
        now = time.monotonic()
        kept = self._reports.get(span)
        if kept is None or now - kept[0] > 30.0:
            running = [instance for instance in self.sup.instances.values() if not instance._stop]
            kept = (now, report.build(running, span))
            self._reports[span] = kept
        return kept[1]

    # -- forgetting what was collected (Settings > Danger zone) ---------------

    async def _reset(self, request: Request, body: Dict[str, Any]) -> Response:
        """Forget collected data: one kind of it of one account (or of every account), or with
        "all" everything of every account, which needs the password typed again. Settings,
        accounts, sign-ins and log files are never touched from here."""
        no_store = [("Cache-Control", "no-store")]
        what = body.get("what")
        if what == "all":
            password = body.get("password")
            if not isinstance(password, str) or not password or len(password) > 200:
                return Response.json({"error": "Type the dashboard password to reset everything."}, 400, no_store)
            # A wrong one answers 403, not 401: the page takes a 401 for "signed out".
            refused = await self._wrong_password(request, password, wrong=403)
            if refused is not None:
                return refused
            targets, kinds = list(self.sup.instances.values()), DATA_KINDS
        elif what in DATA_KINDS:
            wanted = body.get("instance")
            targets = list(self.sup.instances.values()) if wanted == "all" else [self._pick(wanted)]
            kinds = (what,)
        else:
            raise BadRequest(400, "Unknown kind of data.")
        for instance in targets:
            instance.reset_data(kinds)
        return Response.json({"ok": True, "reset": list(kinds), "instances": [instance.id for instance in targets]},
                             headers=no_store)

    # -- pictures of what the bot sees --------------------------------------

    def _screens_view(self, instance: Any) -> Dict[str, Any]:
        """The library of one account: every picture by its time, and the newest one in full."""
        shots = instance.shots.list()
        return {
            "shots": shots,
            "newest": instance.shots.get(shots[0]["id"]) if shots else None,
            "every": int(instance.settings.seconds("screenshot_every")),    # 0: none is taken by itself
            "online": instance.running and instance.state == "online",
        }

    async def _screens(self, body: Dict[str, Any]) -> Dict[str, Any]:
        instance = self._pick(body.get("instance"))
        action = body.get("action")
        if action == "take":
            try:
                entry = await instance.take_shot()
            except Refused as exc:
                raise BadRequest(409, str(exc)) from None
            view = self._screens_view(instance)
            view.update(ok=True, shot=instance.shots.get(entry["id"]))
            return view
        if action == "delete":
            if not instance.shots.delete(body.get("id")):
                raise BadRequest(404, "That picture is not there any more.")
            view = self._screens_view(instance)
            view["ok"] = True
            return view
        raise BadRequest(400, "Unknown action.")

    # -- adding and removing accounts ---------------------------------------

    async def _change_accounts(self, body: Dict[str, Any]) -> Dict[str, Any]:
        action = body.get("action")
        if action == "add":
            name = body.get("name")
            if not isinstance(name, str) or not tpmconfig.IGN_RE.match(name.strip()):
                raise BadRequest(400, "'%s' is not a Minecraft name." % str(name)[:20])
            # "like": the account whose TPM settings the new one starts with. None: TPM's own.
            model = self._pick(body["like"]) if body.get("like") else None
            try:
                created = self.sup.add_account(name.strip(), model)
            except Refused as exc:
                raise BadRequest(409, str(exc)) from None
            return {"ok": True, "instance": created.id, "instances": self._instances()}
        if action == "remove":
            if not isinstance(body.get("instance"), str) or not body["instance"]:
                raise BadRequest(400, "Say which account.")
            try:
                await self.sup.remove_account(self._pick(body["instance"]))
            except Refused as exc:
                raise BadRequest(409, str(exc)) from None
            return {"ok": True, "instances": self._instances()}
        raise BadRequest(400, "Unknown action.")

    # -- other servers (nodes.py) ------------------------------------------

    async def _node_request(self, request: Request) -> Response:
        """What a node asks of this server, the main: to join, to report, to leave."""
        no_store = [("Cache-Control", "no-store")]
        # A browser always says where a request comes from; a node never does. So no page
        # anywhere can make a visitor's browser talk to these.
        if request.method != "POST" or "origin" in request.headers or "sec-fetch-site" in request.headers \
                or "cookie" in request.headers:
            return Response.json({"error": "Not found."}, 404, no_store)
        kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if kind != "application/json":
            return Response.json({"error": "Send JSON."}, 415, no_store)
        hub = self.sup.hub
        visitor = self._visitor(request)
        try:
            body = self._body(request)
            if request.path == "/api/node/join":
                return Response.json(hub.join(body, visitor), headers=no_store)
            if request.path in ("/api/node/sync", "/api/node/leave"):
                ident, record = hub.authenticate(request.headers.get("authorization", ""), visitor)
                if request.path == "/api/node/leave":
                    hub.leave(ident)
                    return Response.json({"ok": True}, headers=no_store)
                return Response.json(await hub.sync(ident, record, body), headers=no_store)
        except nodes_mod.Refused as exc:
            return Response.json({"error": str(exc)}, exc.status, no_store)
        return Response.json({"error": "Not found."}, 404, no_store)

    def _nodes(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """The dashboard's buttons for other servers: a join code, a command for a node, a node removed."""
        hub = self.sup.hub
        action = body.get("action")
        try:
            if action == "invite":
                return dict(hub.invite(body.get("name") or ""), ok=True)
            if action == "cancel-invites":
                return {"ok": True, "cancelled": hub.cancel_invites()}
            node = hub.find(body.get("node"))
            if node is None:
                raise BadRequest(404, "There is no such node.")
            if action == "remove":
                return {"ok": True, "name": hub.remove(node)}
            if action == "command":
                return {"ok": True, "id": hub.command(node, body.get("command"))}
        except nodes_mod.Refused as exc:
            raise BadRequest(exc.status, str(exc)) from None
        raise BadRequest(400, "Unknown action.")

    # -- updates of nijasc-tpm itself --------------------------------------

    async def _update(self, body: Dict[str, Any]) -> Dict[str, Any]:
        action = body.get("action")
        if action == "check":
            await self.sup.check_self_update(force=True)
            problem = self.sup.update["check_error"]
            if problem:
                raise BadRequest(502, "Could not look for a new version: %s" % problem)
        elif action == "install":
            try:
                self.sup.start_self_update()
            except Refused as exc:
                raise BadRequest(409, str(exc)) from None
        elif action == "everything":
            try:
                result = await self.sup.update_everything()
            except Refused as exc:
                raise BadRequest(409, str(exc)) from None
            view = self.sup.update_details()
            view.update(ok=True, result=result)
            return view
        else:
            raise BadRequest(400, "Unknown action.")
        view = self.sup.update_details()
        view["ok"] = True
        return view

    # -- the tunnel -------------------------------------------------------

    def _tunnel_view(self) -> Dict[str, Any]:
        current, _ = settings_mod.load(self.paths.settings)
        hostname = str(current["tunnel_hostname"])
        return {
            "mode": current["tunnel"],
            "hostname": hostname,
            "token_set": tunnel_mod.valid_token(str(load_secrets(self.paths).get("tunnel_token") or "")),
            "domain_ready": tunnel_mod.domain_ready(self.paths, hostname),
            "port": int(current["web_port"]),
            "status": self.sup.tunnel_status(),
        }

    async def _save_tunnel(self, body: Dict[str, Any]) -> Dict[str, Any]:
        sup = self.sup
        if body.get("cancel") is True:
            await sup.cancel_tunnel_setup()
            view = self._tunnel_view()
            view["ok"] = True
            return view
        mode = body.get("mode")
        if mode not in ("off", "quick", "token", "domain"):
            raise BadRequest(400, "Choose how the dashboard should be reachable.")
        if sup.tunnel_setup_running():
            raise BadRequest(409, "A tunnel is being set up right now. Cancel that first.")
        hostname = body.get("hostname")
        try:
            host = settings_mod.normalize("tunnel_hostname", hostname) if isinstance(hostname, str) else ""
        except settings_mod.SettingError:
            raise BadRequest(400, "The address must be a name like tpm.example.com.") from None

        if mode == "domain":
            if not host:
                raise BadRequest(400, "Type the address the dashboard should get, e.g. tpm.example.com.")
            if tunnel_mod.domain_ready(self.paths, host):
                settings_mod.update(self.paths.settings, {"tunnel": "domain"})
            else:
                try:
                    sup.start_tunnel_setup(host, overwrite_dns=body.get("overwrite_dns") is True)
                except Refused as exc:
                    raise BadRequest(409, str(exc)) from None
                view = self._tunnel_view()      # nothing changes until Cloudflare has agreed
                view["ok"] = True
                return view
        elif mode == "token":
            token = body.get("token")
            if isinstance(token, str) and token.strip():
                value = token.strip().split()[-1]   # the whole "cloudflared service install ey…" line works too
                if not tunnel_mod.valid_token(value):
                    raise BadRequest(400, "That does not look like a tunnel token. Copy it from the Cloudflare "
                                          "dashboard: Zero Trust > Networks > Tunnels > your tunnel.")
                tunnel_mod.update_secrets(self.paths, tunnel_token=value)
            elif not tunnel_mod.valid_token(str(load_secrets(self.paths).get("tunnel_token") or "")):
                raise BadRequest(400, "Paste the token of the tunnel you created in the Cloudflare dashboard.")
            settings_mod.update(self.paths.settings, {"tunnel": "token", "tunnel_hostname": host})
        else:
            settings_mod.update(self.paths.settings, {"tunnel": mode})
        await sup.cancel_tunnel_setup()             # forget a finished or failed earlier attempt
        # A moment later, so that this answer still gets out through the tunnel
        # that is about to be replaced.
        asyncio.get_running_loop().call_later(0.3, sup.reload_config)
        view = self._tunnel_view()
        view["ok"] = True
        return view

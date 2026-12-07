"""Several servers, one dashboard: a main server and the nodes that report to it.

Every server runs nijasc-tpm as it always did: its own accounts, its own TPMs, its own
restarts. What this adds is that one of them, the *main*, also shows the accounts of the
others and can tell them what to do, and that a new server is added with one command.

How they talk, and why that way:

* **A node calls the main, never the other way round.** The main is reachable already: its
  dashboard has an address (the Cloudflare tunnel on your own domain, or an address on a
  private network). A node then needs no open port, no tunnel and no domain of its own, and
  a fresh server stays closed.
* **One request at a time, held open for a few seconds** (``POST /api/node/sync``). The node
  sends what its accounts are doing, the console lines since the last request, the answers
  to what it was asked to do and the Discord messages it has nobody else to send to. The
  main answers at once when it has something for the node, else after HOLD seconds. So a
  press on the dashboard reaches the node within a moment, and what the dashboard shows is
  never older than a few seconds.
* **Joining is by invitation.** The main makes a join code that holds its address and a
  random secret, is good for one node, once, for an hour, and is kept on the main only as a
  hash. The node trades it for a secret of its own (also only a hash on the main), which it
  sends with every request. Removing a node on the main makes that secret worthless.
* **Neither side trusts the other more than it has to.** What a node reports is rebuilt
  field by field on the main into a fixed shape of short texts and numbers (clean_rows):
  a node that was taken over can put wrong numbers on the dashboard, and nothing else.
  What the main can ask of a node is a short list (COMMANDS) that the node checks again:
  pause, resume, restart, look for a new TPM, type a line into the console, add or remove
  an account, update nijasc-tpm to the newest official release. Nothing that runs a
  program of anybody's choosing, changes the start command or moves a secret.
* **Secrets travel only over HTTPS**, or over plain HTTP to an address that cannot be on the
  internet (a private network such as WireGuard or Tailscale; see check_main_url).
"""

from __future__ import annotations

import asyncio
import base64
import collections
import contextlib
import hashlib
import hmac
import ipaddress
import json
import logging
import math
import re
import secrets
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple

from . import APP_NAME, REPO, __version__, accounts, messages, tpmconfig
from .fsutil import atomic_write

log = logging.getLogger("nijasc_tpm")

PROTOCOL = 1                # what a node and the main speak; both must speak the same
CODE_PREFIX = "ntj1-"
INVITE_LIFETIME = 3600.0    # a join code is good this long ...
MAX_INVITES = 8             # ... and this many may wait at once
MAX_NODES = 32
HOLD = 5.0                  # how long the main holds a request it has nothing for
SILENT_AFTER = 45.0         # a node not heard of this long is shown as offline ...
ALERT_AFTER = 180.0         # ... and after this long that is posted to Discord
PENDING_FOR = 300.0         # a command the node did not answer is given up after this long
RESULTS_KEPT = 20           # answers to commands, per node, shown on the dashboard
LINES_KEPT = 300            # console lines kept per account of a node
LINES_PER_SYNC = 400        # ... and sent per request at most, over all accounts
LINE_LIMIT = 400
ALERTS_PER_SYNC = 10
MAX_ROWS = 16               # accounts one node may report (as many as one scheduler looks after)
FAILURE_WINDOW = 600.0
MAX_JOIN_FAILURES = 10      # wrong join codes from one address within the window
MAX_AUTH_FAILURES = 30      # wrong node secrets from one address within the window
TIMEOUT = 20.0              # a request of a node gives up after HOLD plus this

_NODE_ID = re.compile(r"^n[0-9a-f]{12}\Z")
_INSTANCE_ID = re.compile(r"^[A-Za-z0-9_.-]{1,40}\Z")
_COMMAND_ID = re.compile(r"^[0-9a-f]{16}\Z")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}\Z")
_SECRET = re.compile(r"^[A-Za-z0-9_-]{32,64}\Z")
_CODE = re.compile(r"^" + re.escape(CODE_PREFIX) + r"[A-Za-z0-9_-]{20,700}\Z")
_MS_LINK = re.compile(r"^https://(?:www\.)?microsoft\.com/[A-Za-z0-9/._?=&-]{0,200}\Z")
_COFL_LINK = re.compile(r"^https://sky\.coflnet\.com/[A-Za-z0-9/._?=&%-]{0,300}\Z")
_MS_CODE = re.compile(r"^[A-Za-z0-9-]{4,20}\Z")
_KEY = re.compile(r"^[a-z_]{1,24}\Z")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_THUMB = re.compile(r"^https://mc-heads\.net/head/[A-Za-z0-9_]{2,16}\Z")
_STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\Z")

# What the main may ask of a node. Everything else is refused on both sides.
COMMANDS = ("pause", "resume", "restart", "update", "send", "account-add", "account-remove", "self-update")
# Addresses that cannot be reached from the internet: only these may be talked to without TLS.
_PRIVATE = [ipaddress.ip_network(net) for net in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10",    # 100.64/10: Tailscale and the like
    "127.0.0.0/8", "::1/128", "fc00::/7")]


class NodeError(Exception):
    """Something about joining or talking to the main that the user has to know about."""


class Refused(Exception):
    """A request of a node or of the dashboard that is not done; ``status`` is the HTTP one."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------------------
# small things
# ---------------------------------------------------------------------------


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _text(value: Any, limit: int = 200) -> str:
    """Untrusted text as one short line: no control characters, no line breaks."""
    if not isinstance(value, str):
        return ""
    return " ".join(_CONTROL.sub(" ", value).split())[:limit]


def _number(value: Any, limit: float = 1e15) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or abs(value) > limit:
        return None
    return value


def _whole(value: Any) -> int:
    number = _number(value)
    return int(number) if number is not None else 0


def _stamp(value: Any) -> Optional[float]:
    number = _number(value)
    return float(number) if number is not None and 0 <= number < 4e9 else None


def _flag(value: Any) -> bool:
    return value is True


def clean_name(value: Any) -> str:
    """A name for a node: letters, digits, dot, dash and underscore, at most 32."""
    text = re.sub(r"[^A-Za-z0-9._-]+", "-", value if isinstance(value, str) else "").strip("-._")[:32]
    return text if _NAME.match(text) else ""


def is_private_address(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return any(ip in net for net in _PRIVATE)


def check_main_url(value: Any) -> str:
    """The address of the main as a node will use it, or NodeError. HTTPS anywhere; plain
    HTTP only to a numeric address of a private network, where nothing on the internet
    can read the secret on its way."""
    text = value.strip() if isinstance(value, str) else ""
    if not text or len(text) > 300 or any(ch.isspace() for ch in text):
        raise NodeError("the main's address is missing or not an address")
    try:
        parts = urllib.parse.urlsplit(text)
        port = parts.port
    except ValueError:
        raise NodeError("the main's address is not an address") from None
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("https", "http") or not host or parts.username or parts.password \
            or parts.query or parts.fragment or (parts.path not in ("", "/")):
        raise NodeError("the main's address must look like https://tpm.example.com")
    if parts.scheme == "http" and not is_private_address(host):
        raise NodeError("plain http:// is only allowed to an address of a private network "
                        "(10.x, 172.16-31.x, 192.168.x, 100.64-127.x); use https://")
    netloc = ("[%s]" % host if ":" in host else host) + (":%d" % port if port else "")
    return "%s://%s" % (parts.scheme, netloc)


def make_code(url: str, invite: str) -> str:
    raw = json.dumps({"u": url, "k": invite}, separators=(",", ":")).encode("utf-8")
    return CODE_PREFIX + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def read_code(code: Any) -> Tuple[str, str]:
    """(the main's address, the invitation's secret) from a join code, or NodeError."""
    text = code.strip() if isinstance(code, str) else ""
    if not _CODE.match(text):
        raise NodeError("that is not a join code (it starts with %s)" % CODE_PREFIX)
    body = text[len(CODE_PREFIX):]
    try:
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise NodeError("the join code is damaged; copy it again") from None
    if not isinstance(data, dict) or not isinstance(data.get("k"), str) or not _SECRET.match(data["k"]):
        raise NodeError("the join code is damaged; copy it again")
    return check_main_url(data.get("u")), data["k"]


INSTALL_URL = "https://raw.githubusercontent.com/%s/main/install.sh" % REPO


def join_command(code: str) -> str:
    """What to run on a new server to make it a node."""
    return "curl -fsSL %s | sudo bash -s -- --join %s" % (INSTALL_URL, code)


# ---------------------------------------------------------------------------
# what a node reports, rebuilt on the main
# ---------------------------------------------------------------------------


def clean_rows(raw: Any) -> List[Dict[str, Any]]:
    """The accounts a node reported, in a fixed shape that holds nothing but short texts,
    numbers and the two kinds of links the dashboard offers (Microsoft's sign-in and
    Coflnet's). Whatever else a node sends is dropped here."""
    rows: List[Dict[str, Any]] = []
    if not isinstance(raw, list):
        return rows
    seen = set()
    for item in raw[:MAX_ROWS]:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not _INSTANCE_ID.match(item["id"]):
            continue
        if item["id"] in seen:
            continue
        seen.add(item["id"])
        login = item.get("login") if isinstance(item.get("login"), dict) else None
        cofl = item.get("cofl") if isinstance(item.get("cofl"), dict) else {}
        money = item.get("money") if isinstance(item.get("money"), dict) else None
        today = item.get("today") if isinstance(item.get("today"), dict) else {}
        profit = item.get("profit") if isinstance(item.get("profit"), dict) else {}
        head = item.get("head") if isinstance(item.get("head"), str) and tpmconfig.IGN_RE.match(item["head"]) else ""
        link = cofl.get("link") if isinstance(cofl.get("link"), str) and _COFL_LINK.match(cofl["link"]) else ""
        linked = cofl.get("linked")
        places = []
        for place in item.get("locations") if isinstance(item.get("locations"), list) else []:
            if isinstance(place, dict):
                places.append({key: _text(value, 60) for key, value in list(place.items())[:6]
                               if isinstance(key, str) and _KEY.match(key) and isinstance(value, str)})
        rows.append({
            "id": item["id"],
            "label": _text(item.get("label"), 40) or item["id"],
            "head": head,
            "state": _text(item.get("state"), 40),
            "detail": _text(item.get("detail"), 300),
            "running": _flag(item.get("running")),
            "online_since": _stamp(item.get("online_since")),
            "next_restart_at": _stamp(item.get("next_restart_at")),
            "paused": _flag(item.get("paused")),
            "paused_until": _stamp(item.get("paused_until")),
            "halted_reason": _text(item.get("halted_reason"), 300),
            "problems": [_text(text, 300) for text in item.get("problems", [])[:5] if isinstance(text, str)]
            if isinstance(item.get("problems"), list) else [],
            "tpm_version": _text(item.get("tpm_version"), 40),
            "login": {
                "code": login["code"] if isinstance(login.get("code"), str) and _MS_CODE.match(login["code"]) else "",
                "url": login["url"] if isinstance(login.get("url"), str) and _MS_LINK.match(login["url"]) else "",
                "expires_at": _stamp(login.get("expires_at")),
            } if login else None,
            "cofl": {"connected": _flag(cofl.get("connected")), "linked": linked if isinstance(linked, bool) else None,
                     "tier": _text(cofl.get("tier"), 40), "link": link},
            "money": {key: _number(money.get(key)) for key in ("purse", "total", "listed", "sold")} if money else None,
            "today": {key: _whole(today.get(key)) for key in ("bought", "sold", "spent", "earned")},
            "profit": {key: _whole(profit.get(key)) for key in ("today", "week", "month")},
            "flipping": _flag(item.get("flipping")),
            "locations": places[:10],
        })
    return rows


def clean_lines(raw: Any, known: List[str]) -> Dict[str, List[str]]:
    """Console lines per account, for the accounts the node reported and nothing else."""
    found: Dict[str, List[str]] = {}
    if not isinstance(raw, dict):
        return found
    budget = LINES_PER_SYNC
    for key, lines in list(raw.items())[:MAX_ROWS]:
        if key not in known or not isinstance(lines, list):
            continue
        kept = []
        for line in lines[-budget:] if budget > 0 else []:
            if isinstance(line, str):
                kept.append(_CONTROL.sub(" ", line)[:LINE_LIMIT])
        budget -= len(kept)
        if kept:
            found[key] = kept
    return found


def clean_embed(raw: Any) -> Optional[Dict[str, Any]]:
    """A Discord message a node passes on, rebuilt from the parts messages.py makes: titles
    and texts of a bounded length, a colour, a footer, a time and a skin from mc-heads.net."""
    if not isinstance(raw, dict):
        return None
    embed: Dict[str, Any] = {
        "title": messages.clip(_CONTROL.sub(" ", raw.get("title") if isinstance(raw.get("title"), str) else ""), 200),
        "description": messages.clip(raw.get("description") if isinstance(raw.get("description"), str) else "", 1800),
        "color": _whole(raw.get("color")) & 0xFFFFFF,
    }
    if not embed["title"] and not embed["description"]:
        return None
    footer = raw.get("footer")
    if isinstance(footer, dict) and isinstance(footer.get("text"), str):
        embed["footer"] = {"text": messages.clip(_text(footer["text"], 200), 200)}
    if isinstance(raw.get("timestamp"), str) and _STAMP.match(raw["timestamp"]):
        embed["timestamp"] = raw["timestamp"]
    thumb = raw.get("thumbnail")
    if isinstance(thumb, dict) and isinstance(thumb.get("url"), str) and _THUMB.match(thumb["url"]):
        embed["thumbnail"] = {"url": thumb["url"]}
    fields = []
    for field in raw.get("fields", [])[:10] if isinstance(raw.get("fields"), list) else []:
        if isinstance(field, dict) and isinstance(field.get("name"), str) and isinstance(field.get("value"), str):
            fields.append({"name": messages.clip(_text(field["name"], 200), 200),
                           "value": messages.clip(field["value"], 900), "inline": _flag(field.get("inline"))})
    if fields:
        embed["fields"] = fields
    return embed


def clean_command(raw: Any) -> Dict[str, Any]:
    """A command for a node, as the dashboard (or the main) asks for it. Refused (400)
    when it is not one of COMMANDS or does not have what that command needs."""
    if not isinstance(raw, dict) or raw.get("action") not in COMMANDS:
        raise Refused(400, "Unknown action.")
    action = raw["action"]
    command: Dict[str, Any] = {"action": action}
    instance = raw.get("instance")
    if instance not in (None, ""):
        if not isinstance(instance, str) or not _INSTANCE_ID.match(instance):
            raise Refused(400, "Unknown account.")
        command["instance"] = instance
    if action == "pause":
        seconds = _number(raw.get("seconds"), 365 * 86400.0)
        command["seconds"] = seconds if seconds is not None and seconds > 0 else None
    elif action == "send":
        text = raw.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 256 or _CONTROL.search(text):
            raise Refused(400, "Send one line of at most 256 characters.")
        if "instance" not in command:
            raise Refused(400, "Say which account to type into.")
        command["text"] = text.strip()
    elif action == "account-add":
        name = raw.get("name")
        if not isinstance(name, str) or not tpmconfig.IGN_RE.match(name.strip()):
            raise Refused(400, "'%s' is not a Minecraft name." % _text(name, 20))
        command["name"] = name.strip()
    elif action == "account-remove" and "instance" not in command:
        raise Refused(400, "Say which account to remove.")
    return command


# ---------------------------------------------------------------------------
# the main: who may report, and what they reported
# ---------------------------------------------------------------------------


class _Live:
    """What the main knows of one node while it runs (not written down)."""

    def __init__(self) -> None:
        self.seen = 0.0                 # monotonic: when it was last heard of
        self.rows: List[Dict[str, Any]] = []
        self.lines: Dict[str, Deque[str]] = {}
        self.pending: "collections.OrderedDict[str, Tuple[float, Dict[str, Any]]]" = collections.OrderedDict()
        self.results: Deque[Dict[str, Any]] = collections.deque(maxlen=RESULTS_KEPT)
        self.wake = asyncio.Event()
        self.held = 0                   # requests of it being held right now
        self.version = ""
        self.host = ""
        self.alerted = False            # its silence was posted to Discord


class Hub:
    """The main's side. Lives in every scheduler; it only has something to do once a join
    code was made. The list of nodes (names and hashes of their secrets) is in
    .nijasc-tpm/nodes.json; what they report is kept in memory."""

    def __init__(self, sup: Any):
        self.sup = sup
        self.path: Path = sup.paths.runtime / "nodes.json"
        self.live: Dict[str, _Live] = {}
        self._failures: Deque[Tuple[float, str, str]] = collections.deque(maxlen=500)
        self.hold = HOLD
        self.silent_after = SILENT_AFTER
        self.alert_after = ALERT_AFTER
        self.watch_every = 10.0
        self.started = time.monotonic()

    # -- the file ------------------------------------------------------------

    def load(self) -> Dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        nodes = data.get("nodes") if isinstance(data.get("nodes"), dict) else {}
        invites = data.get("invites") if isinstance(data.get("invites"), list) else []
        now = time.time()
        clean_nodes = {key: value for key, value in nodes.items()
                       if isinstance(key, str) and _NODE_ID.match(key) and isinstance(value, dict)
                       and isinstance(value.get("hash"), str) and isinstance(value.get("name"), str)}
        clean_invites = [entry for entry in invites if isinstance(entry, dict) and isinstance(entry.get("hash"), str)
                         and isinstance(entry.get("expires"), (int, float)) and entry["expires"] > now]
        return {"nodes": clean_nodes, "invites": clean_invites}

    def save(self, data: Dict[str, Any]) -> None:
        atomic_write(self.path, json.dumps(data, indent=2), 0o600)

    # -- the main's own address ----------------------------------------------------

    def address(self) -> Tuple[str, str]:
        """(the address nodes reach this main at, why there is none). The setting node_url
        wins; else the tunnel on a fixed address."""
        settings = self.sup.settings
        chosen = settings["node_url"]
        if chosen:
            try:
                return check_main_url(chosen), ""
            except NodeError as exc:
                return "", "node_url: %s" % exc
        if not settings["web_enabled"]:
            return "", "The dashboard is off. Turn it on first: nijasc-tpm web enable"
        mode = settings["tunnel"]
        if mode in ("domain", "token") and settings["tunnel_hostname"]:
            return "https://%s" % settings["tunnel_hostname"], ""
        if mode == "quick":
            return "", ("A quick tunnel link changes whenever the tunnel restarts, and nodes would lose "
                        "this server. Use your own domain (Settings > Reaching the dashboard), or set "
                        "node_url to an address on a private network.")
        return "", ("Nodes need an address to reach this server at. Put the dashboard on your own domain "
                    "(Settings > Reaching the dashboard), or set node_url (e.g. http://10.0.0.2:8717 on a "
                    "private network, with web_bind 0.0.0.0).")

    # -- joining -----------------------------------------------------------------

    def invite(self, name: Any = "", url: Any = "") -> Dict[str, Any]:
        """A join code for one more node. Refused (409) when this server has no address that
        a node could reach it at, or enough codes are waiting already."""
        link = load_link(self.sup.paths)
        if link is not None:
            raise Refused(409, "This server is a node of %s, and a node has no nodes of its own. Make the "
                               "join code there." % link["url"])
        if url:
            try:
                address = check_main_url(url)
            except NodeError as exc:
                raise Refused(400, str(exc)[0].upper() + str(exc)[1:] + ".") from None
        else:
            address, problem = self.address()
            if not address:
                raise Refused(409, problem)
        wanted = clean_name(name) if name else ""
        data = self.load()
        if len(data["nodes"]) >= MAX_NODES:
            raise Refused(409, "This server has %d nodes, the most it looks after." % MAX_NODES)
        if len(data["invites"]) >= MAX_INVITES:
            raise Refused(409, "%d join codes are waiting already. Use one, or wait an hour." % MAX_INVITES)
        secret = secrets.token_urlsafe(32)
        expires = time.time() + INVITE_LIFETIME
        data["invites"].append({"hash": _hash(secret), "name": wanted, "expires": expires})
        self.save(data)
        code = make_code(address, secret)
        log.info("made a join code for a node%s, good until %s", " (%s)" % wanted if wanted else "",
                 time.strftime("%H:%M", time.localtime(expires)))
        return {"code": code, "command": join_command(code), "url": address, "expires": expires, "name": wanted}

    def cancel_invites(self) -> int:
        data = self.load()
        count = len(data["invites"])
        data["invites"] = []
        self.save(data)
        return count

    def _failed(self, visitor: str, kind: str, limit: int) -> None:
        self._failures.append((time.monotonic(), visitor, kind))
        if self._too_many(visitor, kind, limit):
            log.warning("node %s: too many wrong attempts from %s; refusing it for a while", kind, visitor)

    def _too_many(self, visitor: str, kind: str, limit: int) -> bool:
        now = time.monotonic()
        while self._failures and now - self._failures[0][0] > FAILURE_WINDOW:
            self._failures.popleft()
        return sum(1 for _, who, what in self._failures if who == visitor and what == kind) >= limit

    def join(self, body: Dict[str, Any], visitor: str) -> Dict[str, Any]:
        if self._too_many(visitor, "join", MAX_JOIN_FAILURES):
            raise Refused(429, "Too many wrong join codes. Try again in ten minutes.")
        if body.get("protocol") != PROTOCOL:
            raise Refused(409, "This main runs %s %s. Update nijasc-tpm on the node (or on the main) so that "
                          "both are of the same version." % (APP_NAME, __version__))
        invite = body.get("invite")
        data = self.load()
        found = None
        if isinstance(invite, str) and _SECRET.match(invite):
            digest = _hash(invite)
            found = next((entry for entry in data["invites"] if hmac.compare_digest(entry["hash"], digest)), None)
        if found is None:
            self._failed(visitor, "join", MAX_JOIN_FAILURES)
            raise Refused(403, "That join code is not valid (any more). Make a new one on the main.")
        if len(data["nodes"]) >= MAX_NODES:
            raise Refused(409, "The main has %d nodes, the most it looks after." % MAX_NODES)
        data["invites"].remove(found)
        host = _text(body.get("host"), 64)
        name = found.get("name") or clean_name(body.get("name")) or clean_name(host) or "node"
        taken = {entry["name"].lower() for entry in data["nodes"].values()}
        base, number = name[:28], 2
        while name.lower() in taken:
            name = "%s-%d" % (base, number)
            number += 1
        ident = "n" + secrets.token_hex(6)
        secret = secrets.token_urlsafe(32)
        data["nodes"][ident] = {"name": name, "hash": _hash(secret), "joined": time.time(), "host": host,
                                "version": _text(body.get("version"), 20), "seen": time.time()}
        self.save(data)
        live = self.live.setdefault(ident, _Live())
        live.host, live.version = host, _text(body.get("version"), 20)
        log.info("the node %s (%s) joined", name, host or "?")
        return {"id": ident, "secret": secret, "name": name, "protocol": PROTOCOL, "version": __version__}

    def authenticate(self, header: str, visitor: str) -> Tuple[str, Dict[str, Any]]:
        """The node a request is from, by its "Authorization: Bearer <id>.<secret>"."""
        if self._too_many(visitor, "auth", MAX_AUTH_FAILURES):
            raise Refused(429, "Too many wrong node secrets. Try again in ten minutes.")
        scheme, _, token = header.partition(" ")
        ident, _, secret = token.strip().partition(".")
        record = None
        if scheme.lower() == "bearer" and _NODE_ID.match(ident) and _SECRET.match(secret):
            record = self.load()["nodes"].get(ident)
            if record is not None and not hmac.compare_digest(record["hash"], _hash(secret)):
                record = None
        if record is None:
            self._failed(visitor, "auth", MAX_AUTH_FAILURES)
            raise Refused(401, "This node is not (or no longer) known to the main.")
        return ident, record

    def leave(self, ident: str) -> None:
        self.remove(ident, by_node=True)

    def remove(self, ident: str, by_node: bool = False) -> str:
        data = self.load()
        record = data["nodes"].pop(ident, None)
        if record is None:
            raise Refused(404, "There is no such node.")
        self.save(data)
        live = self.live.pop(ident, None)
        if live is not None:
            live.wake.set()
        log.info("the node %s %s", record["name"], "left" if by_node else "was removed")
        return record["name"]

    def find(self, wanted: Any) -> Optional[str]:
        """A node by its id or name."""
        if not isinstance(wanted, str) or not wanted:
            return None
        nodes = self.load()["nodes"]
        if wanted in nodes:
            return wanted
        return next((key for key, value in nodes.items() if value["name"].lower() == wanted.lower()), None)

    # -- the conversation -------------------------------------------------------

    async def sync(self, ident: str, record: Dict[str, Any], body: Dict[str, Any]) -> Dict[str, Any]:
        if body.get("protocol") != PROTOCOL:
            raise Refused(409, "The main runs %s %s, which speaks another language with its nodes. Update "
                          "nijasc-tpm here (or on the main)." % (APP_NAME, __version__))
        live = self.live.setdefault(ident, _Live())
        came_back = live.alerted
        live.seen = time.monotonic()
        live.alerted = False
        live.version = _text(body.get("version"), 20)
        live.host = _text(body.get("host"), 64)
        live.rows = clean_rows(body.get("instances"))
        known = [row["id"] for row in live.rows]
        for key in list(live.lines):
            if key not in known:
                del live.lines[key]
        for key, lines in clean_lines(body.get("lines"), known).items():
            live.lines.setdefault(key, collections.deque(maxlen=LINES_KEPT)).extend(lines)
        acked = self._take_results(live, body.get("results"))
        self._pass_on(ident, record, body.get("alerts"))
        if came_back:
            self._notify(messages.node_back(self._ctx(), name=record["name"]))
        if time.time() - float(record.get("seen") or 0) > 300 or record.get("version") != live.version:
            self._remember(ident, live)

        # Held until there is something for it, or HOLD is over. Only one request of a node
        # is held: a newer one sends the older one on its way.
        if body.get("wait") is True and not self._due(live):
            live.wake.set()
            await asyncio.sleep(0)
            live.wake = asyncio.Event()
            live.held += 1
            try:
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(live.wake.wait(), self.hold)
            finally:
                live.held -= 1
        if self.live.get(ident) is not live:
            raise Refused(401, "This node was removed on the main.")
        return {"commands": [command for _, command in self._due_commands(live)], "ack": acked,
                "time": time.time(), "name": record["name"]}

    def _due(self, live: _Live) -> bool:
        return bool(self._due_commands(live))

    def _due_commands(self, live: _Live) -> List[Tuple[str, Dict[str, Any]]]:
        now = time.monotonic()
        for key, (queued, command) in list(live.pending.items()):
            if now - queued > PENDING_FOR:
                del live.pending[key]
                live.results.append(dict(_describe(command), id=key, ok=False, error="The node did not answer.",
                                         at=time.time()))
        return [(key, command) for key, (_, command) in live.pending.items()]

    def _take_results(self, live: _Live, raw: Any) -> List[str]:
        acked: List[str] = []
        for item in raw[:50] if isinstance(raw, list) else []:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not _COMMAND_ID.match(item["id"]):
                continue
            acked.append(item["id"])
            entry = live.pending.pop(item["id"], None)
            if entry is None:
                continue        # answered before, or not asked here
            live.results.append(dict(_describe(entry[1]), id=item["id"], ok=_flag(item.get("ok")),
                                     error=_text(item.get("error"), 300), at=time.time()))
        return acked

    def command(self, ident: str, raw: Any) -> str:
        """Queue a command for a node. Returns its id."""
        if ident not in self.load()["nodes"]:
            raise Refused(404, "There is no such node.")
        command = clean_command(raw)
        live = self.live.setdefault(ident, _Live())
        if command.get("instance") and live.rows and not any(row["id"] == command["instance"] for row in live.rows):
            raise Refused(404, "That account is not on that node (any more).")
        if len(live.pending) >= 20:
            raise Refused(429, "That node has not picked up the last commands yet.")
        key = secrets.token_hex(8)
        command["id"] = key
        live.pending[key] = (time.monotonic(), command)
        live.wake.set()
        return key

    def _pass_on(self, ident: str, record: Dict[str, Any], raw: Any) -> None:
        """Discord messages of a node that has no webhook of its own, sent with the main's."""
        for item in raw[:ALERTS_PER_SYNC] if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            embed = clean_embed(item.get("embed"))
            if embed is None:
                continue
            slot = item.get("slot")
            slot = "node:%s:%s" % (ident, slot) if isinstance(slot, str) and re.fullmatch(r"[A-Za-z0-9:_.-]{1,80}", slot) else None
            self._notify(messages.Message(embed, ping=_flag(item.get("ping"))), slot=slot,
                         replace=_flag(item.get("replace")) and slot is not None, final=_flag(item.get("final")))

    def _ctx(self) -> messages.Context:
        return messages.Context(self.sup.host)

    def _notify(self, message: messages.Message, **kwargs: Any) -> None:
        primary = self.sup.primary
        if primary._notifier is not None:
            primary._notifier.send(message, **kwargs)

    def _remember(self, ident: str, live: _Live) -> None:
        data = self.load()
        record = data["nodes"].get(ident)
        if record is not None:
            record.update(seen=time.time(), version=live.version, host=live.host)
            with contextlib.suppress(OSError):
                self.save(data)

    async def watch(self) -> None:
        """Post to Discord when a node has not been heard of for a while."""
        while True:
            await asyncio.sleep(self.watch_every)
            try:
                self.check_silence()
            except Exception:
                log.exception("could not look after the nodes")

    def check_silence(self) -> None:
        nodes = self.load()["nodes"]
        now = time.monotonic()
        for ident, record in nodes.items():
            live = self.live.setdefault(ident, _Live())
            # not heard of since this scheduler started: counted from the start, when it could not call
            last = live.seen or self.started
            if not live.alerted and now - last > self.alert_after:
                live.alerted = True
                log.warning("the node %s has not reported for %ds", record["name"], int(now - last))
                seen = live.seen and time.time() - (now - live.seen) or _stamp(record.get("seen"))
                self._notify(messages.node_silent(self._ctx(), name=record["name"], since=seen))

    # -- what the dashboard and the command line show -----------------------------

    def view(self) -> Dict[str, Any]:
        data = self.load()
        now = time.monotonic()
        wall = time.time()
        address, problem = self.address()
        nodes = []
        for ident, record in data["nodes"].items():
            live = self.live.get(ident)
            online = live is not None and bool(live.seen) and now - live.seen <= self.silent_after
            seen = wall - (now - live.seen) if live is not None and live.seen else _stamp(record.get("seen"))
            nodes.append({
                "id": ident, "name": record["name"],
                "host": (live.host if live is not None and live.host else _text(record.get("host"), 64)),
                "version": (live.version if live is not None and live.version else _text(record.get("version"), 20)),
                "joined": _stamp(record.get("joined")), "seen": seen, "online": online,
                "instances": list(live.rows) if live is not None and online else [],
                "stale": list(live.rows) if live is not None and not online else [],
                "pending": [dict(_describe(command), id=key) for key, (_, command) in live.pending.items()] if live else [],
                "results": list(reversed(live.results)) if live else [],
            })
        nodes.sort(key=lambda entry: entry["name"].lower())
        return {"role": "main" if (data["nodes"] or data["invites"]) else "standalone",
                "url": address, "url_problem": problem, "version": __version__, "protocol": PROTOCOL,
                "nodes": nodes, "invites": [{"name": entry.get("name") or "", "expires": entry["expires"]}
                                            for entry in data["invites"]]}

    def console(self, ident: str, instance: str) -> List[str]:
        live = self.live.get(ident)
        if live is None or ident not in self.load()["nodes"]:
            raise Refused(404, "There is no such node.")
        return list(live.lines.get(instance, []))


def _describe(command: Dict[str, Any]) -> Dict[str, Any]:
    """A command as the dashboard lists it (without what was typed into a console)."""
    return {key: command[key] for key in ("action", "instance", "name", "seconds") if key in command}


# ---------------------------------------------------------------------------
# a node: joining, and reporting to the main
# ---------------------------------------------------------------------------


def link_path(paths: Any) -> Path:
    return paths.runtime / "node.json"


def load_link(paths: Any) -> Optional[Dict[str, Any]]:
    """Which main this server reports to, or None."""
    try:
        data = json.loads(link_path(paths).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("id"), str) or not _NODE_ID.match(data["id"]) \
            or not isinstance(data.get("secret"), str) or not _SECRET.match(data["secret"]):
        return None
    try:
        data["url"] = check_main_url(data.get("url"))
    except NodeError:
        return None
    return data


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A node never follows a redirect: its secret goes to the address it joined, or nowhere."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def post(url: str, body: Dict[str, Any], token: str = "", timeout: float = TIMEOUT) -> Tuple[int, Dict[str, Any]]:
    """POST JSON, read JSON. (status, answer); OSError when the main cannot be reached."""
    data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": "%s/%s node" % (APP_NAME, __version__),
               "Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            status, raw = response.status, response.read(1024 * 1024)
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read(64 * 1024) if exc.fp is not None else b""
    try:
        answer = json.loads(raw.decode("utf-8")) if raw else {}
    except (ValueError, UnicodeDecodeError):
        answer = {}
    if not isinstance(answer, dict):
        answer = {}
    if status in (301, 302, 303, 307, 308):
        answer = {"error": "the main's address sends requests elsewhere; join with the address it sends them to"}
    return status, answer


def join(paths: Any, code: str, name: str = "") -> Dict[str, Any]:
    """Join the main a code is from. Writes .nijasc-tpm/node.json; NodeError on failure."""
    url, invite = read_code(code)
    current = load_link(paths)
    if current is not None:
        raise NodeError("this server is already a node of %s. Leave that first: %s node leave" % (current["url"], APP_NAME))
    hub_file = paths.runtime / "nodes.json"
    with contextlib.suppress(OSError, ValueError):
        listed = json.loads(hub_file.read_text(encoding="utf-8"))
        if isinstance(listed, dict) and listed.get("nodes"):
            raise NodeError("this server is a main with nodes of its own; it cannot be a node as well")
    body = {"invite": invite, "name": clean_name(name), "host": socket.gethostname()[:64],
            "version": __version__, "protocol": PROTOCOL}
    try:
        status, answer = post(url + "/api/node/join", body)
    except (OSError, ValueError) as exc:
        raise NodeError("could not reach the main at %s: %s" % (url, getattr(exc, "reason", None) or exc)) from None
    if status != 200:
        raise NodeError("the main said no: %s" % (_text(answer.get("error"), 300) or "HTTP %d" % status))
    ident, secret = answer.get("id"), answer.get("secret")
    if not isinstance(ident, str) or not _NODE_ID.match(ident) or not isinstance(secret, str) or not _SECRET.match(secret):
        raise NodeError("the main's answer was not understood (is %s a nijasc-tpm dashboard?)" % url)
    link = {"url": url, "id": ident, "secret": secret, "name": _text(answer.get("name"), 32), "joined": time.time()}
    paths.ensure()
    atomic_write(link_path(paths), json.dumps(link, indent=2), 0o600)
    return link


def leave(paths: Any) -> Optional[str]:
    """Stop being a node: tell the main (if it answers) and forget the link. The main's
    address, or None when this server was no node."""
    link = load_link(paths)
    if link is None and not link_path(paths).exists():
        return None
    if link is not None:
        with contextlib.suppress(OSError, ValueError):
            post(link["url"] + "/api/node/leave", {"protocol": PROTOCOL}, "%s.%s" % (link["id"], link["secret"]), timeout=10)
    with contextlib.suppress(FileNotFoundError):
        link_path(paths).unlink()
    return link["url"] if link is not None else ""


class Agent:
    """A node's side: reports to the main and does what it is asked to. Idle while this
    server is no node; it looks every few seconds whether it became one."""

    def __init__(self, sup: Any):
        self.sup = sup
        self.paths = sup.paths
        self.state = "off"          # off, connecting, connected, error, refused
        self.error = ""
        self.last_ok: Optional[float] = None
        self.main = ""
        self.name = ""
        self._queues: Dict[str, "asyncio.Queue[str]"] = {}
        self._fresh: Dict[str, bool] = {}       # accounts whose backlog was sent once
        self._results: "collections.OrderedDict[str, Dict[str, Any]]" = collections.OrderedDict()
        self._done: Deque[str] = collections.deque(maxlen=200)
        self._alerts: Deque[Dict[str, Any]] = collections.deque(maxlen=50)
        self._refused_link: Optional[Tuple[str, str]] = None
        self._refused_at = 0.0
        self.refused_retry = 600.0
        link = load_link(self.paths)
        if link is not None:        # a node from the start: its first messages already go to the main
            self.state, self.main, self.name = "connecting", link["url"], link.get("name") or ""
        self.idle_every = 5.0
        self.retry_most = 60.0
        self.timeout = TIMEOUT

    @property
    def linked(self) -> bool:
        return self.state in ("connecting", "connected", "error")

    def status(self) -> Dict[str, Any]:
        return {"state": self.state, "main": self.main, "name": self.name, "error": self.error,
                "last_ok": self.last_ok}

    # -- Discord messages without a webhook here ----------------------------------

    def relay(self, instance: Any, message: messages.Message, kwargs: Dict[str, Any]) -> bool:
        """Pass a Discord message on to the main, for an account that has no webhook of its
        own. True when it was taken."""
        if not self.linked or not self.sup.settings["notifications"] or instance._webhook_target() is not None:
            return False
        slot = kwargs.get("slot")
        self._alerts.append({"embed": message.embed, "ping": message.ping,
                             "slot": "%s:%s" % (instance.id, slot) if slot else None,
                             "replace": bool(kwargs.get("replace")), "final": bool(kwargs.get("final"))})
        return True

    # -- the loop -------------------------------------------------------------

    async def run(self) -> None:
        backoff = 0.0
        loop = asyncio.get_running_loop()
        while True:
            link = load_link(self.paths)
            if link is None:
                if self.state != "off":
                    self.state, self.main, self.name, self.error = "off", "", "", ""
                    self._unsubscribe_all()
                await asyncio.sleep(self.idle_every)
                continue
            if self._refused_link == (link["id"], link["secret"]):
                # Asked once more now and then (the main may be back from a backup); a new
                # link (joined again) is tried at once.
                if time.monotonic() - self._refused_at < self.refused_retry:
                    await asyncio.sleep(self.idle_every)
                    continue
                self._refused_link = None
            if self.state == "off":
                self.state = "connecting"
            self.main, self.name = link["url"], link.get("name") or self.name
            body = self._body(wait=self.state == "connected")
            try:
                status, answer = await loop.run_in_executor(None, lambda: post(
                    link["url"] + "/api/node/sync", body, "%s.%s" % (link["id"], link["secret"]),
                    timeout=self.timeout))
            except Exception as exc:        # the network, the main, a certificate: try again later
                status, answer = 0, {"error": str(getattr(exc, "reason", None) or exc)[:200]}
            if status == 200:
                if self.state != "connected":
                    log.info("connected to the main at %s as the node %s", link["url"], answer.get("name") or "?")
                self.state, self.error, self.last_ok, backoff = "connected", "", time.time(), 0.0
                if isinstance(answer.get("name"), str):
                    self.name = _text(answer["name"], 32)
                self._ack(answer.get("ack"))
                await self._run_commands(answer.get("commands"))
                continue
            self._requeue(body)
            message = _text(answer.get("error"), 300) or ("HTTP %d" % status if status else "no answer")
            if status in (401, 403):
                if self.state != "refused":
                    log.warning("the main at %s no longer knows this node (%s). Join again with a new code, or: "
                                "%s node leave", link["url"], message, APP_NAME)
                self.state, self.error = "refused", message
                self._refused_link = (link["id"], link["secret"])
                self._refused_at = time.monotonic()
                continue
            if self.state != "error" or message != self.error:
                log.warning("could not report to the main at %s: %s", link["url"], message)
            self.state, self.error = "error", message
            backoff = min(self.retry_most, max(2.0, backoff * 2))
            await asyncio.sleep(backoff)

    def _unsubscribe_all(self) -> None:
        for ident, queue in list(self._queues.items()):
            instance = self.sup.instances.get(ident)
            if instance is not None:
                instance.unsubscribe(queue)
        self._queues.clear()
        self._fresh.clear()

    def _lines(self) -> Dict[str, List[str]]:
        """Console lines since the last request, per account (the recent ones of an account
        that is reported for the first time)."""
        instances = self.sup.instances
        for ident in list(self._queues):
            if ident not in instances:
                del self._queues[ident]
                self._fresh.pop(ident, None)
        found: Dict[str, List[str]] = {}
        budget = LINES_PER_SYNC
        for ident, instance in instances.items():
            queue = self._queues.get(ident)
            if queue is None:
                queue = asyncio.Queue(maxsize=2000)
                self._queues[ident] = queue
                instance.subscribe(queue)
                lines = instance.recent_lines()[-100:]
            else:
                lines = []
            while not queue.empty():
                lines.append(queue.get_nowait())
            lines = [line[:LINE_LIMIT] for line in lines[-budget:]] if budget > 0 else []
            budget -= len(lines)
            if lines:
                found[ident] = lines
        return found

    def _body(self, wait: bool) -> Dict[str, Any]:
        alerts = [self._alerts.popleft() for _ in range(min(ALERTS_PER_SYNC, len(self._alerts)))]
        return {"protocol": PROTOCOL, "version": __version__, "host": self.sup.host[:64], "wait": wait and not alerts,
                "instances": rows(self.sup), "lines": self._lines(),
                "results": list(self._results.values()), "alerts": alerts}

    def _requeue(self, body: Dict[str, Any]) -> None:
        """What did not get through is sent with the next request (lines are not: the main
        has the newest ones with the next request anyway, and a console is not a ledger)."""
        for alert in reversed(body.get("alerts", [])):
            self._alerts.appendleft(alert)

    def _ack(self, raw: Any) -> None:
        for key in raw if isinstance(raw, list) else []:
            if isinstance(key, str):
                self._results.pop(key, None)

    async def _run_commands(self, raw: Any) -> None:
        for item in raw[:20] if isinstance(raw, list) else []:
            key = item.get("id") if isinstance(item, dict) else None
            if not isinstance(key, str) or not _COMMAND_ID.match(key):
                continue
            if key in self._done:
                continue        # done before; its answer is on its way (or arrived meanwhile)
            self._done.append(key)
            try:
                command = clean_command(item)
                await self.execute(command)
                result = {"id": key, "ok": True, "error": ""}
            except Refused as exc:
                result = {"id": key, "ok": False, "error": str(exc)}
            except Exception as exc:
                log.exception("a command of the main failed")
                result = {"id": key, "ok": False, "error": "failed: %s" % type(exc).__name__}
            self._results[key] = result
            while len(self._results) > 50:
                self._results.popitem(last=False)

    async def execute(self, command: Dict[str, Any]) -> None:
        """Do what the main asked. Refused when it cannot be done here."""
        from .instance import Refused as InstanceRefused

        sup = self.sup
        action = command["action"]
        ident = command.get("instance")
        target = None
        if ident:
            target = sup.instances.get(ident)
            if target is None or target._stop:
                raise Refused(404, "That account is not on this node (any more).")
        targets = [target] if target is not None else list(sup.instances.values())
        log.info("the main asked for: %s%s", action, " (%s)" % target.label if target is not None else "")
        try:
            if action == "restart":
                for instance in targets:
                    instance.request_restart("manual")
            elif action == "update":
                for instance in targets:
                    instance.request_update()
            elif action == "resume":
                for instance in targets:
                    instance.request_resume()
            elif action == "pause":
                for instance in targets:
                    instance.request_pause(command.get("seconds"))
            elif action == "send":
                if target is None or not target.write_input(command["text"]):
                    raise Refused(409, "TPM is not running right now.")
            elif action == "account-add":
                self._add_account(command["name"])
            elif action == "account-remove":
                assert target is not None
                await sup.remove_account(target)
            elif action == "self-update":
                await sup.check_self_update(force=True)
                sup.start_self_update()
        except InstanceRefused as exc:
            raise Refused(409, str(exc)) from None

    def _add_account(self, name: str) -> None:
        """One more account on this node; on a node without any yet, its first."""
        sup = self.sup
        primary = sup.primary
        # the same test as Supervisor.add_account: no config yet is not a config that is broken
        unreadable = bool(primary.tpm_config_error) and accounts.has_main(sup.paths)
        if primary.id == accounts.MAIN and not primary.expected and not unreadable and not sup.settings["command"]:
            tpmconfig.update(primary.paths.tpm_config, {"igns": [name]})
            sup.reload_config()
            primary.request_restart("reload")      # what the dashboard's own set-up does
            log.info("the main set up the first account here: %s", name)
            return
        sup.add_account(name, primary if primary.expected else None)


def rows(sup: Any) -> List[Dict[str, Any]]:
    """Every account of this server in short, as a node reports it (see clean_rows)."""
    today = time.strftime("%Y-%m-%d")
    found = []
    for instance in list(sup.instances.values())[:MAX_ROWS]:
        try:
            status = instance.status()
            profit = instance.flips.profit_view()
            day = instance.flips.days.get(today) or {}
            cofl = status["cofl"]
            logins = [entry for entry in cofl.get("logins") or [] if isinstance(entry, dict)]
            faces = [name for name in instance.names if tpmconfig.IGN_RE.match(name)]
            found.append({
                "id": instance.id, "label": instance.label, "head": faces[0] if faces else "",
                "state": status["state"], "detail": status["detail"], "running": status["tpm_pid"] is not None,
                "online_since": status["online_since"], "next_restart_at": status["next_restart_at"],
                "paused": status["paused"], "paused_until": status["paused_until"],
                "halted_reason": status["halted_reason"], "problems": status["problems"],
                "tpm_version": status["tpm_version"], "login": status["login"],
                "cofl": {"connected": cofl.get("connected"), "linked": cofl.get("linked"), "tier": cofl.get("tier"),
                         "link": logins[-1].get("url") if logins else ""},
                "money": status["money"],
                "today": {key: day.get(key, 0) for key in ("bought", "sold", "spent", "earned")},
                "profit": {key: (profit.get(key) or {}).get("profit", 0) for key in ("today", "week", "month")},
                "flipping": bool(status.get("flipping")),
                "locations": instance.locations(),
            })
        except Exception:       # one account that cannot say how it is must not silence the others
            log.debug("could not describe %s for the main", instance.id, exc_info=True)
    return found

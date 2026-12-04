"""Understanding what TPM prints.

TPM tells us what is going on only through its console output. The patterns
here were taken from the TPM-rewrite source (logger.js, bot.js, AhBot.js,
index.js, CoflWs.js) and the Microsoft sign-in library it bundles.
"""

from __future__ import annotations

import re
from typing import Optional

# -- cleaning ---------------------------------------------------------------

_ANSI = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"          # CSI ... (colours, cursor movement)
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?"  # OSC ... (window title, clipboard)
    r"|\x1b[PX^_][^\x1b]*(?:\x1b\\)?"   # DCS / SOS / PM / APC strings
    r"|\x1b[@-Z\\-_]"                   # two-character escapes
    r"|\x1b"                            # anything left over
)
_SGR = re.compile(r"\x1b\[[0-9;]*m")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\x80-\x9f]")
_PROMPT = re.compile(r"^(?:> ?)+")


def strip_ansi(text: str) -> str:
    return _ANSI.sub("", text)


def clean_line(raw: str) -> str:
    """Plain text of one console line: no colours, no control characters, no prompt."""
    if "\r" in raw:
        raw = raw.rstrip("\r").rsplit("\r", 1)[-1]
    text = _CONTROL.sub("", strip_ansi(raw)).replace("\t", " ")
    return _PROMPT.sub("", text).rstrip()


def safe_for_terminal(raw: str) -> str:
    """Keep colours but drop every other escape sequence.

    TPM prints chat lines written by other players. Letting arbitrary escape
    sequences through to someone's terminal would allow those players to move
    the cursor, change the window title or write to the clipboard.
    """
    out = []
    pos = 0
    for match in _ANSI.finditer(raw):
        out.append(_CONTROL.sub("", raw[pos:match.start()]))
        if _SGR.fullmatch(match.group(0)):
            out.append(match.group(0))
        pos = match.end()
    out.append(_CONTROL.sub("", raw[pos:]))
    return "".join(out)


# -- events -----------------------------------------------------------------

LOGIN_ATTEMPT = "login-attempt"
LOGGED_IN = "logged-in"
KICKED = "kicked"
MSA_CODE = "msa-code"
MSA_SIGNED_IN = "msa-signed-in"
CRASH_ERROR = "crash-error"
IGN_PROMPT = "ign-prompt"
COFL_NOT_LINKED = "cofl-not-linked"
NOT_OWNED = "not-owned"

KICK_GENERIC = "generic"
KICK_BANNED = "banned"
KICK_OTHER_LOCATION = "other-location"

# Every pattern is anchored to the start of the line on purpose. TPM also prints
# chat written by other players ("Name: text", "[Chat] Name: text"), and those
# lines always start with the sender. Anchoring means nobody can fake a kick,
# a crash or - worst of all - a Microsoft sign-in code by typing it in chat.
_RE_LOGIN_ATTEMPT = re.compile(r"^Trying to log into ([A-Za-z0-9_]{1,16})$")
_RE_LOGGED_IN = re.compile(r"^([A-Za-z0-9_]{1,16}) logged in!$")
_RE_KICKED = re.compile(r"^\[TPM\] ([A-Za-z0-9_]{1,16}) kicked because (.*?)(?:\s*:\()?$")
_RE_MSA_CODE = re.compile(
    r"^To sign in, use a web browser to open the page https://(?:www\.)?microsoft\.com/\S*"
    r" and (?:use|enter) the code ([A-Z0-9]{6,12})(?: |\.|$)"
)
_RE_CRASH = re.compile(r"^There was an error:\s*(.*)$")
_RE_BANNED = re.compile(r"\bbann?ed\b|\bban\b|blacklist", re.IGNORECASE)
_RE_OTHER_LOCATION = re.compile(r"another location|logged in from|logged into this account", re.IGNORECASE)

IGN_PROMPT_TEXT = "What's your minecraft name"
_COFL_NOT_LINKED_TEXT = "Until you do you are using the free version"

# The line the sign-in library prints immediately before the code line.
MSA_INTRO = "[msa] First time signing in. Please authenticate now:"
# Always link to Microsoft's own page; never trust a URL taken from the output.
MSA_PAGE = "https://www.microsoft.com/link"
# Microsoft device codes are valid for 15 minutes.
MSA_CODE_LIFETIME = 900


class Event:
    __slots__ = ("kind", "ign", "text", "code", "url", "kick")

    def __init__(self, kind: str, *, ign: str = "", text: str = "", code: str = "",
                 url: str = "", kick: str = ""):
        self.kind = kind
        self.ign = ign
        self.text = text
        self.code = code
        self.url = url
        self.kick = kick

    def __repr__(self) -> str:
        fields = ", ".join(
            "%s=%r" % (name, getattr(self, name))
            for name in self.__slots__ if getattr(self, name)
        )
        return "Event(%s)" % fields


def classify_kick(reason: str) -> str:
    if _RE_BANNED.search(reason):
        return KICK_BANNED
    if _RE_OTHER_LOCATION.search(reason):
        return KICK_OTHER_LOCATION
    return KICK_GENERIC


def detect(line: str) -> Optional[Event]:
    """Map one cleaned console line to an event (or None).

    The caller decides whether an event is believable in the current
    situation (see Supervisor._on_line); this function only recognises shapes.
    """
    if not line:
        return None

    match = _RE_LOGGED_IN.match(line)
    if match:
        return Event(LOGGED_IN, ign=match.group(1))

    match = _RE_KICKED.match(line)
    if match:
        reason = match.group(2).strip() or "no reason given"
        return Event(KICKED, ign=match.group(1), text=reason, kick=classify_kick(reason))

    match = _RE_MSA_CODE.match(line)
    if match:
        return Event(MSA_CODE, code=match.group(1), url=MSA_PAGE)

    if line.startswith("[msa] Signed in"):
        return Event(MSA_SIGNED_IN)

    match = _RE_LOGIN_ATTEMPT.match(line)
    if match:
        return Event(LOGIN_ATTEMPT, ign=match.group(1))

    match = _RE_CRASH.match(line)
    if match:
        return Event(CRASH_ERROR, text=match.group(1).strip())

    if line.startswith(IGN_PROMPT_TEXT):
        return Event(IGN_PROMPT)

    if _COFL_NOT_LINKED_TEXT in line:
        return Event(COFL_NOT_LINKED)

    if line.startswith("Please verify that the account") or line.startswith(
        "Failed to obtain profile data"
    ):
        return Event(NOT_OWNED, text=line)

    return None

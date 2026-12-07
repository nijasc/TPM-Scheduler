"""The Discord messages: one small builder per event.

Everything that came out of TPM's console (kick reasons, error text, log
lines) is untrusted: other players can influence it. Such text is only ever
placed inside code blocks, where Discord renders neither links nor mentions.
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import APP_NAME, __version__
from .durations import format_duration

GREEN = 0x57F287
BLURPLE = 0x5865F2
YELLOW = 0xFEE75C
ORANGE = 0xE67E22
RED = 0xED4245
GREY = 0x99AAB5

_IGN = re.compile(r"^[A-Za-z0-9_]{1,16}\Z")

# Discord limits
_TITLE = 256
_DESCRIPTION = 4096
_FIELD_NAME = 256
_FIELD_VALUE = 1024
_FOOTER = 2048
_TOTAL = 6000


class Context:
    """Facts shared by every message."""

    def __init__(self, host: str = "", igns: Sequence[str] = (), tpm_version: str = ""):
        self.host = host
        self.igns = [name for name in igns if _IGN.match(name)]
        self.tpm_version = tpm_version

    @property
    def who(self) -> str:
        if not self.igns:
            return "TPM"
        if len(self.igns) == 1:
            return inline(self.igns[0])
        return ", ".join(inline(name) for name in self.igns[:5]) + (
            " +%d" % (len(self.igns) - 5) if len(self.igns) > 5 else ""
        )

    @property
    def head(self) -> Optional[str]:
        if len(self.igns) == 1:
            return "https://mc-heads.net/head/%s" % self.igns[0]
        return None


class Message:
    def __init__(self, embed: Dict[str, Any], ping: bool = False):
        self.embed = embed
        self.ping = ping


# -- text helpers -----------------------------------------------------------


def clip(text: str, limit: int) -> str:
    text = str(text)
    return text if len(text) <= limit else text[: max(0, limit - 1)] + "…"


def inline(text: str) -> str:
    """Untrusted text as inline code."""
    cleaned = str(text).replace("`", "'").replace("\n", " ").strip()
    return "`%s`" % (clip(cleaned, 200) or " ")


def block(text: str, limit: int = 900, *, keep: str = "end") -> str:
    """Untrusted text as a code block that cannot be broken out of."""
    cleaned = str(text).replace("```", "'''").replace("\r", "").strip("\n")
    if len(cleaned) > limit:
        cleaned = ("…" + cleaned[-(limit - 1):]) if keep == "end" else (cleaned[: limit - 1] + "…")
    return "```\n%s\n```" % (cleaned or " ")


def relative(timestamp: float) -> str:
    return "<t:%d:R>" % int(timestamp)


def clock(timestamp: float) -> str:
    return "<t:%d:t>" % int(timestamp)


def _embed(
    ctx: Context,
    title: str,
    description: str,
    color: int,
    fields: Sequence[Tuple[str, str, bool]] = (),
    *,
    thumbnail: bool = True,
) -> Dict[str, Any]:
    footer = "%s %s" % (APP_NAME, __version__)
    if ctx.host:
        footer += " · " + ctx.host
    embed: Dict[str, Any] = {
        "title": clip(title, _TITLE),
        "description": clip(description, _DESCRIPTION),
        "color": color,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "footer": {"text": clip(footer, _FOOTER)},
    }
    if thumbnail and ctx.head:
        embed["thumbnail"] = {"url": ctx.head}
    out_fields: List[Dict[str, Any]] = []
    budget = _TOTAL - len(embed["title"]) - len(embed["description"]) - len(embed["footer"]["text"])
    for name, value, is_inline in list(fields)[:25]:
        name = clip(name, _FIELD_NAME)
        value = clip(value, _FIELD_VALUE)
        if not value or len(name) + len(value) > budget:
            continue
        budget -= len(name) + len(value)
        out_fields.append({"name": name, "value": value, "inline": bool(is_inline)})
    if out_fields:
        embed["fields"] = out_fields
    return embed


def _next_restart_field(next_restart_at: Optional[float]) -> List[Tuple[str, str, bool]]:
    if not next_restart_at:
        return [("Planned restart", "off", True)]
    return [("Planned restart", "%s (%s)" % (relative(next_restart_at), clock(next_restart_at)), True)]


# -- the messages -----------------------------------------------------------


def online(ctx: Context, *, startup: float, next_restart_at: Optional[float],
           recovered_from: str = "", downtime: Optional[float] = None) -> Message:
    if recovered_from:
        title = "🟢 Back online"
        text = "%s is flipping again after %s." % (ctx.who, recovered_from)
    else:
        title = "🟢 Online"
        text = "%s is logged in and flipping." % ctx.who
    fields: List[Tuple[str, str, bool]] = []
    if ctx.tpm_version:
        fields.append(("TPM", ctx.tpm_version, True))
    if downtime is not None and recovered_from:
        fields.append(("Downtime", format_duration(downtime), True))
    else:
        fields.append(("Login took", format_duration(startup), True))
    fields += _next_restart_field(next_restart_at)
    return Message(_embed(ctx, title, text, GREEN, fields))


def restarting(ctx: Context, *, uptime: float, why: str = "planned") -> Message:
    if why == "manual":
        title, text = "🔄 Restarting", "Restart requested from the command line."
    elif why == "update":
        title, text = "🔄 Restarting", "Restarting to apply new settings."
    else:
        title = "🔄 Planned restart"
        text = "Restarting TPM after %s of uptime…" % format_duration(uptime)
    return Message(_embed(ctx, title, text, BLURPLE))


def restarted(ctx: Context, *, downtime: float, next_restart_at: Optional[float]) -> Message:
    text = "%s is flipping again." % ctx.who
    fields: List[Tuple[str, str, bool]] = [("Downtime", format_duration(downtime), True)]
    if ctx.tpm_version:
        fields.append(("TPM", ctx.tpm_version, True))
    fields += _next_restart_field(next_restart_at)
    return Message(_embed(ctx, "🔄 Restarted", text, GREEN, fields))


def crashed(ctx: Context, *, how: str, uptime: float, error: str, tail: str,
            retry_in: float, attempt: int) -> Message:
    text = "TPM %s after %s.\nStarting it again %s (attempt %d)." % (
        how, format_duration(uptime, off="0s"), _in(retry_in), attempt)
    fields: List[Tuple[str, str, bool]] = []
    if error:
        fields.append(("Error", block(error, 600, keep="start"), False))
    if tail:
        fields.append(("Last output", block(tail, 950), False))
    return Message(_embed(ctx, "💥 TPM crashed", text, RED, fields))


def crash_loop(ctx: Context, *, failures: int, retry_every: float) -> Message:
    text = (
        "TPM has failed **%d times in a row**. I will keep trying every %s, "
        "but this probably needs you.\nLook at it with `nijasc-tpm console` or `nijasc-tpm logs`."
        % (failures, format_duration(retry_every))
    )
    return Message(_embed(ctx, "🚨 TPM keeps failing", text, RED), ping=True)


def kicked(ctx: Context, *, ign: str, reason: str, retry_in: float) -> Message:
    text = "%s was kicked from Hypixel. Reconnecting %s." % (inline(ign), _in(retry_in))
    return Message(_embed(ctx, "👢 Kicked", text, ORANGE, [("Reason", block(reason, 600, keep="start"), False)]))


def other_location(ctx: Context, *, ign: str, wait: float) -> Message:
    text = (
        "Someone logged into %s from another place, so the bot was kicked.\n"
        "Staying offline for **%s** so it does not kick you back.\n"
        "Need longer? `nijasc-tpm pause 2h` · Back early? `nijasc-tpm resume`"
        % (inline(ign), format_duration(wait, off="0s"))
    )
    return Message(_embed(ctx, "👤 Account in use elsewhere", text, YELLOW))


def ban_suspected(ctx: Context, *, ign: str, reason: str, retry_in: float) -> Message:
    text = (
        "%s was kicked and the reason mentions a ban. Trying once more %s to confirm."
        % (inline(ign), _in(retry_in))
    )
    return Message(
        _embed(ctx, "⚠️ Kicked — possible ban", text, RED, [("Reason", block(reason, 600, keep="start"), False)]),
        ping=True,
    )


def halted(ctx: Context, *, why: str, detail: str = "") -> Message:
    text = "%s\nAutomatic restarts are **stopped** until you run `nijasc-tpm resume`." % why
    fields = [("Details", block(detail, 800), False)] if detail else []
    return Message(_embed(ctx, "⛔ Stopped — needs you", text, RED, fields), ping=True)


def outdated(ctx: Context, *, needs: str, tpm_version: str, auto: bool, check_every: float) -> Message:
    wanted = "Minecraft %s or later" % re.sub(r"[^0-9.]", "", needs)[:16] if needs else "a newer Minecraft version"
    which = "TPM %s" % re.sub(r"[^0-9A-Za-z. ]", "", tpm_version)[:24] if tpm_version else "This TPM"
    text = (
        "Hypixel now requires **%s** to play SkyBlock. %s connects with an older version, "
        "so it is sent back to the lobby every time.\n\n"
        "TPM is **stopped**: restarting it cannot fix this, only a TPM that supports the new version can.\n"
        % (wanted, which)
    )
    if auto:
        text += ("nijasc-tpm looks for a new TPM release every %s and starts it by itself.\n"
                 % format_duration(check_every))
    else:
        text += "Automatic TPM updates are off here, so update TPM yourself when a new one is out.\n"
    text += "-# `nijasc-tpm resume` tries again right away."
    return Message(_embed(ctx, "📦 TPM is too old for Hypixel", text, RED), ping=True)


def login_required(ctx: Context, *, code: str, expires_at: float) -> Message:
    safe_code = re.sub(r"[^A-Z0-9]", "", code)[:12]
    text = (
        "TPM needs you to sign in with Microsoft.\n\n"
        "**1.** Open **https://www.microsoft.com/link**\n"
        "**2.** Enter this code:\n# `%s`\n"
        "**3.** Sign in with the Microsoft account that owns %s.\n\n"
        "The code expires %s. A fresh one is posted here if it runs out.\n"
        "-# Only enter a code you were expecting, and only on microsoft.com."
        % (safe_code, ctx.who if ctx.igns else "the Minecraft account", relative(expires_at))
    )
    return Message(_embed(ctx, "🔐 Microsoft sign-in needed", text, YELLOW), ping=True)


def login_done(ctx: Context) -> Message:
    return Message(_embed(ctx, "🔓 Signed in", "Microsoft sign-in completed for %s." % ctx.who, GREEN))


def startup_timeout(ctx: Context, *, waited: float, retry_in: float, attempt: int,
                    tail: str, repeated: bool) -> Message:
    text = "TPM did not log in within %s. Starting it again %s (attempt %d)." % (
        format_duration(waited), _in(retry_in), attempt)
    if repeated:
        text += (
            "\nThis keeps happening. Hypixel may be down, or the account may be banned "
            "(TPM shows nothing when a login is refused)."
        )
    fields = [("Last output", block(tail, 950), False)] if tail else []
    return Message(_embed(ctx, "⌛ Login is taking too long", text, ORANGE, fields), ping=repeated)


def stalled(ctx: Context, *, silent_for: float) -> Message:
    text = "TPM has not printed anything for %s, so it looks frozen. Restarting it now." % (
        format_duration(silent_for))
    return Message(_embed(ctx, "🧊 TPM looked frozen", text, ORANGE))


def not_flipping(ctx: Context, *, idle_for: float, again_after: float) -> Message:
    text = ("TPM was online but could not flip for %s: not on its island, or not connected to Coflnet. "
            "Restarting it now. If that does not help, it is tried again at most every %s." % (
                format_duration(idle_for), format_duration(again_after)))
    return Message(_embed(ctx, "💤 TPM was not flipping", text, ORANGE))


def memory_high(ctx: Context, *, held: int, limit: int, uptime: float) -> Message:
    text = ("TPM held {:,} MB of memory after {} of running; the limit is {:,} MB. Memory that only grows is "
            "given back by a restart. Restarting it now.").format(held, format_duration(uptime), limit)
    return Message(_embed(ctx, "📈 TPM used a lot of memory", text, ORANGE))


def updated(ctx: Context, *, old: str, new: str) -> Message:
    text = "Downloaded TPM **%s**%s." % (new, " (was %s)" % old if old else "")
    return Message(_embed(ctx, "⬆️ TPM updated", text, BLURPLE, thumbnail=False))


def download_failed(ctx: Context, *, error: str, retry_in: float) -> Message:
    text = "Could not download TPM, and there is no copy to run yet. Trying again %s." % _in(retry_in)
    return Message(_embed(ctx, "📡 Download failed", text, RED, [("Error", block(error, 600, keep="start"), False)],
                          thumbnail=False))


def paused(ctx: Context, *, until: Optional[float]) -> Message:
    if until:
        text = "TPM is stopped and will start again %s (%s)." % (relative(until), clock(until))
    else:
        text = "TPM is stopped until you run `nijasc-tpm resume`."
    return Message(_embed(ctx, "⏸️ Paused", text, GREY))


def stopped(ctx: Context, *, ran_for: float, planned: int, crashes: int, kicks: int) -> Message:
    text = "The scheduler was stopped; TPM is no longer running."
    fields = [
        ("Ran for", format_duration(ran_for, off="0s"), True),
        ("Planned restarts", str(planned), True),
        ("Crashes / kicks", "%d / %d" % (crashes, kicks), True),
    ]
    return Message(_embed(ctx, "🛑 Stopped", text, GREY, fields))


def cofl_not_linked(ctx: Context) -> Message:
    text = (
        "Coflnet says this account is **not linked**, so TPM is using the free flip finder "
        "(fewer, slower flips, settings not saved).\n"
        "Link it on the dashboard (Overview > Coflnet), or follow Coflnet's link in `nijasc-tpm console`."
    )
    return Message(_embed(ctx, "🟡 Coflnet account not linked", text, YELLOW))


def liquidation_finished(ctx: Context, reason: str, purse: int, before: Optional[int]) -> Message:
    text = "The purses hold what was wanted." if reason == "target" else "Everything is sold."
    text += "\n**%s coins** in the purse" % format(int(purse), ",")
    if before is not None and purse >= before:
        text += " (%s more than at the start)" % format(int(purse - before), ",")
    text += ".\nThe accounts are on hold and buy nothing until you press *Flip again* on the dashboard (Liquidate)."
    return Message(_embed(ctx, "💰 Liquidation finished", text, GREEN, thumbnail=False))


def dashboard(ctx: Context, *, url: str, temporary: bool) -> Message:
    safe = url if re.match(r"^https://[A-Za-z0-9.-]{4,253}\Z", url) else ""
    text = "The web dashboard is reachable at\n**%s**" % (safe or "(address unavailable)")
    if temporary:
        text += "\n-# This is a temporary address: it changes whenever the tunnel restarts."
    return Message(_embed(ctx, "🌐 Dashboard", text, BLURPLE, thumbnail=False))


def node_silent(ctx: Context, *, name: str, since: Optional[float]) -> Message:
    text = "The node %s has stopped reporting to this server" % inline(name)
    text += " (last heard of %s)." % relative(since) if since else "."
    text += ("\nIts bots may well go on flipping: only the dashboard has lost sight of them. "
             "If the server is down, so are they.")
    return Message(_embed(ctx, "📡 A node is not reporting", text, ORANGE, thumbnail=False), ping=True)


def node_back(ctx: Context, *, name: str) -> Message:
    text = "The node %s reports to this server again." % inline(name)
    return Message(_embed(ctx, "📡 Node is back", text, GREEN, thumbnail=False))


def test(ctx: Context) -> Message:
    text = "Notifications from **%s** will show up here." % APP_NAME
    if ctx.igns:
        text += "\nWatching %s." % ctx.who
    return Message(_embed(ctx, "✅ Webhook works", text, GREEN))


def _in(seconds: float) -> str:
    if seconds < 1:
        return "now"
    return "in %s" % format_duration(seconds)

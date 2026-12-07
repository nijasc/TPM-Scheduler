"""This tool's own settings (``nijasc-tpm.json``)."""

from __future__ import annotations

import json
import os
import re
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import REPO_URL
from .durations import DurationError, format_duration, parse_duration
from .fsutil import atomic_write
from .webhook import validate_webhook_url


class SettingError(ValueError):
    pass


class Spec:
    def __init__(self, default: Any, kind: str, help: str, *, allow_off: bool = True,
                 minimum: float = 0.0, maximum: float = 3650.0,
                 choices: Tuple[str, ...] = (), web: bool = True):
        self.default = default
        self.kind = kind
        self.help = help
        self.allow_off = allow_off
        self.minimum = minimum
        self.maximum = maximum
        self.choices = choices
        # False = can only be changed from the command line, never from the dashboard.
        self.web = web


SPECS: "OrderedDict[str, Spec]" = OrderedDict(
    [
        # Six hours, not one (the default until 2.25): a planned restart costs about a minute of
        # flipping, and what it was there for is watched for by itself (a TPM that says nothing,
        # one that cannot flip, one whose memory grows).
        ("restart_every", Spec("6h", "duration",
            "Planned restart of TPM. 'off' disables planned restarts.", minimum=60)),
        ("auto_update", Spec(True, "bool",
            "Download new TPM releases automatically before each start.")),
        ("check_for_updates", Spec(True, "bool",
            "Look for new versions of nijasc-tpm itself and offer them on the dashboard.")),
        ("network_checks", Spec(True, "bool",
            "Measure the connection to Hypixel and Coflnet for the dashboard's Network tab: one "
            "small check every 30 seconds, and Coflnet's own figures every 10 minutes.")),
        ("upkeep", Spec(True, "bool",
            "Keep the auction house in order: after every start and every quarter of an hour the bot "
            "claims what it bid on, collects sold auctions, lists expired ones again, and lists what "
            "it bought and did not get to list.")),
        ("public_report", Spec(False, "bool",
            "Serve a report at /public that needs no login: what the bots earned, as numbers and "
            "charts, without account names. Anybody who can reach the dashboard's address can open it.")),
        ("screenshot_every", Spec("15m", "duration",
            "Keep a picture of what the bot sees this often, for the dashboard's library. "
            "'off': only when you press the button.", minimum=60)),
        ("notifications", Spec(True, "bool",
            "Send Discord messages about restarts, crashes, kicks and sign-ins.")),
        ("webhook_url", Spec("", "webhook",
            "Discord webhook for those messages. Empty = use the webhook from TPM's config.json5.")),
        ("webhook_username", Spec("nijasc-tpm", "name",
            "Name shown on the Discord messages.")),
        ("webhook_avatar_url", Spec("", "url",
            "Picture shown on the Discord messages. Empty = the webhook's own picture.")),
        ("ping_on_alert", Spec(True, "bool",
            "Mention you (discordID from config.json5) when something needs your attention.")),
        ("notify_scheduled_restarts", Spec(True, "bool",
            "Post a message for every planned restart. Problems are always reported.")),
        ("startup_timeout", Spec("5m", "duration",
            "Restart TPM if it has not logged in after this long. 'off' disables.", minimum=30)),
        ("stall_timeout", Spec("20m", "duration",
            "Restart TPM if it prints nothing for this long while online. 'off' disables.",
            minimum=60)),
        ("idle_timeout", Spec("15m", "duration",
            "Restart TPM if it is online but cannot flip for this long: not on its island, or not "
            "connected to Coflnet. At most once an hour. 'off' disables.", minimum=120)),
        ("memory_limit", Spec(1500, "int",
            "Restart TPM when it holds more memory than this, in MB, or more than half of this "
            "machine's memory, whichever is less. Looked at once TPM has run for an hour. "
            "0 = no limit.", minimum=0, maximum=1000000)),
        ("kick_restart_delay", Spec("1m", "duration",
            "How long to wait before reconnecting after a kick.")),
        ("other_location_delay", Spec("10m", "duration",
            "How long to stay offline when someone logs into the account elsewhere.")),
        ("max_backoff", Spec("5m", "duration",
            "Longest pause between restart attempts when TPM keeps crashing.",
            allow_off=False, minimum=5)),
        ("stop_timeout", Spec("10s", "duration",
            "How long TPM gets to exit before it is killed.", allow_off=False, minimum=1)),
        ("tpm_log_retention_days", Spec(7, "int",
            "Delete TPM's dated log files after this many days. 0 keeps them forever.")),
        ("command", Spec("", "command",
            "Advanced: run this shell command instead of the managed TPM program.", web=False)),
        ("web_enabled", Spec(False, "bool",
            "Serve the web dashboard (set a password with: nijasc-tpm web password).", web=False)),
        ("web_port", Spec(8717, "int",
            "Port of the web dashboard.", minimum=1024, maximum=65535, web=False)),
        ("web_bind", Spec("127.0.0.1", "choice",
            "Address the dashboard listens on. 127.0.0.1 = this machine only (use a tunnel to "
            "reach it); 0.0.0.0 = everyone who can reach this machine, without encryption.",
            choices=("127.0.0.1", "0.0.0.0"), web=False)),
        ("tunnel", Spec("off", "choice",
            "Cloudflare Tunnel for the dashboard: off, quick (random link), domain (your own "
            "domain) or token (tunnel made in the Cloudflare dashboard).",
            choices=("off", "quick", "domain", "token"), web=False)),
        ("tunnel_hostname", Spec("", "hostname",
            "Public address of the dashboard when it is served on your own domain.", web=False)),
        ("node_url", Spec("", "node_url",
            "Address other servers (nodes) reach this one at, when it is the main. Empty = the "
            "dashboard's own domain. http:// only to an address of a private network.", web=False)),
    ]
)

_HOSTNAME = re.compile(
    r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}\Z")

_DURATION_KEYS = [key for key, spec in SPECS.items() if spec.kind == "duration"]
_TRUE = {"true", "yes", "y", "on", "1", "enable", "enabled"}
_FALSE = {"false", "no", "n", "off", "0", "disable", "disabled"}
_NOTE_KEY = "//"
_NOTE = "Settings for nijasc-tpm. Docs: %s#settings  Apply changes with: nijasc-tpm restart" % REPO_URL
# Which defaults a settings file was written with. Every setting is written into the file,
# also the ones nobody chose, so a default that changes would never reach an installation
# that exists. A file without this entry is from before the number was kept (the first set
# of defaults); see adopt_new_defaults().
_DEFAULTS_KEY = "_defaults"
DEFAULTS = 2
# A default that changed: the setting -> (what it was, in seconds; what it is now).
_CHANGED_DEFAULTS = {"restart_every": (3600.0, "6h")}


def normalize(key: str, value: Any) -> Any:
    """Validate one setting and return the value to store. Raises SettingError."""
    spec = SPECS.get(key)
    if spec is None:
        raise SettingError("unknown setting '%s'" % key)
    kind = spec.kind
    if kind == "duration":
        try:
            seconds = parse_duration(value, allow_off=spec.allow_off)
        except DurationError as exc:
            raise SettingError("%s: %s" % (key, exc)) from None
        # The test-suite needs second-long cycles; real installs keep the minimums.
        minimum = 0.0 if os.environ.get("NIJASC_TPM_TEST_MODE") == "1" else spec.minimum
        if seconds and seconds < minimum:
            raise SettingError(
                "%s: must be at least %s%s" % (
                    key, format_duration(spec.minimum), " (or off)" if spec.allow_off else "")
            )
        if isinstance(value, str):
            return value.strip().lower()
        return "off" if seconds == 0 else format_duration(seconds).replace(" ", "")
    if kind == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            word = value.strip().lower()
            if word in _TRUE:
                return True
            if word in _FALSE:
                return False
        raise SettingError("%s: expected true or false" % key)
    if kind == "int":
        if isinstance(value, bool):
            raise SettingError("%s: expected a whole number" % key)
        try:
            number = int(str(value).strip()) if not isinstance(value, int) else value
        except ValueError:
            raise SettingError("%s: expected a whole number" % key) from None
        if number < spec.minimum or number > spec.maximum:
            raise SettingError("%s: must be between %d and %d" % (key, spec.minimum, spec.maximum))
        return number
    if not isinstance(value, str):
        raise SettingError("%s: expected text" % key)
    text = value.strip()
    if kind == "webhook":
        if not text:
            return ""
        try:
            return validate_webhook_url(text)
        except ValueError as exc:
            raise SettingError("%s: %s" % (key, exc)) from None
    if kind == "url":
        if not text:
            return ""
        if not text.startswith("https://") or any(c.isspace() for c in text) or len(text) > 500:
            raise SettingError("%s: expected an https:// address" % key)
        return text
    if kind == "node_url":
        if not text:
            return ""
        from .nodes import NodeError, check_main_url

        try:
            return check_main_url(text)
        except NodeError as exc:
            raise SettingError("%s: %s" % (key, exc)) from None
    if kind == "name":
        if not text:
            return spec.default
        if len(text) > 80 or any(ord(c) < 32 for c in text):
            raise SettingError("%s: must be 1 to 80 characters" % key)
        return text
    if kind == "command":
        if "\0" in text or "\n" in text or "\r" in text:
            raise SettingError("%s: must be a single line" % key)
        return text
    if kind == "choice":
        word = text.lower()
        if word not in spec.choices:
            raise SettingError("%s: must be one of %s" % (key, ", ".join(spec.choices)))
        return word
    if kind == "hostname":
        if not text:
            return ""
        host = text.lower().rstrip(".")
        for prefix in ("https://", "http://"):
            if host.startswith(prefix):
                host = host[len(prefix):]
        host = host.split("/", 1)[0]
        if not _HOSTNAME.match(host):
            raise SettingError("%s: expected a name like tpm.example.com" % key)
        return host
    return text


class Settings:
    """Validated settings with durations available in seconds."""

    def __init__(self, values: Optional[Dict[str, Any]] = None):
        self.values: Dict[str, Any] = {key: spec.default for key, spec in SPECS.items()}
        if values:
            self.values.update(values)

    def __getitem__(self, key: str) -> Any:
        return self.values[key]

    def seconds(self, key: str) -> float:
        try:
            return parse_duration(self.values[key])
        except DurationError:
            return parse_duration(SPECS[key].default)

    # Convenience accessors used by the supervisor.
    @property
    def restart_every(self) -> float:
        return self.seconds("restart_every")

    @property
    def startup_timeout(self) -> float:
        return self.seconds("startup_timeout")

    @property
    def stall_timeout(self) -> float:
        return self.seconds("stall_timeout")

    @property
    def idle_timeout(self) -> float:
        return self.seconds("idle_timeout")

    @property
    def kick_restart_delay(self) -> float:
        return self.seconds("kick_restart_delay")

    @property
    def other_location_delay(self) -> float:
        return self.seconds("other_location_delay")

    @property
    def max_backoff(self) -> float:
        return max(5.0, self.seconds("max_backoff"))

    @property
    def stop_timeout(self) -> float:
        return max(1.0, self.seconds("stop_timeout"))

    def to_dict(self) -> Dict[str, Any]:
        return dict(self.values)


def load(path: Path) -> Tuple[Settings, List[str]]:
    """Read settings. Never raises: bad values fall back to defaults and are reported."""
    problems: List[str] = []
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return Settings(), problems
    except (OSError, UnicodeDecodeError) as exc:
        return Settings(), ["cannot read %s: %s" % (path, exc)]
    try:
        raw = json.loads(text) if text.strip() else {}
    except ValueError as exc:
        return Settings(), ["%s is not valid JSON (%s); using default settings" % (path, exc)]
    if not isinstance(raw, dict):
        return Settings(), ["%s must contain a JSON object; using default settings" % path]

    values: Dict[str, Any] = {}
    for key, value in raw.items():
        if key.startswith("_") or key.startswith("/"):
            continue
        if key not in SPECS:
            problems.append("unknown setting '%s' is ignored" % key)
            continue
        try:
            values[key] = normalize(key, value)
        except SettingError as exc:
            problems.append("%s; using the default (%s)" % (exc, SPECS[key].default))
    return Settings(values), problems


def read_raw(path: Path) -> Dict[str, Any]:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def save(path: Path, values: Dict[str, Any]) -> None:
    """Write settings (validated, in a stable order, private to the owner)."""
    ordered: "OrderedDict[str, Any]" = OrderedDict()
    ordered[_NOTE_KEY] = _NOTE
    ordered[_DEFAULTS_KEY] = DEFAULTS
    for key, spec in SPECS.items():
        ordered[key] = normalize(key, values.get(key, spec.default))
    atomic_write(Path(path), json.dumps(ordered, indent=4, ensure_ascii=False) + "\n", 0o600)


def adopt_new_defaults(path: Path) -> List[str]:
    """Once for an installation that was made by an older version: where its settings file
    still holds a default that has changed since, take the new one. Returns what was
    changed, in words for the log.

    Only what equals the old default is touched, and only this once: the file is marked, and
    a value that is set back afterwards stays. Everything else in the file is left exactly
    as it is, also what is not understood. A file that cannot be read is left alone."""
    raw = read_raw(path)
    if not raw or raw.get(_DEFAULTS_KEY) == DEFAULTS:
        return []
    changed: List[str] = []
    for key, (was, now) in _CHANGED_DEFAULTS.items():
        if key not in raw:
            continue                    # never written down: the default of this version applies anyway
        try:
            current = parse_duration(normalize(key, raw[key]))
        except (SettingError, DurationError):
            continue
        if current == was:
            changed.append("%s is %s now (it was %s, the default of earlier versions). To have it as before: "
                           "nijasc-tpm config set %s %s" % (key, now, format_duration(was), key, format_duration(was)))
            raw[key] = now
    raw[_DEFAULTS_KEY] = DEFAULTS
    try:
        atomic_write(Path(path), json.dumps(raw, indent=4, ensure_ascii=False) + "\n", 0o600)
    except OSError:
        return []                       # not writable: tried again at the next start
    return changed


def update(path: Path, changes: Dict[str, Any]) -> Settings:
    """Apply validated changes on top of what is stored."""
    adopt_new_defaults(path)        # before the file is written anew, and marked as being of this version
    current, _ = load(path)
    values = current.to_dict()
    for key, value in changes.items():
        values[key] = normalize(key, value)
    save(path, values)
    return Settings(values)


def from_legacy(old: Dict[str, Any]) -> Dict[str, Any]:
    """Translate a TPM-Scheduler 1.x ``config.json`` into current settings."""
    result: Dict[str, Any] = {}
    cycle = old.get("cycle_duration")
    if cycle is not None:
        try:
            result["restart_every"] = normalize("restart_every", cycle)
        except SettingError:
            pass
    hook = old.get("webhook_url")
    if isinstance(hook, str) and hook.strip():
        try:
            result["webhook_url"] = normalize("webhook_url", hook)
        except SettingError:
            pass
    command = old.get("command")
    if isinstance(command, str) and command.strip() not in ("", "./TPM-loader-linux"):
        result["command"] = command.strip()
    return result

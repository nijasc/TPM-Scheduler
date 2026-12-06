"""Reading and editing TPM's own ``config.json5``.

TPM rewrites this file from its commented template every time it starts
(merging in whatever values it finds), so we only need to get the *values*
right: the comments come back on TPM's next start.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import json5
from .fsutil import atomic_write

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
IGN_RE = re.compile(r"^[A-Za-z0-9_]{2,16}\Z")
DISCORD_ID_RE = re.compile(r"^\d{17,20}\Z")

_HEADER = (
    "// TPM settings. Edit with: nijasc-tpm config tpm\n"
    "// TPM adds its own explanatory comments to this file the next time it starts.\n"
)


class TPMConfigError(ValueError):
    pass


def read(path: Path) -> Dict[str, Any]:
    """Parse config.json5. Raises TPMConfigError when it is missing or broken."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        raise TPMConfigError("%s does not exist" % path) from None
    except (OSError, UnicodeDecodeError) as exc:
        raise TPMConfigError("cannot read %s: %s" % (path, exc)) from None
    try:
        data = json5.loads(text)
    except json5.JSON5Error as exc:
        raise TPMConfigError("%s has a syntax error: %s" % (Path(path).name, exc)) from None
    except RecursionError:
        raise TPMConfigError("%s is nested too deeply" % Path(path).name) from None
    if not isinstance(data, dict):
        raise TPMConfigError("%s must contain an object ({ … })" % Path(path).name)
    return data


def read_or_empty(path: Path) -> Dict[str, Any]:
    try:
        return read(path)
    except TPMConfigError:
        return {}


def write(path: Path, data: Dict[str, Any]) -> None:
    """Write the values as JSON (valid JSON5), private to the owner."""
    body = json.dumps(data, indent=4, ensure_ascii=False)
    atomic_write(Path(path), _HEADER + body + "\n", 0o600)


def update(path: Path, changes: Dict[str, Any]) -> Dict[str, Any]:
    """Merge ``changes`` into the existing file (created if missing)."""
    path = Path(path)
    data = read(path) if path.exists() else {}
    data.update(changes)
    write(path, data)
    return data


# -- convenient views of the values ------------------------------------------


def igns(config: Dict[str, Any]) -> List[str]:
    """Account names TPM will log into (empty placeholders removed)."""
    value = config.get("igns")
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    # Without anything a terminal would act on: the names are printed by "status", "doctor" and
    # the setup, some of them as root, and the file they come from is one TPM writes too.
    names = [_CONTROL.sub("", item).strip() for item in value if isinstance(item, str)]
    return [name for name in names if name]


def display_name(ign: str) -> str:
    """TPM also accepts a session token in place of a name; never show that."""
    return ign if len(ign) <= 16 else "(token login)"


def discord_id(config: Dict[str, Any]) -> str:
    value = config.get("discordID")
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if isinstance(value, str) and DISCORD_ID_RE.match(value.strip()):
        return value.strip()
    return ""


def webhooks(config: Dict[str, Any]) -> List[str]:
    value = config.get("webhook")
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    found = [_CONTROL.sub("", item).strip() for item in value if isinstance(item, str)]       # an address has no control characters
    return [address for address in found if address]


def session(config: Dict[str, Any]) -> str:
    value = config.get("session")
    return value if isinstance(value, str) else ""


def auto_rotate_accounts(config: Dict[str, Any]) -> List[str]:
    """Accounts with TPM's own flip/rest rotation configured.

    TPM ships a placeholder entry (``"ign": "12r:12f"``); only entries that
    name a configured account actually do anything.
    """
    rotate = config.get("autoRotate")
    if not isinstance(rotate, dict):
        return []
    names = set(igns(config))
    return sorted(
        key for key, value in rotate.items()
        if key in names and isinstance(value, str) and ":" in value
    )


def problems(config: Dict[str, Any]) -> List[str]:
    """Things that will stop TPM from working, in plain words."""
    found: List[str] = []
    names = igns(config)
    if not names:
        found.append("no Minecraft account name is set (igns)")
    for name in names:
        if len(name) <= 16 and not IGN_RE.match(name):
            found.append("'%s' does not look like a Minecraft name" % name)
    raw_id = config.get("discordID")
    if isinstance(raw_id, str) and raw_id.strip() and not DISCORD_ID_RE.match(raw_id.strip()):
        found.append("discordID should be a 17 to 20 digit number")
    return found


def lookup_minecraft_name(name: str) -> Optional[str]:
    """Exact spelling of an existing Minecraft name; None if there is no such account.

    Raises OSError when Mojang cannot be asked.
    """
    found = lookup_minecraft_profile(name)
    return found[0] if found else None


def lookup_minecraft_profile(name: str) -> Optional[Tuple[str, str]]:
    """Exact spelling and id (32 hex digits) of an existing Minecraft account; None if there
    is no such account. Raises OSError when Mojang cannot be asked."""
    if not IGN_RE.match(name):
        return None
    if os.environ.get("NIJASC_TPM_TEST_MODE") == "1":
        return name, hashlib.md5(name.lower().encode("utf-8")).hexdigest()
    from .webhook import USER_AGENT

    request = urllib.request.Request(
        "https://api.mojang.com/users/profiles/minecraft/" + name,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            if response.status == 204:
                return None
            data = json.loads(response.read(100_000).decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        if exc.code in (204, 404):
            return None
        raise OSError("Mojang answered with HTTP %d" % exc.code) from None
    except ValueError:
        raise OSError("Mojang sent an unexpected answer") from None
    found = data.get("name") if isinstance(data, dict) else None
    ident = data.get("id") if isinstance(data, dict) else None
    if not (isinstance(found, str) and IGN_RE.match(found)):
        return None
    ident = ident.replace("-", "").lower() if isinstance(ident, str) else ""
    return found, ident if re.fullmatch(r"[0-9a-f]{32}", ident) else ""


def summary(config: Dict[str, Any]) -> Optional[str]:
    names = [display_name(name) for name in igns(config)]
    return ", ".join(names) if names else None

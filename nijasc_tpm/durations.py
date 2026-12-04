"""Human-friendly durations: "90s", "5m", "1h30m", "2d", "off"."""

from __future__ import annotations

import re
from typing import Optional

_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
_PART = re.compile(r"(\d+(?:\.\d+)?)\s*([smhdw])")
_OFF_WORDS = {"off", "never", "none", "no", "false", "disabled", "0"}

# Anything longer than this is almost certainly a typo ("1000d").
MAX_SECONDS = 365 * 86400


class DurationError(ValueError):
    pass


def parse_duration(value: object, *, allow_off: bool = True) -> float:
    """Return the duration in seconds; 0 means "off".

    Accepts numbers (seconds) and strings such as "45s", "5m", "1h", "1h30m",
    "1.5h", "2d". "off"/"never"/"0" return 0 when ``allow_off`` is true.
    """
    if isinstance(value, bool):
        raise DurationError("expected a duration like 30s, 5m or 1h")
    if isinstance(value, (int, float)):
        seconds = float(value)
    elif isinstance(value, str):
        text = value.strip().lower()
        if text in _OFF_WORDS:
            seconds = 0.0
        elif re.fullmatch(r"\d+(?:\.\d+)?", text):
            seconds = float(text)
        else:
            compact = re.sub(r"\s+", "", text)
            pos = 0
            seconds = 0.0
            for match in _PART.finditer(compact):
                if match.start() != pos:
                    break
                seconds += float(match.group(1)) * _UNITS[match.group(2)]
                pos = match.end()
            if pos == 0 or pos != len(compact):
                raise DurationError(
                    "'%s' is not a duration; use something like 30s, 5m, 1h or 1h30m" % value
                )
    else:
        raise DurationError("expected a duration like 30s, 5m or 1h")

    if seconds != seconds or seconds < 0:  # NaN or negative
        raise DurationError("a duration cannot be negative")
    if seconds > MAX_SECONDS:
        raise DurationError("'%s' is longer than a year; that looks like a typo" % value)
    if seconds == 0 and not allow_off:
        raise DurationError("this duration cannot be zero or off")
    return seconds


def try_parse(value: object) -> Optional[float]:
    try:
        return parse_duration(value)
    except DurationError:
        return None


def format_duration(seconds: Optional[float], *, off: str = "off") -> str:
    """Render seconds as a compact string: 5025 -> "1h 23m"."""
    if seconds is None:
        return "-"
    seconds = float(seconds)
    if seconds <= 0:
        return off
    if seconds < 1:
        return "%dms" % round(seconds * 1000)
    total = int(round(seconds))
    days, rest = divmod(total, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    parts = []
    if days:
        parts.append("%dd" % days)
    if hours:
        parts.append("%dh" % hours)
    if minutes and not days:
        parts.append("%dm" % minutes)
    if secs and not days and not hours:
        parts.append("%ds" % secs)
    return " ".join(parts[:2]) or "0s"

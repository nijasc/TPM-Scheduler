"""Terminal output and questions for the command line and the setup guide."""

from __future__ import annotations

import os
import shutil
import sys
import time
from typing import Any, Callable, IO, List, Optional, Sequence, Tuple

from . import APP_NAME, __version__
from .fsutil import format_bytes


class NoInput(Exception):
    """A question needed an answer but nobody is there to give one."""


_CODES = {
    "bold": "1", "dim": "2", "red": "31", "green": "32", "yellow": "33",
    "blue": "34", "magenta": "35", "cyan": "36", "grey": "90",
}


def _supports_unicode(stream: IO[str]) -> bool:
    encoding = (getattr(stream, "encoding", None) or "").lower()
    return "utf" in encoding


class UI:
    def __init__(self, out: Optional[IO[str]] = None, *, color: Optional[bool] = None,
                 assume_yes: bool = False):
        self.out = out if out is not None else sys.stdout
        is_tty = bool(getattr(self.out, "isatty", lambda: False)())
        if color is None:
            color = is_tty and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"
        self.color = bool(color)
        self.tty = is_tty
        self.assume_yes = assume_yes
        self.unicode = _supports_unicode(self.out)
        self._tty_in: Optional[IO[str]] = None
        self._status_shown = False

    # -- styling --------------------------------------------------------

    def style(self, text: str, *names: str) -> str:
        if not self.color or not names:
            return text
        return "\x1b[%sm%s\x1b[0m" % (";".join(_CODES[name] for name in names), text)

    def sym(self, fancy: str, plain: str) -> str:
        return fancy if self.unicode else plain

    @property
    def width(self) -> int:
        return max(40, min(shutil.get_terminal_size((80, 24)).columns, 100))

    # -- output ---------------------------------------------------------

    def write(self, text: str = "") -> None:
        self.clear_status()
        self.out.write(text + "\n")
        self.out.flush()

    def blank(self) -> None:
        self.write("")

    def banner(self, subtitle: str = "keeps TPM running, updated and reported on") -> None:
        title = "%s %s" % (APP_NAME, __version__)
        inner = max(len(title), len(subtitle)) + 4
        if self.unicode:
            top, bottom, side = "╭" + "─" * inner + "╮", "╰" + "─" * inner + "╯", "│"
        else:
            top, bottom, side = "+" + "-" * inner + "+", "+" + "-" * inner + "+", "|"
        self.blank()
        self.write("  " + self.style(top, "cyan"))
        self.write("  " + self.style(side, "cyan") + "  " + self.style(title.ljust(inner - 2), "bold")
                   + self.style(side, "cyan"))
        self.write("  " + self.style(side, "cyan") + "  " + self.style(subtitle.ljust(inner - 2), "dim")
                   + self.style(side, "cyan"))
        self.write("  " + self.style(bottom, "cyan"))
        self.blank()

    def step(self, index: int, total: int, title: str) -> None:
        self.blank()
        label = "[%d/%d]" % (index, total)
        self.write("%s %s" % (self.style(label, "cyan", "bold"), self.style(title, "bold")))

    def heading(self, title: str) -> None:
        self.blank()
        self.write(self.style(title, "bold"))

    def ok(self, text: str) -> None:
        self.write("  %s %s" % (self.style(self.sym("✓", "ok"), "green"), text))

    def warn(self, text: str) -> None:
        self.write("  %s %s" % (self.style(self.sym("!", "!"), "yellow", "bold"), text))

    def fail(self, text: str) -> None:
        self.write("  %s %s" % (self.style(self.sym("✗", "x"), "red", "bold"), text))

    def info(self, text: str) -> None:
        self.write("  %s %s" % (self.style(self.sym("•", "-"), "cyan"), text))

    def note(self, text: str) -> None:
        for line in text.splitlines() or [""]:
            self.write("    " + self.style(line, "dim"))

    def error(self, text: str) -> None:
        self.clear_status()
        sys.stderr.write("%s %s\n" % (self.style("error:", "red", "bold") if self.color else "error:", text))
        sys.stderr.flush()

    def rows(self, rows: Sequence[Tuple[str, str]], indent: int = 2) -> None:
        if not rows:
            return
        width = max(len(label) for label, _ in rows)
        for label, value in rows:
            self.write("%s%s  %s" % (" " * indent, self.style(label.ljust(width), "dim"), value))

    def box(self, title: str, lines: Sequence[str], colour: str = "yellow") -> None:
        plain_width = max([len(title) + 2] + [len(line) for line in lines]) + 2
        if self.unicode:
            tl, tr, bl, br, h, v = "┌", "┐", "└", "┘", "─", "│"
        else:
            tl, tr, bl, br, h, v = "+", "+", "+", "+", "-", "|"
        head = "%s%s %s %s%s" % (tl, h, title, h * max(0, plain_width - len(title) - 3), tr)
        self.write("  " + self.style(head, colour, "bold"))
        for line in lines:
            self.write("  %s %s%s%s" % (self.style(v, colour, "bold"), line,
                                         " " * (plain_width - len(line) - 1), self.style(v, colour, "bold")))
        self.write("  " + self.style(bl + h * plain_width + br, colour, "bold"))

    # -- a line that is rewritten in place ------------------------------

    def status_line(self, text: str) -> None:
        """Show transient progress (only on a real terminal)."""
        if not self.tty:
            return
        cut = text[: self.width - 1]
        self.out.write("\r\x1b[2K" + cut)
        self.out.flush()
        self._status_shown = True

    def clear_status(self) -> None:
        if self._status_shown:
            self.out.write("\r\x1b[2K")
            self.out.flush()
            self._status_shown = False

    # -- questions ------------------------------------------------------

    def _read_line(self, prompt: str) -> str:
        self.clear_status()
        if sys.stdin is not None and sys.stdin.isatty():
            try:
                return input(prompt)
            except EOFError:
                raise NoInput("input was closed") from None
        if self._tty_in is None:
            try:
                self._tty_in = open("/dev/tty", "r", encoding="utf-8", errors="replace")
            except OSError:
                raise NoInput("no terminal is available to ask questions") from None
        self.out.write(prompt)
        self.out.flush()
        line = self._tty_in.readline()
        if not line:
            raise NoInput("input was closed")
        return line.rstrip("\r\n")

    def ask(self, question: str, default: Optional[str] = None, *,
            validate: Optional[Callable[[str], Any]] = None, hint: str = "",
            optional: bool = False) -> Any:
        """Ask for a value. ``validate`` may raise ValueError to reject it."""
        if hint:
            self.note(hint)
        if self.assume_yes:
            if default is None and not optional:
                raise NoInput("'%s' needs an answer" % question)
            value = default or ""
            return validate(value) if (validate and value) else value
        suffix = ""
        if default:
            suffix = " " + self.style("[%s]" % default, "dim")
        elif optional:
            suffix = " " + self.style("[Enter to skip]", "dim")
        prompt = "  %s %s%s: " % (self.style("?", "magenta", "bold"), question, suffix)
        for _ in range(25):
            answer = self._read_line(prompt).strip()
            if not answer:
                if default:
                    answer = default
                elif optional:
                    return ""
                else:
                    self.warn("Please type an answer.")
                    continue
            if validate is None:
                return answer
            try:
                return validate(answer)
            except ValueError as exc:
                self.warn(str(exc))
        raise NoInput("too many invalid answers for '%s'" % question)

    def confirm(self, question: str, default: bool = True) -> bool:
        if self.assume_yes:
            return default
        choices = "Y/n" if default else "y/N"
        prompt = "  %s %s %s: " % (self.style("?", "magenta", "bold"), question,
                                   self.style("[%s]" % choices, "dim"))
        for _ in range(25):
            answer = self._read_line(prompt).strip().lower()
            if not answer:
                return default
            if answer in ("y", "yes", "j", "ja"):
                return True
            if answer in ("n", "no", "nein"):
                return False
            self.warn("Please answer y or n.")
        raise NoInput("too many invalid answers for '%s'" % question)

    def choose(self, question: str, options: Sequence[Tuple[str, str]], default: int = 0) -> int:
        """Pick one of several options; returns its index."""
        if self.assume_yes:
            return default
        self.write("  %s %s" % (self.style("?", "magenta", "bold"), question))
        for index, (label, description) in enumerate(options, 1):
            marker = self.style("%d)" % index, "cyan", "bold")
            self.write("      %s %s%s" % (marker, label,
                                          self.style("  " + description, "dim") if description else ""))
        prompt = "    %s " % self.style("choice [%d]:" % (default + 1), "dim")
        for _ in range(25):
            answer = self._read_line(prompt).strip()
            if not answer:
                return default
            if answer.isdigit() and 1 <= int(answer) <= len(options):
                return int(answer) - 1
            self.warn("Please type a number from 1 to %d." % len(options))
        raise NoInput("too many invalid answers for '%s'" % question)

    def close(self) -> None:
        if self._tty_in is not None:
            self._tty_in.close()
            self._tty_in = None


class DownloadBar:
    """Progress display for a download; quiet when output is not a terminal."""

    def __init__(self, ui: UI, label: str):
        self.ui = ui
        self.label = label
        self.started = time.monotonic()
        self._last_draw = 0.0
        self._last_tenth = -1

    def __call__(self, done: int, total: int) -> None:
        now = time.monotonic()
        fraction = done / total if total else 0.0
        if self.ui.tty:
            if now - self._last_draw < 0.1 and done < total:
                return
            self._last_draw = now
            width = 24
            filled = int(fraction * width)
            if self.ui.unicode:
                bar = "█" * filled + "░" * (width - filled)
            else:
                bar = "#" * filled + "." * (width - filled)
            elapsed = max(now - self.started, 0.001)
            speed = done / elapsed
            self.ui.status_line("  %s %s %3d%%  %s / %s  %s/s" % (
                self.label, self.ui.style(bar, "cyan"), int(fraction * 100),
                format_bytes(done), format_bytes(total), format_bytes(speed)))
        else:
            tenth = int(fraction * 10)
            if tenth != self._last_tenth:
                self._last_tenth = tenth
                self.ui.write("    %s %d%%" % (self.label, int(fraction * 100)))

    def done(self) -> None:
        self.ui.clear_status()


def duration_clock(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return "%d:%02d" % divmod(seconds, 60)


def columns(items: List[str], width: int) -> List[str]:
    """Lay short items out in rows that fit ``width``."""
    rows: List[str] = []
    current = ""
    for item in items:
        if current and len(current) + len(item) + 2 > width:
            rows.append(current)
            current = item
        else:
            current = (current + "  " + item) if current else item
    if current:
        rows.append(current)
    return rows

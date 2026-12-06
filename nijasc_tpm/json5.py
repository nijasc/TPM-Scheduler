"""A small, strict JSON5 reader (stdlib only).

TPM keeps its settings in ``config.json5``: comments, trailing commas, single
quotes and unquoted keys are all legal there, so the stdlib ``json`` module
cannot read it. This module parses the full JSON5 grammar into plain Python
objects. Writing is done with ``json.dumps`` (every JSON document is valid
JSON5); TPM re-applies its own commented template on its next start.
"""

from __future__ import annotations

import unicodedata
from typing import Any, Dict, List

MAX_DEPTH = 200

_WHITESPACE = "\t\n\v\f\r                  　﻿"
_LINE_TERMINATORS = "\n\r  "
_SIMPLE_ESCAPES = {
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
    "0": "\0",
    "'": "'",
    '"': '"',
    "\\": "\\",
    "/": "/",
}
_HEX = "0123456789abcdefABCDEF"
_DIGITS = "0123456789"
_MAX_DIGITS = 400          # no number in a config is longer than this


class JSON5Error(ValueError):
    def __init__(self, message: str, line: int = 0, column: int = 0):
        self.message = message
        self.line = line
        self.column = column
        where = " (line %d, column %d)" % (line, column) if line else ""
        super().__init__(message + where)


def _is_id_start(ch: str) -> bool:
    if ch in "$_":
        return True
    return unicodedata.category(ch) in ("Lu", "Ll", "Lt", "Lm", "Lo", "Nl")


def _is_id_part(ch: str) -> bool:
    if _is_id_start(ch) or ch in "‌‍":
        return True
    return unicodedata.category(ch) in ("Mn", "Mc", "Nd", "Pc")


def _shown(word: str) -> str:
    """A word of the file, for an error message: its beginning only. In a file that was
    broken by hand, what stands where a name belongs may be a secret that slipped a line."""
    return word if len(word) <= 12 else word[:12] + "\u2026"


class _Parser:
    def __init__(self, text: str):
        self.text = text
        self.pos = 0
        self.end = len(text)

    # -- helpers ---------------------------------------------------------

    def error(self, message: str, pos: int = -1) -> JSON5Error:
        if pos < 0:
            pos = self.pos
        pos = min(pos, self.end)
        line = self.text.count("\n", 0, pos) + 1
        column = pos - (self.text.rfind("\n", 0, pos) + 1) + 1
        return JSON5Error(message, line, column)

    def peek(self) -> str:
        return self.text[self.pos] if self.pos < self.end else ""

    def skip(self) -> None:
        """Skip whitespace and comments."""
        text, end = self.text, self.end
        while self.pos < end:
            ch = text[self.pos]
            if ch in _WHITESPACE:
                self.pos += 1
            elif ch == "/" and self.pos + 1 < end:
                nxt = text[self.pos + 1]
                if nxt == "/":
                    self.pos += 2
                    while self.pos < end and text[self.pos] not in _LINE_TERMINATORS:
                        self.pos += 1
                elif nxt == "*":
                    close = text.find("*/", self.pos + 2)
                    if close < 0:
                        raise self.error("unterminated /* comment")
                    self.pos = close + 2
                else:
                    return
            else:
                return

    # -- grammar ---------------------------------------------------------

    def parse(self) -> Any:
        self.skip()
        value = self.value(0)
        self.skip()
        if self.pos < self.end:
            raise self.error("unexpected text after the end of the document")
        return value

    def value(self, depth: int) -> Any:
        if depth > MAX_DEPTH:
            raise self.error("document is nested too deeply")
        ch = self.peek()
        if ch == "":
            raise self.error("unexpected end of document")
        if ch == "{":
            return self.object(depth)
        if ch == "[":
            return self.array(depth)
        if ch in "\"'":
            return self.string()
        if ch in "+-." or ch in _DIGITS:
            return self.number()
        if _is_id_start(ch):
            start = self.pos
            word = self.identifier()
            if word == "true":
                return True
            if word == "false":
                return False
            if word == "null":
                return None
            if word == "Infinity":
                return float("inf")
            if word == "NaN":
                return float("nan")
            raise self.error("unexpected word '%s'" % _shown(word), start)
        raise self.error("unexpected character %r" % ch)

    def object(self, depth: int) -> Dict[str, Any]:
        result: Dict[str, Any] = {}
        self.pos += 1  # {
        while True:
            self.skip()
            ch = self.peek()
            if ch == "}":
                self.pos += 1
                return result
            if ch == "":
                raise self.error("unterminated object: missing '}'")
            if ch in "\"'":
                key = self.string()
            elif _is_id_start(ch) or ch == "\\":
                key = self.identifier()
            else:
                raise self.error("expected a property name, found %r" % ch)
            self.skip()
            if self.peek() != ":":
                raise self.error("expected ':' after property name '%s'" % _shown(key))
            self.pos += 1
            self.skip()
            result[key] = self.value(depth + 1)
            self.skip()
            ch = self.peek()
            if ch == ",":
                self.pos += 1
            elif ch == "}":
                self.pos += 1
                return result
            elif ch == "":
                raise self.error("unterminated object: missing '}'")
            else:
                raise self.error("expected ',' or '}' in object, found %r" % ch)

    def array(self, depth: int) -> List[Any]:
        result: List[Any] = []
        self.pos += 1  # [
        while True:
            self.skip()
            ch = self.peek()
            if ch == "]":
                self.pos += 1
                return result
            if ch == "":
                raise self.error("unterminated array: missing ']'")
            result.append(self.value(depth + 1))
            self.skip()
            ch = self.peek()
            if ch == ",":
                self.pos += 1
            elif ch == "]":
                self.pos += 1
                return result
            elif ch == "":
                raise self.error("unterminated array: missing ']'")
            else:
                raise self.error("expected ',' or ']' in array, found %r" % ch)

    def identifier(self) -> str:
        text = self.text
        chars: List[str] = []
        first = True
        while self.pos < self.end:
            ch = text[self.pos]
            if ch == "\\":
                if text[self.pos + 1 : self.pos + 2] != "u":
                    raise self.error("invalid escape in property name")
                self.pos += 2
                ch = self.hex_escape(4)
                valid = _is_id_start(ch) if first else _is_id_part(ch)
                if not valid:
                    raise self.error("invalid escaped character in property name")
            elif (first and _is_id_start(ch)) or (not first and _is_id_part(ch)):
                self.pos += 1
            else:
                break
            chars.append(ch)
            first = False
        if not chars:
            raise self.error("expected a name")
        return "".join(chars)

    def hex_escape(self, length: int) -> str:
        digits = self.text[self.pos : self.pos + length]
        if len(digits) != length or any(d not in _HEX for d in digits):
            raise self.error("invalid hexadecimal escape")
        self.pos += length
        return chr(int(digits, 16))

    def string(self) -> str:
        text = self.text
        quote = text[self.pos]
        start = self.pos
        self.pos += 1
        chars: List[str] = []
        while True:
            if self.pos >= self.end:
                raise self.error("unterminated string", start)
            ch = text[self.pos]
            if ch == quote:
                self.pos += 1
                break
            if ch == "\\":
                self.pos += 1
                if self.pos >= self.end:
                    raise self.error("unterminated string", start)
                esc = text[self.pos]
                self.pos += 1
                if esc == "u":
                    code = self.hex_escape(4)
                    # Join UTF-16 surrogate pairs written as two \u escapes.
                    if "\ud800" <= code <= "\udbff" and text[self.pos : self.pos + 2] == "\\u":
                        save = self.pos
                        self.pos += 2
                        low = self.hex_escape(4)
                        if "\udc00" <= low <= "\udfff":
                            code = chr(
                                0x10000 + ((ord(code) - 0xD800) << 10) + (ord(low) - 0xDC00)
                            )
                        else:
                            self.pos = save
                    chars.append(code)
                elif esc == "x":
                    chars.append(self.hex_escape(2))
                elif esc == "\r":
                    if text[self.pos : self.pos + 1] == "\n":
                        self.pos += 1
                elif esc in _LINE_TERMINATORS:
                    pass  # line continuation
                elif esc in _DIGITS and esc != "0":
                    raise self.error("octal and decimal escapes are not allowed in strings")
                elif esc == "0" and self.pos < self.end and text[self.pos] in _DIGITS:
                    raise self.error("octal escapes are not allowed in strings")
                else:
                    chars.append(_SIMPLE_ESCAPES.get(esc, esc))
            elif ch in "\n\r":
                raise self.error("line break inside a string", start)
            else:
                chars.append(ch)
                self.pos += 1
        return "".join(chars)

    def number(self) -> Any:
        text = self.text
        start = self.pos
        sign = 1
        if self.peek() in ("+", "-"):
            if self.peek() == "-":
                sign = -1
            self.pos += 1
        rest = text[self.pos : self.pos + 8]
        if rest.startswith("Infinity"):
            self.pos += 8
            return sign * float("inf")
        if rest.startswith("NaN"):
            self.pos += 3
            return float("nan")
        if rest[:2] in ("0x", "0X"):
            self.pos += 2
            digits_start = self.pos
            while self.pos < self.end and text[self.pos] in _HEX:
                self.pos += 1
            if self.pos == digits_start:
                raise self.error("invalid hexadecimal number", start)
            self._number_boundary(start)
            if self.pos - digits_start > _MAX_DIGITS:
                raise self.error("the number is too long", start)
            return sign * int(text[digits_start : self.pos], 16)

        int_start = self.pos
        while self.pos < self.end and text[self.pos] in _DIGITS:
            self.pos += 1
        int_digits = text[int_start : self.pos]
        if len(int_digits) > 1 and int_digits[0] == "0":
            raise self.error("numbers cannot have leading zeros", start)
        is_float = False
        frac_digits = ""
        if self.peek() == ".":
            is_float = True
            self.pos += 1
            frac_start = self.pos
            while self.pos < self.end and text[self.pos] in _DIGITS:
                self.pos += 1
            frac_digits = text[frac_start : self.pos]
        if not int_digits and not frac_digits:
            raise self.error("invalid number", start)
        exponent = ""
        if self.peek() in ("e", "E"):
            is_float = True
            exp_start = self.pos
            self.pos += 1
            if self.peek() in ("+", "-"):
                self.pos += 1
            digits_start = self.pos
            while self.pos < self.end and text[self.pos] in _DIGITS:
                self.pos += 1
            if self.pos == digits_start:
                raise self.error("invalid number exponent", start)
            exponent = text[exp_start : self.pos]
        self._number_boundary(start)
        # Python refuses to read a whole number of several thousand digits, with an error of
        # its own: a config file is never the place for one.
        if self.pos - start > _MAX_DIGITS:
            raise self.error("the number is too long", start)
        if is_float:
            return sign * float((int_digits or "0") + "." + (frac_digits or "0") + exponent)
        return sign * int(int_digits)

    def _number_boundary(self, start: int) -> None:
        ch = self.peek()
        if ch and (_is_id_part(ch) or ch == "."):
            raise self.error("invalid number", start)


def loads(text: str) -> Any:
    """Parse a JSON5 document."""
    if not isinstance(text, str):
        raise TypeError("json5.loads() needs text")
    return _Parser(text).parse()

"""A structural check for the dashboard's JavaScript, used by the test-suite.

No JavaScript engine is needed (the project has no Node): this walks the text,
skips strings, comments and regular expressions, follows template literals
(including the expressions inside them) and makes sure every bracket is closed
by the right one. It catches the slips that turn
the whole page blank; it does not prove that the script is correct.
"""

from typing import List, Tuple

_REGEX_AFTER = set("(,=:[!&|?{};+-*%<>~^")
_REGEX_WORDS = {"return", "typeof", "case", "in", "of", "delete", "void", "throw", "new", "else", "do"}
_PAIRS = {")": "(", "]": "[", "}": "{"}


class JsError(Exception):
    pass


def check(text: str) -> None:
    """Raise JsError (with a line number) if ``text`` is not well-formed."""
    i, n, line = 0, len(text), 1
    # What is open: a bracket, "`" (the text of a template literal) or "${" (an
    # expression inside one), each with the line it was opened on.
    stack: List[Tuple[str, int]] = []
    prev = ""     # last significant character ("w" after a word, "S" after a literal)
    word = ""     # last word
    while i < n:
        ch = text[i]
        if stack and stack[-1][0] == "`":
            if ch == "\\":
                i += 2
            elif ch == "`":
                stack.pop()
                i += 1
                prev, word = "S", ""
            elif text.startswith("${", i):
                stack.append(("${", line))
                i += 2
                prev, word = "", ""
            else:
                if ch == "\n":
                    line += 1
                i += 1
        elif ch == "\n":
            line += 1
            i += 1
        elif ch.isspace():
            i += 1
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end < 0 else end
        elif text.startswith("/*", i):
            end = text.find("*/", i)
            if end < 0:
                raise JsError("line %d: comment is never closed" % line)
            line += text.count("\n", i, end)
            i = end + 2
        elif ch == "`":
            stack.append(("`", line))
            i += 1
        elif ch in "'\"":
            start = line
            i += 1
            while i < n and text[i] != ch:
                if text[i] == "\\":
                    i += 1
                elif text[i] == "\n":
                    raise JsError("line %d: string is never closed" % start)
                i += 1
            if i >= n:
                raise JsError("line %d: string is never closed" % start)
            i += 1
            prev, word = "S", ""
        elif ch == "/" and (prev == "" or prev in _REGEX_AFTER or word in _REGEX_WORDS):
            i += 1
            in_class = False
            while i < n and (text[i] != "/" or in_class):
                if text[i] == "\\":
                    i += 1
                elif text[i] == "\n":
                    raise JsError("line %d: regular expression is never closed" % line)
                elif text[i] == "[":
                    in_class = True
                elif text[i] == "]":
                    in_class = False
                i += 1
            i += 1
            while i < n and text[i].isalpha():
                i += 1
            prev, word = "S", ""
        elif ch.isalnum() or ch in "_$":
            start = i
            while i < n and (text[i].isalnum() or text[i] in "_$"):
                i += 1
            prev, word = "w", text[start:i]
        else:
            if ch in "([{":
                stack.append((ch, line))
            elif ch == "}" and stack and stack[-1][0] == "${":
                stack.pop()             # back in the text of the template literal
            elif ch in ")]}":
                if not stack or stack[-1][0] != _PAIRS[ch]:
                    opened = "%r from line %d" % stack[-1] if stack else "nothing"
                    raise JsError("line %d: %r closes %s" % (line, ch, opened))
                stack.pop()
            prev, word = ch, ""
            i += 1
    if stack:
        raise JsError("%r from line %d is never closed" % stack[-1])

"""A structural check for the dashboard's JavaScript, used by the test-suite.

No JavaScript engine is needed (the project has no Node): this walks the text,
skips strings, comments and regular expressions, follows template literals
(including the expressions inside them) and makes sure every bracket is closed
by the right one, and that no name is declared twice in one scope (``const HOUR``
at the top of a file and again further down: the file does not load at all). It
catches the slips that turn the whole page blank or stop a test file from
running; it does not prove that the script is correct.
"""

from typing import Dict, List, Optional, Tuple

_REGEX_AFTER = set("(,=:[!&|?{};+-*%<>~^")
_REGEX_WORDS = {"return", "typeof", "case", "in", "of", "delete", "void", "throw", "new", "else", "do"}
_PAIRS = {")": "(", "]": "[", "}": "{"}
# before these, "function" and "class" start a declaration, not an expression
_STATEMENT_AFTER = ("", ";", "}", "{")
_STATEMENT_WORDS = ("async", "export", "default")


def _next(text: str, i: int) -> str:
    """The next character that is not white space, or ""."""
    n = len(text)
    while i < n and text[i].isspace():
        i += 1
    return text[i] if i < n else ""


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
    # Names declared with const, let, class or function, per scope. A scope is whatever is
    # open (so "for (const x of ...)" has its own); the first one is the file itself.
    scopes: List[Dict[str, Tuple[str, int]]] = [{}]
    # For "const { a, b: c } = ...": the scope the names inside those brackets go to.
    patterns: List[Optional[int]] = [None]
    expect = ""        # "lexical" or "function": the next word is a name that is declared
    expect_from = ""   # the word that said so

    def push(kind: str, target: Optional[int] = None) -> None:
        stack.append((kind, line))
        scopes.append({})
        patterns.append(target)

    def pop() -> None:
        stack.pop()
        scopes.pop()
        patterns.pop()

    def declare(index: int, name: str, kind: str) -> None:
        known = scopes[index].get(name)
        # With const, let or class the file does not load at all. Two functions of one name are
        # allowed by the language, and are a mistake all the same: the later one silently takes
        # the place of the earlier, and every call of the first one runs the second.
        if known:
            raise JsError("line %d: %r is declared twice in the same scope (first on line %d)" % (line, name, known[1]))
        scopes[index][name] = (kind, line)

    while i < n:
        ch = text[i]
        if stack and stack[-1][0] == "`":
            if ch == "\\":
                i += 2
            elif ch == "`":
                pop()
                i += 1
                prev, word = "S", ""
            elif text.startswith("${", i):
                push("${")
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
            push("`")
            expect = ""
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
            expect = ""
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
            token = text[start:i]
            if patterns[-1] is not None:
                # inside "const { a, b: c = 1, ...d } = ...": the names it declares
                if prev in ("{", "[", ",", ":", ".") and _next(text, i) in (",", "}", "]", "="):
                    declare(patterns[-1], token, "lexical")
            elif expect:
                declare(len(scopes) - 1, token, expect)
                expect = ""
            elif token in ("const", "let") and prev != ".":
                expect, expect_from = "lexical", token
            elif token in ("class", "function") and (prev in _STATEMENT_AFTER or (prev == "w" and word in _STATEMENT_WORDS)):
                expect, expect_from = ("lexical" if token == "class" else "function"), token
            prev, word = "w", token
        else:
            if ch in "([{":
                target = None
                if ch in "{[":
                    if expect == "lexical" and expect_from in ("const", "let"):
                        target = len(scopes) - 1            # "const {": what is declared goes to this scope
                    elif patterns[-1] is not None and prev in (":", ",", "["):
                        target = patterns[-1]               # a pattern inside a pattern
                push(ch, target)
            elif ch == "}" and stack and stack[-1][0] == "${":
                pop()                   # back in the text of the template literal
            elif ch in ")]}":
                if not stack or stack[-1][0] != _PAIRS[ch]:
                    opened = "%r from line %d" % stack[-1] if stack else "nothing"
                    raise JsError("line %d: %r closes %s" % (line, ch, opened))
                pop()
            expect = ""
            prev, word = ch, ""
            i += 1
    if stack:
        raise JsError("%r from line %d is never closed" % stack[-1])

#!/usr/bin/env python3
"""Checks that commit messages follow Conventional Commits.

release-please reads the commit messages on main to choose the next version
and to write the changelog, so they have to say what kind of change they are:

    fix: stop restarting when Hypixel wants a newer Minecraft     patch   2.1.0 -> 2.1.1
    feat(dashboard): tunnel settings in the browser               minor   2.1.0 -> 2.2.0
    feat!: drop Python 3.8                                         major   2.1.0 -> 3.0.0
    (or a footer line "BREAKING CHANGE: what breaks")

    docs, test, ci, build, chore, refactor, style                 no release by themselves
    perf, revert                                                   listed in the changelog

Two ways to run it:

    tools/check_commit.py FILE            one message in a file (the commit-msg hook)
    tools/check_commit.py --range A..B    every commit in a range (CI)
"""

import re
import subprocess
import sys

TYPES = ("feat", "fix", "perf", "revert", "docs", "style", "refactor", "test", "build", "ci", "chore")
MAX_HEADER = 100
HEADER = re.compile(r"^(?P<type>[A-Za-z]+)(?:\((?P<scope>[^()\s]+)\))?(?P<breaking>!)?: (?P<subject>\S.*)$")
# Messages git writes by itself, and commits that are squashed away before they reach main.
GENERATED = re.compile(r"^(Merge |Revert \"|fixup! |squash! |amend! )")
SCISSORS = "# ------------------------ >8 ------------------------"

HELP = """\
Write it as  type(optional scope): what changed   for example:
  fix: keep the dashboard session across restarts
  feat(dashboard): one-click update
Types: %s. Add "!" before the colon for a breaking change.""" % ", ".join(TYPES)


def problems(message):
    """What is wrong with one commit message ([] when it is fine)."""
    lines = []
    for line in message.splitlines():
        if line.startswith(SCISSORS):
            break
        if not line.startswith("#"):
            lines.append(line.rstrip())
    while lines and not lines[0]:
        lines.pop(0)
    if not lines:
        return ["the message is empty"]
    header = lines[0]
    if GENERATED.match(header):
        return []
    found = []
    match = HEADER.match(header)
    if match is None:
        return ["the first line is not `type: subject` or `type(scope): subject`"]
    if match.group("type") not in TYPES:
        hint = " (types are lower case)" if match.group("type").lower() in TYPES else ""
        found.append("unknown type '%s'%s" % (match.group("type"), hint))
    if match.group("subject").endswith("."):
        found.append("the subject ends with a full stop")
    if len(header) > MAX_HEADER:
        found.append("the first line has %d characters; keep it to %d" % (len(header), MAX_HEADER))
    if len(lines) > 1 and lines[1]:
        found.append("leave the second line empty (it separates the subject from the details)")
    return found


def _git(*args):
    return subprocess.run(("git",) + args, stdout=subprocess.PIPE, universal_newlines=True, check=True).stdout


def check_range(spec):
    base, _, head = spec.partition("..")
    head = head or "HEAD"
    if not base or set(base) == {"0"}:
        # A brand-new branch: there is no "before", so look at its newest commit only.
        commits = [_git("rev-parse", head).strip()]
    else:
        commits = _git("rev-list", "--no-merges", "%s..%s" % (base, head)).split()
    failed = 0
    for commit in commits:
        message = _git("log", "-1", "--format=%B", commit)
        found = problems(message)
        if found:
            failed += 1
            print("%s  %s" % (commit[:9], message.strip().splitlines()[0] if message.strip() else "(empty)"))
            for item in found:
                print("    - %s" % item)
    if failed:
        print("\n%d of %d commit message(s) need fixing.\n%s" % (failed, len(commits), HELP))
        return 1
    print("%d commit message(s) checked: fine." % len(commits))
    return 0


def main(argv):
    if len(argv) == 2 and argv[0] == "--range":
        return check_range(argv[1])
    if len(argv) != 1 or argv[0].startswith("-"):
        print(__doc__.strip())
        return 2
    with open(argv[0], encoding="utf-8", errors="replace") as handle:
        found = problems(handle.read())
    if not found:
        return 0
    print("This commit message is not a Conventional Commit:")
    for item in found:
        print("  - %s" % item)
    print(HELP)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

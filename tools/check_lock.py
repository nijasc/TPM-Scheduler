#!/usr/bin/env python3
"""Looks at a package-lock.json before CI commits it.

    tools/check_lock.py tpm/package-lock.json tpm/package.json

The lock file decides what every later build of TPM installs, and with it what is released.
CI writes a new one after package.json was changed (the job "lock" in
.github/workflows/ci.yml): npm works the versions out there without installing or running
anything. Before that file is committed it is read here, and committed only if it says
nothing but this:

  - it is a lock file of the kind npm writes today, for this package.json
  - every package lies under node_modules/, and nowhere else
  - every package comes from npm's registry, from the address that belongs to its own name
    and version, or from an address that package.json itself names for a dependency
  - every package has a SHA-512 checksum of the right length

Anything else ends with a line that says what, and exit code 1: nothing is committed then.
"""

import json
import re
import sys

REGISTRY = "https://registry.npmjs.org/"
SECTIONS = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
_NAME = r"(?:@[A-Za-z0-9~][A-Za-z0-9._~-]*/)?[A-Za-z0-9~][A-Za-z0-9._~-]*"
_WHERE = re.compile(r"^node_modules/%s(?:/node_modules/%s)*\Z" % (_NAME, _NAME))
_VERSION = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.+-]*)?\Z")
_CHECKSUM = re.compile(r"^sha512-[A-Za-z0-9+/]{86}==\Z")       # 64 bytes in base64


class Refused(Exception):
    """The lock file says something it must not: the message is what."""


def _addresses(value):
    """Every https address in ``value`` (text, or lists and tables of it)."""
    if isinstance(value, str):
        return {value} if value.startswith("https://") else set()
    found = set()
    for item in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
        found |= _addresses(item)
    return found


def _aliases(packages):
    """The names somebody asks for under another name ("npm:real@range"): name -> the real ones."""
    found = {}
    for package in packages.values():
        for section in SECTIONS:
            wanted = package.get(section) if isinstance(package, dict) else None
            for name, spec in wanted.items() if isinstance(wanted, dict) else ():
                if isinstance(spec, str) and spec.startswith("npm:"):
                    found.setdefault(name, set()).add(spec[4:].rsplit("@", 1)[0] if "@" in spec[5:] else spec[4:])
    return found


def check(lock, asked):
    """How many packages ``lock`` names, if it is a lock file for the package.json ``asked``
    that may be committed; Refused, with what is wrong, otherwise."""
    if not isinstance(lock, dict) or not isinstance(asked, dict):
        raise Refused("that is not a lock file")
    if lock.get("lockfileVersion") != 3:
        raise Refused("lockfileVersion is %r, not 3 (what npm writes since version 9)" % (lock.get("lockfileVersion"),))
    if "dependencies" in lock:
        raise Refused("it has the section of older lock files (\"dependencies\"), which an older npm would install from")
    packages = lock.get("packages")
    if not isinstance(packages, dict) or not isinstance(packages.get(""), dict):
        raise Refused("it has no packages, or not the program itself among them")
    for section in ("dependencies", "devDependencies", "optionalDependencies"):
        if (packages[""].get(section) or {}) != (asked.get(section) or {}):
            raise Refused("its %s are not the ones package.json asks for" % section)
    named = set()
    for section in SECTIONS + ("overrides",):
        named |= _addresses(asked.get(section))
    aliases = _aliases(packages)
    count = 0
    for where, package in packages.items():
        if not where:
            continue
        if not isinstance(where, str) or not _WHERE.match(where) or ".." in where:
            raise Refused("it puts a package at %r: not under node_modules/" % (where,))
        if not isinstance(package, dict):
            raise Refused("%s is no package" % where)
        if package.get("link"):
            raise Refused("%s is a link to another folder" % where)
        count += 1
        source = package.get("resolved")
        if package.get("inBundle") is True and source is None:
            continue                # lies inside the archive of the package above it, which was checked
        name = where.rsplit("node_modules/", 1)[1]
        real = package.get("name", name)
        if real != name and real not in aliases.get(name, ()):
            raise Refused("%s is said to be %r, and nothing asks for that under this name" % (where, real))
        version = package.get("version")
        if not isinstance(version, str) or not _VERSION.match(version):
            raise Refused("%s has the version %r" % (where, version))
        if not isinstance(real, str) or not isinstance(source, str) or not (
                source == "%s%s/-/%s-%s.tgz" % (REGISTRY, real, real.rsplit("/", 1)[-1], version) or source in named):
            raise Refused("%s comes from %r: neither that package and version in npm's registry "
                          "nor an address package.json names" % (where, source))
        if not _CHECKSUM.match(str(package.get("integrity") or "")):
            raise Refused("%s has no SHA-512 checksum (%r)" % (where, package.get("integrity")))
    return count


def main(argv):
    if len(argv) != 3:
        print(__doc__.strip().split("\n\n")[1].strip(), file=sys.stderr)
        return 2
    try:
        with open(argv[1], encoding="utf-8") as handle:
            lock = json.load(handle)
        with open(argv[2], encoding="utf-8") as handle:
            asked = json.load(handle)
        count = check(lock, asked)
    except (OSError, ValueError, RecursionError) as exc:
        print("the lock file could not be read: %s" % exc, file=sys.stderr)
        return 1
    except Refused as exc:
        print("the lock file is not committed: %s" % exc, file=sys.stderr)
        return 1
    print("%d packages, each from npm's registry under its own name or from an address package.json names, "
          "each with its checksum" % count)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

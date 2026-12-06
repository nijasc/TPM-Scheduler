"""Passkeys: what the dashboard needs of WebAuthn to let its owner sign in with a
fingerprint, a face or a security key, with nothing but the standard library.

A passkey is a key pair. The private half never leaves the phone, the computer or the
security key it was made on; this side keeps the public half. To sign in, the browser has
the device sign a random challenge together with the address of the page it is on, and the
signature is checked here. A page at another address cannot get a signature for this one:
the browser binds a passkey to the name of the site it was made for, and the name is part
of what is signed.

What is here:

* reading what a browser sends when a passkey is made (``registration``) and when it is
  used (``assertion``), and checking every part of it;
* the two kinds of signature that phones, computers and security keys make: ECDSA on the
  curve P-256 with SHA-256 ("ES256") and RSA PKCS#1 v1.5 with SHA-256 ("RS256", what
  Windows Hello makes on older hardware);
* as much of CBOR as an authenticator writes.

Checking a signature needs no secret, so nothing here has to hide how long it takes. No
attestation is checked: who made the device does not matter to a dashboard with one owner,
who adds a passkey while signed in and with the password.

Nothing a browser sends is trusted: every length is checked before it is used, and anything
unexpected is a ``Refused`` with words for the person in front of the page.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from typing import Any, Dict, Optional, Tuple

MAX_FIELD = 16 * 1024           # the longest thing a browser may send for one field, in bytes
ALGORITHMS = (-7, -257)         # ES256, RS256: in the order they are asked for

_B64 = re.compile(r"^[A-Za-z0-9_-]*\Z")
_HOST = re.compile(r"^(?=.{1,253}\Z)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*\Z")
_ORIGIN = re.compile(r"^(https?)://([^/:@\s\[\]]{1,253})(?::(\d{1,5}))?\Z")
_NUMERIC = re.compile(r"^[0-9.]+\Z")


class Refused(Exception):
    """What a browser sent is not what a passkey sends. The words are for the person."""


# ---------------------------------------------------------------- small things


def b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64d(text: Any, limit: int = MAX_FIELD) -> bytes:
    """base64url as browsers write it (no padding). Refused for anything else."""
    if not isinstance(text, str) or len(text) > limit * 4 // 3 + 4 or not _B64.match(text) or len(text) % 4 == 1:
        raise Refused("That is not what a passkey sends.")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def rp_of(origin: Any) -> Optional[str]:
    """The name a passkey is bound to for a page at ``origin`` ("https://tpm.example.com" ->
    "tpm.example.com"), or None where browsers offer no passkeys: plain http anywhere but on
    this machine, and addresses that are numbers."""
    if not isinstance(origin, str):
        return None
    match = _ORIGIN.match(origin)
    if not match:
        return None
    scheme, host = match.group(1), match.group(2)
    if host != host.lower() or not _HOST.match(host) or _NUMERIC.match(host):
        return None
    if scheme == "http" and host != "localhost":
        return None
    return host


# ---------------------------------------------------------------- CBOR, as far as needed


def _cbor(data: bytes, at: int, depth: int = 0) -> Tuple[Any, int]:
    """One CBOR value at ``at``, and where the next one starts. Whole numbers, byte and text
    strings, lists, maps, true/false/null; no tags, no floats, no open-ended lengths."""
    if depth > 6 or at >= len(data):
        raise Refused("That is not what a passkey sends.")
    major, info = data[at] >> 5, data[at] & 31
    at += 1
    if info < 24:
        value = info
    elif info <= 27:
        size = 1 << (info - 24)
        if at + size > len(data):
            raise Refused("That is not what a passkey sends.")
        value = int.from_bytes(data[at:at + size], "big")
        at += size
    else:
        raise Refused("That is not what a passkey sends.")
    if major == 0:
        return value, at
    if major == 1:
        return -1 - value, at
    if major in (2, 3):
        if value > MAX_FIELD or at + value > len(data):
            raise Refused("That is not what a passkey sends.")
        chunk = data[at:at + value]
        if major == 2:
            return chunk, at + value
        try:
            return chunk.decode("utf-8"), at + value
        except UnicodeDecodeError:
            raise Refused("That is not what a passkey sends.") from None
    if major in (4, 5):
        if value > 64:
            raise Refused("That is not what a passkey sends.")
        if major == 4:
            items = []
            for _ in range(value):
                item, at = _cbor(data, at, depth + 1)
                items.append(item)
            return items, at
        found: Dict[Any, Any] = {}
        for _ in range(value):
            key, at = _cbor(data, at, depth + 1)
            if isinstance(key, bool) or not isinstance(key, (int, str)) or key in found:
                raise Refused("That is not what a passkey sends.")
            found[key], at = _cbor(data, at, depth + 1)
        return found, at
    if major == 7 and info in (20, 21, 22):
        return {20: False, 21: True, 22: None}[info], at
    raise Refused("That is not what a passkey sends.")


def cbor(data: bytes) -> Tuple[Any, bytes]:
    """The first CBOR value in ``data``, and what follows it."""
    value, at = _cbor(data, 0)
    return value, data[at:]


# ---------------------------------------------------------------- ES256: ECDSA on P-256

_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
_G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
      0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)
_Point = Optional[Tuple[int, int]]      # None: the point at infinity


def on_curve(x: int, y: int) -> bool:
    return 0 <= x < _P and 0 <= y < _P and (y * y - (x * x * x - 3 * x + _B)) % _P == 0


def _add(first: _Point, second: _Point) -> _Point:
    if first is None:
        return second
    if second is None:
        return first
    x1, y1 = first
    x2, y2 = second
    if x1 == x2:
        if (y1 + y2) % _P == 0:
            return None
        slope = (3 * x1 * x1 - 3) * pow(2 * y1, -1, _P) % _P
    else:
        slope = (y2 - y1) * pow(x2 - x1, -1, _P) % _P
    x3 = (slope * slope - x1 - x2) % _P
    return x3, (slope * (x1 - x3) - y1) % _P


def _times(count: int, point: _Point) -> _Point:
    result: _Point = None
    while count:
        if count & 1:
            result = _add(result, point)
        point = _add(point, point)
        count >>= 1
    return result


def _der_pair(data: bytes) -> Tuple[int, int]:
    """The two numbers of an ECDSA signature as it is written (ASN.1: a sequence of two integers)."""
    try:
        def length(at: int) -> Tuple[int, int]:
            if data[at] < 0x80:
                return data[at], at + 1
            if data[at] == 0x81:
                return data[at + 1], at + 2
            raise ValueError("length")

        if data[0] != 0x30:
            raise ValueError("sequence")
        total, at = length(1)
        if at + total != len(data):
            raise ValueError("size")
        numbers = []
        for _ in range(2):
            if data[at] != 0x02:
                raise ValueError("integer")
            size, at = length(at + 1)
            if not 1 <= size <= 33 or at + size > len(data) or data[at] & 0x80:
                raise ValueError("integer size")
            numbers.append(int.from_bytes(data[at:at + size], "big"))
            at += size
        if at != len(data):
            raise ValueError("left over")
        return numbers[0], numbers[1]
    except (IndexError, ValueError):
        raise Refused("That signature is not one.") from None


def verify_es256(x: int, y: int, message: bytes, signature: bytes) -> bool:
    """True if ``signature`` is the P-256 key's (x, y) over ``message``."""
    if len(signature) > 80 or not on_curve(x, y):
        return False
    try:
        r, s = _der_pair(signature)
    except Refused:
        return False
    if not (1 <= r < _N and 1 <= s < _N):
        return False
    digest = int.from_bytes(hashlib.sha256(message).digest(), "big")
    inverse = pow(s, -1, _N)
    point = _add(_times(digest * inverse % _N, _G), _times(r * inverse % _N, (x, y)))
    return point is not None and point[0] % _N == r


# ---------------------------------------------------------------- RS256: RSA PKCS#1 v1.5

_SHA256_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


def verify_rs256(modulus: int, exponent: int, message: bytes, signature: bytes) -> bool:
    """True if ``signature`` is the RSA key's over ``message``. The padded block is built here
    and compared whole, which leaves nothing for a forged one to hide in."""
    size = (modulus.bit_length() + 7) // 8
    if not 2048 <= modulus.bit_length() <= 4096 or not 3 <= exponent < 1 << 32 or exponent % 2 == 0 or len(signature) != size:
        return False
    value = int.from_bytes(signature, "big")
    if value >= modulus:
        return False
    tail = _SHA256_INFO + hashlib.sha256(message).digest()
    expected = b"\x00\x01" + b"\xff" * (size - 3 - len(tail)) + b"\x00" + tail
    return hmac.compare_digest(pow(value, exponent, modulus).to_bytes(size, "big"), expected)


# ---------------------------------------------------------------- keys


def _key(cose: Any) -> Dict[str, Any]:
    """A public key as an authenticator writes it (COSE), as what is kept on disk."""
    if not isinstance(cose, dict):
        raise Refused("That passkey has a key this dashboard cannot read.")
    kind, algorithm = cose.get(1), cose.get(3)
    if kind == 2 and algorithm == -7 and cose.get(-1) == 1:
        x, y = cose.get(-2), cose.get(-3)
        if isinstance(x, bytes) and isinstance(y, bytes) and len(x) == 32 and len(y) == 32 \
                and on_curve(int.from_bytes(x, "big"), int.from_bytes(y, "big")):
            return {"alg": -7, "x": b64e(x), "y": b64e(y)}
    elif kind == 3 and algorithm == -257:
        modulus, exponent = cose.get(-1), cose.get(-2)
        if isinstance(modulus, bytes) and isinstance(exponent, bytes) and 256 <= len(modulus) <= 513 and 1 <= len(exponent) <= 4:
            number, power = int.from_bytes(modulus, "big"), int.from_bytes(exponent, "big")
            if 2048 <= number.bit_length() <= 4096 and power >= 3 and power % 2 == 1:
                return {"alg": -257, "n": b64e(modulus), "e": power}
    raise Refused("That passkey has a key this dashboard cannot read.")


def good_key(key: Any) -> bool:
    """True if ``key`` is a key as ``registration`` returns it (it comes back from a file)."""
    try:
        if not isinstance(key, dict):
            return False
        if key.get("alg") == -7:
            x, y = b64d(key.get("x"), 32), b64d(key.get("y"), 32)
            return len(x) == 32 and len(y) == 32 and on_curve(int.from_bytes(x, "big"), int.from_bytes(y, "big"))
        if key.get("alg") == -257:
            power = key.get("e")
            return (2048 <= int.from_bytes(b64d(key.get("n"), 513), "big").bit_length() <= 4096
                    and isinstance(power, int) and not isinstance(power, bool) and 3 <= power < 1 << 32 and power % 2 == 1)
    except Refused:
        return False
    return False


def _signed(key: Dict[str, Any], message: bytes, signature: bytes) -> bool:
    if not good_key(key):
        return False
    if key["alg"] == -7:
        return verify_es256(int.from_bytes(b64d(key["x"]), "big"), int.from_bytes(b64d(key["y"]), "big"), message, signature)
    return verify_rs256(int.from_bytes(b64d(key["n"]), "big"), key["e"], message, signature)


# ---------------------------------------------------------------- what the browser sends


def _client(raw: bytes, kind: str, challenge: bytes, origin: str) -> None:
    """The browser's own account of what it asked the device to do: it has to be this kind of
    request, for this challenge, from the page at this address."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise Refused("That is not what a passkey sends.") from None
    if not isinstance(data, dict) or data.get("type") != kind:
        raise Refused("That is not what a passkey sends.")
    try:
        answered = b64d(data.get("challenge"), 256)
    except Refused:
        answered = b""
    if not challenge or not hmac.compare_digest(answered, challenge):
        raise Refused("That took too long. Try again.")
    if data.get("origin") != origin or data.get("crossOrigin") is True:
        raise Refused("That passkey was used on another page than this one.")


def challenge_of(raw: bytes) -> str:
    """The challenge a browser says it answered, as it was handed out ("" if it names none).
    Only good for finding the one that was handed out: what it then has to be is checked
    by ``registration`` and ``assertion``."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return ""
    claimed = data.get("challenge") if isinstance(data, dict) else None
    return claimed if isinstance(claimed, str) and 0 < len(claimed) <= 128 and _B64.match(claimed) else ""


def _device(data: bytes, rp_id: str) -> Tuple[int, int, bytes]:
    """What the device says about itself: (flags, counter, the rest). It has to be about this
    site, and somebody has to have been there and shown that it is them."""
    if len(data) < 37 or not hmac.compare_digest(data[:32], hashlib.sha256(rp_id.encode("utf-8")).digest()):
        raise Refused("That passkey belongs to another address than this one.")
    flags = data[32]
    if not flags & 0x01:
        raise Refused("The device did not confirm that somebody was there.")
    if not flags & 0x04:
        raise Refused("The device did not check who it was (no fingerprint, face or PIN). Set one up on it and try again.")
    return flags, int.from_bytes(data[33:37], "big"), data[37:]


def registration(client_data: bytes, attestation: bytes, challenge: bytes, origin: str) -> Dict[str, Any]:
    """Check what the browser sends when a passkey was made. Returns what to keep of it:
    {"id", "key", "count", "rp"}. Refused if anything is not as it has to be."""
    rp_id = rp_of(origin)
    if rp_id is None:
        raise Refused("Passkeys need https (or http://localhost) and an address that is a name.")
    _client(client_data, "webauthn.create", challenge, origin)
    made, extra = cbor(attestation)
    if extra or not isinstance(made, dict) or not isinstance(made.get("authData"), bytes):
        raise Refused("That is not what a passkey sends.")
    flags, count, rest = _device(made["authData"], rp_id)
    if not flags & 0x40 or len(rest) < 18:
        raise Refused("That is not what a passkey sends.")
    size = int.from_bytes(rest[16:18], "big")
    ident, rest = rest[18:18 + size], rest[18 + size:]
    if not 1 <= size <= 1023 or len(ident) != size:
        raise Refused("That is not what a passkey sends.")
    cose, rest = cbor(rest)
    if rest and not flags & 0x80:           # only extensions may follow the key
        raise Refused("That is not what a passkey sends.")
    return {"id": b64e(ident), "key": _key(cose), "count": count, "rp": rp_id}


def assertion(credential: Dict[str, Any], client_data: bytes, device_data: bytes, signature: bytes,
              challenge: bytes, origin: str) -> int:
    """Check what the browser sends when a passkey is used to sign in. ``credential`` is what
    ``registration`` returned for it. Returns the device's new counter. Refused otherwise."""
    rp_id = rp_of(origin)
    if rp_id is None or rp_id != credential.get("rp"):
        raise Refused("That passkey belongs to another address than this one.")
    _client(client_data, "webauthn.get", challenge, origin)
    _flags, count, _rest = _device(device_data, rp_id)
    if not _signed(credential.get("key") or {}, device_data + hashlib.sha256(client_data).digest(), signature):
        raise Refused("That passkey could not be verified.")
    before = credential.get("count")
    before = before if isinstance(before, int) and not isinstance(before, bool) else 0
    # A device that counts its uses counts up. One that goes back has a copy somewhere.
    if (count or before) and count <= before:
        raise Refused("That passkey has been copied: its counter went back. Remove it and add it again.")
    return count

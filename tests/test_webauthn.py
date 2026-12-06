"""Passkeys: the signatures, what a browser sends, and signing in to the dashboard with one."""

import hashlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402
from support import Passkey, cbor_encode  # noqa: E402

from nijasc_tpm import tunnel, webapp, webauthn, webcli  # noqa: E402
from nijasc_tpm.ui import UI  # noqa: E402
from test_web import PASSWORD, WebBase  # noqa: E402

MESSAGE = b"the dashboard asks: is it you?"
# Made by OpenSSL 3.5 (openssl dgst -sha256 -sign), so that what checks signatures here is
# checked against something that is not itself.
EC_X = int("f54404a189fad52814dd75d998cc0f717bb98e0c93713d554d1e40df94cc1880", 16)
EC_Y = int("4e75fb57dcb6008b46d61053cf44d4e526ba2687b80a1535934acca1af43196b", 16)
EC_SIG = bytes.fromhex("3046022100ffb4652bc3c923139544d318016eaf38367bced23d2f4ae41dbf56b6ba3f28f5022100d642400287331fc37d70"
                       "0120fc95fa16e5f0750608edc5bb288ccda65ce96411")
RSA_N = int(
    "dfccc9362e1011e20a404ad0d7bd4a8d52c6677bfe42f0039715430fc7b8dec7e74c170ef8f238f2abe9c1515d2a325d0752d59a9bfff2b30b63e5fc1bfd91d2"
    "2ea5ba59e6ad6cfa9f27e913cb980d48ff14fe3b86fcef3c77acbfa580b968449d511f6bba4f7610321771c8f139807c4c7533cde56f20601d20fc77cfd3da9a"
    "9760b585a4ba77ccae0a8ee44d939f268d90fd7dbec167ed54e4f1e9dffd3b663a3fa1039c0b6724075751e7e9c6b841adec03b3d50a6525ab7fe916756f4dd2"
    "d9b232c278a09b173d0d913b5853a79a146c356c396313f42ae079fc13a94f49965bac20d857cbdc52491944b3a49451f3f97c1c78583e954bf963378eee45c5", 16)
RSA_D = int(
    "1835758d92118471b464ac8327572f5596bee60a546086c888a310e847d5406a14e3d6f9b465b551d0d55e275041e4854a29c477ef4892471a6411c881f99db8"
    "c3f982ed3f2602ec2063c7936fda5093951e3efb0ef8d4e33059e43841b2acac016d794de4af3c48f7b6300589cc8bd0c64f864d4f348466c937dc7f9460691c"
    "cc82954c39539dffe2bcabcf8a749a17362b75f708ecd866ec822b246782b044ffe7614bf546368c0f11c7bb2a629abc0031ae324e0fa87d44d428cf450bcb55"
    "adbec5df476ba5fe9ab689643e422e2080e096e3ac78ad476575bde1a52c197960b8a9878aa1d110b1ef03f1a6e7e6b1fb6de2b5b2c79b46eb12ffa312fa83a9", 16)
RSA_SIG = bytes.fromhex(
    "d15d51654ea25e57fba2a55c4e94abbdca69ddc5a425cc795a5c16b53fabd8488a9ce4750c8b1b211bd225461a764574e6ce34b3c1e7edda4bb4e2fec330b631"
    "bb0157423617b50b2aaf94a48188ca0c3f25e00e8a7fa341b8fa36e8f0ecd83ff54479b7792d03762655641f0b7a4abc81d440d4d06fb48998761f077ea5ba48"
    "6e498d162ae744e92e50e9bc5c6452797669d8c14dd8ddb541cfcb8aaddb1ce39256d62f59de264d451cd4aed129f04371d89fe75753f9cfcc7d4fc20a20f2b2"
    "3f6ccd7f56faf97f2e1f4553aeaf154c2dc2f162753ab5f91f7840b28da5bc950e7cd9986c21aee0835fbf66777f53d945e818b85379c4112e4a2c2de09289cb")
# RFC 6979, A.2.5: a key and its signatures over "sample" and "test"
RFC_SECRET = 0xC9AFA9D845BA75166B5C215767B1D6934E50C3DB36E89B127B8A622B120F6721
RFC_PUBLIC = (0x60FED4BA255A9D31C961EB74C6356D68C049B8923B61FA6CE669622E60F29FB6,
              0x7903FE1008B8BC99A41AE9E95628BC64F2F1B20C2D7E9F5177A3C294D4462299)
RFC_SAMPLE = (0xEFD48B2AACB6A8FD1140DD9CD45E81D69D2C877B56AAF991C34D0EA84EAF3716,
              0xF7CB1C942D657C41D436C7A1B6E29F65F3E900DBB9AFF4064DC4AB2F843ACDA8)
RFC_TEST = (0xF1ABB023518351CD71D881567B1EA663ED3EFCF6C5132B354F28D3B0B7D38367,
            0x019F4113742A2B14BD25926B49C649155F267E60D3814B4C0CC84250E46F0083)

ORIGIN = "https://tpm.example.com"


def der(r, s):
    def integer(number):
        raw = number.to_bytes((number.bit_length() + 8) // 8, "big")
        return b"\x02" + bytes([len(raw)]) + raw

    body = integer(r) + integer(s)
    return b"\x30" + bytes([len(body)]) + body


def rsa_sign(message, size=256):
    tail = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(message).digest()
    block = b"\x00\x01" + b"\xff" * (size - 3 - len(tail)) + b"\x00" + tail
    return pow(int.from_bytes(block, "big"), RSA_D, RSA_N).to_bytes(size, "big")


class SignatureTests(unittest.TestCase):
    def test_es256_against_openssl_and_the_published_examples(self):
        self.assertTrue(webauthn.verify_es256(EC_X, EC_Y, MESSAGE, EC_SIG))
        self.assertEqual(webauthn._times(RFC_SECRET, webauthn._G), RFC_PUBLIC)
        self.assertTrue(webauthn.verify_es256(*RFC_PUBLIC, b"sample", der(*RFC_SAMPLE)))
        self.assertTrue(webauthn.verify_es256(*RFC_PUBLIC, b"test", der(*RFC_TEST)))
        self.assertIsNone(webauthn._times(webauthn._N, webauthn._G))                      # the curve has that many points

    def test_es256_refuses_everything_else(self):
        self.assertFalse(webauthn.verify_es256(EC_X, EC_Y, MESSAGE + b"!", EC_SIG))        # another message
        self.assertFalse(webauthn.verify_es256(*RFC_PUBLIC, MESSAGE, EC_SIG))              # another key
        self.assertFalse(webauthn.verify_es256(*RFC_PUBLIC, b"sample", der(*RFC_TEST)))    # the signature of another message
        for at in (5, 20, 40, len(EC_SIG) - 1):
            changed = bytearray(EC_SIG)
            changed[at] ^= 1
            self.assertFalse(webauthn.verify_es256(EC_X, EC_Y, MESSAGE, bytes(changed)), at)
        r, s = RFC_SAMPLE
        for pair in ((0, s), (r, 0), (webauthn._N, s), (r, webauthn._N), (r + webauthn._N, s)):
            self.assertFalse(webauthn.verify_es256(*RFC_PUBLIC, b"sample", der(*pair)), pair)
        for not_one in (b"", b"\x30", b"\x30\x00", EC_SIG[:-1], EC_SIG + b"\x00", b"\x31" + EC_SIG[1:], b"x" * 70, b"\x30\x06\x02\x01\x01\x02\x01"):
            self.assertFalse(webauthn.verify_es256(EC_X, EC_Y, MESSAGE, not_one), not_one)
        # a key that is no point of the curve signs nothing
        self.assertFalse(webauthn.verify_es256(EC_X, EC_Y + 1, MESSAGE, EC_SIG))
        self.assertFalse(webauthn.verify_es256(0, 0, MESSAGE, EC_SIG))
        self.assertFalse(webauthn.on_curve(webauthn._P, 1))

    def test_rs256_against_openssl(self):
        self.assertTrue(webauthn.verify_rs256(RSA_N, 65537, MESSAGE, RSA_SIG))
        self.assertEqual(rsa_sign(MESSAGE), RSA_SIG)                                       # the test's own signer does what OpenSSL does
        self.assertFalse(webauthn.verify_rs256(RSA_N, 65537, MESSAGE + b"!", RSA_SIG))
        self.assertFalse(webauthn.verify_rs256(RSA_N, 3, MESSAGE, RSA_SIG))
        self.assertFalse(webauthn.verify_rs256(RSA_N, 65536, MESSAGE, RSA_SIG))            # an even exponent is no exponent
        self.assertFalse(webauthn.verify_rs256(RSA_N, 65537, MESSAGE, RSA_SIG[1:]))
        self.assertFalse(webauthn.verify_rs256(RSA_N, 65537, MESSAGE, b"\xff" * 256))      # not below the modulus
        self.assertFalse(webauthn.verify_rs256(RSA_N >> 1100, 65537, MESSAGE, RSA_SIG))    # a key too short to trust
        # a block that ends in the right hash and is padded wrongly: with the exponent 3 such a
        # thing can be made up without the key, where the padding is not compared whole
        tail = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(MESSAGE).digest()
        loose = b"\x00\x01\xff\x00" + tail + b"\x00" * (256 - 4 - len(tail))
        forged = pow(int.from_bytes(loose, "big"), RSA_D, RSA_N).to_bytes(256, "big")
        self.assertFalse(webauthn.verify_rs256(RSA_N, 65537, MESSAGE, forged))


class EncodingTests(unittest.TestCase):
    def test_cbor_as_an_authenticator_writes_it(self):
        value = {"fmt": "none", "attStmt": {}, "authData": b"\x00" * 300, 1: 2, -3: -257, "list": [0, 23, 24, 255, 256, 65536, True, False]}
        self.assertEqual(webauthn.cbor(cbor_encode(value) + b"rest"), (value, b"rest"))
        self.assertEqual(webauthn.cbor(b"\xf6"), (None, b""))
        self.assertEqual(webauthn.cbor(bytes.fromhex("1b0000000100000000")), (1 << 32, b""))

    def test_cbor_refuses_what_it_does_not_know(self):
        deep = b"\x81" * 12 + b"\x00"
        for bad in (b"", b"\x18", b"\x58\x05abc", b"\x7f", b"\x5f", b"\x9f", b"\xbf", b"\xc0\x00", b"\xf9\x00\x00", b"\xfb" + b"\x00" * 8,
                    b"\xf7", b"\x1c", deep, b"\xa2\x01\x02\x01\x03", b"\xa1\x40\x00", b"\xa1\xf5\x00", b"\x62\xff\xfe",
                    b"\x98\x41" + b"\x00" * 65, b"\x5a\x00\x10\x00\x00", b"\xb8\x41"):
            with self.assertRaises(webauthn.Refused, msg=bad):
                webauthn.cbor(bad)

    def test_base64_as_browsers_write_it(self):
        self.assertEqual(webauthn.b64d(webauthn.b64e(b"\xfb\xff\x00 any bytes")), b"\xfb\xff\x00 any bytes")
        self.assertEqual(webauthn.b64d(""), b"")
        for bad in (None, 5, b"abcd", "a", "ab+d", "ab/d", "ab=d", "ab d", "a" * 30000):
            with self.assertRaises(webauthn.Refused, msg=bad):
                webauthn.b64d(bad)

    def test_where_passkeys_can_be_had(self):
        for origin, name in [("https://tpm.example.com", "tpm.example.com"), ("https://tpm.example.com:8443", "tpm.example.com"),
                             ("http://localhost:8787", "localhost"), ("http://localhost", "localhost"), ("https://quiet-river-1234.trycloudflare.com", "quiet-river-1234.trycloudflare.com")]:
            self.assertEqual(webauthn.rp_of(origin), name, origin)
        for origin in ("http://tpm.example.com", "http://127.0.0.1:8787", "https://127.0.0.1", "https://192.168.1.5:8787", "https://[::1]:8787",
                       "https://tpm.example.com/", "https://tpm.example.com/path", "https://TPM.example.com", "https://user@tpm.example.com",
                       "ftp://tpm.example.com", "null", "", None, 5, "https://", "https://-bad.example.com", "https://a..b", "https://exa mple.com"):
            self.assertIsNone(webauthn.rp_of(origin), origin)


class PasskeyTests(unittest.TestCase):
    """What the browser sends when a passkey is made and when it is used."""

    def setUp(self):
        self.key = Passkey()
        self.challenge = bytes(range(32))
        self.asked = webauthn.b64e(self.challenge)

    def made(self, key=None, origin=ORIGIN, **changes):
        key = key or self.key
        options = {"publicKey": {"challenge": self.asked, "rp": {"id": changes.pop("rp", webauthn.rp_of(origin) or "x")}}}
        sent = key.create(options, origin)
        return webauthn.b64d(sent["client"]), webauthn.b64d(sent["attestation"])

    def credential(self, key=None, origin=ORIGIN):
        return webauthn.registration(*self.made(key, origin), self.challenge, origin)

    def used(self, key=None, origin=ORIGIN, rp=None):
        key = key or self.key
        sent = key.get({"publicKey": {"challenge": self.asked, "rpId": rp or webauthn.rp_of(origin)}}, origin)
        return webauthn.b64d(sent["client"]), webauthn.b64d(sent["device"]), webauthn.b64d(sent["signature"])

    def test_a_passkey_is_made_and_then_signs_in(self):
        kept = self.credential()
        self.assertEqual(sorted(kept), ["count", "id", "key", "rp"])
        self.assertEqual((kept["id"], kept["rp"], kept["count"], kept["key"]["alg"]), (webauthn.b64e(b"passkey-number-one"), "tpm.example.com", 0, -7))
        self.assertTrue(webauthn.good_key(kept["key"]))
        json.dumps(kept)                                                                    # it goes into a file as it is
        self.assertEqual(webauthn.assertion(kept, *self.used(), self.challenge, ORIGIN), 0)
        # on this machine without https
        local = self.credential(origin="http://localhost:8787")
        self.assertEqual(local["rp"], "localhost")
        self.assertEqual(webauthn.assertion(local, *self.used(origin="http://localhost:8787"), self.challenge, "http://localhost:8787"), 0)

    def test_a_device_that_counts_its_uses(self):
        key = Passkey(counts=True)
        kept = self.credential(key)
        self.assertEqual(kept["count"], 1)
        kept["count"] = webauthn.assertion(kept, *self.used(key), self.challenge, ORIGIN)
        self.assertEqual(kept["count"], 2)
        # a copy of the device that is behind: its counter went back
        key.count = 0
        with self.assertRaises(webauthn.Refused) as raised:
            webauthn.assertion(kept, *self.used(key), self.challenge, ORIGIN)
        self.assertIn("copied", str(raised.exception))

    def test_what_is_not_this_passkey_at_this_page_for_this_challenge(self):
        kept = self.credential()
        client, device, signature = self.used()

        def refused(*args, words=""):
            with self.assertRaises(webauthn.Refused) as raised:
                webauthn.assertion(*args)
            self.assertIn(words, str(raised.exception))

        refused(kept, client, device, signature, bytes(32), ORIGIN, words="too long")                      # another challenge
        refused(kept, client, device, signature, b"", ORIGIN, words="too long")
        refused(kept, client, device, signature, self.challenge, "https://evil.example.com", words="another address")
        refused(kept, client, device, signature, self.challenge, "http://127.0.0.1:8787", words="another address")
        # the browser says it was on another page (the device signed for this site all the same)
        elsewhere = Passkey.client("webauthn.get", self.asked, "https://evil.example.com")
        refused(kept, elsewhere, device, self.key.sign(device + hashlib.sha256(elsewhere).digest()), self.challenge, ORIGIN, words="another page")
        framed = Passkey.client("webauthn.get", self.asked, ORIGIN, crossOrigin=True)
        refused(kept, framed, device, self.key.sign(device + hashlib.sha256(framed).digest()), self.challenge, ORIGIN, words="another page")
        # what was signed when the passkey was made does not sign in
        making = Passkey.client("webauthn.create", self.asked, ORIGIN)
        refused(kept, making, device, self.key.sign(device + hashlib.sha256(making).digest()), self.challenge, ORIGIN)
        # the device signed for another site
        other = self.used(rp="evil.example.com")
        refused(kept, *other, self.challenge, ORIGIN, words="another address")
        # another device, with the same name for its passkey
        thief = Passkey(secret=12345)
        refused(kept, *self.used(thief), self.challenge, ORIGIN, words="could not be verified")
        # the signature is of something else, or is none
        refused(kept, client, device, self.key.sign(b"something else"), self.challenge, ORIGIN, words="could not be verified")
        refused(kept, client, device, b"", self.challenge, ORIGIN, words="could not be verified")
        refused(kept, client, device[:36], signature, self.challenge, ORIGIN)
        refused(kept, b"not json", device, signature, self.challenge, ORIGIN)
        refused(kept, b"[]", device, signature, self.challenge, ORIGIN)
        # a key in the file that is none
        refused(dict(kept, key={"alg": -7, "x": "AA", "y": "AA"}), client, device, signature, self.challenge, ORIGIN, words="could not be verified")
        refused(dict(kept, key=None), client, device, signature, self.challenge, ORIGIN, words="could not be verified")
        refused(dict(kept, rp="other.example.com"), client, device, signature, self.challenge, ORIGIN, words="another address")
        # and it still works as it should
        self.assertEqual(webauthn.assertion(kept, client, device, signature, self.challenge, ORIGIN), 0)

    def test_somebody_has_to_be_there_and_has_to_be_known_to_the_device(self):
        kept = self.credential()
        away = Passkey()
        away.present = False
        with self.assertRaises(webauthn.Refused) as raised:
            webauthn.assertion(kept, *self.used(away), self.challenge, ORIGIN)
        self.assertIn("somebody was there", str(raised.exception))
        unchecked = Passkey(verifies=False)
        with self.assertRaises(webauthn.Refused) as raised:
            webauthn.assertion(kept, *self.used(unchecked), self.challenge, ORIGIN)
        self.assertIn("fingerprint, face or PIN", str(raised.exception))
        with self.assertRaises(webauthn.Refused):
            self.credential(unchecked)

    def test_what_is_no_new_passkey(self):
        client, attestation = self.made()
        for args in [
            (client, attestation, bytes(32), ORIGIN),                                           # another challenge
            (client, attestation, self.challenge, "https://evil.example.com"),
            (client, attestation, self.challenge, "http://tpm.example.com"),                     # no https: no passkeys
            (Passkey.client("webauthn.get", self.asked, ORIGIN), attestation, self.challenge, ORIGIN),
            (client, attestation + b"\x00", self.challenge, ORIGIN),
            (client, attestation[:-10], self.challenge, ORIGIN),
            (client, cbor_encode({"fmt": "none"}), self.challenge, ORIGIN),
            (client, cbor_encode([1, 2]), self.challenge, ORIGIN),
            (client, b"", self.challenge, ORIGIN),
            # what a device says when a passkey is used, not when one is made: no key in it
            (client, cbor_encode({"fmt": "none", "attStmt": {}, "authData": self.key.device("tpm.example.com")}), self.challenge, ORIGIN),
        ]:
            with self.assertRaises(webauthn.Refused, msg=args[1][:20]):
                webauthn.registration(*args)
        # made for another site
        with self.assertRaises(webauthn.Refused):
            webauthn.registration(*self.made(rp="evil.example.com"), self.challenge, ORIGIN)

    def test_keys_this_dashboard_cannot_read(self):
        x, y = self.key.public
        good = {1: 2, 3: -7, -1: 1, -2: x.to_bytes(32, "big"), -3: y.to_bytes(32, "big")}
        self.assertEqual(webauthn._key(good)["alg"], -7)
        modulus = RSA_N.to_bytes(256, "big")
        self.assertEqual(webauthn._key({1: 3, 3: -257, -1: modulus, -2: b"\x01\x00\x01"}), {"alg": -257, "n": webauthn.b64e(modulus), "e": 65537})
        for bad in [
            {**good, 3: -8}, {**good, -1: 2}, {**good, -3: (y + 1).to_bytes(32, "big")}, {**good, -2: b"short"},
            {1: 1, 3: -8, -1: 6, -2: bytes(32)},                                                # Ed25519: not one of the two kinds
            {1: 3, 3: -257, -1: modulus[:128], -2: b"\x01\x00\x01"}, {1: 3, 3: -257, -1: modulus, -2: b"\x02"}, {1: 3, 3: -7, -1: modulus, -2: b"\x03"},
            {}, [], None, "key",
        ]:
            with self.assertRaises(webauthn.Refused, msg=bad):
                webauthn._key(bad)
        for bad in (None, {}, {"alg": -7}, {"alg": -7, "x": 5, "y": 5}, {"alg": -257, "n": webauthn.b64e(modulus), "e": True},
                    {"alg": -257, "n": webauthn.b64e(modulus), "e": 4}, {"alg": -257, "n": "AAAA", "e": 65537}, {"alg": -8, "x": "AA"}):
            self.assertFalse(webauthn.good_key(bad), bad)

    def test_an_rsa_passkey_signs_in_too(self):
        # Windows Hello on older hardware makes these. The key is kept as it is read, and its signature checked.
        kept = self.credential()
        kept["key"] = webauthn._key({1: 3, 3: -257, -1: RSA_N.to_bytes(256, "big"), -2: b"\x01\x00\x01"})
        client, device, _ = self.used()
        signature = rsa_sign(device + hashlib.sha256(client).digest())
        self.assertEqual(webauthn.assertion(kept, client, device, signature, self.challenge, ORIGIN), 0)
        with self.assertRaises(webauthn.Refused):
            webauthn.assertion(kept, client, device, rsa_sign(b"something else"), self.challenge, ORIGIN)


class DashboardTests(WebBase):
    """Signing in to the dashboard with a passkey, and looking after the passkeys."""
    scenario = "try:Notch; in:Notch; echo"

    def here(self, name="localhost"):
        return {"Host": "%s:%d" % (name, self.port), "Origin": "http://%s:%d" % (name, self.port)}

    @property
    def origin(self):
        return "http://localhost:%d" % self.port

    async def post(self, path, body, **more):
        return await self.call("POST", path, body, headers=self.here(), **more)

    async def add(self, key, name="My phone"):
        status, options, _ = await self.post("/api/passkey/options", {"for": "add", "password": PASSWORD})
        self.assertEqual(status, 200, options)
        return await self.post("/api/passkey/add", dict(key.create(options, self.origin), name=name))

    async def sign_in(self, key, **changes):
        status, options, _ = await self.post("/api/passkey/options", {"for": "login"}, cookie="")
        self.assertEqual(status, 200, options)
        return await self.post("/api/passkey/login", dict(key.get(options, self.origin), **changes), cookie="")

    async def test_add_one_sign_in_with_it_and_remove_it(self):
        key = Passkey(counts=True)
        # nobody is signed in: nothing about passkeys but whether one may sign in
        self.assertEqual((await self.call("GET", "/api/session"))[1]["passkey"], False)
        self.assertEqual((await self.call("GET", "/api/passkeys"))[0], 401)
        self.assertEqual((await self.post("/api/passkey/options", {"for": "add", "password": PASSWORD}))[0], 401)
        self.assertEqual((await self.post("/api/passkey/add", {"client": "", "attestation": ""}))[0], 401)
        self.assertEqual((await self.post("/api/passkey/remove", {"id": "x"}))[0], 401)
        status, data, _ = await self.post("/api/passkey/options", {"for": "login"})
        self.assertEqual((status, "No passkey was added" in data["error"]), (404, True))
        await self.login()
        self.assertEqual((await self.call("GET", "/api/passkeys"))[1], {"limit": 10, "passkeys": []})
        # a new passkey needs the password once more
        status, data, _ = await self.post("/api/passkey/options", {"for": "add", "password": "not-the-password"})
        self.assertEqual((status, data["error"]), (403, "Wrong password."))
        self.assertEqual((await self.post("/api/passkey/options", {"for": "add"}))[0], 400)
        self.assertEqual((await self.post("/api/passkey/options", {"for": "something"}))[0], 400)
        status, options, _ = await self.post("/api/passkey/options", {"for": "add", "password": PASSWORD})
        public = options["publicKey"]
        self.assertEqual((public["rp"], public["attestation"], public["authenticatorSelection"]["userVerification"], public["excludeCredentials"]),
                         ({"id": "localhost", "name": "nijasc-tpm"}, "none", "required", []))
        self.assertEqual([entry["alg"] for entry in public["pubKeyCredParams"]], [-7, -257])
        self.assertEqual(len(webauthn.b64d(public["challenge"])), 32)
        status, data, _ = await self.post("/api/passkey/add", dict(key.create(options, self.origin), name="  My\x00 phone\n "))
        self.assertEqual(status, 200, data)
        listed = data["passkeys"]
        self.assertEqual([(entry["name"], entry["origin"], entry["used"]) for entry in listed], [("My phone", self.origin, None)])
        self.assertEqual(sorted(listed[0]), ["added", "id", "name", "origin", "used"])          # the key itself stays on the server
        # the same answer a second time: the challenge is used up
        self.assertEqual((await self.post("/api/passkey/add", dict(key.create(options, self.origin))))[0], 400)
        # the same passkey a second time, with a challenge of its own
        status, data, _ = await self.add(key)
        self.assertEqual((status, data["error"]), (409, "That passkey is here already."))
        # it is kept where the password is, readable by the bot's user only
        kept = tunnel.load_secrets(self.paths)["passkeys"]
        self.assertEqual((len(kept), kept[0]["rp"], kept[0]["count"]), (1, "localhost", 1))
        self.assertGreater(key.count, 1)
        self.assertEqual(tunnel.secrets_path(self.paths).stat().st_mode & 0o777, 0o600)

        # signed out: the sign-in form learns that a passkey may sign in, and one does
        self.cookie = ""
        self.assertEqual((await self.call("GET", "/api/session"))[1]["passkey"], True)
        status, options, _ = await self.post("/api/passkey/options", {"for": "login"})
        public = options["publicKey"]
        self.assertEqual((status, public["rpId"], public["userVerification"], public["allowCredentials"]),
                         (200, "localhost", "required", [{"type": "public-key", "id": listed[0]["id"]}]))
        answer = key.get(options, self.origin)
        status, data, headers = await self.post("/api/passkey/login", answer)
        self.assertEqual((status, data), (200, {"ok": True}))
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", headers["Set-Cookie"])
        self.cookie = headers["Set-Cookie"].split(";")[0]
        self.assertEqual((await self.call("GET", "/api/state"))[0], 200)
        used = (await self.call("GET", "/api/passkeys"))[1]["passkeys"][0]
        self.assertTrue(used["used"] and used["added"])
        self.assertEqual(tunnel.load_secrets(self.paths)["passkeys"][0]["count"], key.count)     # the device counts its uses
        # the very same answer again signs nobody in: a challenge is good once
        status, data, headers = await self.post("/api/passkey/login", answer, cookie="")
        self.assertEqual((status, "too long" in data["error"]), (400, True))
        self.assertNotIn("Set-Cookie", headers)

        # remove it: it no longer signs in, and the form no longer offers it
        self.assertEqual((await self.post("/api/passkey/remove", {"id": "not-one"}))[0], 404)
        status, data, _ = await self.post("/api/passkey/remove", {"id": listed[0]["id"]})
        self.assertEqual((status, data["passkeys"]), (200, []))
        self.assertNotIn("passkeys", tunnel.load_secrets(self.paths))
        self.assertEqual((await self.call("GET", "/api/session", cookie=""))[1]["passkey"], False)
        self.assertEqual((await self.post("/api/passkey/options", {"for": "login"}, cookie=""))[0], 404)

    async def test_only_this_passkey_at_this_address(self):
        key = Passkey()
        await self.login()
        self.assertEqual((await self.add(key))[0], 200)
        self.cookie = ""
        # another device that claims to be the same passkey
        status, data, headers = await self.sign_in(Passkey(secret=4242))
        self.assertEqual((status, "could not be verified" in data["error"]), (401, True))
        self.assertNotIn("Set-Cookie", headers)
        # a passkey nobody added
        status, data, _ = await self.sign_in(Passkey(ident=b"somebody-else"))
        self.assertEqual((status, data["error"]), (401, "That passkey is not known here."))
        # an answer without its parts
        for missing, refused in (("client", 400), ("signature", 401)):
            status, _, headers = await self.sign_in(key, **{missing: None})
            self.assertEqual(status, refused, missing)
            self.assertNotIn("Set-Cookie", headers)
        # the dashboard reached under another name: the passkey is not offered there, and an
        # answer made for the right name is not taken there either
        other = {"Host": "other.example.com", "Origin": "https://other.example.com"}
        self.assertEqual((await self.call("POST", "/api/passkey/options", {"for": "login"}, headers=other, cookie=""))[0], 404)
        status, options, _ = await self.post("/api/passkey/options", {"for": "login"}, cookie="")
        status, data, headers = await self.call("POST", "/api/passkey/login", key.get(options, self.origin), headers=other, cookie="")
        self.assertEqual(status, 400)
        self.assertNotIn("Set-Cookie", headers)
        # under a number there are no passkeys at all, and none can be added
        self.assertEqual((await self.call("POST", "/api/passkey/options", {"for": "login"}, cookie=""))[0], 400)
        await self.login()
        self.assertEqual((await self.call("POST", "/api/passkey/options", {"for": "add", "password": PASSWORD}))[0], 400)
        # from another site: refused like every such request
        status, _, _ = await self.call("POST", "/api/passkey/options", {"for": "login"},
                                       headers={"Host": "localhost:%d" % self.port, "Origin": "https://evil.example.com"}, cookie="")
        self.assertEqual(status, 403)
        # and after all of that the right one still signs in
        self.cookie = ""
        self.assertEqual((await self.sign_in(key))[0], 200)

    async def test_wrong_tries_lock_the_sign_in_like_wrong_passwords(self):
        key = Passkey()
        await self.login()
        self.assertEqual((await self.add(key))[0], 200)
        self.cookie = ""
        for _ in range(webapp.MAX_FAILURES):
            self.assertEqual((await self.sign_in(Passkey(secret=77)))[0], 401)
        # locked: for the passkey and for the password alike
        status, options, _ = await self.post("/api/passkey/options", {"for": "login"}, cookie="")
        status, data, headers = await self.post("/api/passkey/login", key.get(options, self.origin), cookie="")
        self.assertEqual(status, 429)
        self.assertIn("Retry-After", headers)
        self.assertEqual((await self.login())[0], 429)

    async def test_a_sign_in_that_is_under_way_while_the_password_is_changed_does_not_outlive_it(self):
        from unittest import mock

        key = Passkey()
        await self.login()
        self.assertEqual((await self.add(key))[0], 200)
        self.cookie = ""
        quiet = UI(assume_yes=True)
        quiet.note = lambda text: None
        real_verify, real_assertion = webapp.verify_password, webauthn.assertion

        # The password: checking it takes a third of a second. It is set anew in that time by the
        # owner; whoever knew the old one must not come out of the check with a session.
        def verify_while_changed(password, stored):
            right = real_verify(password, stored)
            webcli.set_password(self.paths, quiet, password="the-owners-new-password-1")
            return right

        with mock.patch.object(webapp, "verify_password", verify_while_changed):
            status, _, headers = await self.call("POST", "/api/login", {"password": PASSWORD}, cookie="")
        self.assertEqual(status, 200)                                           # the old password was right when it was typed
        stale = headers["Set-Cookie"].split(";")[0]
        self.assertEqual((await self.call("GET", "/api/state", cookie=stale))[0], 401)     # ... and its session ended with it
        self.assertNotIn("passkeys", tunnel.load_secrets(self.paths))

        # The passkey: its signature is checked while the password is set anew, which removes
        # every passkey. It does not sign in, and it does not write itself back into the file.
        self.assertEqual((await self.login("the-owners-new-password-1"))[0], 200)
        status, options, _ = await self.post("/api/passkey/options", {"for": "add", "password": "the-owners-new-password-1"})
        self.assertEqual((await self.post("/api/passkey/add", key.create(options, self.origin)))[0], 200)
        self.cookie = ""

        def assertion_while_changed(*args, **kwargs):
            count = real_assertion(*args, **kwargs)
            webcli.set_password(self.paths, quiet, password="the-owners-third-password-1")
            return count

        with mock.patch.object(webauthn, "assertion", assertion_while_changed):
            status, data, headers = await self.sign_in(key)
        self.assertEqual(status, 401, data)
        self.assertNotIn("Set-Cookie", headers)
        self.assertIn("was removed, or the password was changed", data["error"])
        kept = tunnel.load_secrets(self.paths)
        self.assertNotIn("passkeys", kept)
        self.assertTrue(webapp.verify_password("the-owners-third-password-1", kept["password"]))

    async def test_a_stranger_asking_in_a_loop_does_not_push_out_the_owners_challenge(self):
        app = webapp.WebApp(self.sup)
        mine = app._challenge("login", self.origin, "198.51.100.7")
        adding = app._challenge("add", self.origin, "198.51.100.7")
        for _ in range(webapp.MAX_CHALLENGES * 3):
            app._challenge("login", self.origin, "203.0.113.99")              # somebody else, again and again
        self.assertIn(mine, app._challenges)
        self.assertIn(adding, app._challenges)
        self.assertEqual(sum(1 for entry in app._challenges.values() if entry[3] == "203.0.113.99"), webapp.CHALLENGES_EACH)
        # many strangers together fill what there is for signing in, and still not the pool for adding
        for index in range(webapp.MAX_CHALLENGES * 2):
            app._challenge("login", self.origin, "203.0.113.%d" % (index % 250))
        self.assertLessEqual(sum(1 for entry in app._challenges.values() if entry[1] == "login"), webapp.MAX_CHALLENGES)
        self.assertIn(adding, app._challenges)
        # an answer to a challenge that is not there is no wrong try: nobody is locked out by it
        await self.login()
        self.assertEqual((await self.add(Passkey()))[0], 200)
        self.cookie = ""
        for _ in range(webapp.MAX_FAILURES + 2):
            status, options, _ = await self.post("/api/passkey/options", {"for": "login"}, cookie="")
            answer = Passkey().get(dict(options, publicKey=dict(options["publicKey"], challenge=webauthn.b64e(b"x" * 32))), self.origin)
            self.assertEqual((await self.post("/api/passkey/login", answer, cookie=""))[0], 400)
        self.assertEqual((await self.sign_in(Passkey()))[0], 200)

    async def test_two_writers_of_the_secrets_take_turns(self):
        import threading

        def many(prefix):
            for index in range(40):
                tunnel.update_secrets(self.paths, **{"%s%d" % (prefix, index): index})

        threads = [threading.Thread(target=many, args=(prefix,)) for prefix in ("a", "b", "c")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        kept = tunnel.load_secrets(self.paths)
        self.assertEqual(sum(1 for key in kept if key[0] in "abc" and key[1:].isdigit()), 120)      # nothing one wrote was lost to another
        self.assertTrue(kept["password"])
        # a change that finds things otherwise than it needs them writes nothing
        before = tunnel.secrets_path(self.paths).read_text()
        self.assertIs(tunnel.change_secrets(self.paths, lambda data: data.update(x=1) or False), False)
        self.assertEqual(tunnel.secrets_path(self.paths).read_text(), before)

    async def test_no_more_than_ten_and_what_is_in_the_file_is_checked(self):
        await self.login()
        for index in range(webapp.MAX_PASSKEYS):
            status, data, _ = await self.add(Passkey(secret=1000 + index, ident=b"key-%d" % index), name="")
            self.assertEqual(status, 200, data)
        self.assertEqual([entry["name"] for entry in data["passkeys"]][:2] + [data["passkeys"][-1]["name"]], ["Passkey 1", "Passkey 2", "Passkey 10"])
        status, data, _ = await self.post("/api/passkey/options", {"for": "add", "password": PASSWORD})
        self.assertEqual((status, "Remove one first" in data["error"]), (409, True))
        # somebody wrote into the file: what is no passkey is not one
        kept = tunnel.load_secrets(self.paths)["passkeys"]
        tunnel.update_secrets(self.paths, passkeys=[
            kept[0], "junk", {"id": "x"}, dict(kept[1], key={"alg": -7, "x": "AA", "y": "AA"}), dict(kept[2], origin="http://evil.example.com"),
            dict(kept[3], rp="other"), dict(kept[4], id=5), dict(kept[5], name=["not", "text"], added="then")])
        listed = (await self.call("GET", "/api/passkeys"))[1]["passkeys"]
        self.assertEqual([(entry["name"], entry["added"]) for entry in listed], [("Passkey 1", kept[0]["added"]), ("Passkey", None)])
        tunnel.update_secrets(self.paths, passkeys="none")
        self.assertEqual((await self.call("GET", "/api/passkeys"))[1]["passkeys"], [])

    async def test_a_new_password_removes_the_passkeys_and_ends_what_they_signed_in(self):
        key = Passkey()
        await self.login()
        self.assertEqual((await self.add(key))[0], 200)
        status, _, headers = await self.sign_in(key)
        self.assertEqual(status, 200)
        self.cookie = headers["Set-Cookie"].split(";")[0]
        self.assertEqual((await self.call("GET", "/api/state"))[0], 200)
        said = []
        ui = UI(assume_yes=True)
        ui.note = said.append
        webcli.set_password(self.paths, ui, password="a-new-password-of-the-owner")
        self.assertIn("1 passkey that could sign in to the dashboard was removed", " ".join(said))
        self.assertNotIn("passkeys", tunnel.load_secrets(self.paths))
        self.assertEqual((await self.call("GET", "/api/state"))[0], 401)                       # its session ended with the password
        self.assertEqual((await self.call("GET", "/api/session"))[1]["passkey"], False)
        self.assertEqual((await self.post("/api/passkey/options", {"for": "login"}, cookie=""))[0], 404)


if __name__ == "__main__":
    unittest.main()

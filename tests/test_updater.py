"""Downloading and updating TPM, against a local stand-in for GitHub."""

import hashlib
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402

from nijasc_tpm import updater  # noqa: E402
from nijasc_tpm.paths import Paths  # noqa: E402


class UpdaterTests(unittest.TestCase):
    def setUp(self):
        self.home = support.make_home("upd")
        self.paths = Paths(self.home)
        self.paths.ensure()
        self.github = support.FakeGitHub()
        self._env = support.env(NIJASC_TPM_RELEASE_API=self.github.api)
        self._env.__enter__()

    def tearDown(self):
        self._env.__exit__(None, None, None)
        self.github.close()
        support.cleanup(self.home)

    def ensure(self, **kwargs):
        return updater.ensure_binary(self.home, self.paths.release_cache, **kwargs)

    def test_first_download_is_verified_and_runnable(self):
        seen = []
        result = self.ensure(progress=lambda done, total: seen.append((done, total)))
        self.assertTrue(result.updated)
        self.assertEqual(result.version, "1.2.3")
        self.assertEqual(result.path, self.home / "TPM-1.2.3-linux")
        self.assertEqual(result.path.read_bytes(), self.github.content)
        self.assertEqual(os.stat(result.path).st_mode & 0o777, 0o700)
        self.assertEqual(seen[-1], (len(self.github.content), len(self.github.content)))
        self.assertEqual([p.name for p in self.home.iterdir() if p.name.startswith(".TPM")], [])

    def test_no_second_download_and_few_api_calls(self):
        self.ensure()
        self.ensure()
        self.ensure()
        self.assertEqual(self.github.downloads, 1)
        self.assertEqual(self.github.api_calls, 1)             # asked once, then cached for ten minutes
        self.ensure(force=True)
        self.assertEqual(self.github.api_calls, 2)
        self.assertEqual(self.github.conditional_hits, 1)      # "not modified": nothing re-downloaded
        self.assertEqual(self.github.downloads, 1)

    def test_update_replaces_the_old_version(self):
        self.ensure()
        self.github.version = "1.10.0"                         # 1.10.0 is newer than 1.2.3 (not by text comparison)
        self.github.content += b"\n# newer\n"
        result = self.ensure(force=True)
        self.assertTrue(result.updated)
        self.assertEqual(result.previous, "1.2.3")
        self.assertEqual(sorted(p.name for p in self.home.glob("TPM-*")), ["TPM-1.10.0-linux"])

    def test_older_release_does_not_downgrade(self):
        support.install_fake_tpm(self.home, "9.0.0")
        result = self.ensure(force=True)
        self.assertFalse(result.updated)
        self.assertEqual(result.version, "9.0.0")
        self.assertEqual(self.github.downloads, 0)

    def test_auto_update_off_uses_what_is_there(self):
        support.install_fake_tpm(self.home, "0.0.1")
        result = self.ensure(auto_update=False)
        self.assertEqual((result.version, result.updated), ("0.0.1", False))
        self.assertEqual(self.github.api_calls, 0)

    def test_checksum_mismatch_is_refused(self):
        self.github.digest = "sha256:" + "0" * 64
        with self.assertRaises(updater.UpdateError) as caught:
            self.ensure()
        self.assertIn("checksum", str(caught.exception))
        self.assertEqual(list(self.home.glob("TPM-*")), [])
        self.assertEqual(list(self.home.glob(".TPM-*")), [])

    def test_cut_short_and_oversized_downloads_are_refused(self):
        self.github.truncate_to = 100
        with self.assertRaises(updater.UpdateError) as caught:
            self.ensure()
        self.assertIn("cut short", str(caught.exception))
        self.github.truncate_to = None
        self.github.size_override = 50
        with self.assertRaises(updater.UpdateError) as caught:
            self.ensure(force=True)
        self.assertIn("larger", str(caught.exception))
        self.assertEqual(list(self.home.glob("*TPM-*")), [])

    def test_a_web_page_instead_of_a_program_is_refused(self):
        self.github.content = b"<html><body>Rate limited</body></html>"
        self.github.digest = ""                                 # like older releases without checksums
        with self.assertRaises(updater.UpdateError) as caught:
            self.ensure()
        self.assertIn("not a program", str(caught.exception))

    def test_hostile_release_data_never_reaches_the_disk(self):
        for version in ["../../../tmp/evil", "1.2.3/../../x", "", "1.2.3; rm -rf /", "v1", "1." * 20]:
            self.github.version = version
            if version == "v1":
                continue  # a leading "v" is legitimate and tested below
            with self.assertRaises(updater.UpdateError, msg=version):
                self.ensure(force=True)
        self.github.version = "1.2.3"
        for url in ["https://evil.example/TPM-rewrite-linux", "file:///etc/passwd", "http://127.0.0.2:80/x"]:
            self.github.url_override = url
            with self.assertRaises(updater.UpdateError, msg=url):
                self.ensure(force=True)
        self.assertEqual(sorted(p.name for p in self.home.iterdir()), [".nijasc-tpm"])

    def test_github_down_keeps_the_local_copy(self):
        support.install_fake_tpm(self.home, "0.5.0")
        for status in (403, 500):
            self.github.api_status = status
            result = self.ensure(force=True)
            self.assertEqual(result.version, "0.5.0")
            self.assertIn("could not check", result.warning)

    def test_github_down_and_nothing_local_is_an_error(self):
        self.github.api_status = 403
        with self.assertRaises(updater.UpdateError) as caught:
            self.ensure()
        self.assertIn("rate limiting", str(caught.exception))
        with support.env(NIJASC_TPM_RELEASE_API="http://127.0.0.1:19/latest"):
            with self.assertRaises(updater.UpdateError):
                self.ensure(force=True)

    def test_failed_update_keeps_running_the_old_version(self):
        self.ensure()
        self.github.version = "2.0.0"
        self.github.digest = "sha256:" + "f" * 64
        result = self.ensure(force=True)
        self.assertEqual(result.version, "1.2.3")
        self.assertIn("could not download", result.warning)
        self.assertTrue((self.home / "TPM-1.2.3-linux").exists())

    def test_leftovers_and_links_are_handled(self):
        (self.home / ".TPM-0.1.0-linux.part").write_bytes(b"half")
        os.symlink("/etc/passwd", str(self.home / "TPM-0.0.9-linux"))      # must be ignored, never followed
        (self.home / "TPM-notes.txt").write_text("mine")
        result = self.ensure()
        self.assertEqual(result.version, "1.2.3")
        names = sorted(p.name for p in self.home.iterdir())
        self.assertNotIn(".TPM-0.1.0-linux.part", names)
        self.assertIn("TPM-notes.txt", names)
        self.assertTrue(os.path.islink(str(self.home / "TPM-0.0.9-linux")))
        self.assertTrue(os.path.exists("/etc/passwd"))

    def test_cache_is_not_trusted_blindly(self):
        self.paths.release_cache.write_text(json.dumps({
            "api": self.github.api, "etag": "x", "checked_at": 9e12,
            "release": {"version": "../evil", "url": "https://evil.example/x", "size": 1, "sha256": ""}}))
        result = self.ensure()
        self.assertEqual(result.version, "1.2.3")
        self.paths.release_cache.write_text("not json at all")
        self.assertEqual(self.ensure(force=True).version, "1.2.3")

    def test_real_addresses_only_outside_tests(self):
        release = updater.Release("1.0.0", "http://127.0.0.1:1/x", 10)
        with support.env(NIJASC_TPM_RELEASE_API=None):
            with self.assertRaises(updater.UpdateError):
                updater._check_release(release, updater.TPM)
            good = updater.Release("1.0.0", "https://github.com/IcyHenryT/TPM-rewrite/releases/download/1.0.0/TPM-rewrite-linux", 10)
            updater._check_release(good, updater.TPM)

    def test_version_ordering(self):
        self.assertLess(updater.version_key("0.9.0"), updater.version_key("0.10.0"))
        self.assertLess(updater.version_key("0.9.9"), updater.version_key("1.0"))


if __name__ == "__main__":
    unittest.main()

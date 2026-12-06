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
        with self.assertRaises(updater.UpdateError) as caught:
            self.ensure()
        self.assertIn("not a program", str(caught.exception))

    def test_a_file_without_a_checksum_is_not_even_downloaded(self):
        self.github.digest = ""                                 # GitHub says none: there is nothing to check it against
        before = self.github.downloads if hasattr(self.github, "downloads") else None
        with self.assertRaises(updater.UpdateError) as caught:
            self.ensure()
        self.assertIn("no checksum", str(caught.exception))
        self.assertEqual(list(self.home.glob("*TPM-*")), [])
        if before is not None:
            self.assertEqual(self.github.downloads, before)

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
            ours = updater.Release("2.1.0", "https://github.com/nijasc/TPM-Scheduler/releases/download/v2.1.0/TPM-rewrite-linux", 10)
            updater._check_release(ours, updater.TPM)
            original = updater.Release("0.9.0", "https://github.com/IcyHenryT/TPM-rewrite/releases/download/0.9.0/TPM-rewrite-linux", 10)
            updater._check_release(original, updater.TPM_UPSTREAM)
            for release, source in ((ours, updater.TPM_UPSTREAM), (original, updater.TPM)):   # never mixed up
                with self.assertRaises(updater.UpdateError):
                    updater._check_release(release, source)

    def test_tpm_comes_from_this_repository(self):
        from nijasc_tpm import REPO, TPM_REPO, TPM_UPSTREAM_REPO

        self.assertEqual((TPM_REPO, TPM_UPSTREAM_REPO), (REPO, "IcyHenryT/TPM-rewrite"))
        with support.env(NIJASC_TPM_RELEASE_API=None):
            self.assertEqual(updater.TPM.api, "https://api.github.com/repos/nijasc/TPM-Scheduler/releases?per_page=20")
            self.assertEqual(updater.TPM_UPSTREAM.api, "https://api.github.com/repos/IcyHenryT/TPM-rewrite/releases/latest")
        self.assertEqual(updater.TPM.asset, "TPM-rewrite-linux")
        workflow = (support.REPO / ".github" / "workflows" / "release.yml").read_text()
        self.assertIn("gh release upload \"$TAG\" TPM-rewrite-linux", workflow)   # what the release attaches

    def test_a_release_without_the_program_is_skipped(self):
        # 2.2.0 and 2.3.0 were published although TPM's build had failed: they carry only the
        # scheduler. The newest release that does carry TPM is the one to run.
        scheduler_only = {"name": "nijasc-tpm.tar.gz", "size": 5, "browser_download_url": "http://127.0.0.1:1/x"}
        self.github.version = "2.2.1"
        self.github.newer = [
            {"tag_name": "v9.9.9", "draft": True, "assets": [dict(scheduler_only, name="TPM-rewrite-linux")]},
            {"tag_name": "v2.4.0-rc1", "prerelease": True, "assets": [dict(scheduler_only, name="TPM-rewrite-linux")]},
            {"tag_name": "v2.3.0", "assets": [scheduler_only]},
            {"tag_name": "v2.2.2", "assets": []},
        ]
        result = self.ensure()
        self.assertEqual((result.version, result.updated), ("2.2.1", True))
        self.assertEqual(self.github.downloads, 1)
        self.assertEqual(self.ensure(force=True).version, "2.2.1")          # and it stays, not fetched again
        self.assertEqual(self.github.downloads, 1)
        # a list in which no release carries it is "no build", not an error in the answer
        self.github.asset_name = "something-else"
        with self.assertRaises(updater.NoBuild) as caught:
            updater.fetch_latest(self.paths.release_cache, force=True)
        self.assertIn("none of the last releases", str(caught.exception))
        # nonsense instead of releases is an error, and nothing is downloaded
        self.github.asset_name = "TPM-rewrite-linux"
        for nonsense in ([5], ["text"], [{"tag_name": "v3.0.0"}], [{"tag_name": "v3.0.0", "assets": "none"}]):
            self.github.newer = nonsense
            with self.assertRaises(updater.UpdateError, msg=nonsense) as caught:
                updater.fetch_latest(self.paths.release_cache, force=True)
            self.assertNotIsInstance(caught.exception, updater.NoBuild, nonsense)
        self.assertEqual(self.github.downloads, 1)

    def test_original_is_used_while_no_build_is_published_here(self):
        upstream = support.FakeGitHub()
        upstream.version = "0.9.0"
        self.addCleanup(upstream.close)
        with support.env(NIJASC_TPM_UPSTREAM_API=upstream.api):
            self.github.api_status = 404                                  # no release here yet
            result = self.ensure()
            self.assertEqual((result.version, result.updated), ("0.9.0", True))
            self.assertEqual(upstream.downloads, 1)
            self.github.api_status = 200                                  # a release, but without the program
            self.github.asset_name = "nijasc-tpm.tar.gz"
            self.assertEqual(self.ensure(force=True).version, "0.9.0")
            self.assertEqual(upstream.downloads, 1)                       # already here, not fetched twice
            # as soon as a build is published here, it replaces the original
            self.github.asset_name = "TPM-rewrite-linux"
            self.github.version = "2.1.0"
            result = self.ensure(force=True)
            self.assertEqual((result.version, result.previous), ("2.1.0", "0.9.0"))
            self.assertEqual((self.github.downloads, upstream.downloads), (1, 1))
            self.assertEqual(sorted(path.name for path in self.home.glob("TPM-*-linux")), ["TPM-2.1.0-linux"])
            # trouble reaching GitHub is not "no build": the original is not asked instead
            calls = upstream.api_calls
            self.github.api_status = 503
            result = self.ensure(force=True)
            self.assertEqual(result.version, "2.1.0")
            self.assertIn("could not check for TPM updates", result.warning)
            self.assertEqual(upstream.api_calls, calls)

    def test_nothing_anywhere_is_an_error(self):
        upstream = support.FakeGitHub()
        upstream.api_status = 404
        self.addCleanup(upstream.close)
        self.github.api_status = 404
        with self.assertRaises(updater.NoBuild):
            self.ensure()                                                 # the tests never ask the real GitHub
        with support.env(NIJASC_TPM_UPSTREAM_API=upstream.api):
            with self.assertRaises(updater.NoBuild) as caught:
                self.ensure()
        self.assertIn("no release", str(caught.exception))

    def test_version_ordering(self):
        self.assertLess(updater.version_key("0.9.0"), updater.version_key("0.10.0"))
        self.assertLess(updater.version_key("0.9.9"), updater.version_key("1.0"))


if __name__ == "__main__":
    unittest.main()

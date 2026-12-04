"""Several accounts: each a bot folder, a TPM process and statistics of its own."""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402,F401  (sets up sys.path and test-mode variables)
from support import cleanup, configure, install_fake_tpm, make_home  # noqa: E402

from nijasc_tpm import accounts, tpmconfig, updater  # noqa: E402
from nijasc_tpm.paths import Paths  # noqa: E402


class AccountFolderTests(unittest.TestCase):
    """accounts.py: the folders are the list of accounts."""

    def setUp(self):
        self.home = make_home("acc")
        self.paths = configure(self.home, tpm={"webhook": "https://discord.com/api/webhooks/1/x", "delay": 250,
                                              "autoRotate": {"Notch": "12f:12r"}, "discordID": "123456789012345678"})

    def tearDown(self):
        cleanup(self.home)

    def config(self):
        return tpmconfig.read(self.paths.tpm_config)

    def test_a_bot_folder_starts_with_the_one_account_it_always_had(self):
        self.assertEqual(accounts.all_ids(self.paths), ["main"])
        self.assertIs(accounts.account_paths(self.paths, "main"), self.paths)
        empty = make_home("acc-empty")
        self.addCleanup(cleanup, empty)
        self.assertEqual(accounts.all_ids(Paths(empty)), ["main"])       # not set up yet: still one place to set up

    def test_a_new_account_gets_a_folder_laid_out_like_a_bot_folder(self):
        ident = accounts.create(self.paths, "Steve_2", self.config())
        self.assertEqual(ident, "steve_2")
        mine = accounts.account_paths(self.paths, ident)
        self.assertEqual(mine.home, self.home / "accounts" / "steve_2")
        self.assertTrue(mine.runtime.is_dir())
        self.assertEqual(os.stat(str(mine.home)).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(str(mine.tpm_config)).st_mode & 0o777, 0o600)
        self.assertEqual(mine.saved_data, mine.home / "SavedData")
        self.assertEqual(mine.auth_cache, mine.home / ".minecraft" / "nmp-cache")
        self.assertEqual(mine.console_log, mine.home / ".nijasc-tpm" / "console.log")
        self.assertEqual(accounts.all_ids(self.paths), ["main", "steve_2"])

    def test_it_starts_with_the_settings_of_another_but_as_itself(self):
        ident = accounts.create(self.paths, "Steve", self.config())
        config = tpmconfig.read(accounts.account_paths(self.paths, ident).tpm_config)
        self.assertEqual(config["igns"], ["Steve"])
        self.assertEqual(config["delay"], 250)                                       # how it flips: taken over
        self.assertEqual(config["webhook"], "https://discord.com/api/webhooks/1/x")
        self.assertEqual(config["discordID"], "123456789012345678")
        self.assertNotIn("session", config)                                          # its own Coflnet session
        self.assertNotIn("autoRotate", config)
        self.assertEqual(self.config()["igns"], ["Notch"])                           # the model is untouched
        self.assertEqual(self.config()["session"], "11111111-2222-3333-4444-555555555555")
        bare = accounts.create(self.paths, "Alex")
        self.assertEqual(tpmconfig.read(accounts.account_paths(self.paths, bare).tpm_config), {"igns": ["Alex"]})

    def test_folder_names_are_safe_and_never_taken_twice(self):
        self.assertEqual(accounts.new_id(self.paths, "Notch"), "notch")
        self.assertEqual(accounts.new_id(self.paths, "main"), "account")             # that name is the first account's
        self.assertEqual(accounts.new_id(self.paths, "x" * 300), "account")          # a login token is never a folder name
        first = accounts.create(self.paths, "Steve")
        second = accounts.create(self.paths, "steve")
        self.assertEqual((first, second), ("steve", "steve-2"))
        (self.home / "accounts" / "alex").mkdir()                                    # a leftover folder without a config
        self.assertEqual(accounts.create(self.paths, "Alex"), "alex-2")
        self.assertEqual(accounts.ids(self.paths), ["alex-2", "steve", "steve-2"])   # by name, and only real accounts
        for bad in ("../x", "A", "", "a/b", ".hidden", "x" * 40):
            with self.assertRaises(accounts.AccountError):
                accounts.account_paths(self.paths, bad)

    def test_only_real_account_folders_count(self):
        base = self.home / "accounts"
        base.mkdir()
        (base / "Capital").mkdir()
        (base / "Capital" / "config.json5").write_text("{}")
        (base / "main").mkdir()
        (base / "main" / "config.json5").write_text("{}")
        (base / "file").write_text("x")
        outside = make_home("acc-outside")
        self.addCleanup(cleanup, outside)
        (outside / "config.json5").write_text("{}")
        os.symlink(str(outside), str(base / "linked"))
        self.assertEqual(accounts.ids(self.paths), [])

    def test_an_account_is_found_by_folder_or_by_minecraft_name(self):
        ident = accounts.create(self.paths, "Steve")
        self.assertEqual(accounts.find(self.paths, "steve"), ident)
        self.assertEqual(accounts.find(self.paths, " STEVE "), ident)
        self.assertEqual(accounts.find(self.paths, "notch"), "main")
        self.assertEqual(accounts.find(self.paths, "main"), "main")
        self.assertIsNone(accounts.find(self.paths, "nobody"))
        self.assertIsNone(accounts.find(self.paths, ""))

    def test_removing_an_account_takes_its_folder_and_nothing_else(self):
        ident = accounts.create(self.paths, "Steve")
        other = accounts.create(self.paths, "Alex")
        mine = accounts.account_paths(self.paths, ident)
        (mine.home / ".minecraft").mkdir()
        (mine.home / ".minecraft" / "token.json").write_text("secret")
        accounts.remove(self.paths, ident)
        self.assertFalse(mine.home.exists())
        self.assertEqual(accounts.all_ids(self.paths), ["main", other])
        self.assertTrue(self.paths.tpm_config.exists())
        accounts.remove(self.paths, other)
        self.assertFalse((self.home / "accounts").exists())                          # the last one: as it was before
        with self.assertRaises(accounts.AccountError):
            accounts.remove(self.paths, "steve")                                     # already gone

    def test_removing_never_follows_a_link_out_of_the_bot_folder(self):
        outside = make_home("acc-outside")
        self.addCleanup(cleanup, outside)
        (outside / "config.json5").write_text("{}")
        (self.home / "accounts").mkdir()
        os.symlink(str(outside), str(self.home / "accounts" / "linked"))
        with self.assertRaises(accounts.AccountError):
            accounts.remove(self.paths, "linked")
        with self.assertRaises(accounts.AccountError):
            accounts.remove(self.paths, "../" + outside.name)
        self.assertTrue((outside / "config.json5").exists())

    def test_removing_the_first_account_leaves_what_all_accounts_share(self):
        other = accounts.create(self.paths, "Steve")
        program = install_fake_tpm(self.home)
        for folder in ("logs", "SavedData", ".minecraft"):
            (self.home / folder).mkdir()
            (self.home / folder / "file").write_text("x")
        (self.paths.runtime / "stats.json").write_text("{}")
        (self.paths.runtime / "console.log").write_text("x")
        (self.paths.runtime / "web-secrets.json").write_text("{}")
        accounts.remove(self.paths, "main")
        for gone in ("config.json5", "logs", "SavedData", ".minecraft", ".nijasc-tpm/stats.json", ".nijasc-tpm/console.log"):
            self.assertFalse((self.home / gone).exists(), gone)
        self.assertTrue(self.paths.settings.exists())                                # nijasc-tpm's own settings
        self.assertTrue(program.exists())                                            # the TPM program
        self.assertTrue((self.paths.runtime / "web-secrets.json").exists())          # the dashboard's password
        self.assertEqual(accounts.all_ids(self.paths), [other])                      # the other one is now the first shown
        accounts.remove(self.paths, other)
        self.assertEqual(accounts.all_ids(self.paths), ["main"])                     # nothing left: ready to be set up again

    def test_there_is_a_limit(self):
        with mock.patch.object(accounts, "MAX_ACCOUNTS", 3):
            accounts.create(self.paths, "One")
            accounts.create(self.paths, "Two")
            with self.assertRaises(accounts.AccountError) as raised:
                accounts.create(self.paths, "Three")
        self.assertIn("3 accounts", str(raised.exception))

    def test_every_account_folder_gets_the_program_under_its_own_name(self):
        program = install_fake_tpm(self.home, "1.0.0")
        mine = accounts.account_paths(self.paths, accounts.create(self.paths, "Steve"))
        self.assertEqual(accounts.link_program(program, self.home), program)         # the first account runs the download itself
        linked = accounts.link_program(program, mine.home)
        self.assertEqual(linked, mine.home / "TPM-1.0.0-linux")
        self.assertTrue(os.path.samefile(str(program), str(linked)))                 # a second name, not a second copy
        self.assertEqual(os.stat(str(program)).st_nlink, 2)
        self.assertTrue(os.access(str(linked), os.X_OK))
        self.assertEqual(accounts.link_program(program, mine.home), linked)          # again: nothing to do
        self.assertEqual(os.stat(str(program)).st_nlink, 2)
        # a newer program: the account gets it and the old name goes
        newer = install_fake_tpm(self.home, "1.1.0")
        (mine.home / ".TPM-0.9.0-linux.part").write_text("left over")
        linked = accounts.link_program(newer, mine.home)
        self.assertEqual([version for version, _ in updater.installed(mine.home)], ["1.1.0"])
        self.assertFalse((mine.home / ".TPM-0.9.0-linux.part").exists())
        self.assertEqual(os.stat(str(program)).st_nlink, 1)

    def test_where_linking_is_not_possible_the_program_is_copied(self):
        program = install_fake_tpm(self.home, "1.0.0")
        mine = accounts.account_paths(self.paths, accounts.create(self.paths, "Steve"))
        with mock.patch.object(accounts.os, "link", side_effect=OSError(18, "Invalid cross-device link")):
            linked = accounts.link_program(program, mine.home)
        self.assertFalse(os.path.samefile(str(program), str(linked)))
        self.assertEqual(linked.read_bytes(), program.read_bytes())
        self.assertTrue(os.access(str(linked), os.X_OK))
        self.assertEqual(sorted(name for name in os.listdir(str(mine.home)) if "TPM" in name), ["TPM-1.0.0-linux"])


if __name__ == "__main__":
    unittest.main()

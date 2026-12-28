"""tools/release.py: making the keys that updates are signed with, starting on a version, and what it
refuses to release. What it makes is tried in test_khione_update_program.py.

    python3 -I tools/tests/test_release.py -v
"""
import contextlib
import io
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import release
from releasing import lists, pack

FIRST, SECOND = "correct horse battery", "staple the other one"


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.payload = self.repo / "payload"
        for folder in ("whats-new", "versions", "common/updates/keys"):
            (self.payload / folder).mkdir(parents=True)
        (self.payload / "VERSION").write_text("4.0.1\n")
        self.secret = self.repo / "home/signing.key"
        self.git = {"status": "", "tag": "v3.3.0\nv3.4.0\nv3.4.1\nv4.0.0\nnightly\n"}
        self.patch(pack, "REPO", self.repo)
        self.patch(pack, "KEYS", self.payload / "common/updates/keys")
        self.patch(release, "REPO", self.repo)
        self.patch(release, "SECRET", self.secret)
        self.patch(release, "git", lambda what, *_: self.git[what])
        self.lists = ["3.4.0", "3.4.1", "4.0.0"]
        self.patch(lists, "read", lambda *_: {"versions": self.lists})

    def patch(self, where, name, value):
        patch = mock.patch.object(where, name, value)
        patch.start()
        self.addCleanup(patch.stop)

    @contextlib.contextmanager
    def answers(self, passwords=(), paste=None):
        """Somebody at the keyboard, who can read what's on the screen."""
        said, secret, typed = io.StringIO(), iter(passwords), []

        def line(*_):
            if not typed:
                typed.extend(paste(said.getvalue()))
            return typed.pop(0)
        with contextlib.redirect_stdout(said), mock.patch("getpass.getpass", lambda _: next(secret)), mock.patch("builtins.input", line):
            yield said


class Keys(Case):
    @staticmethod
    def note(screen):
        """The spare key, as it is on the screen."""
        begin = screen.index("-----BEGIN ENCRYPTED")
        return screen[begin:screen.index(release.LINE, begin)].splitlines()

    def make(self, passwords=(FIRST, FIRST, SECOND, SECOND), paste=None):
        with self.answers(passwords, paste or self.note) as said:
            release.keys(None)
        return said.getvalue()

    def test_two_keys_that_both_work(self):
        said = self.make()
        self.assertEqual(self.secret.stat().st_mode & 0o777, 0o600)
        self.assertEqual(sorted(path.name for path in pack.KEYS.iterdir()), ["release.pub", "spare.pub"])
        file = self.repo / "x"
        file.write_text("x")
        for key, password, name in ((self.secret.read_text(), FIRST, "release"), ("\n".join(self.note(said)) + "\n", SECOND, "spare")):
            pack.sign(file, key, password)
            done = subprocess.run(["openssl", "pkeyutl", "-verify", "-rawin", "-pubin", "-inkey", pack.KEYS / f"{name}.pub", "-in", file,
                                   "-sigfile", f"{file}.sig"], capture_output=True)
            self.assertEqual(done.returncode, 0, name)

    def test_the_spare_is_only_on_the_screen(self):
        said = self.make()
        line = self.note(said)[1]
        for path in self.repo.rglob("*"):
            if path.is_file():
                self.assertNotIn(line, path.read_text())
        self.assertNotIn(FIRST, said)
        self.assertNotIn(SECOND, said)

    def test_half_a_note_isnt_enough(self):
        tries = []

        def paste(screen):
            tries.append(1)
            note = self.note(screen)
            return [*note[:-2], note[-1]] if len(tries) == 1 else [f"  {line} " for line in note]
        self.assertIn("isn't the same", self.make(paste=paste))
        self.assertEqual(len(tries), 2)

    def test_until_then_nothing_is_saved(self):
        def paste(_):
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.make(paste=paste)
        self.assertEqual((self.secret.exists(), list(pack.KEYS.iterdir())), (False, []))

    def test_weak_mistyped_and_equal_passwords(self):
        said = self.make(("short", FIRST, "typo", FIRST, FIRST, FIRST, SECOND, SECOND))
        for words in ("At least 10", "weren't the same", "Not the same as the first"):
            self.assertIn(words, said)

    def test_keys_that_are_there_are_never_replaced(self):
        self.make()
        before = self.secret.read_text()
        with self.assertRaisesRegex(pack.Wrong, "There are keys already"):
            self.make()
        self.secret.unlink()
        with self.assertRaisesRegex(pack.Wrong, "There are keys already"):
            self.make()
        self.assertTrue(before)


class Next(Case):
    def next(self, version):
        with contextlib.redirect_stdout(io.StringIO()) as said:
            release.start_next(types.SimpleNamespace(version=version))
        return said.getvalue()

    def test_it_learns_what_the_last_one_installs(self):
        (self.payload / "VERSION").write_text("4.0.0\n")
        self.lists.remove("4.0.0")
        added = []
        self.patch(lists, "add", lambda version, source: added.append((version, source)))
        self.patch(lists.pretend, "release", lambda version: f"copy of {version}")
        self.next("4.0.1")
        self.assertEqual(added, [("4.0.0", "copy of 4.0.0")])
        self.assertEqual(pack.version(), "4.0.1")
        self.assertTrue((self.payload / "whats-new/4.0.1.md").exists())

    def test_not_before_the_last_one_is_out(self):
        with self.assertRaisesRegex(pack.Wrong, "isn't out yet"):
            self.next("4.0.2")
        self.assertEqual(pack.version(), "4.0.1")

    def test_only_upwards(self):
        for version in ("4.0.1", "4.0.0", "3.9.9"):
            with self.assertRaisesRegex(pack.Wrong, "isn't newer"):
                self.next(version)
        with self.assertRaises(release.ku.Refused):
            self.next("4.1")


class Ready(Case):
    def setUp(self):
        super().setUp()
        (self.payload / "whats-new/4.0.1.md").write_text("- Better.\n")
        for name in ("release", "spare"):
            (pack.KEYS / f"{name}.pub").write_text("x")

    def wrong(self):
        with self.assertRaises(pack.Wrong) as why:
            release.ready("4.0.1")
        return str(why.exception)

    def test_a_good_one(self):
        release.ready("4.0.1")

    def test_changes_that_arent_in_git(self):
        self.git["status"] = " M payload/install.sh\n"
        self.assertIn("aren't in a commit", self.wrong())

    def test_one_thats_out(self):
        self.git["tag"] += "v4.0.1\n"
        self.lists.append("4.0.1")
        self.assertIn("4.0.1 is out already", self.wrong())

    def test_a_version_in_between_that_nobody_could_update_from(self):
        self.lists.remove("3.4.1")
        self.assertIn("doesn't have 3.4.1", self.wrong())

    def test_nothing_said_about_whats_new(self):
        (self.payload / "whats-new/4.0.1.md").write_text("\n")
        self.assertIn("doesn't say what's new", self.wrong())

    def test_no_keys(self):
        (pack.KEYS / "spare.pub").unlink()
        self.assertIn("no keys yet", self.wrong())


class Making(Case):
    """From the key to the files, without the tests and the packing, which have tests of their own."""

    def setUp(self):
        super().setUp()
        self.patch(release, "ready", lambda *_: None)
        self.secret.parent.mkdir()
        self.secret.write_text(pack.new_key(FIRST)[0])
        self.signed, self.tests = [], 0
        self.patch(pack, "stage", lambda folder: folder)
        self.git |= {"ls-tree": "payload/common/updates/keys/README\npayload/common/updates/keys/release.pub\n", "show": "the key of 4.0.0"}

        def made(staged, folder, key, password, out):
            self.signed.append((key, password))
            self.assertEqual({file.name: file.read_text() for file in out.iterdir()}, {"release.pub": "the key of 4.0.0"})
            return []
        self.patch(pack, "make", made)
        run = subprocess.run

        def tests_or_openssl(command, **more):
            return types.SimpleNamespace(returncode=self.tests) if "unittest" in command else run(command, **more)
        self.patch(release.subprocess, "run", tests_or_openssl)

    def make(self, passwords, tested=False, spare=False, paste=None):
        with self.answers(passwords, paste) as said:
            release.make(types.SimpleNamespace(tested=tested, spare=spare))
        return said.getvalue()

    def test_a_mistyped_password_is_asked_again_before_anything_else(self):
        said = self.make(["typo", FIRST])
        self.assertLess(said.index("isn't its password"), said.index("Testing the update"))
        self.assertEqual(self.signed, [(self.secret.read_text(), FIRST)])

    def test_nothing_is_made_when_something_doesnt_work(self):
        self.tests = 1
        with self.assertRaisesRegex(pack.Wrong, "nothing was made"):
            self.make([FIRST])
        self.assertEqual(self.signed, [])
        self.make([FIRST], tested=True)
        self.assertEqual(len(self.signed), 1)

    def test_files_from_before_go_once_everything_works(self):
        old, other = (self.repo / f"out/release-{version}/x" for version in ("4.0.1", "4.0.0"))
        for file in (old, other):
            file.parent.mkdir(parents=True)
            file.touch()
        self.tests = 1
        with self.assertRaises(pack.Wrong):
            self.make([FIRST])
        self.assertTrue(old.exists())
        self.tests = 0
        self.make([FIRST])
        self.assertEqual((old.exists(), other.exists()), (False, True))

    def test_with_the_spare_the_other_one_isnt_needed(self):
        spare = pack.new_key(SECOND)[0]
        self.secret.unlink()
        with self.assertRaisesRegex(pack.Wrong, "--spare"):
            self.make([FIRST])
        self.make([SECOND], spare=True, paste=lambda _: spare.splitlines())
        self.assertEqual([(key.split(), password) for key, password in self.signed], [(spare.split(), SECOND)])


class WhatVersionsHave(unittest.TestCase):
    """The lists that tell an update what each version installed."""

    @staticmethod
    def having(files, packages=()):
        return {"packages": dict.fromkeys(packages, True), "services": {}, "firewall": {}, "files": files}

    def setUp(self):
        self.lists = {"versions": []} | {kind: {} for kind in lists.KINDS}
        for version, now in (("4.0.0", self.having({"a": ["1"], "b": ["1"]}, ["vlc", "yt-dlp"])),
                             ("4.0.1", self.having({"a": ["1"], "b": ["2"], "c": ["1"]}, ["vlc"])),
                             ("4.0.2", self.having({"a": ["1"], "b": ["2"]}, ["vlc", "yt-dlp"]))):
            self.lists = lists.added(self.lists, version, now)

    def test_only_what_a_version_changed_is_added(self):
        self.assertEqual(self.lists["files"], {"a": {"4.0.0": ["1"]}, "b": {"4.0.0": ["1"], "4.0.1": ["2"]},
                                               "c": {"4.0.1": ["1"], "4.0.2": None}})
        self.assertEqual(self.lists["packages"]["yt-dlp"], {"4.0.0": True, "4.0.1": None, "4.0.2": True})

    def test_what_an_update_reads_from_it_is_what_each_version_had(self):
        found = lists.ku.Lists(self.lists)
        self.assertEqual(found.at("4.0.0"), {"a": ["1"], "b": ["1"]})
        self.assertEqual(found.at("4.0.1"), {"a": ["1"], "b": ["2"], "c": ["1"]})
        self.assertEqual(found.at("4.0.2"), {"a": ["1"], "b": ["2"]})
        self.assertEqual(set(found.at("4.0.1", "packages")), {"vlc"})

    def test_the_newest_can_be_made_again_but_not_one_before_it(self):
        again = lists.added(self.lists, "4.0.2", self.having({"a": ["9"]}))
        self.assertEqual(again["versions"], ["4.0.0", "4.0.1", "4.0.2"])
        self.assertEqual(lists.ku.Lists(again).at("4.0.2"), {"a": ["9"]})
        self.assertEqual(lists.added(again, "4.0.2", self.having({"a": ["1"], "b": ["2"]}, ["vlc", "yt-dlp"])), self.lists)
        with self.assertRaisesRegex(SystemExit, "after 4.0.1"):
            lists.added(self.lists, "4.0.1", self.having({}))

    def test_it_reads_back_what_it_wrote(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "node.json").write_text(lists.text(self.lists))
            self.assertEqual(lists.read("node", Path(folder)), self.lists)
            self.assertEqual(lists.read("ulw", Path(folder))["versions"], [])


if __name__ == "__main__":
    unittest.main()

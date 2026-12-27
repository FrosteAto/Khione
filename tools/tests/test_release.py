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
        self.folder = self.repo / "out/release-4.0.1"

    def wrong(self):
        with self.assertRaises(pack.Wrong) as why:
            release.ready("4.0.1", self.folder)
        return str(why.exception)

    def test_a_good_one(self):
        release.ready("4.0.1", self.folder)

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

    def test_files_from_before(self):
        self.folder.mkdir(parents=True)
        (self.folder / "x").touch()
        self.assertIn("has files in it already", self.wrong())


if __name__ == "__main__":
    unittest.main()

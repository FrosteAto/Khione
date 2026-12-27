"""What Khione Updates decides before it touches anything: which version is newer, whose a file is,
whether somebody changed it, and whether an update may be trusted.

    python3 -I tools/tests/test_khione_update.py -v
"""
import functools
import http.server
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
PAYLOAD = REPO / "payload"
sys.path.insert(0, str(PAYLOAD / "common/updates"))
import khione_update as ku


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="khione-update-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def file(self, name, content):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return path


class Versions(unittest.TestCase):
    def test_newer_goes_by_number_and_not_by_letter(self):
        self.assertTrue(ku.newer("4.0.10", "4.0.9"))
        self.assertTrue(ku.newer("4.1.0", "4.0.10"))
        self.assertFalse(ku.newer("4.0.0", "4.0.0"))
        self.assertFalse(ku.newer("3.9.9", "4.0.0"))

    def test_anything_that_isnt_a_version_is_refused(self):
        for wrong in ("", "4.0", "v4.0.0", "4.0.0-rc1", "4.0.0/../..", "4.0.0\n", None, 4, "04.0.0", "٤.0.0"):
            with self.subTest(wrong), self.assertRaises(ku.Refused):
                ku.number(wrong)


class ReleaseFile(Folder):
    def test_it_reads_back_what_was_written(self):
        path = self.folder / "khione/release"
        ku.write_release("4.0.0", "server", "someone", path)
        self.assertEqual(ku.read_release(path), {"VERSION": "4.0.0", "EDITION": "server", "KHIONE_USER": "someone"})
        self.assertEqual(path.stat().st_mode & 0o777, 0o644)

    def test_without_one_or_with_a_broken_one_theres_no_answer(self):
        self.assertIsNone(ku.read_release(self.folder / "nothing"))
        for text in ("", "VERSION=4.0.0\n", "VERSION=x\nEDITION=server\nKHIONE_USER=a\n",
                     "VERSION=4.0.0\nEDITION=../x\nKHIONE_USER=a\n", "\0\0\0\0"):
            with self.subTest(text):
                self.assertIsNone(ku.read_release(self.file("release", text)))


class Codes(unittest.TestCase):
    """The lists were made for somebody called tester."""

    def test_a_name_in_a_file_doesnt_make_it_different(self):
        listed = ku.fingerprint(b"path=/home/tester/x\nUser=tester\n", "tester")
        self.assertIn(listed, ku.codes(b"path=/home/miku/x\nUser=miku\n", "miku"))
        self.assertNotIn(listed, ku.codes(b"path=/home/miku/y\nUser=miku\n", "miku"))

    def test_a_name_that_is_also_an_ordinary_word(self):
        listed = ku.fingerprint(b"# a server\npath=/home/tester/x\n", "tester")
        self.assertIn(listed, ku.codes(b"# a server\npath=/home/server/x\n", "server"))
        self.assertIn(ku.fingerprint(b"# a server for games\n", "tester"), ku.codes(b"# a server for games\n", "server"))

    def test_part_of_a_word_isnt_the_name(self):
        text = b"attester testers tester-x"
        self.assertEqual(ku.fingerprint(text, "tester"), ku.fingerprint(text, "nobody"))

    def test_a_link_isnt_a_file_with_its_address_in_it(self):
        self.assertIn(ku.fingerprint(b"/home/tester/there", "tester", link=True), ku.codes(b"/home/miku/there", "miku", link=True))
        self.assertNotIn(ku.fingerprint(b"/home/tester/there", "tester"), ku.codes(b"/home/miku/there", "miku", link=True))


class Whose(unittest.TestCase):
    def test_programs_are_khiones_and_settings_are_the_persons(self):
        for path, owner in {
            "usr/local/bin/khione-hub": "ours", "etc/systemd/system/khione-backup.service": "ours",
            "usr/share/applications/khione-hub.desktop": "ours", "~/.local/bin/khione-theme-switcher": "ours",
            "~/.config/systemd/user/discord-launcher-guard.path": "ours", "etc/arr/theme/servarr.css": "ours",
            "etc/arr/youtube_songs.py": "ours", "var/lib/hass/www/panels/abc/home.js": "ours",
            "~/.config/kitty/kitty.conf": "theirs", "~/.config/autostart/khione-welcome.desktop": "theirs",
            "etc/arr/docker-compose.yml": "theirs", "etc/immich/docker-compose.yml": "theirs",
            "etc/ssh/sshd_config.d/99-khione-hardening.conf": "theirs", "etc/greetd/config.toml": "theirs",
            "etc/fail2ban/jail.d/99-khione.conf": "theirs", "etc/udev/rules.d/99-hass-zigbee.rules": "theirs",
            "etc/systemd/system/jellyfin.service.d/99-khione-hardening.conf": "theirs",
            "etc/pacman.d/hooks/informant.hook": "theirs", "etc/nsswitch.conf": "shared", "etc/pacman.conf": "shared", "etc/arr/.env": "shared",
            "var/lib/hass/configuration.yaml": "shared", "etc/wireguard/wg0.conf": "shared",
            "etc/systemd/system/multi-user.target.wants/khione-home.service": "switch",
            "etc/systemd/system/sleep.target": "ours",
            "~/.config/systemd/user/default.target.wants/x.service": "switch",
            "etc/systemd/user/timers.target.wants/khione-update-check.timer": "switch",
        }.items():
            with self.subTest(path):
                self.assertEqual(ku.whose(path), owner)

    def test_only_khiones_own_files_go_when_theyre_no_longer_shipped(self):
        """Krita looks for the brushes it was once given."""
        for path, goes in {"usr/local/bin/khione-stalled-music": True, "etc/makepkg.conf.d/khione-go.conf": True,
                           "~/.config/autostart/khione-first-boot-dialog.desktop": True,
                           "etc/systemd/system/timers.target.wants/khione-x.timer": True,
                           "~/.local/share/krita/RGBA_brushes.bundle": False, "~/.config/kitty/kitty.conf": False,
                           "etc/arr/.env": False}.items():
            with self.subTest(path):
                self.assertEqual(ku.removable(path), goes)

    def test_a_masked_service_is_a_switch_too(self):
        self.assertEqual(ku.whose("etc/systemd/system/sleep.target", masked=True), "switch")


class WhatEachVersionHad(unittest.TestCase):
    LISTS = {"versions": ["3.4.0", "3.4.1", "4.0.0"],
             "files": {"usr/local/bin/a": {"3.4.0": ["1"], "4.0.0": ["2", "3"]},
                       "usr/local/bin/gone": {"3.4.0": ["1"], "3.4.1": None},
                       "usr/local/bin/back": {"3.4.0": ["1"], "3.4.1": None, "4.0.0": ["1"]},
                       "usr/local/bin/new": {"4.0.0": ["*"]}},
             "packages": {"steam": {"3.4.0": True}, "feishin": {"4.0.0": True}}, "firewall": {}}

    def test_an_entry_holds_until_the_next(self):
        lists = ku.Lists(self.LISTS)
        self.assertEqual(lists.at("3.4.0"), {"usr/local/bin/a": ["1"], "usr/local/bin/gone": ["1"], "usr/local/bin/back": ["1"]})
        self.assertEqual(lists.at("3.4.1"), {"usr/local/bin/a": ["1"]})
        self.assertEqual(lists.at("4.0.0"), {"usr/local/bin/a": ["2", "3"], "usr/local/bin/back": ["1"], "usr/local/bin/new": ["*"]})
        self.assertEqual(set(lists.at("4.0.0", "packages")), {"steam", "feishin"})

    def test_what_any_version_ever_put_there(self):
        self.assertEqual(ku.Lists(self.LISTS).ever("usr/local/bin/a"), {"1", "2", "3"})
        self.assertEqual(ku.Lists(self.LISTS).ever("elsewhere"), set())

    def test_a_version_between_two_is_what_was_before_it(self):
        """Somebody on a version that isn't in the lists, like one that was never released."""
        self.assertEqual(ku.Lists(self.LISTS).at("3.4.5"), {"usr/local/bin/a": ["1"]})


class OneOffs(unittest.TestCase):
    """The scripts that each computer runs once."""

    def test_each_says_where_and_when_it_runs(self):
        scripts = sorted((PAYLOAD / "one-off").iterdir())
        self.assertTrue(scripts)
        for script in scripts:
            with self.subTest(script.name):
                self.assertRegex(script.name, r"^\d{4}-[a-z0-9-]+\.sh$")
                text = script.read_text()
                editions, = re.findall(r"^# editions: (.+)$", text, re.M)
                self.assertLessEqual(set(editions.split()), set(ku.EDITIONS))
                self.assertEqual(len(re.findall(r"^# when: (before|after)$", text, re.M)), 1)
                self.assertIn("\nset -euo pipefail\n", text)
        numbers = [script.name[:4] for script in scripts]
        self.assertEqual(numbers, [f"{number:04}" for number in range(1, len(numbers) + 1)])


class Shipped(unittest.TestCase):
    def test_every_edition_knows_the_same_versions(self):
        versions = {edition: json.loads((PAYLOAD / f"versions/{edition}.json").read_text())["versions"] for edition in ku.EDITIONS}
        self.assertEqual(versions["node"][0], "3.4.0")
        self.assertEqual({tuple(each) for each in versions.values()}, {tuple(versions["node"])})
        self.assertFalse(ku.newer(versions["node"][-1], (PAYLOAD / "VERSION").read_text().strip()))

    def test_they_only_list_what_khione_brings(self):
        """What's in there and not in a later version is taken away, so nothing of Arch's may be."""
        ours = re.compile(r"usr/local/|usr/share/(applications/khione-|backgrounds/|khione-|icons/default/|polkit-1/actions/org\.khione\.)")
        for edition in ku.EDITIONS:
            files = ku.Lists.read(PAYLOAD / f"versions/{edition}.json").lists["files"]
            self.assertEqual([path for path in files if path.startswith(("usr/", "var/lib/")) and ku.removable(path)
                              and not ours.match(path) and not path.startswith("var/lib/hass/")], [], edition)

    def test_whats_new_is_about_versions_there_are(self):
        this = (PAYLOAD / "VERSION").read_text().strip()
        for file in (PAYLOAD / "whats-new").iterdir():
            self.assertFalse(ku.newer(file.stem, this), file.name)
            for line in file.read_text().splitlines():
                self.assertRegex(line, r"^(- |  |$)", f"{file.name} is a list, so that it fits in the window")

    def test_theres_nothing_but_public_keys(self):
        for file in (PAYLOAD / "common/updates/keys").iterdir():
            if file.name != "README":
                self.assertEqual(file.suffix, ".pub")
                self.assertRegex(file.read_text(), r"\A-----BEGIN PUBLIC KEY-----\n[A-Za-z0-9+/=]{60}\n-----END PUBLIC KEY-----\n\Z")


class Trust(Folder):
    """Signed with keys made for the test."""

    def setUp(self):
        super().setUp()
        self.keys = self.folder / "keys"
        self.keys.mkdir()
        self.secret = self.key("one")
        self.info = self.file("khione-update.json", json.dumps(
            {"what": "khione-update", "version": "4.0.1", "file": "khione-update-4.0.1.tar.xz", "sha256": "0" * 64,
             "size": 5, "oldest": "3.4.0", "changes": {"4.0.1": "New."}}))
        self.signature = self.sign(self.info, self.secret)

    def key(self, name, trusted=True):
        secret = self.folder / f"{name}.key"
        subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", secret], check=True, capture_output=True)
        subprocess.run(["openssl", "pkey", "-in", secret, "-pubout", "-out", (self.keys if trusted else self.folder) / f"{name}.pub"],
                       check=True)
        return secret

    def sign(self, path, secret):
        signature = self.folder / f"{path.name}.sig"
        subprocess.run(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", secret, "-in", path, "-out", signature], check=True)
        return signature

    def read(self):
        return ku.trusted(self.info.read_bytes(), self.signature.read_bytes(), self.keys)

    def test_a_signed_one_is_read(self):
        self.assertEqual(self.read()["version"], "4.0.1")

    def test_the_spare_key_counts_as_well(self):
        self.signature = self.sign(self.info, self.key("spare"))
        self.assertEqual(self.read()["version"], "4.0.1")

    def test_one_changed_letter_is_refused(self):
        self.info.write_bytes(self.info.read_bytes().replace(b"New.", b"Now."))
        with self.assertRaisesRegex(ku.Refused, "isn't signed by Khione"):
            self.read()

    def test_somebody_elses_key_is_refused(self):
        self.signature = self.sign(self.info, self.key("stranger", trusted=False))
        with self.assertRaisesRegex(ku.Refused, "isn't signed by Khione"):
            self.read()

    def test_an_empty_or_odd_signature_is_refused(self):
        for wrong in (b"", b"x", b"\0" * 64, b"<html>"):
            self.signature.write_bytes(wrong)
            with self.subTest(wrong), self.assertRaises(ku.Refused):
                self.read()

    def test_without_keys_nothing_is_trusted(self):
        for key in self.keys.iterdir():
            key.unlink()
        with self.assertRaises(ku.Refused):
            self.read()
        self.keys.rmdir()
        with self.assertRaises(ku.Refused):
            self.read()

    def test_something_else_signed_with_the_key_isnt_an_update(self):
        for text in ('{"version": "4.0.1"}', "[]", "not json", '{"what": "khione-update", "version": "4.0"}',
                     json.dumps({"what": "khione-update", "version": "4.0.1", "file": "../../etc/passwd", "sha256": "0" * 64,
                                 "size": 5, "oldest": "3.4.0", "changes": {}}),
                     json.dumps({"what": "khione-update", "version": "4.0.1", "file": "khione-update-4.0.1.tar.xz", "sha256": "xyz",
                                 "size": 5, "oldest": "3.4.0", "changes": {}})):
            self.info.write_text(text)
            self.signature = self.sign(self.info, self.secret)
            with self.subTest(text), self.assertRaises(ku.Refused):
                self.read()


class Offered(unittest.TestCase):
    """What a signed update means for this computer."""
    INFO = {"version": "4.0.6", "oldest": "3.4.0",
            "changes": {"4.0.6": "Six.", "4.0.5": "Five.", "4.0.0": "Zero.", "3.4.1": "Before."}}

    def test_a_newer_one_is_offered_with_everything_in_between(self):
        self.assertEqual(ku.offer(self.INFO, "4.0.0"), {"version": "4.0.6", "changes": [["4.0.6", "Six."], ["4.0.5", "Five."]]})
        self.assertEqual([version for version, _ in ku.offer(self.INFO, "3.4.0")["changes"]], ["4.0.6", "4.0.5", "4.0.0", "3.4.1"])

    def test_the_same_or_an_older_one_isnt(self):
        self.assertIsNone(ku.offer(self.INFO, "4.0.6"))
        self.assertIsNone(ku.offer(self.INFO, "4.1.0"))

    def test_from_too_old_a_version_it_says_so(self):
        with self.assertRaisesRegex(ku.Refused, "3.3.0.*3.4.0"):
            ku.offer(self.INFO, "3.3.0")


class Fetching(Trust):
    """From a folder, the way it comes from GitHub."""

    def setUp(self):
        super().setUp()
        self.site = self.folder / "site"
        self.site.mkdir()
        self.archive = self.site / "khione-update-4.0.1.tar.xz"
        self.archive.write_bytes(b"a file")
        self.publish()
        self.source = ku.Source(self.site.as_uri() + "/{version}", self.keys)

    def publish(self, **changes):
        import hashlib
        data = self.archive.read_bytes()
        info = json.loads(self.info.read_text()) | {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)} | changes
        self.info.write_text(json.dumps(info))
        latest = self.site / "latest"
        latest.mkdir(exist_ok=True)
        (latest / "khione-update.json").write_bytes(self.info.read_bytes())
        (latest / "khione-update.json.sig").write_bytes(self.sign(self.info, self.secret).read_bytes())
        numbered = self.site / info["version"]
        numbered.mkdir(exist_ok=True)
        (numbered / self.archive.name).write_bytes(data)

    def test_the_newest_is_found_and_its_file_fetched(self):
        info = self.source.newest()
        self.assertEqual(info["version"], "4.0.1")
        seen = []
        path = self.source.fetch(info, self.folder / "here", seen.append)
        self.assertEqual(path.read_bytes(), b"a file")
        self.assertEqual(seen[-1], 1)

    def test_a_file_that_isnt_the_signed_one_is_refused_and_thrown_away(self):
        info = self.source.newest()
        for wrong in (b"a fire", b"a", b"a file and more"):
            (self.site / "4.0.1" / self.archive.name).write_bytes(wrong)
            with self.subTest(wrong), self.assertRaisesRegex(ku.Refused, "isn't the one Khione signed"):
                self.source.fetch(info, self.folder / "here")
            self.assertEqual(list((self.folder / "here").iterdir()), [])

    def test_one_thats_here_already_isnt_fetched_again(self):
        info = self.source.newest()
        self.source.fetch(info, self.folder / "here")
        (self.site / "4.0.1" / self.archive.name).unlink()
        self.assertEqual(self.source.fetch(info, self.folder / "here").read_bytes(), b"a file")

    def test_no_internet_or_no_such_page_is_said_plainly(self):
        with self.assertRaisesRegex(ku.Unreachable, "couldn't reach"):
            ku.Source((self.folder / "nowhere").as_uri() + "/{version}", self.keys).newest()
        page = functools.partial(http.server.SimpleHTTPRequestHandler, directory=self.folder)
        with mock.patch.object(page.func, "log_message"), http.server.HTTPServer(("127.0.0.1", 0), page) as server:
            threading.Thread(target=server.serve_forever).start()
            try:
                with self.assertRaisesRegex(ku.Unreachable, "There's no update on GitHub yet"):
                    ku.Source(f"http://127.0.0.1:{server.server_port}/none/{{version}}", self.keys).newest()
            finally:
                server.shutdown()

    def test_a_page_in_place_of_the_file_is_refused(self):
        """Like the sign-in page of a hotel's Wi-Fi."""
        (self.site / "latest/khione-update.json").write_text("<html>Welcome to our hotel</html>")
        with self.assertRaises(ku.Refused):
            self.source.newest()


class Address(Folder):
    def test_it_is_khiones_unless_this_computers_settings_say_otherwise(self):
        self.assertEqual(ku.address("latest", ku.ADDRESS), "https://github.com/FrosteAto/Khione/releases/latest/download")
        self.assertEqual(ku.address("4.0.1", ku.ADDRESS), "https://github.com/FrosteAto/Khione/releases/download/v4.0.1")
        self.assertEqual(ku.settings(self.folder / "none"), {"address": ku.ADDRESS, "channel": "normal"})
        conf = self.file("updates.conf", "# mine\nchannel = early\n")
        self.assertEqual(ku.settings(conf)["channel"], "early")

    def test_the_early_channel_takes_the_highest_number_that_has_an_update(self):
        releases = [{"tag_name": "v4.0.1", "draft": False, "assets": [{"name": "khione-update.json"}]},
                    {"tag_name": "v4.0.10", "draft": False, "prerelease": True, "assets": [{"name": "khione-update.json"}]},
                    {"tag_name": "v4.0.11", "draft": True, "assets": [{"name": "khione-update.json"}]},
                    {"tag_name": "v4.0.12", "draft": False, "assets": [{"name": "Khione_ULW.iso"}]},
                    {"tag_name": "nightly", "draft": False, "assets": [{"name": "khione-update.json"}]}]
        self.assertEqual(ku.early(releases), "4.0.10")
        with self.assertRaises(ku.Unreachable):
            ku.early([])


@unittest.skipIf(os.geteuid() == 0, "root can write anywhere")
class Written(Folder):
    def test_a_file_is_whole_or_not_there(self):
        path = self.folder / "state.json"
        ku.write(path, "one")
        ku.write(path, "two", mode=0o600)
        self.assertEqual((path.read_text(), path.stat().st_mode & 0o777), ("two", 0o600))
        self.assertEqual([entry.name for entry in self.folder.iterdir()], ["state.json"])


if __name__ == "__main__":
    unittest.main()

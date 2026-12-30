"""khione-update itself, on a pretend computer: it looks for an update, fetches one that's signed with a
key made for the test, installs it, tells how it went, and undoes it. Also the script that gets a
Khione from before 4.0 that far.

    python3 -I tools/tests/test_khione_update_program.py -v
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from functools import lru_cache
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parents[1] / "payload/common/updates")]
import khione_update as ku
import pretend_machine as pretend
import test_whole_update as whole
from releasing import lists, pack

CANT = pretend.missing()
USER = pretend.USER
HOME = f"home/{USER}"
NEW = whole.NEW
NEXT = "99.0.0"
PASSWORD = "only for the tests"
PROGRAM = "/usr/local/bin/khione-update"
AS_USER = ["setpriv", "--reuid", USER, "--regid", USER, "--init-groups", "env", f"HOME=/{HOME}", f"USER={USER}"]


@lru_cache
def key(name):
    return pack.new_key(PASSWORD)


def folder(prefix):
    made = tempfile.TemporaryDirectory(prefix=f"khione-{prefix}-")
    whole.atexit.register(made.cleanup)
    return Path(made.name)


def trusting(payload, *names):
    """Has a copy of Khione trust these keys and no others."""
    keys = payload / "common/updates/keys"
    for old in keys.glob("*.pub"):
        old.unlink()
    for name in names:
        (keys / f"{name}.pub").write_text(key(name)[1])


@lru_cache(1)
def this():
    """This version of Khione, with keys that are only for the tests."""
    copy = folder("this")
    shutil.copytree(whole.packed(), copy, dirs_exist_ok=True, symlinks=True)
    trusting(copy / "payload", "release", "spare")
    lists.add(NEW, copy, copy / "payload/versions", ["node"])
    pretend.forget(copy)
    return copy


@lru_cache(1)
def coming():
    """The one after it, for Khione Node only: a new key, a one-off step, a setting that's different,
    a program that's new and one that's gone."""
    copy = folder("next")
    shutil.copytree(this(), copy, dirs_exist_ok=True, symlinks=True)
    payload = copy / "payload"
    (payload / "VERSION").write_text(f"{NEXT}\n")
    (payload / f"whats-new/{NEXT}.md").write_text("- It's **better**.\n")
    trusting(payload, "another", "spare")
    (payload / "one-off/9999-try.sh").write_text(
        '# editions: node\n# when: after\nset -e\necho "$MODE $ARCH_USER $USER_HOME" >>/etc/one-off-ran\n')
    (payload / "one-off/9998-not-here.sh").write_text("# editions: server ulw\n# when: before\ntouch /etc/one-off-not-here\n")
    with open(payload / "editions/node/dotfiles/config/kitty/kitty.conf", "a") as f:
        f.write("\n# new in this version\n")
    with open(payload / "editions/node/mode.sh", "a") as f:
        f.write("\nAUR_PACKAGES+=(new-from-the-aur)\nOFFICIAL_PACKAGES+=(new-from-arch)\n")
    lists.add(NEXT, copy, payload / "versions", ["node"])
    pretend.forget(copy)
    return copy


@lru_cache
def published(which, signer="spare"):
    """The four files of a release."""
    made, staged = folder("release"), {"this": this, "coming": coming}[which]()
    make = pack.make if signer == "spare" else pack.assemble  # which doesn't mind
    make(staged, made, key(signer)[0], PASSWORD)
    return made


def put_out(machine, files, version):
    """As if it's on GitHub, by both the ways its files are asked for."""
    site = machine.path("pretend/site")
    for place in (site / "latest", site / version, site / "latest/download", site / f"download/v{version}"):
        place.mkdir(parents=True, exist_ok=True)
        for file in Path(files).iterdir():
            shutil.copy(file, place)
    machine.path("etc/khione").mkdir(exist_ok=True)
    machine.path("etc/khione/updates.conf").write_text("address=file:///pretend/site/{version}\n")


def status(machine):
    return json.loads(machine.path("var/lib/khione/update.json").read_text())


@unittest.skipIf(CANT, f"this computer can't pretend: {CANT}")
class OnNode(unittest.TestCase):
    """A Khione Node of this version, with the next one out. Every test gets it as it was installed."""

    @classmethod
    def setUpClass(cls):
        cls.clean = pretend.Machine("node", this())
        cls.addClassCleanup(cls.clean.remove)
        cls.clean.install()
        cls.clean.started()
        cls.clean.path("pretend/calls").write_text("")
        put_out(cls.clean, published("coming"), NEXT)

    def setUp(self):
        self.machine = self.clean.copy()
        self.addCleanup(self.machine.remove)
        self.kernel = self.machine.path(f"usr/lib/modules/{os.uname().release}/vmlinuz")

    def run_as_user(self, *command, **more):
        return self.machine.run([*AS_USER, PROGRAM, *command], check=False, **more)

    def run_as_root(self, *command):
        return self.machine.run([PROGRAM, *command], check=False)

    def called(self, start):
        return [what for _, what in self.machine.calls() if what.startswith(start)]


class Looking(OnNode):
    def test_it_says_whats_new_and_remembers_it(self):
        done = self.run_as_user()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(f"Khione {NEXT} is out. This is {NEW}.", done.stdout)
        self.assertIn("It's **better**.", done.stdout)
        found = json.loads(self.machine.path(f"{HOME}/.local/state/khione/updates.json").read_text())
        self.assertEqual(found["version"], NEXT)

    def test_on_the_newest_it_says_so(self):
        put_out(self.machine, published("this"), NEW)
        self.assertEqual(self.run_as_user("check").stdout, f"This is Khione {NEW}, the newest.\n")
        done = self.run_as_root("apply")
        self.assertEqual((done.returncode, done.stdout), (0, f"This is Khione {NEW}, the newest.\n"))
        self.assertEqual(status(self.machine)["state"], "newest")

    def test_without_internet_it_says_that_and_nothing_else(self):
        self.machine.path("etc/khione/updates.conf").write_text("address=file:///nowhere/{version}\n")
        done = self.run_as_user()
        self.assertEqual((done.returncode, done.stdout), (1, ""))
        self.assertIn("couldn't reach GitHub", done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_changing_things_takes_root(self):
        for what in ("apply", "undo", "start", "adopt"):
            done = self.run_as_user(what)
            self.assertEqual(done.returncode, 1)
            self.assertIn(f"sudo khione-update {what}", done.stderr)

    def test_what_the_servers_dashboard_gets(self):
        def known():
            done = self.run_as_root("known")
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout)
        self.assertEqual(known(), {"version": NEW, "new": NEXT, "restart": False})
        # It asks every hour, but GitHub only once a day.
        shutil.rmtree(self.machine.path("pretend/site"))
        self.assertEqual(known(), {"version": NEW, "new": NEXT, "restart": False})
        newest = self.machine.path("var/lib/khione/newest.json")
        newest.write_text(json.dumps({"checked": 5, "version": None}))
        self.kernel.unlink()
        self.assertEqual(known(), {"version": NEW, "new": None, "restart": True})
        self.machine.path("etc/khione/release").unlink()
        self.assertEqual(known(), {})

    def test_nothing_was_updated_yet(self):
        self.assertEqual(self.run_as_user("status").stdout, f"Nothing was updated yet.\nThis is Khione {NEW}.\n")


class TheNotice(OnNode):
    def notice(self, later="a day"):
        self.machine.path("pretend/calls").write_text("")
        looked = {"a day": 5, "a restart": int(time.time() - time.clock_gettime(time.CLOCK_BOOTTIME)) - 60}.get(later)
        if looked:
            self.machine.run(["sed", "-i", "-E", f's/"noticed": [0-9]+/"noticed": {looked}/', f"/{HOME}/.local/state/khione/updates.json"], check=False)
        done = self.run_as_user("notice")
        return done.returncode, len(self.called("notify-send")), len(self.called("systemd-run"))

    def test_it_comes_once_for_each_version_and_opens_the_window(self):
        self.machine.path("pretend/pressed").write_text("open\n")
        self.assertEqual(self.notice(), (0, 1, 1))
        self.assertIn("An update for Khione is available", self.called("notify-send")[0])
        self.assertIn("khione-updates", self.called("systemd-run")[0])
        self.assertEqual(self.notice(), (0, 0, 0))

    def test_it_asks_the_internet_once_a_day(self):
        """The timer goes every hour, for what's on this computer itself."""
        self.notice()
        self.assertEqual(len(self.called("informant")), 1)
        put_out(self.machine, published("coming", "stranger"), NEXT)
        self.assertEqual(self.notice("an hour"), (0, 0, 0))
        self.assertEqual(self.called("informant"), [])
        self.assertEqual(self.notice(), (1, 0, 0), "it looks again")

    def test_it_asks_again_after_a_restart(self):
        """Khione 4.2.0 came out at 16:42, the PC had looked at 11:00, and a restart at 16:43 showed nothing."""
        put_out(self.machine, published("this"), NEW)
        self.notice()
        put_out(self.machine, published("coming"), NEXT)
        self.assertEqual(self.notice("an hour"), (0, 0, 0))
        self.assertEqual(self.notice("a restart")[:2], (0, 1))

    def test_a_new_kernel_asks_for_a_restart_once(self):
        """Until then, what wasn't loaded yet is gone: a USB stick that's plugged in does nothing."""
        self.notice()
        self.kernel.unlink()
        self.assertEqual(self.notice("an hour"), (0, 1, 0))
        self.assertIn("Restart when it suits you", self.called("notify-send")[0])
        self.assertEqual(self.notice("an hour"), (0, 0, 0))

    def test_closing_it_opens_nothing(self):
        self.machine.path("pretend/pressed").write_text("")
        self.assertEqual(self.notice(), (0, 1, 0))

    def test_one_that_couldnt_be_shown_comes_again(self):
        self.machine.path("pretend/broken").write_text("notify-send *\n")
        self.assertEqual(self.notice(), (1, 1, 0))
        self.machine.path("pretend/broken").unlink()
        self.assertEqual(self.notice()[:2], (0, 1))

    def test_theres_none_without_something_new(self):
        put_out(self.machine, published("this"), NEW)
        self.assertEqual(self.notice(), (0, 0, 0))

    def test_one_that_stopped_halfway_is_told_about_once(self):
        """Somebody whose computer went off may not think of the update again."""
        self.assertEqual(self.notice()[:2], (0, 1))
        going = {"state": "running", "began": 5, "version": NEXT, "from": NEW, "steps": ["One"], "step": 0, "part": 0, "undo": "half"}
        ku.write(self.machine.path("var/lib/khione/update.json"), json.dumps(going))
        self.machine.path("pretend/pressed").write_text("open\n")
        self.assertEqual(self.notice(), (0, 1, 1))
        self.assertIn(f"The update to Khione {NEXT} stopped halfway", self.called("notify-send")[0])
        self.assertEqual(self.notice(), (0, 0, 0))
        ku.write(self.machine.path("var/lib/khione/update.json"), json.dumps(going | {"began": 6, "undoing": True}))
        self.assertEqual(self.notice(), (0, 1, 1))
        self.assertIn("Undoing", self.called("notify-send")[0])

    def test_one_that_stopped_is_told_about_without_internet_too(self):
        ku.write(self.machine.path("var/lib/khione/update.json"), json.dumps({"state": "running", "began": 5, "version": NEXT, "undo": None}))
        put_out(self.machine, published("coming", "stranger"), NEXT)
        self.assertEqual(self.notice()[1], 1)

    def test_archs_news_is_told_about_once_and_opens_the_hub(self):
        """Its updates wait for that, every night."""
        self.machine.path("pretend/news").write_text("By hand\n")
        self.machine.path("pretend/pressed").write_text("open\n")
        self.assertEqual(self.notice(), (0, 1, 1))
        self.assertIn("Arch has news to read", self.called("notify-send")[0])
        self.assertIn("/usr/local/bin/khione-hub", self.called("systemd-run")[0])
        self.assertTrue(self.machine.path("pretend/news").exists(), "nobody has read it yet")
        self.assertEqual(self.notice(), (0, 1, 1))
        self.assertIn("An update for Khione is available", self.called("notify-send")[0])
        self.assertEqual(self.notice(), (0, 0, 0))
        self.machine.path("pretend/news").write_text("Another\nBy hand\n")
        self.assertEqual(self.notice(), (0, 1, 1))

    def test_an_update_that_isnt_khiones_is_never_shown(self):
        put_out(self.machine, published("coming", "stranger"), NEXT)
        self.assertEqual(self.notice(), (1, 0, 0))


class UndoingArch(OnNode):
    """Arch's own packages, back as they were before their last update."""

    def setUp(self):
        super().setUp()
        self.new("kitty 99.0-1\nnano 1:99.0-1\n")

    def new(self, packages):
        self.machine.path("pretend/new-packages").write_text(packages)
        self.machine.run(["pacman", "-Syu"])

    def version(self, *names):
        return [self.machine.path(f"pretend/installed/{name}").read_text().strip() for name in names]

    def undo(self):
        self.machine.path("pretend/calls").write_text("")
        return self.run_as_root("undo-arch", "--yes")

    def test_there_and_back(self):
        self.assertEqual(self.version("kitty", "nano"), ["99.0-1", "1:99.0-1"])
        self.machine.run(["touch", "/var/cache/pacman/pkg/kitty-1.0-1-x86_64.pkg.tar.zst"])
        done = self.undo()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("on 2026-12-28 at 16:07, with 2 packages:\n\nkitty, nano\n", done.stdout)
        self.assertIn("1 of the old versions aren't on this computer", done.stdout)
        [call] = self.called("pacman -U")
        self.assertRegex(call, r" /var/cache/pacman/pkg/kitty-1.0-1-x86_64.pkg.tar.zst "
                               r"https://archive.archlinux.org/packages/n/nano/nano-1.0-1-x86_64.pkg.tar.zst$")
        self.assertEqual(self.version("kitty", "nano"), ["1.0-1", "1.0-1"])
        self.assertTrue(self.machine.path("var/lib/khione/arch-waits").exists(), "or tonight brings it back")
        self.assertIn("There's no update of Arch's to undo", self.undo().stderr)

    def test_archs_news_doesnt_stop_it_and_the_other_hooks_stay(self):
        write = self.machine.path("etc/pacman.d/hooks/mine.hook")
        self.machine.run(["touch", "/etc/pacman.d/hooks/mine.hook"])
        self.assertTrue(write.exists())
        self.assertEqual(self.undo().returncode, 0)
        hooks = self.machine.path("pretend/hooks").read_text()
        self.assertIn("00-informant.hook -> /dev/null", hooks)
        self.assertIn("mine.hook -> /etc/pacman.d/hooks/mine.hook", hooks)

    def test_another_goes_one_step_further_back(self):
        self.new("kitty 99.0-2\n")
        self.machine.run(["touch", "/var/cache/pacman/pkg/kitty-99.0-1-x86_64.pkg.tar.zst"])
        self.undo()
        self.assertEqual(self.version("kitty", "nano"), ["99.0-1", "1:99.0-1"])
        self.undo()
        self.assertEqual(self.version("kitty", "nano"), ["1.0-1", "1.0-1"])

    def test_when_pacman_refuses_nothing_waits(self):
        self.machine.path("pretend/broken").write_text("pacman -U *\n")
        done = self.undo()
        self.assertEqual(done.returncode, 1)
        self.assertIn("That didn't work", done.stderr)
        self.assertFalse(self.machine.path("var/lib/khione/arch-waits").exists())

    def test_it_asks_first(self):
        done = self.run_as_root("undo-arch")
        self.assertEqual((done.returncode, self.called("pacman -U")), (1, []))
        self.assertIn("nobody to ask", done.stderr)


class Installing(OnNode):
    def test_there_and_back(self):
        before = whole.steady(self.machine.files())
        done = self.run_as_root("apply")
        self.assertEqual(done.returncode, 0, done.stdout[-3000:] + done.stderr)
        self.assertEqual((status(self.machine)["state"], status(self.machine)["undo"]), ("done", "whole"))
        self.assertEqual(ku.read_release(self.machine.path("etc/khione/release"))["VERSION"], NEXT)
        self.assertEqual(self.machine.text("/etc/one-off-ran"), f"node {USER} /{HOME}\n")
        self.assertFalse(self.machine.path("etc/one-off-not-here").exists())
        # Its new packages are here, and nothing is left of the rule that building one takes.
        for name in ("new-from-the-aur", "new-from-arch"):
            self.assertTrue(self.machine.path(f"pretend/installed/{name}").exists(), name)
        self.assertEqual([path for path in self.machine.files() if path.startswith("etc/sudoers.d/")], [])
        self.assertIn("# new in this version", self.machine.text(f"/{HOME}/.config/kitty/kitty.conf"))
        self.assertFalse(self.machine.path("var/lib/khione/update").exists(), "what was fetched is still there")
        # It trusts what this version says from now on, and not the key that was dropped.
        keys = {path.name for path in self.machine.path("usr/local/lib/khione/update-keys").iterdir()}
        self.assertEqual(keys, {"another.pub", "spare.pub"})
        self.assertIn(f"This is Khione {NEXT}, the newest.", self.run_as_root("apply").stdout + self.run_as_user().stderr)

        self.assertIn(f"Khione {NEXT} was installed", self.run_as_user("status").stdout)
        done = self.run_as_root("undo")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.machine.path("etc/one-off-ran").unlink()
        after = whole.steady(self.machine.files())
        # When it last looked, and the cursor's pictures: both the theme and Khione bring those.
        others = {path for path in after if path.startswith((f"{HOME}/.local/state", f"{HOME}/.icons/"))}
        self.assertEqual(whole.differences(before, after, {*before, *after} - others), {})
        self.assertIn(f"This is Khione {NEW}.", self.run_as_user("status").stdout)
        done = self.run_as_root("undo")
        self.assertEqual((done.returncode, done.stderr), (1, "There's no update to undo.\n"))

    def test_it_finds_the_update_again_after_the_computer_went_off(self):
        """Somebody on the early channel has changed what says where updates come from. It's needed to go on."""
        whole_one = self.machine.copy()
        self.addCleanup(whole_one.remove)
        whole_one.run(["python3", "-I", PROGRAM, "apply"])
        at = next(number for number, (_, what) in enumerate(whole_one.calls(), 1) if "khione-updates.desktop" in what)
        self.machine.path("pretend/off-at").write_text(str(at))
        self.machine.path("pretend/synced").touch()
        self.machine.run(["bash", "-c", f"python3 -I {PROGRAM} apply; true"], check=False)
        self.machine.lose_power()
        self.machine.path("pretend/off-at").unlink()
        self.assertEqual(self.machine.path("etc/khione/updates.conf").read_text(), "address=file:///pretend/site/{version}\n")
        done = self.run_as_root("apply")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(status(self.machine)["state"], "done")

    def refused(self, said):
        """Nothing changed, and nothing of it is left."""
        before = whole.steady(self.machine.files())
        self.machine.path("pretend/calls").write_text("")
        done = self.run_as_root("apply")
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertRegex(done.stderr, said)
        self.assertNotIn("Traceback", done.stderr)
        self.assertEqual((status(self.machine)["state"], bool(re.search(said, status(self.machine)["why"]))), ("failed", True))
        after = whole.steady(self.machine.files())
        self.assertEqual(whole.differences(before, after, {*before, *after}), {})
        self.assertEqual(self.machine.calls(), [])

    def test_one_signed_with_the_other_key_counts(self):
        put_out(self.machine, published("coming", "release"), NEXT)
        self.assertEqual(self.run_as_root("apply").returncode, 0)

    def test_one_signed_by_somebody_else_is_refused(self):
        put_out(self.machine, published("coming", "stranger"), NEXT)
        self.refused("isn't signed by Khione")

    def test_a_file_that_was_swapped_is_refused(self):
        target = self.machine.path(f"pretend/site/{NEXT}") / ku.ARCHIVE.format(NEXT)
        shutil.copy(published("this") / ku.ARCHIVE.format(NEW), target)
        self.refused("isn't the one Khione signed")

    def test_one_with_another_version_in_it_is_refused(self):
        """An old update, signed again by mistake."""
        files = folder("wrong")
        shutil.copytree(published("coming"), files, dirs_exist_ok=True)
        archive = files / ku.ARCHIVE.format(NEXT)
        shutil.copy(published("this") / ku.ARCHIVE.format(NEW), archive)
        info = files / ku.INFO
        info.write_text(json.dumps(json.loads(info.read_text()) | {"sha256": ku.checksum(archive), "size": archive.stat().st_size}))
        pack.sign(info, key("release")[0], PASSWORD)
        put_out(self.machine, files, NEXT)
        self.refused(f"Khione {re.escape(NEW)} is in it")

    def test_one_that_reaches_outside_its_folder_is_refused(self):
        import io
        import tarfile
        files = folder("odd")
        shutil.copytree(published("coming"), files, dirs_exist_ok=True)
        archive = files / ku.ARCHIVE.format(NEXT)
        with tarfile.open(archive, "w:xz") as odd:
            entry = tarfile.TarInfo("../../../../etc/odd")
            entry.size = 3
            odd.addfile(entry, io.BytesIO(b"odd"))
        info = files / ku.INFO
        info.write_text(json.dumps(json.loads(info.read_text()) | {"sha256": ku.checksum(archive), "size": archive.stat().st_size}))
        pack.sign(info, key("release")[0], PASSWORD)
        put_out(self.machine, files, NEXT)
        self.refused("couldn't be unpacked")
        self.assertFalse(self.machine.path("etc/odd").exists())

    def test_archs_news_comes_first_and_going_on_doesnt_fetch_it_again(self):
        self.machine.path("pretend/news").write_text("Manual intervention needed\n")
        done = self.run_as_root("apply")
        self.assertEqual(done.returncode, 3)
        self.assertIn("- Manual intervention needed", done.stdout)
        self.assertEqual(self.called("pacman -S"), [])
        (self.machine.path(f"pretend/site/{NEXT}") / ku.ARCHIVE.format(NEXT)).unlink()
        done = self.run_as_root("apply", "--news-read")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_in_the_background_it_outlives_the_window(self):
        """What pkexec runs for the window comes back at once, with the update under way."""
        self.machine.path("pretend/calls").write_text("")
        done = self.machine.run(["bash", "-c", f"""{PROGRAM} start && echo came-back
            cp /var/lib/khione/update.json /tmp/first
            {PROGRAM} start; echo "again: $?"
            while [[ -e /pretend/going ]]; do read -rt 0.2 <><(:) || true; done"""], check=False)
        self.assertIn("came-back", done.stdout, done.stderr)
        self.assertIn("again: 1", done.stdout)
        self.assertIn("already being updated", done.stderr)
        self.assertEqual(json.loads(self.machine.path("tmp/first").read_text())["state"], "running")
        self.assertEqual(status(self.machine)["state"], "done")
        started, = self.called("systemd-run")
        for part in ("--unit=khione-update", "systemd-inhibit", "sleep:shutdown", "khione-update apply"):
            self.assertIn(part, started)

    def test_one_that_was_cut_off_while_fetching_starts_again(self):
        done = self.machine.run(["bash", "-c", f"""mkfifo /pretend/slow; rm /pretend/site/{NEXT}/*.tar.xz
            ln -s /pretend/slow "/pretend/site/{NEXT}/{ku.ARCHIVE.format(NEXT)}"
            exec 9<>/pretend/slow
            head -c 9000000 /dev/zero >&9 &
            {PROGRAM} apply & update=$!
            until grep -qs '"part": 0.[0-9]*[1-9]' /var/lib/khione/update.json; do
              ((SECONDS < 60)) || {{ cat /var/lib/khione/update.json; exit 9; }}
              read -rt 0.1 <><(:) || true
            done
            kill -9 "$update"
            wait "$update" """], check=False)
        self.assertIn("Killed", done.stderr, done.stdout)
        self.assertIn("stopped halfway", self.run_as_user("status").stdout)
        put_out_again = self.machine.path(f"pretend/site/{NEXT}") / ku.ARCHIVE.format(NEXT)
        put_out_again.unlink()
        shutil.copy(published("coming") / ku.ARCHIVE.format(NEXT), put_out_again)
        self.assertEqual(self.run_as_root("apply").returncode, 0)


@unittest.skipIf(CANT, f"this computer can't pretend: {CANT}")
class FromBefore(unittest.TestCase):
    """A Khione that doesn't look for updates, and doesn't know its version."""
    OLD = [version for version in whole.OLD if ku.newer("4.0.0", version)]

    def machine(self, edition, version):
        machine = whole.installed(edition, version)
        self.addCleanup(machine.remove)
        machine.path("etc/khione/release").unlink()
        return machine

    def get(self, machine, *more):
        put_out(machine, published("this"), NEW)
        machine.path("etc/khione/updates.conf").unlink()
        shutil.copy(published("this") / "get-khione-updates.sh", machine.path("pretend/get.sh"))
        return machine.run(["env", "KHIONE_SITE=file:///pretend/site", "bash", "/pretend/get.sh", *more], check=False)

    def test_every_edition_and_version_is_recognised(self):
        for version in self.OLD:
            for edition in pretend.EDITIONS:
                with self.subTest(edition=edition, version=version):
                    machine = self.machine(edition, version)
                    # Whoever lives there changed some things by now.
                    machine.run(["bash", "-c", f"""cd /{HOME}/.config; find . -name '*.conf' -exec sh -c 'echo "# mine" >>"$1"' _ {{}} \\;
                        echo '# mine' >>/etc/greetd/config.toml"""])
                    # And lost or changed half of what only this edition has: nearly all of a Node is on a Server too.
                    others = set().union(*(whole.listed(each).at(version) for each in pretend.EDITIONS if each != edition))
                    own = sorted(set(whole.listed(edition).at(version)) - others)
                    machine.path("pretend/own").write_text("".join(f"/{whole.place(path)}\n" for path in own[::2]))
                    machine.run(["bash", "-c", """while read -r file; do
                        if ((number++ % 3)); then rm -f "$file"; elif [[ -f "$file" && ! -L "$file" ]]; then echo "# mine" >>"$file"; fi
                      done </pretend/own"""])
                    before = whole.steady(machine.files())
                    done = self.get(machine)
                    name = "ULW" if edition == "ulw" else edition.capitalize()
                    self.assertIn(f"This looks like Khione {name} {version}, set up for {USER}", done.stdout)
                    # There's no terminal here to answer in, so that's as far as it goes.
                    self.assertEqual(done.returncode, 1)
                    self.assertIn("nobody to ask", done.stderr)
                    after = whole.steady(machine.files())
                    self.assertEqual(whole.differences(before, after, {*before, *after}), {})
                    self.assertFalse(machine.path("etc/khione/release").exists())

    def test_somebody_who_says_no_is_told_how_to_say_it_themselves(self):
        loader = importlib.machinery.SourceFileLoader("khione_update_program", str(whole.HERE.parents[1] / "payload/common/updates/khione-update"))
        program = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(program)
        said = io.StringIO()
        with mock.patch.object(program.ku, "read_release", return_value={}), mock.patch.object(program, "agreed", return_value=False), \
                mock.patch.object(program, "recognise", return_value=("server", "3.4.1", "tester", 0.8)), contextlib.redirect_stdout(said):
            self.assertEqual(program.adopt(mock.Mock(yes=False)), 1)
        file = said.getvalue().partition(f"sudo tee {ku.RELEASE} <<'END'\n")[2].partition("END")[0]
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "release").write_text(file)
            self.assertEqual(ku.read_release(Path(folder, "release")), {"VERSION": "3.4.1", "EDITION": "server", "KHIONE_USER": "tester"})

    def test_it_ends_up_on_this_version_and_looks_for_the_next(self):
        machine = self.machine("node", self.OLD[0])
        done = self.get(machine, "--yes")
        self.assertEqual(done.returncode, 0, done.stdout[-3000:] + done.stderr[-3000:])
        self.assertEqual(ku.read_release(machine.path("etc/khione/release")), {"VERSION": NEW, "EDITION": "node", "KHIONE_USER": USER})
        self.assertEqual([path.name for path in machine.path("var/lib/khione").glob("get.*")], [])
        put_out(machine, published("coming"), NEXT)
        self.assertIn(f"Khione {NEXT} is out", machine.run([*AS_USER, PROGRAM]).stdout)

    def test_archs_news_is_shown_first(self):
        """The update stops for it, and names a command that they don't have yet."""
        machine = self.machine("node", self.OLD[-1])
        machine.path("pretend/news").write_text("Manual intervention needed\n")
        done = self.get(machine, "--yes")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("Manual intervention needed", done.stdout)
        self.assertNotIn("khione-update apply", done.stdout + done.stderr)
        self.assertFalse(machine.path("etc/khione/release").exists())
        self.assertTrue(machine.path("pretend/news").exists())
        done = machine.run(["bash", "-c", "echo | KHIONE_SITE=file:///pretend/site bash /pretend/get.sh --yes"], check=False)
        self.assertEqual(done.returncode, 0, done.stdout[-3000:] + done.stderr[-3000:])
        self.assertEqual(ku.read_release(machine.path("etc/khione/release"))["VERSION"], NEW)

    def test_the_script_refuses_what_isnt_signed_or_was_swapped(self):
        machine = self.machine("node", self.OLD[-1])
        before = whole.steady(machine.files())
        put_out(machine, published("this", "stranger"), NEW)
        shutil.copy(published("this") / "get-khione-updates.sh", machine.path("pretend/get.sh"))
        get = ["env", "KHIONE_SITE=file:///pretend/site", "bash", "/pretend/get.sh", "--yes"]
        done = machine.run(get, check=False)
        self.assertEqual(done.returncode, 1)
        self.assertIn("isn't signed by Khione", done.stderr)
        put_out(machine, published("this"), NEW)
        with open(machine.path(f"pretend/site/download/v{NEW}") / ku.ARCHIVE.format(NEW), "ab") as f:
            f.write(b"x")
        done = machine.run(get, check=False)
        self.assertEqual(done.returncode, 1)
        self.assertIn("isn't the one Khione signed", done.stderr)
        machine.path("etc/khione/updates.conf").unlink()
        after = whole.steady(machine.files())
        self.assertEqual(whole.differences(before, after, {*before, *after}), {})

    def test_an_older_khione_is_told_it_cant(self):
        machine = pretend.Machine("node", this())
        self.addCleanup(machine.remove)
        machine.path("usr/local/share/khione").mkdir(parents=True)
        done = self.get(machine, "--yes")
        self.assertEqual(done.returncode, 1)
        self.assertIn("doesn't look like Khione 3.4.0 or newer", done.stderr)

    def test_until_then_the_commands_say_what_to_do(self):
        machine = pretend.Machine("node", this())
        self.addCleanup(machine.remove)
        machine.install()
        machine.path("etc/khione/release").unlink()
        done = machine.run([*AS_USER, PROGRAM], check=False)
        self.assertEqual(done.returncode, 1)
        self.assertIn("from before 4.0", done.stderr)


class TheFiles(unittest.TestCase):
    """What tools/release.py makes."""

    @unittest.skipIf(CANT, f"this computer can't pretend: {CANT}")
    def test_the_same_khione_makes_the_same_file(self):
        with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
            again = pack.pack(this(), Path(tmp) / "again.tar.xz")
            self.assertEqual(ku.checksum(again), ku.checksum(published("this") / ku.ARCHIVE.format(NEW)))

    @unittest.skipIf(CANT, f"this computer can't pretend: {CANT}")
    def test_only_whats_in_git_goes_in(self):
        import tarfile
        with tarfile.open(published("this") / ku.ARCHIVE.format(NEW)) as archive:
            entries = archive.getmembers()
        names = {entry.name for entry in entries}
        self.assertIn("payload/update.py", names)
        self.assertEqual([name for name in names if "__pycache__" in name or name.endswith((".key", ".pyc"))], [])
        self.assertEqual({(entry.uid, entry.mtime) for entry in entries}, {(0, 0)})
        for entry in entries:
            if entry.isfile():
                self.assertEqual(entry.mode, 0o755 if os.access(this() / entry.name, os.X_OK) else 0o644, entry.name)

    @unittest.skipIf(CANT, f"this computer can't pretend: {CANT}")
    def test_one_that_somebody_wouldnt_accept_isnt_made(self):
        """Not with a key nobody has yet, nor with one that this version drops: its own updates couldn't be
        looked for any more then."""
        for which, signer in ((this, "stranger"), (coming, "another"), (coming, "release")):
            with self.subTest(signer), tempfile.TemporaryDirectory(dir="/var/tmp") as tmp, \
                    self.assertRaisesRegex(pack.Wrong, "wouldn't accept"):
                pack.make(which(), tmp, key(signer)[0], PASSWORD, this() / "payload/common/updates/keys")

    def test_a_wrong_password_doesnt_sign(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp, "x")
            file.write_text("x")
            with self.assertRaisesRegex(pack.Wrong, "isn't the key's password"):
                pack.sign(file, key("release")[0], "something else")
            self.assertEqual([path.name for path in Path(tmp).iterdir()], ["x"])
            self.assertEqual(len(pack.sign(file, key("release")[0], PASSWORD).read_bytes()), 64)

    def test_a_key_is_never_saved_without_its_password(self):
        secret, public = key("release")
        self.assertIn("ENCRYPTED PRIVATE KEY", secret)
        self.assertIn("BEGIN PUBLIC KEY", public)
        self.assertNotIn("PRIVATE", public)

    def test_no_private_key_is_in_the_repo(self):
        found = subprocess.run(["git", "-C", pack.REPO, "grep", "-lE", "BEGIN (ENCRYPTED |OPENSSH |RSA )?PRIVATE KEY-----$"],
                               capture_output=True, text=True).stdout.split()
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()

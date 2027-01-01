"""Updates every edition from every version that can be, on a pretend computer (pretend_machine.py),
and compares that with a new install: once where nobody touched anything, and once where somebody
changed every setting there is.

    python3 -I tools/tests/test_whole_update.py -v
"""
import atexit
import json
import os
import re
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parents[1] / "payload/common/updates")]
import khione_update as ku
import pretend_machine as pretend
from releasing import lists, pack

CANT = pretend.missing()
USER = pretend.USER
HOME = f"home/{USER}"
NEW = pack.version()
OLD = [version for version in lists.read("desktop")["versions"] if version != NEW]
MARK = b"\n# somebody was here\n"
UPDATE = ["python3", "-I", "/opt/khione/payload/update.py"]
# Logs, notes on the update itself, and what's made anew each time.
CHANGING = re.compile(r"var/log/khione|var/lib/khione(/|$)|var/lib/aide|var/cache/pacman|home/tester/\.cache|etc/\.git|run/"
                      r"|etc/(passwd|shadow|group|gshadow)-?$|etc/ld\.so|etc/khione/release|.*__pycache__")
# What has to work for somebody to finish an update that stopped, or undo it.
WAY_OUT = [*(f"usr/local/bin/{name}" for name in ("khione-update", "khione-updates")),
           *(f"usr/local/lib/khione/{name}.py" for name in ("khione_update", "khione_launch", "khione_ui"))]
# Changed or taken away by somebody in CutOff.lived_in.
SOMEBODYS = [f"{HOME}/.config/kitty/kitty.conf", "etc/greetd/config.toml", f"{HOME}/.config/autostart/khione-welcome.desktop",
             "etc/systemd/system/khione-auto-update.timer"]
# What only asks something. One of these that breaks looks just like "no", to any script.
QUESTIONS = ("sudo grep ", "pacman -Q", "sudo pacman -Q")
# Checked in full with KHIONE_TESTS=all, which takes some minutes. With KHIONE_TESTS=every-step an update
# is also stopped at every single step of it, which takes most of an hour.
EVERY_STEP = os.environ.get("KHIONE_TESTS") == "every-step"
EVERYTHING = EVERY_STEP or os.environ.get("KHIONE_TESTS") == "all"


@lru_cache(1)
def packed():
    """The update, as it's released."""
    folder = tempfile.TemporaryDirectory(prefix="khione-packed-")
    atexit.register(folder.cleanup)
    return pack.stage(folder.name)


def listed(edition):
    return ku.Lists.read(packed() / f"payload/versions/{edition}.json")


def place(path):
    """Where a path from the lists is."""
    return path.replace("~/", f"{HOME}/", 1) if path.startswith("~/") else path


@lru_cache
def fresh(edition):
    machine = pretend.Machine(edition, packed())
    try:
        machine.install()
        return machine.files()
    finally:
        machine.remove()


@lru_cache
def kept(edition, version):
    machine = pretend.Machine(edition, pretend.release(version))
    atexit.register(machine.remove)
    machine.install()
    machine.started()
    machine.source = packed()
    ku.write_release(version, edition, USER, machine.path("etc/khione/release"))
    machine.path("pretend/calls").write_text("")
    return machine


def installed(edition, version):
    """One that has been in use since an earlier version, and now gets to know which that was."""
    return kept(edition, version).copy()


def update(machine, *more, check=True):
    done = machine.run([*UPDATE, *more], check=False)
    status = json.loads(machine.path("var/lib/khione/update.json").read_text())
    if check and done.returncode:
        raise AssertionError(f"The update stopped: {status}\n{done.stdout[-6000:]}{done.stderr[-3000:]}")
    return done, status


def how_it_went(machine):
    """What Khione Updates says about it, with nothing going on any more."""
    return json.loads(machine.run(["python3", "-I", "-c", "import json, sys; sys.path.insert(0, '/opt/khione/payload/common/updates');"
                                   "import khione_update as ku; print(json.dumps(ku.read_status()))"]).stdout)


def steady(files):
    return {path: what for path, what in files.items() if not CHANGING.match(path)}


def differences(one, other, paths):
    return {path: (one.get(path), other.get(path)) for path in paths if one.get(path) != other.get(path)}


class Updated:
    """edition and version are filled in for each."""
    changed = ()

    @classmethod
    def prepare(cls):
        """What the person did before."""

    @classmethod
    def setUpClass(cls):
        with ThreadPoolExecutor(2) as both:
            new = both.submit(fresh, cls.edition)
            cls.machine = both.submit(installed, cls.edition, cls.version).result()
            cls.addClassCleanup(cls.machine.remove)
            cls.new = new.result()
        cls.lists = listed(cls.edition)
        cls.was, cls.now = cls.lists.at(cls.version), cls.lists.at(NEW)
        cls.prepare()
        cls.before = cls.machine.files()
        done, cls.status = update(cls.machine)
        cls.output = done.stdout + done.stderr
        cls.after = cls.machine.files()
        cls.calls = [what for _, what in cls.machine.calls()]

    def test_it_says_its_done_and_which_version_this_is(self):
        self.assertEqual((self.status["state"], self.status["version"], self.status["from"]), ("done", NEW, self.version))
        self.assertEqual(ku.read_release(self.machine.path("etc/khione/release")),
                         {"VERSION": NEW, "EDITION": self.edition, "KHIONE_USER": USER})

    def test_only_what_the_steps_say_was_gone_wrong_is_mentioned(self):
        expected = ("authorized_keys is empty",)
        self.assertEqual([note for note in self.status["notes"] if not any(each in note for each in expected)], [])

    def test_what_finishes_an_update_that_stops_goes_in_first(self):
        first = next(call for call in self.calls if re.search(r"^sudo install .*/usr/local/bin/\S", call))
        self.assertIn("/khione-update ", first)

    def test_it_leaves_alone_what_only_a_first_install_does(self):
        for never in ("reboot", "ufw default", "ufw --force", "informant read", "aide --init", "pacman -Rns", "pipx ",
                      "systemctl restart greetd", "systemctl try-restart greetd", "systemctl --user restart plasma"):
            self.assertEqual([call for call in self.calls if call.startswith(never)], [], never)

    def test_arch_goes_first_and_only_new_packages_after_it(self):
        pacman = [call for call in self.calls if call.startswith(("pacman -S", "yay -S")) and "-Si" not in call]
        self.assertTrue(pacman[0].startswith("pacman -Syu"), pacman)
        new = set(self.lists.at(NEW, "packages")) - set(self.lists.at(self.version, "packages"))
        asked = {word for call in pacman[1:] for word in call.split()[2:] if not word.startswith("-")}
        self.assertLessEqual(asked - {"git"}, new)
        there = {path.name for path in self.machine.path("pretend/installed").iterdir()}
        self.assertLessEqual(new, there)

    def test_the_user_never_gets_to_install_things_without_a_password(self):
        """There's a session open, with all that's running in it."""
        self.assertEqual([path for path in self.after if path.startswith("etc/sudoers.d/")], [])
        if not any(call.startswith("yay -S") for call in self.calls):
            self.assertFalse([call for call in self.calls if "visudo" in call or "nopasswd" in call])

    def test_the_new_one_off_steps_are_done_and_ticked(self):
        done = self.machine.path("var/lib/khione/one-off-done").read_text().split()
        self.assertEqual(done, sorted(path.name for path in (packed() / "payload/one-off").glob("*.sh")))

    def test_what_khione_stopped_shipping_is_gone(self):
        left = [path for path in self.was if path not in self.now and ku.removable(path)
                and path not in self.changed and place(path) in self.after]
        self.assertEqual(left, [])


@unittest.skipIf(CANT, f"this computer can't pretend: {CANT}")
class Untouched(Updated):
    """Nobody changed a thing: it's the same as a new install."""

    def test_every_file_is_as_in_a_new_install(self):
        paths = {place(path) for path in self.now if ku.whose(path) != "shared"}
        self.assertEqual(differences(self.new, self.after, paths), {})

    def test_what_others_change_too_has_khiones_part(self):
        for path in self.now:
            if ku.whose(path) == "shared" and path != "etc/security/faillock.conf" and self.now[path] != ["*"]:
                self.assertEqual(self.new[place(path)], self.after.get(place(path)), path)

    def test_doing_it_again_changes_nothing(self):
        """Neither the usual way, which has nothing to do, nor all over again."""
        before = steady(self.machine.files())
        for more in ((), ("--again",)):
            self.machine.path("pretend/calls").write_text("")
            update(self.machine, *more)
            after = steady(self.machine.files())
            self.assertEqual(differences(before, after, {*before, *after}), {})
            self.assertEqual([what for _, what in self.machine.calls() if ("restart" in what or what.startswith("systemctl start"))
                              and "khione-patching" not in what], [])

    def test_nothing_is_said_to_be_somebodys(self):
        self.assertEqual((self.status["kept"], self.status["replaced"]), ([], []))


@unittest.skipIf(CANT, f"this computer can't pretend: {CANT}")
class Lived(Updated):
    """Somebody changed every setting, switched things off, took things away and added their own."""
    OWN = {f"{HOME}/.local/share/khione/konsave-profiles/mine.knsv": "mine",
           f"{HOME}/.local/share/khione/wallpapers/mine.png": "mine",
           f"{HOME}/.local/share/khione/theme-dotfiles/mine/config/x": "mine",
           f"{HOME}/.config/kitty/mine.conf": "mine", f"{HOME}/Documents/letter.txt": "Dear all,",
           "usr/local/bin/my-tool": "#!/bin/sh\n", "etc/systemd/system/mine.service": "[Service]\nExecStart=/usr/bin/true\n",
           "etc/systemd/system/khione-tidy-packages.timer.d/override.conf": "[Timer]\nOnCalendar=monthly\n",
           "etc/sysctl.d/98-mine.conf": "vm.swappiness = 10\n"}
    OFF = "etc/systemd/system/timers.target.wants/khione-auto-update.timer"
    MASKED = "auditd.service"
    REMOVED = "~/.config/autostart/khione-welcome.desktop"
    PROGRAM = "usr/local/bin/khione-welcome"

    @classmethod
    def prepare(cls):
        machine = cls.machine
        cls.changed = [path for path in cls.was if ku.whose(path) == "theirs" and path != cls.REMOVED
                       and f"{place(path)}" in machine.files()]
        targets = [f"/{place(path)}" for path in [*cls.changed, cls.PROGRAM]]
        machine.path("pretend/targets").write_text("\n".join(targets))
        machine.path("pretend/mark").write_bytes(MARK)
        machine.run(["bash", "-c", "while IFS= read -r file; do cat /pretend/mark >>\"$file\"; done < <(cat /pretend/targets; echo)"])
        for path, content in cls.OWN.items():
            machine.path("pretend/one").write_text(content)
            owner = USER if path.startswith(HOME) else "root"
            machine.run(["bash", "-c", f'mkdir -p "$(dirname "/{path}")"; cp /pretend/one "/{path}"; chown {owner}: "/{path}"'])
        machine.run(["rm", f"/{cls.OFF}", f"/{place(cls.REMOVED)}"])
        machine.run(["systemctl", "mask", cls.MASKED])
        machine.path("pretend/installed/firefox").unlink()

    def test_there_was_something_to_change(self):
        self.assertGreater(len(self.changed), 10)
        for path in (self.OFF, self.REMOVED, self.PROGRAM):
            self.assertIn(path, self.was)

    def test_every_change_is_still_there(self):
        self.assertEqual(differences(self.before, self.after, [place(path) for path in self.changed]), {})

    def test_what_they_added_is_still_there(self):
        self.assertEqual(differences(self.before, self.after, self.OWN), {})

    def test_what_they_masked_is_still_masked(self):
        self.assertEqual(str(self.machine.path(f"etc/systemd/system/{self.MASKED}").readlink()), "/dev/null")

    def test_what_they_took_away_or_switched_off_doesnt_come_back(self):
        self.assertNotIn(self.OFF, self.after)
        self.assertNotIn(place(self.REMOVED), self.after)
        self.assertFalse(self.machine.path("pretend/installed/firefox").exists())
        self.assertEqual([call for call in self.calls if re.match(r"systemctl (start|enable --now) .*khione-auto-update.timer", call)], [])

    def test_khiones_programs_are_new_whatever_was_in_them(self):
        paths = {place(path) for path in self.now if ku.whose(path) == "ours"}
        self.assertEqual(differences(self.new, self.after, paths), {})

    def test_the_summary_names_what_was_kept_only_if_khione_has_something_newer(self):
        newer = sorted(place(path) for path in self.changed if self.now.get(path) not in (None, self.was[path]))
        self.assertEqual(sorted(kept["path"] for kept in self.status["kept"]), [f"/{path}" for path in newer])
        for kept in self.status["kept"]:
            self.assertEqual(self.after[kept["new"][1:]][2], self.new[kept["path"][1:]][2], kept)

    def test_the_summary_names_a_changed_program_and_where_the_change_is(self):
        self.assertEqual([each["path"] for each in self.status["replaced"]], [f"/{self.PROGRAM}"])
        self.assertTrue(self.machine.path(self.status["replaced"][0]["yours"]).read_bytes().endswith(MARK))

    def test_undoing_it_brings_back_what_was(self):
        machine = self.machine
        done, status = update(machine, "undo")
        self.assertEqual((status["state"], status["version"]), ("undone", self.version))
        self.assertEqual(ku.read_release(machine.path("etc/khione/release"))["VERSION"], self.version)
        before, after = steady(self.before), steady(machine.files())
        theirs = {place(path) for path in {*self.was, *self.now}}
        self.assertEqual(differences(before, after, theirs), {})
        self.assertEqual(differences(before, after, self.OWN), {})
        # And forward again, for the tests after this one.
        update(machine)
        now, again = steady(self.after), steady(machine.files())
        self.assertEqual(differences(now, again, {*now, *again}), {})


def every(checks, versions):
    for version in versions:
        for edition in pretend.EDITIONS:
            name = f"{checks.__name__}{edition.capitalize()}{version.replace('.', '')}"
            globals()[name] = type(name, (checks, unittest.TestCase), {"edition": edition, "version": version, "__module__": __name__})


every(Untouched, OLD)
every(Lived, OLD if EVERYTHING else OLD[:1])


@unittest.skipIf(CANT, f"this computer can't pretend: {CANT}")
class OneOffs(unittest.TestCase):
    """What the scripts in payload/one-off do."""

    def test_the_count_of_refused_connections_carries_on(self):
        machine = installed("server", OLD[0])
        self.addCleanup(machine.remove)
        old = {".netnoise_refused": '{"total": 13234}', ".netnoise_last_run": "1798000000", "aur-crowdsec.json": "{}", "aur.json": '{"updates": []}'}
        for name, text in old.items():
            machine.path("pretend/one").write_text(text)
            machine.run(["cp", "/pretend/one", f"/var/lib/hass/snapshots/{name}"])
        update(machine)
        self.assertEqual(machine.text("/var/lib/khione-netnoise/refused.json"), '{"total": 13234}')
        self.assertEqual(machine.text("/var/lib/khione-netnoise/last-run"), "1798000000")
        left = {path.rpartition("/")[2] for path in machine.files() if path.startswith("var/lib/hass/snapshots/")}
        self.assertEqual(left & {*old}, {"aur.json"})
        # Again, with a new count by now and an old one that came back.
        machine.run(["bash", "-c", "echo new >/var/lib/khione-netnoise/refused.json; echo old >/var/lib/hass/snapshots/.netnoise_refused"])
        machine.run(["bash", "/opt/khione/payload/one-off/0001-refused-connections-count.sh"])
        self.assertEqual(machine.text("/var/lib/khione-netnoise/refused.json"), "new\n")

    def test_the_second_check_for_archs_news_goes(self):
        hook = "etc/pacman.d/hooks/informant.hook"
        machine = installed("node", OLD[0])
        self.addCleanup(machine.remove)
        self.assertIn(hook, machine.files())
        machine.run(["bash", "/opt/khione/payload/one-off/0002-one-news-check.sh"])
        self.assertNotIn(hook, machine.files())
        machine.path("pretend/one").write_text("# mine\n")
        machine.run(["bash", "-c", f"cp /pretend/one /{hook}; bash /opt/khione/payload/one-off/0002-one-news-check.sh"])
        self.assertIn(hook, machine.files())

    def test_archs_own_servers_come_first_once(self):
        servers, script = "etc/pacman.d/mirrorlist", ["bash", "/opt/khione/payload/one-off/0004-download-servers.sh"]
        machine = installed("node", OLD[0])
        self.addCleanup(machine.remove)
        machine.path("pretend/one").write_text("Server = https://mirror.example.org/$repo/os/$arch\n")
        machine.run(["cp", "/pretend/one", f"/{servers}"])
        machine.run(script)
        self.assertIn("geo.mirror.pkgbuild.com", machine.text(f"/{servers}").split("mirror.example.org")[0])

    def test_dolphins_list_of_previews_goes_unless_its_somebodys(self):
        machine = installed("desktop", OLD[-1])
        self.addCleanup(machine.remove)
        script = (packed() / "payload/one-off/0005-dolphin-previews.sh").read_text()
        ours = re.search(r"\^(Plugins=.*)\$/d", script)[1]
        for line, stays in ((ours, False), (ours + ",textthumbnail", True)):
            machine.path("pretend/one").write_text(f"[General]\nVersion=202\n\n[PreviewSettings]\n{line}\n")
            settings = f"/home/{pretend.USER}/.config/dolphinrc"
            machine.run(["bash", "-c", f"install -Dm600 -o {pretend.USER} -g {pretend.USER} /pretend/one {settings}; ARCH_USER={pretend.USER} "
                                       f"USER_HOME=/home/{pretend.USER} bash /opt/khione/payload/one-off/0005-dolphin-previews.sh"])
            self.assertEqual("Plugins=" in machine.text(settings), stays)
            self.assertIn("Version=202", machine.text(settings))

    def test_the_themes_own_yamis_goes_unless_its_somebodys(self):
        machine = installed("node", OLD[-1])
        self.addCleanup(machine.remove)
        icons = f"home/{pretend.USER}/.local/share/icons/YAMIS"
        script = ["env", f"ARCH_USER={pretend.USER}", f"USER_HOME=/home/{pretend.USER}", "bash", "/opt/khione/payload/one-off/0006-yamis-from-its-maker.sh"]
        self.assertIn(f"{icons}/index.theme", machine.files())
        changed = machine.copy()
        self.addCleanup(changed.remove)
        changed.run(["touch", f"/{icons}/mine.svg"])
        self.assertIn("WARNING: you have YAMIS icons of your own", changed.run(script).stdout)
        self.assertIn(f"{icons}/mine.svg", changed.files())
        self.assertNotIn("WARNING", machine.run(script).stdout)
        self.assertNotIn(icons, machine.files())
        self.assertIn("usr/share/icons/YAMIS/index.theme", machine.files())

    def test_aide_goes_or_says_why_not(self):
        def aides():
            return {path for path in machine.files() if "aide" in path and "cache/" not in path and not path.startswith("var/log/")}
        script = ["bash", "/opt/khione/payload/one-off/0003-aide-only-on-the-server.sh"]
        machine = installed("node", OLD[0])
        self.addCleanup(machine.remove)
        self.assertIn("etc/systemd/system/timers.target.wants/aidecheck.timer", aides())
        machine.path("pretend/broken").write_text("pacman -Rs *\n")
        self.assertIn("WARNING: AIDE couldn't be removed", machine.run(script).stdout)
        machine.path("pretend/broken").unlink()
        machine.run(script)
        self.assertEqual(aides(), set())
        machine.run(script)


@unittest.skipIf(CANT, f"this computer can't pretend: {CANT}")
class CutOff(unittest.TestCase):
    """It stops halfway, because something breaks or the computer goes off. The next try finishes it, or
    it's undone, and nothing of anybody's is lost."""

    @classmethod
    def lived_in(cls, edition):
        """One with a few changes, not updated yet, and the same one after an update that went well."""
        before = installed(edition, OLD[0])
        cls.addClassCleanup(before.remove)
        before.run(["bash", "-c", f"""echo "# mine" >>/{HOME}/.config/kitty/kitty.conf
            echo "# mine" >>/etc/greetd/config.toml; echo "# mine" >>/usr/local/bin/khione-welcome
            rm /{HOME}/.config/autostart/khione-welcome.desktop
            systemctl mask auditd.service; ln -sf /dev/null /etc/systemd/system/khione-auto-update.timer"""])
        usual = before.copy()
        cls.addClassCleanup(usual.remove)
        update(usual)
        return before, usual

    def places(self, usual, how):
        """Which calls of a stand-in to stop at."""
        calls = [what for _, what in usual.calls()]
        if how == "break":
            # Not at a question: one that breaks looks just like "no". The next one that isn't, then.
            does = [number for number, what in enumerate(calls, 1) if not what.startswith(QUESTIONS)]
            return sorted({next(number for number in does if number >= at) for at in self.places(usual, "off")})
        first = next(number for number, what in enumerate(calls, 1) if what.startswith("pacman -Syu"))
        last = len(calls)
        if EVERY_STEP:
            return range(first, last + 1)
        # Spread out, one with a program half in place, those where the start menu is made, the one before
        # somebody's own settings are put back, and the last few: that's where it's written down that it's done.
        menu = [number + more for number, what in enumerate(calls, 1) if what.startswith("grub-mkconfig") for more in (1, 2, 3)]
        halfway = next(number for number, what in enumerate(calls, 1) if what.startswith("sudo sync"))
        installed_it = max(number for number, what in enumerate(calls, 1) if what.startswith("sudo "))
        return [*(first + (last - first) * part // 7 for part in range(1, 7)), *menu, halfway, halfway + 1, installed_it + 1,
                last - 3, last - 2, last - 1, last]

    def stopped_everywhere(self, edition, how):
        before, usual = self.lived_in(edition)
        before_it, after_it = before.files(), usual.files()
        want, was = steady(after_it), steady(before_it)
        # Different every time it's made: passwords, and the notes of when.
        paths = {place(path) for path, codes in listed(edition).at(NEW).items() if codes != ["*"]}
        old = {place(path) for version in (OLD[0], NEW) for path in listed(edition).at(version)}

        def stop(at):
            machine = before.copy()
            try:
                machine.path(f"pretend/{how}-at").write_text(str(at))
                machine.path("pretend/synced").touch()
                machine.run(["bash", "-c", " ".join(UPDATE) + "; true"], check=False)
                lost = machine.lose_power() if how == "off" else []
                calls = machine.calls()
                what = f"{edition}, {how} at {at}: {calls[at - 1][1] if len(calls) >= at else '?'}"
                machine.path(f"pretend/{how}-at").unlink()
                halfway = how_it_went(machine)["state"] != "done"
                have = machine.files()
                for path in WAY_OUT:
                    self.assertIn(have.get(path), (before_it.get(path), after_it[path]), f"{path} is needed to go on. {what}")
                self.assertEqual([path for path in lost if path.startswith("var/lib/khione/before/files/")], [], what)
                self.assertNotIn("boot/grub/grub.cfg", lost, f"the computer wouldn't start. {what}")
                if halfway and how == "break":
                    # It may be a while before somebody tries again.
                    self.assertEqual(differences(before_it, have, SOMEBODYS), {}, what)
                if halfway and at % 2:
                    done = machine.run([*UPDATE, "undo"], check=False)
                    if "no update to undo" not in done.stderr:
                        self.assertEqual(done.returncode, 0, f"{what}\n{done.stdout[-3000:]}{done.stderr[-3000:]}")
                        have = steady(machine.files())
                        self.assertEqual(differences(was, have, old | {path for path in have if path.endswith(".khione-new")}), {}, f"undone after: {what}")
                    return "undone"
                if halfway:
                    done, status = update(machine, check=False)
                    self.assertEqual(done.returncode, 0, f"{what}\n{done.stdout[-3000:]}{done.stderr[-3000:]}")
                    self.assertEqual([each["path"] for each in status["replaced"]], ["/usr/local/bin/khione-welcome"], what)
                have = steady(machine.files())
                self.assertEqual(differences(want, have, paths | {*have} - {*want}), {}, what)
                self.assertEqual([path for path in have if path.endswith(".khione-new")], [], what)
                return "finished" if halfway else "went on"
            finally:
                machine.remove()

        with ThreadPoolExecutor(4) as several:
            ends = list(several.map(stop, self.places(usual, how)))
        self.assertIn("finished", ends)
        self.assertIn("undone", ends)

    def test_an_undo_that_stops_carries_on(self):
        before, usual = self.lived_in("server")
        usual.path("pretend/calls").write_text("")
        whole = usual.copy()
        self.addCleanup(whole.remove)
        update(whole, "undo")
        was = steady(before.files())
        paths = {place(path) for version in (OLD[0], NEW) for path in listed("server").at(version)}
        self.assertEqual(differences(was, steady(whole.files()), paths), {})

        def stop(at):
            machine = usual.copy()
            try:
                machine.path("pretend/off-at").write_text(str(at))
                machine.path("pretend/synced").touch()
                machine.run(["bash", "-c", " ".join([*UPDATE, "undo"]) + "; true"], check=False)
                what = f"off at {at}: {machine.calls()[at - 1][1]}"
                machine.lose_power()
                machine.path("pretend/off-at").unlink()
                status = how_it_went(machine)
                if status["state"] != "undone":
                    if status.get("undoing"):
                        refused = machine.run(["python3", "-I", "/usr/local/bin/khione-update", "apply"], check=False)
                        self.assertIn("Finish that first", refused.stderr, what)
                    done = machine.run(["python3", "-I", "/usr/local/bin/khione-update", "undo"], check=False)
                    self.assertEqual(done.returncode, 0, f"{what}\n{done.stdout[-3000:]}{done.stderr[-3000:]}")
                    self.assertFalse(machine.path("var/lib/khione/before").exists(), what)
                status = how_it_went(machine)
                self.assertEqual((status["state"], status["notes"]), ("undone", []), what)
                self.assertEqual(ku.read_release(machine.path("etc/khione/release"))["VERSION"], OLD[0])
                left = differences(was, steady(machine.files()), paths)
                self.assertEqual({path for path in left if not path.startswith(("usr/local/bin/khione-update", "usr/local/lib/khione/"))}, set(), what)
            finally:
                machine.remove()

        last = len(whole.calls())
        with ThreadPoolExecutor(4) as several:
            list(several.map(stop, range(1, last + 1) if EVERY_STEP else (1, 4, last // 2, last - 2, last - 1, last)))

    def test_something_breaks(self):
        for edition in pretend.EDITIONS if EVERYTHING else ("server",):
            with self.subTest(edition):
                self.stopped_everywhere(edition, "break")

    def test_the_computer_goes_off(self):
        for edition in pretend.EDITIONS if EVERYTHING else ("server",):
            with self.subTest(edition):
                self.stopped_everywhere(edition, "off")


@unittest.skipIf(CANT, f"this computer can't pretend: {CANT}")
class NewPackages(unittest.TestCase):
    """Arch's own packages go first, and the rest is done by a second start of the program, with whatever
    Python there is by then."""

    def setUp(self):
        self.machine = installed("node", OLD[-1])
        self.addCleanup(self.machine.remove)
        self.machine.path("pretend/new-packages").write_text("mesa 99.0-1\nnano 99.0-1\n")

    def finished(self, status):
        self.assertEqual(status["state"], "done")
        self.assertIn("parts of the system that are always running are new", status["restart"])
        self.assertFalse(self.machine.path("var/lib/khione/packages-before.json").exists())

    def test_its_one_update_with_one_log(self):
        _, status = update(self.machine)
        self.finished(status)
        logs = [*self.machine.path("var/log/khione").glob("update-*")]
        self.assertEqual([f"/var/log/khione/{log.name}" for log in logs], [status["log"]])
        said = re.findall(r"^==== (.*) ====$", logs[0].read_text(), re.M)
        self.assertEqual(said, status["steps"])

    def test_a_restart_is_still_asked_for_when_they_came_with_a_try_that_stopped(self):
        self.machine.path("pretend/broken").write_text("systemctl daemon-reload\n")
        done, status = update(self.machine, check=False)
        self.assertEqual((done.returncode, status["state"]), (1, "failed"))
        self.machine.path("pretend/broken").unlink()
        self.finished(update(self.machine)[1])

    def test_other_packages_need_no_restart_but_a_new_kernel_does(self):
        self.machine.path("pretend/new-packages").write_text("nano 99.0-1\n")
        _, status = update(self.machine)
        self.assertNotRegex(" ".join(status["restart"]), "always running|kernel")
        self.machine.path(f"usr/lib/modules/{os.uname().release}/vmlinuz").unlink()
        _, status = update(self.machine, "--again")
        self.assertIn("there's a new kernel", status["restart"])


@unittest.skipIf(CANT, f"this computer can't pretend: {CANT}")
class NotNow(unittest.TestCase):
    """Nothing is touched when it can't go ahead."""

    def setUp(self):
        self.machine = installed("node", OLD[-1])
        self.addCleanup(self.machine.remove)
        self.before = steady(self.machine.files())

    def refused(self, state, said, *more):
        done, status = update(self.machine, *more, check=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(status["state"], state)
        self.assertRegex(json.dumps(status), said)
        after = steady(self.machine.files())
        self.assertEqual(differences(self.before, after, {*self.before, *after}), {})
        self.assertEqual([what for _, what in self.machine.calls() if what.startswith("systemctl restart")], [])

    def test_arch_has_news_to_read_first(self):
        self.machine.path("pretend/news").write_text("Manual intervention needed for grub\n")
        self.refused("news", "Manual intervention needed for grub")
        self.assertEqual([what for _, what in self.machine.calls() if what.startswith("pacman -Syu")], [])
        _, status = update(self.machine, "--news-read")
        self.assertEqual(status["state"], "done")

    def test_archs_own_update_fails(self):
        self.machine.path("pretend/broken").write_text("pacman -Syu*\n")
        self.refused("failed", "Arch's own packages")

    def test_theres_no_room(self):
        self.refused("failed", "GB free", "--room=99999999")

    def test_another_update_is_going(self):
        script = ("import fcntl, subprocess, sys; f = open('/run/khione-update.lock', 'w'); fcntl.flock(f, fcntl.LOCK_EX); "
                  "sys.exit(subprocess.run(sys.argv[1:]).returncode)")
        self.machine.path("var/lib/khione").mkdir(exist_ok=True)
        done = self.machine.run(["python3", "-c", script, *UPDATE], check=False)
        self.assertEqual(done.returncode, 1)
        self.assertIn("already", done.stderr)

    def test_its_not_known_what_this_computer_has(self):
        self.machine.path("etc/khione/release").unlink()
        done = self.machine.run(UPDATE, check=False)
        self.assertEqual(done.returncode, 1)
        self.assertIn("/etc/khione/release", done.stderr)

    def test_its_newer_than_the_update(self):
        ku.write_release("99.0.0", "node", USER, self.machine.path("etc/khione/release"))
        self.refused("failed", "99.0.0")

    def test_who_it_was_set_up_for_is_gone(self):
        """Or the home folder isn't there right now, and everything in it would be taken for taken away."""
        home = self.machine.path(HOME)
        home.rename(home.with_name("elsewhere"))
        done, status = update(self.machine, check=False)
        self.assertEqual((done.returncode, status["state"]), (1, "failed"))
        self.assertIn(f"/{HOME} isn't there", status["why"])
        self.assertFalse(home.exists())
        ku.write_release(OLD[-1], "node", "somebody", self.machine.path("etc/khione/release"))
        done, status = update(self.machine, check=False)
        self.assertEqual((done.returncode, status["state"]), (1, "failed"))
        self.assertIn("somebody has no account", status["why"])
        self.assertNotIn("Traceback", done.stderr)

    def test_only_root_can(self):
        done = self.machine.run(["setpriv", "--reuid", USER, "--regid", USER, "--clear-groups", *UPDATE], check=False)
        self.assertEqual(done.returncode, 1)
        self.assertIn("sudo", done.stderr)


if __name__ == "__main__":
    unittest.main()

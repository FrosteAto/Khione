"""Installs every edition from start to finish on a pretend computer (pretend_machine.py), and looks
at what that leaves behind. Then installs it again, as an update of a computer that's in use.

    python3 -I tools/tests/test_whole_install.py -v
"""
import configparser
import contextlib
import fnmatch
import os
import re
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pretend_machine as pretend

REPO = pretend.REPO
CANT = pretend.missing()
HOME = f"home/{pretend.USER}"
# Said by programs that went wrong without stopping the install.
TROUBLE = re.compile(r"command not found|No such file|not found:|syntax error|unbound variable|[Pp]ermission denied|Traceback"
                     r"|cannot |can't |couldn't|ERROR|[Ww]arning|WARNING|[Mm]issing|[Ii]nvalid|has no stand-in|don't know", re.M)
# Paths that files name and that only exist once something is set up or running.
LATER = {"/etc/khione/local-news", "/etc/systemd/system/arr.service.d/khione-media.conf",
         "/etc/systemd/system/multi-user.target.wants/arr.service"}


def lists(edition):
    """An edition's own lists, from its mode.sh."""
    names = ("OFFICIAL_PACKAGES", "AUR_PACKAGES", "FLATPAK_PACKAGES", "SERVICES_ENABLE", "SERVICES_MASK")
    script = 'source "$1"; ' + " ".join(f'printf "%s " "${{{name}[@]-}}"; echo;' for name in names)
    out = subprocess.run(["bash", "-c", script, "_", REPO / "payload/editions" / edition / "mode.sh"],
                         capture_output=True, text=True, check=True).stdout
    return {name: line.split() for name, line in zip(names, out.splitlines())}


@unittest.skipIf(CANT, f"this computer can't pretend: {CANT}")
class Installed:
    """The checks every edition gets. machine, output and files are its first install; again and later its second."""

    @classmethod
    def setUpClass(cls):
        cls.machine = pretend.Machine(cls.edition)
        cls.addClassCleanup(cls.machine.remove)
        done = cls.machine.install()
        cls.output = done.stdout + done.stderr
        cls.calls = cls.machine.calls()
        cls.files = cls.machine.files()
        cls.lists = lists(cls.edition)

    def texts(self, *folders):
        """Installed files that are text, with what's in them."""
        for path, (mode, _, _) in self.files.items():
            if mode[0] == "f" and path.startswith(folders) and "icons/" not in path:
                try:
                    data = self.machine.path(path).read_bytes()
                except PermissionError:
                    continue
                if b"\0" not in data[:4096]:
                    yield path, data.decode(errors="replace")

    def entries(self):
        """The menu and start-up entries Khione made."""
        for path, text in self.texts("usr/share/applications/", "etc/xdg/autostart/", f"{HOME}/.config/autostart/",
                                     f"{HOME}/.local/share/applications/"):
            if path.endswith(".desktop") and "Hidden=true" not in text and path not in pretend.PACKAGES["kitty"]:
                yield path, text

    def test_it_finishes_without_trouble(self):
        self.assertIn("Installation complete.", self.output)
        self.assertIn("Restart the computer to start Khione.", self.output)
        expected = ("authorized_keys is empty",) if self.edition in ("server", "desktop") else ()
        trouble = [line for line in self.output.splitlines() if TROUBLE.search(line) and not any(e in line for e in expected)]
        self.assertEqual(trouble, [])

    def test_everything_on_the_lists_is_installed(self):
        there = {path.name for path in self.machine.path("pretend/installed").iterdir()}
        self.assertEqual(set(self.lists["OFFICIAL_PACKAGES"] + self.lists["AUR_PACKAGES"]) - there, set())
        asked = " ".join(what for _, what in self.calls if what.startswith("flatpak install"))
        for app in self.lists["FLATPAK_PACKAGES"]:
            self.assertIn(app, asked)

    def test_services_are_on_or_off_as_listed(self):
        links = {path: target for path, (mode, _, target) in self.files.items()
                 if mode[0] == "l" and path.startswith("etc/systemd/system/")}
        for unit in self.lists["SERVICES_ENABLE"]:
            self.assertTrue([path for path in links if path.endswith((f".wants/{unit}", f".requires/{unit}"))], unit)
        for unit in self.lists["SERVICES_MASK"]:
            self.assertEqual(links.get(f"etc/systemd/system/{unit}"), "/dev/null", unit)

    def test_systemd_accepts_every_unit_and_finds_its_program(self):
        for folder, scope in (("etc/systemd/system/", "--system"), (f"{HOME}/.config/systemd/user/", "--user")):
            units = [f"/{path}" for path, (mode, _, _) in self.files.items() if mode[0] == "f" and path.startswith(folder)
                     and path.count("/") == folder.count("/") and path.endswith((".service", ".timer", ".path", ".socket"))]
            if units:
                done = self.machine.run(["env", f"HOME=/{HOME}", "XDG_RUNTIME_DIR=/run", "/host/bin/systemd-analyze", scope,
                                         "verify", "--man=no", "--recursive-errors=no", *units], check=False)
                self.assertEqual(done.stderr.strip(), "")

    def test_menu_entries_are_valid_and_start_something(self):
        found = dict(self.entries())
        self.assertGreater(len(found), 2)
        done = self.machine.run(["/host/bin/desktop-file-validate", *(f"/{path}" for path in found)], check=False)
        self.assertNotIn("error", done.stdout)
        for path, text in found.items():
            entry = configparser.RawConfigParser(strict=False)
            entry.optionxform = str
            entry.read_string(text)
            entry = entry["Desktop Entry"]
            program = entry["Exec"].split()[0]
            place = program.lstrip("/") if program.startswith("/") else f"usr/bin/{program}"
            if program.startswith("/"):
                self.assertIn(place, self.files, path)
                self.assertTrue(int(self.files[place][0][1:], 8) & 0o111, f"{path}: {program} can't be run")
            if entry.get("Icon", "").startswith("/"):
                self.assertIn(entry["Icon"].lstrip("/"), self.files, path)

    def test_every_program_can_run_and_is_whole(self):
        for path, text in self.texts("usr/local/bin/", f"{HOME}/.local/bin/", f"{HOME}/.local/lib/"):
            first = text.partition("\n")[0]
            if not first.startswith("#!"):
                continue
            with self.subTest(program=path):
                self.assertTrue(int(self.files[path][0][1:], 8) & 0o111, "can't be run")
                self.assertIn(first.split()[0][2:], ("/bin/bash", "/usr/bin/bash", "/bin/sh", "/usr/bin/env", "/usr/bin/python3"))
                if "python" in first:
                    compile(text, path, "exec")
                else:
                    checked = subprocess.run(["bash", "-n"], input=text, capture_output=True, text=True)
                    self.assertEqual(checked.stderr, "")

    def test_files_only_name_files_that_exist(self):
        dead = {}
        for path, text in self.texts("etc/", "usr/local/", "usr/share/applications/", "usr/share/khione-home/",
                                     "usr/share/polkit-1/", f"{HOME}/.config/autostart/", f"{HOME}/.config/systemd/",
                                     f"{HOME}/.local/bin/"):
            for named in re.findall(r"/(?:usr/local|etc/systemd/system|etc/khione[\w-]*|etc/arr|etc/immich)/[\w@./-]*\w(?:-?\*)?", text):
                if not fnmatch.filter(self.files, named.lstrip("/")) and named not in LATER:
                    dead.setdefault(named, []).append(path)
        self.assertEqual(dead, {})

    def test_nothing_is_left_to_fill_in(self):
        for path, text in self.texts("etc/", "usr/share/", "usr/local/bin/", HOME):
            if path == "usr/local/bin/khione-jellyfin-theme":  # fills in its own style sheet as it runs
                continue
            self.assertIsNone(re.search(r"@@?[A-Z_]{3,}@@?|/opt/khione|KHIONE_PANELS", text), path)

    def test_the_home_folder_is_the_users_and_nothing_else_is(self):
        theirs = {path for path, (_, owner, _) in self.files.items() if owner == pretend.USER}
        self.assertEqual({path for path in self.files if path.startswith(f"{HOME}/")} - theirs, set())
        outside = {path for path in theirs if not path.startswith((HOME, "var/lib/arr/"))}
        self.assertEqual(outside, set())

    def test_nothing_shows_up_in_the_home_folder(self):
        self.assertEqual([path for path in self.files if re.fullmatch(rf"{HOME}/[^./][^/]*", path)], [])

    def test_no_file_can_be_changed_by_just_anyone(self):
        loose = {path: mode for path, (mode, _, _) in self.files.items()
                 if mode[0] in "fd" and int(mode[1:], 8) & 0o022 and path not in ("tmp", "var/tmp")}
        self.assertEqual(loose, {})

    def test_the_installers_own_leftovers_are_gone(self):
        self.assertEqual([path for path in self.files if path.startswith(
            ("etc/sudoers.d/", "tmp/", "var/tmp/", "var/cache/pacman/pkg/", f"home/{pretend.USER}/.cache/yay/"))], [])
        self.assertFalse(self.machine.path("pretend/installed/only-to-build").exists())

    def test_signing_in_checks_the_password_and_the_account(self):
        # What a sign-in file leaves out goes to pam.d/other, which refuses everyone.
        for name in ("login", "greetd"):
            rules = [line.split() for line in self.machine.path(f"etc/pam.d/{name}").read_text().splitlines()
                     if line and not line.startswith("#")]
            for kind in ("auth", "account", "session"):
                self.assertIn([kind, "include", "system-local-login"], rules, name)

    def test_the_firewall_comes_on_and_lets_in_only_whats_listed(self):
        self.assertIn("ENABLED=yes", self.machine.path("etc/ufw/ufw.conf").read_text())
        rules = [what.removeprefix("ufw ") for _, what in self.calls if what.startswith("ufw ")]
        self.assertIn("default deny incoming", rules)
        self.assertEqual([rule for rule in rules if not rule.startswith(("allow from ", "default "))],
                         ["limit 22/tcp", "allow 1900/udp", "allow 5353/udp", "allow 51820/udp"] if self.edition == "server" else [])

    def test_the_server_can_be_found_by_name(self):
        hosts = re.search("(?m)^hosts:.*", self.machine.path("etc/nsswitch.conf").read_text())[0]
        self.assertEqual(hosts, "hosts: mymachines mdns4_minimal [NOTFOUND=return] resolve [!UNAVAIL=return] "
                                "files myhostname dns")

    def test_graphics_and_multilib(self):
        conf = self.machine.path("etc/pacman.conf").read_text()
        self.assertIn("\n[multilib]\nInclude = /etc/pacman.d/mirrorlist\n", conf)


def settled(files):
    """Without what's different every time."""
    changing = ("var/log/khione", "var/lib/aide", "var/cache/pacman/pkg/", f"{HOME}/.cache/yay/", "etc/.git")
    return {path: what for path, what in files.items() if not path.startswith(changing)
            and not re.match(r"etc/(passwd|shadow|group|gshadow)-$|etc/ld\.so", path)}


@unittest.skipIf(CANT, f"this computer can't pretend: {CANT}")
class Again:
    """Installing over an install that's in use: an update, which has to keep what's there."""

    @classmethod
    def setUpClass(cls):
        cls.machine = pretend.Machine(cls.edition)
        cls.addClassCleanup(cls.machine.remove)
        cls.machine.install()
        cls.before = cls.machine.files()
        cls.machine.started()
        cls.machine.path("pretend/calls").write_text("")
        done = cls.machine.install()
        cls.output = done.stdout + done.stderr
        cls.after = cls.machine.files()

    def test_it_restarts_the_computer(self):
        self.assertTrue(self.machine.path("pretend/calls").read_text().endswith("\treboot \n"))

    def test_it_changes_nothing(self):
        before, after = settled(self.before), settled(self.after)
        self.assertEqual({path: (before.get(path), after.get(path)) for path in {*before, *after}
                          if before.get(path) != after.get(path)}, {})


def editions(checks):
    """A test class per edition, so that each shows up under its own name."""
    for edition in pretend.EDITIONS:
        name = f"{checks.__name__}{edition.capitalize()}"
        globals()[name] = type(name, (checks, unittest.TestCase), {"edition": edition, "__module__": __name__})


editions(Installed)
editions(Again)


def said(done):
    """What an install said, without the times and made-up names in it."""
    return {re.sub(r"^\[[\d: -]+\] |install-[\d_-]+\.log|/tmp/tmp\.\w+", "", line) for line in (done.stdout + done.stderr).splitlines()}


@unittest.skipIf(CANT, f"this computer can't pretend: {CANT}")
class StepsThatFail(unittest.TestCase):
    """Every program the installer uses fails once in a while. It then either stops and says so, or
    carries on and says what's missing. One step of each kind is broken in turn; with KHIONE_TESTS=all
    in the environment it's every step there is, which takes some minutes."""

    # Only looks, or tidies up, or a thing that isn't missed.
    HARMLESS = ("kwriteconfig6 ", "kreadconfig6 ", "kbuildsycoca6 ", "auditctl -D", "auditctl -w ", "augenrules ", "etckeeper commit ", "systemctl reload ",
                "pacman -Qq jack2", "pacman -Qq linux-lts", "pacman -Si ", "update-desktop-database ", "cscli console disable ")

    @classmethod
    def setUpClass(cls):
        cls.everything = os.environ.get("KHIONE_TESTS") == "all"
        cls.usual, cls.steps, seen = {}, [], set()
        for edition in ("server", "desktop", "node", "ulw"):  # the one with most in it first
            for _ in range(2):  # what differs between two normal ones doesn't count
                with cls.machine(edition) as machine:
                    machine.path("pretend/calls").write_text("")
                    cls.usual[edition] = cls.usual.get(edition, set()) | said(machine.install())
                    calls = [what for _, what in machine.calls()]
            for call in calls:
                if call.split()[0] in ("sudo", "sleep", "reboot", "systemd-detect-virt"):
                    continue
                pattern = re.sub(r"[\[\]\\?]", "?", re.sub(r"/tmp/tmp\.\w+", "*", call))
                kind = pattern if cls.everything else " ".join(call.split()[:2])
                if kind not in seen:
                    seen.add(kind)
                    cls.steps.append((edition, pattern))

    @classmethod
    @contextlib.contextmanager
    def machine(cls, edition, broken=None):
        machine = pretend.Machine(edition)
        try:
            if broken:
                machine.path("pretend/broken").write_text(broken + "\n")
            yield machine
        finally:
            machine.remove()

    def break_one(self, step):
        edition, pattern = step
        with self.machine(edition, pattern) as machine:
            done = machine.install(check=False)
            return (step, done, [path.name for path in machine.path("etc/sudoers.d").iterdir()],
                    any(what.startswith("reboot") for _, what in machine.calls()))

    def test_none_goes_unnoticed(self):
        self.assertGreater(len(self.steps), 40)
        with ThreadPoolExecutor(os.cpu_count()) as several:
            for (edition, pattern), done, rules, restarted in several.map(self.break_one, self.steps):
                with self.subTest(edition=edition, broken=pattern):
                    output = done.stdout + done.stderr
                    self.assertEqual([rule for rule in rules if "installer" in rule], [])
                    if done.returncode:
                        self.assertIn("Installer failed (exit ", output)
                        self.assertIn(": it broke", output)
                        self.assertNotIn("Installation complete.", output)
                        self.assertFalse(restarted, "it restarted all the same")
                    elif not pattern.startswith(self.HARMLESS):
                        new = [line for line in said(done) - self.usual[edition] if not line.endswith(": it broke")]
                        self.assertTrue(new, "it carried on without a word")

    def test_it_can_be_run_again_after_stopping_anywhere(self):
        """And ends up the same as if nothing had happened."""
        for edition, broken in (("server", "pacman -U *"), ("server", "systemctl enable docker.service"), ("server", "cscli bouncers *"),
                                ("desktop", "git clone *kara*"), ("node", "pipx *"), ("ulw", "gcc *"), ("server", "aide --init")):
            with self.subTest(edition=edition, broken=broken), self.machine(edition) as usual, self.machine(edition, broken) as machine:
                usual.install()
                self.assertNotEqual(machine.install(check=False).returncode, 0)
                machine.path("pretend/broken").unlink()
                machine.install()
                want, have = settled(usual.files()), settled(machine.files())
                self.assertEqual({path: (want.get(path), have.get(path)) for path in {*want, *have}
                                  if want.get(path, ())[:2] != have.get(path, ())[:2] or want[path][2] != have[path][2] and not self.secret(path)}, {})

    @staticmethod
    def secret(path):
        """Made anew by each install."""
        return path in ("etc/wireguard/wg0.conf", "etc/immich/.env", "etc/arr/.env", "etc/arr/gluetun-auth.toml", "etc/shadow")


@unittest.skipIf(CANT, f"this computer can't pretend: {CANT}")
class LedElsewhere(unittest.TestCase):
    """Some folders belong to a program that's on the network. One that was broken into could leave a link
    there, and an install or update, which is root, mustn't be led anywhere else by it."""
    HOME_ASSISTANT = "configure_home_assistant_dashboard /opt/khione/payload/editions/server/ha-dashboard"
    STEPS = {
        "/var/lib/hass/configuration.yaml": HOME_ASSISTANT, "/var/lib/hass/snapshots": HOME_ASSISTANT,
        "/var/lib/hass/themes": HOME_ASSISTANT, "/var/lib/hass/www": HOME_ASSISTANT,
        "/var/lib/hass/snapshots/khione_actions.json": HOME_ASSISTANT,
        "/var/lib/jellyfin/plugins": f"configure_jellyfin {pretend.USER}",
        "/var/lib/arr/qbittorrent/qBittorrent": f"configure_arr /opt/khione/payload/editions/server/arr {pretend.USER}",
    }

    @classmethod
    def setUpClass(cls):
        cls.machine = pretend.Machine("server")
        cls.addClassCleanup(cls.machine.remove)
        cls.machine.install()

    def outside(self, link, target, *command):
        """What's in a folder of root's, and who can open it, after a command while there's a link to it."""
        script = """set -euo pipefail
                    link="$1" target="$2"; shift 2
                    mkdir -m700 /outside
                    mv "$link" /mine; ln -s "$target" "$link"
                    "$@" >&2
                    stat -c '%a %U' /outside; ls -A /outside
                    rm -rf "$link" /outside; mv /mine "$link" """
        return self.machine.run(["bash", "-c", script, "_", link, target, *command]).stdout.splitlines()

    def test_no_step_is(self):
        for link, step in self.STEPS.items():
            with self.subTest(link):
                target = "/outside/new" if "." in link else "/outside"
                script = f"set -Eeuo pipefail; source /opt/khione/payload/common/lib/common.sh; {step}"
                self.assertEqual(self.outside(link, target, "bash", "-c", script), ["700 root"])

    def test_nor_is_putting_files_back(self):
        script = f"""import sys; sys.path.insert(0, "/opt/khione/payload"); import update
files, path = update.Files("{pretend.USER}"), "var/lib/hass/themes/khione.yaml"
found = files.read("etc/hostname")
open("/outside/khione.yaml", "w").close()
assert files.read(path) is None
files.write(path, found); files.tidy(path); files.remove(path)
assert open("/outside/khione.yaml").read() == ""
"""
        self.assertEqual(self.outside("/var/lib/hass/themes", "/outside", "python3", "-I", "-c", script), ["700 root", "khione.yaml"])


@unittest.skipIf(CANT, f"this computer can't pretend: {CANT}")
class WrongStart(unittest.TestCase):
    """Told to do something it can't: it says so and leaves the computer alone."""

    def test_nothing_is_touched(self):
        machine = pretend.Machine("node")
        self.addCleanup(machine.remove)
        before = settled(machine.files())
        for given, answer in {"MODE=dektop": "Unknown MODE 'dektop'", "MODE=../node": "Invalid MODE '../node'", "MODE=no\nde": "Invalid MODE",
                              "ARCH_USER=nobody-here": "nobody-here", "ARCH_USER=root": "ordinary user"}.items():
            with self.subTest(given):
                machine.path("pretend/calls").write_text("")
                done = machine.run(["env", "MODE=node", given, "bash", "/opt/khione/install.sh"], check=False)
                self.assertNotEqual(done.returncode, 0)
                self.assertIn(answer, done.stdout + done.stderr)
                self.assertEqual([what for _, what in machine.calls() if not what.startswith("sudo rm -f /etc/sudoers.d/")], [])
                self.assertEqual(settled(machine.files()), before)


if __name__ == "__main__":
    unittest.main()

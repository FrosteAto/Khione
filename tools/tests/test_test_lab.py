"""The parts of the test lab that work without a virtual machine."""
import itertools
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
import zlib
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
SCRATCH = tempfile.TemporaryDirectory()
os.environ["KHIONE_TEST_LAB"] = SCRATCH.name  # never the real machines
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(REPO / "tools"))
from testlab import DATA, EDITIONS, PASSWORD, Failed, checks, commands, disks, installs, jobs, machine, pages, updates, window
from testlab.checks import common, desktop, features, server
from testlab.checks import updates as update_checks

checks.load()


def tearDownModule():
    SCRATCH.cleanup()


class ToolsInTheHub(unittest.TestCase):
    """The lab's look at what each button in Khione Hub opens, on a desktop that's made up."""

    def look(self, **opened):
        """opened: the windows each tool opens. Welcome is open already, as after the first sign-in."""
        shown = ["Welcome"]
        m = mock.Mock(tools=list(opened), text=lambda _: "")
        with mock.patch.object(desktop, "windows", lambda _: list(shown)), \
                mock.patch.object(desktop, "start", lambda _, command: shown.extend(opened[command.split()[-1]])), \
                mock.patch.object(desktop, "close", lambda *_: shown.__delitem__(slice(1, None))), \
                mock.patch.object(desktop.time, "sleep"):
            return desktop.hub_tools(m)

    def test_one_window_each(self):
        self.assertEqual(self.look(plugins=["Plugins"], welcome=["Welcome"]), "2 tools")

    def test_a_window_too_many(self):
        with self.assertRaisesRegex(checks.Wrong, "studio: 2 windows came up: Plugins, Choose a file"):
            self.look(studio=["Plugins", "Choose a file"])

    def test_another_tools_window(self):
        with self.assertRaisesRegex(checks.Wrong, "studio: It opens the same window as plugins: Plugins"):
            self.look(plugins=["Plugins"], studio=["Plugins"])


class FilesOpen(unittest.TestCase):
    """The lab's look at what a double click on a file opens, on an ULW that's made up."""

    def look(self, *titles):
        """titles: what the picture's window is called, one second after the other. The last one stays."""
        titles, shown = list(titles), []

        def start(_, command):
            shown[:] = ["page.txt - Geany"] if command.endswith(".txt") else titles

        def windows(_):
            return [shown.pop(0) if len(shown) > 1 else shown[0]] if shown else []
        clock = itertools.count(step=5)
        m = mock.Mock(edition="ulw", text=lambda _: "", as_user=lambda _: (0, ""))
        with mock.patch.object(desktop, "windows", windows), mock.patch.object(desktop, "start", start), \
                mock.patch.object(desktop, "close", lambda *_: shown.clear()), \
                mock.patch.object(desktop, "time", mock.Mock(monotonic=lambda: next(clock))):
            return features.files(m)

    def test_the_name_may_come_a_moment_later(self):
        self.assertEqual(self.look("Image Viewer", "page.png - Image Viewer [1/1]"), "2 kinds")

    def test_an_app_that_couldnt_open_it(self):
        with self.assertRaisesRegex(checks.Wrong, "^png: Image Viewer$"):
            self.look("Image Viewer")

    def test_the_wrong_app(self):
        with self.assertRaisesRegex(checks.Wrong, "^png: page.png - Firefox$"):
            self.look("page.png - Firefox")


class AgentTalks(unittest.TestCase):
    """The real agent script, with a local connection in place of the virtual serial port."""

    def setUp(self):
        listening = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listening.close)
        port = f"/dev/tcp/127.0.0.1/{listening.getsockname()[1]}"
        inside = subprocess.Popen(["bash", "-c", machine.AGENT, "agent", port])
        connection, _ = listening.accept()
        self.agent = machine.Agent(connection)
        self.addCleanup(inside.wait, 10)
        self.addCleanup(connection.close)

    def test_output_and_exit_code(self):
        self.assertEqual(self.agent.run("echo one; echo two >&2; exit 3"), (3, b"one\ntwo\n"))

    def test_awkward_text_and_large_output(self):
        self.assertEqual(self.agent.run("printf '%s' \"\\$HOME 100% 'ミク'\""), (0, "$HOME 100% 'ミク'".encode()))
        code, output = self.agent.run("head -c 3000000 /dev/zero")
        self.assertEqual((code, len(output)), (0, 3000000))

    def test_a_command_cannot_eat_the_next_one(self):
        self.agent.run("cat; cat <&3")
        self.assertEqual(self.agent.run("echo still here"), (0, b"still here\n"))

    def test_a_command_that_hangs_is_stopped_and_the_next_one_works(self):
        with self.assertRaises(TimeoutError):
            self.agent.run("sleep 60; echo late", timeout=0.2)
        self.assertEqual(self.agent.run("echo next"), (0, b"next\n"))


class Screen(unittest.TestCase):
    def test_a_frame_in_pieces_and_after_a_change_of_size(self):
        """What QEMU's screen sends: a greeting, the size, then rectangles."""
        ours, theirs = socket.socketpair()
        self.addCleanup(ours.close)

        def screen():
            stream = theirs.makefile("rb")
            theirs.sendall(b"RFB 003.008\n")
            stream.read(12)
            theirs.sendall(b"\x01\x01")
            stream.read(1)
            theirs.sendall(b"\0\0\0\0")
            stream.read(1)
            theirs.sendall(struct.pack(">HH16xI", 9, 9, 4) + b"test")
            stream.read(20 + 12 + 10)
            theirs.sendall(struct.pack(">BxHHHHHi", 0, 1, 0, 0, 2, 2, -223))  # it's 2 by 2 really
            stream.read(10)
            theirs.sendall(b"\x02")  # a bell
            theirs.sendall(struct.pack(">BxH", 0, 1) + struct.pack(">HHHHi", 0, 0, 2, 1, 0) + b"abcdefgh")
            theirs.sendall(struct.pack(">BxH", 0, 1) + struct.pack(">HHHHi", 0, 1, 2, 1, 0) + b"ijklmnop")
            theirs.close()

        sender = threading.Thread(target=screen)
        sender.start()
        self.assertEqual(machine.one_frame(ours), (2, 2, b"abcdefghijklmnop"))
        sender.join()

    def test_png_has_the_colours_the_right_way_round(self):
        picture = machine.png(2, 1, bytes([1, 2, 3, 0, 4, 5, 6, 0]))  # blue, green, red, nothing
        self.assertTrue(picture.startswith(b"\x89PNG\r\n\x1a\n"))
        length = struct.unpack(">I", picture[33:37])[0]
        self.assertEqual(zlib.decompress(picture[41:41 + length]), b"\0" + bytes([3, 2, 1, 6, 5, 4]))


class Machines(unittest.TestCase):
    def test_nothing_from_outside_can_reach_one(self):
        words = " ".join(map(str, machine.Machine("server").command()))
        self.assertIn("-nic user,", words)
        self.assertNotIn("hostfwd", words)
        for way in ("-spice unix=on", "-vnc unix:", "-qmp unix:"):
            self.assertIn(way, words)

    def test_the_disk_starts_first_unless_a_reinstall_is_tried(self):
        def order(**how):
            words = " ".join(map(str, machine.Machine("node").command("it.iso", **how)))
            return [int(part.partition("bootindex=")[2].split(",")[0].split()[0]) for part in words.split("-device ") if "bootindex=" in part]
        self.assertNotEqual(order(), order(iso_first=True))

    def test_each_copy_has_its_own_disk(self):
        images = {machine.Machine("node", copy).disk.name for copy in ("base", "play", "test", "installer", "disks")}
        self.assertEqual(len(images), 5)


class Answers(unittest.TestCase):
    def setUp(self):
        self.shipped = json.loads((REPO / "iso-common/airootfs/root/arch-install-config.json").read_text())
        self.config = installs.answers(self.shipped)

    def test_only_the_disk_is_added_to_the_shipped_config(self):
        self.assertNotIn("disk_config", self.shipped)
        self.assertEqual({key: self.config[key] for key in self.shipped}, self.shipped)
        self.assertEqual(set(self.config) - set(self.shipped), {"disk_config"})

    def test_partitions_follow_each_other_and_fit(self):
        end = 0
        for part in self.config["disk_config"]["device_modifications"][0]["partitions"]:
            self.assertGreaterEqual(part["start"]["value"], max(end, 1))
            end = part["start"]["value"] + part["size"]["value"]
        self.assertLess(end, machine.DISK_MIB)

    def test_password_is_hashed(self):
        user, = installs.credentials()["users"]
        self.assertTrue(user["enc_password"].startswith("$6$"))
        self.assertTrue(user["sudo"])

    def test_the_installer_still_starts_archinstall_the_way_the_wrapper_expects(self):
        script = (REPO / "iso-common/airootfs/root/start-install.sh").read_text()
        self.assertIn("\narchinstall --config /run/khione-answers.json\n", script)
        self.assertIn("archinstall --config", installs.START_INSTALL)

    def test_scripts_parse(self):
        for script in (machine.AGENT, installs.WRAPPER, installs.START_INSTALL, installs.PROGRESS, server.NETWORKS):
            subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def test_every_edition_is_covered(self):
        self.assertEqual(set(EDITIONS), {folder.name for folder in (REPO / "payload/editions").iterdir()})

    def test_the_iso_is_the_one_from_its_time(self):
        """One for every edition, or one for each before there were windows."""
        for windows, server_iso, desktop_iso in ((True, "Khione.iso", "Khione.iso"),
                                                 (False, "Khione_Server.iso", "Khione_Desktop.iso")):
            with mock.patch.object(installs, "has_windows", return_value=windows):
                self.assertEqual([installs.iso(edition, "it").name for edition in ("server", "desktop")], [server_iso, desktop_iso])
        self.assertIn("Khione.iso", (REPO / "build-iso.sh").read_text())


class Jobs(unittest.TestCase):
    def test_one_thing_at_a_time_and_what_went_wrong_is_kept(self):
        with self.assertRaises(ValueError), mock.patch("testlab.jobs.say"), jobs.Job("ulw") as job:
            job.stage_is("Installing", 60)
            job.says("Arch Linux")
            busy = jobs.busy("ulw")
            self.assertEqual((busy["stage"], busy["text"], busy["pid"]), ("Installing", "Arch Linux", os.getpid()))
            with self.assertRaises(Failed), jobs.Job("ulw"):
                pass
            raise ValueError("it broke")
        self.assertEqual(jobs.busy("ulw"), {})
        self.assertEqual(jobs.read("ulw", "problem"), {"text": "It broke", "stage": "Installing"})
        with jobs.Job("ulw"):
            pass
        self.assertEqual(jobs.read("ulw", "problem"), {})

    def test_removing_takes_everything_with_it(self):
        with mock.patch.object(commands, "MENU", Path(SCRATCH.name + "-menu/khione-test-lab.desktop")), \
                mock.patch("builtins.print"):
            commands.add_to_menu()
            self.assertIn(f'Exec=python3 "{REPO}/tools/test-lab.py"', commands.MENU.read_text())
            commands.remove()
            self.assertFalse(commands.MENU.exists() or DATA.exists())
            commands.MENU.parent.rmdir()


class Memory(unittest.TestCase):
    def room(self, *spare):
        job, slept = mock.Mock(), []
        DATA.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(machine, "spare_memory", side_effect=spare), \
                mock.patch.object(machine.time, "sleep", slept.append), machine.room(6, job):
            return len(slept), job.stage_is.call_count

    def test_the_next_machine_waits_until_it_fits(self):
        self.assertEqual(self.room((9, 2)), (0, 0))
        self.assertEqual(self.room((7, 2), (7, 2), (8, 1)), (2, 1))  # some is left for the person at the PC

    def test_one_by_itself_always_starts(self):
        self.assertEqual(self.room((1, 0)), (0, 0))

    def test_a_machine_that_isnt_full_yet_counts_as_full(self):
        name = "qemu-system-x86_64"
        with subprocess.Popen(["bash", "-c", f"exec -a {name} python3 -c 'input()' -m 5G {DATA}/x"],
                              stdin=subprocess.PIPE) as stand_in:
            until = time.monotonic() + 10
            while machine.spare_memory()[1] == 0 and time.monotonic() < until:
                time.sleep(0.05)
            (with_it, on), _ = machine.spare_memory(), stand_in.communicate(b"\n")
        without, off = machine.spare_memory()
        self.assertEqual((on, off), (1, 0))
        self.assertAlmostEqual(without - with_it, 5, delta=1.5)

    def test_all_of_them_run_side_by_side_and_stop_together(self):
        started = []

        def start(command):
            started.append(mock.Mock(command=command, wait=mock.Mock(return_value=0)))
            return started[-1]
        with mock.patch.object(commands, "ready"), mock.patch.object(commands.shutil, "disk_usage",
                                                                     return_value=mock.Mock(free=1 << 40)), \
                mock.patch.object(commands.subprocess, "Popen", start), mock.patch.object(commands.time, "sleep"), \
                mock.patch("builtins.print"):
            self.assertEqual(commands.everything(list(EDITIONS)), 0)
            self.assertEqual([one.command[-1] for one in started], ["desktop", "server", "ulw", "node"])
            started.clear()
            commands.time.sleep.side_effect = [None, SystemExit]
            with self.assertRaises(SystemExit):
                commands.everything(list(EDITIONS))
            self.assertEqual([one.terminate.call_count for one in started], [1, 1])


class Tiles(unittest.TestCase):
    def test_what_a_tile_says(self):
        def says(**now):
            return window.summary({"job": {}, "installed": {"commit": "a"}, "tests": {}, "problem": {}} | now, "a")[0]
        good, bad = {"ok": True}, {"ok": False}
        self.assertEqual(says(installed={}), "Not built yet")
        self.assertEqual(says(job={"stage": "Installing", "text": "Installing yay"}), "Installing yay…")
        self.assertEqual(says(job={"stage": "Testing", "text": "Sound plays"}), "Testing: Sound plays…")
        self.assertEqual(says(problem={"text": "The ISO didn't build."}), "The ISO didn't build.")
        self.assertEqual(says(tests={"results": [good], "done": False}), "Installed, not tested.")
        self.assertEqual(says(tests={"results": [good, bad], "done": True}), "1 of 2 tests failed.")
        self.assertEqual(says(installed={"commit": "b"}, tests={"results": [good], "done": True}),
                         "All 1 tests passed. Khione has changed since.")

    def test_progress_never_claims_to_be_finished(self):
        self.assertIsNone(window.progress({"began": 0, "expected": None}))
        self.assertEqual(window.progress({"began": 0, "expected": 200}, 50), 25)
        self.assertEqual(window.progress({"began": 0, "expected": 200}, 900), 97)


class Inside:
    """A machine that says what it's told to."""

    def __init__(self, edition, said):
        self.edition, self.said = edition, said
        self.settings = checks.settings(edition, "now")

    def text(self, command, timeout=60):
        return next((answer for start, answer in self.said.items() if command.strip().startswith(start)), "")

    def lines(self, command, timeout=60):
        return self.text(command).splitlines()

    def running(self):
        return True


class Shown:
    """The installer's screen, made up: what there is on it, and what comes up after a click."""

    def __init__(self, *screens):
        self.screens, self.clicked, self.typed, self.folder = list(screens), [], [], Path("/made-up")
        self.saved, self.screenshots = [], []

    def lines(self, command, timeout=60):
        assert "khione-reader.py" in command
        return [json.dumps(part) for part in self.screens[0]] + ["(process:1): a warning"]

    def click(self, x, y):
        self.clicked.append(next(part[1] for part in self.screens[0] if part[2:4] == [x, y]))
        if len(self.screens) > 1:
            self.screens.pop(0)

    def type(self, text, end="ret"):
        self.typed.append((text, end))

    def keys(self, *together):
        self.typed.append(together)

    def text(self, command, timeout=60):
        return "Firewall"

    def save(self, command, name):
        self.saved.append(name)

    def screenshot(self, name):
        self.screenshots.append(name)


def part(kind, name, x=0, y=0, *like):
    return [kind, name, x, y, list(like or ("ENABLED",))]


class InstallerPages(unittest.TestCase):
    """How the lab goes through the installer's windows."""

    def setUp(self):
        clock = iter(range(10 ** 6))
        for patch in (mock.patch.object(pages.time, "sleep"), mock.patch.object(pages.time, "monotonic", lambda: next(clock))):
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_button_is_pressed_once_it_can_be(self):
        screen = Shown([part("label", "Next to it", 1, 1), part("button", "Next", 5, 6, "SHOWING")])
        with self.assertRaisesRegex(Failed, 'didn\'t show "Next"'):
            pages.Pages(screen).press("Next", "button", timeout=20)
        self.assertEqual((screen.clicked, screen.screenshots), ([], ["stuck.png"]))
        screen.screens = [[part("label", "Next to it", 1, 1), part("button", "Next", 5, 6)], [part("label", "Region:")]]
        pages.Pages(screen).next("Region:")
        self.assertEqual((screen.clicked, screen.screenshots[1:]), (["Next"], ["installer-region.png"]))

    def test_fields_are_emptied_first(self):
        screen = Shown([])
        pages.Pages(screen).fill_in("one", "two")
        self.assertEqual(screen.typed, [("home",), ("shift", "end"), ("one", "tab"), ("home",), ("shift", "end"), ("two", "tab")])

    def test_how_it_ended(self):
        job = mock.Mock()
        pages.Pages(Shown([part("label", "<h1>All done.</h1>")])).follow(job)
        broken = Shown([part("label", "Installation Failed. The error message was: no internet")])
        with self.assertRaisesRegex(Failed, "the install stopped: no internet. See /made-up/install.log"):
            pages.Pages(broken).follow(job)
        self.assertEqual((broken.saved, broken.screenshots), (["install.log"], ["installer-last.png"]))
        with mock.patch.object(pages, "LIMIT", 60), self.assertRaisesRegex(Failed, "it took over"):
            pages.Pages(Shown([part("label", "Installing")])).follow(job)
        job.says.assert_called_once_with("Firewall")  # and not again each time it looks


class DiskWays(unittest.TestCase):
    """Every way to install, and somebody's files afterwards."""

    def test_one_that_fails_doesnt_stop_the_others(self):
        job, made = mock.Mock(stage="Installing"), []

        def new(machine, job, way, commit):
            made.append(way)
            for picture in ("installer-disk.png", "stuck.png", "last.png"):
                (machine.folder / picture).write_text(way.text)
            if way.bios:
                raise Failed(f"the disk is full. See {machine.folder}/stuck.png")
        good = {"text": "It starts", "stage": "x", "ok": True, "detail": ""}
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(disks, "new", new), \
                mock.patch.object(disks, "Machine", return_value=mock.Mock(folder=Path(folder))), \
                mock.patch.object(disks, "again", return_value=[]), mock.patch.object(disks, "look", return_value=[good]):
            results = disks.try_all(list(disks.WAYS), job, "it")
            self.assertEqual({path.relative_to(folder).as_posix(): path.read_text() for path in Path(folder).glob("*/*.png")},
                             {f"{name}/{picture}": way.text for name, way in disks.WAYS.items() for picture in ("installer-disk.png", "stuck.png")})
        self.assertEqual(made, list(disks.WAYS.values()))
        self.assertEqual([result["detail"] for result in results if not result["ok"]], [f"the disk is full. See {folder}/whole/stuck.png"])
        self.assertEqual(len(results), 2 * len(disks.WAYS) - 1)

    def test_whats_gone_or_changed_is_noticed(self):
        kept = {"stat -c '%n is": "ada\nfilms", "ls -d": "", "cat /home": "# mine\ncowsay", "stat -c '%U": "root 700"}
        for change, said in (({}, None), ({"stat -c '%n is": "ada"}, "Gone or changed: films"), ({"ls -d": "/.khione-old"}, "Left over"),
                             ({"cat /home": "cowsay"}, "old settings"), ({"cat /home": "# mine"}, "no list"), ({"stat -c '%U": "root 755"}, "everybody")):
            inside = Inside.__new__(Inside)  # without its edition's lists, which this doesn't need
            inside.edition = "node"
            inside.said = kept | change
            ok, detail = checks.attempt(disks.moved_in(["ada", "films"]), inside)
            self.assertEqual(ok, said is None, detail)
            self.assertIn(said or "2 things", detail)

    def test_the_wifi_it_was_installed_over(self):
        for said, right in (("psk=pass word\nroot 600", True), ("psk=pass word\ninterface-name=wlan0\nroot 600", False), ("root 600", False)):
            inside = Inside.__new__(Inside)
            inside.said = {"grep": said}
            self.assertEqual(checks.attempt(disks.knows("Upstairs", "pass word"), inside)[0], right, said)

    def test_its_scripts_parse_and_its_ways_are_in_the_help(self):
        for script in (disks.MOVE_IN, disks.SAME, disks.WAYS["by-hand"].first, pages.LISTEN):
            subprocess.run(["bash", "-n"], input=script, text=True, check=True)
        compile(pages.READER, "reader", "exec")
        usage = " ".join((REPO / "tools/test-lab.py").read_text().split())
        self.assertIn(f"kept: {', '.join(disks.WAYS)}", usage)
        self.assertEqual(disks.LOCK.translate(str.maketrans("qw", "az")), "azerty")
        with mock.patch("builtins.print"):
            self.assertEqual(commands.main(["disks", "sideways"], ""), 2)
            self.assertEqual(commands.main(["keep"], ""), 2)


class Updating(unittest.TestCase):
    def test_a_machine_gets_the_files_as_from_github_and_can_be_told_of_a_later_one(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "later").mkdir()
            for name in ("khione-update.json", "later/khione-update.json", "test-lab.pub"):
                Path(folder, name).write_text(name)
            with mock.patch.object(updates, "packed", return_value=Path(folder)), updates.site(None) as site:
                here = site.address.replace(updates.FROM_INSIDE, "127.0.0.1")
                for path, said in (("latest/download/khione-update.json", "khione-update.json"),
                                   ("now/99.0.0/khione-update.json", "khione-update.json"),
                                   ("later/latest/khione-update.json", "later/khione-update.json")):
                    with urllib.request.urlopen(f"{here}/{path}") as page:
                        self.assertEqual(page.read().decode(), said, path)
        self.assertEqual(site.key, "test-lab.pub")

    def test_somebody_types_a_password_and_then_yes(self):
        line = 'read -r one </dev/tty; read -r two </dev/tty; echo "it got $one and $two"; exit 3'
        quick = update_checks.TERMINAL.replace("sleep 4", "sleep 0.5").replace("sleep 2", "sleep 0")
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run(["bash", "-c", quick.format(line=machine.quoted(line))], capture_output=True, text=True,
                                  env=os.environ | {"TMPDIR": folder})
        self.assertEqual(done.returncode, 3)
        self.assertIn(f"it got {PASSWORD} and y", done.stdout)

    def test_it_needs_an_older_install(self):
        with mock.patch.object(commands, "ready"), mock.patch.object(commands, "awake"), \
                mock.patch.object(commands, "installed", lambda _: jobs.latest()), \
                mock.patch.object(commands.jobs, "read", return_value={}) as read:
            self.assertEqual(commands.main(["update", "node"], ""), "Didn't work: Node isn't installed yet")
            read.return_value = {"commit": "one"}
            with mock.patch.object(commands, "Machine"):
                self.assertIn("build node <version>", commands.main(["update", "node"], ""))
            self.assertIn("there's no version 1.2.3 here", commands.main(["build", "node", "1.2.3"], ""))


class Checks(unittest.TestCase):
    def setUp(self):
        def now(_, path):
            return (REPO / path).read_text()
        for module in ("testlab.checks", "testlab.checks.features"):
            patch = mock.patch(f"{module}.file_at", now)
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_lists_come_from_the_edition(self):
        found = checks.settings("server", "now")
        self.assertIn("jellyfin-server", found["OFFICIAL_PACKAGES"])
        self.assertIn("22/tcp", found["FIREWALL_RULES"])
        self.assertEqual(checks.settings("node", "now")["FIREWALL_RULES"], [])
        self.assertEqual(checks.settings("desktop", "now")["FLATPAK_PACKAGES"], ["com.usebottles.bottles"])

    def test_every_edition_has_checks_in_every_stage_and_no_two_say_the_same(self):
        for edition in EDITIONS:
            mine = [check for check in checks.CHECKS if not check.editions or edition in check.editions]
            self.assertEqual({stage for check in mine for stage in check.stages}, set(checks.STAGES), edition)
            self.assertEqual(len({check.text for check in mine}), len(mine), edition)
        for check in checks.CHECKS:
            self.assertLessEqual(set(check.stages), set(checks.STAGES), check.text)
            self.assertLessEqual(set(check.editions), set(EDITIONS), check.text)

    def test_a_firewall_that_is_off_or_too_open_is_noticed(self):
        rules = "\n".join(f"{rule} ALLOW Anywhere" for rule in ("22/tcp", "1900/udp"))
        on = "Status: active\nDefault: deny (incoming), allow (outgoing)"
        for status, open_now, said in (("Status: inactive", "", "It's off"),
                                       (on, "22/tcp ALLOW Anywhere", "It lets in more than the edition's list: 22/tcp"),
                                       (on, "", None)):
            inside = Inside("node", {"ufw status verbose": status, "ufw status |": open_now})
            ok, detail = checks.attempt(checks.Check("", (), (), common.firewall), inside)
            self.assertEqual((ok, None if ok else detail), (said is None, said))
        inside = Inside("server", {"ufw status verbose": on, "ufw status |": rules})
        self.assertIn("It doesn't let in: 137/udp", checks.attempt(checks.Check("", (), (), common.firewall), inside)[1])

    def test_a_broken_check_counts_as_failed(self):
        def broken(_):
            raise KeyError("nothing")
        self.assertEqual(checks.attempt(checks.Check("", (), (), broken), Inside("node", {})), (False, "KeyError: 'nothing'"))

    def test_long_lists_are_cut_short(self):
        with self.assertRaises(checks.Wrong) as found:
            checks.wrong_if(map(str, range(20)), "Missing")
        self.assertTrue(str(found.exception).endswith("11 and 8 more"))


if __name__ == "__main__":
    unittest.main()

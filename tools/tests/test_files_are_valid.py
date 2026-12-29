"""Every file Khione ships, checked by whatever reads its kind: a typing mistake in any of them shows up here.

    python3 -I tools/tests/test_files_are_valid.py -v

Checks that need a program this computer doesn't have are skipped.
"""
import json
import re
import shutil
import subprocess
import tarfile
import tempfile
import unittest
import zipfile
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None

REPO = Path(__file__).resolve().parents[2]
ARCHIVES = {".gz", ".xz", ".knsv", ".kwl", ".bundle", ".blend", ".kse"}


def tracked():
    out = subprocess.run(["git", "-c", "safe.directory=*", "-C", str(REPO), "ls-files", "-z"], capture_output=True, check=True)
    return [path for name in out.stdout.decode().split("\0") if name and (path := REPO / name).is_file() and not path.is_symlink()]


FILES = tracked()
TEXT = {}
for _path in FILES:
    _data = _path.read_bytes()
    if b"\0" not in _data[:8192] and _path.suffix not in ARCHIVES:
        TEXT[_path] = _data


def named(*suffixes):
    return [path for path in FILES if path.suffix in suffixes]


def shebang(*programs):
    return [path for path, data in TEXT.items()
            if data.startswith(b"#!") and data.split(b"\n", 1)[0].decode().split("/")[-1].removeprefix("env ").split()[0] in programs]


SHELL = sorted({*named(".sh"), *shebang("bash", "sh"), *(path for path in FILES if path.name == "PKGBUILD")})
PYTHON = sorted({*named(".py"), *shebang("python3", "python")})


def short(path):
    return str(path.relative_to(REPO))


def needs(program):
    return unittest.skipUnless(shutil.which(program), f"{program} isn't installed")


class Text(unittest.TestCase):
    def test_it_is_utf8_without_leftovers(self):
        for path, data in TEXT.items():
            with self.subTest(file=short(path)):
                text = data.decode("utf-8")
                self.assertNotIn("\r\n", text, "has Windows line ends")
                self.assertIsNone(re.search(r"^(<<<<<<<|>>>>>>>) ", text, re.M), "has a merge conflict in it")

    def test_nothing_generated_is_kept(self):
        self.assertEqual([short(path) for path in FILES if "__pycache__" in path.parts or path.suffix in (".pyc", ".iso", ".log")], [])


class Programs(unittest.TestCase):
    maxDiff = None

    def test_shell(self):
        self.assertGreater(len(SHELL), 30)
        for path in SHELL:
            with self.subTest(file=short(path)):
                self.assertEqual(subprocess.run(["bash", "-n", path], capture_output=True, text=True).stderr, "")

    @needs("shellcheck")
    def test_shell_with_shellcheck(self):
        scripts = [path for path in SHELL if path.name != "PKGBUILD" and "iso-common" not in path.parts]
        settings = [path for path in scripts if path.name == "mode.sh"]  # all their variables are for install.sh
        for some, more in ((settings, ["--exclude=SC2034"]), ([path for path in scripts if path not in settings], [])):
            done = subprocess.run(["shellcheck", "--severity=warning", "--shell=bash", "--format=gcc", *more, *some], capture_output=True, text=True)
            self.assertEqual(done.stdout.replace(f"{REPO}/", ""), "")

    def test_python(self):
        self.assertGreater(len(PYTHON), 70)
        for path in PYTHON:
            with self.subTest(file=short(path)):
                compile(path.read_text(), short(path), "exec")

    @unittest.skipUnless(shutil.which("pyflakes"), "pyflakes isn't installed")
    def test_python_with_pyflakes(self):
        # Home Assistant's pyscript gives these two their names for services, triggers and states.
        for path in PYTHON:
            if path.name not in ("khione_meals.py", "khione_todo.py"):
                with self.subTest(file=short(path)):
                    self.assertEqual(subprocess.run(["pyflakes", path], capture_output=True, text=True).stdout, "")

    def test_python_inside_shell_scripts(self):
        found = 0
        for path in SHELL:
            for _, code in re.findall(r"python3?\b[^\n]*<<\s*'(\w+)'[^\n]*\n(.*?)\n\1\n", path.read_text(), re.S):
                found += 1
                with self.subTest(file=short(path)):
                    compile(code, short(path), "exec")
        self.assertGreater(found, 6)

    def test_shell_scripts_the_installer_writes(self):
        found = 0
        for path in (REPO / "payload/common/lib").glob("*.sh"):
            for _, code in re.findall(r"<<'(\w+)'\n(#!/bin/bash\n.*?)\n\1\n", path.read_text(), re.S):
                found += 1
                done = subprocess.run(["bash", "-n"], input=code, capture_output=True, text=True)
                self.assertEqual(done.stderr, "", code[:200])
        self.assertGreater(found, 3)

    @needs("node")
    def test_javascript(self):
        for path in named(".js", ".mjs"):
            text = path.read_text()
            kind = "module" if re.search(r"^(import|export) ", text, re.M) else "commonjs"
            with self.subTest(file=short(path)):
                done = subprocess.run(["node", "--check", f"--input-type={kind}", "-"], input=text, capture_output=True, text=True)
                self.assertEqual(done.stderr, "")

    @needs("/usr/lib/qt6/bin/qmllint")
    def test_qml(self):
        for path in named(".qml"):
            done = subprocess.run(["/usr/lib/qt6/bin/qmllint", path], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)

    @needs("gcc")
    def test_c(self):
        for path in named(".c"):
            done = subprocess.run(["gcc", "-fsyntax-only", "-Wall", "-Wno-nonnull-compare", path], capture_output=True, text=True)
            self.assertEqual(done.stderr, "", short(path))


class Settings(unittest.TestCase):
    def test_json(self):
        for path in named(".json", ".jsonc"):
            text = path.read_text()
            if path.suffix == ".jsonc":
                text = re.sub(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/', lambda m: m[1] or "", text, flags=re.S)
                text = re.sub(r",(\s*[}\]])", r"\1", text)
            with self.subTest(file=short(path)):
                json.loads(text)

    @unittest.skipUnless(yaml, "PyYAML isn't installed")
    def test_yaml(self):
        class Loader(yaml.SafeLoader):
            """Home Assistant's own tags, like !include, are fine. The same key twice isn't."""

            def construct_mapping(self, node, deep=False):
                keys = [self.construct_object(key, deep=True) for key, _ in node.value if key.tag != "tag:yaml.org,2002:merge"]
                twice = {key for key in keys if keys.count(key) > 1}
                if twice:
                    raise yaml.YAMLError(f"{twice} is there twice")
                return super().construct_mapping(node, deep)
        Loader.add_multi_constructor("!", lambda loader, tag, node: tag)
        installer = [path for path in named(".conf", ".desc") if "calamares" in path.parts]
        for path in named(".yml", ".yaml") + installer:
            with self.subTest(file=short(path)):
                yaml.load(path.read_text(), Loader)

    def test_xml(self):
        for path in named(".xml", ".svg", ".policy", ".kse"):
            data = path.read_bytes()
            if data.lstrip()[:1] == b"<":
                with self.subTest(file=short(path)):
                    ET.fromstring(data)

    @needs("desktop-file-validate")
    def test_desktop_entries(self):
        for path in named(".desktop"):
            done = subprocess.run(["desktop-file-validate", path], capture_output=True, text=True)
            self.assertNotIn("error", done.stdout, short(path))

    def test_pacman_hooks(self):
        for path in named(".hook"):
            text = path.read_text()
            with self.subTest(file=short(path)):
                sections = dict.fromkeys(re.findall(r"^\[(\w+)\]$", text, re.M))
                self.assertEqual(set(sections), {"Trigger", "Action"})
                for key in ("Operation", "Type", "Target", "When", "Exec"):
                    self.assertRegex(text, rf"(?m)^{key} ?= ?\S")
                self.assertRegex(text, r"(?m)^When ?= ?(Pre|Post)Transaction$")

    def test_systemd_units_have_what_their_kind_needs(self):
        needed = {".service": r"^\[Service\]$[\s\S]*^ExecStart=\S|^\[Service\]$[\s\S]*^\[Install\]", ".timer": r"^On\w+=\S",
                  ".path": r"^Path\w+=\S", ".socket": r"^Listen\w+=\S"}
        for path in named(*needed):
            if "iso-common" not in path.parts:
                self.assertRegex(path.read_text(), re.compile(needed[path.suffix], re.M), short(path))

    def test_timers_and_paths_start_a_service_that_exists(self):
        names = {path.name for path in FILES}
        for path in named(".timer", ".path"):
            unit = re.search(r"^Unit=(\S+)", path.read_text(), re.M)
            self.assertIn(unit[1] if unit else f"{path.stem}.service", names, short(path))

    @needs("udevadm")
    def test_udev_rules(self):
        for path in named(".rules"):
            done = subprocess.run(["udevadm", "verify", "--no-summary", path], capture_output=True, text=True)
            self.assertEqual((done.returncode, done.stderr), (0, ""), short(path))

    @needs("makepkg")
    def test_package_recipes(self):
        for path in [path for path in FILES if path.name == "PKGBUILD"]:
            with tempfile.TemporaryDirectory() as folder:
                shutil.copy(path, folder)
                done = subprocess.run(["makepkg", "--printsrcinfo"], cwd=folder, capture_output=True, text=True)
                self.assertIn("pkgver = ", done.stdout, done.stderr)

    def test_everything_the_iso_leaves_open_is_filled_in(self):
        """The version by build-iso.sh, and the rest by khione-install when it knows the edition."""
        by = {"branding.desc": REPO / "build-iso.sh", "arch-install-config.json": REPO / "iso-common/airootfs/usr/local/bin/khione-install"}
        for path in FILES:
            if "iso-common" in path.parts and path in TEXT and path not in by.values():
                used = set(re.findall(r"@@\w+@@", TEXT[path].decode()))
                if used:
                    self.assertEqual(used, set(re.findall(r"@@\w+@@", by[path.name].read_text())), short(path))


class Pages(unittest.TestCase):
    def test_style_sheets_close_what_they_open(self):
        for path in named(".css"):
            text = re.sub(r"/\*.*?\*/", "", path.read_text(), flags=re.S)
            text = re.sub(r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|url\([^)]*\)", "", text)
            with self.subTest(file=short(path)):
                self.assertEqual(text.count("{"), text.count("}"))

    def test_html_closes_what_it_opens_and_finds_its_files(self):
        empty = {"meta", "link", "img", "br", "hr", "input", "source", "path", "circle", "rect", "line", "use", "polyline"}

        class Reader(HTMLParser):
            def __init__(self):
                super().__init__()
                self.open, self.files, self.wrong = [], [], []

            def handle_starttag(self, tag, attrs):
                if tag not in empty:
                    self.open.append(tag)
                self.files += [value for key, value in attrs if key in ("src", "href") and value and not re.match(r"\w+:|/|#", value)]

            def handle_startendtag(self, tag, attrs):
                pass

            def handle_endtag(self, tag):
                if tag not in empty and (not self.open or self.open.pop() != tag):
                    self.wrong.append((tag, self.getpos()))

        for path in named(".html"):
            reader = Reader()
            reader.feed(path.read_text())
            self.assertEqual((reader.open, reader.wrong), ([], []), short(path))
            for name in reader.files:
                self.assertTrue((path.parent / name.split("?")[0]).is_file(), f"{short(path)}: {name}")

    def test_guides_and_readme_show_pictures_and_files_that_exist(self):
        for path in named(".md"):
            text = path.read_text()
            for name in re.findall(r"\]\(([^)#\s]+)|(?:src|href|srcset)=\"([^\"#]+)\"", text):
                name = "".join(name)
                if not re.match(r"\w+:|/", name):
                    with self.subTest(file=short(path), link=name):
                        self.assertTrue((path.parent / name.replace("%20", " ")).exists())

    def test_headings_that_are_linked_to_exist(self):
        for path in named(".md"):
            text = path.read_text()
            slugs = {re.sub(r"[^\w\- ]", "", title.lower()).strip().replace(" ", "-") for title in re.findall(r"^#+ (.+)$", text, re.M)}
            for link in re.findall(r"\]\(#([^)]+)\)", text):
                self.assertIn(link, slugs, short(path))


class Archives(unittest.TestCase):
    def test_they_open_and_stay_inside_their_folder(self):
        for path in named(".gz", ".xz"):
            with self.subTest(file=short(path)), tarfile.open(path) as archive:
                names = archive.getnames()
                self.assertGreater(len(names), 1)
                self.assertEqual([name for name in names if name.startswith("/") or ".." in name.split("/")], [])
        for path in named(".knsv", ".bundle"):
            with self.subTest(file=short(path)), zipfile.ZipFile(path) as archive:
                self.assertIsNone(archive.testzip())
                self.assertEqual([name for name in archive.namelist() if name.startswith("/") or ".." in name.split("/")], [])

    @unittest.skipUnless(yaml, "PyYAML isn't installed")
    def test_theme_profiles_hold_what_they_list(self):
        for path in named(".knsv"):
            with zipfile.ZipFile(path) as archive:
                config = yaml.safe_load(archive.read("conf.yaml"))
                for section in config["save"]:
                    self.assertTrue([name for name in archive.namelist() if name.startswith(f"save/{section}/")], f"{path.name}: {section}")

    def test_pictures_are_whole(self):
        # By what's in them: programs look at that too, not at the name.
        kinds = {b"\x89PNG\r\n\x1a\n": b"IEND\xaeB`\x82", b"\xff\xd8\xff": b"\xff\xd9"}
        for path in named(".png", ".jpg"):
            data = path.read_bytes().rstrip(b"\0\n")
            with self.subTest(file=short(path)):
                self.assertTrue(any(data.startswith(start) and data.endswith(end) for start, end in kinds.items()))


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Khione Mocha in Cockpit and Immich."""
import gzip
import importlib.machinery
import importlib.util
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SERVER = Path(__file__).resolve().parents[2] / "payload/editions/server"
MOCHA = set("""
f5e0dc f2cdcd f5c2e7 cba6f7 f38ba8 eba0ac fab387 f9e2af a6e3a1 94e2d5 89dceb 74c7ec 89b4fa b4befe cdd6f4 bac2de a6adc8
9399b2 7f849c 6c7086 585b70 45475a 313244 1e1e2e 181825 11111b""".split())


def load(path):
    loader = importlib.machinery.SourceFileLoader(path.name.replace("-", "_"), str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    with mock.patch("sys.dont_write_bytecode", True):
        loader.exec_module(module)
    return module


cockpit = load(SERVER / "cockpit/khione-cockpit-theme")
immich = load(SERVER / "immich/khione-immich-theme")


class Palette(unittest.TestCase):
    def test_every_colour_is_catppuccin_mocha(self):
        for path in (SERVER / "cockpit/branding.css", SERVER / "immich/khione-mocha.css",
                     SERVER / "cockpit/khione-cockpit-theme"):
            text = path.read_text()
            found = {colour.lower() for colour in re.findall(r"#([0-9a-fA-F]{6})\b", text)}
            for numbers in re.findall(r"(?:rgb\(|--immich[\w-]+: )(\d+) (\d+) (\d+)", text):
                found.add("%02x%02x%02x" % tuple(map(int, numbers)))
            self.assertGreater(len(found), 10, path)
            self.assertEqual(found - MOCHA, set(), path)

    def test_braces_match(self):
        for path in (SERVER / "cockpit/branding.css", SERVER / "immich/khione-mocha.css"):
            css = re.sub(r"/\*.*?\*/", "", path.read_text(), flags=re.S)
            self.assertEqual(css.count("{"), css.count("}"))


class FileSharing(unittest.TestCase):
    CSS = (".card{background-color:rgb(255 255 255 / var(--o, 1))}"
           ".card:is(.dark *){--o: 1;background-color:rgb(38 38 38 / var(--o, 1))}"
           "@media (min-width:640px){.b:is(.dark *){border-color:rgb(64 64 64 / var(--o, 1))!important}}"
           ".btn-primary:is(.dark *){background-color:rgb(51 65 85 / var(--o, 1))}"
           ".btn-secondary:hover:is(.dark *){background-color:rgb(51 65 85 / var(--o, 1))}"
           ".odd:is(.dark *){color:rgb(1 2 3 / var(--o, 1))}")

    def test_only_the_dark_look_is_changed(self):
        rules = cockpit.dark_rules(self.CSS).splitlines()
        self.assertEqual(rules, [
            ".card:is(.dark *){background-color:#313244}",
            ".b:is(.dark *){border-color:#45475a!important}",
            ".btn-primary:is(.dark *){background-color:#cba6f7}",
            ".btn-secondary:hover:is(.dark *){background-color:#6c7086}"])

    def test_the_copies_follow_the_pages(self):
        with tempfile.TemporaryDirectory() as folder:
            source, target = Path(folder, "share"), Path(folder, "local")
            (source / "file-sharing/assets").mkdir(parents=True)
            (source / "file-sharing/index.html").write_text("<head></head>")
            (source / "file-sharing/manifest.json").write_text("{}")
            (source / "file-sharing/assets/index-1.css").write_text(self.CSS)
            (source / "systemd").mkdir()
            (source / "systemd/index.html").write_text('<head><link href="../../static/branding.css"></head>')
            (source / "systemd/services.html.gz").write_bytes(gzip.compress(b"<head></head>"))
            (source / "systemd/services.js.gz").write_bytes(b"1")
            (source / "systemd/po.de.js.gz").write_bytes(b"1")
            (source / "systemd/manifest.json").write_text('{"name": "system", "conditions": [{"path-exists": "/x"}]}')

            def run():
                with mock.patch("sys.argv", ["x", "--source", str(source), "--target", str(target)]), \
                        mock.patch("builtins.print"):
                    cockpit.main()

            run()
            self.assertIn('href="./khione-mocha.css"', (target / "file-sharing/index.html").read_text())
            self.assertIn("#313244", (target / "file-sharing/khione-mocha.css").read_text())
            self.assertIn("static/branding.css", (target / "systemd/services.html").read_text())
            self.assertFalse((target / "systemd/services.html.gz").exists())
            self.assertEqual((target / "systemd/index.html").resolve(), source / "systemd/index.html")
            # Cockpit uses the original once any file behind the copy is gone.
            manifest = json.loads((target / "systemd/manifest.json").read_text())
            self.assertEqual(manifest["name"], "system")
            self.assertEqual([condition["path-exists"].rpartition("/")[2] for condition in manifest["conditions"]],
                             ["x", "index.html", "services.js.gz"])

            (source / "file-sharing/assets/index-1.css").rename(source / "file-sharing/assets/index-2.css")  # an update
            run()
            self.assertEqual([path.name for path in (target / "file-sharing/assets").iterdir()], ["index-2.css"])

            (source / "file-sharing/manifest.json").unlink()  # it was removed
            run()
            self.assertEqual([path.name for path in target.iterdir()], ["systemd"])


class Immich(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.css, self.done = Path(folder.name, "theme.css"), Path(folder.name, "state/done")
        self.css.write_text(".dark { color: red }")
        self.setting, self.restarts = "", 0

    def run_it(self, *arguments):
        def docker(command, input=None, **_):
            if command[1] == "restart":
                self.restarts += 1
            elif "INSERT" in input:
                self.setting = re.search(r"'customCss', '(.*)'::text", input, re.S)[1].replace("''", "'")
            return subprocess.CompletedProcess(command, 0, self.setting, "")
        with mock.patch("sys.argv", ["x", "--css", str(self.css), "--done", str(self.done), *arguments]), \
                mock.patch.object(immich, "wait_until_up"), mock.patch("builtins.print"), \
                mock.patch.object(immich.subprocess, "run", docker):
            immich.main()

    def test_it_goes_in_once_for_each_version(self):
        self.run_it()
        self.run_it()
        self.assertEqual(self.restarts, 1)
        self.assertIn(".dark { color: red }", self.setting)
        self.css.write_text(".dark { color: blue }")
        self.run_it()
        self.assertEqual(self.restarts, 2)
        self.assertNotIn("red", self.setting)

    def test_own_styling_is_kept(self):
        self.setting = "body { content: 'mine' }"
        self.run_it()
        self.assertTrue(self.setting.strip().endswith("body { content: 'mine' }"))

    def test_taken_out_it_stays_out_until_asked_for(self):
        self.run_it()
        self.setting = ""
        self.run_it()
        self.assertEqual(self.setting, "")
        self.run_it("--again")
        self.assertIn("khione-theme:begin", self.setting)


if __name__ == "__main__":
    unittest.main()

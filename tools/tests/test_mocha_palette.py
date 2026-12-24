"""Every colour in Khione's hand-written theme files is exact Catppuccin Mocha
(https://catppuccin.com/palette). Generated files are checked by their generator instead.

    python3 -I tools/tests/test_mocha_palette.py -v
"""
import json
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MOCHA = {
    "#f5e0dc", "#f2cdcd", "#f5c2e7", "#cba6f7", "#f38ba8", "#eba0ac", "#fab387", "#f9e2af",
    "#a6e3a1", "#94e2d5", "#89dceb", "#74c7ec", "#89b4fa", "#b4befe", "#cdd6f4", "#bac2de",
    "#a6adc8", "#9399b2", "#7f849c", "#6c7086", "#585b70", "#45475a", "#313244", "#1e1e2e",
    "#181825", "#11111b",
}
FILES = [
    "payload/editions/server/jellyfin-theme/base.css",
    "payload/editions/server/arr/theme/servarr.css",
    "payload/editions/server/arr/theme/bazarr.css",
    "payload/editions/server/arr/theme/qbittorrent.css",
    "payload/editions/server/home/home.css",
    "payload/editions/desktop/dotfiles/config/feishin/Themes/khione-mocha.json",
    "payload/editions/desktop/dotfiles/config/feishin/Themes/khione-mocha.css",
]
HEX = re.compile(r"#[0-9a-fA-F]{6}\b")
TRIPLET = re.compile(r"\b(\d{1,3})[ ,]+(\d{1,3})[ ,]+(\d{1,3})\b(?!\.)")  # rgba(r, g, b, a) and "r g b", not "0 0 6px"


class MochaOnly(unittest.TestCase):
    def test_only_mocha_colours(self):
        for rel in FILES:
            with self.subTest(file=rel):
                text = (REPO / rel).read_text(encoding="utf-8")
                found = {c.lower() for c in HEX.findall(text)}
                found |= {"#%02x%02x%02x" % tuple(map(int, t)) for t in TRIPLET.findall(text)}
                self.assertEqual(sorted(found - MOCHA), [])

    def test_qbittorrents_icons_become_mocha(self):
        text = (REPO / "payload/editions/server/arr/theme/qbittorrent.py").read_text(encoding="utf-8")
        new = {c for value in re.findall(r'": "([^"]*#[^"]*)"', text) for c in HEX.findall(value)}
        self.assertGreater(len(new), 5)
        self.assertEqual(sorted(new - MOCHA), [])

    def test_json_files_parse(self):
        for rel in FILES:
            if rel.endswith(".json"):
                with self.subTest(file=rel):
                    json.loads((REPO / rel).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

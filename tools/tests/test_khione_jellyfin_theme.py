"""Tests for payload/editions/server/jellyfin-theme/khione-jellyfin-theme.

    python3 -I tools/tests/test_khione_jellyfin_theme.py -v
"""
import importlib.machinery
import importlib.util
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
THEME_DIR = REPO / "payload/editions/server/jellyfin-theme"
ENGINE = REPO / "payload/editions/desktop/dotfiles/local/share/Steam/millennium/themes/khione-mocha/generate.py"


def load_script():
    path = THEME_DIR / "khione-jellyfin-theme"
    loader = importlib.machinery.SourceFileLoader("khione_jellyfin_theme", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


jt = load_script()


class MergeCustomCss(unittest.TestCase):
    BLOCK = jt.build_block("a{}", "b{}")

    def test_empty_gives_block_only(self):
        self.assertEqual(jt.merge_custom_css("", self.BLOCK), self.BLOCK)
        self.assertEqual(jt.merge_custom_css(None, self.BLOCK), self.BLOCK)

    def test_admin_css_kept_after_block(self):
        out = jt.merge_custom_css(".mine{color:red}", self.BLOCK)
        self.assertTrue(out.startswith(jt.BEGIN))
        self.assertTrue(out.rstrip().endswith(".mine{color:red}"))

    def test_old_block_replaced_not_duplicated(self):
        old = jt.build_block("old{}", "old{}")
        out = jt.merge_custom_css(old + "\n.mine{}\n", self.BLOCK)
        self.assertEqual(out.count("khione-theme:begin"), 1)
        self.assertNotIn("old{}", out)
        self.assertIn(".mine{}", out)

    def test_idempotent(self):
        once = jt.merge_custom_css(".mine{}", self.BLOCK)
        self.assertEqual(jt.merge_custom_css(once, self.BLOCK), once)


class UpdateBranding(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "branding.xml"

    def tearDown(self):
        self.tmp.cleanup()

    def test_creates_file_when_missing(self):
        jt.update_branding(self.path, "x{}\n")
        root = ET.parse(self.path).getroot()
        self.assertEqual(root.tag, "BrandingOptions")
        self.assertEqual(root.findtext("CustomCss"), "x{}\n")

    def test_keeps_other_settings_and_admin_css(self):
        self.path.write_text(
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<BrandingOptions xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xmlns:xsd="http://www.w3.org/2001/XMLSchema">\n'
            "  <LoginDisclaimer>Family only</LoginDisclaimer>\n"
            "  <CustomCss>.mine { color: red }</CustomCss>\n"
            "  <SplashscreenEnabled>true</SplashscreenEnabled>\n"
            "</BrandingOptions>\n",
            encoding="utf-8",
        )
        jt.update_branding(self.path, jt.build_block("a > b{}", "c{}"))
        root = ET.parse(self.path).getroot()
        self.assertEqual(root.findtext("LoginDisclaimer"), "Family only")
        self.assertEqual(root.findtext("SplashscreenEnabled"), "true")
        css = root.findtext("CustomCss")
        self.assertTrue(css.startswith(jt.BEGIN))
        self.assertIn("a > b{}", css)  # escaped as &gt; on disk, intact once parsed
        self.assertIn(".mine { color: red }", css)

    def test_nil_custom_css_is_filled(self):
        self.path.write_text(
            '<BrandingOptions xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            '<CustomCss xsi:nil="true" /></BrandingOptions>',
            encoding="utf-8",
        )
        jt.update_branding(self.path, "x{}\n")
        self.assertNotIn("nil", self.path.read_text(encoding="utf-8"))
        self.assertEqual(ET.parse(self.path).getroot().findtext("CustomCss"), "x{}\n")

    def test_file_mode_is_0640(self):
        jt.update_branding(self.path, "x{}\n")
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o640)


class EmbedFonts(unittest.TestCase):
    def test_placeholders_become_data_uris(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in jt.FONTS.values():
                (Path(tmp) / name).write_bytes(b"wOF2" + name.encode())
            css = jt.embed_fonts('a{src:url("@@FONT_REGULAR@@")} b{src:url("@@FONT_BOLD@@")}', tmp)
        self.assertNotIn("@@", css)
        self.assertEqual(css.count("data:font/woff2;base64,"), 2)


class Recolor(unittest.TestCase):
    def test_jellyfin_blue_becomes_mauve(self):
        engine = jt.load_engine(ENGINE)
        with tempfile.TemporaryDirectory() as tmp:
            css = Path(tmp) / "main.css"
            css.write_text(".a{color:#00a4dc}", encoding="utf-8")
            out = jt.recolor(engine, [css])
        self.assertEqual(out, ".a:not(#\\#){color:#cba6f7}")
        self.assertFalse(engine.MIRROR)

    def test_web_sources_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            web = Path(tmp)
            for rel in ("b.css", "a.css", "themes/dark/theme.css", "themes/light/theme.css"):
                (web / rel).parent.mkdir(parents=True, exist_ok=True)
                (web / rel).write_text("x{}", encoding="utf-8")
            got = [p.relative_to(web).as_posix() for p in jt.web_sources(web)]
        self.assertEqual(got, ["a.css", "b.css", "themes/dark/theme.css"])

    def test_web_sources_missing_dir_exits(self):
        with self.assertRaises(SystemExit):
            jt.web_sources("/nonexistent/jellyfin/web")


class Assets(unittest.TestCase):
    def test_fonts_embedded_and_no_placeholders_left(self):
        css = jt.embed_fonts((THEME_DIR / "base.css").read_text(encoding="utf-8"), THEME_DIR / "fonts")
        self.assertNotIn("@@", css)
        self.assertEqual(css.count("data:font/woff2;base64,d09GMg"), 2)  # base64 of the "wOF2" magic

    def test_icons_and_subtitles_keep_their_fonts(self):
        css = (THEME_DIR / "base.css").read_text(encoding="utf-8")
        self.assertIn(":not(.material-icons)", css)
        self.assertIn(":not(.videoSubtitles *)", css)

    def test_licence_ships_with_fonts(self):
        self.assertIn("SIL Open Font License", (THEME_DIR / "fonts/OFL.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

"""Tests for payload/editions/server/jellyfin-theme/khione-jellyfin-theme.

    python3 -I tools/tests/test_khione_jellyfin_theme.py -v
"""
import importlib.machinery
import importlib.util
import os
import pwd
import signal
import stat
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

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

    def test_replaced_file_mode_is_0640(self):
        self.path.write_text("<BrandingOptions />", encoding="utf-8")
        self.path.chmod(0o600)
        jt.update_branding(self.path, "x{}\n")
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o640)

    def test_refuses_symlink_and_touches_nothing(self):
        target = Path(self.tmp.name) / "elsewhere.xml"
        original = "<BrandingOptions><CustomCss>.theirs{}</CustomCss></BrandingOptions>"
        target.write_text(original, encoding="utf-8")
        self.path.symlink_to(target)
        with self.assertRaises(SystemExit) as cm:
            jt.update_branding(self.path, "x{}\n")
        self.assertIn("symlink", str(cm.exception.code))
        self.assertEqual(os.readlink(self.path), str(target))
        self.assertEqual(target.read_text(encoding="utf-8"), original)
        self.assertEqual(sorted(p.name for p in Path(self.tmp.name).iterdir()),
                         ["branding.xml", "elsewhere.xml"])

    def test_refuses_fifo_without_blocking(self):
        os.mkfifo(self.path)

        def blocked(signum, frame):
            raise AssertionError("update_branding blocked on a FIFO")

        previous = signal.signal(signal.SIGALRM, blocked)
        signal.alarm(5)
        try:
            with self.assertRaises(SystemExit) as cm:
                jt.update_branding(self.path, "x{}\n")
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)
        self.assertIn("not a regular file", str(cm.exception.code))
        self.assertTrue(stat.S_ISFIFO(self.path.lstat().st_mode))
        self.assertEqual([p.name for p in Path(self.tmp.name).iterdir()], ["branding.xml"])


class DropToJellyfin(unittest.TestCase):
    def setUp(self):
        self.calls = mock.Mock()
        self.geteuid = mock.Mock(return_value=0)
        self.getpwnam = mock.Mock(return_value=pwd.struct_passwd(
            ("jellyfin", "x", 973, 972, "Jellyfin", "/var/lib/jellyfin", "/usr/bin/nologin")))
        for module, name, new in ((jt.os, "geteuid", self.geteuid),
                                  (jt.pwd, "getpwnam", self.getpwnam),
                                  (jt.os, "setgroups", self.calls.setgroups),
                                  (jt.os, "setgid", self.calls.setgid),
                                  (jt.os, "setuid", self.calls.setuid)):
            patcher = mock.patch.object(module, name, new)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_root_drops_groups_then_gid_then_uid(self):
        jt.drop_to_jellyfin()
        self.getpwnam.assert_called_once_with("jellyfin")
        self.assertEqual(self.calls.mock_calls,
                         [mock.call.setgroups([]), mock.call.setgid(972), mock.call.setuid(973)])

    def test_non_root_keeps_its_identity(self):
        self.geteuid.return_value = 1000
        jt.drop_to_jellyfin()
        self.assertEqual(self.calls.mock_calls, [])

    def test_missing_jellyfin_user_exits(self):
        self.getpwnam.side_effect = KeyError("getpwnam(): name not found: 'jellyfin'")
        with self.assertRaises(SystemExit) as cm:
            jt.drop_to_jellyfin()
        self.assertIn("jellyfin", str(cm.exception.code))
        self.assertEqual(self.calls.mock_calls, [])

    def test_main_drops_before_reading_any_file(self):
        class Dropped(Exception):
            pass

        with mock.patch.object(jt, "drop_to_jellyfin", side_effect=Dropped), \
                mock.patch.object(jt, "load_engine") as load_engine:
            with self.assertRaises(Dropped):
                jt.main(["--print"])
        load_engine.assert_not_called()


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

    def test_video_player_container_stays_see_through(self):
        # Jellyfin Desktop draws its video behind the page, through this container. The browser
        # player's black background for it must not reach Custom CSS, which every client loads.
        engine = jt.load_engine(ENGINE)
        with tempfile.TemporaryDirectory() as tmp:
            css = Path(tmp) / "main.css"
            css.write_text(".videoPlayerContainer{align-items:center;background:#000!important}"
                           "@media (min-width:50em){.videoPlayerContainer,.b{color:#00a4dc}}"
                           ".videoPlayerContainer .c,.videoPlayerContainer-onTop{color:#00a4dc}",
                           encoding="utf-8")
            out = jt.recolor(engine, [css])
        self.assertNotRegex(out, r"\.videoPlayerContainer(?![-\w ])")
        self.assertIn(".b:not(#\\#){color:#cba6f7}", out)
        self.assertIn(".videoPlayerContainer .c:not(#\\#),.videoPlayerContainer-onTop:not(#\\#)", out)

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

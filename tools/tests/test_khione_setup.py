"""Tests for payload/editions/server/lib/khione_setup.py, shared by the Server's setup commands.

    python3 -I tools/tests/test_khione_setup.py -v

The commands' own tests (test_khione_jellyfin_plugins.py, test_khione_arr_setup.py) cover
the sign-in and the AIDE step end to end; these cover the edges.
"""
import builtins
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "payload/editions/server/lib"))
import khione_setup as ks  # noqa: E402

REPORT = """AIDE found differences between database and filesystem!!

---------------------------------------------------
Added entries:
---------------------------------------------------

f++++++++++++++++: /etc/arr/.env
d++++++++++++++++: /var/lib/jellyfin/plugins/Trakt_33.0.0.0

---------------------------------------------------
Changed entries:
---------------------------------------------------

d = ... mc..     : /etc/arr

---------------------------------------------------
Detailed information about changes:
---------------------------------------------------

Directory: /etc/not-an-entry
"""

STUBS = {
    "aide": """#!/bin/sh
cat "$AIDE_REPORT"
: > "$AIDE_NEW_DB"
exit "$AIDE_RC"
""",
    "systemctl": """#!/bin/sh
echo "systemctl $*" >> "$STUB_LOG"
""",
}


class Aide(unittest.TestCase):
    def run_accept(self, report, rc, made_by_us=lambda path: True):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (tmp / "bin").mkdir()
        for name, text in STUBS.items():
            (tmp / "bin" / name).write_text(text)
            (tmp / "bin" / name).chmod(0o755)
        (tmp / "report").write_text(report)
        (tmp / "stub.log").write_text("")
        env = {"PATH": f"{tmp / 'bin'}:{os.environ['PATH']}", "AIDE_REPORT": str(tmp / "report"),
               "AIDE_NEW_DB": str(tmp / "aide.db.new.gz"), "AIDE_RC": str(rc), "STUB_LOG": str(tmp / "stub.log")}
        output = io.StringIO()
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(ks, "AIDE_DB", str(tmp / "aide.db.gz")), \
                mock.patch.object(ks, "AIDE_NEW_DB", str(tmp / "aide.db.new.gz")), \
                mock.patch.object(ks, "AIDE_REPORT_DIR", str(tmp)), \
                contextlib.redirect_stdout(output):
            ks.accept_aide_baseline("khione-test", made_by_us, "the test's settings")
        return tmp, output.getvalue()

    def test_reads_entry_lists_only(self):
        self.assertEqual(ks.aide_changed_paths(REPORT),
                         ["/etc/arr/.env", "/var/lib/jellyfin/plugins/Trakt_33.0.0.0", "/etc/arr"])

    def test_accepts_when_every_change_is_ours(self):
        tmp, output = self.run_accept(REPORT, 4)
        self.assertTrue((tmp / "aide.db.gz").exists())
        self.assertFalse((tmp / "aide.db.new.gz").exists())
        self.assertIn("Accepted 3 changes, all from the test's settings.", output)
        self.assertIn("systemctl start --no-block aidecheck.service", (tmp / "stub.log").read_text())
        [report] = tmp.glob("khione-test-aide-*.log")
        self.assertEqual(report.stat().st_mode & 0o777, 0o600)

    def test_leaves_the_baseline_when_something_else_changed(self):
        tmp, output = self.run_accept(REPORT, 4, made_by_us=lambda path: path.startswith("/etc/arr"))
        self.assertFalse((tmp / "aide.db.gz").exists())
        self.assertFalse((tmp / "aide.db.new.gz").exists())
        self.assertIn("1 changes this didn't make (in /var)", output)

    def test_failure_nothing_and_unreadable_keep_the_baseline(self):
        for rc, report, expected in ((18, "", "AIDE failed (exit 18)"), (0, "", "Nothing changed"),
                                     (4, "garbage\n", "Couldn't read AIDE's report")):
            with self.subTest(rc=rc):
                tmp, output = self.run_accept(report, rc)
                self.assertIn(expected, output)
                self.assertFalse((tmp / "aide.db.gz").exists())
                self.assertFalse((tmp / "aide.db.new.gz").exists())


class PickNumbers(unittest.TestCase):
    def test_asks_again_until_the_numbers_are_on_the_list(self):
        answers = iter(["9", "two", "2, 1 2", "none"])
        with mock.patch.object(builtins, "input", lambda prompt: next(answers)), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(ks.pick_numbers("Which?", 3, "1"), [0, 1])
            self.assertEqual(ks.pick_numbers("Which?", 3, "1"), [])
        self.assertEqual(output.getvalue().count("Type numbers from the list"), 2)

    def test_empty_answer_takes_the_default(self):
        with mock.patch.object(builtins, "input", lambda prompt: ""):
            self.assertEqual(ks.pick_numbers("Which?", 3, "3"), [2])

    def test_no_terminal_stops(self):
        def no_terminal(prompt):
            raise EOFError
        with mock.patch.object(builtins, "input", no_terminal), self.assertRaises(ks.Stop):
            ks.ask("Anything")


class GuessAddress(unittest.TestCase):
    def guess(self, ip_script):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (tmp / "ip").write_text(ip_script)
        (tmp / "ip").chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{tmp}:{os.environ['PATH']}"}):
            return ks.guess_address(8989)

    def test_prefers_the_vpn_address(self):
        self.assertEqual(self.guess('#!/bin/sh\ncase "$*" in *wg0*) echo "5: wg0 inet 10.73.0.1/24";;'
                                    ' *) echo "1.1.1.1 via 192.168.1.1 src 192.168.1.50";; esac\n'),
                         "http://10.73.0.1:8989")

    def test_falls_back_to_the_lan_address(self):
        self.assertEqual(self.guess('#!/bin/sh\ncase "$*" in *wg0*) exit 1;;'
                                    ' *) echo "1.1.1.1 via 192.168.1.1 src 192.168.1.50";; esac\n'),
                         "http://192.168.1.50:8989")

    def test_empty_when_neither(self):
        self.assertEqual(self.guess("#!/bin/sh\nexit 1\n"), "")


if __name__ == "__main__":
    unittest.main()

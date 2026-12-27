"""Tests for payload/editions/server/lib/khione_setup.py, shared by the Server's setup commands.

    python3 -I tools/tests/test_khione_setup.py -v

The commands' own tests (test_khione_jellyfin_plugins.py, test_khione_arr_setup.py) cover
the sign-in and the AIDE step end to end; these cover the edges.
"""
import builtins
import contextlib
import io
import json
import os
import subprocess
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


class InATerminal(unittest.TestCase):
    """Every kind of question, answered by typing."""

    def ask(self, question, *answers):
        answers, self.prompts = iter(answers), []

        def typed(prompt):
            self.prompts.append(prompt)
            return next(answers)
        output = io.StringIO()
        with mock.patch.object(builtins, "input", typed), mock.patch.object(ks.getpass, "getpass", typed), \
                contextlib.redirect_stdout(output):
            result = question()
        self.output = output.getvalue()
        return result

    def test_picking_several_asks_again_until_theyre_on_the_list(self):
        def pick():
            return ks.ask_many("Which?", ["a", "b", "c"], [0])
        self.assertEqual(self.ask(pick, "9", "two", "2, 1 2"), [0, 1])
        self.assertEqual(self.output.count("Type numbers from the list"), 2)
        self.assertEqual(self.ask(pick, "none"), [])
        self.assertEqual(self.ask(pick, ""), [0])

    def test_picking_one(self):
        def pick():
            return ks.ask_one("Which?", [("a", "the first"), "b"], 1)
        self.assertEqual(self.ask(pick, "3", "1"), 0)
        self.assertIn("1. a: the first", self.output)
        self.assertEqual(self.ask(pick, ""), 1)

    def test_a_folder_can_be_a_number_an_address_or_none(self):
        with tempfile.TemporaryDirectory() as other:
            def pick(default=""):
                return lambda: ks.ask_folder("Where?", ["/mnt/a", "/"], default, "Leave it")
            self.assertEqual(self.ask(pick(), "2"), "/")
            self.assertEqual(self.ask(pick("/"), ""), "/")
            self.assertEqual(self.ask(pick(), "/no/such/folder", other + "/"), other)
            self.assertIn("There's no folder called /no/such/folder", self.output)
            self.assertIsNone(self.ask(pick(), "none"))
            self.assertIn('"none" (leave it)', self.prompts[0])
            self.assertIsNone(self.ask(lambda: ks.ask_folder("Where?", []), ""))

    def test_a_form_asks_for_each_thing_in_turn(self):
        answers = self.ask(lambda: ks.ask_form(ks.text("Name", "dob"), ks.secret("Password"),
                                               ks.text("Nickname", optional=True)), "", "pw", "")
        self.assertEqual(answers, ["dob", "pw", ""])
        self.assertIn("(hidden)", self.prompts[1])
        self.assertIn("or Enter to skip", self.prompts[2])

    def test_long_text_wraps_but_addresses_stay_whole(self):
        url = "https://example.org/" + "x" * 120
        self.ask(lambda: ks.say("word " * 40 + url))
        self.assertIn(url, self.output)
        self.assertGreater(len(self.output.splitlines()), 2)

    def test_no_terminal_stops(self):
        def no_terminal(prompt):
            raise EOFError
        with mock.patch.object(builtins, "input", no_terminal), self.assertRaises(ks.Stop):
            ks.ask("Anything")


TOOL = """
import subprocess, sys
sys.path.insert(0, {lib!r})
import khione_setup as ks

ABOUT = {{"title": "Test", "icon": "", "root": False, "intro": "", "needs": [], "steps": ["One"]}}

def set_up():
    ks.step(1, ABOUT["steps"])
    ks.say("Hello")
    subprocess.run(["sh", "-c", "echo from a program; cat"])
    name, password = ks.ask_form(ks.text("Name", "dob"), ks.secret("Password"))
    if ks.ask_yes("Sure?"):
        ks.finish(f"Done, {{name}}")
        return 0
    raise ks.Stop("Not sure")

sys.exit(ks.main(ABOUT, set_up))
"""


class InTheWindow(unittest.TestCase):
    """What a tool and the window say to each other, one line of JSON at a time."""

    def talk(self, *answers, option="--window"):
        return subprocess.run([sys.executable, "-I", "-c", TOOL.format(lib=str(Path(ks.__file__).parent)), option],
                              input="".join(json.dumps({"answer": a}) + "\n" for a in answers),
                              capture_output=True, text=True, check=False, timeout=30)

    def test_a_whole_run(self):
        done = self.talk(["", " pw "], True)
        messages = [json.loads(line) for line in done.stdout.splitlines()]
        self.assertEqual([m["khione"] for m in messages], ["step", "say", "ask", "ask", "finish"])
        self.assertEqual(messages[-1]["title"], "Done, dob")
        self.assertEqual(done.returncode, 0)

    def test_programs_stay_out_of_the_conversation(self):
        done = self.talk(["", "pw"], True)
        self.assertNotIn("from a program", done.stdout)
        self.assertIn("from a program", done.stderr)

    def test_closing_the_window_stops_at_the_next_question(self):
        done = self.talk(["", "pw"])
        self.assertEqual(done.returncode, 130)
        self.assertIn("What's done so far is kept", json.loads(done.stdout.splitlines()[-1])["text"])

    def test_a_problem_is_reported(self):
        done = self.talk(["", "pw"], False)
        self.assertEqual(done.returncode, 1)
        self.assertEqual(json.loads(done.stdout.splitlines()[-1]), {"khione": "fail", "text": "Not sure"})

    def test_it_describes_itself(self):
        self.assertEqual(json.loads(self.talk(option="--about").stdout)["title"], "Test")


class WaitingForJellyfin(unittest.TestCase):
    """While it starts, a small server of its own answers for it, goes away again, and then the real one comes."""

    def wait(self, *answers):
        jf = mock.Mock(base="http://127.0.0.1:8096")
        jf.call.side_effect = answers
        with mock.patch.object(ks.time, "sleep"):
            return ks.wait_until_up(jf, 60), jf.call.call_count

    def test_the_stand_in_isnt_jellyfin(self):
        stand_in = {"ServerName": "server", "Version": "12.4.0"}
        real = stand_in | {"StartupWizardCompleted": True}
        self.assertEqual(self.wait(stand_in, ConnectionRefusedError(), real), (real, 3))

    def test_a_new_jellyfin_is_up_too(self):
        new = {"StartupWizardCompleted": False}
        self.assertEqual(self.wait(new), (new, 1))

    def test_it_gives_up(self):
        jf = mock.Mock(base="http://127.0.0.1:8096")
        jf.call.return_value = {"ServerName": "server"}
        with mock.patch.object(ks.time, "sleep"), mock.patch.object(ks.time, "monotonic", side_effect=[0, 30, 61]), \
                self.assertRaisesRegex(ks.Stop, "isn't answering"):
            ks.wait_until_up(jf, 60)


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

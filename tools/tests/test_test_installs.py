#!/usr/bin/env python3
"""The parts of the test installs that work without a virtual machine."""
import importlib.util
import json
import socket
import subprocess
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("test_installs", REPO / "tools/test-installs.py")
lab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab)


class AgentTalks(unittest.TestCase):
    """The real agent script, with a local connection in place of the virtual serial port."""

    def setUp(self):
        server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(server.close)
        inside = subprocess.Popen(["bash", "-c", lab.AGENT, "agent", f"/dev/tcp/127.0.0.1/{server.getsockname()[1]}"])
        connection, _ = server.accept()
        self.agent = lab.Agent(connection)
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

    def test_a_late_answer_is_not_mistaken_for_the_next(self):
        with self.assertRaises(TimeoutError):
            self.agent.run("sleep 1; echo late", timeout=0.2)
        self.assertEqual(self.agent.run("echo next"), (0, b"next\n"))


class Answers(unittest.TestCase):
    def setUp(self):
        self.shipped = json.loads((REPO / "iso-common/airootfs/root/arch-install-config.json.tmpl").read_text())
        self.config = lab.answers(self.shipped)

    def test_only_the_disk_is_added_to_the_shipped_config(self):
        self.assertNotIn("disk_config", self.shipped)
        self.assertEqual({key: self.config[key] for key in self.shipped}, self.shipped)
        self.assertEqual(set(self.config) - set(self.shipped), {"disk_config"})

    def test_partitions_follow_each_other_and_fit(self):
        end = 0
        for part in self.config["disk_config"]["device_modifications"][0]["partitions"]:
            self.assertGreaterEqual(part["start"]["value"], max(end, 1))
            end = part["start"]["value"] + part["size"]["value"]
        self.assertLess(end, lab.DISK_MIB)

    def test_password_is_hashed(self):
        user, = lab.credentials()["users"]
        self.assertTrue(user["enc_password"].startswith("$6$"))
        self.assertTrue(user["sudo"])

    def test_the_installer_still_starts_archinstall_the_way_the_wrapper_expects(self):
        script = (REPO / "iso-common/airootfs/root/start-install.sh").read_text()
        self.assertIn('\narchinstall --config "$SCRIPT_DIR/arch-install-config.json"', script)


class Commands(unittest.TestCase):
    def test_scripts_parse(self):
        for script in (lab.AGENT, lab.WRAPPER, lab.START_INSTALL, lab.PROGRESS, lab.CHECK, lab.CHECK_DESKTOP):
            subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def test_every_edition_is_covered(self):
        self.assertEqual(set(lab.EDITIONS), {folder.name for folder in (REPO / "payload/editions").iterdir()})
        build = (REPO / "build-iso.sh").read_text()
        for edition, name in lab.EDITIONS.items():
            self.assertIn(f'[{edition}]="Khione_{name}.iso"', build)


if __name__ == "__main__":
    unittest.main()

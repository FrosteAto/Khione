#!/usr/bin/env python3
"""The DNS step waits for the network, sets Quad9 once, and doesn't drop the connection again on later boots."""
import subprocess
import tempfile
import unittest
from pathlib import Path

SECURITY = Path(__file__).resolve().parents[2] / "payload/common/lib/security.sh"
INSTALL = """
source <(sed "s#/usr/local/bin#$ROOT#g; s#/etc/systemd/system#$ROOT#g" "$SECURITY")
sudo() { "$@"; }
systemctl() { :; }
systemctl_live() { :; }
configure_post_boot_tasks
"""
NMCLI = """#!/bin/bash
cd "$(dirname "$0")"
case "$*" in
  *"--active"*) cat active ;;
  "-g ipv4.dns"*) cat dns 2>/dev/null ;;
  "con mod "*"ipv4.dns "*) echo "9.9.9.9,149.112.112.112" > dns ;;
  "con up"*) echo "$*" >> ups ;;
esac
"""


class Dns(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.env = {"PATH": f"{self.root}:/usr/bin", "ROOT": str(self.root), "SECURITY": str(SECURITY)}
        self.run_it(["bash", "-c", INSTALL])
        (self.root / "nmcli").write_text(NMCLI)
        (self.root / "nmcli").chmod(0o755)
        (self.root / "active").write_text("khione:wireguard\nHome Wi-Fi:802-11-wireless\ndocker0:bridge\n")

    def run_it(self, argv):
        done = subprocess.run(argv, capture_output=True, text=True, env=self.env)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def boot(self):
        self.run_it([str(self.root / "khione-post-boot-tasks")])
        ups = self.root / "ups"
        return ups.read_text().splitlines() if ups.exists() else []

    def test_it_waits_for_the_network(self):
        unit = (self.root / "khione-post-boot-tasks.service").read_text()
        self.assertIn("After=network-online.target", unit)
        self.assertIn("Wants=network-online.target", unit)

    def test_only_the_first_boot_reconnects(self):
        self.assertEqual(self.boot(), ["con up Home Wi-Fi"])
        self.assertEqual(self.boot(), ["con up Home Wi-Fi"], "the second boot left the connection alone")

    def test_no_network_is_not_a_failure(self):
        (self.root / "active").write_text("docker0:bridge\n")
        self.assertEqual(self.boot(), [])


if __name__ == "__main__":
    unittest.main()

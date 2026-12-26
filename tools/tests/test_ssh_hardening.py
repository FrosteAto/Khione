#!/usr/bin/env python3
"""A fresh install keeps its SSH hardening. sshd -t fails without host keys, and nothing has made them yet."""
import subprocess
import tempfile
import unittest
from pathlib import Path

SECURITY = Path(__file__).resolve().parents[2] / "payload/common/lib/security.sh"
RUN = """
source <(sed "s#/etc/ssh#$ROOT#g; s#/home/#$ROOT/home/#g" "$SECURITY")
sudo() { "$@"; }
ssh-keygen() { touch "$ROOT/ssh_host_ed25519_key"; }
sshd() { [ -e "$ROOT/ssh_host_ed25519_key" ] || { echo "sshd: no hostkeys available -- exiting." >&2; return 1; }; }
systemctl() { :; }
systemctl_live() { :; }
configure_ssh_hardening me
"""


class Hardening(unittest.TestCase):
    def harden(self, *keys):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "sshd_config.d").mkdir()
            (root / "home/me/.ssh").mkdir(parents=True)
            (root / "home/me/.ssh/authorized_keys").write_text("".join(keys))
            done = subprocess.run(["bash", "-c", RUN], capture_output=True, text=True,
                                  env={"PATH": "/usr/bin", "ROOT": folder, "SECURITY": str(SECURITY)})
            self.assertEqual(done.returncode, 0, done.stderr)
            written = root / "sshd_config.d/99-khione-hardening.conf"
            self.assertTrue(written.exists(), done.stdout)
            return written.read_text()

    def test_it_stays_on_a_machine_without_host_keys(self):
        self.assertIn("PermitRootLogin no", self.harden())

    def test_passwords_go_only_once_there_is_a_key(self):
        self.assertNotIn("PasswordAuthentication", self.harden())
        self.assertIn("PasswordAuthentication no", self.harden("ssh-ed25519 AAAA me\n"))


if __name__ == "__main__":
    unittest.main()

"""A fresh install keeps its SSH hardening. sshd -t fails without host keys, and nothing has made them yet.

It also fails for a mistake in somebody's own settings. An update mustn't take Khione's away for that:
without them everybody can try passwords again.
"""
import subprocess
import tempfile
import unittest
from pathlib import Path

SECURITY = Path(__file__).resolve().parents[2] / "payload/common/lib/security.sh"
RUN = """
source <(sed "s#/etc/ssh#$ROOT#g; s#/home/#$ROOT/home/#g" "$SECURITY")
sudo() { "$@"; }
ssh-keygen() { touch "$ROOT/ssh_host_ed25519_key"; }
updating() { [ -n "$UPDATING" ]; }
sshd() { [ -z "$MISTAKE" ] || { echo "sshd_config line 9: Bad configuration option: Prot" >&2; return 1; }
         [ -e "$ROOT/ssh_host_ed25519_key" ] || { echo "sshd: no hostkeys available -- exiting." >&2; return 1; }; }
systemctl() { :; }
systemctl_live() { :; }
configure_ssh_hardening me
"""


class Hardening(unittest.TestCase):
    def harden(self, *keys, before=None, mistake=False):
        """What's in Khione's settings afterwards, or None. With some from before, it's an update."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "sshd_config.d").mkdir()
            (root / "home/me/.ssh").mkdir(parents=True)
            (root / "home/me/.ssh/authorized_keys").write_text("".join(keys))
            written = root / "sshd_config.d/99-khione-hardening.conf"
            if before is not None:
                written.write_text(before)
            done = subprocess.run(["bash", "-c", RUN], capture_output=True, text=True,
                                  env={"PATH": "/usr/bin", "ROOT": folder, "SECURITY": str(SECURITY),
                                       "UPDATING": "" if before is None else "yes", "MISTAKE": "yes" if mistake else ""})
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual("WARNING: SSH" in done.stdout, mistake, done.stdout)
            return written.read_text() if written.exists() else None

    def test_it_stays_on_a_machine_without_host_keys(self):
        self.assertIn("PermitRootLogin no", self.harden())

    def test_passwords_go_only_once_there_is_a_key(self):
        self.assertNotIn("PasswordAuthentication", self.harden())
        self.assertIn("PasswordAuthentication no", self.harden("ssh-ed25519 AAAA me\n"))

    def test_a_mistake_elsewhere_takes_nothing_away(self):
        before = "# from an earlier Khione\nPermitRootLogin no\nPasswordAuthentication no\n"
        self.assertEqual(self.harden("ssh-ed25519 AAAA me\n", before=before, mistake=True), before)

    def test_a_mistake_elsewhere_leaves_nothing_new(self):
        self.assertIsNone(self.harden(mistake=True))

    def test_an_update_leaves_passwords_as_they_were(self):
        self.assertIn("PasswordAuthentication no", self.harden(before="PasswordAuthentication no\n"))
        self.assertNotIn("PasswordAuthentication", self.harden("ssh-ed25519 AAAA me\n", before="PermitRootLogin no\n"))


if __name__ == "__main__":
    unittest.main()

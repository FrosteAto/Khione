"""Back Up This PC (khione-pc-backup), with real ssh and restic: two people on one pretend computer
(pretend_machine.py), one with the files and one who is the Server.

    python3 -I tools/tests/test_khione_pc_backup.py -v
"""
import json
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pretend_machine as pretend

CANT = pretend.missing() or next((f"{name} is missing" for name in ("restic", "sshd") if not shutil.which(name)), "")
PC, SERVER = pretend.USER, "miku"
CONF = f"home/{PC}/.config/khione/backup"
STORE = "home/miku/.local/share/khione-backups"
PASSWORD = "leek!and\"more"

# Tools that are stand-ins elsewhere are this computer's own here, but for what would leave the pretend one.
PREPARE = f"""
set -euo pipefail
source /opt/khione/payload/common/lib/common.sh
configure_setup_tools /opt/khione/payload/editions/server/lib
configure_pc_backup /opt/khione/payload/editions/desktop/backup
sed -i 's/^SPARE = .*/SPARE = 1e6/' /usr/local/bin/khione-pc-backup  # this is all in memory
for name in ssh sftp ssh-keygen sshd du df; do ln -sfn /host/bin/$name /usr/bin/$name; done
useradd -m -p "$(openssl passwd -6 '{PASSWORD}')" {SERVER}
useradd -r -d /usr/share/empty.sshd sshd
mkdir -p /usr/share/empty.sshd /etc/ssh/ssh_config.d
echo "127.0.0.1 khione-svr.local other.local" >/etc/hosts
/host/bin/ssh-keygen -q -t ed25519 -N "" -f /etc/ssh/key
printf '%s\n' "HostKey /etc/ssh/key" "Subsystem sftp internal-sftp" "PidFile /run/sshd.pid" >/etc/ssh/sshd_config
cd /home/{PC}
mkdir -p Documents .cache/x .local/share/Steam/steamapps/common/Game Lab
echo mine >Documents/file; echo again >.cache/x/y; echo big >.local/share/Steam/steamapps/common/Game/z
touch Lab/.nobackup Lab/disk
chown -R {PC}: .
"""
START = f"""
/host/bin/ip link set lo up
[ "$1" = off ] || /usr/bin/sshd
shift
exec setpriv --reuid {PC} --regid {PC} --init-groups env HOME=/home/{PC} USER={PC} LOGNAME={PC} XDG_RUNTIME_DIR=/tmp RESTIC_CACHE_DIR=/tmp/restic "$@"
"""


@unittest.skipIf(CANT, f"this computer can't pretend: {CANT}")
class BackUpThisPc(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clean = pretend.Machine("desktop")
        cls.addClassCleanup(cls.clean.remove)
        cls.clean.run(["bash", "-c", PREPARE])
        shutil.copy(shutil.which("restic"), cls.clean.path("usr/local/bin/restic"))
        cls.clean.path("usr/local/bin/start").write_text(START)
        cls.clean.started()
        cls.ready = cls.clean.copy()
        cls.addClassCleanup(cls.ready.remove)
        cls.first = cls.set_up(cls.ready)

    def setUp(self):
        self.pc = self.ready.copy()
        self.addCleanup(self.pc.remove)

    @staticmethod
    def on(machine, *command, server="on", check=False):
        return machine.run(["bash", "/usr/local/bin/start", server, *command], check)

    @classmethod
    def set_up(cls, machine, *answers, address="khione-svr.local", folder="", offsite=False, server="on"):
        """In its window, which hands it these answers. Gives what it said, by kind."""
        answers = [[address, SERVER, folder], *(answers or ([PASSWORD], offsite))]
        machine.path("pretend/answers").write_text("".join(json.dumps({"answer": answer}) + "\n" for answer in answers))
        done = cls.on(machine, "bash", "-c", "khione-pc-backup --window </pretend/answers", server=server)
        said = [json.loads(line) for line in done.stdout.splitlines()]
        return done.returncode, said, done.stderr

    def text(self, path):
        return self.pc.run(["cat", f"/{path}"]).stdout

    def back_up(self, **where):
        self.pc.path("pretend/calls").write_text("")
        done = self.on(self.pc, "khione-pc-backup", "run", **where)
        shown = [what for _, what in self.pc.calls() if what.startswith("notify-send")]
        return done.returncode, done.stderr, shown

    def restic(self, *command):
        done = self.on(self.pc, "bash", "-c", f'restic -q -r /tmp/there --password-file ~/.config/khione/backup/password {" ".join(command)}')
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def look(self):
        """Has the backups where the person who made them can read them without the Server."""
        self.pc.run(["bash", "-c", f"rm -rf /tmp/there; cp -r /{STORE}/* /tmp/there; chown -R {PC}: /tmp/there"])

    def test_setting_it_up(self):
        code, said, errors = self.first
        self.assertEqual((code, said[-1]["khione"]), (0, "say"), errors)
        [key] = [each["value"] for each in said if each["khione"] == "copy"]
        self.assertEqual(self.text(f"{CONF}/password"), f"{key}\n")
        [line] = [line for line in self.text(f"home/{SERVER}/.ssh/authorized_keys").splitlines() if line]
        self.assertTrue(line.startswith('restrict,command="internal-sftp" ssh-ed25519 '))
        modes = self.pc.run(["stat", "-c", "%a", f"/{CONF}", f"/{CONF}/key", f"/{CONF}/password", f"/home/{SERVER}/.ssh/authorized_keys"]).stdout
        self.assertEqual(modes.split(), ["700", "600", "600", "600"])
        self.pc.run(["test", "-e", f"/{STORE}/.nobackup"])
        calls = " ".join(what for _, what in self.ready.calls())
        self.assertIn("systemctl --user enable --now khione-pc-backup.timer", calls)
        self.assertNotIn("leek", calls + errors)

    def test_its_key_is_only_for_files(self):
        done = self.on(self.pc, "ssh", "-i", f"/{CONF}/key", "-o", f"UserKnownHostsFile=/{CONF}/known_hosts", "-o", "BatchMode=yes",
                       f"{SERVER}@khione-svr.local", "touch /tmp/got-in")
        self.assertFalse(self.pc.path("tmp/got-in").exists(), done.stderr)

    def test_a_backup_has_your_files_and_not_what_can_be_downloaded(self):
        self.assertEqual(self.back_up()[::2], (0, []))
        self.look()
        files = self.restic("ls", "latest")
        self.assertIn(f"/home/{PC}/Documents/file\n", files)
        for left_out in ("/.cache", "/Game", "/Lab/disk"):
            self.assertNotIn(left_out, files)
        self.assertEqual(self.restic("dump", "latest", f"/home/{PC}/Documents/file"), "mine\n")
        self.assertEqual(self.back_up()[0], 0)

    def test_setting_it_up_again_changes_nothing(self):
        before = [self.text(path) for path in (f"{CONF}/password", f"home/{SERVER}/.ssh/authorized_keys")]
        code, said, errors = self.set_up(self.pc, True)
        self.assertEqual(code, 0, errors)
        self.assertIn("carries on", " ".join(each.get("text", "") for each in said))
        self.assertEqual([self.text(path) for path in (f"{CONF}/password", f"home/{SERVER}/.ssh/authorized_keys")], before)
        self.assertNotEqual(self.pc.run(["test", "-e", f"/{STORE}/.nobackup"], check=False).returncode, 0, "off-site now")

    def test_after_a_new_install_it_needs_the_old_password(self):
        password = self.text(f"{CONF}/password").strip()
        self.pc.run(["rm", "-r", f"/{CONF}"])
        code, said, errors = self.set_up(self.pc, [PASSWORD], False, ["not it"], [password])
        self.assertEqual(code, 0, errors)
        self.assertEqual(self.text(f"{CONF}/password").strip(), password)
        self.assertEqual(self.back_up()[0], 0)

    def test_when_the_server_is_off(self):
        code, said, shown = self.back_up(server="off")
        self.assertEqual((code, shown), (75, []), said)
        self.pc.run(["bash", "-c", f"""echo '{{"done": 5}}' >/home/{PC}/.local/state/khione/backup.json"""])
        code, _, shown = self.back_up(server="off")
        self.assertEqual((code, len(shown)), (75, 1))
        self.assertIn("hasn't been backed up for", shown[0])
        self.assertEqual(self.back_up(server="off")[2], [], "once a day is enough")
        code, said, _ = self.set_up(self.pc, server="off")
        self.assertEqual((code, said[-1]["khione"]), (1, "fail"))
        self.assertIn("The Server doesn't answer", said[-1]["text"])

    def test_when_the_servers_drive_is_nearly_full(self):
        self.pc.run(["sed", "-i", "s/^SPARE = .*/SPARE = 1e15/", "/usr/local/bin/khione-pc-backup"])
        code, said, shown = self.back_up()
        self.assertEqual((code, len(shown)), (1, 1))
        self.assertIn("drive is nearly full", said)
        self.assertEqual(self.set_up(self.pc, False)[0], 0, "what's there already needs no more room")
        self.pc.run(["rm", "-r", f"/{STORE}", f"/{CONF}/to"])
        code, said, _ = self.set_up(self.pc, False)
        self.assertEqual(code, 1)
        self.assertIn("a folder on a bigger drive", said[-1]["text"])
        self.assertEqual(self.on(self.pc, "khione-pc-backup", "is-set-up").returncode, 1)

    def test_a_wrong_password(self):
        machine = self.clean.copy()
        self.addCleanup(machine.remove)
        code, said, _ = self.set_up(machine, ["a"], ["b"], ["c"])
        self.assertEqual(code, 1)
        self.assertIn("after three tries", said[-1]["text"])
        self.assertFalse(machine.path(f"{CONF}/to").exists())

    def test_a_server_that_isnt_the_same_one_gets_nothing(self):
        self.pc.run(["bash", "-c", 'rm /etc/ssh/key*; ssh-keygen -q -t ed25519 -N "" -f /etc/ssh/key'])
        code, said, shown = self.back_up()
        self.assertEqual((code, len(shown)), (1, 1))
        self.assertIn("doesn't let this PC in any more", said)
        code, said, _ = self.set_up(self.pc, False)
        self.assertEqual(code, 1)
        self.assertIn("something else may be answering", said[-1]["text"])
        self.assertEqual(self.set_up(self.pc, True, False)[0], 0)
        self.assertEqual(self.back_up()[0], 0)

    def test_until_its_set_up_theres_nothing_to_do(self):
        self.assertEqual(self.on(self.ready, "khione-pc-backup", "is-set-up").returncode, 0)
        self.assertEqual(self.on(self.clean, "khione-pc-backup", "is-set-up").returncode, 1)
        for what in ("run", "open"):
            done = self.on(self.clean, "khione-pc-backup", what)
            self.assertEqual((done.returncode, done.stderr), (1, "There are no backups yet. Open Back Up This PC first.\n"))


if __name__ == "__main__":
    unittest.main()

"""Restore From Backup (khione-restore), with real restic: the real nightly backup of a pretend Server
(pretend_machine.py), then a different day on it, then back.

    python3 -I tools/tests/test_khione_restore.py -v
"""
import json
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pretend_machine as pretend

CANT = pretend.missing() or ("" if shutil.which("restic") else "restic is missing")

# What the nightly backup and the restore talk to. Home Assistant answers with a snapshot of itself.
STUBS = {
    "systemctl": r"""echo "$*" >>/pretend/systemctl
        [[ $1 != show ]] || cat "/pretend/unit-${*: -1}" 2>/dev/null || echo active""",
    "systemd-cat": "cat >/dev/null",
    "khione-publish": "cat >/pretend/published",
    "testparm": """case "$*" in *--section-name=photos*) echo /mnt/photos;; *) printf '[global]\\n[photos]\\n';; esac""",
    "sqlite3": """exec python3 -c 'import sqlite3, sys
sqlite3.connect(sys.argv[1]).backup(sqlite3.connect(sys.argv[3].split(chr(39))[1]))' "$@" """,
    "curl": """exec python3 -I /pretend/snapshot.py""",
}
SNAPSHOT = """
import io, tarfile
def add(tar, name, data):
    each = tarfile.TarInfo(name)
    each.size = len(data)
    tar.addfile(each, io.BytesIO(data))
inner = io.BytesIO()
with tarfile.open(fileobj=inner, mode="w:gz") as tar:
    add(tar, "data/configuration.yaml", b"x")
    add(tar, "data/home-assistant_v2.db", b"whole history")
with tarfile.open("/var/lib/hass/backups/abc.tar", "w") as tar:
    add(tar, "./backup.json", b"{}")
    add(tar, "./homeassistant.tar.gz", inner.getvalue())
"""
PREPARE = """
set -euo pipefail
export MODE=server
source /opt/khione/payload/common/lib/common.sh
configure_setup_tools /opt/khione/payload/editions/server/lib
configure_backup_restic /opt/khione/payload/editions/server/backup
sed -i 's/^SPARE = .*/SPARE = 1e6/' /usr/local/bin/khione-restore  # this is all in memory
for name in /pretend/stubs/*; do rm -f "/usr/bin/${name##*/}"; install -m755 "$name" "/usr/bin/${name##*/}"; done
useradd -r jellyfin
useradd -m miku
echo RESTIC_REPOSITORY=/pretend/repo >/etc/khione-backup/repo.env
echo leek >/etc/khione-backup/restic-password
echo token >/etc/khione-backup/ha-token
restic -q -r /pretend/repo -p /etc/khione-backup/restic-password init
"""
# One day on it. $1 says which, and is in every file that can tell them apart.
DAY = r"""
set -euo pipefail
put() { mkdir -p "$(dirname "$1")"; printf '%s\n' "$2" >"$1"; }
install -d -m700 /var/lib/hass /var/lib/immich/library /etc/wireguard /var/lib/arr
mkdir -p /var/lib/hass/backups
put /var/lib/hass/.storage/devices "$1"
put /var/lib/hass/home-assistant_v2.db "torn $1"
put /var/lib/hass/home-assistant_v2.db-wal "torn $1"
rm -rf /var/lib/hass/www/panels
put "/var/lib/hass/www/panels/$1/a.js" "$1"
put /var/lib/hass/configuration.yaml "mine: $1
# --- khione-ha-dashboard:begin (managed by the Khione installer, do not edit between markers) ---
panels: $1
# --- khione-ha-dashboard:end ---
after: $1"
install -d -o jellyfin -g jellyfin -m750 /var/lib/jellyfin /etc/jellyfin
install -d -o jellyfin -g jellyfin /var/lib/jellyfin/data /var/lib/jellyfin/metadata
rm -f /var/lib/jellyfin/data/jellyfin.db
python3 -c 'import sqlite3, sys; db = sqlite3.connect("/var/lib/jellyfin/data/jellyfin.db"); db.execute("create table day (name)"); db.execute("insert into day values (?)", sys.argv[1:]); db.commit()' "$1"
put /var/lib/jellyfin/metadata/poster "$1"
put /etc/jellyfin/system.xml "$1"
chown -R jellyfin: /var/lib/jellyfin /etc/jellyfin
put /var/lib/arr/sonarr/sonarr.db "$1"
chown -R "$2:$2" /var/lib/arr/sonarr
put /etc/arr/.env "PUID=$2
PGID=$2
SONARR_API_KEY=$1"
put /etc/arr/gluetun-auth.toml "$1"
chmod 600 /etc/arr/.env /etc/arr/gluetun-auth.toml
put /var/lib/samba/private/passdb.tdb "$1"
put /etc/samba/smb.conf "$1"
put /etc/wireguard/wg0.conf "$1"
put /var/lib/immich/library/upload/one.jpg "$1"
"""
BEFORE = r"""
put /var/lib/immich/library/upload/two.jpg "$1"
put /var/lib/immich/library/backups/immich-db-backup-20261227T020000.sql.gz "$1"
sleep 0.01
put /var/lib/immich/library/backups/immich-db-backup-20261228T020000.sql.gz "$1"
put /mnt/photos/changed "$1"
put /mnt/photos/gone "$1"
put "/mnt/photos/folder [1]*/gone" "$1"
put /mnt/photos/moved/file "$1"
put /mnt/photos/became-a-file/file "$1"
chown -R miku: /mnt/photos
put /home/miku/.local/share/khione-backups/config "$1"
chown -R miku: /home/miku
"""
AFTER = r"""
rm -r /var/lib/immich/library/upload/two.jpg /mnt/photos/{gone,moved,became-a-file,folder*} /etc/khione-backup/ha-token
echo "$1" >/mnt/photos/changed
echo "$1" >/mnt/photos/became-a-file
mkdir /mnt/elsewhere; ln -s ../elsewhere /mnt/photos/moved; echo "$1" >'/mnt/photos/folder [1]*'
"""


@unittest.skipIf(CANT, f"this computer can't pretend: {CANT}")
class Restoring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ready = pretend.Machine("server")
        cls.addClassCleanup(cls.ready.remove)
        cls.ready.path("pretend/stubs").mkdir()
        for name, script in STUBS.items():
            cls.ready.path(f"pretend/stubs/{name}").write_text(f"#!/bin/bash\n{script}\n")
        cls.ready.path("pretend/snapshot.py").write_text(SNAPSHOT)
        shutil.copy(shutil.which("restic"), cls.ready.path("usr/local/bin/restic"))
        cls.ready.run(["bash", "-c", PREPARE])
        cls.ready.run(["bash", "-c", DAY + BEFORE, "day", "old", "1000"])
        cls.ready.run(["khione-backup-run"])
        cls.ready.run(["bash", "-c", DAY + AFTER, "day", "new", "1001"])

    def setUp(self):
        self.server = self.ready.copy()
        self.addCleanup(self.server.remove)

    def go(self, *answers):
        """In its window, which hands it these answers. Gives what it said, by kind."""
        self.server.path("pretend/answers").write_text("".join(json.dumps({"answer": answer}) + "\n" for answer in answers))
        self.server.path("pretend/systemctl").write_text("")
        done = self.server.run(["bash", "-c", "khione-restore --window </pretend/answers"], check=False)
        self.said = [json.loads(line) for line in done.stdout.splitlines()]
        self.words = "\n".join(each.get("text", "") for each in self.said)
        self.log = done.stderr
        return done.returncode

    def offered(self):
        return [name for each in self.said if each.get("kind") == "many" for name, _ in each["options"]]

    def bash(self, script):
        return self.server.run(["bash", "-c", script]).stdout.strip()

    def put_back(self, *names):
        """Those, by name."""
        self.go(0, 0, [])
        numbers = [self.offered().index(name) for name in names]
        return self.go(0, 0, numbers, True)

    def as_it_was(self):
        """Every file but the tool's own, to compare."""
        return {path: about for path, about in self.server.files().items() if not path.startswith(("var/cache", "tmp", "var/tmp")) and "__pycache__" not in path}

    def test_everything_at_once(self):
        self.go(0, 0, [])
        self.assertEqual(self.offered(), ["Photos", "Home Assistant", "Jellyfin", "Download apps", "File sharing", "VPN",
                                          "Backups of miku's computer", "Files in /mnt/photos"])
        self.bash("rm -r /home/miku/.local")
        self.assertEqual(self.go(0, 0, list(range(8)), True), 0, self.words + self.log)
        self.assertIn({"khione": "finish", "title": "Everything is back"}, self.said)

        with self.subTest("Home Assistant, with a whole history and this version's dashboard"):
            self.assertEqual(self.bash("cd /var/lib/hass; cat .storage/devices home-assistant_v2.db www/panels/*/a.js; ls; ls www/panels"),
                             "old\nwhole historynew\nbackups\nconfiguration.yaml\nhome-assistant_v2.db\nwww\nnew")
            text = self.bash("cat /var/lib/hass/configuration.yaml")
            self.assertEqual([line for line in text.splitlines() if ":" in line and "#" not in line], ["mine: old", "panels: new", "after: old"])
            self.assertEqual(self.bash("cat /etc/khione-backup/ha-token; stat -c %a /etc/khione-backup/ha-token /var/lib/hass"), "token\n600\n700")
        with self.subTest("Jellyfin, whose database was in use"):
            self.assertEqual(self.bash("python3 -c 'import sqlite3; print(*sqlite3.connect(\"/var/lib/jellyfin/data/jellyfin.db\").execute(\"select * from day\"))'"),
                             "('old',)")
            self.assertEqual(self.bash("cat /etc/jellyfin/system.xml /var/lib/jellyfin/metadata/poster"), "old\nnew")
            self.assertEqual(self.bash("stat -c '%U %a' /var/lib/jellyfin /etc/jellyfin /var/lib/jellyfin/data/jellyfin.db").split()[::2], ["jellyfin"] * 3)
        with self.subTest("The download apps: that day's keys, today's owner"):
            self.assertEqual(self.bash("cat /var/lib/arr/sonarr/sonarr.db /etc/arr/.env /etc/arr/gluetun-auth.toml"),
                             "old\nPUID=1001\nPGID=1001\nSONARR_API_KEY=old\nold")
            self.assertEqual(self.bash("stat -c '%u %a' /var/lib/arr /var/lib/arr/sonarr/sonarr.db /etc/arr/.env").split()[::2], ["0", "1001", "0"])
            self.assertEqual(self.bash("stat -c %a /etc/arr/.env /etc/arr/.env.before*").split(), ["600", "600"])
        with self.subTest("File sharing and the VPN"):
            self.assertEqual(self.bash("cat /var/lib/samba/private/passdb.tdb /etc/samba/smb.conf /etc/wireguard/wg0.conf; stat -c %a /etc/wireguard"),
                             "old\nold\nold\n700")
        with self.subTest("Somebody's own backups, in a folder that was gone"):
            self.assertEqual(self.bash("cd /home/miku/.local; cat share/khione-backups/config; stat -c %U . share share/khione-backups share/khione-backups/config"),
                             "old\n" + "\n".join(["miku"] * 4))
        with self.subTest("Of photos and shared files, only the missing ones"):
            self.assertEqual(self.bash("cd /var/lib/immich/library/upload; cat one.jpg two.jpg"), "new\nold")
            self.assertEqual(self.bash("cd /mnt/photos; cat changed gone became-a-file folder*; readlink moved; ls /mnt/elsewhere"),
                             "new\nold\nnew\nnew\n../elsewhere")
            self.assertEqual(self.bash("stat -c %U /mnt/photos/gone"), "miku")
            for name in ("/moved", "/became-a-file", "/folder [1]*"):
                self.assertIn(name, self.words.split("something else has that name now: ")[1].splitlines()[0])
        with self.subTest("What was there is kept, and nothing else is left behind"):
            [command] = [each["value"] for each in self.said if each["khione"] == "copy"]
            old = self.bash("ls -d /*/*.before-restore* /*/*/*.before-restore* /*/*/.*.before-restore* 2>/dev/null").splitlines()
            self.assertEqual(len(old), 9, old)
            self.assertEqual(sorted(command.split()[3:]), sorted(old))
            self.assertEqual(self.bash("cat /var/lib/hass.before*/.storage/devices /etc/arr/.env.before* | tail -4"), "new\nPUID=1001\nPGID=1001\nSONARR_API_KEY=new")
            self.assertEqual(self.bash("find / -xdev -name '*khione-restore*' ! -path '/usr/*' ! -path '/opt/*' ! -path '/proc/*' ! -path '/pretend/*' ! -path '/host/*'"), "")
        with self.subTest("What's left to do"):
            [steps] = [each["items"] for each in self.said if each["khione"] == "steps"]
            self.assertIn("immich-db-backup-20261228T020000.sql.gz", steps[1])
            self.assertIn("Open Set Up Downloads once more", self.words)

    def test_only_what_was_on_is_turned_off_and_on(self):
        self.server.path("pretend/unit-arr.service").write_text("inactive\n")
        self.server.path("pretend/unit-khione-lidarr-search.service").write_text("inactive\n")
        self.server.path("pretend/unit-jellyfin.service").write_text("failed\n")
        self.assertEqual(self.put_back("Jellyfin", "Download apps", "Photos"), 0, self.words + self.log)
        calls = [line for line in self.server.path("pretend/systemctl").read_text().splitlines() if not line.startswith("show")]
        self.assertEqual(calls, ["stop jellyfin.service", "reset-failed jellyfin.service", "start jellyfin.service"], "broken files may be why it failed")

    def test_a_damaged_backup_changes_nothing(self):
        before = self.as_it_was()
        self.go(0, 0, [])
        names = self.offered()
        # What's in there can still be listed, but the files are gone.
        self.bash("""cd /pretend/repo/data; for pack in */*; do mv "$pack" /pretend/pack
                     if restic -r /pretend/repo -p /etc/khione-backup/restic-password --no-cache ls latest --recursive >/pretend/x 2>&1
                     then gone=yes; else mv /pretend/pack "$pack"; fi
                     done; test "$gone" """)
        self.assertEqual(self.go(0, 0, [names.index(name) for name in ("Home Assistant", "Jellyfin", "VPN")], True), 1)
        self.assertIn("Home Assistant didn't come back", self.words)
        self.assertIn("Nothing came back", self.words)
        self.assertEqual(self.as_it_was(), before)
        self.assertNotIn("stop", self.server.path("pretend/systemctl").read_text(), "nothing is stopped before everything is ready")

    def test_no_and_no_room_change_nothing(self):
        before = self.as_it_was()
        self.assertEqual(self.go(0, 0, [0, 1], False), 1)
        self.assertEqual(self.go(0, 0, [], True), 1)
        self.assertIn("Nothing was chosen", self.words)
        self.assertEqual(self.as_it_was(), before)
        self.bash("sed -i 's/^SPARE = .*/SPARE = 1e18/' /usr/local/bin/khione-restore")
        self.assertEqual(self.go(0, 0, [0, 1], True), 1)
        self.assertIn("There isn't enough room", self.words)

    def test_after_one_that_was_cut_off(self):
        self.bash("mkdir -p /var/lib/.hass.khione-restore/half")
        self.assertEqual(self.put_back("Home Assistant"), 0, self.words + self.log)
        self.assertEqual(self.bash("ls -A /var/lib/hass | wc -l; cat /var/lib/hass/.storage/devices; ls -d /var/lib/.hass* 2>/dev/null || true"), "5\nold")

    def test_a_link_somebody_made_isnt_followed(self):
        self.bash("cd /home/miku/.local/share; mv khione-backups x; ln -s /etc khione-backups")
        self.assertEqual(self.put_back("Backups of miku's computer"), 1)
        self.assertIn("is a link now", self.words)
        self.bash("""rm -r /var/lib/hass/www; ln -s /etc /var/lib/hass/www; mkdir /etc/panels; touch /etc/panels/secret""")
        self.assertEqual(self.put_back("Home Assistant"), 0, self.words + self.log)
        self.assertEqual(self.bash("ls /var/lib/hass/www/panels /etc/panels"), "/etc/panels:\nsecret\n\n/var/lib/hass/www/panels:\nold")

    def test_home_assistant_without_a_snapshot_of_its_own(self):
        self.bash("""rm /pretend/snapshot.py; echo 'open("/var/lib/hass/backups/x.tar", "w").write("not a tar")' >/pretend/snapshot.py
                     echo token >/etc/khione-backup/ha-token; echo newer >/var/lib/hass/.storage/devices; khione-backup-run""")
        self.assertEqual(self.put_back("Home Assistant"), 0, self.words + self.log)
        self.assertIn("Its history comes from a copy that was made while it was running", self.words)
        self.assertEqual(self.bash("cat /var/lib/hass/.storage/devices /var/lib/hass/home-assistant_v2.db"), "newer\ntorn new")

    def test_the_newest_comes_first(self):
        self.bash("echo newer >/etc/wireguard/wg0.conf; khione-backup-run; echo newest >/etc/wireguard/wg0.conf")
        self.go(0, 0, [])
        [days] = [each["options"] for each in self.said if each.get("prompt") == "As they were on which day?"]
        self.assertRegex(days[0][0], r"^\w+day \d+ \w+ 20\d\d, \d\d:\d\d$")
        self.assertEqual(len(days), 2)
        number = self.offered().index("VPN")
        self.go(0, 0, [number], True)
        self.assertEqual(self.bash("cat /etc/wireguard/wg0.conf"), "newer")
        self.go(0, 1, [number], True)
        self.assertEqual(self.bash("cat /etc/wireguard/wg0.conf"), "old")

    def test_no_backups_to_put_back(self):
        self.bash("rm /etc/khione-backup/repo.env")
        self.assertEqual(self.go(), 1)
        self.assertIn("Open Set Up Off-Site Backup first", self.words)
        self.bash("""echo RESTIC_REPOSITORY=/pretend/none >/etc/khione-backup/repo.env""")
        self.assertEqual(self.go(), 1)
        self.assertIn("couldn't be opened", self.words)
        self.bash("restic -q -r /pretend/none -p /etc/khione-backup/restic-password init")
        self.assertEqual(self.go(), 1)
        self.assertIn("There are no backups yet", self.words)

    def test_somebody_who_isnt_here_any_more(self):
        self.bash("rm -r /home/miku")
        self.go(0, 0, [])
        self.assertNotIn("Backups of miku's computer", self.offered())
        self.assertIn("first make an account called miku", self.words)


if __name__ == "__main__":
    unittest.main()

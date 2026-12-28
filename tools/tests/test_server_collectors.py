"""Tests for what feeds the Server's dashboard: the programs in
payload/editions/server/ha-dashboard/collectors, and configuration-snippet.yaml, which
reads what they make.

    python3 -I tools/tests/test_server_collectors.py -v

They run as they are, on a machine whose fail2ban, AIDE and so on say what
pretend_server.py has them say.
"""
import http.server
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pretend_server import (BUSY, COLLECTORS, LATELY, QUIET, REPO, SOON, Server, ban, blocked, entity, firewall, jail,
                            sensors, settings, systemd_time)

SECURITY = REPO / "payload/common/lib/security.sh"
BACKUP = REPO / "payload/editions/server/backup/khione-backup-run"
sys.dont_write_bytecode = True


def watch(server, *packages):
    """The installer notes which AUR packages to watch, and who builds them."""
    subprocess.run(["bash", "-euo", "pipefail", "-c", """
        sudo() { case "$1" in tee) cat > "$conf" ;; esac; }
        conf="$1"; source "$2"
        configure_aur_updates sam "${@:3}" """, "bash", str(server.root / "etc/khione/aur.conf"), str(SECURITY), *packages],
        capture_output=True, text=True, check=True)


class Case(unittest.TestCase):
    def server(self, says, **more):
        server = Server({**says, **more})
        self.addCleanup(server.__exit__)
        return server


class Collectors(Case):
    def data(self, name, says, **more):
        server = self.server(says, **more)
        server.run(f"khione-{name}")
        return server.snapshot(name)

    def test_updates_and_known_holes(self):
        data = self.data("system", BUSY)
        self.assertEqual((data["updates"], data["security_updates"]), (3, 2))
        self.assertEqual(data["security_detail"][0],
                         {"package": "openssl, lib32-openssl", "severity": "High", "type": "multiple issues", "cve": "CVE-2026-1111"})
        self.assertEqual((data["security_detail"][1]["package"], data["security_detail"][1]["cve"]), ("vim", None))
        self.assertEqual(data["kernel"], os.uname().release)
        self.assertGreaterEqual(data["swap_total_gb"], data["swap_used_gb"])
        self.assertRegex(data["uptime"], r"^\d+d \d+h \d+m$")

    def test_no_updates(self):
        data = self.data("system", QUIET)
        self.assertEqual((data["updates"], data["security_updates"], data["security_detail"]), (0, 0, []))

    def test_arch_audit_with_no_connection(self):
        data = self.data("system", {**QUIET, "arch-audit --upgradable --json": ["", 1]})
        self.assertEqual(data["security_updates"], 0)

    def test_disks(self):
        rows = self.data("disks", BUSY)["disks"]
        self.assertEqual([Path(row["path"]).name for row in rows], ["one", "the second"])  # each disk once, no made-up ones
        self.assertEqual(rows[0]["smart"], {"healthy": True, "disk_count": 1, "healthy_count": 1})
        for row in rows:
            self.assertTrue(0 <= row["percent"] <= 100 and 0 < row["used_gb"] <= row["total_gb"], row)

    def test_a_failing_disk_in_an_array(self):
        rows = self.data("disks", {
            **BUSY, "findmnt -no SOURCE *": "/dev/md0\n",
            "lsblk -P -o NAME,TYPE -s /dev/md0": 'NAME="md0" TYPE="raid1"\nNAME="sda" TYPE="disk"\nNAME="sdb" TYPE="disk"\n',
            "smartctl -H /dev/sda": ["SMART overall-health self-assessment test result: FAILED!\nDrive failure expected\n", 8]})["disks"]
        self.assertEqual(rows[0]["smart"], {"healthy": False, "disk_count": 2, "healthy_count": 1})

    def array(self, kernel, says=BUSY):
        """What the dashboard gets about a disk that's an array, when the kernel's files on it say this."""
        server = self.server({
            **says, "findmnt -no SOURCE *": "/dev/md0\n",
            "lsblk -P -o NAME,TYPE -s /dev/md0": 'NAME="md0" TYPE="raid10"\nNAME="sdb1" TYPE="part"\nNAME="sdb" TYPE="disk"\n'})
        for name, text in kernel.items():
            file = server.root / "sys/block/md0/md" / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text + "\n")
        server.run("khione-disks")
        return server.snapshot("disks")["disks"][0]["array"]

    def test_an_array(self):
        whole = {"raid_disks": "4", "degraded": "0", "sync_action": "idle", "sync_completed": "none"}
        self.assertEqual(self.array(whole), {"drives": 4, "missing": 0, "rebuilt": None})
        # Its monthly check of itself isn't a rebuild.
        self.assertEqual(self.array({**whole, "sync_action": "check", "sync_completed": "10 / 100"})["rebuilt"], None)

    def test_an_array_with_a_drive_missing(self):
        gone = {"raid_disks": "4", "degraded": "1", "sync_action": "idle", "sync_completed": "none"}
        self.assertEqual(self.array(gone), {"drives": 4, "missing": 1, "rebuilt": None})
        rebuilding = {**gone, "sync_action": "recover", "sync_completed": "4300 / 10000"}
        self.assertEqual(self.array(rebuilding), {"drives": 4, "missing": 1, "rebuilt": 43})
        self.assertEqual(self.array({**rebuilding, "sync_completed": "delayed"})["rebuilt"], 0)
        # Drives that don't report their health don't hide it.
        self.assertEqual(self.array(gone, QUIET)["missing"], 1)

    def test_an_array_that_cant_miss_a_drive(self):
        """RAID 0 has no spare copy, so the kernel doesn't count: it just stops."""
        self.assertIsNone(self.array({"raid_disks": "2"}))
        self.assertIsNone(self.data("disks", BUSY)["disks"][0]["array"])  # not an array at all

    def test_disks_that_dont_say(self):
        """USB cases and virtual disks: not being able to ask isn't bad news."""
        for row in self.data("disks", QUIET)["disks"]:
            self.assertIsNone(row["smart"])
        said = "SMART Health Status: OK\n"
        self.assertTrue(self.data("disks", {**QUIET, "smartctl -H /dev/sdb": said})["disks"][0]["smart"]["healthy"])

    def test_temperatures(self):
        self.assertEqual(self.data("temps", BUSY)["temps"], [
            {"name": "CPU", "c": 86, "hot": True}, {"name": "NVME", "c": 41, "hot": False}, {"name": "DISKS", "c": 38, "hot": False}])

    def test_security_when_a_lot_is_happening(self):
        server = self.server(BUSY)
        server.bans(("cockpit", "1.1.1.1", LATELY - 99), ("sshd", "203.0.113.7", LATELY))
        server.run("khione-security")
        data = server.snapshot("security")
        self.assertEqual(data["ban_list"], [{"jail": "sshd", "ip": "203.0.113.7"}, {"jail": "sshd", "ip": "2001:db8::7"}])
        self.assertEqual((data["banned_ips"], data["last_ban_jail"], data["last_ban_time"]), (2, "sshd", LATELY))
        self.assertEqual((data["crowdsec_decisions"], data["crowdsec_decision_log"][0]),
                         (2, {"ip": "198.51.100.4", "scenario": "crowdsecurity/ssh-bf", "duration": "3h59m", "scope": "Ip"}))
        self.assertEqual((data["aide_status"], data["aide_last_run"], data["aide_next_run"]), ("changes_detected", LATELY, SOON))
        self.assertEqual(data["aide_diff"][1:], ["f++++: /etc/new<b>", "f>..: /etc/passwd"])
        self.assertEqual((data["ufw_rules"], data["active_sessions"]), (2, 2))
        self.assertAlmostEqual(data["checked_at"], time.time(), delta=60)
        self.assertEqual(len(data["auditd_recent"]), 1)
        for on in ("fail2ban_active", "crowdsec_active", "auditd_active", "auditd_immutable", "quad9_active"):
            self.assertIs(data[on], True, on)

    def test_security_on_a_new_server(self):
        data = self.data("security", QUIET)
        self.assertEqual((data["banned_ips"], data["ban_list"], data["crowdsec_decisions"], data["last_ban_time"]), (0, [], 0, None))
        self.assertEqual((data["aide_status"], data["aide_last_run"], data["aide_diff"]), ("not_yet_run", None, []))
        self.assertEqual((data["auditd_active"], data["auditd_immutable"], data["active_sessions"]), (True, False, 0))

    def test_aide_that_couldnt_check_isnt_a_change(self):
        for code, status in {0: "clean", 1: "changes_detected", 7: "changes_detected", 14: "failed", 18: "failed"}.items():
            with self.subTest(code):
                data = self.data("security", {**BUSY, "systemctl show aidecheck.service -p ExecMainStatus --value": f"{code}\n"})
                self.assertEqual((data["aide_status"], bool(data["aide_diff"])), (status, code > 0))

    def test_security_when_everything_is_down(self):
        down = {key: value for key, value in QUIET.items() if not key.startswith("systemctl is-active")}
        data = self.data("security", {
            **down, "systemctl is-active *": ["", 3], "fail2ban-client status": ["ERROR  Failed to access socket\n", 255],
            "cscli decisions list -o json": ["", 1], "ufw status numbered": "Status: inactive\n"})
        for on in ("fail2ban_active", "crowdsec_active", "auditd_active"):
            self.assertIs(data[on], False, on)
        self.assertEqual((data["banned_ips"], data["crowdsec_decisions"], data["ufw_rules"]), (0, 0, 0))

    def test_times_come_out_right_in_any_timezone(self):
        for zone in ("Europe/London", "Europe/Paris", "America/New_York", "Asia/Tokyo", "Australia/Sydney", "Asia/Kolkata"):
            with self.subTest(zone), mock.patch.dict(os.environ, TZ=zone):
                time.tzset()
                try:
                    july = 1783990800
                    data = self.data("security", {
                        **QUIET, "systemctl show aidecheck.service -p ExecMainExitTimestamp --value": systemd_time(july),
                        "systemctl show aidecheck.timer -p NextElapseUSecRealtime --value": systemd_time(july + 86400)})
                    self.assertEqual((data["aide_status"], data["aide_last_run"], data["aide_next_run"]), ("clean", july, july + 86400))
                finally:
                    os.environ.pop("TZ")
                    time.tzset()

    def test_a_flood_of_bans(self):
        """More than fits in one argument to a program."""
        many = [f"198.18.{n // 250}.{n % 250}" for n in range(9000)]
        data = self.data("security", {**BUSY, "fail2ban-client status sshd": jail("sshd", *many),
                                      "cscli decisions list -o json": json.dumps([ban(ip, "crowdsecurity/ssh-bf") for ip in many])})
        self.assertEqual((data["banned_ips"], len(data["ban_list"]), data["crowdsec_decisions"]), (9000, 9000, 9000))

    def test_connections_going_out(self):
        data = self.data("netwatch", BUSY)
        self.assertEqual([(row["process"], row["remote_ip"], row["remote_port"]) for row in data["unusual_detail"]],
                         [("miner", "203.0.113.9", 3333), ("jellyfin", "9.9.9.10", 60000), ("?", "[2001:db8::99]", 4444)])
        self.assertEqual(data["unusual_outbound"], 3)
        self.assertEqual(self.data("netwatch", QUIET), {"unusual_outbound": 0, "unusual_detail": []})

    def test_patching(self):
        server = self.server(BUSY)
        news = [{"title": f"News {n}", "link": f"https://archlinux.org/{n}/", "pubDate": "x"} for n in range(5)]
        server.snapshot("rss_archlinux", {"articles": news})
        server.snapshot("aur", {"updates": ["crowdsec"]})
        server.run("khione-patching")
        self.assertEqual(server.snapshot("patching"), {
            "last_sync": LATELY, "next_run": SOON, "news_unread": 2, "aur_updates": 1, "aur_update_packages": ["crowdsec"],
            "khione_version": "4.0.0", "khione_new": "4.0.2", "restart_needed": True,
            "news_unread_items": [{"title": f"News {n}", "link": f"https://archlinux.org/{n}/"} for n in range(2)]})

    def test_patching_on_a_new_server(self):
        self.assertEqual(self.data("patching", QUIET), {
            "last_sync": None, "next_run": SOON, "news_unread": 0, "news_unread_items": [], "aur_updates": 0, "aur_update_packages": [],
            "khione_version": "4.0.0", "khione_new": None, "restart_needed": False})

    def test_patching_when_khiones_own_part_breaks(self):
        data = self.data("patching", {**QUIET, "khione-update known": ["", 1]})
        self.assertEqual((data["khione_version"], data["khione_new"], data["restart_needed"], data["next_run"]), (None, None, False, SOON))


class Publishing(Case):
    """What everything here hands its numbers to."""

    def published(self, name, text):
        server = getattr(self, "at", None) or self.server({})
        self.at = server
        return subprocess.run([server.root / "usr/local/bin/khione-publish", name], input=text, capture_output=True, text=True)

    def test_it_replaces_what_was_there(self):
        for text in ('{"a": 1}', '{"a": 2}'):
            self.assertEqual(self.published("disks", text).returncode, 0)
        self.assertEqual(self.at.snapshot("disks"), {"a": 2})
        files = list((self.at.root / "var/lib/hass/snapshots").iterdir())
        self.assertEqual([(path.name, path.stat().st_mode & 0o777) for path in files], [("disks.json", 0o644)])

    def test_what_isnt_json_is_turned_away(self):
        self.published("disks", '{"a": 1}')
        for text in ("", "Traceback", '{"a": '):
            out = self.published("disks", text)
            self.assertEqual(out.returncode, 1)
            self.assertIn("nothing new for disks", out.stderr)
        self.assertEqual(self.at.snapshot("disks"), {"a": 1})
        self.assertEqual(self.published("../../../etc/passwd", "{}").returncode, 1)

    def test_a_link_isnt_followed(self):
        """Home Assistant's container can write in that folder, and this is root."""
        self.published("disks", "{}")
        folder = self.at.root / "var/lib/hass/snapshots"
        elsewhere = self.at.root / "etc/passwd"
        elsewhere.write_text("root")
        for name in ("disks.json", "disks.json.tmp"):
            (folder / name).unlink(missing_ok=True)
            (folder / name).symlink_to(elsewhere)
        self.assertEqual(self.published("disks", '{"a": 1}').returncode, 0)
        self.assertEqual((elsewhere.read_text(), self.at.snapshot("disks")), ("root", {"a": 1}))
        self.assertFalse((folder / "disks.json").is_symlink())

    def test_nothing_goes_round_it(self):
        for path in (*filter(Path.is_file, COLLECTORS.iterdir()), BACKUP):
            self.assertNotRegex(path.read_text(), r"""(out|OUT|SNAPSHOT|\.json)["} +]*\.tmp""", path.name)


class Noise(Case):
    ASKED = "journalctl -k -g UFW BLOCK *"

    def test_what_was_blocked(self):
        server = self.server(BUSY)
        server.run("khione-netnoise")
        events = server.snapshot("netnoise")["events"]
        self.assertEqual([(e["src_ip"], e["dst_port"], e["guess"], e["guess_confidence"]) for e in events], [
            ("203.0.113.52", None, "unclassified probe", "low"),
            ("203.0.113.51", 31337, "unclassified probe", "low"),
            ("198.51.100.5", 8080, "crowdsecurity/CVE-2026-1 (CrowdSec-classified)", "crowdsec"),
            ("198.51.100.4", 22, "SSH brute-force attempt", "crowdsec"),
            ("203.0.113.50", 22, "SSH scan", "low"),
            ("192.168.1.1", 1900, "local network broadcast, not a threat", "low")])

    def test_it_remembers_and_doesnt_repeat(self):
        server = self.server(BUSY)
        server.run("khione-netnoise")
        first = server.snapshot("netnoise")["events"]
        server.says[self.ASKED] = blocked("203.0.113.51", 31337, 0) + "\nnot json\n" + BUSY[self.ASKED]
        server.run("khione-netnoise")
        self.assertEqual(server.snapshot("netnoise")["events"][1:], first)
        since = [call.split("--since=@")[1].split()[0] for call in server.calls() if "UFW BLOCK" in call]
        self.assertLess(int(since[0]), int(time.time()) - 55)
        self.assertGreaterEqual(int(since[1]), int(since[0]) + 60)

    def test_a_noisy_router_doesnt_push_out_the_rest(self):
        server = self.server(BUSY)
        server.says[self.ASKED] = "\n".join([blocked("203.0.113.50", 22, 3000)]
                                            + [blocked("192.168.1.1", 1900, n, "UDP") for n in range(2500)])
        server.run("khione-netnoise")
        events = server.snapshot("netnoise")["events"]
        self.assertEqual((len(events), events[-1]["src_ip"]), (101, "203.0.113.50"))

    def test_a_broken_file_is_replaced(self):
        server = self.server(QUIET)
        server.snapshot("netnoise", {})
        (server.root / "var/lib/hass/snapshots/netnoise.json").write_text('{"events": [{"ti')
        server.run("khione-netnoise")
        self.assertEqual(server.snapshot("netnoise")["events"], [])

    def refused(self, server, *counted):
        server.says.update(firewall(*counted) if counted else {})
        server.run("khione-netnoise")
        refused = server.snapshot("netnoise")["refused"]
        self.assertAlmostEqual(refused["since"], time.time(), delta=60)
        return refused["day"], refused["total"]

    def test_how_many_were_refused(self):
        """The log leaves most of them out, so it's the firewall's own count."""
        server = self.server(BUSY)
        self.assertEqual(self.refused(server, 1200, 30, 4), (0, 0), "it starts now")
        self.assertEqual(self.refused(server, 1200, 30, 4), (0, 0))
        self.assertEqual(self.refused(server, 1700, 31, 6), (503, 503))
        self.assertEqual(self.refused(server, 90, 0, 0), (593, 593), "it counts from nothing again after a restart")
        self.assertEqual(self.refused(server, 90, 32, 0), (625, 625))

    def test_only_the_last_day_is_shown(self):
        server = self.server(BUSY)
        self.refused(server, 0)
        self.refused(server, 100)
        state = server.root / "var/lib/khione-netnoise/refused.json"
        kept = json.loads(state.read_text())
        (hour, count), = kept["hours"].items()
        kept["hours"] = {str(int(hour) - 23): 5, str(int(hour) - 30): 7, hour: count}
        state.write_text(json.dumps({**kept, "total": 112}))
        self.assertEqual(self.refused(server, 103), (108, 115))
        self.assertEqual(len(json.loads(state.read_text())["hours"]), 2)

    def test_a_broken_count_starts_again(self):
        server = self.server(BUSY)
        self.refused(server, 50)
        (server.root / "var/lib/khione-netnoise/refused.json").write_text('{"hours": {"1')
        self.assertEqual(self.refused(server, 60), (0, 0))
        self.assertEqual(self.refused(server, 61), (1, 1))

    def test_with_the_firewall_off(self):
        server = self.server(BUSY)
        self.refused(server, 50)
        for family in ("iptables", "ip6tables"):
            server.says[f"{family}-save -c -t filter"] = ["", 1]
        self.assertEqual(self.refused(server), (0, 0))


class News(Case):
    FEED = """<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel><title>All of it</title>%s</channel></rss>"""
    ITEM = "<item><title> Story %d &amp; more </title><link>https://example.org/%d</link><pubDate>Sun, 27 Dec 2026 01:00:00 GMT</pubDate></item>"

    def setUp(self):
        case, self.feeds = self, {}

        class Feeds(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = case.feeds.get(self.path)
                self.send_response(200 if body else 404)
                self.end_headers()
                self.wfile.write((body or "").encode())

            def log_message(self, *args):
                pass
        web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Feeds)
        threading.Thread(target=web.serve_forever, daemon=True).start()
        self.addCleanup(web.server_close)
        self.addCleanup(web.shutdown)
        self.web = f"http://127.0.0.1:{web.server_port}"
        self.instead = {"https://feeds.bbci.co.uk/news/uk/rss.xml": self.web + "/bbc", "https://archlinux.org/feeds/news/": self.web + "/arch"}

    def test_the_newest_ten(self):
        self.feeds["/bbc"] = self.FEED % ("<item><title>No link</title></item>" + "".join(self.ITEM % (n, n) for n in range(30)))
        self.feeds["/arch"] = self.FEED % (self.ITEM % (1, 1))
        server = self.server({})
        server.run("ha-rss", instead=self.instead)
        stories = server.snapshot("rss_bbc")["articles"]
        self.assertEqual((len(stories), stories[0]), (10, {
            "title": "Story 0 & more", "link": "https://example.org/0", "pubDate": "Sun, 27 Dec 2026 01:00:00 GMT"}))
        self.assertEqual(len(server.snapshot("rss_archlinux")["articles"]), 1)
        self.assertFalse((server.root / "var/lib/hass/snapshots/rss_local.json").exists())

    def test_your_own_feed(self):
        self.feeds["/here"] = self.FEED % (self.ITEM % (5, 5))
        server = self.server({})
        (server.root / "etc/khione/local-news").write_text(self.web + "/here\n")
        server.run("ha-rss", instead=self.instead)
        self.assertEqual(server.snapshot("rss_local")["articles"][0]["title"], "Story 5 & more")

    def test_a_feed_that_fails_keeps_what_was_there(self):
        self.feeds["/arch"] = "<html>Sorry"
        server = self.server({})
        for name in ("rss_bbc", "rss_archlinux"):
            server.snapshot(name, {"articles": ["old"]})
        server.run("ha-rss", instead=self.instead)
        for name in ("rss_bbc", "rss_archlinux"):
            self.assertEqual(server.snapshot(name), {"articles": ["old"]})


class Backup(Case):
    SAYS = {"systemd-cat *": "", "install *": "", "pacman -Qqe": "vim\n", "pacman -Qqm": "yay\n", "testparm *": "[global]\n",
            "restic *": '{"message_type": "status"}\n{"snapshot_id": "abc", "files_new": 2, "files_changed": 1, "data_added": 3400000}\n'}

    # As the real one was seen to do: a run that's cut off leaves a lock, and what gets past that differs.
    RESTIC = """#!/bin/bash
        echo "restic $*" >> {0}/calls
        case "$*" in
          *" unlock") rm -f {0}/lock ;;
          *" forget "*) [[ ! -e {0}/lock ]] || exit 11 ;;
          *" backup "*) [[ "$(cat {0}/lock 2>/dev/null)" != exclusive ]] || exit 11
                        echo '{{"snapshot_id": "abc"}}' ;;
          *) echo '[]' ;;
        esac"""

    def back_up(self, set_up=True, token=None, curl_ends=0, curl_does="", lock=None, **says):
        server = self.server({**self.SAYS, **says})
        if lock:
            del server.says["restic *"]
            (server.root / "lock").write_text(lock)
            (server.root / "bin/restic").write_text(self.RESTIC.format(server.root))
            (server.root / "bin/restic").chmod(0o755)
        conf = server.root / "etc/khione-backup"
        conf.mkdir()
        if set_up:
            (conf / "repo.env").write_text("RESTIC_REPOSITORY=sftp:somewhere\n")
            (conf / "restic-password").write_text("x\n")
        if token:
            (conf / "ha-token").write_text(token + "\n")
        (server.root / "bin/curl").write_text(f"""#!/bin/bash
            echo "curl $*" >> {server.root}/calls
            while (($#)); do [[ "$1" == @* ]] && cat "${{1#@}}" >> {server.root}/header; shift; done
            cd {server.root}/var/lib/hass; {curl_does}
            exit {curl_ends}""")
        (server.root / "bin/curl").chmod(0o755)
        self.ended = server.run(BACKUP, check=False).returncode
        return server

    def test_it_says_how_it_went(self):
        got = self.back_up().snapshot("backup")
        self.assertEqual((self.ended, got["success"], got["snapshot_id"], got["data_added_mb"]), (0, True, "abc", 3.4))
        got = self.back_up(**{"restic *": ["", 1]}).snapshot("backup")
        self.assertEqual((self.ended, got["configured"], got["success"]), (1, True, False))

    def test_before_its_set_up(self):
        got = self.back_up(set_up=False).snapshot("backup")
        self.assertEqual((self.ended, got["configured"], got["success"]), (1, False, False))

    def test_home_assistants_key_isnt_for_everybody_to_see(self):
        """Anybody signed in can read what a program was started with."""
        server = self.back_up(token="s3cret")
        self.assertEqual((server.root / "header").read_text(), "Authorization: Bearer s3cret\n")
        self.assertNotIn("s3cret", "\n".join(server.calls()))
        self.assertEqual(self.ended, 0)

    def test_the_rest_is_backed_up_when_home_assistant_says_no(self):
        server = self.back_up(token="old", curl_ends=22)
        self.assertEqual(self.ended, 0)
        self.assertTrue(any(call.startswith("curl -sSf ") for call in server.calls()), "without -f, a no counts as a yes")

    def test_one_that_was_cut_off_doesnt_get_in_the_way_of_the_next(self):
        for lock in ("shared", "exclusive"):  # during the backup itself, and while old ones were cleared away
            with self.subTest(lock):
                got = self.back_up(lock=lock).snapshot("backup")
                self.assertEqual((self.ended, got["success"], got["snapshot_id"]), (0, True, "abc"))

    def test_home_assistants_own_backups_dont_pile_up(self):
        makes = "mkdir -p backups; touch backups/mine.tar -d yesterday; echo $RANDOM > backups/asked-$(date +%s%N).tar"
        server = self.back_up(token="x", curl_does=makes)
        backups, kept = server.root / "var/lib/hass/backups", server.root / "var/lib/khione-backup/home-assistant"
        first, = kept.iterdir()
        self.assertEqual(kept.stat().st_mode & 0o777, 0o700)
        server.run(BACKUP)
        second, = kept.iterdir()
        self.assertNotEqual(first, second)
        self.assertEqual([path.name for path in backups.iterdir()], ["mine.tar"], "somebody made that one")
        (server.root / "bin/curl").write_text("#!/bin/bash\nexit 22\n")
        server.run(BACKUP)
        self.assertEqual([*kept.iterdir()], [second], "better an old one than none")

    def test_it_has_all_there_is_to_put_back(self):
        call = next(call for call in self.back_up().calls() if " backup " in call)
        for folder in ("etc", "var/lib/khione-backup", "var/lib/immich/library", "var/lib/hass", "var/lib/jellyfin", "var/lib/samba"):
            self.assertRegex(call, rf"/{folder} ")

    def test_so_do_the_backups_of_other_computers(self):
        server = self.back_up()
        sent = server.root / "home/miku/.local/share/khione-backups"
        sent.mkdir(parents=True)
        elsewhere = server.root / "home/mallory/.local/share/khione-backups"
        elsewhere.parent.mkdir(parents=True)
        elsewhere.symlink_to("/etc")
        server.run(BACKUP)
        call = [call for call in server.calls() if " backup " in call][-1]
        self.assertIn(f" {sent} ", call)
        self.assertNotIn("mallory", call)


class Buttons(Case):
    UPDATE = {"systemctl start --wait khione-auto-update.service": "", "systemctl status khione-auto-update.service --no-pager -l": "all <b>fine\n",
              "systemctl show khione-auto-update.service -p Result --value": "success\n"}
    AIDE = {"aide --update": ["", 5], "systemctl start --wait aidecheck.service": "",
            "systemctl show aidecheck.service -p ExecMainStatus --value": "0\n"}

    def pressed(self, name, says, age=0, script=None):
        server = self.server(says)
        trigger = server.press(name, age)
        out = server.run(script or f"khione-action-{name}", check=False)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertFalse(trigger.exists(), "it would run again")
        return server

    def result(self, server, action):
        data = server.snapshot("khione_actions")
        self.assertEqual(data["action"], action)
        self.assertGreaterEqual(data["finished_at"], data["started_at"])
        self.assertAlmostEqual(data["started_at"], time.time(), delta=60)
        return data["success"], data["output_tail"]

    def test_update(self):
        self.assertEqual(self.result(self.pressed("update-official", self.UPDATE), "update_official"), (True, "all <b>fine"))
        fails = {**self.UPDATE, "systemctl start --wait khione-auto-update.service": ["Job failed.\n", 1],
                 "systemctl show khione-auto-update.service -p Result --value": "exit-code\n"}
        success, said = self.result(self.pressed("update-official", fails), "update_official")
        self.assertFalse(success)
        self.assertIn("Job failed.", said)

    def test_update_doesnt_wait_a_week_after_one_was_undone(self):
        server = self.server(self.UPDATE)
        waits = server.root / "var/lib/khione/arch-waits"
        waits.parent.mkdir()
        waits.touch()
        server.press("update-official")
        server.run("khione-action-update-official")
        self.assertFalse(waits.exists())

    def test_accept_changes(self):
        server = self.server(self.AIDE)
        server.press("aide-accept")
        (server.root / "var/lib/aide/aide.db.gz").write_text("old")
        # aide itself writes the new one
        copy = server.copy(COLLECTORS / "khione-action-aide-accept").read_text().replace(
            "\naide --update\n", f"\naide --update; aide_rc=$?; echo new > {server.root}/var/lib/aide/aide.db.new.gz; (exit $aide_rc)\n")
        server.run(copy)
        success, said = self.result(server, "aide_accept")
        self.assertTrue(success, said)
        self.assertEqual((server.root / "var/lib/aide/aide.db.gz").read_text(), "new\n")
        self.assertIn("systemctl start --wait aidecheck.service", server.calls())

    def test_accepting_when_aide_fails_keeps_the_old_baseline(self):
        server = self.server({**self.AIDE, "aide --update": ["", 17]})
        server.press("aide-accept")
        (server.root / "var/lib/aide/aide.db.gz").write_text("old")
        (server.root / "var/lib/aide/aide.db.new.gz").write_text("left over from last month")
        server.run("khione-action-aide-accept")
        success, said = self.result(server, "aide_accept")
        self.assertFalse(success)
        self.assertIn("nothing was accepted", said)
        self.assertEqual((server.root / "var/lib/aide/aide.db.gz").read_text(), "old")

    def test_shut_down(self):
        self.assertEqual(self.pressed("shutdown", {"systemctl poweroff": ""}).calls(), ["systemctl poweroff"])

    def test_an_old_press_does_nothing(self):
        for name in ("update-official", "aide-accept", "shutdown"):
            with self.subTest(name):
                self.assertEqual(self.pressed(name, {}, age=600).calls(), [])
        with self.subTest("nobody pressed anything"):
            server = self.server({})
            server.run("khione-action-shutdown")
            self.assertEqual(server.calls(), [])

    def test_the_aur_check(self):
        for says, updates, warned in (
                ("crowdsec 1.7.3-1 -> 1.7.4-1\ncrowdsec-other 1 -> 2\n", ["crowdsec"], "<4>The AUR has a newer crowdsec: 1.7.3-1 -> 1.7.4-1\n"),
                ("crowdsec-other 1 -> 2\n", [], ""), (["", 1], [], "")):
            server = self.server({"sudo -u sam yay -Qua": says, "yay": ""})
            watch(server, "crowdsec", "crowdsec-firewall-bouncer-nftables")
            self.assertEqual(server.run("khione-aur-check").stdout, warned)
            self.assertEqual(server.snapshot("aur"), {"updates": updates})

    def test_an_edition_that_watches_nothing(self):
        server = self.server({})
        watch(server)
        self.assertFalse((server.root / "etc/khione/aur.conf").exists())


# A computer with packages on it, Arch's shop and the AUR, for the button that updates from the AUR.
# `world.json` says what's where; what's asked of it is written down in `calls`.
AUR_WORLD = """#!/usr/bin/python3 -I
import json, os, re, sys
root, name, args = os.path.dirname(os.path.dirname(os.path.abspath(sys.argv[0]))), os.path.basename(sys.argv[0]), sys.argv[1:]
world = json.load(open(root + "/world.json"))
have, arch, aur = world["have"], world["arch"], world["aur"]
if name != "sudo":
    open(root + "/calls", "a").write(" ".join([name, *args]) + "\\n")
def end(text="", code=0):
    json.dump(world, open(root + "/world.json", "w"))
    print(text, end="\\n" if text else "")
    sys.exit(code)
def add(package):
    have.append(package)
    for need in arch[package]:
        need in have or add(need)
named = args[args.index("--") + 1:] if "--" in args else args[1:]
if name == "sudo":  # -u sam, and the rest
    os.execvp(args[2], args[2:])
elif name == "systemctl":
    if args[0] == "start":
        world["updated"] = world["news"] == ""
    end(world["news"] if args[0] == "status" else ("success" if world.get("updated") else "exit-code") if args[0] == "show" else "")
elif name == "yay":
    end("\\n".join(f"{package} 1-1 -> 2-1 [3d]" for package in world["pending"]))
elif name == "git":
    base, folder = re.search(r"org/(.*)\\.git", " ".join(args))[1], args[-1]
    os.makedirs(folder)
    open(folder + "/.SRCINFO", "w").write(aur[base]["srcinfo"])
    open(folder + "/base", "w").write(base)
elif name == "makepkg":
    built = aur[open("base").read()]
    missing = [need for need in built["needs"] if need not in have]
    if missing:
        end("==> Missing dependencies:\\n  -> " + ", ".join(missing), 8)
    for package in built["makes"]:
        open(package + "-2-1-any.pkg.tar.zst", "w").close()
elif args[0] == "-Q":
    end(f"{args[1]} 1-1") if args[1] in have else end(code=1)
elif args[0] == "-Qq":
    end("\\n".join(sorted(have))) if not named else end(code=0 if named[0] in have else 1)
elif args[0] == "-Qqp":
    end(os.path.basename(args[1]).removesuffix("-2-1-any.pkg.tar.zst"))
elif args[0] == "-T":
    missing = [need for need in named if re.split("[<>=]", need)[0] not in have]
    end("\\n".join(missing), 127 if missing else 0)
elif args[0] == "-S":
    named = [re.split("[<>=]", need)[0] for need in named]
    for need in named:
        need in arch or end("error: target not found: " + need, 1)
    for need in named:
        add(need)
    end()
elif args[0] == "-U":
    files = [arg for arg in args if arg.endswith(".zst")]
    world["pending"] = [package for package in world["pending"] if not any(f"/{package}-2-1" in file for file in files)]
    end()
elif args[0] == "-Rnu":
    for package in named:
        if package not in world["used"]:
            have.remove(package)
    end()
else:
    end("what?", 99)
"""


class UpdateFromTheAur(Case):
    """The button on the Security page."""
    SRCINFO = ("pkgbase = bouncer\n\tpkgver = 2\n\tmakedepends = go\n\tcheckdepends_x86_64 = tester>=2\n\tdepends = glibc\n"
               "\toptdepends = pretty: colours\n\npkgname = bouncer-nftables\n\tdepends = nftables\n\npkgname = bouncer-iptables\n\tdepends = iptables\n")

    def pressed(self, age=0, **world):
        server = self.server({"chown sam: *": ""})
        watch(server, "bouncer-nftables")
        (server.root / "world").write_text(AUR_WORLD)
        (server.root / "world").chmod(0o755)
        for program in ("sudo", "systemctl", "yay", "git", "makepkg", "pacman"):
            (server.root / "bin" / program).symlink_to("../world")
        (server.root / "bin/world").symlink_to("../world")
        self.world = server.root / "world.json"
        self.world.write_text(json.dumps({
            "have": ["glibc", "bouncer-nftables", "kgamma", "yay"], "arch": {"go": ["go-tools"], "go-tools": [], "tester": [], "glibc": []},
            "used": [], "news": "", "pending": ["bouncer-nftables"],
            "aur": {"bouncer": {"srcinfo": self.SRCINFO, "needs": ["go", "tester", "glibc"], "makes": ["bouncer-nftables", "bouncer-iptables"]},
                    "yay": {"srcinfo": "pkgbase = yay\n\npkgname = yay\n", "needs": [], "makes": ["yay", "yay-debug"]}}, **world}))
        for package, base, checked in (("bouncer-nftables", "bouncer", "none"), ("kgamma", "kgamma", "pgp"), ("yay", "yay", "none")):
            record = server.root / f"var/lib/pacman/local/{package}-1-1/desc"
            record.parent.mkdir(parents=True)
            record.write_text(f"%NAME%\n{package}\n\n%BASE%\n{base}\n\n%VALIDATION%\n{checked}\n\n")
        for program in ("khione-aur-check", "khione-patching"):
            (server.root / "bin" / program).write_text(f"#!/bin/bash\necho {program} >> {server.root}/calls\n")
            (server.root / "bin" / program).chmod(0o755)
        trigger = server.press("update-aur", age)
        out = server.run("khione-action-update-aur", check=False)
        self.assertEqual((out.returncode, out.stderr, trigger.exists()), (0, "", False))
        self.assertEqual(sorted(path.name for path in server.root.glob("tmp.*")), [], "it left something behind")
        return server

    def result(self, server):
        data = server.snapshot("khione_actions")
        self.assertEqual(data["action"], "update_aur")
        self.assertGreaterEqual(data["finished_at"], data["started_at"])
        self.assertAlmostEqual(data["started_at"], time.time(), delta=60)
        return data["success"], data["output_tail"]

    def have(self):
        return sorted(json.loads(self.world.read_text())["have"])

    def test_it_updates(self):
        server = self.pressed(pending=["bouncer-nftables", "yay"])
        self.assertEqual(self.result(server), (True, "bouncer: updated bouncer-nftables\nyay: updated yay"))
        calls = server.calls()
        self.assertLess(calls.index("systemctl start --wait khione-auto-update.service"),
                        next(n for n, call in enumerate(calls) if call.startswith("git clone")), "Arch's own go first")
        self.assertEqual(calls[-2:], ["khione-aur-check", "khione-patching"], "the page would still say there's an update")

    def test_what_it_takes_to_build_comes_and_goes(self):
        server = self.pressed()
        self.assertIn("pacman -S --asdeps --needed --noconfirm -- go tester>=2", server.calls())
        self.assertEqual(self.have(), ["bouncer-nftables", "glibc", "kgamma", "yay"])

    def test_what_the_new_version_uses_stays(self):
        self.pressed(used=["go"])
        self.assertEqual(self.have(), ["bouncer-nftables", "glibc", "go", "kgamma", "yay"])

    def test_nothing_is_added_when_nothing_is_missing(self):
        calls = self.pressed(pending=["yay"]).calls()
        self.assertEqual([call for call in calls if call.startswith(("pacman -S", "pacman -R"))], [])

    def test_something_arch_doesnt_have(self):
        server = self.pressed(arch={"go": []}, pending=["bouncer-nftables", "yay"])
        success, said = self.result(server)
        self.assertFalse(success)
        self.assertIn("bouncer: what it takes to build it couldn't be added\nerror: target not found: tester", said)
        self.assertIn("yay: updated yay", said, "one that fails doesn't stop the next")

    def test_a_build_that_fails(self):
        aur = {"bouncer": {"srcinfo": "pkgbase = bouncer\n", "needs": ["surprise"], "makes": []}}
        success, said = self.result(self.pressed(aur=aur))
        self.assertFalse(success)
        self.assertIn("bouncer: build FAILED\n==> Missing dependencies:\n  -> surprise", said)

    def test_what_arch_dropped_is_left_alone(self):
        """The AUR's package of that name is somebody else's."""
        server = self.pressed(pending=["kgamma"])
        success, said = self.result(server)
        self.assertTrue(success)
        self.assertRegex(said, "^Left alone: kgamma. .*\nThe AUR has nothing to update.$")
        self.assertEqual([call for call in server.calls() if call.startswith(("git", "systemctl", "pacman -U"))], [])

    def test_nothing_to_do(self):
        self.assertEqual(self.result(self.pressed(pending=[])), (True, "The AUR has nothing to update."))

    def test_when_archs_own_updates_dont_go_in(self):
        server = self.pressed(news="unread news items found!")
        success, said = self.result(server)
        self.assertFalse(success)
        self.assertRegex(said, "^unread news items found!\nArch's own updates go first, .* nothing from the AUR was updated.$")
        self.assertEqual([call for call in server.calls() if call.startswith(("git", "pacman -S", "pacman -U"))], [])

    def test_an_old_press_does_nothing(self):
        self.assertEqual(self.pressed(age=600).calls(), [])


class HomeAssistant(Case):
    def test_every_sensor_reads_a_collectors_file(self):
        """Each one's value, and each thing it's to keep, is something the collector writes."""
        server = self.server(BUSY)
        for script in ("system", "disks", "temps", "security", "netwatch", "patching", "netnoise"):
            server.run(f"khione-{script}")
        server.snapshot("rss_bbc", {"articles": [{"title": "x"}]})
        states = sensors(server)
        rows = {entity("sensor", row["sensor"]["name"]): row["sensor"] for row in settings()["command_line"] if "sensor" in row}
        for name in ("system", "disks", "temps", "security", "netwatch", "patching", "netnoise", "rss_bbc"):
            with self.subTest(name):
                got = states[f"sensor.khione_{name}"]
                self.assertTrue(got["state"].isdigit(), got["state"])
                self.assertEqual(set(got["attributes"]) - {"friendly_name"}, set(rows[f"sensor.khione_{name}"]["json_attributes"]))
        # The rest are written by programs with tests of their own, so: do they mention it?
        for name, script in {"downloads": "ha-dashboard/collectors/khione-downloads", "backup": "backup/khione-backup-run",
                             "container_updates": "ha-dashboard/collectors/khione-containers-update",
                             "khione_actions": "ha-dashboard/collectors/khione-action-common.sh"}.items():
            text = (REPO / "payload/editions/server" / script).read_text()
            sensor = rows["sensor." + ("" if name.startswith("khione_") else "khione_") + name]
            self.assertIn(f"/config/snapshots/{name}.json", sensor["command"])
            self.assertRegex(text, rf"""khione-publish(", ")? ?{name}\b""")
            for key in sensor["json_attributes"]:
                self.assertIn(f'"{key}"', text, f"{script} doesn't write {key}")

    def test_nothing_the_collectors_write_is_left_unread(self):
        server = self.server(BUSY)
        for script in ("system", "security", "netwatch", "patching"):
            server.run(f"khione-{script}")
            kept = next(row["sensor"]["json_attributes"] for row in settings()["command_line"]
                        if f"/{script}.json" in row.get("sensor", {}).get("command", ""))
            self.assertEqual(set(server.snapshot(script)) - set(kept), set(), script)

    def test_before_the_collectors_have_run(self):
        states = sensors(self.server(QUIET))
        self.assertEqual(states["sensor.khione_security"]["state"], "unknown")
        self.assertEqual(states["sensor.khione_rss_local"], {
            "state": "0", "attributes": {"articles": [], "friendly_name": "Khione RSS Local"}})

    def test_every_button_has_something_waiting_for_it(self):
        waiting = {}
        for path in COLLECTORS.glob("*.path"):
            line = next(line for line in path.read_text().splitlines() if line.startswith("PathExists="))
            waiting[Path(line.split("=")[1]).name] = path.name
        for service, command in settings()["shell_command"].items():
            trigger = command.removeprefix("touch /config/triggers/")
            self.assertIn(trigger, waiting, service)
            self.assertIn(f"/{trigger}", (COLLECTORS / waiting[trigger].removesuffix(".path")).read_text())

    def test_what_to_wear(self):
        for condition, temperature, wind, words, icon in (
                ("pouring", 15, 5, "Coat + umbrella — rain expected", "mdi:umbrella"),
                ("lightning-rainy", 12, 40, "Coat + umbrella — rain expected — windy, add a layer", "mdi:umbrella"),
                ("snowy", 0, 5, "Coat, scarf, boots — snow expected", "mdi:umbrella"),
                ("sunny", 1.6, 5, "Heavy coat, scarf, gloves (2°C)", "mdi:coat-rack"),
                ("cloudy", 6, 40, "Coat or heavy jacket (6°C) — windy, add a layer", "mdi:jacket"),
                ("cloudy", 13, 5, "Light jacket or jumper (13°C)", "mdi:tshirt-crew"),
                ("sunny", 27, 5, "T-shirt weather (27°C)", "mdi:tshirt-crew"),
                (None, None, None, "Light jacket or jumper (10°C)", "mdi:jacket")):
            weather = {"weather.home": {"state": condition, "attributes": {"temperature": temperature, "wind_speed": wind}}} if condition else {}
            got = sensors(self.server({}), weather)["sensor.khione_clothing_recommendation"]
            self.assertEqual(got["attributes"]["icon"], icon)
            self.assertEqual(" ".join(got["state"].split()), words)


if __name__ == "__main__":
    unittest.main()

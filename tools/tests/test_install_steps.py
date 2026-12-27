"""Tests for install steps in payload/common/lib/common.sh that once went wrong unnoticed on
a fresh install: the firewall that never came on, and AUR apps that were left out.

    python3 -I tools/tests/test_install_steps.py -v
"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMMON = REPO / "payload/common/lib/common.sh"
UFW_CONF = "# Set to yes to start on boot.\nENABLED=no\n\nLOGLEVEL=low\n"


class Steps(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.calls = self.folder / "calls"
        self.calls.touch()

    def bash(self, script, **env):
        result = subprocess.run(["/bin/bash", "-c", f'set -euo pipefail; source "{COMMON}"; {script}'],
                                capture_output=True, text=True,
                                env={"PATH": "/usr/bin:/bin", "CALLS": str(self.calls), **env})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout


class Firewall(Steps):
    # sudo runs only sed, and writes everything else down.
    STUBS = """
      sudo() { if [[ $1 == sed ]]; then "$@"; else echo "$*" >>"$CALLS"; fi; }
      ip() { :; }
      RULES=(); LAN=()
    """

    def configure(self, chroot, kernel=""):
        conf = self.folder / "ufw.conf"
        conf.write_text(UFW_CONF)
        self.bash(f"{self.STUBS} in_chroot() {{ {chroot}; }}; {kernel} configure_firewall RULES LAN",
                  KHIONE_UFW_CONF=str(conf))
        return conf.read_text()

    def test_an_install_from_the_iso_turns_it_on_for_the_first_boot(self):
        self.assertEqual(self.configure("true"), UFW_CONF.replace("=no", "=yes"))
        self.assertNotIn("enable", self.calls.read_text())  # would touch the installer's own kernel

    def test_so_does_one_whose_kernel_was_just_replaced(self):
        self.assertIn("ENABLED=yes", self.configure("false", "uname() { echo not-installed; };"))
        self.assertNotIn("enable", self.calls.read_text())

    @unittest.skipUnless(Path("/lib/modules", os.uname().release).is_dir(), "kernel was just updated")
    def test_on_a_running_system_ufw_does_it_itself(self):
        self.configure("false")
        self.assertIn("ufw --force enable", self.calls.read_text())

    def rules(self, ip):
        """Who may use a port that's only for the LAN, when `ip` gives these answers."""
        (self.folder / "ufw.conf").write_text(UFW_CONF)
        self.bash(f"""{self.STUBS} ip() {{ case "$*" in {ip} *) return 1 ;; esac; }}
                      in_chroot() {{ true; }}; RULES=(22/tcp); LAN=(80/tcp); configure_firewall RULES LAN 10.73.0.0/24""",
                  KHIONE_UFW_CONF=str(self.folder / "ufw.conf"))
        return [line.split(" from ")[1].split()[0] for line in self.calls.read_text().splitlines() if "port 80 " in line]

    def test_the_lans_rules_are_for_the_lan_and_the_vpn(self):
        self.assertEqual(self.rules("*default*) echo default via 192.168.7.1 dev eth0 ;; *'dev eth0'*) echo 192.168.7.0/24 proto kernel ;;"),
                         ["192.168.7.0/24", "10.73.0.0/24"])

    def test_without_a_network_they_are_for_private_addresses_not_everyone(self):
        self.assertEqual(self.rules(""), ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "10.73.0.0/24"])


class AurPackages(Steps):
    def install(self, failures):
        """failures: how many times each package fails before it works."""
        for name, count in failures.items():
            (self.folder / name).write_text(str(count))
        script = f"""
          sleep() {{ echo "sleep" >>"$CALLS"; }}
          sudo() {{
            local name="${{@: -1}}" left
            echo "$name" >>"$CALLS"
            left=$(<"{self.folder}/$name")
            echo $((left - 1)) >"{self.folder}/$name"
            ((left <= 0))
          }}
          PACKAGES=({' '.join(failures)}); install_aur_packages tester PACKAGES
        """
        return self.bash(script), self.calls.read_text().split()

    def test_nothing_is_repeated_when_all_goes_well(self):
        output, calls = self.install({"one": 0, "two": 0})
        self.assertEqual(calls, ["one", "two"])
        self.assertNotIn("AUR failures", output)

    def test_a_failed_one_gets_two_more_tries_after_the_rest(self):
        output, calls = self.install({"one": 2, "two": 0})
        self.assertEqual([call for call in calls if call != "sleep"], ["one", "two", "one", "one"])
        self.assertNotIn("AUR failures", output)

    def test_one_that_never_works_is_named_and_doesnt_stop_the_install(self):
        output, _ = self.install({"one": 99, "two": 0})
        self.assertIn("AUR failures:\n - one\n", output)

    def test_flatpaks_go_the_same_way(self):
        output = self.bash("""
          sleep() { :; }
          flatpak() { echo "${@: -1}" >>"$CALLS"; [[ ${@: -1} != *bad* ]]; }
          APPS=(org.good.App org.bad.App); install_flatpak_packages APPS""")
        self.assertEqual(self.calls.read_text().split(), ["org.good.App", *["org.bad.App"] * 3])
        self.assertIn("Flatpak failures:\n - org.bad.App\n", output)


class UserServices(Steps):
    GUARDS = REPO / "payload/common/theming-guards"

    def test_each_goes_with_the_target_it_names(self):
        for name in ("betterdiscord-guard", "discord-launcher-guard"):
            source = self.GUARDS / name
            self.bash(rf'''sudo() {{ shift 2; "${{@//\/home\/tester/{self.folder}}}"; }}
              install_user_systemd_guard tester "{source}.sh" "{source}.path" "{source}.service"''')
        units = self.folder / ".config/systemd/user"
        links = {str(link.relative_to(units)) for link in units.glob("*.wants/*") if link.resolve().is_file()}
        self.assertEqual(links, {
            "default.target.wants/betterdiscord-guard.path", "default.target.wants/discord-launcher-guard.path",
            "graphical-session.target.wants/betterdiscord-guard.service",
            "graphical-session.target.wants/discord-launcher-guard.service"})

    def test_none_waits_for_the_desktop_while_the_desktop_waits_for_it(self):
        for unit in (REPO / "payload").rglob("*.service"):
            text = unit.read_text()
            if "WantedBy=default.target" in text:
                self.assertNotIn("After=graphical-session.target", text, unit)


class GoBuilds(Steps):
    def test_they_keep_temporary_files_on_the_disk(self):
        conf = self.folder / "go.conf"
        self.bash('sudo() { cat >"$OUT"; }; configure_go_build_cache', OUT=str(conf))
        shown = subprocess.run(["bash", "-c", f'HOME=/home/x; source "{conf}"; echo "$GOPATH $GOTMPDIR"'],
                               capture_output=True, text=True, env={"PATH": "/usr/bin"}).stdout
        self.assertEqual(shown, "/home/x/.cache/go /var/tmp\n")


class FileWatcher(Steps):
    """AIDE, which compares the system's files with a picture of them every day."""
    SECURITY = REPO / "payload/common/lib/security.sh"

    def test_the_picture_is_the_last_thing_an_install_does(self):
        steps = [line.strip() for line in (REPO / "payload/install.sh").read_text().splitlines()]
        after = steps[steps.index("take_file_integrity_baseline") + 1:]
        self.assertEqual([step for step in after if step.startswith(("configure_", "install_", "apply_"))], [])

    def test_a_restart_does_not_look_like_a_change(self):
        conf = self.folder / "aide.conf"
        conf.write_text("/usr      NORMAL\n/boot                               NORMAL\n")
        self.bash(f"""
          source "{self.SECURITY}"
          aide() {{ echo "the picture was taken too early"; exit 1; }}
          sudo() {{ [[ $1 == systemctl ]] || "${{@//\\/etc\\/aide.conf/{conf}}}"; }}
          EXTRA=("/var/lib/some app")
          configure_file_integrity_monitoring everything EXTRA""")
        text = conf.read_text()
        self.assertIn("/usr      NORMAL\n/boot DATAONLY\n", text)
        self.assertIn("/var/lib/some\\ app NORMAL\n", text)


if __name__ == "__main__":
    unittest.main()

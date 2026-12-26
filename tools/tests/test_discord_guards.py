"""The scripts that keep BetterDiscord in Discord, and Discord starting, with stand-ins for the programs they call."""
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

GUARDS = Path(__file__).parents[2] / "payload/common/theming-guards"
# Discord: says what the test wants, then stays open for a while, like the real one.
DISCORD = '#!/bin/bash\necho "discord $*" >>"$HOME/calls"\nexec sleep 4\n'
JOURNAL = '#!/bin/bash\ncat "$HOME/journal"\n'
BETTERDISCORDCTL = '''#!/bin/bash
echo "betterdiscordctl $*" >>"$HOME/calls"
case "$1" in
  status) echo "Discord \\"index.js\\" injected: $(cat "$HOME/injected")" ;;
  install) echo yes >"$HOME/injected" ;;
  uninstall) echo no >"$HOME/injected" ;;
esac
'''


class Guards(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.bin = self.home / "bin"
        for place in ("bin", "run", ".local/bin", ".local/share/applications", ".config/discord/app-1",
                      ".config/BetterDiscord/data"):
            (self.home / place).mkdir(parents=True)
        self.program("betterdiscordctl", BETTERDISCORDCTL)
        self.program("journalctl", JOURNAL)
        self.program("systemd-cat", "#!/bin/bash\nexec cat >/dev/null\n")
        for name in ("notify-send", "systemd-run"):
            self.program(name, f'#!/bin/bash\necho "{name} $*" >>"$HOME/calls"\n')
        self.program("pkill", "#!/bin/bash\n")
        self.program("pgrep", "#!/bin/bash\nexit 1\n")
        self.program("update-desktop-database", "#!/bin/bash\n")
        self.off = self.home / ".config/BetterDiscord/off-after-a-freeze"
        (self.home / "injected").write_text("yes\n")
        (self.home / ".config/discord/app-1/Discord").touch()
        (self.home / ".config/discord/Discord").symlink_to("app-1/Discord")

    def program(self, name, text):
        path = self.bin / name
        path.write_text(text)
        path.chmod(0o755)
        return path

    def run_script(self, path):
        return subprocess.run(["bash", str(path)], capture_output=True, text=True, timeout=60, env={
            "HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin", "XDG_RUNTIME_DIR": str(self.home / "run")})

    def calls(self):
        log = self.home / "calls"
        return log.read_text().splitlines() if log.exists() else []

    def launch(self, *said, ago=100):
        """Starts Discord through the launcher the guard writes, with its waiting cut short."""
        self.run_script(GUARDS / "discord-launcher-guard.sh")
        launcher = self.home / ".local/bin/discord"
        launcher.write_text(launcher.read_text().replace("REAL=/usr/bin/discord", f"REAL={self.program('Discord', DISCORD)}")
                            .replace("STARTUP_WINDOW=30", "STARTUP_WINDOW=1"))
        (self.home / "journal").write_text("".join(f"{time.time() - ago:.6f} pc x[1]: {line}\n" for line in said))
        return self.run_script(launcher)

    def test_waiting_at_the_sign_in_page_is_not_a_freeze(self):
        done = self.launch("App ready", "splashScreen.pageReady", "handshake complete awaiting remote auth.")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([call.split()[0] for call in self.calls()], ["discord"])
        self.assertFalse(self.off.exists())

    def test_a_freeze_on_the_splash_screen_takes_betterdiscord_out(self):
        self.launch("App ready")
        calls = self.calls()
        self.assertIn("betterdiscordctl uninstall", calls)
        self.assertEqual(sum(call.startswith("discord ") for call in calls), 2)
        self.assertTrue(self.off.exists())

    def test_the_first_setup_is_left_alone(self):
        (self.home / ".config/discord/Discord").unlink()
        self.launch("Downloading")
        self.assertEqual([call.split()[0] for call in self.calls()], ["discord"])

    def test_an_older_launcher_is_replaced(self):
        launcher = self.home / ".local/bin/discord"
        launcher.write_text("#!/bin/bash\n# discord-launch-guard, as it was\n")
        self.run_script(GUARDS / "discord-launcher-guard.sh")
        self.assertIn("off-after-a-freeze", launcher.read_text())
        self.assertTrue(os.access(launcher, os.X_OK))
        self.assertIn("nothing to do", self.run_script(GUARDS / "discord-launcher-guard.sh").stdout)

    def test_betterdiscord_goes_back_in_and_discord_comes_back(self):
        (self.home / "injected").write_text("no\n")
        self.run_script(GUARDS / "discord-launcher-guard.sh")
        self.program("pgrep", '#!/bin/bash\n[ ! -e "$HOME/asked" ] && touch "$HOME/asked"\n')  # it's open, until it's closed
        done = self.run_script(GUARDS / "betterdiscord-guard.sh")
        self.assertEqual(done.returncode, 0, done.stderr)
        calls = self.calls()
        self.assertIn("betterdiscordctl install", calls)
        self.assertEqual([call for call in calls if call.startswith("systemd-run")],
                         [f"systemd-run --user --quiet --collect --property=ExitType=cgroup -- {self.home}/.local/bin/discord"])

    def test_betterdiscord_stays_out_after_a_freeze_until_it_is_put_back(self):
        (self.home / "injected").write_text("no\n")
        self.off.touch()
        self.run_script(GUARDS / "betterdiscord-guard.sh")
        self.assertNotIn("betterdiscordctl install", self.calls())
        (self.home / "injected").write_text("yes\n")
        self.run_script(GUARDS / "betterdiscord-guard.sh")
        self.assertFalse(self.off.exists())

    def test_nothing_to_do_while_discord_has_not_set_itself_up(self):
        (self.home / "injected").write_text("no\n")
        (self.home / ".config/discord/Discord").unlink()
        self.assertEqual(self.run_script(GUARDS / "betterdiscord-guard.sh").returncode, 0)
        self.assertEqual(self.calls(), [])

    def test_repairs_what_an_older_launcher_did(self):
        data = self.home / ".config/BetterDiscord/data"
        (data / "betterdiscord.asar.disabled-by-guard").write_text("bd")
        self.run_script(GUARDS / "betterdiscord-guard.sh")
        self.assertEqual((data / "betterdiscord.asar").read_text(), "bd")


if __name__ == "__main__":
    unittest.main()

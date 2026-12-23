"""Tests for the script Gluetun runs when ProtonVPN's forwarded port comes up or goes down:
payload/editions/server/arr/gluetun-port.sh

    python3 -I tools/tests/test_arr_gluetun_port.py -v

A stand-in `wget` plays qBittorrent and notes what it's told.
"""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "payload/editions/server/arr/gluetun-port.sh"

WGET = """#!/bin/sh
for arg; do
  case "$arg" in
    json=*) echo "${arg#json=}" >> "$LOG" ;;
    */setPreferences) [ -z "$REFUSES" ] || exit 8 ;;
    */preferences) cat "$PREFS" ;;
  esac
done
"""


class GluetunPort(unittest.TestCase):
    def run_script(self, *args, prefs='{"dht":true,"dht_bootstrap_nodes":"x"}', refuses=""):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            for name, text in {"wget": WGET, "sleep": "#!/bin/sh\n"}.items():
                (d / name).write_text(text)
                (d / name).chmod(0o755)
            (d / "prefs").write_text(prefs)
            (d / "log").touch()
            result = subprocess.run(["sh", str(SCRIPT), *args], capture_output=True, text=True,
                                    env={"PATH": f"{d}:{os.environ['PATH']}", "LOG": str(d / "log"),
                                         "PREFS": str(d / "prefs"), "REFUSES": refuses})
            return result, [json.loads(line) for line in (d / "log").read_text().splitlines()]

    def test_up_sets_the_port_then_starts_dht_again(self):
        result, told = self.run_script("up", "41570", "tun0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(told, [
            {"listen_port": 41570, "current_network_interface": "tun0", "random_port": False, "upnp": False},
            {"dht": False}, {"dht": True}])

    def test_up_leaves_dht_off_when_its_switched_off(self):
        _, told = self.run_script("up", "41570", "tun0", prefs='{"dht":false,"pex":true}')
        self.assertEqual([t for t in told if "dht" in t], [])
        self.assertEqual(told[0]["listen_port"], 41570)

    def test_down_stops_listening_and_leaves_dht_alone(self):
        result, told = self.run_script("down")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(told, [{"listen_port": 0, "current_network_interface": "lo"}])

    def test_says_so_when_qbittorrent_doesnt_take_it(self):
        result, _ = self.run_script("up", "41570", "tun0", refuses="yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("qBittorrent", result.stderr)

    def test_quiet_when_all_is_well(self):
        # Gluetun logs whatever this prints to stderr as an error.
        self.assertEqual(self.run_script("up", "41570", "tun0")[0].stderr, "")

    def test_refuses_anything_that_isnt_a_port(self):
        result, told = self.run_script("up", '1,"x":2', "tun0")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(told, [])


if __name__ == "__main__":
    unittest.main()

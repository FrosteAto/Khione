"""Tests for the download apps' Docker stack: payload/editions/server/arr/docker-compose.yml,
configure_arr and configure_docker_port_lockdown in payload/common/lib/common.sh.

    python3 -I tools/tests/test_arr_stack.py -v

The compose checks use `docker compose config`, which only parses the file (no daemon, no
containers); they're skipped where Docker Compose isn't installed.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "payload/editions/server/arr/docker-compose.yml"
COMMON = REPO / "payload/common/lib/common.sh"
MODE = REPO / "payload/editions/server/mode.sh"
INSTALL = REPO / "payload/install.sh"
BACKUP = REPO / "payload/editions/server/backup/khione-backup-run"

BEHIND_GLUETUN = {"qbittorrent", "prowlarr", "flaresolverr"}
ADDRESSES = {"gluetun": "172.31.73.2", "sonarr": "172.31.73.3", "radarr": "172.31.73.4",
             "lidarr": "172.31.73.5", "bazarr": "172.31.73.6", "seerr": "172.31.73.7"}
MEDIA_MOUNTS = {"qbittorrent", "sonarr", "radarr", "lidarr", "bazarr"}
LAN_PORTS = {"gluetun": {8090, 9696}, "sonarr": {8989}, "radarr": {7878}, "lidarr": {8686},
             "bazarr": {6767}, "seerr": {5055}}


def function_body(name):
    text = COMMON.read_text()
    start = text.index(f"\n{name}() {{\n")
    return text[start:text.index("\n}\n", start)]


def env_keys_written():
    """The keys configure_arr writes to /etc/arr/.env."""
    body = function_body("configure_arr")
    block = body[body.index("Generating /etc/arr/.env"):body.index("/etc/arr/.env\n  fi")]
    keys = set(re.findall(r'echo "([A-Z_]+)=', block))
    apps = re.search(r"for app in ([A-Z ]+); do\n\s+printf '%s_API_KEY", block).group(1).split()
    return keys | {f"{app}_API_KEY" for app in apps}


def mode_array(name):
    out = subprocess.run(["bash", "-c", f'source "$1"; printf "%s\\n" "${{{name}[@]}}"', "bash", str(MODE)],
                         capture_output=True, text=True, check=True).stdout
    return out.split()


@unittest.skipUnless(shutil.which("docker") and subprocess.run(["docker", "compose", "version"], capture_output=True).returncode == 0,
                     "Docker Compose isn't installed")
class Compose(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        d = Path(tmp.name)
        shutil.copy(COMPOSE, d / "docker-compose.yml")
        (d / "gluetun-auth.toml").write_text("")
        (d / ".env").write_text("".join(f"{key}=x\n" for key in env_keys_written()).replace("MEDIA_DIR=x", "MEDIA_DIR=/mnt/media"))

        def config():
            result = subprocess.run(["docker", "compose", "config", "--format", "json"], cwd=d, capture_output=True, text=True, check=True)
            return json.loads(result.stdout), result.stderr
        cls.config, cls.warnings = config()
        cls.services = cls.config["services"]
        with open(d / ".env", "a") as f:
            f.write("COMPOSE_PROFILES=youtube\nACOUSTID_API_KEY=a\nYOUTUBE_API_KEY=y\n")
        cls.with_youtube = config()[0]["services"]

    def test_nine_services(self):
        self.assertEqual(set(self.services), BEHIND_GLUETUN | set(ADDRESSES))

    def test_youtube_only_when_set_up_downloads_switches_it_on(self):
        self.assertEqual(self.warnings, "")
        self.assertEqual(set(self.with_youtube) - set(self.services), {"youtube", "youtube-tokens"})
        self.assertEqual({k: v for k, v in self.with_youtube.items() if k in self.services}, self.services)

    def test_youtube(self):
        youtube, tokens = self.with_youtube["youtube"], self.with_youtube["youtube-tokens"]
        for service in (youtube, tokens):
            # Its page has no login, so nothing but Lidarr gets to it.
            self.assertNotIn("ports", service)
            # The fixes are for one version.
            self.assertRegex(service["image"], r"@sha256:[0-9a-f]{64}$")
            self.assertEqual((service["cap_drop"], service["security_opt"]), (["ALL"], ["no-new-privileges:true"]))
        self.assertEqual(youtube["networks"]["arr"]["ipv4_address"], "172.31.73.8")
        self.assertEqual(set(tokens["networks"]), {"youtube"})
        self.assertEqual(youtube["entrypoint"][-2:], ["/khione/youtube-fixes.py", "/app/entrypoint.sh"])
        env = youtube["environment"]
        self.assertEqual((env["LIDARR_API_KEY"], env["ACOUSTID_API_KEY"], env["DOWNLOAD_CLIENT_API_KEY"]), ("x", "a", "y"))
        # Slowly enough that YouTube doesn't block the house.
        self.assertEqual((env["DOWNLOAD_CLIENT_CONCURRENT_ALBUMS"], env["CONCURRENT_TRACKS"]), ("1", "1"))
        self.assertGreaterEqual(int(env["YT_SLEEP_INTERVAL"]), 5)
        # It fetches what Lidarr sends it and nothing else, and never sees the library.
        self.assertEqual((env["SCHEDULER_ENABLED"], env["SCHEDULER_AUTO_DOWNLOAD"], env["ACOUSTID_ENABLED"]), ("false", "false", "true"))
        mounts = {v["target"]: v for v in youtube["volumes"]}
        self.assertEqual(set(mounts), {"/config", "/khione/youtube-fixes.py", "/app/khione_songs.py", "/mnt/media/downloads/youtube"})
        for ours in ("/khione/youtube-fixes.py", "/app/khione_songs.py"):
            self.assertTrue(mounts[ours]["read_only"])
            # Docker makes a folder of a file that isn't there.
            self.assertTrue((COMPOSE.parent / Path(mounts[ours]["source"]).name).is_file())
        self.assertEqual(mounts["/mnt/media/downloads/youtube"]["source"], env["DOWNLOAD_PATH"])
        self.assertFalse(tokens.get("environment") or tokens.get("volumes"))

    def test_youtube_has_ipv6_and_the_rest_dont(self):
        networks = yaml.safe_load(COMPOSE.read_text())["networks"]
        self.assertEqual([name for name, settings in networks.items() if settings.get("enable_ipv6")], ["youtube"])

    def test_the_kill_switch_containers_have_only_gluetuns_network(self):
        for name in BEHIND_GLUETUN:
            service = self.services[name]
            self.assertEqual(service.get("network_mode"), "service:gluetun", name)
            self.assertNotIn("ports", service, name)
            self.assertEqual(service["depends_on"]["gluetun"]["condition"], "service_healthy", name)

    def test_fixed_addresses_on_the_stack_network(self):
        [network] = self.config["networks"].values()
        self.assertEqual(network["ipam"]["config"], [{"subnet": "172.31.73.0/24", "gateway": "172.31.73.1"}])
        for name, address in ADDRESSES.items():
            [settings] = self.services[name]["networks"].values()
            self.assertEqual(settings["ipv4_address"], address, name)

    def test_media_drive_mounted_at_the_same_path(self):
        for name, service in self.services.items():
            mounts = {(v["source"], v["target"]) for v in service.get("volumes", [])}
            self.assertEqual(("/mnt/media", "/mnt/media") in mounts, name in MEDIA_MOUNTS, name)

    def test_published_ports(self):
        for name, service in self.services.items():
            lan = {p["target"] for p in service.get("ports", []) if not p.get("host_ip")}
            self.assertEqual(lan, LAN_PORTS.get(name, set()), name)
            for port in service.get("ports", []):
                self.assertEqual(str(port["target"]), port["published"], name)
        local = [p for p in self.services["gluetun"]["ports"] if p.get("host_ip")]
        self.assertEqual([(p["host_ip"], p["target"]) for p in local], [("127.0.0.1", 8000)])

    def test_gluetun(self):
        env = self.services["gluetun"]["environment"]
        self.assertEqual(env["VPN_SERVICE_PROVIDER"], "protonvpn")
        self.assertEqual(env["VPN_TYPE"], "wireguard")
        self.assertEqual((env["PORT_FORWARD_ONLY"], env["VPN_PORT_FORWARDING"]), ("on", "on"))
        self.assertEqual(env["FIREWALL_OUTBOUND_SUBNETS"], "172.31.73.0/24")
        self.assertEqual(env["VPN_PORT_FORWARDING_UP_COMMAND"], "/bin/sh /khione/gluetun-port.sh up {{PORT}} {{VPN_INTERFACE}}")
        self.assertEqual(env["VPN_PORT_FORWARDING_DOWN_COMMAND"], "/bin/sh /khione/gluetun-port.sh down")
        [script] = [v for v in self.services["gluetun"]["volumes"] if v["target"] == "/khione/gluetun-port.sh"]
        self.assertTrue(script["source"].endswith("/gluetun-port.sh") and script["read_only"])
        self.assertIn('"$assets_dir/gluetun-port.sh" /etc/arr/gluetun-port.sh', function_body("configure_arr"))
        self.assertEqual(self.services["qbittorrent"]["environment"]["WEBUI_PORT"], "8090")

    def test_the_apps_wait_for_qbittorrent_but_start_without_it(self):
        self.assertIn("localhost:8090", " ".join(self.services["qbittorrent"]["healthcheck"]["test"]))
        for app in ("sonarr", "radarr", "lidarr"):
            self.assertEqual(self.services[app]["depends_on"],
                             {"qbittorrent": {"condition": "service_healthy", "required": False}}, app)

    def test_api_keys_passed_to_the_apps(self):
        for app in ("sonarr", "radarr", "lidarr", "prowlarr"):
            self.assertEqual(self.services[app]["environment"][f"{app.upper()}__AUTH__APIKEY"], "x", app)

    def test_no_secret_reaches_a_container_it_isnt_for(self):
        for name, service in self.services.items():
            env = service.get("environment") or {}
            self.assertEqual("WIREGUARD_PRIVATE_KEY" in env, name == "gluetun", name)
            self.assertNotIn("env_file", service, name)

    def test_the_theme_reaches_the_apps_with_web_pages_of_their_own(self):
        for name in ("qbittorrent", "prowlarr", "sonarr", "radarr", "lidarr", "bazarr", "seerr"):
            mounts = {v["target"]: v for v in self.services[name]["volumes"]}
            self.assertTrue(mounts["/khione-theme"]["source"].endswith("/theme"), name)
            self.assertTrue(mounts["/khione-theme"]["read_only"], name)
            self.assertEqual("/custom-cont-init.d" in mounts, name != "seerr", name)
        [hook] = self.services["seerr"]["post_start"]
        self.assertIn("node /khione-theme/seerr.mjs || true", hook["command"])


class Install(unittest.TestCase):
    def test_every_variable_the_compose_file_uses_is_in_env(self):
        used = set(re.findall(r"\$\{([A-Z_]+)\}", COMPOSE.read_text()))
        self.assertEqual(used - env_keys_written(), set())
        self.assertIn("MEDIA_DIR", used)

    def test_lockdown_covers_immich_and_every_lan_port(self):
        expected = {2283} | set().union(*LAN_PORTS.values())
        self.assertEqual({int(p) for p in mode_array("DOCKER_LAN_PORTS")}, expected)
        self.assertLessEqual(len(expected), 15, "iptables multiport takes 15 ports at most")

    def test_install_calls_it(self):
        text = INSTALL.read_text()
        self.assertIn('configure_arr "${ARR_DIR_REL:+$REPO_ROOT/$ARR_DIR_REL}" "$ARCH_USER"', text)
        self.assertIn("configure_docker_port_lockdown DOCKER_LAN_PORTS", text)
        self.assertIn('ARR_DIR_REL="editions/server/arr"', MODE.read_text())

    def test_immich_lockdown_only_removed(self):
        self.assertNotIn("immich-docker-user-lockdown", function_body("configure_immich"))
        lockdown = function_body("configure_docker_port_lockdown")
        self.assertIn("systemctl disable --now khione-immich-docker-user-lockdown.service", lockdown)

    def test_arr_service_left_off(self):
        body = function_body("configure_arr")
        self.assertIn("/etc/systemd/system/arr.service", body)
        self.assertNotRegex(body, r"systemctl\S* enable[^\n]*arr\.service")

    def test_youtube_is_installed(self):
        body = function_body("configure_arr")
        for name in ("youtube-fixes.py", "youtube_songs.py"):
            self.assertIn(f'"$assets_dir/{name}" /etc/arr/{name}', body)
        self.assertRegex(body, r"for dir in [a-z ]*\byoutube; do")

    def test_every_theme_file_is_installed(self):
        body = function_body("configure_arr")
        for path in (COMPOSE.parent / "theme").rglob("*"):
            if path.is_file():
                self.assertIn(path.name, body)

    def test_backup_includes_the_apps(self):
        text = BACKUP.read_text()
        self.assertIn("SOURCES+=(/var/lib/arr)", text)
        self.assertIn('"${arr_excludes[@]}"', text)


class Lockdown(unittest.TestCase):
    """Runs the script configure_docker_port_lockdown installs, with ip and iptables stubbed."""

    def run_script(self, ip_output):
        body = function_body("configure_docker_port_lockdown")
        script = body[body.index("#!/bin/bash"):body.index("\nEOF\n")] + "\n"
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (tmp / "lockdown").write_text(script)
        (tmp / "ip").write_text(f"#!/bin/sh\ncase \"$*\" in *default*) echo 'default via 192.168.1.1 dev enp4s0';;"
                                f" *) printf '%s\\n' '{ip_output}';; esac\n")
        (tmp / "iptables").write_text('#!/bin/sh\necho "$*" >> "$LOG"\ncase "$1" in -C|-D) exit 1;; esac\n')
        for name in ("lockdown", "ip", "iptables"):
            (tmp / name).chmod(0o755)
        env = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "LOG": str(tmp / "log")}
        result = subprocess.run(["bash", str(tmp / "lockdown"), "2283,8090,9696"], env=env,
                                capture_output=True, text=True)
        log = (tmp / "log").read_text().splitlines() if (tmp / "log").exists() else []
        return result, log

    def test_lets_in_the_lan_vpn_and_containers_and_drops_the_rest(self):
        result, log = self.run_script("192.168.1.0/24 proto kernel scope link src 192.168.1.185")
        self.assertEqual(result.returncode, 0, result.stderr)
        chain = [line for line in log if line.startswith("-A KHIONE-DOCKER-LAN")]
        self.assertEqual(chain, [
            "-A KHIONE-DOCKER-LAN -i wg0 -j RETURN",
            "-A KHIONE-DOCKER-LAN -i docker0 -j RETURN",
            "-A KHIONE-DOCKER-LAN -i br-+ -j RETURN",
            "-A KHIONE-DOCKER-LAN -s 192.168.1.0/24 -j RETURN",
            "-A KHIONE-DOCKER-LAN -j DROP",
        ])
        self.assertIn("-I DOCKER-USER -p tcp -m multiport --dports 2283,8090,9696 -j KHIONE-DOCKER-LAN", log)

    def test_goes_in_before_docker_starts(self):
        body = function_body("configure_docker_port_lockdown")
        self.assertIn("\nBefore=docker.service\n", body)
        self.assertNotIn("Requires=docker.service", body)
        result, log = self.run_script("192.168.1.0/24")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLess(log.index("-N DOCKER-USER"), len(log) - 1)


if __name__ == "__main__":
    unittest.main()

"""The same fact is often written down in several places: these check they say the same.
Packages and the README, ports in the firewall, the containers and the start page, and the
names of the editions.

    python3 -I tools/tests/test_lists_agree.py -v
"""
import collections
import ipaddress
import re
import subprocess
import sys
import unittest
from html import unescape
from html.parser import HTMLParser
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
EDITIONS = ("desktop", "server", "node", "ulw")
SERVER = REPO / "payload/editions/server"
README = (REPO / "README.md").read_text()
COMMON = (REPO / "payload/common/lib/common.sh").read_text()
STACKS = {name: yaml.safe_load((SERVER / name / "docker-compose.yml").read_text()) for name in ("arr", "immich")}
LISTS = ("OFFICIAL_PACKAGES", "AUR_PACKAGES", "FLATPAK_PACKAGES", "SERVICES_ENABLE", "SERVICES_MASK", "FIREWALL_RULES",
         "FIREWALL_RULES_LAN", "DOCKER_LAN_PORTS", "AUR_UPDATE_CHECKS")


def lists(edition):
    script = 'source "$1"; ' + " ".join(f'printf "%s " "${{{name}[@]-}}"; echo;' for name in LISTS)
    out = subprocess.run(["bash", "-c", script, "_", REPO / "payload/editions" / edition / "mode.sh"], capture_output=True, text=True, check=True)
    return dict(zip(LISTS, map(str.split, out.stdout.splitlines())))


MODES = {edition: lists(edition) for edition in EDITIONS}


def ports(rules):
    return {int(rule.split("/")[0]) for rule in rules}


def readme_part(edition):
    return README.split(f"OS         Khione {'ULW' if edition == 'ulw' else edition.title()}", 1)[1].split("\n---\n", 1)[0]


class StartPage(HTMLParser):
    """The start page's rows: {name: (port, address)}."""

    def __init__(self):
        super().__init__()
        self.rows, self.row, self.inside = {}, None, False
        self.feed((SERVER / "home/index.html").read_text())

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("class") == "row":  # one without a port is a page of the start page's own
            self.row = int(a["data-port"]) if "data-port" in a else None
        self.inside = a.get("class") == "name"
        self.href = a.get("href")

    def handle_data(self, text):
        if self.inside and text.strip() and self.row is not None:
            self.rows[text.strip()] = (self.row, self.href)
        self.inside = False


START = StartPage().rows


class Packages(unittest.TestCase):
    def test_nothing_is_listed_twice(self):
        for edition, mode in MODES.items():
            for names in (mode["OFFICIAL_PACKAGES"] + mode["AUR_PACKAGES"], mode["FLATPAK_PACKAGES"], mode["SERVICES_ENABLE"] + mode["SERVICES_MASK"]):
                self.assertEqual([name for name, times in collections.Counter(names).items() if times > 1], [], edition)

    def test_the_readme_counts_them_right(self):
        for edition, mode in MODES.items():
            said = re.search(r"^Packages +(\d+) \(pacman\)$", readme_part(edition), re.M)[1]
            self.assertEqual(int(said), len(mode["OFFICIAL_PACKAGES"]), edition)

    def test_an_aur_package_thats_watched_is_installed(self):
        for edition, mode in MODES.items():
            self.assertLessEqual(set(mode["AUR_UPDATE_CHECKS"]), set(mode["AUR_PACKAGES"]), edition)

    def test_what_the_installer_leans_on_is_on_every_list(self):
        """install.sh runs these on every edition."""
        for edition, mode in MODES.items():
            for package in ("ufw", "git", "flatpak", "greetd", "greetd-tuigreet", "arch-audit", "informant", "audit", "python", "firefox", "kitty",
                            "nss-mdns", "avahi", "xorg"):
                self.assertIn(package, mode["OFFICIAL_PACKAGES"], edition)
            self.assertEqual("aide" in mode["AUR_PACKAGES"], edition == "server", "only its dashboard shows what AIDE finds")


class Ports(unittest.TestCase):
    mode = MODES["server"]
    published = {}
    for stack in STACKS.values():
        for service in stack["services"].values():
            for port in service.get("ports", ()):
                *address, outside, inside = port.split(":")
                published[int(outside)] = address

    def test_only_the_server_lets_anything_in(self):
        """And Desktop lets a phone at home use KDE Connect."""
        for edition, at_home in (("desktop", ["1714:1764/tcp", "1714:1764/udp"]), ("node", []), ("ulw", [])):
            self.assertEqual((MODES[edition]["FIREWALL_RULES"], MODES[edition]["FIREWALL_RULES_LAN"], MODES[edition]["DOCKER_LAN_PORTS"]), ([], at_home, []))

    def test_containers_ports_are_kept_to_the_home_network(self):
        """Docker opens a port past the firewall, so one that isn't on this list is open to everybody."""
        open_ones = {port for port, address in self.published.items() if address != ["127.0.0.1"]}
        self.assertEqual(open_ones, ports(self.mode["DOCKER_LAN_PORTS"]))
        self.assertLessEqual(len(open_ones), 15)  # as many as one iptables rule takes

    def test_nothing_uses_a_port_twice(self):
        everything = [rule for name in ("FIREWALL_RULES", "FIREWALL_RULES_LAN") for rule in self.mode[name]]
        self.assertEqual(len(everything), len(set(everything)))
        taken = ports(rule for rule in everything if rule.endswith("/tcp")) - {2283}  # Immich's is on both lists
        self.assertEqual(taken & set(self.published), set())

    def test_the_start_page_has_every_page_there_is(self):
        pages = ports(rule for rule in self.mode["FIREWALL_RULES_LAN"] if rule.endswith("/tcp")) | ports(self.mode["DOCKER_LAN_PORTS"])
        self.assertEqual({port for port, _ in START.values()}, pages - {80, 139})  # itself, and the file share's old port

    def test_the_readmes_map_has_the_right_ports(self):
        drawn = {name: int(port) for name, port in re.findall(r'\("<b>([^<]+)</b> :(\d+)', README)}
        allowed = ports(self.mode["FIREWALL_RULES"]) | ports(self.mode["FIREWALL_RULES_LAN"]) | ports(self.mode["DOCKER_LAN_PORTS"])
        self.assertEqual(set(drawn.values()) - allowed, set())
        for name, (port, _) in START.items():
            if port:
                self.assertEqual(drawn["Samba" if name == "File share" else name], port, name)
        self.assertIn("forwards only 51820/udp", README)
        self.assertIn("51820/udp", self.mode["FIREWALL_RULES"])
        self.assertIn("ListenPort = 51820", COMMON)

    def test_ports_said_anywhere_else_are_ones_there_are(self):
        known = set(self.published) | ports(self.mode["FIREWALL_RULES"]) | ports(self.mode["FIREWALL_RULES_LAN"])
        for file in [REPO / "README.md", *(REPO / "payload/editions").glob("*/welcome/*")]:
            if file.suffix not in (".md", ".json"):
                continue
            for address, port in re.findall(r"(khione[\w.-]*|localhost|<[\w-]+>|(?:\d+\.){3}\d+|(?<=\s)):(\d{2,5})\b", file.read_text()):
                self.assertIn(int(port), known, f"{file.relative_to(REPO)}: {address}:{port}")


class Containers(unittest.TestCase):
    network = ipaddress.ip_network(STACKS["arr"]["networks"]["arr"]["ipam"]["config"][0]["subnet"])

    def test_every_address_is_on_their_network_and_nobody_shares_one(self):
        taken = [ipaddress.ip_address(service["networks"]["arr"]["ipv4_address"]) for service in STACKS["arr"]["services"].values()
                 if isinstance(service.get("networks"), dict) and service["networks"].get("arr")]
        self.assertEqual(len(taken), len(set(taken)))
        for address in taken:
            self.assertIn(address, self.network)

    def test_nothing_else_has_another_address_for_it(self):
        for file in (SERVER / "arr").rglob("*"):
            if file.is_file() and "__pycache__" not in file.parts and "theme" not in file.parts:
                self.assertEqual({found for found in re.findall(r"172\.\d+\.\d+\.\d+", file.read_text()) if ipaddress.ip_address(found) not in self.network}, set(), file)
        self.assertEqual(set(re.findall(r"172\.\d+\.\d+\.\d+/\d+", COMMON)) - {"172.17.0.0/16", "172.16.0.0/12"}, {str(self.network)})  # Docker's own, and every private one

    def test_it_doesnt_clash_with_the_vpn(self):
        vpn = re.search(r'VPN_SUBNET="([^"]+)"', (SERVER / "mode.sh").read_text())[1]
        self.assertFalse(self.network.overlaps(ipaddress.ip_network(vpn)))

    def test_they_come_back_after_a_restart(self):
        for stack in STACKS.values():
            for name, service in stack["services"].items():
                self.assertIn(service.get("restart"), ("always", "unless-stopped"), name)

    def test_their_data_is_kept_outside_them(self):
        """And where the backup finds it: a folder for each, in one of these two or a named volume."""
        kept = {"arr": ("/var/lib/arr/", "${MEDIA_DIR", "/etc/arr/", "/usr/local/", "/etc/localtime", "./"),  # ./ is /etc/arr
                "immich": ("${UPLOAD_LOCATION", "${DB_DATA_LOCATION", "/etc/localtime", "/var/lib/immich/")}
        for stack, content in STACKS.items():
            for name, service in content["services"].items():
                for volume in service.get("volumes", ()):
                    source = volume.split(":/")[0] if isinstance(volume, str) else volume.get("source", "")
                    if source in (content.get("volumes") or {}):
                        continue
                    self.assertTrue(source.startswith(kept[stack]), f"{stack}: {name}: {source}")


class Editions(unittest.TestCase):
    def test_each_is_everywhere(self):
        self.assertEqual({path.name for path in (REPO / "payload/editions").iterdir()}, set(EDITIONS))
        chosen = {"khione-install": "iso-common/airootfs/usr/local/bin/khione-install",
                  "the edition page": "iso-common/airootfs/etc/calamares/branding/khione/edition.qml",
                  "the text installer": "iso-common/airootfs/root/start-install.sh"}
        sys.path.insert(0, str(REPO / "tools"))
        import testlab
        self.assertEqual(set(testlab.EDITIONS), set(EDITIONS))
        for edition in EDITIONS:
            for name, path in chosen.items():
                self.assertRegex((REPO / path).read_text(), rf"\b{edition}\b", f"{name} doesn't have it")
            self.assertIn(f'MODE_NAME="{edition}"', (REPO / f"payload/editions/{edition}/mode.sh").read_text())
            self.assertTrue((REPO / f"payload/editions/{edition}/welcome/hub.json").exists(), edition)

    def test_the_dashboards_pages(self):
        snippet = (SERVER / "ha-dashboard/configuration-snippet.yaml").read_text()
        titles = re.findall(r"sidebar_title: (.+)", snippet)
        drawn = unescape(re.search(r'PANELS\("<b>Khione Dashboard</b>(.*?)"\)', README)[1]).replace("<br/>", " ")
        self.assertEqual({title.strip("'\" ").upper() for title in titles}, {name.strip().upper() for name in drawn.split(",")})

    def test_mode_files_only_name_what_exists(self):
        for edition in EDITIONS:
            text = (REPO / f"payload/editions/{edition}/mode.sh").read_text()
            for name, value in re.findall(r'^(\w+_REL)="([^"]+)"', text, re.M):
                self.assertTrue((REPO / "payload" / value).exists(), f"{edition}: {name}={value}")
                self.assertRegex((REPO / "payload/install.sh").read_text(), rf"\b{name}\b", f"nothing reads {edition}'s {name}")


if __name__ == "__main__":
    unittest.main()

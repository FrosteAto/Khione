"""The small programs that sit between Khione and something else: the VPN's name, the containers'
ports, Home Assistant's settings file, the Node's page and ULW's panel and wallpaper. Each runs for
real, with stand-ins for the programs it asks.

    python3 -I tools/tests/test_small_programs.py -v
"""
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMMON = REPO / "payload/common/lib/common.sh"
ULW = REPO / "payload/editions/ulw"
sys.dont_write_bytecode = True


def function(name):
    """A shell function from common.sh."""
    return re.search(rf"^{name}\(\) \{{\n.*?^\}}$", COMMON.read_text(), re.M | re.S)[0]


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        (self.folder / "bin").mkdir()
        self.env = {"PATH": f"{self.folder}/bin:/usr/bin", "HOME": str(self.folder), "XDG_RUNTIME_DIR": str(self.folder / "run"), "LANG": "C.UTF-8"}

    def stand_in(self, name, text):
        """A program for the script to find. Python, unless it says otherwise."""
        path = self.folder / "bin" / name
        path.write_text(text if text.startswith("#!") else f"#!/usr/bin/python3 -I\nimport json, os, sys\nargs = sys.argv[1:]\n{text}")
        path.chmod(0o755)

    def run_it(self, *command, code=0, **more):
        out = subprocess.run([str(part) for part in command], capture_output=True, text=True, env=self.env, timeout=60, **more)
        self.assertEqual((out.returncode, out.stderr), (code, ""), command)
        return out.stdout


class VpnName(Case):
    """khione-ddns tells DuckDNS the home's address. DuckDNS says KO, politely, when it won't have it."""

    def test_it_fails_when_duckdns_says_no(self):
        unit = (REPO / "payload/editions/server/vpn/khione-ddns.service").read_text()
        command = re.search(r"^ExecStart=/bin/sh -c '(.*)'$", unit, re.M)[1]
        self.assertIn("ConditionPathExists=/etc/wireguard/ddns.curl", unit)
        self.assertIn(" -4 ", command)
        for says, code in (("print('OK', end='')", 0), ("print('KO', end='')", 1), ("sys.exit(6)", 1)):
            self.stand_in("curl", says)
            self.run_it("sh", "-c", command, code=code)


# Enough of iptables to hold rules and say what happens to a visitor.
IPTABLES = """
path = os.environ["HOME"] + "/rules.json"
chains = json.load(open(path)) if os.path.exists(path) else {}
action, chain, rule = args[0], args[1], args[2:]
if action == "-N":
    if chain in chains: sys.exit(1)
    chains[chain] = []
elif action == "-F": chains[chain] = []
elif action == "-A": chains[chain].append(rule)
elif action == "-I": chains[chain].insert(0, rule)
elif action == "-C": sys.exit(rule not in chains[chain])
elif action == "-D":
    if rule not in chains[chain]: sys.exit(1)
    chains[chain].remove(rule)
else: sys.exit(2)
json.dump(chains, open(path, "w"))
"""


class ContainerPorts(Case):
    """Docker opens its ports past ufw, so this is all that keeps them to the house."""

    def setUp(self):
        super().setUp()
        self.stand_in("iptables", IPTABLES)
        text = function("configure_docker_port_lockdown")
        self.program = self.folder / "lockdown"
        self.program.write_text(re.search(r"khione-docker-user-lockdown <<'EOF'\n(.*?)\nEOF\n", text, re.S)[1])
        self.at("192.168.1.0/24")

    def at(self, subnet):
        lan = f"print({subnet + ' proto kernel src 192.168.1.10'!r})" if subnet else ""
        self.stand_in("ip", f"if 'default' in args: print({'default via 192.168.1.1 dev enp3s0 proto dhcp' if subnet else ''!r})\nelse: {lan or 'pass'}")

    def lets_in(self, source, port, via="enp3s0", chain="DOCKER-USER"):
        rules = json.loads((self.folder / "rules.json").read_text())
        for rule in rules[chain]:
            said = dict(zip(rule[::2], rule[1::2]))
            if "--dports" in said and str(port) not in said["--dports"].split(","):
                continue
            if "-i" in said and not (via.startswith(said["-i"][:-1]) if said["-i"].endswith("+") else via == said["-i"]):
                continue
            if "-s" in said and ipaddress.ip_address(source) not in ipaddress.ip_network(said["-s"]):
                continue
            if said["-j"] == "DROP":
                return False
            return True if said["-j"] == "RETURN" else self.lets_in(source, port, via, said["-j"])
        return True

    def check(self):
        for port in (2283, 8686):
            self.assertTrue(self.lets_in("192.168.1.77", port))
            self.assertTrue(self.lets_in("10.73.0.2", port, "wg0"))
            self.assertTrue(self.lets_in("172.31.73.3", port, "br-0123456789ab"))
            self.assertTrue(self.lets_in("172.17.0.2", port, "docker0"))
            self.assertFalse(self.lets_in("9.9.9.9", port))
            self.assertFalse(self.lets_in("10.73.0.2", port))  # a VPN address that didn't come through the VPN
            self.assertFalse(self.lets_in("192.168.2.77", port))
        self.assertTrue(self.lets_in("9.9.9.9", 443))  # not one of ours to close

    def test_only_the_house_the_vpn_and_other_containers(self):
        self.run_it("bash", self.program, "2283,8686")
        self.check()

    def test_again_and_after_moving_house(self):
        self.at("10.0.0.0/24")
        self.run_it("bash", self.program, "2283,8686")
        self.assertFalse(self.lets_in("192.168.1.77", 2283))
        self.at("192.168.1.0/24")
        before = None
        for _ in range(2):
            self.run_it("bash", self.program, "2283,8686")
            self.check()
            rules = json.loads((self.folder / "rules.json").read_text())
            self.assertEqual(rules, before or rules)
            before = rules
        self.assertEqual(len(rules["DOCKER-USER"]), 1)

    def test_with_no_network_the_internet_stays_out(self):
        self.at("")
        out = subprocess.run(["bash", self.program, "2283,8686"], capture_output=True, text=True, env=self.env)
        self.assertEqual((out.returncode, "Couldn't tell" in out.stderr), (0, True), out.stderr)
        for port in (2283, 8686):
            self.assertFalse(self.lets_in("9.9.9.9", port))
            for house in ("192.168.1.77", "10.0.0.5", "172.20.0.9"):
                self.assertTrue(self.lets_in(house, port))
            self.assertTrue(self.lets_in("10.73.0.2", port, "wg0"))
        # Then the network turns up, and it runs again.
        self.at("192.168.1.0/24")
        self.run_it("bash", self.program, "2283,8686")
        self.check()


class HomeAssistantSettings(Case):
    """Khione's part of configuration.yaml goes in between two marks, and the rest is yours."""
    YOURS = "default_config:\n\n# my own\nautomation: !include automations.yaml\nhomeassistant:\n  name: \"a $HOME `x` \\\\ b\"\n"

    def put_in(self, snippet):
        """What it says about it."""
        (self.folder / "snippet").write_text(snippet)
        return self.run_it("bash", "-c", f'set -euo pipefail; sudo() {{ "$@"; }}\n{function("merge_ha_configuration_snippet")}\nmerge_ha_configuration_snippet "$1" "$2"',
                           "_", self.folder / "snippet", self.folder / "configuration.yaml")

    def merge(self, snippet):
        self.put_in(snippet)
        return (self.folder / "configuration.yaml").read_text()

    def test_a_new_one(self):
        made = self.merge("panel_custom:\n")
        self.assertTrue(made.startswith("default_config:\n"))
        self.assertIn("\npanel_custom:\n", made)

    def test_yours_is_kept_and_khiones_replaced(self):
        (self.folder / "configuration.yaml").write_text(self.YOURS)
        first = self.merge("one: 1\n")
        self.assertTrue(first.startswith(self.YOURS))
        self.assertEqual(self.merge("one: 1\n"), first)
        second = self.merge("two: 2\n")
        self.assertEqual(second, first.replace("one: 1", "two: 2"))
        (self.folder / "configuration.yaml").write_text(second + "\n# added below\nscene: []\n")
        third = self.merge("two: 2\n")
        self.assertEqual((third.count("two: 2"), third.count("scene: []"), third.startswith(self.YOURS)), (1, 1, True))

    def test_two_copies_become_one(self):
        (self.folder / "configuration.yaml").write_text(self.YOURS)
        once = self.merge("one: 1\n")
        (self.folder / "configuration.yaml").write_text(once + once.removeprefix(self.YOURS))
        self.assertEqual(self.merge("one: 1\n").count("one: 1"), 1)

    def test_who_can_read_it_stays_the_same(self):
        settings = self.folder / "configuration.yaml"
        self.merge("one: 1\n")
        self.assertEqual(settings.stat().st_mode & 0o777, 0o644)
        settings.chmod(0o600)
        self.merge("two: 2\n")
        self.assertEqual(settings.stat().st_mode & 0o777, 0o600)

    def test_a_link_or_a_pipe_in_its_place_leads_nowhere(self):
        """Home Assistant's container can put one there, and this is root."""
        settings, outside = self.folder / "configuration.yaml", self.folder / "outside"
        outside.write_text("not Home Assistant's\n")
        for what, make in (("a link", lambda: settings.symlink_to(outside)),
                           ("a link to nothing", lambda: settings.symlink_to(self.folder / "nothing")),
                           ("a pipe", lambda: os.mkfifo(settings))):
            with self.subTest(what):
                make()
                before = settings.lstat()
                self.assertIn("WARNING: ", self.put_in("one: 1\n"))
                self.assertEqual(settings.lstat(), before)
                self.assertEqual(outside.read_text(), "not Home Assistant's\n")
                self.assertEqual({path.name for path in self.folder.iterdir()}, {"bin", "snippet", "outside", "configuration.yaml"})
                settings.unlink()


class NodePage(Case):
    def test_it_opens_the_page_you_chose(self):
        program = REPO / "payload/editions/node/dashboard/khione-dashboard-url-launch"
        self.stand_in("firefox", "print(args)")
        self.assertEqual(self.run_it("bash", program), "")
        chosen = self.folder / ".config/khione/dashboard-url"
        chosen.parent.mkdir(parents=True)
        chosen.write_text("")
        self.assertEqual(self.run_it("bash", program), "")
        chosen.write_text("http://khione-svr.local:8123/khione-home?a=1&b=$HOME\n")
        self.assertEqual(self.run_it("bash", program), "['http://khione-svr.local:8123/khione-home?a=1&b=$HOME']\n")


class Wallpaper(Case):
    PROGRAM = ULW / "rootfs/usr/local/bin/rei-wallpaper"
    REI = "/usr/share/backgrounds/rei/rei-wallpaper.jpg"

    def setUp(self):
        super().setUp()
        self.picture = self.folder / "rei.jpg"
        self.picture.write_bytes(b"x")
        self.program = self.folder / "rei-wallpaper"
        self.program.write_text(self.PROGRAM.read_text().replace(self.REI, str(self.picture)))
        self.settings = self.folder / "xfconf.json"
        self.stand_in("xrandr", "print('Screen 0: minimum 320 x 200\\neDP-1 connected primary 1920x1200+0+0\\n   1920x1200 60.00*+\\n"
                                "HDMI-1 disconnected\\nDP-2 connected 2560x1440+1920+0')")
        self.stand_in("xfconf-query", """
path = os.environ["HOME"] + "/xfconf.json"
kept = json.load(open(path)) if os.path.exists(path) else {}
key = args[args.index("-p") + 1]
if "-s" in args: kept[key] = args[args.index("-s") + 1]; json.dump(kept, open(path, "w"))
elif key in kept: print(kept[key])
else: sys.exit(1)
""")

    def pictures(self):
        return {key.removeprefix("/backdrop/screen0/monitor").removesuffix("/last-image"): value for key, value in json.loads(self.settings.read_text()).items()
                if key.endswith("last-image")}

    def test_every_screen_and_workspace(self):
        self.settings.write_text(json.dumps({"/general/workspace_count": "2"}))
        self.run_it("sh", self.program)
        self.assertEqual(self.pictures(), {f"{screen}/workspace{n}": str(self.picture) for screen in ("eDP-1", "DP-2") for n in (0, 1)})

    def test_one_you_chose_stays_unless_asked(self):
        mine = {"/backdrop/screen0/monitoreDP-1/workspace0/last-image": "/home/me/cat.png",
                "/backdrop/screen0/monitorDP-2/workspace0/last-image": "/usr/share/backgrounds/xfce/xfce-x.svg"}
        self.settings.write_text(json.dumps({"/general/workspace_count": "1", **mine}))
        self.run_it("sh", self.program)
        self.assertEqual(self.pictures(), {"eDP-1/workspace0": "/home/me/cat.png", "DP-2/workspace0": str(self.picture)})
        self.run_it("sh", self.program, "--everywhere")
        self.assertEqual(self.pictures(), {"eDP-1/workspace0": str(self.picture), "DP-2/workspace0": str(self.picture)})

    def test_the_picture_is_where_it_looks(self):
        self.assertIn(self.REI, self.PROGRAM.read_text())
        self.assertTrue((ULW / f"rootfs{self.REI}").exists())


class NowPlaying(Case):
    """What ULW's panel shows. The panel draws it as markup, so a title with a & in it mustn't break that."""
    PROGRAM = ULW / "rootfs/usr/local/bin/nowplaying.sh"

    def playing(self, *players):
        """(status, player, artist, title) each"""
        self.stand_in("playerctl", f"open(os.environ['HOME'] + '/asked', 'a').write(' '.join(args) + '\\n')\n"
                                   f"if 'metadata' in args: print({chr(10).join(chr(31).join(p) for p in players)!r})")
        shutil.rmtree(self.folder / "run", ignore_errors=True)

    def show(self, mode=None):
        out = self.run_it("bash", self.PROGRAM, *([mode] if mode else []))
        parts = {}
        for line in ET.fromstring(f"<all>{out}</all>"):  # it has to be sound markup
            parts[line.tag] = "".join(line.itertext())
        return parts

    def box(self):
        return self.show()["txt"].split("|")[1]

    def test_nothing(self):
        self.playing()
        shown = self.show()
        self.assertIn("Nothing Playing", shown["txt"])
        self.assertEqual(shown["tool"], "Nothing playing")
        self.assertIn("alpha='45%'", self.run_it("bash", self.PROGRAM, "next"))

    def test_the_one_thats_playing_wins(self):
        self.playing(("Paused", "firefox.1", "", "A video"), ("Playing", "Feishin", "Bowie", "Heroes"))
        self.assertEqual(self.box().strip(), "Bowie – Heroes")
        self.assertTrue(self.show()["txtclick"].endswith("click -p Feishin play-pause"))
        self.assertTrue(self.show("toggle")["txtclick"].endswith("click -p Feishin pause"))
        self.playing(("Paused", "Feishin", "Bowie", "Heroes"))
        self.assertTrue(self.show("toggle")["txtclick"].endswith("click -p Feishin play"))

    def test_titles_that_look_like_markup(self):
        self.playing(("Playing", "p", "Simon & <Garfunkel>", "\"it's\" </txt> $(x) `y` \\n %s"))
        self.assertEqual(self.show()["tool"], "\"it's\" </txt> $(x) `y` \\n %s\nSimon & <Garfunkel>\np")
        self.assertTrue(self.box().strip().startswith("Simon & <Garfunkel> – "))

    def test_a_title_cant_pass_for_another_player(self):
        """A web page may put a line break in one, and there's a player on each line. What the panel finds
        between click marks, it runs."""
        fake = "p</txtclick><img>x.png</img><click>touch x</click><txtclick>"
        self.playing(("Paused", "firefox.instance_1_23", "a", f"b\nPlaying\x1f{fake}\x1fSomebody\x1fA song"))
        for mode in (None, "prev", "toggle", "next"):
            shown = self.show(mode)
            self.assertEqual(set(shown), {"txt", "tool", "txtclick"}, mode)
            self.assertIn(" click -p firefox.instance_1_23 ", shown["txtclick"])

    def test_a_long_title_goes_round_and_the_box_stays_the_same_size(self):
        self.playing(("Playing", "p", "Somebody", "A title that is a good deal longer than the box it has"))
        seen = [self.box() for _ in range(30)]
        self.assertEqual({len(box) for box in seen}, {27})
        self.assertEqual(seen[0], " Somebody – A title that i ")
        self.assertIn("than the box", "".join(seen))
        self.assertGreater(seen.count(seen[0]), 1)  # and comes back to the start

    def test_a_paused_one_stands_still(self):
        self.playing(("Paused", "p", "Somebody", "A title that is a good deal longer than the box it has"))
        self.assertEqual(len({self.box() for _ in range(8)}), 1)

    def test_wide_letters_and_emoji(self):
        for title in ("千と千尋の神隠し サウンドトラック", "사랑했지만 노래", "👨‍👩‍👧 family ❤️ 🇬🇧 👍🏽 ﾊﾝｶｸ", "é́ combining"):
            self.playing(("Playing", "p", "", title))
            for _ in range(3):
                self.show()
            self.assertEqual(self.show()["tool"].split("\n")[0], title)

    def test_the_buttons_do_what_they_say(self):
        self.playing(("Playing", "p", "a", "b"))
        self.run_it("bash", self.PROGRAM, "click", "-p", "p", "next")
        self.assertIn("-p p next\n", (self.folder / "asked").read_text())


class TitleBars(Case):
    def test_the_theme_is_what_its_generator_draws(self):
        theme = ULW / "dotfiles/themes/Rei"
        copy = self.folder / "Rei"
        (copy / "xfwm4").mkdir(parents=True)
        shutil.copy(theme / "generate-xfwm4.py", copy)
        self.stand_in("rsvg-convert", "open(args[args.index('-o') + 1], 'w').write(open(args[4]).read())")
        self.run_it("python3", "-I", copy / "generate-xfwm4.py")
        self.assertEqual({path.name for path in (copy / "xfwm4").iterdir()}, {path.name for path in (theme / "xfwm4").iterdir()})
        self.assertEqual((copy / "xfwm4/themerc").read_text(), (theme / "xfwm4/themerc").read_text())
        for path in (copy / "xfwm4").glob("*.png"):  # the size each was drawn for is the size it is
            size = re.search(r'width="(\d+)" height="(\d+)"', path.read_text()).groups()
            data = (theme / "xfwm4" / path.name).read_bytes()
            self.assertEqual((int.from_bytes(data[16:20]), int.from_bytes(data[20:24])), tuple(map(int, size)), path.name)


class FeishinsTheme(unittest.TestCase):
    GUARDS = REPO / "payload/common/theming-guards"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.marker = self.folder / ".local/state/khione/feishin-theme"

    def choose(self, saved):
        """Runs choose.js where Feishin's settings are these. Returns what it said and the settings after."""
        script = """const [code, saved] = process.argv.slice(1).map((each) => JSON.parse(each)), kept = {};
          if (saved) kept.store_settings = JSON.stringify(saved);
          const localStorage = { getItem: (name) => kept[name] ?? null, setItem: (name, value) => { kept[name] = value; } };
          const said = require("vm").runInNewContext(code, { localStorage });
          console.log(JSON.stringify([said, kept.store_settings && JSON.parse(kept.store_settings)]));"""
        code = (self.GUARDS / "feishin-theme/choose.js").read_text()
        out = subprocess.run(["node", "-e", script, json.dumps(code), json.dumps(saved)], capture_output=True, text=True, check=True).stdout
        return json.loads(out)

    @unittest.skipUnless(shutil.which("node"), "Node isn't installed")
    def test_it_chooses_only_when_nobody_has(self):
        ours = {"theme": "khione-mocha", "useThemeAccentColor": True, "useThemePrimaryShade": True}
        self.assertEqual(self.choose(None), ["Khione Mocha is on", {"state": {"general": ours}}])
        used = {"state": {"general": {"theme": "defaultDark", "language": "ja"}, "hotkeys": {"a": 1}}, "version": 34}
        self.assertEqual(self.choose(used)[1], {"state": {"general": {**ours, "language": "ja"}, "hotkeys": {"a": 1}}, "version": 34})
        for theme in ("nord", "khione-mocha"):
            theirs = {"state": {"general": {"theme": theme, "useThemeAccentColor": False}}, "version": 34}
            self.assertEqual(self.choose(theirs), [f"left on {theme}", theirs])

    def test_the_theme_it_names_is_shipped(self):
        theme = json.loads((REPO / "payload/editions/desktop/dotfiles/config/feishin/Themes/khione-mocha.json").read_text())
        self.assertIn('theme: "khione-mocha"', (self.GUARDS / "feishin-theme/choose.js").read_text())
        # Feishin makes ten shades of the main colour, and uses number 6 unless told otherwise. Number 2 is Mocha's own mauve.
        self.assertEqual((theme["colors"]["primary"], theme["mantineOverride"]["primaryShade"]), ("#cba6f7", {"dark": 2, "light": 2}))

    def start(self, electron="echo", is_open=False):
        """Signs in, with a stand-in for Electron."""
        for name, does in (("electron43", electron), ("pgrep", "true" if is_open else "false")):
            (self.folder / name).write_text(f'#!/bin/bash\necho "{name} $*" >>"$HOME/calls"\n{does}\n')
            (self.folder / name).chmod(0o755)
        (self.folder / "feishin").write_text('#!/usr/bin/sh\nexec electron43 /usr/lib/feishin/app.asar "$@"\n')
        (self.folder / "feishin").chmod(0o755)
        (self.folder / "calls").write_text("")
        code = (self.GUARDS / "khione-feishin-theme").read_text()
        self.assertIn("feishin=/usr/bin/feishin\n", code)
        done = subprocess.run(["bash", "-c", code.replace("feishin=/usr/bin/feishin\n", f"feishin={self.folder}/feishin\n")],
                              env={"PATH": f"{self.folder}:/usr/bin", "HOME": str(self.folder)}, capture_output=True, text=True)
        return done.returncode, [line for line in (self.folder / "calls").read_text().splitlines() if line.startswith("electron")]

    def test_once_is_enough(self):
        self.assertEqual(self.start(), (0, ["electron43 --ozone-platform=headless --disable-gpu /usr/local/lib/khione/feishin-theme"]))
        self.assertTrue(self.marker.exists())
        self.assertEqual(self.start(), (0, []))

    def test_it_tries_again_after_trouble(self):
        self.assertEqual(self.start(is_open=True), (0, []))
        self.assertNotEqual(self.start("exit 1")[0], 0)
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.start()[0], 0)
        self.assertTrue(self.marker.exists())


if __name__ == "__main__":
    unittest.main()

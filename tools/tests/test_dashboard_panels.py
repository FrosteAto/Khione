"""Tests for the Server's dashboard pages (payload/editions/server/ha-dashboard/panels), each
opened in a real browser with what the real collectors and scripts make of a busy server.

    python3 -I tools/tests/test_dashboard_panels.py -v

See browser.py and pretend_server.py.
"""
import copy
import base64
import hashlib
import json
import re
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser import MISSING, UNREADABLE, WRONG, Browser
from pretend_server import BUSY, DASHBOARD, LATELY, Pyscript, Server, firewall, sensors, settings

sys.dont_write_bytecode = True
PANELS = ("home", "meals", "plants", "recipes", "security", "todo", "weather")
NASTY = "\"'><img src=x onerror='window.hacked = true'>${1}`&amp;"

PAGE = b"""<!DOCTYPE html><html lang="en"><meta charset="utf-8"><style>html, body { margin: 0; height: 100% }</style><body></body>
<script type="module">
window.home = (states) => ({states,
  callService: (...call) => { calls.push(call); return window.refuse ? Promise.reject(new Error("no")) : Promise.resolve(); },
  connection: {subscribeMessage: (tell, message) => { listeners.push({tell, message}); return Promise.resolve(() => { left += 1; }); }}});
window.show = async (name, states, narrow) => {
  await import(`/panels/${name}.js`);
  Object.assign(window, {calls: [], listeners: [], left: 0, refuse: false, panel: document.createElement(`khione-${name}-panel`)});
  Object.assign(panel, {hass: home(states), narrow, route: {}, panel: {}});
  document.body.replaceChildren(panel);
  window.root = panel.shadowRoot;
};
window.at = (id) => root.getElementById(id);
window.ready = true;
</script>"""
# Hands over what the page wants to decide about itself, as the real one does.
MARKED = b"""window.marked = {Marked: class {
  constructor(options) { this.page = options.renderer; }
  parse(text) {
    if (text === "broken") throw new Error(text);
    return '<p class="done">' + text.replace(/<[^>]+>/g, (html) => this.page.html(html))
      .replace(/\\[(.*?)\\]\\((.*?)\\)/g, (_, words, href) => this.page.link(href, null, words) || `<a href="${href}">${words}</a>`) + "</p>";
  }
}};"""
LEAFLET = b"""window.maps = {frames: [], views: []};
const layer = () => ({addTo() { return this; }, setUrl(url) { maps.frames.push(url); }});
window.L = {map: () => ({setView(...view) { maps.views.push(view); return this; }}), marker: layer, divIcon: () => ({}),
  tileLayer(url) { maps.frames.push(url); return layer(); }};"""
RADAR = json.dumps({"radar": {"past": [{"time": 1798330000 + 600 * n, "path": f"/v2/radar/{n}"} for n in range(12)],
                              "nowcast": [{"time": 1798337200 + 600 * n, "path": f"/v2/soon/{n}"} for n in range(3)]}}).encode()
CDN = "https://cdnjs.cloudflare.com/ajax/libs/"
OUTSIDE = {CDN + "marked/": "/marked.js", CDN + "leaflet/": "/leaflet.js", "https://api.rainviewer.com/public/": "/radar.json"}
# The pages say what fingerprint each outside script has, and these stand-ins have their own.
REAL = re.compile(rb'integrity: "sha384-([A-Za-z0-9+/=]+)"')
ALLOWED = (*OUTSIDE, "https://fonts.googleapis.com/", "https://fonts.gstatic.com/")


def busy():
    """Every entity the pages know, as Home Assistant would have it on a busy server."""
    now = datetime.now().astimezone()
    at = lambda hour: now.replace(hour=hour, minute=30, second=0).isoformat()  # noqa: E731
    states = {
        "weather.home": {"state": "lightning-rainy", "attributes": {
            "temperature": 11.6, "humidity": 81, "wind_speed": 34.2, "wind_speed_unit": "km/h", "wind_bearing": 353.4, "uv_index": 1.2,
            "pressure": 1009.4, "pressure_unit": "hPa", "attribution": "Met.no"}},
        "sun.sun": {"state": "above_horizon", "attributes": {"next_rising": at(8), "next_setting": at(16)}},
        "zone.home": {"state": "2", "attributes": {"friendly_name": "Somewhere", "latitude": 51.5, "longitude": -0.1}},
        "sensor.system_monitor_processor_use": {"state": "37.4", "attributes": {}},
        "sensor.system_monitor_memory_usage": {"state": "61", "attributes": {}},
        "sensor.speedtest_download": {"state": "912.55", "attributes": {}},
        "sensor.speedtest_upload": {"state": "104.1", "attributes": {}},
        "sensor.speedtest_ping": {"state": "9.8", "attributes": {}},
    }
    for name, wet in (("Chinese Fern", "4"), ("Monstera", "20.4"), ("Jade", "45"), ("English Ivy", "70"), ("Pothos", "92"),
                      ("Cactus", "100"), ("Lost One", "unavailable")):
        states[f"sensor.thirdreality_{name.lower().replace(' ', '_')}_soil_moisture"] = {
            "state": wet, "last_changed": now.isoformat(), "attributes": {"friendly_name": f"ThirdReality {name} Soil moisture"}}
    states["sensor.thirdreality_monstera_moisture"] = {"state": "50", "last_changed": now.isoformat(), "attributes": {}}
    with Server(BUSY) as server:
        server.bans(("sshd", "203.0.113.7", LATELY))
        for name in ("rss_bbc", "rss_local", "rss_archlinux"):
            server.snapshot(name, {"articles": [{"title": f"{name} story {n} & more", "link": f"https://example.org/{n}",
                                                 "pubDate": "Sun, 27 Dec 2026 0%d:00:00 GMT" % n} for n in range(10)]})
        server.snapshot("aur-crowdsec", {"package": "crowdsec", "update_available": True, "detail": None})
        for script in ("system", "disks", "temps", "security", "netwatch", "patching", "netnoise"):
            server.run(f"khione-{script}")
        server.says.update(firewall(13234, 30, 4))
        server.run("khione-netnoise")
        server.snapshot("backup", {"configured": True, "success": False, "last_run_started": LATELY - 60, "last_run_finished": LATELY,
                                   "total_snapshots": 12, "data_added_mb": 104.6, "output_tail": "Fatal: unable to open repository"})
        server.snapshot("downloads", {"state": "down", "checked_at": int(time.time()), "down": ["lidarr"],
                                      "services": {"lidarr": "exited", "sonarr": "running"},
                                      "vpn": {"up": True, "protected": True, "country": "Netherlands", "port": 51413}})
        server.snapshot("container_updates", {"result": "failed", "ran_at": LATELY, "stacks": [
            {"name": "arr", "result": "failed", "updated": [], "error": "toomanyrequests"},
            {"name": "immich", "result": "updated", "updated": ["server"], "error": None}]})
        server.snapshot("khione_actions", {"action": "update_official", "started_at": LATELY, "finished_at": LATELY + 9, "success": True,
                                           "output_tail": "fine"})
        states = sensors(server, states)
    # Just now, whatever hour a test says it is.
    states["sensor.khione_security"]["attributes"]["checked_at"] += 86400
    for name in ("jellyfin", "cockpit"):
        states[f"binary_sensor.khione_{name}"] = {"state": "on" if name == "cockpit" else "off", "attributes": {}}
    with tempfile.TemporaryDirectory() as folder:
        meals, todo = Pyscript("khione_meals.py", folder, states), Pyscript("khione_todo.py", folder, states)
        meals.khione_meals_log_weight(kg=90)
        meals.khione_meals_save_profile(age=30, height_cm=170, sex="male", activity="1.375", goal_kg=75)
        meals.khione_meals_log_weight(kg=83)
        meals.khione_meals_save_recipe(name="Beans on toast", meal_type="lunch", kcal_min=400, kcal_max=450, protein_min=20, protein_max=20,
                                       ingredients="Beans", instructions="Heat.", batch=2, fresh=False)
        for title, body in (("Milk", "**two** pints\nand bread"), ("", "broken")):
            todo.khione_todo_add_card()
            todo.khione_todo_save_card(id=states["sensor.khione_todo_cards"]["attributes"]["cards"][0]["id"], title=title, body=body)
    return states


def everywhere(value, change):
    """The same data with every piece of text changed."""
    if isinstance(value, dict):
        return {key: everywhere(inside, change) for key, inside in value.items()}
    if isinstance(value, list):
        return [everywhere(inside, change) for inside in value]
    return change(value) if isinstance(value, str) else value


@unittest.skipIf(MISSING, MISSING)
class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.states = busy()
        files = {f"/panels/{path.name}": path for path in (DASHBOARD / "panels").iterdir()}
        for page, script in {"todo": MARKED, "weather": LEAFLET}.items():
            fingerprint = b'integrity: "sha384-' + base64.b64encode(hashlib.sha384(script).digest()) + b'"'
            files[f"/panels/{page}.js"] = REAL.sub(fingerprint, (DASHBOARD / f"panels/{page}.js").read_bytes())
        cls.browser = Browser({**files, "/index.html": PAGE, "/marked.js": MARKED, "/leaflet.js": LEAFLET, "/radar.json": RADAR}, OUTSIDE)
        cls.addClassCleanup(cls.browser.close)
        cls.js = cls.browser.js

    def show(self, name, states=None, width=1280, height=900, narrow=False, now=None, speed=1):
        """`now` is the hour of the day."""
        moment = None if now is None else datetime.now().replace(hour=now, minute=0, second=5).timestamp()
        self.browser.open("/index.html", width, height, moment, speed)
        self.browser.until("window.ready")
        self.js("await show(name, states, narrow)", name=name, states=self.states if states is None else states, narrow=narrow)
        if name == "weather" and "weather.home" in (self.states if states is None else states):
            self.forecast()

    def forecast(self, hourly=None, daily=None):
        now = time.time()
        hourly = [{"datetime": datetime.fromtimestamp(now + 3600 * n).astimezone().isoformat(), "condition": ("rainy", "sunny", "snowy")[n % 3],
                   "temperature": 5 + n % 9, "precipitation": 0.4} for n in range(48)] if hourly is None else hourly
        daily = [{"datetime": datetime.fromtimestamp(now + 86400 * n).astimezone().isoformat(), "condition": "cloudy", "temperature": 9 + n,
                  "templow": 2 + n} for n in range(6)] if daily is None else daily
        self.js("for (const l of listeners) l.tell({forecast: l.message.forecast_type === 'hourly' ? hourly : daily})", hourly=hourly, daily=daily)

    def text(self, id):
        return self.js("return at(id).textContent.trim().replace(/\\s+/g, ' ')", id=id)

    def click(self, id):
        self.js("at(id).click()", id=id)

    def update(self, **changed):
        """Home Assistant says something changed: {entity: attributes}, with __ for the dot."""
        states = {**self.states, **{name.replace("__", "."): {"state": "1", "attributes": value} for name, value in changed.items()}}
        self.js("panel.hass = home(states)", states=states)

    def calls(self):
        return self.js("return calls")

    def check(self, note):
        self.assertEqual(self.js(WRONG), [], note)
        self.assertEqual(self.browser.said_by_page(), [], note)
        self.assertIsNone(self.js("return window.hacked || null"), note)
        for address in self.browser.outside():
            self.assertTrue(address.startswith(ALLOWED), f"{note}: {address}")


class EveryPage(Case):
    def test_every_colour_and_font_is_one_there_is(self):
        """A name CSS doesn't know is quietly ignored."""
        shared = set(re.findall(r"(--[a-z-]+) *:", (DASHBOARD / "panels/_tokens.js").read_text()))
        for name in PANELS:
            text = (DASHBOARD / f"panels/{name}.js").read_text()
            known = shared | set(re.findall(r"(--[a-z0-9-]+) *:", text))
            self.assertEqual(set(re.findall(r"var\((--[a-z0-9-]+)\)", text)) - known, set(), name)

    def test_what_they_ask_for_is_there(self):
        """Every sensor a page names is one the collectors, the scripts or Set Up Home Assistant give,
        and every button's service is one there is."""
        services = {name for script in ("khione_meals.py", "khione_todo.py")
                    for name in re.findall(r"@service\s+(?:@\w+.*\s+)*def (\w+)", (DASHBOARD / script).read_text())}
        old = {"sensor.khione_rss_arch_linux"}  # what Home Assistant called it before the name lost its space
        for name in PANELS:
            text = (DASHBOARD / f"panels/{name}.js").read_text()
            for asked in set(re.findall(r"[\"'`]((?:binary_sensor|sensor|weather|sun|zone)\.\w+)", text)) - old:
                found = asked in self.states or asked.endswith("_") and any(state.startswith(asked) for state in self.states)
                self.assertTrue(found, f"{name}: {asked}")
            self.assertLessEqual(set(re.findall(r'"pyscript",\s*"(\w+)"', text)), services, name)

    def test_there_are_no_others(self):
        self.assertEqual({path.stem for path in (DASHBOARD / "panels").iterdir()} - {"_tokens", "_panel"}, set(PANELS))
        shown = {row["url_path"].removeprefix("khione-"): row for row in settings()["panel_custom"]}
        self.assertEqual(set(shown), set(PANELS))
        for name, row in shown.items():
            self.assertTrue(row["module_url"].endswith(f"/{name}.js"))
            self.assertEqual(row["name"], f"khione-{name}-panel")
            # Home Assistant asks first, unless it's told the page's outside scripts are fine.
            text = (DASHBOARD / f"panels/{name}.js").read_text()
            self.assertEqual(bool(row.get("trust_external_script")), "_loadScript(" in text, name)

    def test_with_everything(self):
        for name in PANELS:
            for width, hour in ((390, 12), (820, 23), (1280, 12), (2560, 23)):
                with self.subTest(name, width=width):
                    self.show(name, width=width, narrow=width < 870, now=hour)
                    self.js("await new Promise((r) => __later(r, 50))")
                    self.check(name)
                    self.assertGreater(self.js("return root.querySelector('main, .wrap').textContent.length"), 100)
                    if width == 1280:
                        self.js("panel.hass = home(states)", states=self.states)  # and when something changes
                        self.check(f"{name}, again")

    def test_it_can_all_be_read(self):
        for name in PANELS:
            for width, hour in ((390, 12), (390, 20), (1280, 12), (1280, 20)):
                with self.subTest(name, width=width, hour=hour):
                    self.show(name, width=width, narrow=width < 870, now=hour)
                    self.assertEqual(self.js("await new Promise((r) => __later(r, 50));" + UNREADABLE, limit=3), [])

    def test_with_nothing(self):
        """Just installed: no integrations, no collector has run."""
        gone = {name: {"state": "unavailable", "last_changed": "2026-12-27T00:00:00Z",
                       "attributes": {"friendly_name": state["attributes"].get("friendly_name", name)}} for name, state in self.states.items()}
        for name in PANELS:
            for what, states in {"no entities": {}, "unavailable": gone, "unknown": everywhere(gone, lambda t: "unknown")}.items():
                with self.subTest(name, what=what):
                    self.show(name, states)
                    self.check(f"{name}, {what}")

    def test_with_blanks(self):
        """Everything there, and all of it empty."""
        states = {name: {**state, "attributes": dict.fromkeys(state["attributes"])} for name, state in self.states.items()}
        for name in PANELS:
            with self.subTest(name):
                self.show(name, states)
                self.check(name)

    def test_with_nasty_text(self):
        """Song names, news, network names and so on come from strangers."""
        states = {name: {**everywhere(state, lambda text: NASTY), "attributes": everywhere(state["attributes"], lambda text: NASTY)}
                  for name, state in self.states.items()}
        for state in states["sensor.khione_todo_cards"]["attributes"]["cards"]:
            state["body"] = "fine"  # those are your own, and may have HTML in them
        for name in PANELS:
            with self.subTest(name):
                self.show(name, states)
                self.js("await new Promise((r) => __later(r, 50))")
                self.assertIsNone(self.js("return window.hacked || null"))
                self.assertEqual(self.js("return [...root.querySelectorAll('img, a[href]')].map((e) => e.outerHTML)"), [])

    def test_light_and_dark(self):
        for name in PANELS:
            with self.subTest(name):
                for hour, theme in ((5, "dark"), (6, "light"), (16, "light"), (17, "dark")):
                    self.show(name, now=hour)
                    self.assertEqual(self.js("return panel.dataset.theme"), theme, hour)
                before = self.js("return [at('theme-toggle-icon').innerHTML, getComputedStyle(root.querySelector('main, .wrap')).color]")
                self.click("theme-toggle")
                after = self.js("return [at('theme-toggle-icon').innerHTML, getComputedStyle(root.querySelector('main, .wrap')).color]")
                self.assertEqual(self.js("return panel.dataset.theme"), "light")
                self.assertNotEqual(before[0], after[0])
                self.assertNotEqual(before[1], after[1])

    def test_the_menu_on_a_phone(self):
        for name in PANELS:
            with self.subTest(name):
                self.show(name, width=390, narrow=True)
                shown = "return getComputedStyle(at('khione-mobile-menu-btn')).display"
                self.assertEqual(self.js(shown), "block")
                self.assertTrue(self.js("let heard = false; document.body.addEventListener('hass-toggle-menu', () => { heard = true; });"
                                        "at('khione-mobile-menu-btn').click(); return heard"))
                self.js("panel.narrow = false")
                self.assertEqual(self.js(shown), "none")



class Home(Case):
    def test_what_it_says(self):
        self.show("home", now=9)
        self.assertRegex(self.text("clock"), r"^09:00:\d\d$")
        self.assertEqual(self.text("hero-note"), "Good morning — Lightning, rain, 12°C.")
        self.assertEqual((self.text("wstat-wind"), self.text("wind-dir"), self.text("wstat-humidity")), ("34 km/h", "N", "81%"))
        self.assertEqual((self.text("clothing-headline"), self.text("clothing-chips")), ("Coat + umbrella", "UmbrellaCoatWindy — extra layer"))
        self.assertEqual(self.text("hero-todo-list"), "UntitledMilk")
        self.assertEqual((self.text("cpu-pct"), self.text("mem-pct"), self.text("net-ping")), ("37%", "61%", "9.8"))
        self.assertEqual(self.text("sec-headline"), "AIDE detected file changes; 3 unusual outbound connections; 2 known CVEs on installed packages; "
                                                    "2 unread Arch News items blocking auto-updates")
        self.assertEqual((self.text("sec-fail2ban"), self.text("sec-auditd"), self.text("sec-aide-next")), ("2", "locked", "review"))
        self.assertEqual(self.text("sec-refused"), "12,034")
        self.assertRegex(self.js("return at('sec-refused-stat').title"), r"^12,034 since \d+ \w+ 2\d\d\d")
        self.assertEqual(self.text("pat-detail"), "openssl, lib32-openssl: High risk (CVE-2026-1111) — +1 more")
        self.assertEqual((self.text("bak-headline"), self.text("bak-detail")), ("failed", "Fatal: unable to open repository"))
        self.assertEqual((self.text("pat-containers"), self.js("return at('pat-containers-stat').title.split('\\n').slice(1)")),
                         ("failed", ["arr: toomanyrequests", "immich: server"]))
        self.assertRegex(self.text("temp-mini-rows"), "^86°CCPU 41°CNVME 38°CDISKS$")

    def test_an_array_with_a_drive_missing(self):
        states = copy.deepcopy(self.states)
        disk = states["sensor.khione_disks"]["attributes"]["disks"][0]
        says = "return [...at('disk-rail-rows').firstElementChild.querySelectorAll('.smart-pill, .disk-array')].map((e) => e.textContent)"
        for array, expected in (
                ({"drives": 4, "missing": 0, "rebuilt": None}, ["SMART OK"]),
                ({"drives": 4, "missing": 1, "rebuilt": None},
                 ["3 of 4 drives", "A drive is missing. Replace it before another one fails."]),
                ({"drives": 6, "missing": 2, "rebuilt": None},
                 ["4 of 6 drives", "2 drives are missing. Replace them before another one fails."]),
                ({"drives": 4, "missing": 1, "rebuilt": 0}, ["3 of 4 drives", "Rebuilding onto a new drive: 0% done."])):
            disk["array"] = array
            self.show("home", states)
            self.assertEqual(self.js(says), expected)

    def test_it_keeps_time(self):
        self.show("home", now=9)
        then = self.text("clock")
        self.browser.until("at('clock').textContent !== then", then=then)
        self.js("window.gone = panel; panel.remove()")
        self.assertIsNone(self.js("return gone._clockTimeout"))

    def test_news(self):
        self.show("home")
        stories = self.js("return [...root.querySelectorAll('.feed-item')].map((e) => [e.querySelector('.feed-headline').textContent, e.href, e.rel])")
        self.assertEqual(len(stories), 20)
        self.assertEqual(stories[0], ["rss_bbc story 9 & more", "https://example.org/9", "noopener noreferrer"])
        self.assertEqual([story[0][-13:] for story in stories], sorted((story[0][-13:] for story in stories), reverse=True))

    def test_the_download_apps_and_their_vpn(self):
        now = int(time.time())
        up = {"up": True, "protected": True, "country": "Netherlands", "port": 51413}
        apps = {"sonarr": "running", "lidarr": "running"}
        for state, attributes, downloads, vpn in (
                ("ok", {"down": [], "vpn": up}, "ONLINE", "NETHERLANDS · 51413"),
                ("ok", {"down": [], "vpn": {**up, "port": None}}, "ONLINE", "NETHERLANDS"),
                ("down", {"down": ["lidarr"], "vpn": up}, "1 DOWN", "NETHERLANDS · 51413"),
                ("down", {"down": ["lidarr", "sonarr"], "vpn": up}, "OFFLINE", "NETHERLANDS · 51413"),
                ("vpn", {"down": [], "vpn": {"up": False}}, "ONLINE", "DOWN"),
                ("vpn", {"down": [], "vpn": {"up": True, "protected": False}}, "ONLINE", "EXPOSED"),
                ("ok", {"down": [], "vpn": {"up": True, "protected": None}}, "ONLINE", "UNCHECKED"),
                ("off", {"down": [], "vpn": {}}, "NOT SET UP", "NOT SET UP"),
                ("ok", {"down": [], "vpn": up, "checked_at": now - 3600}, "UNKNOWN", "UNKNOWN")):
            with self.subTest(downloads, vpn=vpn):
                sensor = {"state": state, "attributes": {"checked_at": now, "services": apps, **attributes}}
                self.show("home", {**self.states, "sensor.khione_downloads": sensor})
                self.assertEqual((self.text("svc-downloads-status"), self.text("svc-vpn-status")), (downloads, vpn))

    def test_the_backup(self):
        now = int(time.time())
        for attributes, says, urgent, detail in (
                ({"configured": True, "success": True, "last_run_finished": now - 30 * 3600}, "ok", False, ""),
                ({"configured": True, "success": True, "last_run_finished": now - 3 * 86400}, "too old", True, "Check the khione-backup service log."),
                ({"configured": True, "success": False, "last_run_finished": now, "output_tail": "no room"}, "failed", True, "no room"),
                ({"configured": True, "success": False, "last_run_finished": now}, "failed", True, "Check the khione-backup service log."),
                ({"configured": False, "success": False}, "not set up", False, ""),
                ({}, "unknown", False, "")):
            with self.subTest(attributes):
                self.show("home", {**self.states, "sensor.khione_backup": {"state": "x", "attributes": attributes}})
                self.assertEqual(self.text("bak-headline"), says)
                self.assertEqual(self.js("return at('bak-badge').classList.contains('urgent')"), urgent)
                self.assertEqual(self.js("return at('bak-detail').hidden ? '' : at('bak-detail').textContent"), detail)

    def test_a_new_khione(self):
        self.show("home")
        self.assertEqual(self.text("pat-khione"), "4.0.2 is out")
        self.show("security")
        self.assertEqual(self.text("updates-summary-khione"), "Khione 4.0.2 is out. To install it, open Khione Updates on the Server.")

    def test_a_new_kernel(self):
        self.show("home")
        self.assertEqual((self.text("pat-official"), self.js("return at('pat-official-stat').className")), ("restart", "mini-stat warn"))
        self.show("security")
        self.assertTrue(self.text("updates-summary-official").endswith(". There's a new kernel: restart the Server when it suits you"))

    def test_when_all_is_well(self):
        fine = {name: dict(state) for name, state in self.states.items()}
        for name, changes in {"security": {"aide_status": "clean", "banned_ips": 0, "crowdsec_decisions": 0}, "netwatch": {"unusual_outbound": 0},
                              "system": {"security_updates": 0}, "patching": {"news_unread": 0, "aur_updates": 0, "khione_new": None, "restart_needed": False},
                              "backup": {"success": True}}.items():
            fine[f"sensor.khione_{name}"]["attributes"] = {**fine[f"sensor.khione_{name}"]["attributes"], **changes}
        self.show("home", fine)
        self.assertEqual((self.text("sec-headline"), self.text("bak-headline"), self.text("pat-news")), ("All clear", "ok", "read"))
        self.assertEqual(self.text("pat-khione"), "4.0.0")
        self.assertEqual(self.js("return root.querySelectorAll('.urgent').length"), 0)
        self.show("security", fine)
        self.assertFalse(self.js("return at('critical-banner').checkVisibility()"))
        self.assertEqual(self.text("updates-summary-khione"), "Khione: 4.0.0")
        self.assertNotIn("kernel", self.text("updates-summary-official"))
        self.assertRegex(self.text("aide-summary"), r"^Clean, last checked \d+h ago$")
        self.assertFalse(self.js("return at('btn-aide-accept').checkVisibility()"))
        # The same, from before the collector stopped.
        for old in (int(time.time()) - 7200, None):
            fine["sensor.khione_security"]["attributes"]["checked_at"] = old
            self.show("home", fine)
            self.assertEqual(self.text("sec-headline"), "security data is more than an hour old")
            self.show("security", fine)
            self.assertTrue(self.js("return at('critical-banner').checkVisibility()"))

    def test_when_aide_couldnt_check(self):
        security = self.states["sensor.khione_security"]
        states = {**self.states, "sensor.khione_security": {**security, "attributes": {**security["attributes"], "aide_status": "failed"}}}
        self.show("home", states)
        self.assertTrue(self.text("sec-headline").startswith("AIDE couldn't check for file changes; "))
        self.assertEqual((self.text("sec-aide-next"), self.js("return at('sec-aide-stat').className")), ("failed", "mini-stat warn"))
        self.show("security", states)
        self.assertEqual((self.text("aide-summary"), self.js("return at('dot-aide').className")), ("The check didn't work", "status-dot off"))
        self.assertFalse(self.js("return at('btn-aide-accept').checkVisibility()"), "there's nothing to accept")


class Security(Case):
    ACTIONS = {"btn-update-official": ("khione_update_official", "update_official", "update-action-status"),
               "btn-update-aur": ("khione_update_aur", "update_aur", "update-action-status"),
               "btn-aide-accept": ("khione_aide_accept", "aide_accept", "aide-action-status"),
               "btn-shutdown": ("khione_shutdown", None, "shutdown-action-status")}

    def test_the_buttons(self):
        self.assertEqual({service for service, _, _ in self.ACTIONS.values()}, set(settings()["shell_command"]))
        for button, (service, action, said) in self.ACTIONS.items():
            with self.subTest(button):
                self.show("security", speed=1000)
                self.browser.questions(False)
                self.click(button)
                self.assertEqual((len(self.browser.questions(True)), self.calls()), (1, []))
                self.click(button)
                self.click(button)  # twice: it's off after the first
                self.assertEqual((len(self.browser.questions()), self.calls()), (1, [["shell_command", service]]))
                self.assertEqual(self.text(said), "Running…")
                if not action:
                    continue
                self.update(sensor__khione_actions={"action": action, "started_at": LATELY + 5000, "success": True, "output_tail": "x"})
                self.browser.until("at(said).textContent.startsWith('Done.') && !at(button).disabled", said=said, button=button)
                self.assertEqual(self.text(said), "Done. x" if action == "update_aur" else "Done.")  # that one's worth reading

    def test_when_one_fails(self):
        self.show("security", speed=1000)
        self.click("btn-update-official")
        self.update(sensor__khione_actions={"action": "update_official", "started_at": LATELY + 5000, "success": False, "output_tail": "No space left"})
        self.browser.until("at('update-action-status').textContent === 'Failed: No space left'")

    def test_yesterdays_result_isnt_todays(self):
        self.show("security", speed=1000)
        self.click("btn-update-official")
        self.browser.until("at('update-action-status').textContent.startsWith('Still running')")
        self.assertFalse(self.js("return at('btn-update-official').disabled"))
        self.update(sensor__khione_actions={"action": "update_official", "started_at": LATELY + 5000, "success": True, "output_tail": "x"})
        self.browser.until("at('update-action-status').textContent === 'Done.'")  # it took its time

    def test_hiding_local_traffic(self):
        self.show("security")
        rows = "return [...root.querySelectorAll('.noise-row .guess')].map((e) => e.textContent.split(':')[0])"
        self.assertEqual(self.js(rows), ["EXTERNAL"] * 5 + ["LOCAL"])
        self.click("btn-hide-local")
        self.assertEqual((self.js(rows), self.text("btn-hide-local")), (["EXTERNAL"] * 5, "Show local network traffic"))
        self.js("panel.hass = home(states)", states=self.states)
        self.assertEqual(len(self.js(rows)), 5)
        self.click("btn-hide-local")
        self.assertEqual(len(self.js(rows)), 6)


class Todo(Case):
    CARDS = "return [...root.querySelectorAll('.note-card')].map((c) => [c.querySelector('input').value, c.querySelector('.note-body').innerHTML])"

    def test_notes(self):
        self.show("todo")
        self.browser.until("root.querySelector('.done')")
        self.assertEqual(self.js(self.CARDS), [  # the second is one the Markdown reader can't read
            ["", '<div class="note-body-view" data-action="body-view">broken</div>'],
            ["Milk", '<div class="note-body-view" data-action="body-view"><p class="done">**two** pints\nand bread</p></div>']])
        self.click("btn-add-note")
        self.assertEqual(self.calls(), [["pyscript", "khione_todo_add_card", {}]])

    def test_a_note_cant_bring_a_program(self):
        body = "<img src=x onerror=alert(1)> [a](javascript:alert) [b](https://example.org/)"
        states = {**self.states, "sensor.khione_todo_cards": {"state": "1", "attributes": {"cards": [{"id": "a", "title": "x", "body": body}]}}}
        self.show("todo", states)
        self.browser.until("root.querySelector('.done')")
        self.assertIn('<p class="done">&lt;img src=x onerror=alert(1)&gt; a <a href="https://example.org/">b</a></p>', self.js(self.CARDS)[0][1])

    def test_before_the_markdown_reader_is_there(self):
        """No internet: your words, as you wrote them."""
        states = {**self.states, "sensor.khione_todo_cards": {"state": "1", "attributes": {"cards": [{"id": "a", "title": "x", "body": "a <b>\nc"}]}}}
        self.browser.files["/marked.js"] = b"throw 1"
        try:
            self.show("todo", states)
            self.assertIn("a &lt;b&gt;<br>c", self.js(self.CARDS)[0][1])
        finally:
            self.browser.files["/marked.js"] = MARKED

    def test_editing(self):
        self.show("todo")
        id = self.states["sensor.khione_todo_cards"]["attributes"]["cards"][1]["id"]
        self.js("root.querySelectorAll('.note-body-view')[1].click()")
        self.assertEqual(self.js("return [root.activeElement.value, root.activeElement.selectionStart]"), ["**two** pints\nand bread", 23])
        self.js("root.activeElement.value = 'three'")
        self.update(sensor__other={})  # something else changes while you're typing
        self.assertEqual(self.js("return root.activeElement.value"), "three")
        self.js("root.activeElement.blur()")
        self.assertEqual(self.calls(), [["pyscript", "khione_todo_save_card", {"id": id, "title": "Milk", "body": "three"}]])
        self.show("todo")
        self.js("const title = root.querySelectorAll('.note-title')[1]; title.focus(); title.value = 'Oat milk'; title.blur()")
        self.assertEqual(self.calls(), [["pyscript", "khione_todo_save_card", {"id": id, "title": "Oat milk", "body": "**two** pints\nand bread"}]])

    # khione_todo.py, a while away: it reads all the notes, and writes them all back when it's done.
    FAR_AWAY = """
        let file = JSON.stringify([{id: "a", title: "", body: ""}]);
        const now = () => ({"sensor.khione_todo_cards": {state: "1", attributes: {cards: JSON.parse(file)}}});
        const make = () => Object.assign(home(now()), {callService: async (_, service, data) => {
          let cards = JSON.parse(file);
          calls.push(service);
          await new Promise((r) => setTimeout(r, 40));
          if (service === "khione_todo_add_card") cards.unshift({id: "b", title: "", body: ""});
          if (service === "khione_todo_save_card") Object.assign(cards.find((c) => c.id === data.id), data);
          if (service === "khione_todo_delete_card") cards = cards.filter((c) => c.id !== data.id);
          file = JSON.stringify(cards);
          panel.hass = make();
        }});
        window.saved = () => JSON.parse(file).map((c) => [c.id, c.title, c.body]);
        window.type = (what, text) => { const box = root.querySelector(what); box.focus(); box.value = text; box.blur(); };
        panel.hass = make();"""

    def test_nothing_typed_is_lost_when_home_assistant_takes_a_while(self):
        self.show("todo")
        self.js(self.FAR_AWAY)
        self.js("type('.note-title', 'Shopping'); root.querySelector('.note-body-view').click()")
        self.assertEqual(self.js("return root.querySelector('.note-title').value"), "Shopping")
        self.js("type('.note-body-edit', 'milk'); panel.hass = panel._hass; root.querySelector('.note-body-view').click()")
        self.assertEqual(self.js("return root.activeElement.value"), "milk")
        self.js("type('.note-body-edit', 'milk, bread')")
        self.browser.until("calls.length === 3 && saved()[0][2] === 'milk, bread'")
        self.assertEqual(self.js("return saved()"), [["a", "Shopping", "milk, bread"]])

    def test_two_things_at_once(self):
        self.show("todo")
        self.js(self.FAR_AWAY)
        self.js("type('.note-title', 'Shopping'); at('btn-add-note').click()")
        self.browser.until("calls.length === 2 && saved().length === 2")
        self.assertEqual(self.js("return saved()"), [["b", "", ""], ["a", "Shopping", ""]])

    def test_after_one_that_failed_the_next_still_goes(self):
        self.show("todo")
        self.js("window.refuse = true; type = (text) => { const box = root.querySelector('.note-title'); box.focus(); box.value = text; box.blur(); }; type('x')")
        self.js("window.refuse = false; type('y')")
        self.assertEqual([call[2]["title"] for call in self.calls()], ["x", "y"])

    def test_deleting(self):
        self.show("todo")
        self.browser.questions(False)
        self.js("root.querySelector('.note-delete').click()")
        self.assertEqual(self.calls(), [])
        self.browser.questions(True)
        self.js("root.querySelector('.note-delete').click()")
        self.assertEqual(self.calls(), [["pyscript", "khione_todo_delete_card",
                                         {"id": self.states["sensor.khione_todo_cards"]["attributes"]["cards"][0]["id"]}]])


class Meals(Case):
    def fill(self, **values):
        self.js("for (const [id, value] of Object.entries(values)) { at(id).value = value; at(id).dispatchEvent(new Event('input')); }",
                values={name.replace("_", "-"): value for name, value in values.items()})

    def test_what_it_says(self):
        self.show("meals")
        today = self.states["sensor.khione_meals_today"]
        self.assertIn(f"Today is {today['state']} · Week {today['attributes']['week']} of 12", self.text("hero-sub"))
        self.assertEqual(self.text("today-dinner"), today["attributes"]["dinner"])
        self.assertEqual(self.js("return root.querySelectorAll('#week-tbody tr').length"), 7)
        self.assertEqual(self.js("return root.querySelectorAll('#week-tbody .today').length"), 1)
        self.assertEqual(self.text("weight-progress-note"), "47% of the way to goal")
        self.assertIn("Lost 7kg · 8kg to go", self.text("weight-figs"))
        self.assertEqual([self.text(f"target-{what}") for what in ("kcal", "protein", "weight")],
                         ["1,800 kcal a day", "120g protein a day", "90 → 75kg weight goal"])
        self.assertEqual(self.js("return [at('weight-input').value, at('weight-output').textContent]"), ["83", "83.0kg"])
        self.assertEqual(self.js("return root.querySelectorAll('.recipe').length"), 34)

    def test_without_a_goal(self):
        with tempfile.TemporaryDirectory() as folder:
            states = dict(self.states)
            meals = Pyscript("khione_meals.py", folder, states)
            meals.khione_meals_log_weight(kg=48.5)
        self.show("meals", states)
        self.assertEqual(self.text("target-weight"), "No weight goal set")
        self.assertNotIn("to go", self.text("weight-figs"))
        self.assertEqual(self.js("return [at('weight-progress').hidden, at('weight-input').value, at('profile-goal').value]"),
                         [True, "48.5", ""])

    def test_logging_a_weight(self):
        self.show("meals")
        self.fill(weight_input=81.5)
        self.assertEqual(self.text("weight-output"), "81.5kg")
        self.update(sensor__other={})
        self.assertEqual(self.js("return at('weight-input').value"), "81.5")
        self.js("at('log-weight-btn').click(); at('log-weight-btn').click()")
        self.browser.until("at('weight-confirm').textContent.trim() === 'Logged 81.5kg for today.' && !at('log-weight-btn').disabled")
        self.assertEqual(self.calls(), [["pyscript", "khione_meals_log_weight", {"kg": 81.5}]])
        self.js("refuse = true")
        self.click("log-weight-btn")
        self.browser.until("at('weight-confirm').textContent.startsWith(\"Couldn't log that\")")

    def test_the_profile(self):
        self.show("meals")
        for wrong in ({"profile_age": ""}, {"profile_age": 5}, {"profile_height": 30}, {"profile_goal": 9}, {"profile_kcal": ""}):
            self.fill(**{"profile_age": 40, "profile_height": 180, "profile_goal": 75, "profile_kcal": 2000, **wrong})
            self.click("save-profile-btn")
            self.browser.until("!at('save-profile-btn').disabled")
            self.assertEqual(self.calls(), [], wrong)
        self.fill(profile_age=40, profile_height=180, profile_sex="female", profile_activity="1.55", profile_kcal=2000, profile_goal="")
        self.click("save-profile-btn")
        self.browser.until("at('profile-confirm').textContent.trim() === 'Profile saved.'")
        self.assertEqual(self.calls(), [["pyscript", "khione_meals_save_profile", {
            "age": 40, "height_cm": 180, "sex": "female", "activity": "1.55", "kcal": 2000, "protein": 120, "goal_kg": None}]])
        # and Home Assistant's side takes each of the choices
        with tempfile.TemporaryDirectory() as folder:
            script = Pyscript("khione_meals.py", folder, {})
            for activity in self.js("return [...at('profile-activity').options].map((o) => o.value)"):
                script.khione_meals_save_profile(**{**self.calls()[0][2], "activity": activity})
            self.assertEqual(script.errors, [])

    def test_other_weeks(self):
        self.show("meals")
        for button in ("week-prev-btn", "week-today-btn", "week-next-btn"):
            self.click(button)
            self.browser.until("!at(button).disabled", button=button)
        self.assertEqual(self.calls(), [["pyscript", f"khione_meals_preview_{service}", {}] for service in ("prev", "today", "next")])


class Recipes(Case):
    FIELDS = ("id", "name", "mealtype", "kcalmin", "kcalmax", "proteinmin", "proteinmax", "batch", "ingredients", "instructions")

    def save(self):
        self.js("root.getElementById('recipeForm').querySelector('button[type=submit]').click()")

    def edit(self, id):
        self.js("root.querySelector(`[data-edit='${id}']`).click()", id=id)

    def test_the_library(self):
        self.show("recipes")
        count = "return root.querySelectorAll('.rcard').length"
        self.assertEqual((self.js(count), self.text("libraryCount")), (34, "34 recipes"))
        for kind, number in {"breakfast": 6, "lunch": 6, "snack": 4, "dinner": 18, "all": 34}.items():
            self.js("root.querySelector(`[data-filter=${kind}]`).click()", kind=kind)
            self.assertEqual((self.js(count), self.text(f"tab-n-{kind}")), (number, str(number)))

    def test_edit_then_save_sends_the_same_recipe_back(self):
        """For every one of them, all the way round: page, Home Assistant, file."""
        self.show("recipes")
        with tempfile.TemporaryDirectory() as folder:
            script = Pyscript("khione_meals.py", folder, {})
            before = script.load_recipes()
            for recipe in before:
                self.js("calls.length = 0")
                self.edit(recipe["id"])
                self.save()
                self.browser.until("at('formStatus').textContent.startsWith('Saved')")
                (_, service, sent), = self.calls()
                self.assertEqual(service, "khione_meals_save_recipe")
                getattr(script, service)(**sent)
            self.assertEqual((script.errors, script.load_recipes()), ([], before))

    def test_what_has_to_be_filled_in(self):
        self.show("recipes")
        self.save()
        self.assertEqual((self.text("err-name"), self.text("err-mealtype")), ("Name is required.", "Choose a meal type."))
        self.edit("beans-on-toast")
        self.assertEqual(self.text("err-name"), "")
        for field, wrong in (("kcalmin", 500), ("kcalmax", 5000), ("proteinmax", 400), ("batch", 21)):
            self.edit("beans-on-toast")
            self.js("const f = at('f-' + field); f.removeAttribute('min'); f.removeAttribute('max'); f.value = wrong", field=field, wrong=wrong)
            self.save()
            self.assertIn("must be between", self.text("formStatus"))
        self.assertEqual(self.calls(), [])

    def test_when_saving_fails(self):
        self.show("recipes")
        self.edit("beans-on-toast")
        self.js("refuse = true")
        self.save()
        self.browser.until("at('formStatus').textContent.startsWith('Save failed')")
        self.assertFalse(self.js("return root.querySelector('button[type=submit]').disabled"))

    def test_deleting(self):
        self.show("recipes")
        self.click("deleteBtn")
        self.assertIn("already exists", self.text("formStatus"))
        used = next(r["id"] for r in self.states["sensor.khione_meals_recipes_dinner"]["attributes"]["recipes"] if r["in_use"])
        self.edit(used)
        self.click("deleteBtn")
        self.assertIn("still used in the meal plan", self.text("formStatus"))
        self.edit("beans-on-toast")
        self.click("deleteBtn")
        self.assertEqual(self.text("confirmName"), "Beans on toast")
        self.click("confirmNo")
        self.assertEqual((self.calls(), self.js("return at('confirmRow').checkVisibility()")), ([], False))
        self.click("deleteBtn")
        self.click("confirmYes")
        self.assertEqual(self.calls(), [["pyscript", "khione_meals_delete_recipe", {"id": "beans-on-toast"}]])

    def test_a_new_one(self):
        self.show("recipes")
        self.edit("beans-on-toast")
        self.click("newBtn")
        self.assertEqual(self.js("return fields.map((f) => at('f-' + f).value)", fields=self.FIELDS)[:3], ["", "", ""])


class Plants(Case):
    def test_what_it_says(self):
        self.show("plants")
        cards = self.js("return [...root.querySelectorAll('.card')].map((c) => [c.querySelector('h3').textContent, c.querySelector('.status-msg').textContent,"
                        "c.querySelector('.leaves use').getAttribute('href')])")
        self.assertEqual(cards, [
            ["Cactus", "Too wet — let it dry out", "#leaf-succulent"], ["Chinese Fern", "Needs watering now!", "#leaf-fern"],
            ["English Ivy", "Well watered", "#leaf-generic"], ["Jade", "Happy and hydrated", "#leaf-succulent"],
            ["Monstera", "Getting thirsty — water soon", "#leaf-monstera"], ["Pothos", "Very moist — ease off watering", "#leaf-generic"]])
        self.assertEqual(self.text("plant-count"), "Showing 6 plants")


class Weather(Case):
    def test_what_it_says(self):
        self.show("weather", now=12)
        self.assertEqual((self.text("hero-temp"), self.text("hero-cond-text")), ("12°", "Lightning, rain"))
        self.assertEqual(self.js("return [...root.querySelectorAll('.metric-val')].map((e) => e.textContent)"),
                         ["81%", "34 km/h N", "1 · Low", "0.4 mm", "1009 hPa"])
        self.assertEqual(self.js("return [...root.querySelectorAll('.metric-label')].map((e) => e.textContent)"),
                         ["Humidity", "Wind", "UV index", "Rain, next hr", "Pressure"])
        self.assertEqual((self.text("arc-sunrise-label"), self.text("arc-sunset-label"), self.text("daylight-duration")),
                         ("Sunrise 08:30", "Sunset 16:30", "8h 0m of daylight today"))
        self.assertEqual((self.js("return root.querySelectorAll('.hour-dot').length"), self.js("return root.querySelectorAll('.day').length")), (24, 6))
        self.assertEqual((self.text("hero-hi"), self.text("hero-lo"), self.text("week-sub")), ("H: 9°", "L: 2°", "2° – 14° this week"))
        self.assertIn("i-sun-core", self.js("return at('arc-now-icon').innerHTML"))

    def test_the_picture_is_of_the_weather(self):
        for condition, hour, shown in (("sunny", 12, "i-sun-core"), ("clear-night", 23, "i-moon-body"), ("pouring", 12, "i-drop"), ("snowy", 12, "i-flake")):
            states = {**self.states, "weather.home": {**self.states["weather.home"], "state": condition}}
            self.show("weather", states, now=hour)
            self.assertIn(f"#{shown}", self.js("return at('hero-icon-svg').innerHTML"), condition)

    def test_a_forecast_with_holes(self):
        self.show("weather")
        now = datetime.now().astimezone().isoformat()
        hole = {"datetime": now, "condition": None}
        self.forecast([{**hole, "temperature": 5}, hole, {**hole, "temperature": 9}], [{**hole, "temperature": 9}, hole, {**hole, "templow": 1}])
        self.check("holes")
        self.assertEqual(self.js("return [...root.querySelectorAll('.hour-temp')].map((e) => e.textContent)"), ["5°", "—", "9°"])
        self.forecast([hole], [hole])
        self.check("nothing but holes")

    def test_leaving_and_coming_back(self):
        self.show("weather")
        self.assertEqual(self.js("return listeners.map((l) => l.message)"), [
            {"type": "weather/subscribe_forecast", "entity_id": "weather.home", "forecast_type": kind} for kind in ("hourly", "daily")])
        self.browser.until("panel._radarTickTimer")
        self.js("window.kept = panel; panel.remove()")
        self.assertEqual(self.js("return [left, kept._radarTickTimer, kept._radarRefreshInterval]"), [2, None, None])
        self.js("document.body.append(kept); kept.hass = home(states)", states=self.states)
        self.browser.until("kept._radarTickTimer && kept._radarRefreshInterval")
        self.assertEqual(self.js("return listeners.length"), 4)

    def test_the_rain_radar(self):
        self.show("weather", speed=100)
        self.browser.until("window.maps && maps.frames.length > 12")
        frames = self.js("return maps.frames")
        self.assertEqual(self.js("return maps.views"), [[[51.5, -0.1], 9]])
        self.assertIn("arcgisonline", frames[0])
        # The last eight of what was and the three to come, round and round, on one layer.
        self.assertEqual({re.search(r"/v2/(\w+/\d+)/", frame)[1] for frame in frames[1:]},
                         {f"radar/{n}" for n in range(4, 12)} | {f"soon/{n}" for n in range(3)})
        self.click("radar-play")
        self.assertEqual((self.text("radar-play-label"), self.js("return panel._radarTickTimer")), ("Play", None))
        self.js("at('radar-scrub').value = 0; at('radar-scrub').dispatchEvent(new Event('input'))")
        self.assertIn("/v2/radar/4/", self.js("return maps.frames.at(-1)"))
        self.assertRegex(self.text("radar-updated"), "^observed ")

    def test_no_radar(self):
        self.browser.files["/radar.json"] = b"{}"
        try:
            self.show("weather")
            self.browser.until("at('radar-updated').textContent === 'radar unavailable right now'")
            self.check("no radar")
        finally:
            self.browser.files["/radar.json"] = RADAR


if __name__ == "__main__":
    unittest.main()

"""Is everything Khione fetches still there? Packages, containers, themes and links, asked of the
sites themselves. Kept away from the other tests, which never go online:

    python3 -I tools/tests/online/test_still_there.py -v

Something that's gone fails. A site that's down, slow or tired of questions is only mentioned.
"""
import base64
import hashlib
import http.client
import importlib.machinery
import importlib.util
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tools/tests"))
import pretend_machine

EDITIONS = pretend_machine.EDITIONS
MIRROR = "https://geo.mirror.pkgbuild.com/{0}/os/x86_64/{0}.{1}"
REPOS = ("core", "extra", "multilib")
COMMON = (REPO / "payload/common/lib/common.sh").read_text()
INSTALL = (REPO / "payload/install.sh").read_text()
CALAMARES = REPO / "iso-common/calamares/PKGBUILD"


class Unreachable(unittest.SkipTest):
    """Nobody can say: the site didn't answer, or didn't want to."""


def ask(url, headers=(), method="GET", tries=3):
    """(status, headers, body). Gone is an answer too."""
    request = urllib.request.Request(url, method=method, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) link-check", **dict(headers)})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(request, timeout=30) as reply:
                return reply.status, reply.headers, reply.read() if method == "GET" else b""
        except urllib.error.HTTPError as error:
            error.close()
            if error.code in (401, 404, 410):
                return error.code, error.headers, b""
            why = f"HTTP {error.code}"
        except (OSError, http.client.HTTPException) as error:
            why = str(getattr(error, "reason", error))
            if "Name or service not known" in why or "No address associated" in why:
                return 0, {}, b""  # nobody of that name any more
        time.sleep(3 * attempt + 1)
    raise Unreachable(f"{url}: {why}")


def lists(edition):
    script = 'source "$1"; for list in OFFICIAL_PACKAGES AUR_PACKAGES FLATPAK_PACKAGES SERVICES_ENABLE; do declare -n l=$list; echo "${l[*]-}"; done'
    out = subprocess.run(["bash", "-c", script, "_", REPO / "payload/editions" / edition / "mode.sh"], capture_output=True, text=True, check=True)
    return [line.split() for line in out.stdout.split("\n")[:4]]


@unittest.skipUnless(shutil.which("pacman"), "needs pacman")
class Packages(unittest.TestCase):
    """Against today's package lists, not this computer's."""

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)
        (cls.folder / "db/sync").mkdir(parents=True)
        (cls.folder / "db/local").mkdir()
        (cls.folder / "db/local/ALPM_DB_VERSION").write_text("9\n")
        (cls.folder / "pacman.conf").write_text("[options]\nArchitecture = x86_64\nSigLevel = Never\n"
                                                + "".join(f"[{repo}]\nServer = {MIRROR.format(repo, 'db').rsplit('/', 1)[0]}\n" for repo in REPOS))
        cls.owns, cls.groups, cls.gives = {}, {}, set()
        for repo in REPOS:
            (cls.folder / f"db/sync/{repo}.db").write_bytes(ask(MIRROR.format(repo, "db"))[2])
            files = cls.folder / f"{repo}.files"
            files.write_bytes(ask(MIRROR.format(repo, "files"))[2])
            with tarfile.open(files) as inside:
                for entry in inside:
                    if entry.isfile():
                        about = inside.extractfile(entry).read().decode()
                        name = entry.name.split("/")[0].rsplit("-", 2)[0]
                        if entry.name.endswith("/files"):
                            cls.owns[name] = set(about.splitlines()[1:])
                        else:
                            fields = dict(re.findall(r"%(\w+)%\n(.*?)(?:\n\n|\Z)", about, re.S))
                            cls.gives |= {name, *(re.split("[<>=]", given)[0] for given in fields.get("PROVIDES", "").split("\n"))}
                            for group in fields.get("GROUPS", "").split():
                                cls.groups.setdefault(group, set()).add(name)

    def resolve(self, names):
        """Everything pacman would install for these on an empty computer, or why it can't."""
        done = subprocess.run(["pacman", "-Sp", "--noconfirm", "--print-format", "%n", "--dbpath", self.folder / "db", "--config", self.folder / "pacman.conf",
                               *names], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return set(done.stdout.split())

    def test_each_editions_can_be_installed_together(self):
        for edition in EDITIONS:
            with self.subTest(edition):
                self.assertGreater(len(self.resolve(["base", "base-devel", *lists(edition)[0]])), 400)

    def test_the_isos_own(self):
        names = [line for line in (REPO / "iso-common/packages.x86_64").read_text().splitlines() if line and not line.startswith("#")]
        self.resolve([name for name in names if name != "calamares"])  # built from its recipe, by build-iso.sh
        needs = subprocess.run(["bash", "-euc", 'source "$1"; printf "%s\n" "${depends[@]}" "${makedepends[@]}"', "_", CALAMARES],
                               capture_output=True, text=True, check=True).stdout.split()
        self.resolve(["base-devel", *needs])

    def test_what_the_isos_installer_starts_with(self):
        """Before common.sh is there: everything khione-install can hand to pacstrap."""
        loader = importlib.machinery.SourceFileLoader("khione_install", str(REPO / "iso-common/airootfs/usr/local/bin/khione-install"))
        program = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(program)
        self.resolve([*program.PACKAGES, *(each[2] for each in program.EDITIONS.values()), *program.MICROCODE.values(), *program.FOR_FILESYSTEM.values(), "cryptsetup"])

    def test_what_the_installer_adds(self):
        """The packages common.sh asks for by name, on the way."""
        asked = set()
        for command in re.findall(r"pacman -S --needed --noconfirm ((?:[^\n]*\\\n)*[^\n]*)", COMMON):
            asked |= {word for word in re.sub(r"\\\n", " ", command).split() if re.fullmatch(r"[a-z0-9][\w.+-]*", word)}
        drivers = re.search(r"^gpu_driver_packages\(\) \{\n(.*?)^\}", COMMON, re.M | re.S)[1]
        asked |= {word for words in re.findall(r"pkgs\+=\(([^)]*)\)", drivers) for word in words.split()}
        self.assertIn("vulkan-radeon", asked)
        self.assertIn("extra-cmake-modules", asked)
        self.assertEqual({name for name in asked - {"true", "yabridge"} if name not in self.gives}, set())

    def test_the_aurs(self):
        # yay takes one from Arch's own packages when it has moved there.
        wanted = {name for edition in EDITIONS for name in lists(edition)[1]} - self.gives | {"yay"}
        found = self.aur(wanted)
        self.assertEqual(wanted - set(found), set(), "gone from the AUR")
        needs = {re.split("[<>=]", need)[0] for package in found.values() for kind in ("Depends", "MakeDepends") for need in package.get(kind, ())}
        needs = {need for need in needs if need not in self.gives and ".so" not in need} - set(found)
        self.assertEqual(needs - set(self.aur(needs)) - self.given_by_the_aur(needs), set(), "something they need is gone")
        for name in sorted(wanted):
            if found[name]["OutOfDate"]:
                print(f"\n  {name} is marked out of date in the AUR since {time.strftime('%Y-%m-%d', time.gmtime(found[name]['OutOfDate']))}", end="")
            if not found[name]["Maintainer"]:
                print(f"\n  {name} has nobody looking after it in the AUR", end="")

    def aur(self, names):
        if not names:
            return {}
        query = urllib.parse.urlencode([("arg[]", name) for name in sorted(names)])
        return {package["Name"]: package for package in json.loads(ask(f"https://aur.archlinux.org/rpc/v5/info?{query}")[2])["results"]}

    def given_by_the_aur(self, names):
        return {name for name in names if json.loads(ask(f"https://aur.archlinux.org/rpc/v5/search/{urllib.parse.quote(name)}?by=provides")[2])["results"]}

    def test_they_still_hold_what_the_installer_looks_for(self):
        """The pretend computer the other tests install on is only worth something if real packages
        bring the same programs, services and settings."""
        for package, files in pretend_machine.PACKAGES.items():
            if package not in self.gives and package not in self.groups:
                continue  # from the AUR
            there = set().union(*(self.owns[name] for name in self.resolve([package])))
            there |= {re.sub(r"\.[0-9a-f]{20}(?=\.css$)", "", path) for path in there}  # a new number every version
            for path in files:
                if not path.endswith("/.keep"):
                    with self.subTest(package=package, path=path):
                        self.assertTrue(path in there, "not in it")

    def test_services_an_edition_turns_on_are_in_its_packages(self):
        ours = {path.name for path in (REPO / "payload").rglob("*.*") if path.suffix in (".service", ".timer", ".path", ".socket")}
        ours |= set(re.findall(r"/etc/systemd/system/([\w@.-]+)", COMMON + (REPO / "payload/common/lib/security.sh").read_text()))
        for edition in EDITIONS:
            official, aur, _, services = lists(edition)
            names = self.resolve(["base", *official, *(name for name in aur if name in self.gives)])
            there = {path.rsplit("/", 1)[1] for name in names for path in self.owns[name] if "/systemd/system/" in path}
            self.assertEqual({re.sub("@.*(?=\\.)", "@", service) for service in services} - ours - there, set(), edition)


def addresses():
    """Every address in the README, the guides and the programs that somebody can go to: {address: file}."""
    found = {}
    skip = ("dotfiles", "fonts", "splash", "efiboot", "grub", "syslinux")
    listed = subprocess.run(["git", "-C", REPO, "ls-files", "README.md", "payload", "iso-common/airootfs/etc/motd"], capture_output=True, text=True, check=True).stdout
    for name in listed.splitlines():
        path = REPO / name
        if path.suffix in (".png", ".jpg", ".svg", ".knsv", ".gz", ".xz", ".so") or any(part in name for part in skip) or not path.is_file():
            continue
        for url in re.findall(r"https?://[^\s\"'`<>\\|]+", path.read_text()):
            url = re.sub(r"[).,;:!}\]]+$", "", url) if "(" not in url else url
            host = urllib.parse.urlsplit(url).hostname if "[" not in url else None
            if not host or re.search(r"[{}$@*]", url) or "." not in host or re.fullmatch(r"[\d.]+", host) or host.endswith((".local", ".example")):
                continue
            found.setdefault(url, name)
    return found


# Names for a kind of file, not places. And the starts of addresses, which programs add to.
NAMES = ("http://www.w3.org/", "http://torznab.com/", "http://www.newznab.com/", "http://www.freedesktop.org/standards/PolicyKit/")
STARTS = ("https://api.acoustid.org/", "https://api.lidarr.audio/", "https://musicbrainz.org/ws/", "https://fonts.gstatic.com", "https://fonts.googleapis.com",
          "https://tilecache.rainviewer.com", "https://music.youtube.com/watch", "https://codeload.github.com/", "https://aur.archlinux.org/yay.git")


class Links(unittest.TestCase):
    def test_they_lead_somewhere(self):
        urls = {url: name for url, name in addresses().items() if not url.startswith(NAMES + STARTS)}
        self.assertGreater(len(urls), 25)
        gone, unsure = [], []

        def look(url):
            try:
                if ask(url)[0] in (0, 404, 410):
                    gone.append(f"{urls[url]}: {url}")
            except Unreachable as error:
                unsure.append(str(error))

        with ThreadPoolExecutor(8) as several:
            list(several.map(look, urls))
        for line in sorted(unsure):
            print(f"\n  no answer from {line}", end="")
        self.assertEqual(sorted(gone), [])


class Containers(unittest.TestCase):
    ANY = ", ".join(f"application/vnd.{kind}+json" for kind in ("oci.image.index.v1", "docker.distribution.manifest.list.v2",
                                                                "oci.image.manifest.v1", "docker.distribution.manifest.v2"))

    def manifest(self, image):
        name, _, digest = image.partition("@")
        first, _, rest = name.partition("/")
        host, name = (first, rest) if "." in first else ("docker.io", name)
        name, _, tag = name.partition(":")
        url = f"https://{'registry-1.docker.io' if host == 'docker.io' else host}/v2/{name}/manifests/{digest or tag or 'latest'}"
        status, headers, body = ask(url, {"Accept": self.ANY})
        if status == 401:
            said = dict(re.findall(r'(\w+)="([^"]*)"', headers["WWW-Authenticate"]))
            query = urllib.parse.urlencode({"service": said.get("service", ""), "scope": said.get("scope", f"repository:{name}:pull")})
            token = json.loads(ask(f"{said['realm']}?{query}")[2])
            status, headers, body = ask(url, {"Accept": self.ANY, "Authorization": f"Bearer {token.get('token') or token['access_token']}"})
        return status, json.loads(body or "{}")

    def test_they_can_be_pulled(self):
        text = "\n".join(path.read_text() for path in [*(REPO / "payload/editions/server").glob("*/docker-compose.yml"),
                                                       REPO / "payload/editions/server/home-assistant.service"])
        images = set(re.findall(r"^\s*image: (\S+)", text, re.M)) | set(re.findall(r"docker pull ([\w./:-]+)", text))
        self.assertGreater(len(images), 14)
        for image in sorted(images):
            with self.subTest(image):
                status, manifest = self.manifest(re.sub(r"\$\{\w+:-(\w+)\}", r"\1", image))
                self.assertEqual(status, 200)
                if "manifests" in manifest:
                    self.assertIn("amd64", {each["platform"]["architecture"] for each in manifest["manifests"]})


class Others(unittest.TestCase):
    def test_flathub(self):
        for app in {name for edition in EDITIONS for name in lists(edition)[2]}:
            self.assertEqual(ask(f"https://flathub.org/api/v2/appstream/{app}")[0], 200, app)

    def test_sources_that_are_built_here(self):
        address, ref = (re.search(rf"{name}:-([^}}]+)", INSTALL)[1] for name in ("KARA_GIT_URL", "KARA_GIT_REF"))
        self.assertEqual(ask(f"{address.removesuffix('.git')}/archive/{ref}.tar.gz", method="HEAD")[0], 200)
        calamares = subprocess.run(["bash", "-euc", 'source "$1"; echo "$source"', "_", CALAMARES], capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(ask(calamares, method="HEAD")[0], 200, calamares)
        self.assertEqual(ask("https://aur.archlinux.org/yay.git/info/refs?service=git-upload-pack")[0], 200)

    def test_yamis(self):
        """In a folder of its own, which the installer takes it out of."""
        status, _, body = ask(re.search(r"YAMIS_URL:-([^}]+)", INSTALL)[1])
        self.assertEqual(status, 200)
        with tarfile.open(fileobj=io.BytesIO(body)) as archive:
            names = archive.getnames()
        self.assertEqual(len({name.split("/")[0] for name in names}), 1)
        self.assertIn("index.theme", {name.partition("/")[2] for name in names})

    def test_konsave(self):
        version = re.search(r"pipx install --force konsave==([\d.]+)", COMMON)[1]
        self.assertEqual(ask(f"https://pypi.org/pypi/konsave/{version}/json")[0], 200)

    def test_the_dashboards_scripts_are_the_same_files(self):
        """A browser won't run one that has changed."""
        pages = "".join(path.read_text() for path in (REPO / "payload/editions/server/ha-dashboard/panels").iterdir())
        scripts = re.findall(r'src: "([^"]+)",\s+integrity: "sha384-([^"]+)"', pages)
        self.assertEqual(len(scripts), 2)
        for url, wanted in scripts:
            self.assertEqual(base64.b64encode(hashlib.sha384(ask(url)[2]).digest()).decode(), wanted, url)

    @unittest.skipUnless(shutil.which("7z"), "needs 7z")
    def test_fl_studios_installer_is_still_recognised(self):
        """Its newest one, by what khione-fl-studio looks for. That's in the first part of the file."""
        status, _, start = ask("https://support.image-line.com/redirect/flstudio_win_installer", {"Range": "bytes=0-399999"})
        self.assertEqual((status, len(start)), (206, 400000))
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "flstudio.exe"
            file.write_bytes(start)
            about = subprocess.run(["7z", "l", file], capture_output=True, text=True, check=False).stdout.splitlines()
        self.assertIn("ProductName: FL Studio", about)
        self.assertRegex(next(line for line in about if line.startswith("ProductVersion: ")), r"^ProductVersion: \d\d\.")

    def test_jellyfins_plugins(self):
        path = REPO / "payload/editions/server/jellyfin-plugins/khione-jellyfin-plugins"
        loader = importlib.machinery.SourceFileLoader("khione_jellyfin_plugins", str(path))
        tool = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        sys.path.insert(0, str(REPO / "payload/editions/server/lib"))
        loader.exec_module(tool)
        there = set()
        # Jellyfin's own list, which it knows by itself, then the ones Khione adds.
        for url in ("https://repo.jellyfin.org/files/plugin/manifest.json", *tool.REPOS.values()):
            status, _, body = ask(url, {"User-Agent": "Jellyfin-Server/10.11.0"})
            self.assertEqual(status, 200, url)
            there |= {tool.guid(plugin["guid"]) for plugin in json.loads(body.decode("utf-8-sig"))}
        self.assertEqual({name for guid, name in tool.PLUGINS.items() if guid not in there}, set())


if __name__ == "__main__":
    unittest.main()

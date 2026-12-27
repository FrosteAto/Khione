"""What each version of Khione installs: payload/versions/<edition>.json.

An update needs it to tell a setting nobody touched from one somebody changed, and to take away
what Khione has stopped shipping. It's made by installing the version on pretend computers
(tools/tests/pretend_machine.py): three each, as some files differ by person and graphics card,
and some every time.
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "tools/tests"), str(REPO / "payload/common/updates")]
import khione_update as ku
import pretend_machine as pretend

LISTS = REPO / "payload/versions"
KINDS = ("packages", "services", "firewall", "files")
# Logs, downloads, accounts, what the test itself brings, and what's as big as it is unlikely to be edited.
LEFT_OUT = re.compile(r"""
    usr/(bin|lib|include)/ | usr/share/(zoneinfo$|icons/(?!default/)) | etc/\.git | etc/(passwd|shadow|group|gshadow)-?$ | etc/\.pwd\.lock
  | etc/(localtime|hostname|sudoers|login\.defs|ld\.so\S*) | etc/khione/release | var/(?!lib/hass/|lib/arr/) | root/ | .*/__pycache__/
  | ~/\.(cache|icons|themes)/ | ~/\.config/konsave/ | ~/\.local/src/ | ~/\.local/share/(konsave|icons)/ | ~/\.local/bin/konsave$
""", re.X)
# Applying a theme spreads its files over the home folder. An update leaves the person's look as it is.
THEME_STEP = re.compile(r"^(\s*)apply_theme_via_switcher_required ", re.M)

# Run as root of the pretend computer: every file and link, with its code.
READ = """
import json, os, sys
sys.path.insert(0, "/pretend")
import khione_update as ku
user, found = sys.argv[1], {}
for top in ("etc", "usr/local", "usr/share", "var", f"home/{user}"):
    for folder, folders, files in os.walk(f"/{top}"):
        for name in files + [each for each in folders if os.path.islink(f"{folder}/{each}")]:
            path = f"{folder}/{name}"
            link = os.path.islink(path)
            content = os.readlink(path).encode() if link else open(path, "rb").read() if os.path.isfile(path) else b""
            shown = path[1:].replace(f"home/{user}/", "~/", 1) if path.startswith(f"/home/{user}/") else path[1:]
            found[shown] = [ku.fingerprint(content, user, link), link and content == b"/dev/null"]
json.dump(found, sys.stdout)
"""


def made_by_packages(user):
    """What's there without Khione, with its code. It only counts once Khione has changed it."""
    here = {f"etc/{name}": text.replace("@USER@", user) for name, text in pretend.ETC.items()}
    for files in pretend.PACKAGES.values():
        here |= {name: text for name, text in files.items() if isinstance(text, str)}
    return {name: ku.fingerprint(text.encode(), user) for name, text in here.items()}


def installed(source, edition, user="tester", graphics=False, elsewhere=False):
    machine = pretend.Machine(edition, source, user, graphics)
    try:
        if graphics:  # and somebody who signs in from another computer with a key
            machine.run(["bash", "-c", f"mkdir -p /home/{user}/.ssh; echo ssh-ed25519 AAAA >/home/{user}/.ssh/authorized_keys"])
        if elsewhere:
            machine.path("etc/hostname").write_text("Another-One\n")
            machine.path("etc/localtime").unlink()
            machine.path("etc/localtime").symlink_to("/usr/share/zoneinfo/Europe/Oslo")
        machine.install()
        shutil.copy(REPO / "payload/common/updates/khione_update.py", machine.path("pretend/khione_update.py"))
        found = json.loads(machine.run(["python3", "-B", "-c", READ, user]).stdout)
    finally:
        machine.remove()
    before = made_by_packages(user)
    return {path: code for path, (code, _) in found.items()
            if not LEFT_OUT.match(path) and before.get(path) != code}


def without_theme(source, folder):
    """A copy that doesn't apply the theme at the end."""
    shutil.copytree(source / "payload", folder / "payload", symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(source / "install.sh", folder)
    script = folder / "payload/install.sh"
    text, times = THEME_STEP.subn(r"\1: ", script.read_text())
    if times != 1:
        raise SystemExit("payload/install.sh applies the theme in another way now: see tools/releasing/lists.py")
    script.write_text(text)
    return folder


def files(source, edition):
    with tempfile.TemporaryDirectory(prefix="khione-lists-") as folder:
        plain = without_theme(source, Path(folder))
        with ThreadPoolExecutor(3) as several:
            one, elsewhere, other = several.map(lambda each: installed(*each), (
                (source, edition), (source, edition, "tester", False, True), (plain, edition, "teto", True)))
    found = {}
    for path, code in other.items():
        if path in one and one[path] != elsewhere[path]:
            found[path] = ["*"]
        else:
            found[path] = sorted({code, one.get(path, code)})
    return found


def chosen(source, edition):
    """What the edition's own lists ask for: packages, services and rules for the firewall."""
    script = """
      set -e; payload="$1"; edition="$2"
      source "$payload/common/lib/common.sh"
      GPU_DRIVERS_32BIT=false FLATPAK_PACKAGES=() FIREWALL_RULES_LAN=()
      source "$payload/editions/$edition/mode.sh"
      pci="$(mktemp -d)"; trap 'rm -rf "$pci"' EXIT
      for vendor in 0x1002 0x8086 0x10de; do
        mkdir "$pci/$vendor"; echo 0x030000 >"$pci/$vendor/class"; echo "$vendor" >"$pci/$vendor/vendor"
      done
      printf 'package %s\\n' "${OFFICIAL_PACKAGES[@]}" "${AUR_PACKAGES[@]}" "${FLATPAK_PACKAGES[@]}"
      KHIONE_PCI_DIR="$pci" gpu_driver_packages "$GPU_DRIVERS_32BIT" 2>/dev/null | sed 's/^/package /'
      printf 'rule %s\\n' "${FIREWALL_RULES[@]}" "${FIREWALL_RULES_LAN[@]/#/lan }"
      printf 'service %s\\n' "${SERVICES_ENABLE[@]}" "${SERVICES_MASK[@]/#/mask }"
    """
    said = subprocess.run(["bash", "-c", script, "_", source / "payload", edition], capture_output=True, text=True, check=True).stdout
    kinds = {"package": {}, "rule": {}, "service": {}}
    for line in said.splitlines():
        kind, _, name = line.partition(" ")
        if name.strip() not in ("", "lan", "mask"):
            kinds[kind][name] = True
    return {"packages": kinds["package"], "services": kinds["service"], "firewall": kinds["rule"]}


def added(lists, version, now):
    """The lists with one more version in them, which has to be the newest, or the newest made again."""
    if lists["versions"] and ku.newer(max(lists["versions"], key=ku.number), version):
        raise SystemExit(f"The lists already have versions after {version}.")
    versions = [each for each in lists["versions"] if each != version]
    made = {"versions": [*versions, version]}
    for kind, there in now.items():
        entries = {name: {each: value for each, value in entry.items() if each != version} for name, entry in lists.get(kind, {}).items()}
        for name in {*entries, *there}:
            entry = entries.setdefault(name, {})
            before = entry[max(entry, key=ku.number)] if entry else None
            value = there.get(name)
            if value != before:
                entry[version] = value
        made[kind] = {name: entries[name] for name in sorted(entries) if entries[name]}
    return made


def text(lists):
    """A line for each file, so that git shows what a version changed."""
    parts = [f' "versions": {json.dumps(lists["versions"])}']
    for kind in KINDS:
        rows = ",\n".join(f"  {json.dumps(name, ensure_ascii=False)}: {json.dumps(entry)}" for name, entry in lists[kind].items())
        parts.append(f' "{kind}": {{\n{rows}\n }}')
    return "{\n" + ",\n".join(parts) + "\n}\n"


def read(edition, folder=LISTS):
    path = folder / f"{edition}.json"
    return json.loads(path.read_text()) if path.exists() else {"versions": []} | {kind: {} for kind in KINDS}


def add(version, source=REPO, folder=LISTS, editions=ku.EDITIONS):
    """Puts a version in the lists in a folder."""
    folder.mkdir(exist_ok=True)

    def one(edition):
        lists = added(read(edition, folder), version, chosen(source, edition) | {"files": files(source, edition)})
        (folder / f"{edition}.json").write_text(text(lists))

    with ThreadPoolExecutor(4) as several:
        list(several.map(one, editions))


if __name__ == "__main__":
    # python3 tools/releasing/lists.py 3.4.0 3.4.1: all of them anew, from those releases.
    if not sys.argv[1:]:
        raise SystemExit("Which versions? All of them, from the oldest that can be updated.")
    for edition in ku.EDITIONS:
        (LISTS / f"{edition}.json").unlink(missing_ok=True)
    for each in sys.argv[1:]:
        add(each, pretend.release(each))

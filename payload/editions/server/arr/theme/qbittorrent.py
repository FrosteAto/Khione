"""Khione Mocha for qBittorrent. khione-theme.sh runs this inside its container, just before
qBittorrent starts.

qBittorrent's pages are inside its program, so there's no page to add a stylesheet to. It can
use a folder of pages instead, but they have to be the ones written for its version. So when the
version changes, this fetches that version's pages from qBittorrent's source, adds the colours
and points qBittorrent at them.

Colours are only colours: whatever goes wrong here, qBittorrent starts with its own pages. To
have those for good, untick "Use alternative WebUI" in its options; that's left alone, and so is
an alternative WebUI from somewhere else.

    qbittorrent.py PROGRAM
"""
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request

CONFIG = os.environ.get("KHIONE_CONFIG", "/config")
SOURCE = os.environ.get("KHIONE_QBT_SOURCE",
                        "https://codeload.github.com/qbittorrent/qBittorrent/tar.gz/refs/tags/release-{}")
CONF = os.path.join(CONFIG, "qBittorrent/qBittorrent.conf")
UI = os.path.join(CONFIG, "khione-webui")
THEME = os.path.dirname(os.path.realpath(__file__))

FETCH_SECONDS = 60  # Sonarr, Radarr and Lidarr wait for qBittorrent to start
FETCH_BYTES = 200_000_000

LINK = ('<link id="khione-theme" rel="stylesheet" type="text/css" '
        'href="css/khione.css?v=${CACHEID}"></head>')

# The icons are plain shapes in a few colours.
ICONS = {
    "#1e90ff": "#89b4fa", "#4169e1": "#89b4fa", "#6495ed": "#89b4fa", "#72b4f5": "#89b4fa",
    "#ff0000": "#f38ba8", "#f00": "#f38ba8", "#ff8c00": "#fab387", "#cd853f": "#f9e2af",
    "#32cd32": "#a6e3a1", "#008000": "#a6e3a1", "#3cb371": "#a6e3a1", "#008080": "#94e2d5",
    "#8250df": "#cba6f7", "#999999": "#7f849c", "#999": "#7f849c", "#808080": "#7f849c",
    "#c4c4c4": "#45475a", "#fff": "#313244",
}
# What the scripts draw themselves, out of the stylesheet's reach: which pieces are here, and
# how many peers have each one.
SCRIPTS = {
    "hsl(110deg 94% 27%)": "#a6e3a1",
    "hsl(210deg 55% 55%)": "#cba6f7",
    "`hsl(${hue}, ${saturation}%, ${lightness}%)`": "`color-mix(in srgb, #89b4fa ${100 * normalizedValue}%, #45475a)`",
}


# --- Its settings ---------------------------------------------------------

def setting(text, key):
    """(section, name) of a WebUI setting: 5.3 moved them from [Preferences] WebUI\\<key>."""
    return ("WebUI", key) if "[WebUI]" in text.splitlines() else ("Preferences", f"WebUI\\{key}")


def read(text, section, name):
    inside = False
    for line in text.splitlines():
        if line.startswith("["):
            inside = line == f"[{section}]"
        elif inside and line.startswith(name + "="):
            return line.split("=", 1)[1].strip('"')
    return ""


def write(text, section, name, value):
    """The text with this setting changed, or removed if the value is None."""
    out, inside, new = [], False, None if value is None else f"{name}={value}"
    for line in text.splitlines():
        if line.startswith("["):
            if inside and new:
                while out and not out[-1]:
                    out.pop()
                out += [new, ""]
                new = None
            inside = line == f"[{section}]"
        elif inside and line.startswith(name + "="):
            if new:
                out.append(new)
                new = None
            continue
        out.append(line)
    if new:
        out += [new] if inside else ["", f"[{section}]", new]
    return "\n".join(out) + "\n"


def use_pages(text, folder):
    """Point qBittorrent at a folder of pages, or back at its own if None."""
    new = write(text, *setting(text, "AlternativeUIEnabled"), "true" if folder else None)
    new = write(new, *setting(new, "RootFolder"), folder)
    if new == text:
        return
    was = os.stat(CONF)
    with open(CONF + ".khione", "w") as f:
        f.write(new)
    os.chmod(CONF + ".khione", was.st_mode & 0o7777)
    os.chown(CONF + ".khione", was.st_uid, was.st_gid)
    os.replace(CONF + ".khione", CONF)


# --- Its pages ------------------------------------------------------------

def version(program):
    # It makes its folders before it answers, which as root mustn't happen in /config.
    with tempfile.TemporaryDirectory() as home:
        env = os.environ | {k: home for k in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME")}
        out = subprocess.run([program, "--version"], env=env, capture_output=True, text=True, timeout=20).stdout
    return re.search(r"\bv(\d+\.\d[\w.]*)", out).group(1)


def fetch(url):
    until, data = time.monotonic() + FETCH_SECONDS, bytearray()
    with urllib.request.urlopen(url, timeout=15) as r:
        while block := r.read(1 << 18):
            data += block
            if time.monotonic() > until or len(data) > FETCH_BYTES:
                raise OSError("it's taking too long")
    return bytes(data)


def recolour(path, colours):
    with open(path) as f:
        text = f.read()
    # Longest first, and never the start of a longer colour.
    pattern = "|".join(re.escape(c) for c in sorted(colours, key=len, reverse=True))
    new = re.sub(rf"(?:{pattern})(?![0-9a-f])", lambda m: colours[m[0].lower()], text, flags=re.I)
    if new != text:
        with open(path, "w") as f:
            f.write(new)


def make_pages(archive, folder):
    """The pages from a source archive, with the stylesheet linked last on each."""
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        for item in tar:
            name = item.name.partition("/src/webui/www/")[2]
            if not (item.isfile() and name.startswith(("private/", "public/"))) or ".." in name.split("/"):
                continue
            path = os.path.join(folder, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                shutil.copyfileobj(tar.extractfile(item), f)
            if name.endswith(".html"):
                recolour(path, {"</head>": LINK})
            elif name.endswith(".js") and "/lib/" not in name:
                recolour(path, SCRIPTS)
            elif name.endswith(".svg") and "/flags/" not in name and "qbittorrent" not in name:
                recolour(path, ICONS)
    for side in ("private", "public"):
        with open(os.path.join(folder, side, "index.html")) as f:
            if "khione-theme" not in f.read():
                raise ValueError("its pages are laid out differently")


def set_up_pages(program):
    now = version(program)
    with open(__file__, "rb") as f:
        made_by = f"{now} {hashlib.sha256(f.read()).hexdigest()}"
    try:
        with open(os.path.join(UI, "made-by")) as f:
            ready = f.read() == made_by
    except FileNotFoundError:
        ready = False
    if not ready:
        new = UI + ".new"
        shutil.rmtree(new, ignore_errors=True)
        try:
            make_pages(fetch(SOURCE.format(now)), new)
            with open(os.path.join(new, "made-by"), "w") as f:
                f.write(made_by)
            shutil.rmtree(UI, ignore_errors=True)
            os.rename(new, UI)
        finally:
            shutil.rmtree(new, ignore_errors=True)
    for side in ("private", "public"):
        os.makedirs(os.path.join(UI, side, "css"), exist_ok=True)
        shutil.copyfile(os.path.join(THEME, "qbittorrent.css"), os.path.join(UI, side, "css/khione.css"))
    print(f"Khione Mocha: qBittorrent {now}'s pages are ready")


def main(program):
    os.umask(0o022)  # qBittorrent, which isn't root, has to read the pages
    try:
        with open(CONF) as f:
            text = f.read()
    except FileNotFoundError:
        return
    on = read(text, *setting(text, "AlternativeUIEnabled")) == "true"
    ours = read(text, *setting(text, "RootFolder")) == UI
    if on != ours:  # someone else's pages, or ours turned off in its options
        return
    language = read(text, "Preferences", "General\\Locale")
    try:
        if language and not language.startswith(("en", "C")):
            raise ValueError(f"only its own pages are translated ({language})")
        set_up_pages(program)
        use_pages(text, UI)
    except Exception as e:
        print(f"Khione Mocha: qBittorrent keeps its own look for now: {e}")
        if ours:
            use_pages(text, None)


if __name__ == "__main__":
    main(sys.argv[1])

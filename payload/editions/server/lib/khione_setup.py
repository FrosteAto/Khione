"""Shared by Khione Server's setup tools (Set Up Downloads, Set Up Jellyfin Plugins, Set Up Off-Site
Backup, Restore From Backup, Set Up Home Assistant and Add VPN Device).

Installed to /usr/local/lib/khione. The tools put that folder on sys.path and import this.
How they talk to you, the Jellyfin client and admin sign-in, the server's own address, and the
step that accepts a tool's own changes into AIDE's baseline.

A tool runs in a terminal, or in the window khione-setup-window opens (from KRunner). It asks
with the same functions either way. With --window, each call becomes one line of JSON on stdout
for the window to draw, and each answer is one line of JSON on stdin.
"""
import argparse
import base64
import getpass
import json
import os
import pwd
import re
import shutil
import socket
import subprocess
import sys
import textwrap
import time
import urllib.error
import urllib.parse
import urllib.request

AIDE_DB = "/var/lib/aide/aide.db.gz"
AIDE_NEW_DB = "/var/lib/aide/aide.db.new.gz"
AIDE_REPORT_DIR = "/var/log"
AIDE_SECTION_RE = re.compile(r"^(Added|Removed|Changed) entries:$")
AIDE_ENTRY_RE = re.compile(r"^\S[^:]*: (/.*)$")
WIDTH = 100

# (what the window reads, what it writes), once --window has set it up.
_window = None


class Stop(Exception):
    """A problem the person running this can fix; the message says how."""


# ---- running a tool ----

def main(about, set_up):
    """Run a setup tool: set_up() does the work and returns the exit code.

    about describes the tool to the window: its title, icon and steps, what it's for (intro),
    what to have ready (needs), and whether it changes the system (root).
    """
    parser = argparse.ArgumentParser(description=f"{about['title']}. {about['intro']}")
    parser.add_argument("--about", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--window", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.about:
        print(json.dumps(about))
        return 0
    if about["root"] and os.geteuid() != 0:
        os.execvp("sudo", ["sudo", *sys.argv])
    if args.window:
        use_window()
    try:
        return set_up()
    except Stop as e:
        fail(str(e))
        return 1
    except KeyboardInterrupt:
        fail("Stopped. What's done so far is kept; run this again to finish.")
        return 130
    except BrokenPipeError:
        return 130  # the window was closed while this was working


def use_window():
    """Talk to the window. The programs a tool runs get neither end of that conversation:
    they read nothing, and what they print goes to the window's details."""
    global _window
    _window = os.fdopen(os.dup(1), "w", buffering=1), os.fdopen(os.dup(0))
    os.dup2(2, 1)
    with open(os.devnull) as nothing:
        os.dup2(nothing.fileno(), 0)


def invoking_user():
    """Who started this: the user behind sudo or the window's password prompt."""
    if os.environ.get("SUDO_USER"):
        return os.environ["SUDO_USER"]
    return pwd.getpwuid(int(os.environ.get("PKEXEC_UID", os.getuid()))).pw_name


def _send(message, **fields):
    print(json.dumps({"khione": message, **fields}), file=_window[0])


def _answer(**question):
    _send("ask", **question)
    try:
        return json.loads(_window[1].readline())["answer"]
    except ValueError:
        raise KeyboardInterrupt from None  # the window was closed


# ---- telling ----

def step(number, titles):
    """Start step `number` (from 1) of the tool's list."""
    if _window:
        _send("step", number=number)
    else:
        print(f"\n[{number}/{len(titles)}] {titles[number - 1]}")


def say(message):
    """A paragraph. A terminal wraps it."""
    if _window:
        _send("say", text=message)
    else:
        print(_wrap(message, "    "))


def log(line):
    """Technical output, for looking into a problem. The window keeps it under Details."""
    print(f"      {line}" if not _window else line, flush=True)


def steps(*items):
    """Things for the person to do themselves, in order."""
    if _window:
        _send("steps", items=items)
    else:
        for number, item in enumerate(items, 1):
            print(_wrap(item, f"      {number}. ", " " * 9))


def copyable(label, value):
    """Something to paste elsewhere, whole."""
    if _window:
        _send("copy", label=label, value=value)
    else:
        print(f"    {label}:\n\n{value}\n")


def open_link(label, url):
    """A page to open now. label says what it does, like "Sign in to MyAnimeList"."""
    if _window:
        _send("link", label=label, url=url)
    else:
        print(f"    {label}:\n\n{url}\n")


def pages(rows):
    """Web pages to come back to: (name, address, what it's for)."""
    if _window:
        _send("pages", rows=rows)
    else:
        for name, url, what in rows:
            print(f"    {name:<12} {url:<26} {what}")


def device_config(filename, config):
    """A VPN device's settings: a code for a phone to scan, and the same as a file."""
    if _window:
        picture = subprocess.run(["qrencode", "-t", "PNG", "-s", "6", "-m", "2", "-o", "-"], input=config.encode(),
                                 capture_output=True, check=True).stdout
        _send("device", filename=filename, config=config, picture=base64.b64encode(picture).decode())
    else:
        print(subprocess.run(["qrencode", "-t", "ansiutf8"], input=config, capture_output=True, text=True,
                             check=True).stdout)
        say("Phone: scan that in the WireGuard app.")
        say(f"Computer: save the text below as {filename} and import it in WireGuard.")
        print(f"\n{config}")


def finish(title):
    """The work is done. What's said after this is what's left for the person to do."""
    if _window:
        _send("finish", title=title)
    else:
        print(f"\n{title}")


def fail(message):
    if _window:
        _send("fail", text=message)
    else:
        print(f"\n{message}")


def _wrap(text, first, rest=None):
    return textwrap.fill(text, WIDTH, initial_indent=first, subsequent_indent=first if rest is None else rest,
                         break_long_words=False, break_on_hyphens=False)


# ---- asking ----

def _read(prompt, read):
    try:
        return read(f"    {prompt}: ").strip()
    except EOFError:
        raise Stop("This needs answers typed in a terminal.") from None


def ask_form(*fields):
    """Ask for several things at once. Each field is text(...) or secret(...); returns the answers."""
    if _window:
        answers = _answer(kind="form", fields=fields)
        return [answer.strip() or field["default"] for field, answer in zip(fields, answers)]
    answers = []
    for field in fields:
        if field["secret"]:
            answers.append(_read(f"{field['prompt']} (hidden)", getpass.getpass))
            continue
        suffix = f" [{field['default']}]" if field["default"] else ", or Enter to skip" if field["optional"] else ""
        answers.append(_read(field["prompt"] + suffix, input) or field["default"])
    return answers


def text(prompt, default="", optional=False):
    return {"prompt": prompt, "default": default, "optional": optional, "secret": False}


def secret(prompt, optional=False):
    return {"prompt": prompt, "default": "", "optional": optional, "secret": True}


def ask(prompt, default="", optional=False):
    return ask_form(text(prompt, default, optional))[0]


def ask_secret(prompt, optional=False):
    return ask_form(secret(prompt, optional))[0]


def ask_yes(prompt, default=True):
    if _window:
        return _answer(kind="yes", prompt=prompt, default=default)
    answer = _read(f"{prompt} ({'Y/n' if default else 'y/N'})", input).lower()
    return default if not answer else answer.startswith("y")


def ask_one(question, options, default=0):
    """Pick one of options, each (name, what it means) or just a name. Returns its number, from 0."""
    if _window:
        return _answer(kind="one", prompt=question, options=options, default=default)
    _list(options)
    while True:
        answer = ask(question, str(default + 1))
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return int(answer) - 1
        print(f"    Type a number from 1 to {len(options)}.")


def ask_many(question, options, default=()):
    """Pick any of options. Returns their numbers, from 0; none gives []."""
    if _window:
        return _answer(kind="many", prompt=question, options=options, default=list(default))
    _list(options)
    start = " ".join(str(n + 1) for n in default) or "none"
    while True:
        answer = ask(f'{question} Numbers separated by spaces, or "none"', start)
        if answer.lower() == "none":
            return []
        try:
            picks = sorted({int(n) for n in answer.replace(",", " ").split()})
        except ValueError:
            picks = []
        if picks and all(1 <= n <= len(options) for n in picks):
            return [n - 1 for n in picks]
        print('    Type numbers from the list, like "1 3", or "none".')


def ask_folder(question, folders, default="", nothing="None"):
    """Pick a folder: one of folders, or any other that exists. nothing names the choice of not
    having one, which gives None. default is a folder, or empty for the first one."""
    while True:
        if _window:
            answer = _answer(kind="folder", prompt=question, options=folders, default=default, nothing=nothing)
        else:
            _list(folders)
            answer = ask(f'{question} {"A number, another folder" if folders else "A folder"}, or "none" '
                         f"({nothing[:1].lower() + nothing[1:]})",
                         str(folders.index(default) + 1) if default in folders else
                         default or ("1" if folders else "none"))
            if answer.isdigit() and 1 <= int(answer) <= len(folders):
                answer = folders[int(answer) - 1]
        if answer.lower() in ("", "none"):
            return None
        if answer.startswith("/") and os.path.isdir(answer):
            return answer.rstrip("/") or "/"
        say(f"There's no folder called {answer}. Its full address starts with /.")


def wait_for_you(when):
    """Wait until the person has done something elsewhere. when finishes "Continue once ..."."""
    if _window:
        _answer(kind="wait", prompt=f"Continue once {when}.")
    else:
        _read(f"Press Enter once {when}", input)


def _list(options):
    for number, option in enumerate(options, 1):
        name, meaning = option if isinstance(option, (tuple, list)) else (option, "")
        print(_wrap(f"{name}: {meaning}" if meaning else name, f"      {number}. ", " " * 9))


class Jellyfin:
    """Just enough of the Jellyfin API, on this machine only."""

    def __init__(self, base, device_id):
        self.base = base
        self.device_id = device_id
        self.token = None
        # Never through a proxy: this only talks to 127.0.0.1.
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(self, method, path, query=None, body=None, timeout=60):
        url = self.base + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        auth = (f'MediaBrowser Client="Khione", Device="{socket.gethostname()}", '
                f'DeviceId="{self.device_id}", Version="1.0"')
        if self.token:
            auth += f', Token="{self.token}"'
        headers = {"Authorization": auth, "Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        with self.opener.open(request, timeout=timeout) as response:
            raw = response.read()
        return json.loads(raw) if raw.strip() else None

    def sign_out(self):
        if self.token:
            try:
                self.call("POST", "/Sessions/Logout", timeout=10)
            except (urllib.error.URLError, OSError):
                pass
            self.token = None


def wait_until_up(jf, seconds):
    deadline = time.monotonic() + seconds
    while True:
        try:
            info = jf.call("GET", "/System/Info/Public", timeout=10)
            # While Jellyfin starts, a stand-in answers this, and is gone again for a few seconds before
            # the real one comes. The stand-in doesn't know whether the setup wizard was finished.
            if info and info.get("StartupWizardCompleted") is not None:
                return info
        except (urllib.error.URLError, OSError, ValueError) as e:
            if isinstance(e, urllib.error.HTTPError):
                e.close()
        if time.monotonic() > deadline:
            raise Stop(f"Jellyfin isn't answering at {jf.base}. Check: systemctl status jellyfin")
        time.sleep(2)


def sign_in(jf):
    """Sign in as a Jellyfin admin. Returns (user, password); jf.token is set."""
    # Jellyfin locks an admin out after 5 wrong passwords, so stop well before that.
    for _ in range(3):
        name, password = ask_form(text("Jellyfin admin username"), secret("Password"))
        try:
            result = jf.call("POST", "/Users/AuthenticateByName", body={"Username": name, "Pw": password})
        except urllib.error.HTTPError as e:
            if e.code not in (400, 401, 403):
                raise
            e.close()
            say("Jellyfin didn't accept that username and password.")
            continue
        jf.token = result["AccessToken"]
        user = result["User"]
        if user["Policy"]["IsAdministrator"]:
            say(f"Signed in as {user['Name']}.")
            return user, password
        jf.sign_out()
        say(f"{user['Name']} isn't an administrator. Sign in with an admin account.")
    raise Stop("No admin sign-in after three tries, so nothing was changed.")


def guess_address(port):
    """http://<VPN address>:<port>, or the LAN address when there's no VPN."""
    for command, pattern in ((["ip", "-4", "-o", "addr", "show", "dev", "wg0"], r"inet (\d+\.\d+\.\d+\.\d+)"),
                             (["ip", "-4", "route", "get", "1.1.1.1"], r"src (\d+\.\d+\.\d+\.\d+)")):
        try:
            output = subprocess.run(command, capture_output=True, text=True, check=False).stdout
        except OSError:
            continue
        match = re.search(pattern, output)
        if match:
            return f"http://{match.group(1)}:{port}"
    return ""


def aide_changed_paths(report):
    """Paths in an AIDE report's Added, Removed and Changed entries lists."""
    paths, in_entries = [], False
    for line in report.splitlines():
        if AIDE_SECTION_RE.match(line):
            in_entries = True
        elif line.startswith(("Detailed information about changes", "The attributes of the")):
            break
        elif in_entries:
            match = AIDE_ENTRY_RE.match(line)
            if match:
                paths.append(match.group(1))
    return paths


def accept_aide_baseline(name, made_by_us, what):
    """Accept AIDE's changes into the baseline, but only if made_by_us(path) holds for all of them.

    name: the command's name, for the report file. what: says whose changes they are, as in
    "Accepted 6 changes, all from <what>."
    """
    if shutil.which("aide") is None:
        say("AIDE isn't installed, so there's nothing to accept.")
        return
    say("Checking for changes (about a minute)...")
    result = subprocess.run(["aide", "--update"], capture_output=True, text=True, check=False)
    report = os.path.join(AIDE_REPORT_DIR, f"{name}-aide-{time.strftime('%F')}.log")
    with os.fdopen(os.open(report, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(result.stdout + result.stderr)
    paths = aide_changed_paths(result.stdout)
    outside = [p for p in paths if not made_by_us(p)]
    accept = 0 < result.returncode <= 7 and paths and not outside
    if accept:
        os.replace(AIDE_NEW_DB, AIDE_DB)
        # Re-run the daily check against the new baseline, so the Security dashboard shows clean.
        subprocess.run(["systemctl", "start", "--no-block", "aidecheck.service"], check=False)
    elif os.path.exists(AIDE_NEW_DB):
        os.remove(AIDE_NEW_DB)
    # 0 = nothing changed, 1-7 = which kinds of change it found, higher = AIDE itself failed.
    if result.returncode == 0:
        say("Nothing changed, so there's nothing to accept.")
    elif result.returncode > 7:
        say(f"AIDE failed (exit {result.returncode}), so the baseline is unchanged. See {report}")
    elif accept:
        say(f"Accepted {len(paths)} changes, all from {what}. Report: {report}")
    elif outside:
        places = ", ".join(sorted({"/" + p.split("/")[1] for p in outside}))
        say(f"AIDE also found {len(outside)} changes this didn't make (in {places}), so the baseline is "
            f"unchanged. Look them over on the Security dashboard and accept them there if they're yours. "
            f"Report: {report}")
    else:
        say(f"Couldn't read AIDE's report, so the baseline is unchanged. See {report}")

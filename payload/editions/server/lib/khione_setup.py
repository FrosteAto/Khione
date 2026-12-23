"""Shared by Khione Server's interactive setup commands (khione-jellyfin-plugins, khione-arr-setup).

Installed to /usr/local/lib/khione. The commands put that folder on sys.path and import this.
Prompts, the Jellyfin client and admin sign-in, the server's own address, and the step that
accepts a command's own changes into AIDE's baseline.
"""
import getpass
import json
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

AIDE_DB = "/var/lib/aide/aide.db.gz"
AIDE_NEW_DB = "/var/lib/aide/aide.db.new.gz"
AIDE_REPORT_DIR = "/var/log"
AIDE_SECTION_RE = re.compile(r"^(Added|Removed|Changed) entries:$")
AIDE_ENTRY_RE = re.compile(r"^\S[^:]*: (/.*)$")


class Stop(Exception):
    """A problem the person running this can fix; the message says how."""


def say(message=""):
    print(f"    {message}" if message else "")


def ask(prompt, default=""):
    suffix = f" [{default}]" if default else ""
    try:
        answer = input(f"    {prompt}{suffix}: ").strip()
    except EOFError:
        raise Stop("This needs answers typed in a terminal.") from None
    return answer or default


def ask_yes(prompt, default=True):
    answer = ask(f"{prompt} ({'Y/n' if default else 'y/N'})").lower()
    return default if not answer else answer.startswith("y")


def ask_secret(prompt):
    try:
        return getpass.getpass(f"    {prompt} (hidden): ").strip()
    except EOFError:
        raise Stop("This needs answers typed in a terminal.") from None


def pick_numbers(question, count, default):
    """Ask for numbers from a list of count items. Returns them 0-based; "none" gives []."""
    while True:
        answer = ask(f'{question} Numbers separated by spaces, or "none"', default)
        if answer.lower() == "none":
            return []
        try:
            picks = sorted({int(n) for n in answer.replace(",", " ").split()})
        except ValueError:
            picks = []
        if picks and all(1 <= n <= count for n in picks):
            return [n - 1 for n in picks]
        say('Type numbers from the list, like "1 3", or "none".')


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
            return jf.call("GET", "/System/Info/Public", timeout=10)
        except (urllib.error.URLError, OSError, ValueError) as e:
            if isinstance(e, urllib.error.HTTPError):
                e.close()
            if time.monotonic() > deadline:
                raise Stop(f"Jellyfin isn't answering at {jf.base}. Check: systemctl status jellyfin") from None
            time.sleep(2)


def sign_in(jf):
    """Sign in as a Jellyfin admin. Returns (user, password); jf.token is set."""
    # Jellyfin locks an admin out after 5 wrong passwords, so stop well before that.
    for _ in range(3):
        name = ask("Jellyfin admin username")
        password = ask_secret("Password")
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
        say(f"AIDE also found {len(outside)} changes this didn't make (in {places}),")
        say("so the baseline is unchanged. Look them over on the Security dashboard and accept them")
        say(f"there if they're yours. Report: {report}")
    else:
        say(f"Couldn't read AIDE's report, so the baseline is unchanged. See {report}")

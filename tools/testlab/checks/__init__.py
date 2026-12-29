"""The feature tests: what they are, and running them.

A check is a function with a sentence saying what's true when it passes. It raises Wrong to
say what isn't, and may return a detail worth showing. They run in the order they're written,
in stages, on a fresh copy of the install:

    update     only when that's what is tested: an older one is brought up to the last commit
    start      the first start, before anyone signs in
    desktop    signed in for the first time
    features   using things, one after the other
    restart    after a restart, signed in again
"""
import importlib
import json
import subprocess
import time
from typing import Callable, NamedTuple

from .. import DATA, Failed
from ..installs import file_at, installed
from ..jobs import latest, read, write
from ..machine import MEMORY, Machine, room

STAGES = {"update": "Updating", "start": "First start", "desktop": "First sign-in", "features": "Trying features", "restart": "After a restart"}
LISTS = ("OFFICIAL_PACKAGES AUR_PACKAGES FLATPAK_PACKAGES SERVICES_ENABLE SERVICES_MASK "
         "FIREWALL_RULES FIREWALL_RULES_LAN DOCKER_LAN_PORTS FAIL2BAN_JAILS").split()
CHECKS = []


class Wrong(Exception):
    """What the check found instead."""


class Check(NamedTuple):
    text: str
    stages: tuple
    editions: tuple
    run: Callable
    new: bool = False


def check(text, *stages, only=(), new=False):
    """only: for these editions. new: for a new install, and not for one that was updated."""
    def add(function):
        CHECKS.append(Check(text, stages, only, function, new))
        return function
    return add


def wrong_if(found, text):
    """Fails and lists what was found, if anything was."""
    found = list(found)
    if found:
        raise Wrong(f"{text}: {', '.join(found[:12])}{f' and {len(found) - 12} more' if len(found) > 12 else ''}")


def settings(edition, commit):
    """The lists in the edition's mode.sh, as they were then."""
    script = file_at(commit, f"payload/editions/{edition}/mode.sh") + "\n" + "\n".join(
        f'declare -p {name} &>/dev/null && printf "{name} %s\\n" "${{{name}[*]}}"' for name in LISTS) + "\ntrue"
    output = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True).stdout
    found = dict.fromkeys(LISTS, [])
    for line in output.splitlines():
        name, *values = line.split()
        found[name] = values
    return found


def hub_tools(edition, commit):
    """Every tool in the edition's Khione Hub."""
    groups = json.loads(file_at(commit, f"payload/editions/{edition}/welcome/hub.json"))
    return [tool for group in groups for tool in group["tools"]]


def load():
    """They add themselves to CHECKS, and run in this order."""
    for name in ("updates", "common", "desktop", "server", "features"):
        importlib.import_module(f".{name}", __name__)


def run(edition, job, keep=False, wanted="", site=None, machine=None, stages=tuple(STAGES), new=True):
    """Runs the checks on a fresh copy. With a site to get an update from (updates.py), it's updated first.
    Or on a machine that's something else than a fresh copy (disks.py), which says nothing about the edition.
    new: whether it's a new install, so nobody has signed in to it before.
    Returns [{text, stage, ok, detail}]."""
    load()
    special, machine = machine, machine or Machine(edition, "test")
    machine.site, machine.commit = site, latest() if site or special else installed(edition)
    machine.settings, machine.tools = settings(edition, machine.commit), hub_tools(edition, machine.commit)
    machine.unplug()  # left behind by tests that were stopped
    results, began, usual = [], time.time(), read(edition, "usual")
    for old in (DATA / edition).glob("problem-*.png"):
        old.unlink()

    def note(done):
        if not wanted and not site and not special:  # some of the tests say nothing about the edition
            write(edition, "tests", {"results": results, "done": done, "when": round(time.time()), "commit": machine.commit})

    try:
        if not special:
            machine.fresh()
        with room(MEMORY[edition], job):
            job.stage_is("Testing", usual.get("test") or 300)
            note(False)
            machine.start()
        for stage, title in STAGES.items():
            if stage not in stages or stage == "update" and not site:
                continue
            # Without the update there's nothing to look at afterwards, so all of its checks run.
            checks = [check for check in CHECKS if stage in check.stages and (new and not site or not check.new)
                      and (not check.editions or edition in check.editions)
                      and (stage == "update" or wanted.lower() in check.text.lower())]
            job.says(title)
            if stage == "update":
                machine.settle()
                machine.sign_in()
                time.sleep(12)
            elif stage == "start" and site:
                machine.reboot()
            elif stage == "start":
                machine.settle()
            elif stage == "desktop":
                machine.signed_in_after = machine.sign_in()
                time.sleep(12)  # for whatever opens by itself
                machine.screenshot("last.png")
            elif stage == "restart":
                machine.reboot()
                machine.sign_in()
                time.sleep(12)
            for check in checks:
                job.says(check.text)
                ok, detail = attempt(check, machine)
                if not ok:
                    machine.screenshot(f"problem-{len(results)}.png")
                results.append({"text": check.text, "stage": title, "ok": ok, "detail": detail,
                                "picture": None if ok else f"problem-{len(results)}.png"})
                note(False)
    except (Failed, OSError) as problem:
        results.append({"text": f"The tests got to the end ({title.lower()})", "stage": title, "ok": False,
                        "detail": str(problem), "picture": "stuck.png"})
    finally:
        if not keep:
            machine.stop()
            if not special:
                machine.disk.unlink(missing_ok=True)
    if not wanted and not site and not special:
        write(edition, "usual", usual | {"test": round(time.time() - began)})
    note(True)
    return results


def attempt(check, machine):
    try:
        return True, check.run(machine) or ""
    except Wrong as found:
        return False, str(found)
    except TimeoutError as problem:
        return False, str(problem)
    except (Failed, ValueError, KeyError, IndexError, subprocess.SubprocessError) as problem:
        if not machine.running():
            raise Failed("the virtual machine closed") from problem
        return False, f"{type(problem).__name__}: {problem}"

"""The feature tests: what they are, and running them.

A check is a function with a sentence saying what's true when it passes. It raises Wrong to
say what isn't, and may return a detail worth showing. They run in the order they're written,
in four stages, on a fresh copy of the install:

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
from ..installs import built_file
from ..jobs import read, write
from ..machine import MEMORY, Machine, room

STAGES = {"start": "First start", "desktop": "First sign-in", "features": "Trying features", "restart": "After a restart"}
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


def check(text, *stages, only=()):
    def add(function):
        CHECKS.append(Check(text, stages, only, function))
        return function
    return add


def wrong_if(found, text):
    """Fails and lists what was found, if anything was."""
    found = list(found)
    if found:
        raise Wrong(f"{text}: {', '.join(found[:12])}{f' and {len(found) - 12} more' if len(found) > 12 else ''}")


def settings(edition):
    """The lists in the edition's mode.sh, as they were when it was installed."""
    script = built_file(edition, f"payload/editions/{edition}/mode.sh") + "\n" + "\n".join(
        f'declare -p {name} &>/dev/null && printf "{name} %s\\n" "${{{name}[*]}}"' for name in LISTS) + "\ntrue"
    output = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True).stdout
    found = dict.fromkeys(LISTS, [])
    for line in output.splitlines():
        name, *values = line.split()
        found[name] = values
    return found


def hub_tools(edition):
    """Every tool in the edition's Khione Hub."""
    groups = json.loads(built_file(edition, f"payload/editions/{edition}/welcome/hub.json"))
    return [tool for group in groups for tool in group["tools"]]


def load():
    """They add themselves to CHECKS, and run in this order."""
    for name in ("common", "desktop", "server", "features"):
        importlib.import_module(f".{name}", __name__)


def run(edition, job, keep=False, wanted=""):
    """Runs the checks on a fresh copy. Returns [{text, stage, ok, detail}]."""
    load()
    machine = Machine(edition, "test")
    machine.settings, machine.tools = settings(edition), hub_tools(edition)
    machine.unplug()  # left behind by tests that were stopped
    results, began, usual = [], time.time(), read(edition, "usual")
    for old in (DATA / edition).glob("problem-*.png"):
        old.unlink()

    def note(done):
        if not wanted:  # some of the tests say nothing about the edition
            write(edition, "tests", {"results": results, "done": done, "when": round(time.time()),
                                     "commit": read(edition, "installed").get("commit")})

    try:
        machine.fresh()
        with room(MEMORY[edition], job):
            job.stage_is("Testing", usual.get("test") or 300)
            note(False)
            machine.start()
        for stage, title in STAGES.items():
            checks = [check for check in CHECKS if stage in check.stages
                      and (not check.editions or edition in check.editions) and wanted.lower() in check.text.lower()]
            job.says(title)
            if stage == "start":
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
            machine.disk.unlink(missing_ok=True)
    if not wanted:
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

"""What's being done to an edition, and how it went.

Everything is kept in files next to the machine, so the window and the command line see the
same thing, and work carries on when the window is closed.
"""
import fcntl
import json
import os
import signal
import subprocess
import time

from . import DATA, EDITIONS, REPO, Failed, say


def read(edition, name):
    try:
        return json.loads((DATA / edition / f"{name}.json").read_text())
    except (OSError, ValueError):
        return {}


def write(edition, name, content):
    file = DATA / edition / f"{name}.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    new = file.with_suffix(".new")
    new.write_text(json.dumps(content, indent=1, ensure_ascii=False))
    new.replace(file)


class Job:
    """Holds an edition while something is done to it. Only one thing can be at a time."""

    def __init__(self, edition):
        self.edition = edition
        self.stage = self.began = self.expected = None

    def __enter__(self):
        folder = DATA / self.edition
        folder.mkdir(parents=True, exist_ok=True)
        self.lock = open(folder / "lock", "w")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.lock.close()
            raise Failed(f"{EDITIONS[self.edition]} is busy with something else") from None
        write(self.edition, "problem", {})
        return self

    def __exit__(self, kind, problem, _):
        (DATA / self.edition / "job.json").unlink(missing_ok=True)
        if problem and not issubclass(kind, (KeyboardInterrupt, SystemExit)):
            write(self.edition, "problem", {"text": sentence(problem), "stage": self.stage})
        self.lock.close()

    def stage_is(self, stage, expected=None):
        """A new part of the work, and how many seconds it's likely to take."""
        self.stage, self.began, self.expected = stage, time.time(), expected
        self.says("")

    def says(self, text):
        say(f"{EDITIONS[self.edition]}: {self.stage}{f': {text}' if text else ''}")
        write(self.edition, "job", {"stage": self.stage, "text": text, "began": self.began,
                                    "expected": self.expected, "pid": os.getpid()})


def sentence(problem):
    text = str(problem) or type(problem).__name__
    return text[:1].upper() + text[1:]


def busy(edition):
    """What's being done to it right now, or nothing."""
    try:
        with open(DATA / edition / "lock") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return {}
    except FileNotFoundError:
        return {}
    except OSError:
        return read(edition, "job") or {"stage": "Starting", "text": "", "began": time.time()}


def cancel(edition):
    pid = busy(edition).get("pid")
    if pid:
        os.kill(pid, signal.SIGTERM)


def git(*arguments):
    return subprocess.run(["git", "-C", REPO, *arguments], capture_output=True, text=True, check=True).stdout.strip()


def latest():
    """The last commit that changed anything on the ISOs."""
    return git("log", "-1", "--format=%H", "--", "build-iso.sh", "install.sh", "iso-common", "payload")

"""Builds the ISO and installs an edition with it, going through its windows (pages.py).

There's a text installer on it too, which was all there was before 4.2, on an ISO for each edition.
There the same start-install.sh runs, and only the disk and user are filled in beforehand.
"""
import fcntl
import json
import os
import shutil
import signal
import subprocess
import time

from . import DATA, EDITIONS, PASSWORD, REPO, USER, Failed, minutes
from .jobs import git, latest, read, write
from .machine import DISK_MIB, INSTALL_MEMORY, Machine, room
from .pages import Pages

TOOLS = ["qemu-desktop", "edk2-ovmf", "archiso", "virt-viewer"]
INSTALL_LIMIT = 5 * 3600
# Seconds, for the progress bar until there's a real one to go by.
USUAL_BUILD = 280
USUAL = {"desktop": 1700, "server": 700, "node": 360, "ulw": 420}

WRAPPER = """#!/bin/bash
# start-install.sh runs this in place of archinstall, with the questions answered.
exec /usr/bin/archinstall --config /run/khione-test/config.json --creds /run/khione-test/creds.json --silent
"""

START_INSTALL = """
systemctl stop getty@tty1.service
pkill -f 'archinstall --config'
sleep 2
rm -f /var/lib/pacman/db.lck
chmod +x /run/khione-test/bin/archinstall
systemd-run --unit=khione-install -p RemainAfterExit=yes \\
  -p StandardInput=tty-force -p StandardOutput=tty -p TTYPath=/dev/tty1 \\
  -E HOME=/root -E TERM=linux -E PATH=/run/khione-test/bin:/usr/local/bin:/usr/bin \\
  script -qefc "/root/start-install.sh EDITION" /run/khione-test/install.log
"""

PROGRESS = """
systemctl show khione-install.service -p SubState --value
grep -ah '^== ' /mnt/var/log/khione/install-*.log 2>/dev/null
"""


def missing():
    """What this PC still needs before it can do any of this."""
    if not os.access("/dev/kvm", os.R_OK | os.W_OK):
        raise Failed("This PC can't run virtual machines: /dev/kvm is missing or closed to you.")
    return subprocess.run(["pacman", "-T", *TOOLS], capture_output=True, text=True).stdout.split()


def has_windows(commit):
    """Whether it's from after the text installer was all there was. Since then one ISO has every edition."""
    return bool(git("ls-tree", "--name-only", commit, "iso-common/calamares"))


def iso(edition, commit):
    return DATA / "iso" / ("Khione.iso" if has_windows(commit) else f"Khione_{EDITIONS[edition]}.iso")


def build(edition, job, commit=None):
    """Builds from the last commit, so files being edited meanwhile don't end up in an ISO. Or from an
    older one."""
    commit = commit or latest()
    (DATA / "iso").mkdir(parents=True, exist_ok=True)
    file = iso(edition, commit)
    note = file.with_suffix(".commit")
    with open(DATA / "iso" / "lock", "w") as lock:
        job.stage_is("Waiting for another ISO")
        fcntl.flock(lock, fcntl.LOCK_EX)  # one at a time: each of them uses the whole processor
        if file.exists() and note.exists() and note.read_text() == commit:
            return commit
        job.stage_is("Building the ISO", USUAL_BUILD)
        source, log = DATA / "source", DATA / edition / "build.log"
        shutil.rmtree(source, ignore_errors=True)
        source.mkdir()
        archive = subprocess.run(["git", "-C", REPO, "archive", commit], capture_output=True, check=True).stdout
        subprocess.run(["tar", "-x", "-C", source], input=archive, check=True)
        with open(log, "wb") as output:
            process = subprocess.Popen([source / "build-iso.sh", *([] if has_windows(commit) else [edition])], stdout=output, stderr=output,
                                       stdin=subprocess.DEVNULL, start_new_session=True,
                                       env=os.environ | {"KHIONE_ISO_WORK": str(DATA / "iso-work"), "KHIONE_ISO_QUICK": "yes"})
            try:
                code = process.wait()
            except BaseException:  # stopped: take everything it started along
                os.killpg(process.pid, signal.SIGTERM)
                raise
        built = source / "out" / file.name
        if code or not built.exists():
            raise Failed(f"the ISO didn't build. See {log}")
        shutil.move(built, file)
        note.write_text(commit)
        shutil.rmtree(source, ignore_errors=True)
    return commit


def answers(config):
    """The ISO's own archinstall config, plus the disk layout archinstall suggests."""
    def size(mib):
        return {"value": mib, "unit": "MiB", "sector_size": {"value": 512, "unit": "B"}}

    def partition(name, fs, start, length, mountpoint, flags):
        return {"obj_id": name, "status": "create", "type": "primary", "fs_type": fs,
                "start": size(start), "size": size(length), "mountpoint": mountpoint,
                "mount_options": [], "flags": flags, "btrfs": [], "dev_path": None}

    boot = partition("boot", "fat32", 1, 1024, "/boot", ["boot", "esp"])
    root = partition("root", "ext4", 1025, DISK_MIB - 1025 - 8, "/", [])
    return config | {"disk_config": {
        "config_type": "default_layout",
        "device_modifications": [{"device": "/dev/vda", "wipe": True, "partitions": [boot, root]}],
    }}


def credentials():
    hashed = subprocess.run(["openssl", "passwd", "-6", "-stdin"], input=PASSWORD, text=True,
                            capture_output=True, check=True).stdout.strip()
    return {"users": [{"username": USER, "enc_password": hashed, "sudo": True, "groups": []}]}


def install(edition, job, commit):
    """Installs it on an empty disk. The previous one is gone from here on."""
    for copy in ("play", "test"):
        Machine(edition, copy).stop()
    machine, began = Machine(edition, "base"), time.time()
    machine.unplug()  # left behind by an install that was stopped
    for name in ("installed", "tests"):
        (DATA / edition / f"{name}.json").unlink(missing_ok=True)
    machine.create()
    with room(INSTALL_MEMORY[edition], job):
        job.stage_is("Installing", read(edition, "usual").get("install") or USUAL[edition])
        job.says("starting the ISO")
        machine.start(iso(edition, commit), INSTALL_MEMORY[edition])
    try:
        if has_windows(commit):
            pages = Pages(machine)
            pages.listen()
            pages.install(job, edition)
        else:
            with_text(machine, job, edition)
        # Give back the space of everything that was only needed to install it.
        machine.run("mountpoint -q /mnt || mount LABEL=root /mnt || mount PARTLABEL=root /mnt; fstrim /mnt; umount -R /mnt", 300)
        machine.stop()
    except BaseException:
        machine.unplug()
        raise
    took = round(time.time() - began)
    write(edition, "usual", {"install": took})
    write(edition, "installed", {"commit": commit, "seconds": took, "when": round(time.time())})
    Machine(edition).fresh()
    return took


def with_text(machine, job, edition):
    machine.settle()
    time.sleep(30)  # archinstall fetches the package lists before it shows its menu
    machine.screenshot("installer.png")
    config = json.loads(machine.ok(f"khione-install answers {edition} 2>/dev/null || cat /root/arch-install-config.json"))
    machine.ok("mkdir -p /run/khione-test/bin")
    machine.write("/run/khione-test/config.json", json.dumps(answers(config)))
    machine.write("/run/khione-test/creds.json", json.dumps(credentials()))
    machine.write("/run/khione-test/bin/archinstall", WRAPPER)
    machine.ok(START_INSTALL.replace("EDITION", edition))
    job.says("Arch Linux")

    shown, until = 0, time.monotonic() + INSTALL_LIMIT
    while True:
        state, *headings = machine.lines(PROGRESS, 300) or [""]
        for heading in headings[shown:]:
            job.says(heading.removeprefix("== "))
        shown = len(headings)
        if state != "running" or time.monotonic() > until:
            break
        time.sleep(10)

    machine.save("cat /run/khione-test/install.log", "install.log")
    machine.save("cat /mnt/var/log/khione/install-*.log", "khione.log")
    machine.save("cat /var/log/archinstall/install.log", "archinstall.log")
    if state != "exited" or "Installation complete." not in (machine.folder / "khione.log").read_text():
        machine.screenshot("failed.png")
        why = f"took over {minutes(INSTALL_LIMIT)}" if state == "running" else "stopped with an error"
        raise Failed(f"the install {why}. See {machine.folder}/install.log")


def installed(edition):
    """The commit it was installed from."""
    return read(edition, "installed").get("commit") or latest()


def file_at(commit, path):
    """A file from the repo as it was then."""
    return git("show", f"{commit}:{path}")

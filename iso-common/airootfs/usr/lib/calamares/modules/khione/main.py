"""Khione's own steps in Calamares: runs /usr/local/bin/khione-install, and shows how far it is."""
import json
import re
import subprocess

import libcalamares

NAMES = {"base": "Installing Arch Linux", "boot": "Setting up how it starts", "system": "Installing Khione",
         "keep": "Installing a new Khione, with your files"}
doing = ""


def pretty_name():
    return NAMES[libcalamares.job.configuration["step"]]


def pretty_status_message():
    return doing


def command(step, known):
    """What to run, from what the pages before asked."""
    if step == "keep":
        with open("/run/khione-install/keep.json") as chosen:
            return [step, *json.load(chosen)]
    # "Khione Desktop, named Khione-PC"
    edition, name = re.fullmatch(r"Khione (\w+), named ([A-Za-z0-9-]+)", known("packagechooser_edition")).groups()
    root = known("rootMountPoint")
    if step == "boot":
        with open(f"{root}/etc/hostname", "w") as file:
            file.write(f"{name}\n")
    return [step, root] if step == "boot" else [step, root, edition.lower()]


def run():
    global doing
    step = libcalamares.job.configuration["step"]
    trouble = "It stopped without saying why."
    with subprocess.Popen(["/usr/local/bin/khione-install", *command(step, libcalamares.globalstorage.value)],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace") as process:
        for line in process.stdout:
            line = line.rstrip()
            if found := re.fullmatch(r"%% (\d+) (.*)", line):
                doing = found[2]
                libcalamares.job.setprogress(int(found[1]) / 100)
            elif line.startswith("%% error "):
                trouble = line.removeprefix("%% error ")
            libcalamares.utils.debug(line)
    if process.returncode:
        return "Khione couldn't be installed", f"{trouble[:1].upper()}{trouble[1:]}"
    return None

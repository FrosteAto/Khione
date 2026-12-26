#!/usr/bin/env python3
"""Builds the Khione ISOs and installs each one in its own virtual machine.

  tools/test-installs.py                    everything, for all four editions
  tools/test-installs.py desktop ulw        the same, for just these
  tools/test-installs.py open desktop       open an installed one in a window
  tools/test-installs.py run desktop 'ls'   run a command as root inside one
  tools/test-installs.py remove             delete the machines and ISOs

The installs use the ISO as it ships. The same start-install.sh runs, with the
disk and user questions answered in advance. Sign in as "tester", password "khione".

Only installing QEMU and building the ISOs need your password. The machines
run as you, with no network of their own that others can reach.
"""
import base64
import itertools
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import threading
import time

REPO = pathlib.Path(__file__).resolve().parent.parent
DATA = pathlib.Path.home() / ".local/share/khione/test-installs"
MENU = pathlib.Path.home() / ".local/share/applications"
EDITIONS = {"desktop": "Desktop", "server": "Server", "node": "Node", "ulw": "ULW"}
USER, PASSWORD = "tester", "khione"
DISK_MIB = 100 * 1024
OVMF = pathlib.Path("/usr/share/edk2/x64")
PORT = "khione.test"
INSTALL_LIMIT = 5 * 3600

# Runs as root inside the machine and answers over a virtual serial port. systemd
# gets it from the machine's firmware settings, so nothing is written to the disk.
AGENT = r"""
port=${1:-/dev/virtio-ports/khione.test}
work=$(mktemp -d)
exec 3<>"$port" || exit 1
while IFS=' ' read -r id command <&3; do
  base64 -d <<<"$command" >"$work/command"
  bash "$work/command" >"$work/output" 2>&1 </dev/null 3>&-
  printf '%s %s %s\n' "$id" "$?" "$(base64 -w0 "$work/output")" >&3
done
"""
AGENT_UNIT = """[Unit]
Description=Khione test agent
ConditionPathExists=!/etc/initrd-release
StartLimitIntervalSec=0

[Service]
ImportCredential=khione.agent
Environment=HOME=/root
ExecStart=/bin/bash ${CREDENTIALS_DIRECTORY}/khione.agent
Restart=always
RestartSec=1
"""
AGENT_WANTED = "[Unit]\nWants=khione-test-agent.service\n"


class Failed(Exception):
    pass


def say(text):
    print(f"[{time.strftime('%H:%M')}] {text}", flush=True)


def minutes(seconds):
    return f"{round(seconds / 60)} min"


# ---- answers for archinstall ----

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


# ---- one virtual machine ----

class Agent:
    """Sends commands to AGENT and waits for the answers."""
    ids = itertools.count(int(time.time()))

    def __init__(self, connection):
        self.connection = connection
        self.waiting = b""

    def _line(self, until):
        while b"\n" not in self.waiting:
            left = until - time.monotonic()
            if left <= 0:
                raise TimeoutError
            self.connection.settimeout(left)
            data = self.connection.recv(1 << 16)
            if not data:
                raise Failed("the virtual machine closed")
            self.waiting += data
        line, self.waiting = self.waiting.split(b"\n", 1)
        return line

    def run(self, command, timeout=60):
        """Returns the exit code and the output as bytes."""
        number = str(next(self.ids))
        self.connection.sendall(f"{number} {base64.b64encode(command.encode()).decode()}\n".encode())
        until = time.monotonic() + timeout
        while True:
            parts = self._line(until).split(b" ")
            if parts[0] == number.encode() and len(parts) == 3:  # else: an answer nobody waited for
                return int(parts[1]), base64.b64decode(parts[2])


class Machine:
    def __init__(self, edition):
        self.edition = edition
        self.folder = DATA / edition
        self.disk = self.folder / "disk.qcow2"
        self.process = self.agent = None

    def command(self, iso=None, window=False, gl=True):
        def credential(name, text):
            value = base64.b64encode(text.encode()).decode()
            return ["-smbios", f"type=11,value=io.systemd.credential.binary:{name}={value}"]

        command = [
            "qemu-system-x86_64", "-name", f"Khione Test: {EDITIONS[self.edition]}",
            "-machine", "q35,accel=kvm", "-cpu", "host",
            "-smp", str(max(2, (os.cpu_count() or 4) - 2)), "-m", "8G",
            "-drive", f"if=pflash,format=raw,readonly=on,file={OVMF}/OVMF_CODE.4m.fd",
            "-drive", f"if=pflash,format=raw,file={self.folder}/firmware.fd",
            "-drive", f"if=none,id=disk,file={self.disk},discard=unmap",
            "-device", "virtio-blk-pci,drive=disk,bootindex=1",
            "-nic", "user,model=virtio-net-pci",
            "-device", "virtio-rng-pci", "-device", "qemu-xhci", "-device", "usb-tablet",
            "-device", "virtio-serial-pci",
            "-chardev", f"socket,id=agent,path={self.folder}/agent.sock,server=on,wait=off",
            "-device", f"virtserialport,chardev=agent,name={PORT}",
            "-qmp", f"unix:{self.folder}/control.sock,server=on,wait=off",
            "-audiodev", f"{'pipewire' if window else 'none'},id=sound",
            "-device", "ich9-intel-hda", "-device", "hda-duplex,audiodev=sound",
            *credential("khione.agent", AGENT),
            *credential("systemd.extra-unit.khione-test-agent.service", AGENT_UNIT),
            *credential("systemd.unit-dropin.multi-user.target~khione-test", AGENT_WANTED),
        ]
        if window:
            command += ["-device", "virtio-vga-gl" if gl else "virtio-vga",
                        "-display", f"gtk,gl={'on' if gl else 'off'}"]
        else:
            command += ["-device", "virtio-vga,xres=1600,yres=900", "-display", "none"]
        if iso:
            command += ["-drive", f"if=none,id=iso,format=raw,readonly=on,file={iso}",
                        "-device", "ide-cd,drive=iso,bootindex=2"]
        return command

    def create(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        for old in self.folder.iterdir():
            old.unlink()
        shutil.copyfile(OVMF / "OVMF_VARS.4m.fd", self.folder / "firmware.fd")
        subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", self.disk, f"{DISK_MIB}M"], check=True)

    def running(self):
        try:
            self._connect("control.sock").close()
            return True
        except OSError:
            return False

    def start(self, iso=None, detached=False):
        if self.running():
            raise Failed("its virtual machine is already running, so close that first")
        with open(self.folder / "qemu.log", "ab") as log:
            self.process = subprocess.Popen(self.command(iso), stdin=subprocess.DEVNULL, stdout=log,
                                            stderr=log, start_new_session=detached)
        for _ in range(50):
            if self.running():
                return
            if self.process.poll() is not None:
                break
            time.sleep(0.2)
        raise Failed(f"QEMU didn't start. See {self.folder}/qemu.log")

    def _connect(self, name):
        connection = socket.socket(socket.AF_UNIX)
        connection.settimeout(10)
        try:
            connection.connect(str(self.folder / name))
        except OSError:
            connection.close()
            raise
        return connection

    def attach(self, timeout=300):
        """Waits until the system inside has started far enough to answer."""
        self.agent = Agent(self._connect("agent.sock"))
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            try:
                self.agent.run("true", timeout=10)
                return
            except TimeoutError:
                pass
        self.screenshot("stuck.png")
        raise Failed(f"it didn't start within {minutes(timeout)}. See {self.folder}/stuck.png")

    def run(self, command, timeout=60):
        return self.agent.run(command, timeout)

    def text(self, command, timeout=60):
        return self.run(command, timeout)[1].decode(errors="replace").strip()

    def write(self, path, content):
        code, output = self.run(f"base64 -d >{path} <<<{base64.b64encode(content.encode()).decode()}")
        if code:
            raise Failed(f"couldn't write {path}: {output.decode(errors='replace')}")

    def save(self, command, name):
        """Keeps a command's output as a file next to the machine."""
        (self.folder / name).write_bytes(self.run(command, 300)[1])

    def control(self, *steps):
        """Sends QMP commands: (name, arguments) pairs."""
        with self._connect("control.sock") as connection, connection.makefile("rw") as stream:
            stream.readline()
            for name, arguments in (("qmp_capabilities", {}), *steps):
                stream.write(json.dumps({"execute": name, "arguments": arguments}) + "\n")
                stream.flush()
                while True:
                    answer = json.loads(stream.readline() or '{"error": "closed"}')
                    if "error" in answer:
                        raise Failed(f"QEMU refused {name}: {answer['error']}")
                    if "return" in answer:
                        break

    def screenshot(self, name):
        self.control(("screendump", {"filename": str(self.folder / name), "format": "png"}))

    def type(self, text):
        """Presses keys. Lower-case letters and digits, then Enter."""
        for key in [*text, "ret"]:
            self.control(("send-key", {"keys": [{"type": "qcode", "data": key}]}))
            time.sleep(0.1)

    def stop(self):
        """Shuts down properly, and pulls the plug if that takes over 2 minutes."""
        if not self.running():
            return
        try:
            if self.agent:
                self.run("systemctl --no-block poweroff", 10)
            else:
                self.control(("system_powerdown", {}))
        except (Failed, OSError):
            pass
        until = time.monotonic() + 120
        while self.running():
            if time.monotonic() > until:
                try:
                    self.control(("quit", {}))
                except (Failed, OSError, ValueError):
                    pass
                break
            time.sleep(1)
        if self.process:
            self.process.wait(30)
        self.agent = None


# ---- installing and checking ----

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
  script -qefc /root/start-install.sh /run/khione-test/install.log
"""

PROGRESS = """
systemctl show khione-install.service -p SubState --value
grep -ah '^== ' /mnt/var/log/khione/install-*.log 2>/dev/null
"""

CHECK = r"""
part() { printf '\n## %s\n' "$1"; }
echo "State: $(systemctl is-system-running)"
part "Failed services"; systemctl --failed --no-legend --plain
part "Still starting"; systemctl list-jobs --no-legend
part "Errors since startup"; journalctl -b -p err --no-pager -o short-monotonic | tail -n 200
part "DNS"; grep -v '^#' /etc/resolv.conf; journalctl -b -u khione-post-boot-tasks --no-pager -o cat | tail -n 5
part "Firewall"; ufw status
part "Listening"; ss -tulnp
part "SSH"; command -v sshd && sshd -T 2>&1 | grep -E '^(permitrootlogin|passwordauthentication|maxauthtries)'
part "Containers"; command -v docker && docker ps -a --format '{{.Names}}: {{.Status}}'
part "Khione tools"; ls /usr/local/bin; ls /usr/share/applications | grep -i khione
part "Leftovers"; ls /etc/sudoers.d; ls -a /root; ls -A /home/*/
part "Damaged packages"; pacman -Qk 2>/dev/null | grep -v ' 0 missing files'
part "Packages"; pacman -Q | wc -l; pacman -Qm
part "Disk"; df -h / /boot
part "Enabled services"; systemctl list-unit-files --state=enabled --no-legend --plain | awk '{print $1}'
"""

CHECK_DESKTOP = r"""
printf '\n## Running after signing in\n'; ps -u tester -o comm= | sort | uniq -c
printf '\n## Errors from the desktop\n'; journalctl -b _UID=1000 -p warning --no-pager -o short-monotonic | tail -n 200
printf '\n## Failed user services\n'; systemctl --user --machine=tester@ --failed --no-legend --plain
"""


def install(machine, iso):
    machine.create()
    machine.start(iso)
    machine.attach()
    machine.run("timeout 240 systemctl is-system-running --wait", 300)
    time.sleep(30)  # archinstall fetches the package lists before it shows its menu
    machine.screenshot("1-installer.png")

    config = json.loads(machine.text("cat /root/arch-install-config.json"))
    machine.run("mkdir -p /run/khione-test/bin")
    machine.write("/run/khione-test/config.json", json.dumps(answers(config)))
    machine.write("/run/khione-test/creds.json", json.dumps(credentials()))
    machine.write("/run/khione-test/bin/archinstall", WRAPPER)
    code, output = machine.run(START_INSTALL)
    if code:
        raise Failed(f"the installer didn't start: {output.decode(errors='replace')}")

    shown, until = 0, time.monotonic() + INSTALL_LIMIT
    while True:
        state, *headings = machine.text(PROGRESS, 300).splitlines() or [""]
        for heading in headings[shown:]:
            say(f"  {heading.removeprefix('== ')}")
        shown = len(headings)
        if state != "running" or time.monotonic() > until:
            break
        time.sleep(15)

    machine.save("cat /run/khione-test/install.log", "install.log")
    machine.save("cat /mnt/var/log/khione/install-*.log", "khione.log")
    machine.save("cat /var/log/archinstall/install.log", "archinstall.log")
    if state != "exited" or b"Installation complete." not in (machine.folder / "khione.log").read_bytes():
        machine.screenshot("failed.png")
        why = f"took over {minutes(INSTALL_LIMIT)}" if state == "running" else "stopped with an error"
        raise Failed(f"the install {why}. See {machine.folder}/install.log")
    machine.stop()
    # To go back to the moment before the first start: qemu-img snapshot -a fresh disk.qcow2
    subprocess.run(["qemu-img", "snapshot", "-c", "fresh", machine.disk], check=True)


def first_start(machine):
    machine.start()
    machine.attach()
    machine.run("timeout 600 systemctl is-system-running --wait", 660)
    machine.screenshot("2-sign-in.png")
    machine.save(CHECK, "check.txt")
    failed = machine.text("systemctl --failed --no-legend --plain | awk '{print $1}'").split()

    machine.type(USER)
    time.sleep(2)
    machine.type(PASSWORD)
    time.sleep(120)  # drawn without a graphics card, so it's slow
    machine.screenshot("3-desktop.png")
    machine.save(CHECK_DESKTOP, "check-desktop.txt")
    machine.stop()
    return failed


# ---- the parts that need a password ----

def keep_password():
    if subprocess.run(["sudo", "-v"]).returncode:
        sys.exit("That needs your password.")

    def refresh():
        while subprocess.run(["sudo", "-n", "-v"], stderr=subprocess.DEVNULL).returncode == 0:
            time.sleep(60)
    threading.Thread(target=refresh, daemon=True).start()


def git(*arguments):
    return subprocess.run(["git", "-C", REPO, *arguments], capture_output=True, text=True, check=True).stdout.strip()


def build(editions):
    """Builds from the last commit, so files being edited meanwhile don't end up in an ISO."""
    commit = git("log", "-1", "--format=%H", "--", "build-iso.sh", "install.sh", "iso-common", "payload")
    isos = DATA / "iso"
    isos.mkdir(parents=True, exist_ok=True)

    def built(edition):
        note = isos / f"{edition}.commit"
        return note.exists() and note.read_text() == commit and (isos / f"Khione_{EDITIONS[edition]}.iso").exists()

    wanted = [edition for edition in editions if not built(edition)]
    tools = ["qemu-desktop", "edk2-ovmf", "archiso"]
    missing = subprocess.run(["pacman", "-T", *tools], capture_output=True, text=True).stdout.split()
    if not wanted and not missing:
        return []
    keep_password()
    if missing:
        say(f"Installing {', '.join(missing)}...")
        if subprocess.run(["sudo", "pacman", "-S", "--needed", "--noconfirm", *missing]).returncode:
            sys.exit("Installing those didn't work. Tell Claude, or update this PC and try again.")

    problems = []
    source = DATA / "source"
    shutil.rmtree(source, ignore_errors=True)
    source.mkdir()
    archive = subprocess.run(["git", "-C", REPO, "archive", commit], capture_output=True, check=True).stdout
    subprocess.run(["tar", "-x", "-C", source], input=archive, check=True)
    for edition in wanted:
        name, log, began = f"Khione_{EDITIONS[edition]}.iso", DATA / f"build-{edition}.log", time.monotonic()
        say(f"Building {name}...")
        with open(log, "wb") as output:
            code = subprocess.run([source / "build-iso.sh", edition], stdout=output, stderr=output).returncode
        if code or not (source / "out" / name).exists():
            say(f"  That didn't work. See {log}")
            problems.append(edition)
            continue
        shutil.move(source / "out" / name, isos / name)
        (isos / f"{edition}.commit").write_text(commit)
        say(f"  Done in {minutes(time.monotonic() - began)}.")
    return problems


# ---- commands ----

def add_to_menu(edition):
    MENU.mkdir(parents=True, exist_ok=True)
    (MENU / f"khione-test-{edition}.desktop").write_text(
        "[Desktop Entry]\nType=Application\nCategories=System;\nIcon=computer\n"
        f"Name=Khione Test: {EDITIONS[edition]}\n"
        f"Comment=A fresh install in a window. Sign in as {USER}, password {PASSWORD}\n"
        f'Exec=python3 "{pathlib.Path(__file__).resolve()}" open {edition}\n')


def everything(editions):
    if not os.access("/dev/kvm", os.R_OK | os.W_OK):
        sys.exit("This PC can't run virtual machines: /dev/kvm is missing or closed to you.")
    DATA.mkdir(parents=True, exist_ok=True)
    DATA.chmod(0o700)
    if shutil.disk_usage(DATA).free < 250 << 30:
        sys.exit("This needs 250 GB free.")
    # Keeps the PC awake until this is done.
    subprocess.Popen(["systemd-inhibit", "--what=idle:sleep", "--who=Khione", "--why=Testing Khione installs",
                      "tail", f"--pid={os.getpid()}", "-f", "/dev/null"], stderr=subprocess.DEVNULL)

    broken = build(editions)
    results = {edition: "NOT finished: the ISO didn't build" for edition in broken}
    for edition in editions:
        machine, began = Machine(edition), time.monotonic()
        if edition in broken:
            continue
        if machine.running():
            results[edition] = "NOT finished: its virtual machine is open, so close that first"
            continue
        say(f"Installing {EDITIONS[edition]}...")
        try:
            install(machine, DATA / "iso" / f"Khione_{EDITIONS[edition]}.iso")
            took = minutes(time.monotonic() - began)
            say("  Installed. Starting it for the first time...")
            add_to_menu(edition)
            failed = first_start(machine)
            results[edition] = f"installed in {took}, " + (
                f"failed services: {', '.join(failed)}" if failed else "every service started")
        except (Failed, OSError, ValueError, subprocess.SubprocessError) as problem:
            results[edition] = f"NOT finished: {problem or type(problem).__name__}"
            machine.stop()
        say(f"  {results[edition]}")

    lines = [f"{EDITIONS[edition]}: {result}" for edition, result in results.items()]
    (DATA / "summary.txt").write_text("\n".join(lines) + "\n")
    print("\n" + "\n".join(lines))
    print(f"\nLogs and screenshots: {DATA}")
    print(f'To look around one, open KRunner and type "Khione Test". Sign in as {USER}, password {PASSWORD}.')
    return int(any(result.startswith("NOT") for result in results.values()))


def open_window(edition):
    machine = Machine(edition)

    def tell(text):
        print(text)
        subprocess.run(["notify-send", "-a", "Khione Test", f"Khione Test: {EDITIONS[edition]}", text], check=False)

    if not machine.disk.exists():
        tell("It isn't installed yet. Run tools/test-installs.py first.")
        return 1
    if machine.running():
        tell("It's already running.")
        return 1
    for gl in (True, False):  # some graphics drivers can't share the card with a window
        began = time.monotonic()
        result = subprocess.run(machine.command(window=True, gl=gl), stderr=subprocess.PIPE, text=True)
        if result.returncode == 0:
            return 0
        if time.monotonic() - began > 20:
            break
    tell(f"It closed with an error: {result.stderr.strip()[-300:]}")
    return 1


def remove():
    for edition in EDITIONS:
        Machine(edition).stop()
        (MENU / f"khione-test-{edition}.desktop").unlink(missing_ok=True)
    shutil.rmtree(DATA, ignore_errors=True)
    print("Removed the test machines and their ISOs. QEMU stays installed.")


def main(arguments):
    if set(arguments) & {"-h", "--help"}:
        print(__doc__)
        return 0
    action, *rest = arguments or ["all"]
    if action == "remove" and not rest:
        return remove()
    if action in ("open", "run", "start", "stop", "shot") and rest and rest[0] in EDITIONS:
        machine = Machine(rest[0])
        if action == "open":
            return open_window(rest[0])
        if action == "start":
            return machine.start(detached=True)
        if action == "stop":
            return machine.stop()
        if action == "shot":
            machine.screenshot("shot.png")
            return print(machine.folder / "shot.png")
        machine.attach()
        code, output = machine.run(" ".join(rest[1:]), 3600)
        sys.stdout.buffer.write(output)
        return code
    editions = list(EDITIONS) if arguments in ([], ["all"]) else arguments
    if not set(editions) <= set(EDITIONS):
        print(__doc__)
        return 2
    return everything(editions)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Failed as problem:
        sys.exit(f"Didn't work: {problem}")
    except KeyboardInterrupt:
        sys.exit("\nStopped.")

"""One virtual machine: starting it, running commands inside it, and seeing its screen.

It runs as you, without root, and other computers can't reach it. Each edition has three disks:

    base.qcow2   the finished install, never started
    play.qcow2   the changes made in the machine you open
    test.qcow2   the changes the tests make

The last two start out empty on top of the first, so "start fresh" takes no time at all.
"""
import base64
import contextlib
import fcntl
import itertools
import json
import os
import pathlib
import shutil
import socket
import struct
import subprocess
import time
import zlib

from . import DATA, EDITIONS, PASSWORD, USER, Failed, minutes

DISK_MIB = 100 * 1024
OVMF = pathlib.Path("/usr/share/edk2/x64")
PORT = "khione.test"
RENDER = pathlib.Path("/dev/dri/renderD128")
# What each edition gets once it's installed, in GB. Installing takes more.
MEMORY = {"desktop": 4, "server": 6, "node": 4, "ulw": 2}
INSTALL_MEMORY = {"desktop": 8, "server": 6, "node": 4, "ulw": 4}
LEFT_OVER = 2  # for whoever is using this PC

# Runs as root inside the machine and answers over a virtual serial port. systemd
# gets it from the machine's firmware settings, so nothing is written to the disk.
AGENT = r"""
port=${1:-/dev/virtio-ports/khione.test}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
while true; do
  exec 3<>"$port" || exit 1
  while IFS=' ' read -r id seconds command <&3; do
    base64 -d <<<"$command" >"$work/command"
    timeout -k 5 "$seconds" bash "$work/command" >"$work/output" 2>&1 </dev/null 3>&-
    printf '%s %s %s\n' "$id" "$?" "$(base64 -w0 "$work/output")" >&3
  done
  [[ -c $port ]] || exit
  exec 3>&-
  sleep 0.2  # nobody is connected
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

# Runs the rest of the line as the signed-in user, inside their desktop.
AS_USER = (f"runuser -u {USER} -- env XDG_RUNTIME_DIR=/run/user/1000 HOME=/home/{USER} "
           "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus ")


class Agent:
    """Sends commands to AGENT and waits for the answers."""
    ids = itertools.count(time.time_ns())

    def __init__(self, connection):
        self.connection = connection
        self.waiting = b""

    def _line(self, until):
        while b"\n" not in self.waiting:
            left = until - time.monotonic()
            if left <= 0:
                raise TimeoutError("no answer from inside the machine")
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
        self.connection.sendall(f"{number} {timeout} {base64.b64encode(command.encode()).decode()}\n".encode())
        limit = time.monotonic() + timeout
        until = limit + 10  # the machine stops the command itself, if it can
        while True:
            parts = self._line(until).split(b" ")
            if parts[0] == number.encode() and len(parts) == 3:  # else: an answer nobody waited for
                if parts[1] in (b"124", b"137") and time.monotonic() >= limit:
                    raise TimeoutError(f"it took over {timeout} seconds")
                return int(parts[1]), base64.b64decode(parts[2])


class Machine:
    def __init__(self, edition, copy="play"):
        self.edition, self.copy = edition, copy
        self.folder = DATA / edition
        self.base = self.folder / "base.qcow2"
        self.disk = self.base if copy == "base" else self.folder / f"{copy}.qcow2"
        self.agent = None
        self.bios = False  # a computer from before UEFI
        self.lock = ""     # the password of its disk, by the keys' places on an American keyboard

    def path(self, name):
        return self.folder / f"{self.copy}.{name}"

    # ---- disks ----

    def create(self):
        """An empty disk to install on."""
        self.folder.mkdir(parents=True, exist_ok=True)
        for old in self.folder.glob("*.qcow2"):
            old.unlink()
        shutil.copyfile(OVMF / "OVMF_VARS.4m.fd", self.path("firmware"))
        subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", self.base, f"{DISK_MIB}M"], check=True)

    def empty(self):
        """A disk of its own with nothing on it."""
        shutil.copyfile(OVMF / "OVMF_VARS.4m.fd", self.path("firmware"))
        subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", self.disk, f"{DISK_MIB}M"], check=True)

    def fresh(self):
        """Back to the moment before the first start."""
        shutil.copyfile(self.folder / "base.firmware", self.path("firmware"))
        subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", self.base.name, self.disk],
                       cwd=self.folder, check=True)

    # ---- on and off ----

    def command(self, iso=None, gl=True, memory=None, iso_first=False):
        def credential(name, text):
            value = base64.b64encode(text.encode()).decode()
            return ["-smbios", f"type=11,value=io.systemd.credential.binary:{name}={value}"]

        command = [
            "qemu-system-x86_64", "-name", f"Khione {EDITIONS[self.edition]} ({self.copy})",
            "-machine", "q35,accel=kvm", "-cpu", "host",
            "-smp", str(max(2, (os.cpu_count() or 4) - 2)), "-m", f"{memory or MEMORY[self.edition]}G",
            "-drive", f"if=none,id=disk,file={self.disk},discard=unmap,detect-zeroes=unmap",
            "-device", "virtio-blk-pci,drive=disk,bootindex=2",
            "-nic", "user,model=virtio-net-pci",
            "-device", "virtio-rng-pci", "-device", "qemu-xhci", "-device", "usb-tablet",
            "-device", "virtio-serial-pci",
            "-chardev", f"socket,id=agent,path={self.path('agent')},server=on,wait=off",
            "-device", f"virtserialport,chardev=agent,name={PORT}",
            "-qmp", f"unix:{self.path('control')},server=on,wait=off",
            # The window shows the first one; the previews and the tests look at the second.
            "-spice", f"unix=on,addr={self.path('screen')},disable-ticketing=on",
            "-vnc", f"unix:{self.path('preview')},share=force-shared",
            "-audiodev", "spice,id=sound", "-device", "ich9-intel-hda", "-device", "hda-duplex,audiodev=sound",
            *credential("khione.agent", AGENT),
            *credential("systemd.extra-unit.khione-test-agent.service", AGENT_UNIT),
            *credential("systemd.unit-dropin.multi-user.target~khione-test", AGENT_WANTED),
        ]
        if not self.bios:
            command += ["-drive", f"if=pflash,format=raw,readonly=on,file={OVMF}/OVMF_CODE.4m.fd",
                        "-drive", f"if=pflash,format=raw,file={self.path('firmware')}"]
        if gl:  # draws with this PC's own graphics
            command += ["-device", "virtio-vga-gl,xres=1600,yres=900",
                        "-display", f"egl-headless,rendernode={RENDER}"]
        else:
            command += ["-device", "virtio-vga,xres=1600,yres=900", "-display", "none"]
        if iso:
            command += ["-drive", f"if=none,id=iso,format=raw,readonly=on,file={iso}",
                        "-device", f"ide-cd,drive=iso,bootindex={1 if iso_first else 3}"]
        return command

    def running(self):
        try:
            self._connect("control").close()
            return True
        except OSError:
            return False

    def start(self, iso=None, memory=None, iso_first=False):
        """Starts it and comes back. It keeps running when this program ends. With an ISO it starts from
        the disk if there's something on it, or from the ISO first."""
        if self.running():
            return
        self.agent = None
        log = self.path("qemu.log")
        for gl in (RENDER.exists(), False):  # some graphics drivers can't do it
            with open(log, "wb") as output:
                process = subprocess.Popen(self.command(iso, gl, memory, iso_first), stdin=subprocess.DEVNULL, stdout=output,
                                           stderr=output, start_new_session=True)
            until = time.monotonic() + 3
            while process.poll() is None:
                if self.running() and time.monotonic() > until:
                    return
                time.sleep(0.2)
        raise Failed(f"QEMU didn't start: {log.read_text(errors='replace').strip()[-300:]}")

    def _connect(self, name):
        connection = socket.socket(socket.AF_UNIX)
        connection.settimeout(10)
        try:
            connection.connect(str(self.path(name)))
        except OSError:
            connection.close()
            raise
        return connection

    def attach(self, timeout=300):
        """Waits until the system inside has started far enough to answer."""
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            try:
                self.agent = Agent(self._connect("agent"))
                self.agent.run("true", timeout=10)
                return
            except (TimeoutError, ConnectionError):
                if self.lock:  # it's asking for that, or not yet
                    self.type(self.lock)
            except OSError:
                if not self.running():
                    raise Failed("the virtual machine closed") from None
                time.sleep(1)
        self.agent = None
        self.screenshot("stuck.png")
        raise Failed(f"it didn't start within {minutes(timeout)}. See {self.folder}/stuck.png")

    def settle(self):
        """Waits until everything that starts with the system has."""
        self.attach()
        self.run("timeout 600 systemctl is-system-running --wait", 660)

    def reboot(self):
        this_time = "cat /proc/sys/kernel/random/boot_id"
        before = self.text(this_time)
        with contextlib.suppress(Failed, OSError):  # it can be gone before it has answered
            self.run("systemctl --no-block reboot", 10)
        self.agent = None
        time.sleep(10)
        self.settle()
        if self.text(this_time) == before:
            raise Failed("it didn't restart")

    def stop(self):
        """Shuts down properly, and pulls the plug if that takes over 2 minutes."""
        if not self.running():
            return
        try:
            if not self.agent:
                self.attach(5)
            self.run("systemctl --no-block poweroff", 10)
        except (Failed, OSError):
            self._try_control("system_powerdown")
        until = time.monotonic() + 120
        while self.running():
            if time.monotonic() > until:
                self.unplug()
                break
            time.sleep(0.5)
        self.agent = None

    def unplug(self):
        self._try_control("quit")
        until = time.monotonic() + 10
        while self.running() and time.monotonic() < until:
            time.sleep(0.2)

    def _try_control(self, name):
        try:
            self.control((name, {}))
        except (Failed, OSError, ValueError):
            pass

    # ---- inside ----

    def run(self, command, timeout=60):
        """Runs a command as root. Returns its exit code and output."""
        if not self.agent:
            raise Failed("the system inside doesn't answer")
        code, output = self.agent.run(command, timeout)
        return code, output.decode(errors="replace").strip()

    def text(self, command, timeout=60):
        return self.run(command, timeout)[1]

    def lines(self, command, timeout=60):
        return [line for line in self.text(command, timeout).splitlines() if line.strip()]

    def ok(self, command, timeout=60):
        """Like text, for commands that have to work."""
        code, output = self.run(command, timeout)
        if code:
            raise Failed(f"`{command.strip().splitlines()[0][:80]}` stopped with code {code}: {output[-400:]}")
        return output

    def as_user(self, command, timeout=60):
        """Runs a command as the signed-in user, inside their desktop."""
        return self.run(AS_USER + "bash -c " + quoted(command), timeout)

    def write(self, path, content):
        self.ok(f"base64 -d >{path} <<<{base64.b64encode(content.encode()).decode()}")

    def save(self, command, name):
        """Keeps a command's output as a file next to the machine."""
        (self.folder / name).write_text(self.text(command, 300))

    # ---- screen and keyboard ----

    def control(self, *steps):
        """Sends QMP commands: (name, arguments) pairs."""
        with self._connect("control") as connection, connection.makefile("rw") as stream:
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

    def picture(self):
        """What's on the screen: width, height, and 4 bytes per pixel (blue, green, red, unused)."""
        with self._connect("preview") as connection:
            return one_frame(connection)

    def screenshot(self, name):
        try:
            (self.folder / name).write_bytes(png(*self.picture()))
        except (Failed, OSError):
            pass  # nothing to see any more

    def keys(self, *together):
        """Presses these at the same time, by their place on an American keyboard."""
        self.control(("send-key", {"keys": [{"type": "qcode", "data": key} for key in together]}))
        time.sleep(0.1)

    def type(self, text, end="ret"):
        """Letters, digits and slashes, then Enter."""
        for letter in text:
            self.keys(*(["shift"] if letter.isupper() else []), {"/": "slash", " ": "spc"}.get(letter, letter.lower()))
        if end:
            self.keys(end)

    def click(self, x, y):
        width, height, _ = self.picture()
        places = [{"type": "abs", "data": {"axis": axis, "value": round((place + 0.5) * 0x7fff / size)}}
                  for axis, place, size in (("x", x, width), ("y", y, height))]
        self.control(("input-send-event", {"events": places}))
        for down in (True, False):
            time.sleep(0.15)
            self.control(("input-send-event", {"events": [{"type": "btn", "data": {"button": "left", "down": down}}]}))
        time.sleep(0.5)

    def sign_in(self):
        """Signs in at the text screen, and waits for the desktop. Returns how long that took."""
        signed_in = f"loginctl list-sessions --no-legend | grep -q ' {USER} *seat0 '"
        began = time.monotonic()
        for _ in range(2):  # five wrong passwords would lock the account
            if self.run("test -s /var/cache/tuigreet/lastuser")[0]:  # else it's filled in already
                self.type(USER)
                time.sleep(1.5)
            self.type(PASSWORD)
            if self.run(f"timeout 20 bash -c \"until {signed_in}; do sleep 0.5; done\"", 40)[0] == 0:
                break
        else:
            self.screenshot("stuck.png")
            raise Failed(f"signing in didn't work. See {self.folder}/stuck.png")
        # Its programs are there before it is: on a busy PC the screen stays black for a while.
        there = "pgrep xfce4-panel || { systemctl --user -q is-active plasma-plasmashell && busctl --user status org.kde.KWin; }"
        if self.as_user(f"timeout 240 bash -c 'until {there}; do sleep 0.5; done'", 260)[0]:
            self.screenshot("stuck.png")
            raise Failed(f"the desktop didn't appear. See {self.folder}/stuck.png")
        return time.monotonic() - began


def spare_memory():
    """GB this PC has free, less what machines that are on may still fill, and how many of those there are."""
    with open("/proc/meminfo") as lines:
        free, on = int(next(line for line in lines if line.startswith("MemAvailable")).split()[1]), 0
    for process in pathlib.Path("/proc").glob("[0-9]*"):
        try:
            command = (process / "cmdline").read_text().split("\0")
            if not command[0].endswith("qemu-system-x86_64") or not any(str(DATA) in part for part in command):
                continue
            used = next(line for line in (process / "status").read_text().splitlines() if line.startswith("VmRSS"))
        except (OSError, StopIteration, UnicodeDecodeError):  # it just ended
            continue
        free -= max(0, int(command[command.index("-m") + 1].removesuffix("G")) * 2**20 - int(used.split()[1]))
        on += 1
    return free / 2**20, on


@contextlib.contextmanager
def room(wanted, job):
    """Waits until there's memory for one more machine, which is to be started before anyone else looks."""
    with open(DATA / "memory.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        waiting = False
        while True:
            spare, on = spare_memory()
            if not on or spare - LEFT_OVER >= wanted:  # by itself, any of them may start
                break
            if not waiting:
                job.stage_is("Waiting for memory")
                waiting = True
            time.sleep(5)
        yield


def quoted(text):
    return "'" + text.replace("'", "'\\''") + "'"


# ---- the least of VNC that gets one picture ----

def one_frame(connection):
    stream = connection.makefile("rb")

    def read(length):
        data = stream.read(length)
        if len(data) < length:
            raise Failed("the screen closed")
        return data

    def ask():
        connection.sendall(struct.pack(">BBHHHH", 3, 0, 0, 0, width, height))
        return bytearray(width * height * 4), 0

    connection.sendall(read(12))  # the same version back
    read(read(1)[0])  # ways to sign in; 1 is none, which a private socket doesn't need
    connection.sendall(b"\x01")
    if read(4) != b"\0\0\0\0":
        raise Failed("the screen is closed to us")
    connection.sendall(b"\x01")
    width, height = struct.unpack(">HH", read(4))
    read(16)
    read(struct.unpack(">I", read(4))[0])
    connection.sendall(struct.pack(">B3xBBBBHHHBBB3x", 0, 32, 24, 0, 1, 255, 255, 255, 16, 8, 0))
    connection.sendall(struct.pack(">BxHii", 2, 2, 0, -223))  # plain pixels, and changes of size
    pixels, done = ask()
    while done < width * height:
        kind = read(1)[0]
        if kind == 2:  # a bell
            continue
        if kind != 0:
            raise Failed(f"the screen sent something unexpected ({kind})")
        for _ in range(struct.unpack(">xH", read(3))[0]):
            left, top, wide, high, encoding = struct.unpack(">HHHHi", read(12))
            if encoding == -223:
                width, height = wide, high
                pixels, done = ask()
                continue
            data = read(wide * high * 4)
            done += wide * high
            for line in range(high):
                at = ((top + line) * width + left) * 4
                pixels[at:at + wide * 4] = data[line * wide * 4:(line + 1) * wide * 4]
    return width, height, bytes(pixels)


def png(width, height, pixels):
    colours = bytearray(width * height * 3)
    colours[0::3], colours[1::3], colours[2::3] = pixels[2::4], pixels[1::4], pixels[0::4]
    lines = b"".join(b"\0" + colours[line * width * 3:(line + 1) * width * 3] for line in range(height))

    def part(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + part(b"IDAT", zlib.compress(lines, 1)) + part(b"IEND", b""))

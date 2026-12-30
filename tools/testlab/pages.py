"""Goes through the ISO's windows the way somebody would: it reads what's on the screen, and answers
with a mouse and a keyboard.

What's on the screen comes from AT-SPI, which is what screen readers use, so a button without a
name can't be found here either.
"""
import json
import re
import time

from . import EDITIONS, PASSWORD, USER, Failed, minutes

LOG = "/root/.cache/calamares/session.log"
LIMIT = 5 * 3600
BUS = "export DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/0/bus"
# Everything that can be seen, one line each: kind, name, middle, what it's like.
READER = """
import json
import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi

def walk(node):
    try:
        if part := node.get_component_iface():  # programs themselves aren't anywhere
            like = node.get_state_set()
            if not like.contains(Atspi.StateType.SHOWING):
                return
            box = part.get_extents(Atspi.CoordType.SCREEN)
            print(json.dumps([node.get_role_name(), node.get_name(), box.x + box.width // 2, box.y + box.height // 2,
                              [each for each in ("ENABLED", "CHECKED", "FOCUSED") if like.contains(getattr(Atspi.StateType, each))]]))
        for number in range(min(node.get_child_count(), 300)):
            if child := node.get_child_at_index(number):
                walk(child)
    except Exception:
        pass  # it went away while it was looked at

screen = Atspi.get_desktop(0)
for number in range(screen.get_child_count()):
    walk(screen.get_child_at_index(number))
"""
# Programs only tell what they show once somebody asks for it, so the windows have to start again after this.
LISTEN = f"""
{BUS}
pacman -Sy --needed --noconfirm python-gobject
busctl --user set-property org.a11y.Bus /org/a11y/bus org.a11y.Status IsEnabled b true
"""

# For by_hand.
PARTED = """sfdisk /dev/vda <<<'label: gpt
size=1GiB, type=uefi
size=60GiB, type=linux
type=linux'"""


class Pages:
    def __init__(self, machine):
        self.machine = machine

    def listen(self, first="true"):
        """first: what's done before the windows start again."""
        self.machine.settle()
        self.machine.ok("timeout 60 bash -c 'until [[ -S /run/user/0/bus ]]; do sleep 0.5; done'", 70)
        self.machine.ok(LISTEN, 300)
        self.machine.write("/run/khione-reader.py", READER)
        self.machine.ok(f"{first}\nsystemctl restart getty@tty1.service", 300)

    def all(self):
        """What can be seen now."""
        return [json.loads(line) for line in self.machine.lines(f"{BUS}; python3 /run/khione-reader.py", 60) if line.startswith("[")]

    def find(self, name, kind="", timeout=60, ready=True):
        """The first thing with this name, once it's there and can be used."""
        until = time.monotonic() + timeout
        while True:
            seen = self.all()
            for each in seen:
                if name in each[1] and kind in each[0] and (not ready or "ENABLED" in each[4]):
                    return each
            if time.monotonic() > until:
                self.machine.screenshot("stuck.png")
                raise Failed(f"the installer didn't show \"{name}\" within {minutes(timeout)}. See {self.machine.folder}/stuck.png")
            time.sleep(1)

    def press(self, name, kind="", timeout=60):
        _, _, x, y, _ = self.find(name, kind, timeout)
        self.machine.click(x, y)

    def next(self, shows):
        """On to the next page, which has this on it."""
        self.press("Next", "button")
        self.find(shows)
        self.machine.screenshot(f"installer-{shows.split()[-1].strip('?:').lower()}.png")

    def replace(self, text, end):
        """Types this in place of what's in the field. Not with Ctrl + A, which is Ctrl + Q on a French keyboard."""
        self.machine.keys("home")
        self.machine.keys("shift", "end")
        self.machine.type(text, end)

    def fill_in(self, *answers):
        """Types these in the fields of a page, from the one that's selected."""
        for answer in answers:
            self.replace(answer, "tab")

    # ---- from the first page to the last ----

    def install(self, job, edition, disk=None, layout=None):
        """disk(pages) answers the page about the disk, and layout is a keyboard's language and what it's called there."""
        self.find("This program will ask")
        self.next("Which Khione edition do you want?")
        self.press(EDITIONS[edition], "radio button")
        self.next("Region:")
        self.next("Keyboard model:")
        if layout:
            self.press("English (UK)", "list item")
            self.machine.type(layout, "")
        self.next("Select storage device:")
        (disk or whole_disk)(self)
        self.next("What is your name?")
        self.fill_in(USER.title(), USER, PASSWORD, PASSWORD)
        self.press("Require strong passwords", "check box")
        self.next("This is an overview")
        self.find(f"Khione {EDITIONS[edition]}, named ")
        self.press("Install", "button")
        self.press("Install Now", "button")
        self.follow(job)

    def join(self, network, password):
        """Gets online over Wi-Fi, on the page that's there without a cable."""
        self.press(f"{network}   ", "list item")
        self.machine.screenshot("installer-wifi.png")
        self.machine.type(password)

    def unlock(self, layout, password):
        """Opens an encrypted disk, on the page before Calamares'."""
        self.press("English (UK)", "combo box")
        self.machine.type(layout)
        self.press("The disk's password", "text")
        self.machine.type(password)

    def keep(self, job):
        """A new one in place of the one that's there."""
        self.press("Reinstall and keep my files", "button")
        self.find("Your files stay")
        self.machine.screenshot("installer-keep.png")
        self.press("Next", "button")
        self.press("Install Now", "button")
        self.follow(job)

    def follow(self, job):
        """Waits for the last page."""
        until, said = time.monotonic() + LIMIT, ""
        while not (ended := next((each[1] for each in self.all() if re.search("All done|Installation Failed", each[1])), "")):
            if time.monotonic() > until:
                ended = f"it took over {minutes(LIMIT)}"
                break
            now = self.machine.text(f"grep -aoP '\"== \\K[^\"]+' {LOG} | tail -1") or "Arch Linux"
            if now != said:
                job.says(said := now)
            time.sleep(10)
        self.machine.save(f"cat {LOG}", "install.log")
        self.machine.screenshot("installer-last.png")
        if "All done" not in ended:
            why = ended.partition("The error message was: ")[2] or ended
            raise Failed(f"the install stopped: {why}. See {self.machine.folder}/install.log")

    def partition(self, device, filesystem, place):
        """Fills in one of the partitions there are."""
        for _ in range(10):  # the list may just be made anew, and then nothing's selected
            self.press(device, "table cell")
            if any(name == "Edit" and "ENABLED" in like for _, name, _, _, like in self.all()):
                break
        self.press("Edit", "button")
        self.press("Format", "radio button")
        self.press("ext4", "combo box")  # what it suggests
        self.machine.type(filesystem)
        _, _, x, y, _ = self.find("Mount Point:", "combo box")
        self.machine.click(x - 60, y)  # not on its arrow
        self.replace(place, "")
        self.press("OK", "button")


def whole_disk(pages):
    pages.press("Erase disk")


def by_hand(pages):
    """The partitions of PARTED, with Btrfs, and /home on its own."""
    pages.press("Manual partitioning")
    pages.next("New Partition Table")
    pages.partition("/dev/vda1", "fat32", "/boot")
    pages.partition("/dev/vda2", "btrfs", "/")
    pages.partition("/dev/vda3", "ext4", "/home")


def encrypted(password):
    def disk(pages):
        whole_disk(pages)
        pages.press("Encrypt system")
        pages.press("", "password text")  # Calamares gives it no name
        pages.fill_in(password, password)
    return disk

"""Every way the installer can put Khione on a disk, and putting a new one in its place afterwards.

A Node, because that's the quickest: the disk and how it starts are the same for all of them. Each way
is installed on a machine of its own, started, signed in to and looked at. Then somebody moves in, it's
reinstalled with their files kept, and looked at again.
"""
from typing import Callable, NamedTuple

from . import EDITIONS, PASSWORD, USER, Failed
from .checks import Check, Wrong, attempt, load, run, wrong_if
from .installs import iso, with_text
from .machine import INSTALL_MEMORY, Machine, room
from .pages import PARTED, Pages, by_hand, encrypted, whole_disk

load()  # all of them, because the order they're loaded in is the order they run in
from .checks import common, server  # noqa: E402

EDITION = "node"
STAGES = ("start", "desktop")
LOCK = "qwerty"  # the keys that say azerty on a French keyboard, which is the password then


class Way(NamedTuple):
    text: str
    disk: Callable = whole_disk
    first: str = "true"  # done before the installer looks at the disk
    bios: bool = False
    layout: str = ""
    lock: str = ""
    wifi: tuple = ()


# Takes the cable out, and puts a Wi-Fi in the house with the internet behind it.
HOUSE = """
set -e
pacman -Sy --needed --noconfirm hostapd
modprobe mac80211_hwsim radios=2
wired=$(ls /sys/class/net | grep -m1 '^e')
timeout 20 bash -c 'until [[ -e /sys/class/net/wlan1 ]]; do sleep 0.5; done'
nmcli device set "$wired" managed no
nmcli device set wlan0 managed no
ip netns add house
ip link set "$wired" netns house
iw phy "$(cat /sys/class/net/wlan0/phy80211/name)" set netns name house
cat >/run/hostapd.conf <<'END'
interface=wlan0
ssid=NAME
hw_mode=g
channel=1
wpa=2
wpa_key_mgmt=WPA-PSK
rsn_pairwise=CCMP
wpa_passphrase=PASSWORD
END
ip netns exec house bash -euc '
  ip link set lo up
  ip link set "$1" up
  ip addr add 10.0.2.15/24 dev "$1"
  ip route add default via 10.0.2.2
  hostapd -B /run/hostapd.conf
  ip addr add 10.9.0.1/24 dev wlan0
  sysctl -qw net.ipv4.ip_forward=1
  iptables -t nat -A POSTROUTING -o "$1" -j MASQUERADE
  dnsmasq --conf-file=/dev/null --interface=wlan0 --bind-interfaces --port=0 --dhcp-range=10.9.0.10,10.9.0.50 \\
    --dhcp-option=option:dns-server,10.0.2.3 --pid-file=/run/house.pid --dhcp-leasefile=/run/house.leases
' _ "$wired"
"""
WIFI = ("Upstairs", "pass word")  # as in somebody's house, where it has a space

WAYS = {
    "whole": Way("The whole disk, on a computer from before UEFI", bios=True),
    "encrypted": Way("A disk with a password, and a French keyboard", encrypted(LOCK), layout="French", lock=LOCK),
    "by-hand": Way("Partitions made by hand with Btrfs, over Wi-Fi", by_hand,
                   PARTED + HOUSE.replace("NAME", WIFI[0]).replace("PASSWORD", WIFI[1]), wifi=WIFI),
    "text": Way("The text installer", None),
}

MOVE_IN = f"""
set -e
cd /home/{USER}
mkdir -p Documents .config/kitty
echo 'a letter' >Documents/letter.txt
echo '# mine' >>.config/kitty/kitty.conf
chown -R {USER}: Documents .config/kitty
useradd -m -G video guest
echo 'guest:{PASSWORD}2' | chpasswd
echo 'a note' >/home/guest/note.txt
chown guest: /home/guest/note.txt
hostnamectl hostname My-Own-Name
mkdir -p /srv/films
echo 'a film' >/srv/films/film.txt
nmcli connection add type wifi ifname '*' con-name Home ssid Home wifi-sec.key-mgmt wpa-psk wifi-sec.psk 'pass word' autoconnect no
for folder in /etc/{{arr,immich,jellyfin}} /var/lib/{{arr,hass,immich,jellyfin}}; do
  [[ -d $folder ]] || continue
  echo mine >$folder/mine
  chown --reference=$folder $folder/mine
done
pacman -Sy --noconfirm cowsay
rm /var/cache/pacman/pkg/cowsay*  # downloads stay when they're on a subvolume of their own
"""
# What has to be there afterwards just as it was.
SAME = f"""
stat -c '%n is %U and %a' /home/* /home/{USER}/Documents/letter.txt /home/guest/note.txt
cat /home/{USER}/Documents/letter.txt /home/guest/note.txt /srv/films/film.txt /etc/hostname /etc/machine-id /etc/vconsole.conf /etc/locale.conf
readlink /etc/localtime
grep -E '^({USER}|guest|root):' /etc/passwd /etc/shadow
id -Gn guest
nmcli -s -g wifi-sec.psk connection show Home
sha256sum /etc/ssh/ssh_host_*_key.pub 2>/dev/null
stat -c '%n is %U:%G and %a' /etc/{{arr,immich,jellyfin}}/mine /var/lib/{{arr,hass,immich,jellyfin}}{{,/mine}} 2>/dev/null
true
"""


def new(machine, job, way, commit):
    """Khione on an empty disk, that way."""
    machine.bios, machine.lock = way.bios, ""
    machine.unplug()
    machine.folder.mkdir(parents=True, exist_ok=True)
    machine.empty()
    with room(INSTALL_MEMORY[machine.edition], job):
        job.stage_is(way.text)
        machine.start(iso(machine.edition, commit), INSTALL_MEMORY[machine.edition])
    if way.disk:
        pages = Pages(machine)
        pages.listen(way.first)
        if way.wifi:
            pages.join(*way.wifi)
        pages.install(job, machine.edition, way.disk, way.layout)
    else:
        with_text(machine, job, machine.edition)
    machine.stop()
    machine.lock = way.lock


def same(machine):
    """What has to be the same afterwards, one line each."""
    return machine.lines(SAME + (server.KEPT if machine.edition == "server" else ""), 120)


def again(machine, job, commit):
    """Somebody moves in, and then puts a new one in its place. Returns what has to be the same after it."""
    job.stage_is("Moving in")
    machine.start()
    machine.settle()
    if machine.edition == "server":
        server.in_use(machine)
    machine.ok(MOVE_IN, 300)
    before = same(machine)
    machine.stop()
    lock, machine.lock = machine.lock, ""  # the installer asks for it in its own way
    with room(INSTALL_MEMORY[machine.edition], job):
        job.stage_is("Reinstalling, with their files kept")
        machine.start(iso(machine.edition, commit), INSTALL_MEMORY[machine.edition], iso_first=True)
    pages = Pages(machine)
    pages.listen()
    if lock:
        pages.unlock("French", lock)
    pages.keep(job)
    machine.stop()
    machine.lock = lock
    return before


def look(machine, job, title, *more, new=True):
    """The edition's own checks, up to the first sign-in, and these."""
    results = run(machine.edition, job, keep=True, machine=machine, stages=STAGES, new=new)
    for check in more:
        ok, detail = attempt(check, machine)
        results.append({"text": check.text, "stage": "First sign-in", "ok": ok, "detail": detail})
    machine.stop()
    return [result | {"stage": f"{title}: {result['stage']}"} for result in results]


def knows(network, password):
    """That the Wi-Fi it was installed over goes on working, also with another Wi-Fi card."""
    def known(machine):
        file = f"/etc/NetworkManager/system-connections/{network}.nmconnection"
        said = machine.lines(f"grep -E '^(psk|interface-name)=' {file}; stat -c '%U %a' {file}")
        if said != [f"psk={password}", "root 600"]:
            raise Wrong(f"Its settings aren't right: {', '.join(said)}")
    return Check("It knows the Wi-Fi it was installed over", (), (), known)


def moved_in(before):
    """That everything of theirs is still there."""
    def moved(machine):
        after = same(machine)
        wrong_if([line for line in before if line not in after], "Gone or changed")
        wrong_if(machine.lines("ls -d /.khione-* 2>/dev/null"), "Left over")
        if "# mine" not in machine.text(f"cat /home/{USER}/.local/share/khione/before-reinstall-*/kitty/kitty.conf"):
            raise Wrong("Their old settings aren't kept")
        if "cowsay" not in machine.lines(f"cat /home/{USER}/.local/share/khione/before-reinstall-*/programs.txt"):
            raise Wrong("There's no list of the programs they had")
        if machine.text("stat -c '%U %a' /var/lib/khione/before-reinstall-*") != "root 700":
            raise Wrong("The old system's settings aren't kept, or everybody can read them")
        return f"{len(before)} things"
    return Check("Everybody's files, passwords and settings are still there", (), (), moved)


def try_all(names, job, commit):
    """Goes through these ways. One that doesn't work doesn't stop the others."""
    results = []
    for name in names:
        way, machine = WAYS[name], Machine(EDITION, "disks")
        try:
            new(machine, job, way, commit)
            results += look(machine, job, way.text, *([knows(*way.wifi)] if way.wifi else []))
            before = again(machine, job, commit)
            results += look(machine, job, f"{way.text}, reinstalled", moved_in(before), new=False)
        except (Failed, OSError) as problem:
            kept = str(problem).replace(f"{machine.folder}/", f"{machine.folder}/{name}/")
            job.says(kept)
            results.append({"text": "It got to the end", "stage": f"{way.text}: {job.stage}", "ok": False, "detail": kept})
        finally:
            machine.unplug()
            machine.disk.unlink(missing_ok=True)
            # The next one makes the same.
            (machine.folder / name).mkdir(parents=True, exist_ok=True)
            for made in [*machine.folder.glob("installer-*.png"), *machine.folder.glob("stuck.png"), *machine.folder.glob("install.log")]:
                made.replace(machine.folder / name / made.name)
    return results


def keep(edition, job, commit):
    """Reinstalls a copy of what's installed, which can be an older Khione."""
    machine = Machine(edition, "disks")
    machine.unplug()
    machine.fresh()
    try:
        before = again(machine, job, commit)
        more = [Check("Photos, films and Home Assistant are there for the same people", (), (), server.still_in_use),
                Check("The daily look at system files notices a stranger, and nothing much else", (), (), common.file_check)]
        return look(machine, job, f"{EDITIONS[edition]}, reinstalled", moved_in(before), *(more if edition == "server" else ()), new=False)
    finally:
        machine.unplug()
        machine.disk.unlink(missing_ok=True)

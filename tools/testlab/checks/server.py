"""The Server's own: everything answers, only the right people reach it, and its features work."""
import json
import time

from .. import PASSWORD, USER
from ..machine import quoted
from . import Wrong, check, wrong_if

BOTH_TIMES = ("start", "restart")
ONLY = ("server",)
CONTAINERS = {"home-assistant", "immich_server", "immich_machine_learning", "immich_postgres", "immich_redis"}
# Two pretend networks inside the machine: the internet, and a computer in the house.
# Both are only wires to a second set of network settings, so nothing leaves it.
SERVER, STRANGER, ATTACKER, BANNED, HOME = "203.0.113.1", "203.0.113.5", "203.0.113.6", "203.0.113.7", "10.0.2.200"
NETWORKS = f"""
ip netns list | grep -q outside && exit 0
set -e
for name in outside house; do
  ip netns add $name
  ip link add $name type veth peer name wire netns $name
  ip link set $name up
  ip -n $name link set lo up
  ip -n $name link set wire up
done
ip addr add {SERVER}/24 dev outside
ip addr add 2001:db8::1/64 dev outside nodad
for address in {STRANGER} {ATTACKER} {BANNED}; do ip -n outside addr add $address/24 dev wire; done
ip -n outside addr add 2001:db8::5/64 dev wire nodad
ip route add {HOME}/32 dev house
ip -n house addr add {HOME}/24 dev wire
"""
REACHES = """
import concurrent.futures, socket, sys
source, target, *ports = sys.argv[1:]
def reaches(port):
    try:
        socket.create_connection((target, int(port)), 3, (source, 0)).close()
        return True
    except OSError:
        return False
with concurrent.futures.ThreadPoolExecutor(5) as pool:
    print(*(port for port, open in zip(ports, pool.map(reaches, ports)) if open))
"""


def reaches(m, network, source, target, *ports):
    """Which of the server's ports a computer on one of the pretend networks gets through to."""
    m.ok(NETWORKS)
    m.write("/tmp/khione-reaches", REACHES)
    return m.text(f"ip netns exec {network} python3 -I /tmp/khione-reaches {source} {target} {' '.join(map(str, ports))}",
                  120).split()


def until(seconds, true, what):
    """Asks again until it's true."""
    end = time.monotonic() + seconds
    while not true():
        if time.monotonic() > end:
            raise Wrong(what)
        time.sleep(2)


def web(m, address, *options, body=None, method=None, timeout=60):
    """What a web address answers, read as JSON when it is."""
    if body is not None:
        m.write("/tmp/khione-body", json.dumps(body))
        options += ("-H 'Content-Type: application/json'", "--data-binary @/tmp/khione-body")
    if method:
        options += (f"-X {method}",)
    code, answer = m.run(f"curl -ksS --fail-with-body -m {timeout} {' '.join(options)} {quoted(address)}", timeout + 10)
    if code:
        raise Wrong(f"{address.split('?')[0]} said: {answer[-300:]}")
    try:
        return json.loads(answer)
    except ValueError:
        return answer


def set_up(m, tool, *answers, timeout=300):
    """Runs a setup tool the way its window does, with the answers ready. Returns what it showed."""
    m.write("/tmp/khione-answers", "".join(json.dumps({"answer": answer}) + "\n" for answer in answers))
    code, output = m.run(f"PKEXEC_UID=1000 {tool} --window </tmp/khione-answers 2>/tmp/khione-tool.log", timeout)
    shown = [json.loads(line) for line in output.splitlines() if line.startswith('{"khione"')]
    if code:
        why = [message["text"] for message in shown if message["khione"] in ("fail", "say")][-1:]
        raise Wrong(f"It stopped: {why[0] if why else m.text('tail -c 300 /tmp/khione-tool.log')}")
    return shown


def shown(messages, kind):
    return [message for message in messages if message["khione"] == kind]


# ---- it runs ----

@check("Home Assistant and Immich are running", *BOTH_TIMES, only=ONLY)
def containers(m):
    def problems():
        found = dict(line.split("|") for line in m.lines("docker ps --format '{{.Names}}|{{.Status}}'"))
        return [f"{name} ({found.get(name, 'missing')})" for name in sorted(CONTAINERS)
                if not found.get(name, "").startswith("Up") or "starting" in found[name] or "unhealthy" in found[name]]
    try:
        until(900, lambda: not problems(), "")  # the first time, it downloads them
    except Wrong:
        wrong_if(problems(), "Not running")


@check("The start page opens, and shows every service as running", *BOTH_TIMES, only=ONLY)
def start_page(m):
    if "Khione" not in str(web(m, "http://localhost/")):
        raise Wrong("Something else is on port 80")
    apps = {"seerr", "sonarr", "radarr", "lidarr", "prowlarr", "bazarr", "qbittorrent"}  # not set up yet

    def down():
        m.ok("systemctl start khione-home-status.service")
        services = web(m, "http://localhost/status/status.json")["services"]
        return sorted(name for name, state in services.items() if state != "up" and name not in apps)
    try:
        until(120, lambda: not down(), "")
    except Wrong:
        wrong_if(down(), "It says these are down")


def jellyfin_is_up(m):
    until(120, lambda: m.text("curl -s -m 10 http://localhost:8096/health") == "Healthy", "Jellyfin isn't healthy")


@check("Jellyfin, Immich, Home Assistant and Cockpit answer", *BOTH_TIMES, only=ONLY)
def answers(m):
    jellyfin_is_up(m)
    until(120, lambda: "pong" in m.text("curl -s -m 10 http://localhost:2283/api/server/ping"), "Immich doesn't answer")
    until(180, lambda: "Home Assistant" in m.text("curl -sL -m 10 http://localhost:8123/"), "Home Assistant doesn't answer")
    if web(m, "https://localhost:9090/ping").get("service") != "cockpit":
        raise Wrong("Cockpit doesn't answer")


@check("Everything it does by the clock works when its time comes", "features", only=ONLY)
def timers(m):
    jobs = [name.replace(".timer", ".service") for name in m.settings["SERVICES_ENABLE"] if name.endswith(".timer")]
    m.run(f"systemctl start {' '.join(jobs)}", 900)
    problems = []
    for job in jobs:
        if m.text(f"systemctl show {job} -p Result --value") not in ("success", "exec-condition"):
            problems.append(f"{job}: {(m.lines(f'journalctl -u {job} -b -n 1 -o cat --no-pager') or ['?'])[-1][:150]}")
    if problems:
        raise Wrong(" | ".join(problems))
    return f"{len(jobs)} jobs"


# ---- who gets in ----

@check("From the internet, only SSH and the VPN can be reached", *BOTH_TIMES, only=ONLY)
def internet(m):
    listening = [line.split()[3].rsplit(":", 1) for line in m.lines("ss -Hltn")]
    ports = {port for address, port in listening if not address.startswith(("127.", "[::1]", "[::ffff:127."))}
    ports |= {rule.split("/")[0] for rule in m.settings["FIREWALL_RULES_LAN"]} | set(m.settings["DOCKER_LAN_PORTS"])
    for source, target in ((STRANGER, SERVER), ("2001:db8::5", "2001:db8::1")):
        found = reaches(m, "outside", source, target, *sorted(ports, key=int))
        wrong_if(sorted(set(found) - {"22"}), f"Open over {'IPv6' if ':' in source else 'IPv4'}")
        if "22" not in found:
            raise Wrong("SSH can't be reached")
    return f"{len(ports)} ports tried"


@check("The containers' ports are closed to strangers before Docker opens them", *BOTH_TIMES, only=ONLY)
def closed_first(m):
    closed = int(m.text("systemctl show khione-docker-user-lockdown -p ExecMainExitTimestampMonotonic --value"))
    opened = int(m.text("systemctl show docker -p ActiveEnterTimestampMonotonic --value"))
    if not closed or m.run("iptables -S DOCKER-USER | grep KHIONE-DOCKER-LAN")[0]:
        raise Wrong("They aren't closed")
    if closed > opened:
        raise Wrong(f"Docker was up {(closed - opened) / 1e6:.1f} seconds earlier")


@check("From the house, every service can be reached", *BOTH_TIMES, only=ONLY)
def house(m):
    wanted = {rule.split("/")[0] for rule in m.settings["FIREWALL_RULES_LAN"] if rule.endswith("/tcp")} | {"22"}
    wrong_if(sorted(wanted - set(reaches(m, "house", HOME, "10.0.2.15", *sorted(wanted)))), "Can't be reached")
    return f"{len(wanted)} ports"


@check("The dashboard counts what the firewall turns away", "features", only=ONLY)
def refused(m):
    """Far more than it writes in its log."""
    def count():
        m.ok("/usr/local/bin/khione-netnoise")
        return json.loads(m.text("cat /var/lib/hass/snapshots/netnoise.json"))["refused"]["day"]

    m.ok(NETWORKS)
    before = count()
    m.ok(f"""ip netns exec outside python3 -I -c '
import socket
sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sender.bind(("{STRANGER}", 0))
for n in range(200): sender.sendto(b"hello", ("{SERVER}", 9999))'""")
    counted = count() - before
    if not 200 <= counted < 400:
        raise Wrong(f"200 were sent, and it counted {counted}")
    m.ok("ufw reload")  # its counters start again
    if count() < before + counted:
        raise Wrong("It forgot them when the firewall was reloaded")
    return "200 sent, all counted, and remembered"


@check("SSH takes the right password, and never root's", "features", only=ONLY)
def ssh(m):
    m.ok(NETWORKS)
    m.ok(f"install -m755 /dev/stdin /tmp/khione-password <<<$'#!/bin/sh\\necho {PASSWORD}'")
    sign_in = ("ip netns exec outside env SSH_ASKPASS=/tmp/khione-password SSH_ASKPASS_REQUIRE=force ssh "
               "-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o NumberOfPasswordPrompts=1 -o LogLevel=ERROR")
    code, answer = m.run(f"{sign_in} {USER}@{SERVER} whoami </dev/null")
    if code or USER not in answer:
        raise Wrong(f"{USER} can't sign in: {answer[-200:]}")
    settings = m.lines("/usr/bin/sshd -T | tr A-Z a-z | grep -E '^(permitrootlogin|maxauthtries|x11forwarding|permitemptypasswords) '")
    wanted = {"permitrootlogin no", "maxauthtries 3", "x11forwarding no", "permitemptypasswords no"}
    wrong_if(sorted(wanted - set(settings)), "Not set")


@check("Guessing passwords gets an address blocked, over SSH and in Cockpit", "features", only=ONLY)
def guessing(m):
    m.ok(NETWORKS)
    wrong_if(sorted(set(m.settings["FAIL2BAN_JAILS"]) - set(
        m.text("fail2ban-client status | sed -n 's/.*Jail list:\\s*//p' | tr -d ,").split())), "Not watched")
    m.ok("install -m755 /dev/stdin /tmp/khione-guess <<<$'#!/bin/sh\\necho guess'")
    for _ in range(2):  # once it's blocked, the connection just goes quiet
        m.run(f"SSH_ASKPASS=/tmp/khione-guess SSH_ASKPASS_REQUIRE=force timeout 25 ip netns exec outside ssh -b {ATTACKER} "
              "-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o NumberOfPasswordPrompts=3 "
              f"nobody-here@{SERVER} true </dev/null")
    until(30, lambda: "22" not in reaches(m, "outside", ATTACKER, SERVER, 22), "SSH still lets the guesser try")
    if "22" not in reaches(m, "outside", STRANGER, SERVER, 22):
        raise Wrong("SSH blocked somebody else as well")
    for _ in range(5):
        m.run("ip netns exec house curl -ks -m 20 -o /dev/null -u nobody-here:guess https://10.0.2.15:9090/cockpit/login")
    until(30, lambda: "9090" not in reaches(m, "house", HOME, "10.0.2.15", 9090), "Cockpit still lets the guesser try")
    m.run("fail2ban-client unban --all; cscli decisions delete --all")
    until(30, lambda: "9090" in reaches(m, "house", HOME, "10.0.2.15", 9090), "Unblocking doesn't work")


@check("CrowdSec blocks known attackers", "features", only=ONLY)
def crowdsec(m):
    if "22" not in reaches(m, "outside", BANNED, SERVER, 22):
        raise Wrong("The address was blocked before")
    m.ok(f"cscli decisions add --ip {BANNED} --duration 10m --reason test")
    until(40, lambda: "22" not in reaches(m, "outside", BANNED, SERVER, 22), "An address it knows about still gets in")
    m.run(f"cscli decisions delete --ip {BANNED}")
    # The list itself only comes 2 hours after the first start.
    status = m.text("cscli capi status")
    for wanted in ("You can successfully interact", "Sharing signals is disabled", "Pulling community blocklist is enabled"):
        if wanted not in status:
            raise Wrong(f"CrowdSec doesn't say: {wanted}")


# ---- features ----

@check("Add VPN Device lets a phone in, and only to the server", "features", only=ONLY)
def vpn(m):
    m.ok(NETWORKS)
    messages = set_up(m, "khione-vpn-add-device", [SERVER], ["phone"])
    device = shown(messages, "device")[0]
    if not device["picture"]:
        raise Wrong("There's no code to scan")
    m.write("/tmp/khione-phone.conf", device["config"])
    m.ok("""
      set -e
      ip -n outside link add phone type wireguard
      ip netns exec outside wg setconf phone <(wg-quick strip /tmp/khione-phone.conf)
      ip -n outside addr add $(sed -n 's/^Address = //p' /tmp/khione-phone.conf) dev phone
      ip -n outside link set phone up
      ip -n outside route add 10.73.0.1/32 dev phone""")
    address = m.text("sed -n 's/^Address = //p' /tmp/khione-phone.conf").split("/")[0]
    wanted = {"22", "80", "8096", "8123", "2283", "9090", "445"}
    wrong_if(sorted(wanted - set(reaches(m, "outside", address, "10.73.0.1", *sorted(wanted)))), "The phone can't reach")


@check("A shared folder can be used from another computer", "features", only=ONLY)
def samba(m):
    m.ok(f"""
      set -e
      install -d -o {USER} /srv/khione-test
      printf '{PASSWORD}\\n{PASSWORD}\\n' | smbpasswd -sa {USER}
      net conf delshare Test 2>/dev/null || true
      net conf addshare Test /srv/khione-test writeable=y guest_ok=n
      echo hello >/tmp/khione-hello""")
    client = "ip netns exec house smbclient //10.0.2.15/Test"
    code, said = m.run(f"{client} -U {USER}%{PASSWORD} -c 'put /tmp/khione-hello hello.txt; get hello.txt /tmp/khione-back' && "
                       "cmp /tmp/khione-hello /tmp/khione-back")
    if code:
        raise Wrong(said[-300:])
    if not m.run(f"{client} -N -c ls")[0]:
        raise Wrong("It opens without a password")


@check("A drive missing from an array shows on the dashboard", "features", only=ONLY)
def array(m):
    """Four files stand in for the drives."""
    device = m.text("""
      set -e
      for n in 1 2 3 4; do truncate -s 100M /var/tmp/khione-drive$n; losetup /dev/loop4$n /var/tmp/khione-drive$n; done
      mdadm --create /dev/md/khione --run --quiet --assume-clean --level=10 --raid-devices=4 /dev/loop4[1-4] >&2
      mkfs.ext4 -q /dev/md/khione
      mkdir -p /mnt/khione-array
      mount /dev/md/khione /mnt/khione-array
      basename "$(realpath /dev/md/khione)\"""")

    def says():
        m.ok("/usr/local/bin/khione-disks")
        disks = json.loads(m.text("cat /var/lib/hass/snapshots/disks.json"))["disks"]
        return next(disk for disk in disks if disk["path"] == "/mnt/khione-array").get("array")

    def expect(what, **expected):
        found = says()
        if found != {"drives": 4, "rebuilt": None, **expected}:
            raise Wrong(f"{what}: {found}")

    try:
        expect("With all four", missing=0)
        m.ok("mdadm --quiet /dev/md/khione --fail /dev/loop42 --remove /dev/loop42")
        expect("With one pulled out", missing=1)
        # Slowly at first, to see it on its way.
        m.ok(f"cd /sys/block/{device}/md && echo 1000 >sync_speed_min && echo 1000 >sync_speed_max && "
             "mdadm --quiet /dev/md/khione --add /dev/loop42")
        until(30, lambda: (says()["rebuilt"] or 0) > 0, "The rebuild doesn't show.")
        m.ok(f"echo 500000 >/sys/block/{device}/md/sync_speed_max")
        until(60, lambda: says()["missing"] == 0, "It stays a drive short after the rebuild.")
        expect("Rebuilt", missing=0)
    finally:
        m.run("""umount /mnt/khione-array; rmdir /mnt/khione-array; mdadm --quiet --stop /dev/md/khione
                 losetup -d /dev/loop4[1-4]; rm -f /var/tmp/khione-drive[1-4]; systemctl reset-failed mdmonitor.service""")
    return "gone, rebuilding and whole again"


@check("The dashboard's AUR button updates, and leaves nothing behind", "features", only=ONLY)
def aur_button(m):
    """pacman is told that two of the AUR's packages are old, and that a third is, but came from Arch."""
    watched, _, dropped = packages = ("crowdsec-firewall-bouncer-nftables", "yay", "crowdsec")
    result, page = "/var/lib/hass/snapshots/khione_actions.json", "/var/lib/hass/snapshots/patching.json"
    old = "0.0.1-1"

    def versions():
        return dict(line.split() for line in m.lines(f"pacman -Q {' '.join(packages)}"))

    def rewrite(package, version, checked):
        m.ok(f"""cd /var/lib/pacman/local && mv {package}-{versions()[package]} {package}-{version}
                 sed -i -e '/^%VERSION%$/{{n;s/.*/{version}/}}' -e '/^%VALIDATION%$/{{n;s/.*/{checked}/}}' {package}-{version}/desc""")

    m.ok("systemctl start khione-auto-update.service", 1500)
    m.run("pacman -Rns --noconfirm go")  # still here if it was needed to install
    had, was = set(m.lines("pacman -Qq")), versions()
    wrong_if(had & {"go"}, "Something uses it, so this shows nothing")
    try:
        for package in packages:
            rewrite(package, old, "pgp" if package == dropped else "none")
        m.ok("khione-aur-check && khione-patching")
        if watched not in json.loads(m.text(f"cat {page}"))["aur_update_packages"]:
            raise Wrong(f"The page doesn't say there's an update: {m.text(f'cat {page}')}")
        m.ok(f"rm -f {result}; touch /var/lib/hass/triggers/update-aur.trigger")
        until(1500, lambda: m.run(f"test -e {result}")[0] == 0, "It never finished.")
        got = json.loads(m.text(f"cat {result}"))
        said, now = got["output_tail"], versions()
        if not got["success"] or f"Left alone: {dropped}." not in said or [name for name in packages if now[name] == old] != [dropped]:
            raise Wrong(f"{now}: {said}")
        wrong_if(set(m.lines("pacman -Qq")) ^ had, "Not as it was")
        if watched in json.loads(m.text(f"cat {page}"))["aur_update_packages"]:
            raise Wrong(f"The page still says there's an update: {m.text(f'cat {page}')}")
    finally:
        for package, version in versions().items():
            if version == old:
                rewrite(package, was[package], "none")
    return "one that needs a build tool, one that doesn't, and one that's no longer Arch's"


JELLYFIN = "http://localhost:8096"


def signed_in_to_jellyfin(m):
    """What curl needs to be somebody there."""
    identity = 'MediaBrowser Client="Khione", Device="test", DeviceId="test", Version="1.0"'
    token = web(m, f"{JELLYFIN}/Users/AuthenticateByName", f"-H {quoted('Authorization: ' + identity)}",
                body={"Username": USER, "Pw": PASSWORD})["AccessToken"]
    return f"-H {quoted(f'Authorization: {identity}, Token={chr(34)}{token}{chr(34)}')}"


@check("Jellyfin has Khione's look, and plays a film it has to convert", "features", only=ONLY)
def jellyfin(m):
    base = JELLYFIN
    if "khione-theme" not in str(web(m, f"{base}/Branding/Css")):
        raise Wrong("It has its own look")
    # Without a font cache, as after a fonts update, drawing the library's picture used to crash it.
    m.run("systemctl stop jellyfin; rm -rf /var/cache/fontconfig/* /var/lib/jellyfin/.cache/fontconfig; systemctl start jellyfin")
    jellyfin_is_up(m)
    m.ok("""
      set -e
      install -d "/srv/films/Test Film (2020)"
      /usr/lib/jellyfin-ffmpeg/ffmpeg -loglevel error -y -f lavfi -i testsrc=duration=20:size=640x360:rate=24 \\
        -f lavfi -i sine=duration=20 -c:v mpeg4 -c:a aac "/srv/films/Test Film (2020)/Test Film (2020).mkv" """, 120)
    web(m, f"{base}/Startup/Configuration", body={"UICulture": "en-GB", "MetadataCountryCode": "GB",
                                                  "PreferredMetadataLanguage": "en"})
    web(m, f"{base}/Startup/User")
    web(m, f"{base}/Startup/User", body={"Name": USER, "Password": PASSWORD})
    web(m, f"{base}/Startup/Complete", method="POST")
    signed_in = signed_in_to_jellyfin(m)
    web(m, f"{base}/Library/VirtualFolders?name=Films&collectionType=movies&refreshLibrary=false&paths=%2Fsrv%2Ffilms",
        signed_in, body={"LibraryOptions": {}})
    films = []

    def scanned():
        web(m, f"{base}/Library/Refresh", signed_in, method="POST")
        time.sleep(8)
        films[:] = web(m, f"{base}/Items?Recursive=true&IncludeItemTypes=Movie", signed_in)["Items"]
        return films
    until(120, scanned, "It didn't find the film")
    jellyfin_is_up(m)
    film = films[0]["Id"]
    size = m.text(f"curl -sS -m 90 {signed_in} '{base}/Videos/{film}/stream.mp4?static=false&videoCodec=h264&audioCodec=aac"
                  "&videoBitRate=1000000&mediaSourceId=" + film + "' | wc -c", 100)
    if int(size) < 20000:
        raise Wrong(f"Converting it gave {size} bytes")


@check("Set Up Jellyfin Plugins installs them all", "features", only=ONLY)
def jellyfin_plugins(m):
    jellyfin_is_up(m)
    # Then: no anime libraries, and no Trakt account.
    messages = set_up(m, "khione-jellyfin-plugins", [USER, PASSWORD], [], False, timeout=900)
    installed = m.text("ls /var/lib/jellyfin/plugins")
    wrong_if([name for name in ("Trakt", "TheTVDB", "AniList", "Ani-Sync", "Intro Skipper") if name not in installed],
             "Missing")
    problems = [message["text"] for message in shown(messages, "say") if "isn't running" in message["text"]]
    if problems:
        raise Wrong(" ".join(problems))


@check("Immich takes a photo and makes its previews", "features", only=ONLY)
def immich(m):
    base = "http://localhost:2283/api"
    person = {"email": "tester@example.com", "password": PASSWORD}
    web(m, f"{base}/auth/admin-sign-up", body=person | {"name": USER})
    signed_in = f"-H 'Authorization: Bearer {web(m, f'{base}/auth/login', body=person)['accessToken']}'"
    m.ok("/usr/lib/jellyfin-ffmpeg/ffmpeg -loglevel error -y -f lavfi -i testsrc2=size=1600x1200 -frames:v 1 /tmp/khione-photo.jpg")
    photo = web(m, f"{base}/assets", signed_in, "-F assetData=@/tmp/khione-photo.jpg", "-F deviceAssetId=1",
                "-F deviceId=test", "-F fileCreatedAt=2026-01-01T00:00:00.000Z", "-F fileModifiedAt=2026-01-01T00:00:00.000Z")["id"]
    until(120, lambda: int(m.text(f"curl -s -m 20 {signed_in} '{base}/assets/{photo}/thumbnail?size=preview' | wc -c")) > 5000,
          "The preview never came")
    if not m.lines("find /var/lib/immich/library/upload -type f"):
        raise Wrong("The photo isn't in Immich's folder")


HASS = "http://localhost:8123"


def hass_token(m):
    """Signs in to Home Assistant, and makes the first account if there's none."""
    client, person = f"{HASS}/", {"username": USER, "password": PASSWORD}
    known = any(step["step"] == "user" and step["done"] for step in web(m, f"{HASS}/api/onboarding"))
    if known:
        flow = web(m, f"{HASS}/auth/login_flow", body={"client_id": client, "handler": ["homeassistant", None], "redirect_uri": client})
        code = web(m, f"{HASS}/auth/login_flow/{flow['flow_id']}", body=person | {"client_id": client})["result"]
    else:
        code = web(m, f"{HASS}/api/onboarding/users", body=person | {"client_id": client, "name": USER, "language": "en"})["auth_code"]
    token = web(m, f"{HASS}/auth/token", f"--data-urlencode client_id={client}", "-d grant_type=authorization_code",
                f"-d code={code}")["access_token"]
    if not known:
        web(m, f"{HASS}/api/onboarding/core_config", f"-H 'Authorization: Bearer {token}'", body={})
    return token


@check("Home Assistant gets its dashboard, and Khione's readings", "features", only=ONLY)
def home_assistant(m):
    base = HASS
    token = hass_token(m)
    signed_in = f"-H 'Authorization: Bearer {token}'"
    said = " ".join(message["text"] for message in shown(set_up(m, "khione-setup-ha-integrations", [token]), "say"))
    if "refused" in said:
        raise Wrong(said)
    empty = []

    def readings():
        states = {state["entity_id"]: state["state"] for state in web(m, f"{base}/api/states", signed_in)}
        # These have nothing to say until the first nightly update, the first press of a button,
        # and the first backup.
        khione = {name: state for name, state in states.items() if name.startswith("sensor.khione_")
                  and name not in ("sensor.khione_container_updates", "sensor.khione_actions", "sensor.khione_backup")}
        empty[:] = [name for name, state in khione.items() if state in ("unavailable", "unknown")] if khione else ["all"]
        return not empty
    try:
        until(150, readings, "")
    except Wrong:
        raise Wrong(f"Nothing in: {', '.join(empty)}") from None
    pages = m.lines("sed -n 's/^ *module_url: //p' /var/lib/hass/configuration.yaml")
    wrong_if([page for page in pages if m.run(f"curl -fsS -m 20 -o /dev/null {base}{page}")[0]] or
             ([] if pages else ["any"]), "Dashboard pages missing")
    return f"{len(pages)} pages"


@check("Cockpit and Immich have Khione's look", "features", only=ONLY)
def look(m):
    if "#cba6f7" not in str(web(m, "https://localhost:9090/cockpit/static/branding.css")):
        raise Wrong("Cockpit's own pages don't")
    pages = m.text("cockpit-bridge --packages")
    wrong_if([name for name in ("systemd", "networkmanager", "file-sharing") if f"/usr/local/share/cockpit/{name}" not in pages],
             "Cockpit uses the original")
    until(120, lambda: "khione-theme" in m.text("curl -s -m 10 http://localhost:2283/custom.css"), "Immich doesn't")


@check("The download apps' setup is complete", "features", only=ONLY)
def downloads(m):
    # Starting them takes a ProtonVPN account.
    code, said = m.run("cd /etc/arr && docker compose --env-file <(cat .env 2>/dev/null) config -q")
    if code and "required variable" not in said and "is not set" not in said:
        raise Wrong(said[-300:])
    about = json.loads(m.ok("khione-arr-setup --about"))
    return f"{len(about['steps'])} steps to do"


# What a backup has to bring back, one line each.
KEPT = f"""
wg show wg0 public-key
pdbedit -L | cut -d: -f1
net conf listshares
sqlite3 /var/lib/jellyfin/data/jellyfin.db 'pragma integrity_check; select count(*) from Users'
grep -c '"username": "{USER}"' /var/lib/hass/.storage/auth_provider.homeassistant
sqlite3 /var/lib/hass/home-assistant_v2.db 'select min(run_id) from recorder_runs'
sha256sum /etc/arr/.env /etc/jellyfin/system.xml
find /var/lib/immich/library/upload /srv/khione-backup-test -type f | sort
"""


def in_use(m):
    """A Server with somebody's photos, films, home and shared files, for a reinstall that keeps them."""
    for part in containers, answers, jellyfin, immich, home_assistant:
        part(m)
    m.ok(f"""
      install -d -o {USER} /srv/khione-backup-test
      echo mine >/srv/khione-backup-test/file
      printf '{PASSWORD}\\n{PASSWORD}\\n' | smbpasswd -sa {USER}
      net conf addshare Mine /srv/khione-backup-test writeable=y guest_ok=n""")


def still_in_use(m):
    """The same people can sign in to everything, and find what they had."""
    containers(m)
    answers(m)
    person = {"email": "tester@example.com", "password": PASSWORD}
    token = web(m, "http://localhost:2283/api/auth/login", body=person)["accessToken"]
    if web(m, "http://localhost:2283/api/assets/statistics", f"-H 'Authorization: Bearer {token}'")["images"] != 1:
        raise Wrong("The photo isn't in Immich")
    signed_in = signed_in_to_jellyfin(m)
    if len(web(m, f"{JELLYFIN}/Items?Recursive=true&IncludeItemTypes=Movie", signed_in)["Items"]) != 1:
        raise Wrong("The film isn't in Jellyfin")
    hass_token(m)


# As if it was installed again, or worse.
BROKEN = """
set -e
systemctl stop home-assistant jellyfin smb nmb wg-quick@wg0
rm -rf /var/lib/hass/{.storage,home-assistant_v2.db*}
find /var/lib/jellyfin /etc/jellyfin -mindepth 1 -delete  # half of it, and Jellyfin crashes
rm -rf /var/lib/samba/{private,registry.tdb} /var/lib/immich/library/upload/khione-test /srv/khione-backup-test/file
sed -i "s|^PrivateKey.*|PrivateKey = $(wg genkey)|" /etc/wireguard/wg0.conf
sed -i 's/^SONARR_API_KEY=.*/SONARR_API_KEY=another/' /etc/arr/.env
# Samba can't start like this, which is what a broken Server looks like.
systemctl start home-assistant jellyfin smb nmb wg-quick@wg0 || true
"""


@check("The nightly backup sends everything, and Restore From Backup puts it back", "features", only=ONLY)
def backup(m):
    # This machine plays rsync.net's part too.
    m.ok(f"""
      set -e
      install -d -m700 -o {USER} -g {USER} /home/{USER}/.ssh
      install -d -m700 /etc/khione-backup
      [ -f /etc/khione-backup/id_ed25519 ] || ssh-keygen -qt ed25519 -N '' -C khione-backup -f /etc/khione-backup/id_ed25519
      install -m600 -o {USER} -g {USER} /etc/khione-backup/id_ed25519.pub /home/{USER}/.ssh/authorized_keys
      mkdir -p /srv/khione-backup-test /var/lib/immich/library/upload
      echo 'a photo' >/var/lib/immich/library/upload/khione-test
      echo mine >/srv/khione-backup-test/file
      printf '{PASSWORD}\\n{PASSWORD}\\n' | smbpasswd -sa {USER}
      net conf delshare Backup 2>/dev/null || true
      net conf addshare Backup /srv/khione-backup-test writeable=y guest_ok=n""")
    set_up(m, "khione-setup-backup", True, [USER, "localhost"], True, [hass_token(m)])
    code, _ = m.run("systemctl start khione-backup.service", 900)
    last = json.loads(m.text("cat /var/lib/hass/snapshots/backup.json"))
    if code or not last["success"]:
        raise Wrong(f"The backup failed: {last.get('output_tail', '')[-300:]}")
    before = m.text(KEPT)
    m.ok(BROKEN, 300)
    if m.text(KEPT) == before:
        raise Wrong("Breaking it for the test didn't work")

    # Photos, five services, and that share's files. Other shares come after it.
    messages = set_up(m, "khione-restore", 0, 0, list(range(7)), True, timeout=1500)
    asked = next(message for message in messages if message.get("kind") == "many")["options"]
    if len(asked) < 7 or asked[6][0] != "Files in /srv/khione-backup-test":
        raise Wrong(f"It offers something else: {[name for name, _ in asked]}")
    said = "\n".join(message.get("text") or message.get("title") or "" for message in messages)
    if "Everything is back" not in said or "while it was running" in said:
        raise Wrong(said[-500:])
    jellyfin_is_up(m)
    until(300, lambda: not m.run(f"curl -fsS -m 10 -o /dev/null {HASS}/api/onboarding")[0], "Home Assistant didn't start again")
    after = m.text(KEPT)
    wrong_if([line for line in before.splitlines() if line not in after.splitlines()], "Didn't come back")
    hass_token(m)  # with the account from before

    set_up(m, "khione-restore", 1)
    code, said = m.as_user("cat /run/khione-backup/snapshots/latest/etc/fstab && ! ls /run/khione-backup/snapshots/latest/var/lib/hass")
    if code:
        raise Wrong(f"Looking through the backups doesn't work, or shows too much: {said[-300:]}")
    m.ok(f"""
      systemctl stop khione-backup-open
      ! mountpoint -q /run/khione-backup || exit 1
      rm -rf /home/{USER}/khione-backup /home/{USER}/.ssh /var/lib/immich/library/upload/khione-test /etc/khione-backup/{{repo.env,ha-token}}
      rm -rf /var/lib/*.before-restore-* /etc/*.before-restore-* /etc/arr/.env.before-restore-* /etc/arr/*.before-restore-*""")
    return f"{last['files_new']} files"

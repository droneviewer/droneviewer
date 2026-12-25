"""droneviewer Wi-Fi AP/client state machine + LED + BLE name.

Simple rules (Iztoo, 2026-12-17, replacing the idle/force machine):
  - boot: scan known SSIDs; if one is seen with sufficient signal,
    join it as client; otherwise start the open AP "droneviewer"
    (192.168.4.1/24, DHCP + captive DNS);
  - short press on the PWR button: next Wi-Fi mode in the cycle
    client -> AP -> AP+client -> client, even with AP clients
    connected or a stream active; an unknown/transition state
    targets AP, the safe reachable mode;
  - admin Wi-Fi choice: client, AP, or AP+client simultaneous
    (spectators stay on the open AP while the board is also a
    client of a known box, same radio channel). The admin radio
    checked by default is always the current mode; AP+client is
    never imposed at boot and boot is unchanged (known box seen
    -> client, otherwise AP);
  - no automatic switch, no temporary forcing;
  - safety net only: client Wi-Fi lost for > 30 s -> back to AP;
    failed client switch (no known SSID, association/DHCP failure)
    -> back to AP, clearly logged.
LED (Iztoo, 2026-12-18 and 2026-12-24): on solid = client
connected, blinking = AP active (or transition), three short
flashes then one long flash in a loop = AP+client.

Services by mode, applied at each switch (apply_mode_services):
  both modes : portal, video engine, admin, analytics, recorder
               (all cheap at idle; admin always up, Iztoo 2026-12-17)
  AP         : hostapd + dnsmasq (manager processes), Bluetooth
               announcement at entry, DLNA up when calm
  client     : wpa_supplicant + dhcpcd (manager processes),
               Bluetooth announcement at entry, DLNA up when calm
  during a stream (either mode): DLNA and Bluetooth stopped
               (airtime/CPU) unless force-started from the admin
               Services buttons (manual-services.json).
Toggle requests arrive as /run/droneviewer/toggle.json
{"cause": "button"|"admin",
 "target": "ap"|"client"|"ap_client", "at": epoch,
"id": unique}, written by button.py/admin. The target is decided at
press time (next mode in the cycle, transition/unknown -> AP), the
request is kept until the manager acknowledges it after acting, and
a pending AP target aborts a client attempt (scan/association/DHCP).
Field lesson 2026-12-22: a targetless toggle pressed during a failing
client attempt was lost or inverted, and a single 1 s boot scan that
saw no BSS at all sent the board to AP next to a -24 dBm Livebox.

Internet Gateway (IG, Iztoo 2026-12-17): at most one known SSID is
flagged "ig": true (phone hotspot, 2.4 GHz mandatory). Boot/client
scans only consider non-IG (box) SSIDs. In AP mode the manager
checks for the IG SSID every ~30 s and, as soon as it appears,
attaches it as a simultaneous client uplink (virtual iface
wlan0, AP on virtual wlan0ap, AP+STA on the IG channel: iw advertises
#{managed}<=1, #{AP}<=1, #channels<=1 on this board). The AP moves
to the hotspot channel (accepted micro-cut for spectators, even
mid-stream). Internet is for the board only: ip_forward stays 0,
no NAT, spectators are never forwarded to the uplink. IG loss:
AP stays on the same channel, uplink torn down after 30 s
hysteresis. IG remains an opportunistic supplement in plain AP
mode only; AP+client uses the same AP+STA machinery with a known
box as uplink, spectators never forwarded in either case.
"""
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time

import dvconfig

CONF = dvconfig.CONF  # URL/parametres : config/droneviewer.conf
IFACE = CONF["DV_WIFI_IFACE"]
AP_IFACE = CONF["DV_AP_IFACE"]  # virtual AP iface, created before hostapd
UPLINK = IFACE        # managed iface: box client and IG uplink
# AP+STA order matters on brcmfmac (tested 2026-12-17): AP on the
# virtual iface created first, STA on wlan0; the reverse kills
# hostapd. This hostapd build also rejects ap_isolation.
RUN = CONF["DV_RUN_DIR"]
STATE = os.path.join(RUN, "state.json")
URLS_ENV = os.path.join(RUN, "urls.env")  # source unique des URL
TOGGLE = os.path.join(RUN, "toggle.json")
CONFIG = CONF["DV_ETC_DIR"] + "/config.json"
KNOWN = CONF["DV_KNOWN_NETWORKS_FILE"]

procs = {}          # name -> Popen
mode = "transition"
mode_since = time.time()
client_lost_since = None
admin_stopped_for_stream = None  # calm services reconciled at 1st loop
led_path = None
last_ble = None
current_ssid = None
_ble_thread = None
ap_channel = None       # current hostapd channel
ig_attached = False
ig_ip = None
ig_lost_since = None
last_ig_scan = 0.0
uplink_kind = None       # None | "ig" | "client"
uplink_ssid = None
uplink_ip = None
uplink_lost_since = None
box_missing_since = None  # AP+client: no known box attached
last_uplink_scan = 0.0
IG_SCAN_EVERY = 30      # s, off-channel scan while AP is up
IG_LOST_AFTER = 30      # s hysteresis before uplink teardown
BOX_MISSING_WARN_AFTER = 45  # s before admin recommends plain AP
IG_CHANNEL_FILE = CONF["DV_DATA_DIR"] + "/ig-channel.json"
WIFI_HISTORY = CONF["DV_DATA_DIR"] + "/wifi-history.json"
ap_auto_rescan_until = 0.0   # boot AP: recheck for a known box
last_ap_rescan = 0.0


def log(*a):
    print("droneviewer-net:", *a, flush=True)


def sd_notify(msg):
    """systemd watchdog/ready notification, no-op outside systemd.
    A hung manager (2026-12-22: no AP, no Bluetooth, button dead)
    must be restarted by systemd, not stay frozen until unplugged."""
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return
    try:
        if addr.startswith("@"):
            addr = "\0" + addr[1:]
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect(addr)
            s.sendall(msg.encode())
    except OSError:
        pass


def feed_watchdog():
    """Nourrit le watchdog systemd pendant les longues attentes
    (scan, association, DHCP, bascule) : un manager qui travaille
    ne doit pas etre tue comme un manager gele."""
    sd_notify("WATCHDOG=1")


def wait_sleep(seconds):
    """Attente longue decoupee, watchdog nourri chaque seconde."""
    end = time.monotonic() + seconds
    while True:
        feed_watchdog()
        remaining = end - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(1.0, remaining))


def run(cmd, timeout=20):
    feed_watchdog()
    try:
        # input="" (empty pipe), never inherited stdin: under systemd
        # stdin is /dev/null and btmgmt hangs on it until timeout,
        # which silently killed every Bluetooth advertising step
        # (proven on the board 2026-12-22: DEVNULL=timeout, pipe=0.01s).
        result = subprocess.run(cmd, capture_output=True, text=True,
                                input="", timeout=timeout)
        feed_watchdog()
        return result
    except Exception as e:  # noqa: BLE001
        log("run failed", cmd, e)
        feed_watchdog()
        return None


def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def cfg():
    c = {"ap_ssid": "droneviewer", "ap_ip": "192.168.4.1", "ap_channel": 6,
         "country": "FR",
         "min_signal_dbm": -70, "video_engine": "go2rtc",
         "stream_name": CONF["DV_STREAM_NAME"]}
    c.update(load_json(CONFIG, {}))
    return c


def peek_toggle():
    """Pending toggle request dict, or None. Never deletes it: the
    request survives until ack_toggle() after the switch is done."""
    f = load_json(TOGGLE, None)
    if not isinstance(f, dict) or not f.get("cause"):
        return None
    # /run is tmpfs: a request cannot survive a reboot. Within the
    # boot, drop only clearly stale ones; a clock jump (fake-hwclock
    # then NTP) must not kill a fresh press, so future stamps pass.
    at = f.get("at") or 0
    if at and time.time() - at > 600:
        log("toggle request stale, dropped:", f.get("cause"),
            f.get("target"))
        ack_toggle(f)
        return None
    return f


def ack_toggle(req):
    cur = load_json(TOGGLE, None)
    if isinstance(cur, dict) and req and cur.get("id") != req.get("id"):
        return  # a newer press replaced it: keep the newer one
    try:
        os.unlink(TOGGLE)
    except OSError:
        pass


def ap_requested():
    req = peek_toggle()
    return bool(req and req.get("target") == "ap")


def other_target_requested(current_target):
    """A fresh operator target different from the attempt under
    way interrupts it, instead of being read after a long wait."""
    req = peek_toggle()
    return bool(req and req.get("target") in
                ("ap", "client", "ap_client")
                and req.get("target") != current_target)


def known_networks():
    nets = load_json(KNOWN, [])
    return nets if isinstance(nets, list) else []


def ig_network():
    """The single SSID flagged Internet Gateway, or None."""
    for n in known_networks():
        if n.get("ig"):
            return n
    return None


_fqdn_cache = {}  # ip -> (ts, fqdn), TTL 10 min
FQDN_CACHE_TTL = 600


def _resolve_bounded(func, arg, seconds=2.0):
    """Resolution DNS bornee dans le temps : un serveur DNS de
    box muet ne doit pas geler la boucle du manager."""
    box = {}

    def work():
        try:
            box["value"] = func(arg)
        except Exception:
            box["value"] = None

    thread = threading.Thread(target=work, daemon=True,
                              name="fqdn-resolve")
    thread.start()
    thread.join(seconds)
    return box.get("value")


def deduce_fqdn(ip):
    """Nom DNS de la carte sur le reseau de la box, deduit et verifie.

    Le TLD depend de la box (.home, .lan, .localdomain...). Ordre :
    1. DNS inverse (PTR) de notre IP aupres de la box, verifie par
       resolution aller-retour sur notre IP ;
    2. candidats hostname.<tld> usuels, acceptes seulement si leur
       resolution donne notre IP ;
    3. repli mDNS hostname.local.
    Cache par IP avec TTL, resolutions bornees a 2 s chacune."""
    if not ip:
        return None
    cached = _fqdn_cache.get(ip)
    if cached and time.time() - cached[0] < FQDN_CACHE_TTL:
        return cached[1]
    host = socket.gethostname().split(".")[0]
    found = None
    reverse = _resolve_bounded(socket.gethostbyaddr, ip)
    if reverse:
        name = reverse[0].rstrip(".")
        if name and _resolve_bounded(socket.gethostbyname, name) == ip:
            found = name
    if not found:
        for tld in ("home", "lan", "localdomain", "box", "internal",
                    "home.arpa"):
            cand = "%s.%s" % (host, tld)
            if _resolve_bounded(socket.gethostbyname, cand) == ip:
                found = cand
                break
    if not found:
        found = host + ".local"
    _fqdn_cache.clear()
    _fqdn_cache[ip] = (time.time(), found)
    return found

def box_warning_due(wifi_mode=None, attached=None,
                    missing_since=None, now=None):
    """AP+client without a known box for long enough that the
    repeated searches can disturb spectators: the admin should
    recommend plain AP. Pure helper, tested."""
    wifi_mode = mode if wifi_mode is None else wifi_mode
    if attached is None:
        attached = bool(uplink_kind == "client" and uplink_ip
                        and not uplink_lost_since)
    if missing_since is None:
        missing_since = box_missing_since
    now = time.time() if now is None else now
    return bool(wifi_mode == "ap_client" and not attached
                and missing_since
                and now - missing_since >= BOX_MISSING_WARN_AFTER)


def note_box_missing(since=None):
    """Start (or keep) the current no-box episode in AP+client."""
    global box_missing_since
    if mode != "ap_client":
        return
    since = time.time() if since is None else since
    if box_missing_since is None or since < box_missing_since:
        box_missing_since = since


def clear_box_missing():
    global box_missing_since
    box_missing_since = None


def write_state(extra=None):
    os.makedirs(RUN, exist_ok=True)
    client_ip = uplink_ip if uplink_kind else current_ip()
    if mode == "client":
        ip = client_ip
    elif mode == "ap_client":
        # ip stays the home-network address when attached (admin,
        # Cast, DLNA); ap_ip below is always the spectator address.
        ip = client_ip or cfg()["ap_ip"]
    else:
        ip = cfg()["ap_ip"]
    fqdn = deduce_fqdn(client_ip) if client_ip and mode in (
        "client", "ap_client") else None
    ig_state = ("attached" if uplink_kind == "ig" and ig_attached
                and not uplink_lost_since else
                "lost" if uplink_kind == "ig" and ig_attached else
                "searching" if mode == "ap" and ig_network()
                else "none")
    st = {"mode": mode, "since": int(mode_since), "iface": IFACE,
          "ip": ip, "ap_ip": cfg()["ap_ip"],
          "client_ip": client_ip, "ssid": uplink_ssid or current_ssid,
          "fqdn": fqdn,
          "url": ("http://%s/" % fqdn) if fqdn else None,
          "admin_url": ("http://%s:%s/" % (fqdn, CONF["DV_ADMIN_PORT"])) if fqdn else None,
          "ap_ssid": cfg()["ap_ssid"],
          "video_engine": cfg()["video_engine"],
          "stream_active": stream_active(), "ap_clients": ap_clients(),
          "ap_channel": ap_channel,
          "uplink": {"kind": uplink_kind, "ssid": uplink_ssid,
                     "attached": bool(uplink_kind and uplink_ip
                                      and not uplink_lost_since),
                     "ip": uplink_ip, "channel": ap_channel,
                     "lost_since": int(uplink_lost_since)
                     if uplink_lost_since else None,
                     "box_missing_since": int(box_missing_since)
                     if box_missing_since else None,
                     "box_warning": box_warning_due()},
          "ig": {"ssid": (ig_network() or {}).get("ssid"),
                 "attached": bool(uplink_kind == "ig" and ig_attached),
                 "ip": ig_ip if uplink_kind == "ig" else None,
                 "state": ig_state,
                 "channel": ap_channel if uplink_kind == "ig" else None,
                 "lost_since": int(uplink_lost_since)
                 if uplink_kind == "ig" and uplink_lost_since else None}}
    if extra:
        st.update(extra)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f)
    os.replace(tmp, STATE)
    # Variable unique reutilisee partout (admin, Bluetooth, scripts) :
    # /run/droneviewer/urls.env, format EnvironmentFile systemd/shell.
    env = {"DV_MODE": mode, "DV_IP": ip or "",
           "DV_AP_IP": cfg()["ap_ip"],
           "DV_CLIENT_IP": client_ip or "",
           "DV_FQDN": fqdn or "",
           "DV_URL": st["url"] or "http://%s/" % cfg()["ap_ip"],
           "DV_ADMIN_URL": st["admin_url"]
           or "http://%s:%s/" % (cfg()["ap_ip"], CONF["DV_ADMIN_PORT"])}
    tmp = URLS_ENV + ".tmp"
    with open(tmp, "w") as f:
        for k in sorted(env):
            f.write("%s=%s\n" % (k, env[k]))
    os.replace(tmp, URLS_ENV)
    return st


def current_ip():
    """Real DHCP lease only: dhcpcd briefly assigns an IPv4LL
    169.254.x.x address while probing the offered lease (seen on the
    real board 2026-12-17); never treat that as connected, never
    announce it."""
    r = run(["ip", "-4", "-o", "addr", "show", "dev", IFACE])
    if r and r.stdout:
        for m in re.finditer(r"inet (\d+\.\d+\.\d+\.\d+)", r.stdout):
            if not m.group(1).startswith("169.254."):
                return m.group(1)
    return None


def ap_clients():
    if mode not in ("ap", "ap_client"):
        return 0
    r = run(["iw", "dev", AP_IFACE, "station", "dump"], timeout=10)
    if r:
        return r.stdout.count("Station ")
    return 0


def stream_active():
    """True if something publishes (RTMP 1935) or reads the stream."""
    r = run(["ss", "-tn", "state", "established"], timeout=10)
    if not r:
        return False
    for line in r.stdout.splitlines():
        # local address column contains :1935 (RTMP publish) ; readers use
        # 8888/8889/8554/1984 but portal page itself also uses 80 only.
        if re.search(r":(1935|8554)\s", line):
            return True
    return False


# ---------------------------------------------------------------- LED
def find_led():
    base = "/sys/class/leds"
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return None
    for pat in ("green", "usr", "status", "act"):
        for n in names:
            if pat in n.lower():
                return os.path.join(base, n)
    for n in names:
        if "pwr" not in n.lower() and "power" not in n.lower():
            return os.path.join(base, n)
    return os.path.join(base, names[0]) if names else None


# One pattern per Wi-Fi mode (Iztoo, 2026-12-24): client = solid
# on, AP = regular blink, AP+client = three short flashes then
# one long flash, in a loop. Each step is (brightness, seconds).
LED_PATTERNS = {
    "blink": [(1, 0.5), (0, 0.5)],
    "ap_client": [(1, 0.15), (0, 0.15)] * 3 + [(1, 0.9), (0, 0.9)],
}


def led_for_mode(wifi_mode):
    """LED state naming the current Wi-Fi mode at a glance."""
    return {"client": "on", "ap": "blink",
            "ap_client": "ap_client"}.get(wifi_mode, "blink")


def led_set(state):
    """state: 'on' (client), 'off', 'blink' (AP), 'ap_client'
    (three short flashes, one long, in a loop)."""
    global led_path
    if led_path is None:
        led_path = find_led()
    if not led_path:
        return
    try:
        _led_pattern_stop()
        # No "timer" trigger in this kernel (EINVAL on the real
        # board): patterns run in software from a daemon thread.
        with open(os.path.join(led_path, "trigger"), "w") as f:
            f.write("none")
        if state in LED_PATTERNS:
            _led_pattern_start(LED_PATTERNS[state])
        else:
            mx = 1
            try:
                mx = int(open(os.path.join(led_path,
                                           "max_brightness")).read())
            except Exception:
                pass
            with open(os.path.join(led_path, "brightness"), "w") as f:
                f.write(str(mx if state == "on" else 0))
    except OSError as e:
        log("LED error", e)


_led_pattern_thread = None
_led_pattern_stop_flag = None


def _led_pattern_worker(pattern, stop_flag):
    while not stop_flag.is_set():
        for value, seconds in pattern:
            if stop_flag.is_set():
                return
            try:
                with open(os.path.join(led_path, "brightness"),
                          "w") as f:
                    f.write(str(value))
            except OSError:
                return
            if stop_flag.wait(seconds):
                return


def _led_pattern_start(pattern):
    global _led_pattern_thread, _led_pattern_stop_flag
    _led_pattern_stop_flag = threading.Event()
    _led_pattern_thread = threading.Thread(
        target=_led_pattern_worker,
        args=(pattern, _led_pattern_stop_flag),
        daemon=True, name="led-pattern")
    _led_pattern_thread.start()


def _led_pattern_stop():
    if _led_pattern_stop_flag is not None:
        _led_pattern_stop_flag.set()

# ---------------------------------------------------------------- BLE
BT_ADV_INSTANCE = 1
BT_ADV_NAME = "droneviewer"


def _bt_adv_data(name=BT_ADV_NAME):
    """Advertising data with the complete local name (type 0x09).

    The kernel-generated global advertisement only puts a short
    name of at most ten characters in its scan response, so a
    phone search showed "droneviewe" for this eleven-letter name
    (real case, 2026-12-25). A dedicated instance carries the
    complete name; flags are managed by the kernel (-m)."""
    raw = name.encode("utf-8")
    return (bytes([len(raw) + 1, 0x09]) + raw).hex()


def _bt_visible(complete_name=True):
    """True only if the adapter is powered and discoverable and
    the expected advertisement is really present: the dedicated
    complete-name instance normally, the kernel global
    advertisement only as a fallback. What a phone Bluetooth
    search actually needs."""
    r = run(["bluetoothctl", "show"], timeout=5)
    if not r or "Powered: yes" not in r.stdout \
            or "Discoverable: yes" not in r.stdout:
        return False
    if complete_name:
        r = run(["btmgmt", "advinfo"], timeout=5)
        return bool(r and re.search(
            r"Instances list with [1-9][0-9]* item", r.stdout))
    r = run(["btmgmt", "info"], timeout=5)
    return bool(r and "advertising" in r.stdout.split(
        "current settings:")[-1].split("\n")[0])


def _ble_announce_worker(label):
    global last_ble
    # Short timeouts, best effort, but verified: on 2026-12-22 the
    # btmgmt steps timed out at boot and the board stayed invisible
    # in the phone Bluetooth search while the log claimed success.
    # Retry the whole sequence, starting bluetooth.service if needed,
    # and log only what was actually verified.
    for attempt in (1, 2, 3):
        if stream_active():
            log("ble announce aborted: stream active")
            return
        run(["systemctl", "start", "bluetooth.service"], timeout=15)
        for cmd in (["bluetoothctl", "power", "on"],
                    ["bluetoothctl", "system-alias", label],
                    ["bluetoothctl", "discoverable", "on"],
                    ["bluetoothctl", "pairable", "on"],
                    ["btmgmt", "le", "on"],
                    ["btmgmt", "connectable", "on"]):
            run(cmd, timeout=5)
        # Dedicated instance first, then stop the kernel global
        # advertisement: left on, its ten-character short name
        # competes with the complete name in the phone search.
        run(["btmgmt", "rm-adv", str(BT_ADV_INSTANCE)], timeout=5)
        # Non-connectable BLE: it only carries the complete name.
        # Pairing itself stays classic Bluetooth, where the
        # permanent agent accepts every request automatically;
        # a connectable BLE announcement invites phones into a
        # GATT pairing the board has no service for.
        added = run(["btmgmt", "add-adv", "-g", "-m",
                     "-d", _bt_adv_data(), str(BT_ADV_INSTANCE)],
                    timeout=5)
        if added and added.returncode == 0:
            run(["btmgmt", "advertising", "off"], timeout=5)
            if _bt_visible(complete_name=True):
                log("ble announce verified (attempt %d):" % attempt,
                    label, "complete name", BT_ADV_NAME)
                return
        # Fallback only if the controller refuses the instance:
        # visible with the shortened name beats invisible.
        run(["btmgmt", "advertising", "on"], timeout=5)
        if _bt_visible(complete_name=False):
            log("ble announce verified with shortened name "
                "(attempt %d):" % attempt, label)
            return
        log("ble announce attempt %d not visible yet, retrying"
            % attempt)
        time.sleep(2)
    log("ble announce FAILED after 3 attempts:", label)
    last_ble = None  # allow a later announce to retry


def ble_announce(ip, md):
    """Session-start Bluetooth advertisement: the classic adapter
    alias carries name, mode and IP/SSID for a neighbour scan or a
    paired-device list, while a dedicated BLE instance announces
    the complete name "droneviewer" (the kernel global scan
    response would shorten it to ten characters). Non-blocking:
    runs in a daemon thread, deduplicated, never during a stream
    (bluetooth.service is stopped then anyway)."""
    global last_ble, _ble_thread
    shown = deduce_fqdn(ip) if ip and md.startswith("client") else ip
    label = "droneviewer %s %s" % (md, shown or "no-ip")
    if label == last_ble:
        return
    if _ble_thread is not None and _ble_thread.is_alive():
        return
    last_ble = label
    _ble_thread = threading.Thread(target=_ble_announce_worker,
                                   args=(label,), daemon=True,
                                   name="ble-announce")
    _ble_thread.start()


# ---------------------------------------------------------------- procs
def start_proc(name, cmd):
    stop_proc(name)
    log("start", name, " ".join(cmd))
    # Sorties heritees : les journaux des demons reseau
    # (hostapd, dnsmasq, wpa_supplicant, dhcpcd) vont au journal
    # systemd, plafonne, au lieu d'etre perdus en /dev/null.
    procs[name] = subprocess.Popen(cmd, stderr=subprocess.STDOUT)


def stop_proc(name):
    p = procs.pop(name, None)
    if p and p.poll() is None:
        p.terminate()
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()


def _proc_cmdline(pid):
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            return [a.decode(errors="replace")
                    for a in f.read().split(b"\0") if a]
    except OSError:
        return []


def kill_stale_network(include_ap=False, preserve_client=False):
    """Kill daemonised leftovers from previous modes (wpa_supplicant
    -B / dhcpcd forks not tracked in procs). Targeted by binary +
    our interfaces/configs; never touches droneviewer services.
    include_ap also kills stale hostapd/dnsmasq (full mode switch);
    IG attach/detach must keep the running AP. preserve_client
    never touches wpa_supplicant/dhcpcd, even daemonised forks:
    AP+client creation/removal must keep the box lease alive."""
    tracked = {p.pid for p in procs.values() if p.poll() is None}
    victims = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        pid = int(name)
        if pid == os.getpid() or pid in tracked:
            continue
        argv = _proc_cmdline(pid)
        if not argv:
            continue
        exe = os.path.basename(argv[0]).rstrip(":")
        joined = " ".join(argv)
        if not preserve_client and exe == "wpa_supplicant" and (
                IFACE in argv or "droneviewer" in joined):
            victims.append((pid, exe))
        elif not preserve_client and exe == "dhcpcd" and (
                IFACE in argv or "wlan0" in joined):
            victims.append((pid, exe))
        elif include_ap and exe in ("hostapd", "dnsmasq") and \
                ("droneviewer" in joined or "hostapd" in joined):
            victims.append((pid, exe))
    for pid, exe in victims:
        log("killing stale %s pid %d (previous mode leftover)"
            % (exe, pid))
        try:
            os.kill(pid, 15)
        except OSError:
            pass
    if victims:
        wait_sleep(1)
        for pid, exe in victims:
            try:
                os.kill(pid, 0)
            except OSError:
                continue
            try:
                os.kill(pid, 9)
            except OSError:
                pass


def associated_ssid(iface):
    """Exact SSID of the current association, or None."""
    r = run(["iw", "dev", iface, "link"], timeout=10)
    if not r or "Connected to" not in r.stdout:
        return None
    for line in r.stdout.splitlines():
        line = line.strip()
        if line.startswith("SSID:"):
            return line[5:].strip()
    return None


def wait_association(iface, ssid, timeout=30, target=None):
    """Wait until associated to the exact expected SSID; a leftover
    association to another network is a failure, not a success."""
    t0 = time.time()
    seen = None
    while time.time() - t0 < timeout:
        if other_target_requested(target):
            log("association aborted: other Wi-Fi target requested")
            return False
        seen = associated_ssid(iface)
        if seen == ssid:
            return True
        wait_sleep(1)
    if seen:
        log("association mismatch: expected %r, associated to %r"
            % (ssid, seen))
    return False


def stop_all_network():
    global ig_attached, ig_ip, ig_lost_since
    global uplink_kind, uplink_ssid, uplink_ip, uplink_lost_since
    clear_box_missing()
    for n in ("hostapd", "dnsmasq", "wpa", "dhcpcd",
              "wpa_ig", "dhcpcd_ig", "wpa_uplink", "dhcpcd_uplink"):
        stop_proc(n)
    kill_stale_network(include_ap=True)
    if os.path.exists("/sys/class/net/" + AP_IFACE):
        run(["ip", "link", "set", AP_IFACE, "down"])
        run(["iw", "dev", AP_IFACE, "del"])
    ig_attached = False
    ig_ip = None
    ig_lost_since = None
    uplink_kind = None
    uplink_ssid = None
    uplink_ip = None
    uplink_lost_since = None
    run(["ip", "addr", "flush", "dev", IFACE])
    run(["ip", "link", "set", IFACE, "down"])


def wait_iface(timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if os.path.exists("/sys/class/net/" + IFACE):
            return True
        wait_sleep(1)
    return False


def prepare_radio():
    run(["rfkill", "unblock", "wifi"])
    run(["rfkill", "unblock", "bluetooth"])
    run(["iw", "reg", "set", cfg()["country"]])
    run(["ip", "link", "set", IFACE, "up"])


# ---------------------------------------------------------------- AP mode
def enter_ap(channel=None, target_mode="ap", preserve_uplink=False):
    global mode, mode_since, client_lost_since, current_ssid
    global ap_channel, last_ig_scan, last_uplink_scan
    c = cfg()
    if channel is None:
        # Start the AP on the last known IG channel when an IG is
        # configured: the hotspot usually keeps its channel, so the
        # later IG attach needs no AP channel move at all.
        channel = c["ap_channel"]
        if ig_network():
            saved = load_json(IG_CHANNEL_FILE, {}).get("channel")
            if isinstance(saved, int) and 1 <= saved <= 13:
                channel = saved
                log("AP channel %s = last known IG channel" % channel)
    led_set("blink")
    if preserve_uplink:
        # AP+client from client mode: keep wpa/dhcpcd and the home
        # lease, only (re)create the spectator AP on the same
        # channel. Spectators are still never forwarded.
        for n in ("hostapd", "dnsmasq"):
            stop_proc(n)
        kill_stale_network(include_ap=True, preserve_client=True)
        if os.path.exists("/sys/class/net/" + AP_IFACE):
            # Reuse a dormant AP iface: deleting it flaps the
            # STA carrier and dhcpcd drops the home lease.
            run(["ip", "addr", "flush", "dev", AP_IFACE])
            run(["ip", "link", "set", AP_IFACE, "down"])
    else:
        stop_all_network()
    # Spectateurs jamais forwarded vers un eventuel uplink.
    run(["sysctl", "-w", "net.ipv4.ip_forward=0"])
    os.makedirs(RUN, exist_ok=True)
    hostapd_conf = os.path.join(RUN, "hostapd.conf")
    with open(hostapd_conf, "w") as f:
        f.write(
            "interface=%s\n"
            "driver=nl80211\n"
            "ssid=%s\n"
            "hw_mode=g\n"
            "channel=%s\n"
            "country_code=%s\n"
            "ieee80211d=1\n"
            "ieee80211n=1\n"
            # BCM43438 : HT20 mono-flux uniquement (pas de HT40),
            # short GI 20 MHz si les clients le supportent.
            "ht_capab=[SHORT-GI-20]\n"
            "wmm_enabled=1\n"
            "beacon_int=100\n"
            # DTIM 1 : livraison reguliere aux telephones endormis
            # pendant une session courte (batterie secondaire).
            "dtim_period=1\n"
            "ap_max_inactivity=180\n"
            "max_num_sta=16\n"
            "disassoc_low_ack=1\n"
            "ctrl_interface=/run/hostapd\n"
            # no AP client isolation: default when not bridged
            # (this hostapd build rejects ap_isolation=0)
            "auth_algs=1\n"
            "ignore_broadcast_ssid=0\n"
            % (AP_IFACE, c["ap_ssid"], channel, c["country"]))
    dnsmasq_conf = os.path.join(RUN, "dnsmasq.conf")
    with open(dnsmasq_conf, "w") as f:
        f.write(
            "interface=%s\n"
            "bind-interfaces\n"
            "listen-address=%s\n"
            "dhcp-range=192.168.4.10,192.168.4.50,255.255.255.0,12h\n"
            "dhcp-option=3,%s\n"
            "dhcp-option=6,%s\n"
            "dhcp-option=114,http://%s/\n"
            "address=/#/%s\n"
            "no-resolv\n"
            "no-hosts\n"
            "dhcp-authoritative\n"
            # Baux en tmpfs : pas d'ecriture SD a chaque bail.
            "dhcp-leasefile=%s/dnsmasq.leases\n"
            % (AP_IFACE, c["ap_ip"], c["ap_ip"], c["ap_ip"], c["ap_ip"],
               c["ap_ip"], RUN))
    # Verified AP (2026-12-22): never declare AP ready on faith.
    # hostapd/dnsmasq must be alive and the AP iface present, else
    # reset the radio and retry; the LED blinks only once verified.
    for attempt in (1, 2, 3):
        if attempt > 1:
            if preserve_uplink:
                for n in ("hostapd", "dnsmasq"):
                    stop_proc(n)
                if os.path.exists("/sys/class/net/" + AP_IFACE):
                    run(["ip", "addr", "flush", "dev", AP_IFACE])
                    run(["ip", "link", "set", AP_IFACE, "down"])
            else:
                stop_all_network()
            wait_sleep(2)
        run(["iw", "dev", IFACE, "set", "type", "managed"])
        prepare_radio()
        # virtual AP iface first, then hostapd (brcmfmac AP+STA order)
        if not os.path.exists("/sys/class/net/" + AP_IFACE):
            run(["iw", "dev", IFACE, "interface", "add", AP_IFACE,
                 "type", "__ap"])
        run(["ip", "link", "set", AP_IFACE, "up"])
        tune_wlan_queues()
        run(["ip", "addr", "add", c["ap_ip"] + "/24", "dev", AP_IFACE])
        start_proc("hostapd", ["/usr/sbin/hostapd", hostapd_conf])
        wait_sleep(2)
        start_proc("dnsmasq", ["/usr/sbin/dnsmasq", "-k",
                               "--conf-file=" + dnsmasq_conf])
        wait_sleep(1)
        alive = all(n in procs and procs[n].poll() is None
                    for n in ("hostapd", "dnsmasq"))
        if alive and os.path.exists("/sys/class/net/" + AP_IFACE):
            break
        log("AP attempt %d failed (hostapd/dnsmasq alive=%s), %s"
            % (attempt, alive,
               "retrying" if attempt < 3 else "giving up for now"))
    else:
        mode = "transition"
        write_state()
        return False
    mode = target_mode
    ap_channel = channel
    last_ig_scan = 0.0  # check uplink immediately on AP entry
    last_uplink_scan = 0.0
    if not preserve_uplink:
        current_ssid = c["ap_ssid"]
    mode_since = time.time()
    client_lost_since = None
    if mode == "ap_client" and not (
            uplink_kind == "client" and uplink_ip):
        note_box_missing()
    else:
        clear_box_missing()
    led_set(led_for_mode(mode))
    ble_announce(c["ap_ip"],
                 ("AP+client " if mode == "ap_client" else "AP ")
                 + c["ap_ssid"])
    write_state()
    log("AP ready mode=%s ssid=%s ip=%s channel=%s uplink=%r"
        % (mode, c["ap_ssid"], c["ap_ip"], channel, uplink_ssid))
    return True


# ---------------------------------------------------------------- client

def wifi_history():
    h = load_json(WIFI_HISTORY, {})
    return h if isinstance(h, dict) else {}


def parse_scan(stdout, nets, min_signal):
    """Meilleur candidat connu d'un scan iw, ou None.

    Le signal filtre AVANT le score : un SSID connu trop faible
    n'est jamais score ni choisi, meme avec un gros historique.
    Fonction pure, testee."""
    hist = wifi_history()
    best = None
    ssid = signal = bssid = freq = None
    for line in (stdout or "").splitlines() + ["BSS end"]:
        line = line.strip()
        if line.startswith("BSS "):
            if ssid in nets and signal is not None \
                    and signal >= min_signal:
                cand = (wifi_score(nets[ssid], ssid, bssid, signal,
                                   hist), signal, ssid,
                        _freq_to_channel(freq) if freq else None)
                if best is None or cand > best:
                    best = cand
            ssid, signal, freq = None, None, None
            m = re.match(r"BSS ([0-9a-f:]{17})", line)
            bssid = m.group(1) if m else None
        elif line.startswith("SSID:"):
            ssid = line[5:].strip()
        elif line.startswith("signal:"):
            m = re.search(r"(-?\d+)", line)
            if m:
                signal = int(m.group(1))
        elif line.startswith("freq:"):
            m = re.search(r"(\d+)", line)
            if m:
                freq = int(m.group(1))
    return best


def wifi_score(net, ssid, bssid, signal, hist=None):
    """History score, same principle as Bluetooth scoring
    (operator rule 2026-12-22): access points used before score
    higher, so the choice among known SSIDs is guided by proven
    use, not only by declared priority and instant signal.
    Priority stays dominant, then past joins, known BSSID,
    then signal."""
    hist = (wifi_history() if hist is None else hist).get(ssid, {})
    joins = min(int(hist.get("joins", 0)), 20)
    bssids = hist.get("bssids", {}) if isinstance(hist, dict) else {}
    known_bssid = 15 if bssid and bssid in bssids else 0
    return (int(net.get("priority", 0)) * 10 + joins * 2
            + known_bssid + max(0, signal + 90) // 2)


def record_wifi_join(ssid):
    """Remember a successful join (SSID + BSSID) for scoring.
    Durable write: tmp file, fsync, replace, fsync directory,
    so an abrupt power cut keeps either the old or the new
    history, never a torn file."""
    bssid = None
    r = run(["iw", "dev", IFACE, "link"], timeout=10)
    if r:
        m = re.search(r"Connected to ([0-9a-f:]{17})", r.stdout)
        if m:
            bssid = m.group(1)
    hist = wifi_history()
    entry = hist.setdefault(ssid, {"joins": 0, "bssids": {}})
    entry["joins"] = int(entry.get("joins", 0)) + 1
    entry["last_join"] = int(time.time())
    if bssid:
        b = entry.setdefault("bssids", {})
        b[bssid] = int(b.get(bssid, 0)) + 1
    try:
        os.makedirs(os.path.dirname(WIFI_HISTORY), exist_ok=True)
        tmp = WIFI_HISTORY + ".tmp"
        with open(tmp, "w") as f:
            json.dump(hist, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, WIFI_HISTORY)
        dfd = os.open(os.path.dirname(WIFI_HISTORY), os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError as e:
        log("wifi history write failed", e)
    log("wifi history: joined %r bssid %s joins %d"
        % (ssid, bssid, entry["joins"]))

def scan_known():
    """Scan, return ssid of best known network (every known SSID is a
    candidate): highest "priority" first, then strongest signal;
    signal must be >= min_signal_dbm."""
    c = cfg()
    # box SSIDs only: the IG hotspot is never a client-mode target
    nets = {n["ssid"]: n for n in known_networks() if not n.get("ig")}
    if not nets:
        return None
    stop_all_network()
    run(["iw", "dev", IFACE, "set", "type", "managed"])
    prepare_radio()
    # Repeated scan (2026-12-22): one boot scan returned in ~1 s with
    # zero BSS next to a -24 dBm Livebox and the board went AP. The
    # radio is not always ready at first scan: retry, log BSS count
    # and duration so an empty scan is visible as such, and stop as
    # soon as a known SSID is seen well enough or AP is requested.
    best = None
    for attempt in (1, 2, 3):
        if ap_requested():
            log("scan aborted: AP requested by operator")
            return None
        wait_sleep(1 if attempt == 1 else 2)
        t0 = time.monotonic()
        r = run(["iw", "dev", IFACE, "scan"], timeout=20)
        dur = time.monotonic() - t0
        nbss = (r.stdout.count("\nBSS ") + 1) if r and r.stdout else 0
        cand = parse_scan(r.stdout if r else "", nets,
                          c["min_signal_dbm"])
        if cand and (best is None or cand > best):
            best = cand
        log("scan attempt %d: %d BSS in %.1fs, best known %s"
            % (attempt, nbss, dur, best))
        if best:
            log("scan: known SSID %r score %d signal %d dBm"
                % (best[2], best[0], best[1]))
            return best[2]
    log("scan: no known SSID with sufficient signal after 3 scans",
        best)
    return None


def enter_client(ssid):
    global mode, mode_since, client_lost_since, current_ssid
    nets = {n["ssid"]: n for n in known_networks()}
    net = nets.get(ssid)
    if not net:
        return False
    led_set("blink")
    stop_all_network()
    os.makedirs(RUN, exist_ok=True)
    wpa_conf = os.path.join(RUN, "wpa_supplicant.conf")
    psk = net.get("psk", "")

    def q(s):
        return s.replace("\\", "\\\\").replace('"', '\\"')

    with open(wpa_conf, "w") as f:
        f.write("ctrl_interface=/run/wpa_supplicant\n"
                "country=%s\n"
                "network={\n"
                "  ssid=\"%s\"\n" % (cfg()["country"], q(ssid)))
        if psk:
            # WPA2-PSK and WPA3-SAE (some known networks are SAE-only,
            # e.g. recent Freebox); PMF optional for transition mode.
            f.write("  key_mgmt=WPA-PSK SAE\n"
                    "  ieee80211w=1\n"
                    "  psk=\"%s\"\n" % q(psk))
        else:
            f.write("  key_mgmt=NONE\n")
        f.write("}\n")
    os.chmod(wpa_conf, 0o600)
    run(["iw", "dev", IFACE, "set", "type", "managed"])
    prepare_radio()
    start_proc("wpa", ["/usr/sbin/wpa_supplicant", "-i", IFACE,
                       "-c", wpa_conf, "-D", "nl80211,wext"])
    if not wait_association(IFACE, ssid, target="client"):
        log("client: association to %r failed" % ssid)
        return False
    # fresh lease only: drop any address from a previous mode
    run(["ip", "addr", "flush", "dev", IFACE])
    start_proc("dhcpcd", ["/usr/sbin/dhcpcd", "-B", "-w", "-t", "30",
                          "--noipv4ll", IFACE])
    t0 = time.time()
    while time.time() - t0 < 35:
        if other_target_requested("client"):
            log("DHCP wait aborted: other Wi-Fi target requested")
            return False
        if current_ip():
            break
        wait_sleep(1)
    ip = current_ip()
    if not ip:
        log("client: no DHCP lease on %r" % ssid)
        return False
    mode = "client"
    current_ssid = ssid
    mode_since = time.time()
    client_lost_since = None
    clear_box_missing()
    led_set("on")
    ble_announce(ip, "client " + ssid)
    write_state({"ssid": ssid})
    log("client connected ssid=%r ip=%s" % (ssid, ip))
    record_wifi_join(ssid)
    return True



# ---------------------------------------------------------------- IG
def _freq_to_channel(freq):
    if 2412 <= freq <= 2472:
        return (freq - 2412) // 5 + 1
    if freq == 2484:
        return 14
    return None


def _ensure_uplink_iface():
    run(["ip", "link", "set", UPLINK, "up"])
    return os.path.exists("/sys/class/net/" + UPLINK)


def _parse_ig_scan(stdout, ssid_wanted):
    ssid = signal = freq = None
    found = None
    for line in stdout.splitlines() + ["BSS end"]:
        line = line.strip()
        if line.startswith("BSS "):
            if ssid == ssid_wanted and signal is not None and freq:
                ch = _freq_to_channel(freq)
                if ch and (found is None or signal > found[0]):
                    found = (signal, ch)
            ssid = signal = freq = None
        elif line.startswith("SSID:"):
            ssid = line[5:].strip()
        elif line.startswith("signal:"):
            m = re.search(r"(-?\d+)", line)
            if m:
                signal = int(m.group(1))
        elif line.startswith("freq:"):
            m = re.search(r"(\d+)", line)
            if m:
                freq = int(m.group(1))
    return found


def _channel_freq(channel):
    return 2412 + (channel - 1) * 5 if 1 <= channel <= 13 else None


def scan_ig(full=True):
    """Scan for the IG SSID while the AP is up. Targeted first:
    directed probe on the AP channel and the last known IG
    channel only (no off-channel excursion when the hotspot kept
    its channel, the common case), then a directed full scan.
    A full off-channel scan pauses the AP and can disassociate
    spectators, so it is the fallback, not the default.
    Returns (signal, channel) or None."""
    net = ig_network()
    if not net or not _ensure_uplink_iface():
        return None
    candidates = []
    for ch in (ap_channel,
               load_json(IG_CHANNEL_FILE, {}).get("channel")):
        if isinstance(ch, int) and 1 <= ch <= 13 \
                and ch not in candidates:
            candidates.append(ch)
    for ch in candidates:
        r = run(["iw", "dev", UPLINK, "scan", "freq",
                 str(_channel_freq(ch)), "ssid", net["ssid"]],
                timeout=15)
        if r:
            found = _parse_ig_scan(r.stdout, net["ssid"])
            if found:
                return found
    if not full:
        # Pendant un flux : jamais de scan complet hors canal,
        # il met l'AP en pause et peut deconnecter les
        # spectateurs. Les canaux cibles ci-dessus suffisent.
        return None
    r = run(["iw", "dev", UPLINK, "scan", "ssid", net["ssid"]],
            timeout=30)
    if not r:
        return None
    return _parse_ig_scan(r.stdout, net["ssid"])


def scan_client_uplink(full=True):
    """Best known box for AP+client, as (net, signal, channel).

    Targeted scan on the AP channel first, so a box already on
    that channel attaches without moving spectators. Full scan
    only as fallback and never during a stream."""
    nets = {n["ssid"]: n for n in known_networks() if not n.get("ig")}
    if not nets or not _ensure_uplink_iface():
        return None
    scans = []
    if ap_channel:
        scans.append(["iw", "dev", UPLINK, "scan", "freq",
                      str(_channel_freq(ap_channel))])
    if full:
        scans.append(["iw", "dev", UPLINK, "scan"])
    for cmd in scans:
        r = run(cmd, timeout=30)
        best = parse_scan(r.stdout if r else "", nets,
                          cfg()["min_signal_dbm"])
        if best and best[3]:
            return nets[best[2]], best[1], best[3]
    return None


def _uplink_ip():
    r = run(["ip", "-4", "-o", "addr", "show", "dev", UPLINK])
    if r and r.stdout:
        for m in re.finditer(r"inet (\d+\.\d+\.\d+\.\d+)", r.stdout):
            if not m.group(1).startswith("169.254."):
                return m.group(1)
    return None


def attach_uplink(net, channel, kind):
    """AP+STA: move AP to the uplink channel if needed (spectator
    micro-cut, accepted), join the known network on wlan0, DHCP.
    Board-only internet: ip_forward=0, no NAT/forwarding.
    kind is "ig" in plain AP mode, "client" in AP+client mode."""
    global ig_attached, ig_ip, ig_lost_since, ap_channel
    global uplink_kind, uplink_ssid, uplink_ip, uplink_lost_since
    global current_ssid
    label = "IG" if kind == "ig" else "AP+client uplink"
    log("%s attach: ssid=%r channel=%s (AP channel %s)"
        % (label, net["ssid"], channel, ap_channel))
    if channel != ap_channel:
        # Try a CSA channel switch first: hostapd announces the
        # move in beacons and associated spectators follow,
        # instead of a full hostapd restart that drops everyone.
        # Fall back to the restart if CSA is refused.
        freq = _channel_freq(channel)
        r = run(["/usr/sbin/hostapd_cli", "-p", "/run/hostapd",
                 "-i", AP_IFACE, "chan_switch", "5", str(freq)],
                timeout=10) if freq else None
        if r and "OK" in (r.stdout or ""):
            log("%s: AP channel switch %s -> %s via CSA"
                % (label, ap_channel, channel))
            wait_sleep(1)
            if "hostapd" in procs \
                    and procs["hostapd"].poll() is None \
                    and os.path.exists("/sys/class/net/" + AP_IFACE):
                ap_channel = channel
                write_state()
            else:
                log("%s: CSA sans AP vivant, repli redemarrage AP "
                    "canal %s" % (label, channel))
                if not enter_ap(channel=channel, target_mode=mode):
                    return False
                if not _ensure_uplink_iface():
                    return False
        else:
            log("%s: CSA refused (%s), restarting AP on channel %s"
                % (label,
                   (r.stdout or r.stderr or "?").strip()
                   if r else "no freq", channel))
            if not enter_ap(channel=channel, target_mode=mode):
                return False
            if not _ensure_uplink_iface():
                return False
    os.makedirs(RUN, exist_ok=True)
    wpa_conf = os.path.join(RUN, "wpa_uplink.conf")

    def q(s):
        return s.replace("\\", "\\\\").replace('"', '\\"')

    with open(wpa_conf, "w") as f:
        freq = _channel_freq(channel)
        f.write("ctrl_interface=/run/wpa_supplicant_uplink\n"
                "country=%s\n"
                # no scan offload / background scans: they take
                # the radio off the AP channel and disassociate
                # spectators (measured 2-8 s cuts, 2026-12-18)
                "disable_scan_offload=1\n"
                "network={\n  ssid=\"%s\"\n"
                % (cfg()["country"], q(net["ssid"])))
        if freq:
            f.write("  scan_freq=%d\n  freq_list=%d\n"
                    "  bgscan=\"\"\n" % (freq, freq))
        if net.get("psk"):
            f.write("  key_mgmt=WPA-PSK SAE\n  ieee80211w=1\n"
                    "  psk=\"%s\"\n" % q(net["psk"]))
        else:
            f.write("  key_mgmt=NONE\n")
        f.write("}\n")
    os.chmod(wpa_conf, 0o600)
    # spectators must never be forwarded to the uplink
    run(["sysctl", "-w", "net.ipv4.ip_forward=0"])
    # a daemonised client-mode wpa/dhcpcd must not fake the uplink
    kill_stale_network(include_ap=False)
    run(["ip", "addr", "flush", "dev", UPLINK])
    start_proc("wpa_uplink", ["/usr/sbin/wpa_supplicant", "-i", UPLINK,
                              "-c", wpa_conf, "-D", "nl80211,wext"])
    target = "ap_client" if kind == "client" else "ap"
    if not wait_association(UPLINK, net["ssid"], target=target):
        log("%s attach FAILED: not associated to exact SSID %r"
            % (label, net["ssid"]))
        detach_uplink("association failed")
        return False
    run(["ip", "addr", "flush", "dev", UPLINK])
    start_proc("dhcpcd_uplink", ["/usr/sbin/dhcpcd", "-B", "-w", "-t", "30",
                                 "--noipv4ll", UPLINK])
    t0 = time.time()
    while time.time() - t0 < 35:
        if other_target_requested(target):
            log("%s attach aborted: other Wi-Fi target requested"
                % label)
            detach_uplink("other target requested")
            return False
        if _uplink_ip():
            break
        wait_sleep(1)
    found_ip = _uplink_ip()
    if not found_ip:
        log("%s attach FAILED: no DHCP lease on %r"
            % (label, net["ssid"]))
        detach_uplink("no DHCP lease")
        return False
    ap_net = cfg()["ap_ip"].rsplit(".", 1)[0] + "."
    if found_ip.startswith(ap_net):
        # Same /24 as the spectator AP: routing would be ambiguous.
        log("%s attach FAILED: uplink %s conflicts with AP subnet"
            % (label, found_ip))
        detach_uplink("AP subnet conflict")
        return False
    uplink_kind = kind
    uplink_ssid = net["ssid"]
    uplink_ip = found_ip
    uplink_lost_since = None
    clear_box_missing()
    current_ssid = net["ssid"]
    ig_attached = kind == "ig"
    ig_ip = found_ip if kind == "ig" else None
    ig_lost_since = None
    if kind == "ig":
        try:
            os.makedirs(os.path.dirname(IG_CHANNEL_FILE), exist_ok=True)
            with open(IG_CHANNEL_FILE, "w") as f:
                json.dump({"channel": channel}, f)
        except OSError:
            pass
    else:
        record_wifi_join(net["ssid"])
    log("%s attached: ssid=%r uplink_ip=%s ap_channel=%s "
        "(board-only internet, no forwarding)"
        % (label, net["ssid"], uplink_ip, ap_channel))
    write_state()
    return True


def attach_ig(net, channel):
    return attach_uplink(net, channel, "ig")


def detach_uplink(cause):
    """Tear the STA uplink down; AP stays up on the same channel,
    spectators and local stream untouched."""
    global ig_attached, ig_ip, ig_lost_since, last_ig_scan
    global uplink_kind, uplink_ssid, uplink_ip, uplink_lost_since
    global last_uplink_scan, current_ssid
    lost_at = uplink_lost_since
    if uplink_kind or "wpa_uplink" in procs or "wpa_ig" in procs:
        log("uplink detach (cause: %s); AP stays on channel %s"
            % (cause, ap_channel))
    stop_proc("wpa_uplink")
    stop_proc("dhcpcd_uplink")
    stop_proc("wpa_ig")
    stop_proc("dhcpcd_ig")
    kill_stale_network(include_ap=False)
    run(["ip", "addr", "flush", "dev", UPLINK])
    uplink_kind = None
    uplink_ssid = None
    uplink_ip = None
    uplink_lost_since = None
    ig_attached = False
    ig_ip = None
    ig_lost_since = None
    last_ig_scan = time.time()  # rescan on the normal cadence
    last_uplink_scan = time.time()
    if mode == "ap_client":
        note_box_missing(lost_at)
    else:
        clear_box_missing()
    if mode in ("ap", "ap_client"):
        current_ssid = cfg()["ap_ssid"]
        write_state()


def detach_ig(cause):
    detach_uplink(cause)


def ap_rescan_tick():
    """Boot AP guardrail: if the boot scan missed a known box
    (2026-12-22: empty scan next to a strong Livebox), the AP
    must not decide the whole session. During the first
    10 minutes of a boot AP with no spectator and no IG,
    recheck every 60 s on the uplink iface; a known scored SSID
    seen strong enough switches to client. Spectators present
    or operator-chosen AP: never touched."""
    global last_ap_rescan
    if not ap_auto_rescan_until or time.time() > ap_auto_rescan_until:
        return
    if ig_attached or ap_clients() or stream_active():
        return
    if time.time() - last_ap_rescan < 60:
        return
    last_ap_rescan = time.time()
    if not _ensure_uplink_iface():
        return
    nets = {n["ssid"]: n for n in known_networks() if not n.get("ig")}
    if not nets:
        return
    r = run(["iw", "dev", UPLINK, "scan"], timeout=30)
    if not r:
        return
    best = parse_scan(r.stdout, nets, cfg()["min_signal_dbm"])
    log("AP rescan: best known %s" % (best,))
    if best:
        log("AP rescan: known SSID %r seen, switching to client"
            % best[2])
        switch_to_client("AP rescan, known box appeared")


def uplink_tick(force=False):
    """Called from the main loop in AP and AP+client modes.

    Plain AP seeks only the configured Internet Gateway.
    AP+client seeks the best known box and keeps the spectator
    AP up while searching, attached, or after a loss."""
    global uplink_lost_since, uplink_ip, last_uplink_scan
    global ig_lost_since, ig_ip, last_ig_scan
    if mode not in ("ap", "ap_client"):
        return
    if uplink_kind:
        desired_ok = (
            (mode == "ap" and uplink_kind == "ig"
             and (ig_network() or {}).get("ssid") == uplink_ssid)
            or (mode == "ap_client" and uplink_kind == "client"
                and any(n.get("ssid") == uplink_ssid and not n.get("ig")
                        for n in known_networks())))
        if not desired_ok:
            detach_uplink("uplink no longer selected for mode")
            return
        ip = _uplink_ip()
        if associated_ssid(UPLINK) == uplink_ssid and ip:
            uplink_lost_since = None
            ig_lost_since = None
            clear_box_missing()
            uplink_ip = ip
            ig_ip = ip if uplink_kind == "ig" else None
        else:
            if uplink_lost_since is None:
                uplink_lost_since = time.time()
                ig_lost_since = uplink_lost_since
                note_box_missing(uplink_lost_since)
                log("uplink lost, %d s hysteresis before teardown; "
                    "AP stays up" % IG_LOST_AFTER)
                write_state()
            elif time.time() - uplink_lost_since > IG_LOST_AFTER:
                detach_uplink("uplink disappeared")
        return
    if not force and time.time() - last_uplink_scan < IG_SCAN_EVERY:
        return
    last_uplink_scan = time.time()
    last_ig_scan = last_uplink_scan
    if mode == "ap_client":
        found = scan_client_uplink(full=not stream_active())
        if found:
            net, signal, channel = found
            log("AP+client: known box ssid=%r signal %d dBm "
                "channel %s, attaching" % (net["ssid"], signal, channel))
            attach_uplink(net, channel, "client")
        else:
            note_box_missing()
            log("AP+client: no known box seen, AP stays up")
            write_state()
        return
    net = ig_network()
    if not net:
        return
    found = scan_ig(full=not stream_active())
    if found and found[0] >= cfg()["min_signal_dbm"]:
        log("IG seen: ssid=%r signal %d dBm channel %s, attaching"
            % (net["ssid"], found[0], found[1]))
        attach_uplink(net, found[1], "ig")


def ig_tick():
    uplink_tick()


def client_still_connected():
    return bool(associated_ssid(IFACE) == current_ssid
                and current_ip())


# ---------------------------------------------------------------- admin
CPU_FLOOR_STREAM = 1008000
CPU_FLOOR_IDLE = 480000
_cpu_floor = None


def set_cpu_floor(active):
    """Releve le plancher de frequence pendant un flux (supprime les
    rampes schedutil), retour au minimum au calme. Best effort :
    policy unique OPP partages sur H2+/H3, trips thermiques DTB
    (75 C+) restent prioritaires sur ce plancher."""
    global _cpu_floor
    target = CPU_FLOOR_STREAM if active else CPU_FLOOR_IDLE
    if target == _cpu_floor:
        return
    _cpu_floor = target
    for policy in ("/sys/devices/system/cpu/cpufreq/policy0",
                   "/sys/devices/system/cpu/cpu0/cpufreq"):
        p = os.path.join(policy, "scaling_min_freq")
        try:
            with open(p, "w") as f:
                f.write(str(target))
            log("cpu floor", target)
            return
        except OSError:
            continue


def tune_wlan_queues():
    """Multicoeur reseau, best effort : RPS/XPS sur tous les coeurs
    (softirq reparti), IRQ SDIO/Wi-Fi epinglee sur CPU1 pour la
    sortir du CPU0 (timers/console). A mesurer sur la carte :
    mpstat -P ALL, /proc/interrupts sous flux."""
    base = "/sys/class/net/" + IFACE + "/queues"
    try:
        for q in sorted(os.listdir(base)):
            for name, val in (("rps_cpus", "f"), ("rps_flow_cnt", "4096"),
                              ("xps_cpus", "f")):
                p = os.path.join(base, q, name)
                try:
                    with open(p, "w") as f:
                        f.write(val)
                except OSError:
                    pass
    except OSError:
        pass
    try:
        with open("/proc/interrupts") as f:
            for line in f:
                low = line.lower()
                if "mmc1" in low or "brcmfmac" in low or "sdio" in low:
                    irq = line.split(":")[0].strip()
                    if irq.isdigit():
                        with open("/proc/irq/%s/smp_affinity_list" % irq,
                                  "w") as out:
                            out.write("1")
                        log("wlan irq", irq, "affinity cpu1")
    except OSError as e:
        log("irq affinity skipped", e)


_bt_stopped_for_stream = False


def partition_admin(active):
    """Stream partitioning (either Wi-Fi mode): DLNA and Bluetooth
    stopped while a stream is active unless force-started from the
    admin; admin always up; Bluetooth re-announced at stream end."""
    global admin_stopped_for_stream, _bt_stopped_for_stream, last_ble
    set_cpu_floor(active)
    manual = load_json("/run/droneviewer/manual-services.json", {}) or {}
    if active and not _bt_stopped_for_stream and not manual.get("bluetooth"):
        run(["systemctl", "stop", "bluetooth.service"], timeout=15)
        _bt_stopped_for_stream = True
        last_ble = None
    elif not active and _bt_stopped_for_stream:
        run(["systemctl", "start", "bluetooth.service"], timeout=15)
        _bt_stopped_for_stream = False
        last_ble = None
        if mode in ("ap", "ap_client"):
            ble_announce(cfg()["ap_ip"],
                         ("AP+client " if mode == "ap_client" else "AP ")
                         + cfg()["ap_ssid"])
        elif mode == "client" and current_ip():
            ble_announce(current_ip(),
                         "client " + (current_ssid or ""))
    # Admin stays up during a stream (tiny idle Python, decided with
    # Iztoo 2026-12-17); only DLNA is partitioned, and even that can be
    # force-started from the admin buttons (manual-services.json).
    if active and admin_stopped_for_stream is not True \
            and not manual.get("dlna"):
        log("stream active: stopping DLNA (partitioning, admin stays)")
        run(["systemctl", "stop", "droneviewer-dlna.service"], timeout=15)
        admin_stopped_for_stream = True
    elif not active and admin_stopped_for_stream is not False:
        log("stream idle: starting DLNA (calm mode)")
        run(["systemctl", "start", "droneviewer-dlna.service"], timeout=15)
        admin_stopped_for_stream = False


def apply_mode_services():
    """Services up/down per Wi-Fi mode, applied at each switch.
    Portal/video/admin/analytics/recorder stay up in both modes
    (cheap at idle, needed in both); DLNA and Bluetooth follow the
    stream partitioning unless force-started from the admin."""
    manual = load_json("/run/droneviewer/manual-services.json", {}) or {}
    active = stream_active()
    units = ["droneviewer-portal.service", "droneviewer-video.service",
             "droneviewer-admin.service",
             "droneviewer-analytics.service",
             "droneviewer-recorder.service"]
    if not active or manual.get("dlna"):
        units.append("droneviewer-dlna.service")
    if not active or manual.get("bluetooth"):
        units.append("bluetooth.service")
    run(["systemctl", "start"] + units, timeout=30)
    log("mode services applied:", mode, "stream_active=%s" % active)


def _stop_spectator_ap():
    for n in ("hostapd", "dnsmasq"):
        stop_proc(n)
    kill_stale_network(include_ap=True, preserve_client=True)
    if os.path.exists("/sys/class/net/" + AP_IFACE):
        # Dormant, not deleted: deleting wlan0ap flaps the STA
        # carrier and dhcpcd drops the home lease for ~30 s
        # (measured 2026-12-24). hostapd stopped = SSID gone.
        run(["ip", "addr", "flush", "dev", AP_IFACE])
        run(["ip", "link", "set", AP_IFACE, "down"])


def switch_to_client(cause):
    global mode, mode_since, client_lost_since, current_ssid
    global uplink_kind, uplink_ssid, uplink_ip, uplink_lost_since
    global ap_channel
    if mode == "ap_client" and uplink_kind == "client" and uplink_ip:
        # Already a client of the box: only the spectator AP goes
        # away, no rescan, no reassociation, no DHCP churn.
        log("switch -> client (cause: %s): stopping spectator AP, "
            "keeping uplink %r" % (cause, uplink_ssid))
        ssid = uplink_ssid
        _stop_spectator_ap()
        t0 = time.time()
        while time.time() - t0 < 45:
            if associated_ssid(IFACE) == ssid and current_ip():
                break
            wait_sleep(1)
        if current_ip():
            log("switch -> client: home lease kept %s after %.0f s"
                % (current_ip(), time.time() - t0))
        else:
            log("switch -> client: home lease not back after 45 s, "
                "main loop guardrail will fall back to AP")
        mode = "client"
        current_ssid = ssid
        mode_since = time.time()
        client_lost_since = None
        clear_box_missing()
        uplink_kind = None
        uplink_ssid = None
        uplink_ip = None
        uplink_lost_since = None
        ap_channel = None
        led_set("on")
        ble_announce(current_ip(), "client " + ssid)
        write_state({"ssid": ssid})
        apply_mode_services()
        return True
    log("switch -> client (cause: %s): scanning known SSIDs" % cause)
    led_set("blink")
    ssid = scan_known()
    if ssid and enter_client(ssid):
        log("switch -> client done (cause: %s) ssid=%r" % (cause, ssid))
        apply_mode_services()
        return True
    log("switch -> client FAILED (cause: %s): no known SSID or "
        "association/DHCP failure, back to AP" % cause)
    enter_ap()
    apply_mode_services()
    return False


def switch_to_ap(cause):
    global mode, mode_since, current_ssid
    global last_uplink_scan, last_ig_scan
    log("switch -> AP (cause: %s)" % cause)
    if mode == "ap_client":
        # Spectators stay associated: only the box uplink goes.
        detach_uplink("operator chose plain AP")
        last_uplink_scan = 0.0
        last_ig_scan = 0.0
        mode = "ap"
        mode_since = time.time()
        current_ssid = cfg()["ap_ssid"]
        clear_box_missing()
        led_set("blink")
        write_state()
        apply_mode_services()
        return True
    enter_ap()
    apply_mode_services()
    return mode == "ap"


def _current_channel():
    r = run(["iw", "dev", IFACE, "link"], timeout=10)
    if r:
        m = re.search(r"freq:\s*(\d+)", r.stdout)
        if m:
            return _freq_to_channel(int(m.group(1)))
    return None


def switch_to_ap_client(cause):
    """Spectator AP plus known-box client, same channel.

    From client, the home lease is preserved and the AP is added.
    From AP, the AP stays up while the box is sought/attached.
    Failure to find a box leaves a working spectator AP in
    AP+client searching state, never a dead board."""
    global mode, mode_since, current_ssid
    global uplink_kind, uplink_ssid, uplink_ip, uplink_lost_since
    global last_uplink_scan, last_ig_scan
    log("switch -> AP+client (cause: %s)" % cause)
    if mode == "ap_client":
        return True
    if mode == "client" and current_ssid and current_ip():
        channel = _current_channel()
        if not channel:
            log("AP+client FAILED: current client channel unknown, "
                "staying client")
            return False
        if current_ip().startswith(cfg()["ap_ip"].rsplit(".", 1)[0] + "."):
            log("AP+client FAILED: client subnet conflicts with AP "
                "subnet, staying client")
            return False
        uplink_kind = "client"
        uplink_ssid = current_ssid
        uplink_ip = current_ip()
        uplink_lost_since = None
        if enter_ap(channel=channel, target_mode="ap_client",
                    preserve_uplink=True):
            apply_mode_services()
            return True
        # AP could not start: client lease was preserved, go back
        # to plain client rather than tearing the radio down.
        mode = "client"
        mode_since = time.time()
        clear_box_missing()
        uplink_kind = None
        uplink_ssid = None
        uplink_ip = None
        led_set("on")
        write_state({"ssid": current_ssid})
        apply_mode_services()
        return False
    if mode != "ap":
        if not enter_ap(target_mode="ap_client"):
            apply_mode_services()
            return False
    else:
        mode = "ap_client"
        mode_since = time.time()
        note_box_missing()
        led_set(led_for_mode(mode))
        write_state()
    if uplink_kind == "ig":
        detach_uplink("operator chose AP+client")
        last_uplink_scan = 0.0
        last_ig_scan = 0.0
    uplink_tick(force=True)
    apply_mode_services()
    return mode == "ap_client"


def toggle_mode(req):
    """Explicit operator order (button/admin) with a target decided
    at press time: no test on AP clients or stream activity, and a
    request made in transition/unknown state targets AP, the safe
    reachable mode. Acknowledged only after acting."""
    cause = req.get("cause", "?")
    target = req.get("target")
    if target not in ("ap", "client", "ap_client"):
        target = "ap"
    log("toggle request: cause=%s target=%s mode=%s"
        % (cause, target, mode))
    if target == "ap" and mode != "ap":
        switch_to_ap(cause)
    elif target == "client" and mode != "client":
        switch_to_client(cause)
    elif target == "ap_client" and mode != "ap_client":
        switch_to_ap_client(cause)
    else:
        log("toggle: already in target mode %s" % target)
    ack_toggle(req)
    log("toggle request acknowledged: target=%s mode=%s"
        % (target, mode))


def main():
    global client_lost_since, ap_auto_rescan_until
    os.makedirs(RUN, exist_ok=True)
    run(["sysctl", "-w", "net.ipv4.ip_forward=0"])
    # /run is tmpfs, so no toggle request survives a reboot; a
    # request written while this manager was restarting is fresh
    # operator intent and is honoured below, never deleted unread.
    try:
        os.unlink(os.path.join(RUN, "force.json"))
    except OSError:
        pass
    if not wait_iface():
        log("no %s interface after 60s, continuing anyway" % IFACE)
    # A fresh AP request (press during boot) wins over the scan.
    req = peek_toggle()
    if req and req.get("target") == "ap":
        log("boot: AP requested by operator, skipping client scan")
        enter_ap()
        apply_mode_services()
        ack_toggle(req)
    else:
        # Boot rule: known SSID seen -> client, otherwise AP.
        log("boot: scanning for a known SSID")
        ssid = scan_known()
        if ssid and enter_client(ssid):
            log("boot: joined known SSID %r as client" % ssid)
        elif ap_requested():
            log("boot: AP requested during client attempt")
            enter_ap()
        else:
            if ssid:
                log("boot: joining %r failed, falling back to AP"
                    % ssid)
            else:
                log("boot: no known SSID seen, starting AP")
            enter_ap()
            ap_auto_rescan_until = time.time() + 600
        apply_mode_services()
        req = peek_toggle()
        if req:
            toggle_mode(req)
    sd_notify("READY=1")
    while True:
        time.sleep(5)
        sd_notify("WATCHDOG=1")
        try:
            req = peek_toggle()
            if req:
                toggle_mode(req)
                continue
            active = stream_active()
            partition_admin(active)
            if mode in ("ap", "ap_client"):
                # watchdog: restart AP if hostapd/dnsmasq died
                dead = [n for n in ("hostapd", "dnsmasq")
                        if n not in procs or procs[n].poll() is not None]
                if dead:
                    log("AP process dead", dead, "restarting AP")
                    ch = ap_channel
                    target = mode
                    if target == "ap_client" and uplink_kind:
                        enter_ap(channel=ch, target_mode=target,
                                 preserve_uplink=True)
                    else:
                        detach_uplink("AP restart")
                        enter_ap(channel=ch, target_mode=target)
                    continue
                if mode == "ap":
                    ap_rescan_tick()
                if mode in ("ap", "ap_client"):
                    uplink_tick()
                    write_state()
            elif mode == "client":
                if client_still_connected():
                    client_lost_since = None
                    ip = current_ip()
                    if ip and ip != getattr(main, "_announced_ip", None):
                        main._announced_ip = ip
                        ble_announce(ip, "client " + (current_ssid or ""))
                else:
                    if client_lost_since is None:
                        client_lost_since = time.time()
                        led_set("blink")
                        log("client Wi-Fi lost, waiting 30 s before AP")
                    elif time.time() - client_lost_since > 30:
                        switch_to_ap("known Wi-Fi lost")
                        continue
                write_state()
            else:  # transition safety net, with backoff
                if time.time() - getattr(main, "_ap_retry", 0) > 15:
                    main._ap_retry = time.time()
                    switch_to_ap("transition safety net")
        except Exception as e:  # noqa: BLE001
            log("loop error", repr(e))
            time.sleep(5)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""droneviewer physical PWR button (GPIO PL3 on BPI-M2-Zero).

The board's PWR key is a gpio-keys input device (KEY_POWER or BTN_0
depending on the DTS revision); RST is a hardware reset and is not
touched. Semantics (validated by 2026-12-17):
  - short press (< 1 s): unconditional Wi-Fi switch to the next
    mode in the cycle client -> AP -> AP+client -> client
    (Iztoo, 2026-12-24), no test on AP clients or stream
    activity, via /run/droneviewer/toggle.json. The target is
    decided at press time from state.json so a press during a
    failing attempt cannot be lost or inverted (2026-12-22); a
    transition or unknown state targets AP, the safe reachable
    mode. AP+client is never imposed at boot.
  - press between 1 s and 3 s: ignored, nothing happens.
    Password recovery needs no button press: its page opens
    the Bluetooth window itself.
  - long press (>= 3 s, triggered while held): clean poweroff.
logind is configured HandlePowerKey=ignore so it does not power off
on the first press; this service owns the key.
Robust if the input device is absent or named differently: scan
/dev/input/event* by key capabilities (KEY_POWER=116 / BTN_0=256),
retry until found, reopen on error. No spam: state changes only.
"""
import fcntl
import json
import os
import select
import socket
import struct
import subprocess
import time

RUN = "/run/droneviewer"
STATE = os.path.join(RUN, "state.json")
TOGGLE = os.path.join(RUN, "toggle.json")
SHORT_MAX = 1.0
LONG_MIN = 3.0
DEBOUNCE = 0.05
EV_KEY = 0x01
KEY_CODES = (116, 256)  # KEY_POWER, BTN_0
# struct input_event on 32-bit ARM: timeval (2 x long) + type + code + value
EVENT = struct.Struct("=llHHi")
EVIOCGRAB = 0x40044590


def log(*a):
    print("droneviewer-button:", *a, flush=True)


def key_capable(event_name):
    """True if /sys/class/input/<event>/device/capabilities/key has
    KEY_POWER or BTN_0 set."""
    path = "/sys/class/input/%s/device/capabilities/key" % event_name
    try:
        words = open(path).read().split()
    except OSError:
        return False
    # capability bitmap: hex words, last word = bits 0..(wordsize-1);
    # word size is 64 on 64-bit, 32 on 32-bit kernels: infer from the
    # longest word, but bits 116/256 need care either way. Try both.
    for word_bits in (64, 32):
        bits = 0
        for w in words:
            bits = (bits << word_bits) | int(w, 16)
        if any(bits >> c & 1 for c in KEY_CODES):
            # sanity: a real gpio-keys device has very few keys; a
            # full keyboard would also match KEY_POWER. Require the
            # device name to look like gpio-keys/power, or few keys.
            name = ""
            try:
                name = open("/sys/class/input/%s/device/name"
                            % event_name).read().strip().lower()
            except OSError:
                pass
            nkeys = bin(bits).count("1")
            if "gpio" in name or "power" in name or "button" in name \
                    or nkeys <= 4:
                return True
    return False


def device_name(event_name):
    try:
        return open("/sys/class/input/%s/device/name"
                    % event_name).read().strip()
    except OSError:
        return "?"


def find_device():
    try:
        names = sorted(n for n in os.listdir("/dev/input")
                       if n.startswith("event"))
    except OSError:
        return None
    for n in names:
        if key_capable(n):
            return "/dev/input/" + n
    return None


def input_inventory():
    """Names of every input device, for the journal when the PWR key
    is not found: tells us on the real board whether the kernel
    exposes it at all, and under which name (gpio-keys, axp20x-pek…)."""
    try:
        names = sorted(n for n in os.listdir("/dev/input")
                       if n.startswith("event"))
    except OSError:
        return "no /dev/input"
    return ", ".join("%s=%s" % (n, device_name(n)) for n in names) \
        or "no event devices"


def sd_notify(msg):
    """systemd watchdog/ready notification, no-op outside systemd."""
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


# Short-press cycle (Iztoo, 2026-12-24): each press moves to the
# next mode, and after the last one back to the first.
MODE_CYCLE = ("client", "ap", "ap_client")


def target_for_mode(mode):
    """Next mode in the cycle; transition/unknown -> AP, the safe
    reachable mode."""
    if mode in MODE_CYCLE:
        return MODE_CYCLE[(MODE_CYCLE.index(mode) + 1)
                          % len(MODE_CYCLE)]
    return "ap"


def toggle_wifi():
    try:
        with open(STATE) as f:
            mode = json.load(f).get("mode")
    except Exception:
        mode = None
    target = target_for_mode(mode)
    os.makedirs(RUN, exist_ok=True)
    tmp = TOGGLE + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"cause": "button", "target": target,
                   "at": int(time.time()),
                   "id": "%d-%d" % (int(time.time() * 1000),
                                    os.getpid())}, f)
    os.chmod(tmp, 0o644)
    os.replace(tmp, TOGGLE)
    log("short press: Wi-Fi switch requested target=%s (mode was %s)"
        % (target, mode))


def poweroff():
    log("long press: clean poweroff")
    subprocess.run(["systemctl", "poweroff"], timeout=15)


def serve(fd):
    pressed_at = None
    long_fired = False
    last_edge = 0.0
    while True:
        timeout = None
        if pressed_at is not None and not long_fired:
            timeout = max(0.0, pressed_at + LONG_MIN - time.monotonic())
        if timeout is None or timeout > 10:
            timeout = 10  # wake up to feed the systemd watchdog
        r, _, _ = select.select([fd], [], [], timeout)
        sd_notify("WATCHDOG=1")
        now = time.monotonic()
        if not r:
            if pressed_at is not None and not long_fired \
                    and now - pressed_at >= LONG_MIN:
                long_fired = True
                poweroff()
            continue
        data = os.read(fd, EVENT.size * 32)
        if not data:
            raise OSError("input device EOF")
        for off in range(0, len(data) - EVENT.size + 1, EVENT.size):
            _sec, _usec, typ, code, value = EVENT.unpack_from(data, off)
            if typ != EV_KEY or code not in KEY_CODES:
                continue
            if value == 1 and pressed_at is None:      # press
                if now - last_edge < DEBOUNCE:
                    continue
                last_edge = now
                pressed_at = now
                long_fired = False
                log("PWR press detected (code %d)" % code)
            elif value == 0 and pressed_at is not None:  # release
                # Never debounce-drop a release: pressed_at would stay
                # set and the long-press timer would power off a board
                # whose button was already released.
                last_edge = now
                dur = now - pressed_at
                pressed_at = None
                log("PWR release after %.2fs" % dur)
                if long_fired:
                    continue
                if dur < SHORT_MAX:
                    toggle_wifi()
                elif dur >= LONG_MIN:
                    poweroff()
                # 1-3 s: ignored on purpose, recovery is a page
                # button now, no physical press needed.
            # value == 2: autorepeat, ignore


def main():
    announced_missing = False
    while True:
        dev = find_device()
        if not dev:
            if not announced_missing:
                log("no KEY_POWER/BTN_0 input device yet, retrying;"
                    " input devices seen:", input_inventory())
                announced_missing = True
            time.sleep(5)
            continue
        announced_missing = False
        try:
            fd = os.open(dev, os.O_RDONLY)
        except OSError as e:
            log("cannot open", dev, e)
            time.sleep(5)
            continue
        log("listening on", dev, "(%s)" % device_name(
            os.path.basename(dev)))
        sd_notify("READY=1")
        try:
            fcntl.ioctl(fd, EVIOCGRAB, 1)
        except OSError:
            pass  # grab is best-effort; logind ignores the key anyway
        try:
            serve(fd)
        except OSError as e:
            log("input device lost:", e)
        finally:
            os.close(fd)
        time.sleep(2)


if __name__ == "__main__":
    main()

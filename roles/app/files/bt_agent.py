#!/usr/bin/env python3
"""droneviewer Bluetooth pairing agent: accept every pairing.

The operator asked for easy and practical: pairing the phone
with the board must just work, no code, no confirmation on the
board (it has no screen or keyboard anyway). This service keeps
a BlueZ agent registered with NoInputNoOutput capability via
bluetoothctl, answers yes to any pairing prompt and 0000 to a
legacy PIN request, and keeps the adapter pairable.

Pairing alone gives no access to data. The only connectable
profile is a presence-only HID service with a standard
gamepad descriptor, which Android's HID host accepts where a
constant padding-only descriptor was dropped after seconds
(observed 2026-12-25, even after a fresh pairing). It keeps
the authenticated link alive so Android's Connect button
works and the status bar can show a real RSSI, without
contacts, audio or Internet sharing. It never sends an
unsolicited report; on the control channel it only answers
HID handshakes and, if asked for its report, a neutral
centred report. The gamepad device class also keeps the
generic input-device icon Android showed, instead of a
keyboard icon. Recovery
files are pushed by the board after the Test Bluetooth
confirmation, never received. Journal lines never carry a full
MAC address.

The same low-priority service also reconnects, on its own, to a
phone that is still paired, known from the local pairing
history and announcing the
file service. That only opens the Bluetooth link early so the
operator has less to manipulate and the status bar can show a
real signal; it never sends a file and never opens a recovery
window. One short scan every few minutes at most, one connect
attempt, exponential backoff after failures, and nothing while
a stream or a recovery sequence is running.
"""
import json
import os
import pty
import re
import select
import socket
import struct
import subprocess
import threading
import time

import dvconfig

CONF = dvconfig.CONF

MAC_RE = re.compile(r"\b(?:[0-9A-Fa-f]{2}:){4}([0-9A-Fa-f]{2}:[0-9A-Fa-f]{2})\b")
# Prompts bluetoothctl may show while pairing: always accept.
YES_PROMPTS = ("accept pairing", "confirm passkey",
               "request confirmation", "accept service",
               "(yes/no)")
PIN_PROMPTS = ("enter pin", "request pin")


def log(*a):
    print("droneviewer-bt-agent:", *a, flush=True)


def clean(text):
    """Journal-safe text: MAC addresses truncated, no secrets."""
    return MAC_RE.sub(r"..:\1", text).strip()


def answer_for(buffer):
    """Reply for a pairing prompt in the output buffer, or None.
    Pure function, unit-tested."""
    low = buffer.lower()
    if any(p in low for p in PIN_PROMPTS):
        return "0000"
    if any(p in low for p in YES_PROMPTS):
        return "yes"
    return None


MAC_FULL_RE = re.compile(
    r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b")
# Object Push: the phone service recovery files are pushed to.
FILE_SERVICE_UUID = "00001105"
_reconnect_failures = {}
_reconnect_started = False


def _run(cmd, timeout=10):
    """Bounded command, empty stdin (btmgmt/Bluetooth tools must
    never inherit a closed stdin), None on any failure."""
    try:
        return subprocess.run(cmd, capture_output=True, input="",
                              text=True, timeout=timeout)
    except Exception:
        return None


def _devices(output):
    """bluetoothctl devices output -> {MAC: announced name}."""
    devices = {}
    for line in (output or "").splitlines():
        parts = line.split(None, 2)
        if len(parts) >= 2 and parts[0] == "Device" \
                and MAC_FULL_RE.fullmatch(parts[1]):
            devices[parts[1].upper()] = \
                parts[2].strip() if len(parts) == 3 else ""
    return devices


def _name_norm(name):
    return " ".join(str(name or "").split()).casefold()[:40]


def eligible_paired(paired, connected, history):
    """MACs allowed for an automatic reconnect: still paired in
    BlueZ, known from the local history as already associated
    and still paired there, and not already connected. A merely
    seen or formerly paired device is never enough."""
    eligible = []
    for mac in paired:
        mac = mac.upper()
        rec = (history or {}).get(mac)
        if mac in connected or not isinstance(rec, dict):
            continue
        if rec.get("bt_pair_count") \
                and rec.get("bt_currently_paired"):
            eligible.append(mac)
    return sorted(eligible)


def reconnect_delay(failures, cap=None):
    """Backoff after failed connects: 5, 15, 30, then 60 min."""
    if cap is None:
        cap = dvconfig.get_int(
            "DV_BT_RECONNECT_BACKOFF_MAX_SEC", 3600)
    cap = max(300, cap)
    return min(cap, (300, 900, 1800, 3600)[
        min(max(failures, 1), 4) - 1])


def _load_json(path):
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


# Presence-only HID profile (2026-12-25): Android's Connect
# button had no effect because the board exposed no connectable
# profile, so the authenticated link dropped at once and no RSSI
# could be shown. HID is the harmless profile Android connects
# from its settings, provided the descriptor cannot type, click
# or move anything: a standard gamepad descriptor (centred
# axes, neutral hat, eight buttons) that the code never emits
# a report for. A keyboard collection with only one constant
# padding byte was dropped by Android after a couple of
# seconds, even after dissociation and fresh pairing without
# contacts (observed 2026-12-25). No contacts, SIM,
# audio or network
# profile is enabled for this.
PRESENCE_UUID = "00001124-0000-1000-8000-00805f9b34fb"
PRESENCE_CONTROL_PSM = 17
PRESENCE_INTERRUPT_PSM = 19
PRESENCE_DESCRIPTOR = \
    "05010905a101850109300931150026ff007508950281020939150025073500463b016514750495018142650005091901290815002501750195088102c0"
_presence_lock = threading.Lock()
_presence_sockets = {}
_presence_started = False


def presence_sdp_record():
    """SDP record for the presence-only HID service."""
    return """<?xml version="1.0" encoding="UTF-8" ?>
<record>
 <attribute id="0x0001"><sequence>
  <uuid value="0x1124" />
 </sequence></attribute>
 <attribute id="0x0004"><sequence>
  <sequence><uuid value="0x0100" /><uint16 value="0x0011" /></sequence>
  <sequence><uuid value="0x0011" /></sequence>
 </sequence></attribute>
 <attribute id="0x0005"><sequence>
  <uuid value="0x1002" />
 </sequence></attribute>
 <attribute id="0x0006"><sequence>
  <uint16 value="0x656e" /><uint16 value="0x006a" />
  <uint16 value="0x0100" />
 </sequence></attribute>
 <attribute id="0x0009"><sequence><sequence>
  <uuid value="0x1124" /><uint16 value="0x0100" />
 </sequence></sequence></attribute>
 <attribute id="0x000d"><sequence><sequence>
  <sequence><uuid value="0x0100" /><uint16 value="0x0013" /></sequence>
  <sequence><uuid value="0x0011" /></sequence>
 </sequence></sequence></attribute>
 <attribute id="0x0100"><text value="droneviewer presence" /></attribute>
 <attribute id="0x0101"><text value="Presence only, no input" /></attribute>
 <attribute id="0x0102"><text value="droneviewer" /></attribute>
 <attribute id="0x0200"><uint16 value="0x0100" /></attribute>
 <attribute id="0x0201"><uint16 value="0x0111" /></attribute>
 <attribute id="0x0202"><uint8 value="0x08" /></attribute>
 <attribute id="0x0203"><uint8 value="0x00" /></attribute>
 <attribute id="0x0204"><boolean value="true" /></attribute>
 <attribute id="0x0205"><boolean value="true" /></attribute>
 <attribute id="0x0206"><sequence><sequence>
  <uint8 value="0x22" />
  <text encoding="hex" value="%s" />
 </sequence></sequence></attribute>
 <attribute id="0x0207"><sequence><sequence>
  <uint16 value="0x0409" /><uint16 value="0x0100" />
 </sequence></sequence></attribute>
 <attribute id="0x0208"><boolean value="false" /></attribute>
 <attribute id="0x0209"><boolean value="false" /></attribute>
 <attribute id="0x020a"><boolean value="false" /></attribute>
 <attribute id="0x020b"><uint16 value="0x0100" /></attribute>
 <attribute id="0x020c"><uint16 value="0x0c80" /></attribute>
 <attribute id="0x020d"><boolean value="true" /></attribute>
 <attribute id="0x020e"><boolean value="false" /></attribute>
</record>""" % PRESENCE_DESCRIPTOR


def presence_reply(channel, data):
    """Only HID control handshakes and the constant report.

    Nothing is ever sent unsolicited, and the interrupt channel
    is read and discarded. Pure function, unit-tested."""
    if channel != "control" or not data:
        return None
    kind = data[0] >> 4
    if kind == 0x4:  # GET_REPORT: DATA, report 1, neutral
        return bytes((0xA1, 0x01, 0x7F, 0x7F, 0x08, 0x00))
    if kind == 0x6:  # GET_PROTOCOL: DATA, report protocol
        return bytes((0xA0, 0x01))
    if kind == 0x8:  # GET_IDLE: DATA, idle indefinite
        return bytes((0xA0, 0x00))
    if kind in (0x5, 0x7, 0x9):
        return b"\x00"  # HANDSHAKE, successful
    return None


def _presence_allowed(mac):
    """Only a still-paired device may hold the presence link."""
    mac = mac.upper()
    history = _load_json(CONF.get(
        "DV_MAC_HISTORY_FILE",
        "/var/lib/droneviewer/mac-history.json"))
    rec = history.get(mac) or history.get(mac.lower())
    if isinstance(rec, dict) and rec.get("bt_pair_count") \
            and rec.get("bt_currently_paired"):
        return True
    paired = _devices((_run(
        ["bluetoothctl", "devices", "Paired"], 10)
        or _Empty()).stdout)
    return mac in paired


def _presence_hold(mac, channel, sock):
    mac = mac.upper()
    with _presence_lock:
        _presence_sockets.setdefault(mac, {})[channel] = sock
    log("presence link %s opened ..%s" % (channel, mac[-5:]))
    received = 0
    try:
        sock.settimeout(None)
        while True:
            data = sock.recv(64)
            if not data:
                break
            received += len(data)
            if received > 65536:  # a presence link is near-silent
                break
            if channel == "control":
                log("presence control message %s"
                    % data[:8].hex())
            reply = presence_reply(channel, data)
            if reply:
                sock.sendall(reply)
    except OSError:
        pass
    finally:
        with _presence_lock:
            channels = _presence_sockets.get(mac, {})
            channels.pop(channel, None)
            if not channels:
                _presence_sockets.pop(mac, None)
        try:
            sock.close()
        except OSError:
            pass
        log("presence link %s closed ..%s" % (channel, mac[-5:]))


def _presence_thread(mac, channel, sock):
    threading.Thread(target=_presence_hold,
                     args=(mac, channel, sock), daemon=True,
                     name="bt-presence-" + channel).start()


def _l2cap_socket():
    sock = socket.socket(socket.AF_BLUETOOTH,
                         socket.SOCK_SEQPACKET,
                         socket.BTPROTO_L2CAP)
    try:
        # SOL_BLUETOOTH, BT_SECURITY, level medium:
        # authentication and encryption required, without MITM,
        # so a known paired phone reconnects without a fresh
        # passkey confirmation every time.
        sock.setsockopt(274, 4, struct.pack("BB", 2, 0))
    except OSError:
        pass
    return sock


def _presence_accept_loop(psm, channel):
    while True:
        server = None
        try:
            server = _l2cap_socket()
            server.bind(("00:00:00:00:00:00", psm))
            server.listen(1)
            log("presence %s channel listening" % channel)
            while True:
                sock, addr = server.accept()
                mac = str(addr[0]).upper()
                if not _presence_allowed(mac):
                    log("presence link refused, unpaired ..%s"
                        % mac[-5:])
                    sock.close()
                    continue
                _presence_thread(mac, channel, sock)
        except OSError as exc:
            log("presence %s channel unavailable (%s), retrying"
                % (channel, type(exc).__name__))
            time.sleep(10)
        finally:
            if server is not None:
                try:
                    server.close()
                except OSError:
                    pass


def presence_connected(mac):
    with _presence_lock:
        return bool(_presence_sockets.get(mac.upper()))


def presence_connect(mac):
    """Open the presence link to a known paired phone.

    HID reconnect-initiate: the device opens control then
    interrupt to the host. Bounded, no report is sent."""
    mac = mac.upper()
    if presence_connected(mac):
        return True
    opened = []
    try:
        for psm, channel in (
                (PRESENCE_CONTROL_PSM, "control"),
                (PRESENCE_INTERRUPT_PSM, "interrupt")):
            sock = _l2cap_socket()
            sock.settimeout(25)
            sock.connect((mac, psm))
            opened.append((channel, sock))
    except OSError:
        for _channel, sock in opened:
            try:
                sock.close()
            except OSError:
                pass
        return False
    for channel, sock in opened:
        _presence_thread(mac, channel, sock)
    return True


def _presence_dbus_worker():
    """Register the HID SDP record with BlueZ, and keep it
    registered across bluetooth.service restarts. If the D-Bus
    bindings are absent the pairing agent still works; only
    the presence profile is unavailable, and that is logged."""
    while True:
        try:
            import dbus
            import dbus.service
            from dbus.mainloop.glib import DBusGMainLoop
            from gi.repository import GLib
            DBusGMainLoop(set_as_default=True)
            bus = dbus.SystemBus(private=True)

            class Profile(dbus.service.Object):
                @dbus.service.method(
                    "org.bluez.Profile1",
                    in_signature="", out_signature="")
                def Release(self):
                    pass

                @dbus.service.method(
                    "org.bluez.Profile1",
                    in_signature="oha{sv}", out_signature="")
                def NewConnection(self, device, fd, properties):
                    # No PSM is registered with BlueZ: the L2CAP
                    # channels are held by this service itself.
                    try:
                        os.close(fd.take())
                    except Exception:
                        pass

                @dbus.service.method(
                    "org.bluez.Profile1",
                    in_signature="o", out_signature="")
                def RequestDisconnection(self, device):
                    pass

            profile = Profile(bus, "/org/droneviewer/presence")
            manager = dbus.Interface(
                bus.get_object("org.bluez", "/org/bluez"),
                "org.bluez.ProfileManager1")

            def register():
                try:
                    manager.RegisterProfile(
                        "/org/droneviewer/presence",
                        PRESENCE_UUID,
                        {"Name": "droneviewer presence",
                         "Role": "server",
                         "RequireAuthentication": dbus.Boolean(True),
                         "RequireAuthorization": dbus.Boolean(False),
                         "AutoConnect": dbus.Boolean(False),
                         "ServiceRecord": presence_sdp_record()})
                except dbus.DBusException as exc:
                    if "AlreadyExists" not in exc.get_dbus_name():
                        raise
                # Peripheral, gamepad minor class matching the
                # HID subclass: Android shows its generic
                # input-device icon (the one the operator
                # praised), not a keyboard, and not a computer,
                # so it stops offering contacts access for it.
                _run(["btmgmt", "class", "5", "8"], 5)
                return True

            register()
            log("presence HID profile registered, gamepad class, "
                "no report ever sent")
            loop = GLib.MainLoop()

            def check():
                try:
                    adapter = bus.get_object(
                        "org.bluez", "/org/bluez/hci0")
                    props = dbus.Interface(
                        adapter,
                        "org.freedesktop.DBus.Properties")
                    uuids = [str(u).lower() for u in props.Get(
                        "org.bluez.Adapter1", "UUIDs")]
                    if PRESENCE_UUID not in uuids:
                        register()
                        log("presence HID profile re-registered")
                except Exception:
                    loop.quit()
                    return False
                return True

            GLib.timeout_add_seconds(15, check)
            loop.run()
            _ = profile  # keep the D-Bus object alive
        except Exception as exc:
            log("presence HID profile unavailable (%s)"
                % type(exc).__name__)
        time.sleep(10)


def start_presence_worker():
    global _presence_started
    if _presence_started:
        return
    _presence_started = True
    for psm, channel in ((PRESENCE_CONTROL_PSM, "control"),
                         (PRESENCE_INTERRUPT_PSM, "interrupt")):
        threading.Thread(target=_presence_accept_loop,
                         args=(psm, channel), daemon=True,
                         name="bt-presence-accept-" + channel).start()
    threading.Thread(target=_presence_dbus_worker, daemon=True,
                     name="bt-presence-dbus").start()


def reconnect_busy(now=None):
    """No scan and no connect while a stream is running or a
    recovery window/sequence owns Bluetooth."""
    now = time.time() if now is None else now
    run_dir = CONF.get("DV_RUN_DIR", "/run/droneviewer")
    if _load_json(run_dir + "/state.json").get("stream_active"):
        return True
    if _load_json(run_dir + "/recovery-window.json").get(
            "until", 0) > now:
        return True
    for name in ("recovery-bt-test.json", "recovery-send.json"):
        state = _load_json(run_dir + "/" + name)
        if state.get("state") == "running" \
                and now - state.get("at", 0) < 420:
            return True
    return False


def _device_info(runner, mac):
    result = runner(["bluetoothctl", "info", mac], 5)
    return result.stdout if result else ""


def reconnect_once(now=None, runner=None, history=None, busy=None,
                   presence=None):
    """One bounded reconnect check. Returns seconds to wait
    before the next check. Pure enough to test with a fake
    runner: no file is sent, only `bluetoothctl connect` to a
    known, still-paired phone with the file service. A phone
    seen far away is skipped; a paired Android phone is often
    invisible to scans, so no RSSI alone does not block one
    bounded direct attempt to its known address."""
    runner = runner or _run
    scan_every = max(60, dvconfig.get_int(
        "DV_BT_RECONNECT_SCAN_SEC", 300))
    if busy is None:
        busy = reconnect_busy(now)
    if busy:
        return 60
    paired = _devices((runner(
        ["bluetoothctl", "devices", "Paired"], 10)
        or _Empty()).stdout)
    if not paired:
        return scan_every
    connected = _devices((runner(
        ["bluetoothctl", "devices", "Connected"], 10)
        or _Empty()).stdout)
    if history is None:
        history = _load_json(CONF.get(
            "DV_MAC_HISTORY_FILE",
            "/var/lib/droneviewer/mac-history.json"))
    history = {str(mac).upper(): rec
               for mac, rec in history.items()}
    eligible = eligible_paired(paired, connected, history)
    if not eligible:
        return scan_every
    # One short scan, only when an eligible phone is not already
    # connected: a few seconds every scan_every seconds at most.
    scan_timeout = min(8, max(2, dvconfig.get_int(
        "DV_BT_RECONNECT_SCAN_TIMEOUT_SEC", 4)))
    runner(["bluetoothctl", "--timeout", str(scan_timeout),
            "scan", "on"], scan_timeout + 5)
    seen = _devices((runner(["bluetoothctl", "devices"], 10)
                     or _Empty()).stdout)
    min_rssi = min(-50, max(-90, dvconfig.get_int(
        "DV_BT_RECONNECT_MIN_RSSI", -80)))
    candidates = []
    for mac in eligible:
        info = _device_info(runner, mac)
        match = re.search(r"RSSI:.*?\((-?\d+)\)", info)
        rssi = int(match.group(1)) if match else None
        if rssi is not None and rssi < min_rssi:
            continue  # seen, but too far: do not page it
        if FILE_SERVICE_UUID not in info.lower():
            continue  # no file service announced: nothing to open
        known_name = _name_norm(history[mac].get("bt_name"))
        announced = _name_norm(seen.get(mac))
        if not announced:
            name_match = re.search(
                r"^\s*(?:Name|Alias):\s*(.+)$", info, re.M)
            announced = _name_norm(
                name_match.group(1) if name_match else "")
        if known_name and announced and announced != known_name:
            continue  # same address, different name: stay out
        # Seen phones first (real RSSI), unseen paired phones
        # after: still one attempt only, then backoff.
        candidates.append((rssi if rssi is not None else -999,
                           mac, rssi))
    if not candidates:
        return scan_every
    _rank, mac, rssi = max(candidates)  # strongest, one attempt
    # Presence link first: it is the connectable profile that
    # stays up and carries the real RSSI. In tests a fake runner
    # must never open a real socket, hence presence=None there.
    if presence is None and runner is _run:
        presence = presence_connect
    presence_failed = presence is not None and not presence(mac)
    if presence is not None and not presence_failed:
        _reconnect_failures.pop(mac, None)
        log("known paired phone presence link opened ..%s, "
            "RSSI %s" % (mac[-5:],
                         ("%d dBm" % rssi) if rssi is not None
                         else "not seen in scan"))
        return scan_every
    result = runner(["bluetoothctl", "connect", mac], 20)
    connected_now = mac in _devices((runner(
        ["bluetoothctl", "devices", "Connected"], 10)
        or _Empty()).stdout)
    # Fallback only, if the presence link could not be opened:
    # BlueZ may report profile-unavailable right after the
    # authenticated link and service discovery succeeded, then
    # drop the link. That still proves the phone answered.
    output = ((getattr(result, "stdout", "") or "") + " " +
              (getattr(result, "stderr", "") or "")).lower()
    link_opened = connected_now or "connected: yes" in output \
        or "servicesresolved: yes" in output \
        or "connection successful" in output
    if link_opened:
        log("known paired phone link opened ..%s, RSSI %s, "
            "file service available" % (
                mac[-5:], ("%d dBm" % rssi) if rssi is not None
                else "not seen in scan"))
        if presence_failed:
            # Presence link still not held: back off instead of
            # re-triggering pairing prompts every scan.
            failures = _reconnect_failures.get(mac, 0) + 1
            _reconnect_failures[mac] = failures
            return reconnect_delay(failures)
        _reconnect_failures.pop(mac, None)
        return scan_every
    failures = _reconnect_failures.get(mac, 0) + 1
    _reconnect_failures[mac] = failures
    delay = reconnect_delay(failures)
    log("known paired phone reconnect failed ..%s, attempt %d, "
        "next check in %d s" % (mac[-5:], failures, delay))
    return delay


class _Empty:
    stdout = ""
    stderr = ""
    returncode = 1


def _reconnect_worker():
    # First check soon after boot/service start, then whatever
    # bounded delay reconnect_once returns. Low priority comes
    # from the systemd unit (Nice/CPUWeight).
    delay = 20
    while True:
        time.sleep(delay)
        try:
            delay = reconnect_once()
        except Exception as exc:  # never kill the pairing agent
            log("known paired phone reconnect check failed (%s)"
                % type(exc).__name__)
            delay = reconnect_delay(1)


def start_reconnect_worker():
    global _reconnect_started
    if _reconnect_started:
        return
    _reconnect_started = True
    threading.Thread(target=_reconnect_worker, daemon=True,
                     name="bt-reconnect").start()


def adapter_ready():
    for cmd in (["bluetoothctl", "power", "on"],
                ["bluetoothctl", "pairable", "on"],
                ["bluetoothctl", "discoverable", "on"]):
        try:
            subprocess.run(cmd, capture_output=True, timeout=5)
        except Exception:
            pass


def serve():
    adapter_ready()
    master, slave = pty.openpty()
    proc = subprocess.Popen(
        ["bluetoothctl"], stdin=slave, stdout=slave,
        stderr=slave, close_fds=True)
    os.close(slave)
    # bluetoothctl auto-registers its own KeyboardDisplay agent
    # on startup: replace it with NoInputNoOutput so pairing is
    # Just Works, no code on either side. Delays let each
    # command land before the next.
    time.sleep(2)
    os.write(master, b"agent off\n")
    time.sleep(1)
    os.write(master, b"agent NoInputNoOutput\n")
    time.sleep(1)
    os.write(master, b"default-agent\n")
    log("agent NoInputNoOutput registered, pairing auto-accepted")
    buffer = ""
    last_answer = 0.0
    last_ready = time.time()
    try:
        while proc.poll() is None:
            ready, _, _ = select.select([master], [], [], 5)
            now = time.time()
            if now - last_ready > 60:
                # Pairable may have been turned off elsewhere
                # (recovery window closing used to do it).
                last_ready = now
                adapter_ready()
            if not ready:
                continue
            try:
                chunk = os.read(master, 4096).decode(
                    "utf-8", "replace")
            except OSError:
                break
            buffer = (buffer + chunk)[-2000:]
            for line in chunk.splitlines():
                line = clean(line)
                if line and ("agent" in line.lower()
                             or "pair" in line.lower()):
                    log(line[:160])
            reply = answer_for(buffer)
            if reply and now - last_answer > 2:
                last_answer = now
                buffer = ""
                os.write(master, (reply + "\n").encode())
                log("pairing prompt auto-accepted")
    finally:
        try:
            proc.terminate()
        except Exception:
            pass
        os.close(master)


def main():
    start_presence_worker()
    start_reconnect_worker()
    while True:
        try:
            serve()
        except Exception as exc:
            log("agent interrupted (%s), restarting" % exc)
        time.sleep(3)


if __name__ == "__main__":
    main()
